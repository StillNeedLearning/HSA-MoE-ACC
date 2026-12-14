"""Count LFM3 prompt tokens and model a batch-one accelerator workload, offline.

Only the isolated llama-server's template and tokenizer are called. All input
objects are synthetic or archived. Nothing is sent to MCP or live devices.
"""
import argparse
import asyncio
import csv
from itertools import product
import json
from math import prod
from pathlib import Path
import struct
from types import SimpleNamespace

import httpx

import agent
import bench_lfm3 as bench
from operations import initial
import mcp_contract as air
import rover_contract as ground


ARCHIVE = bench.ROOT / 'benchmarks/runs/20261212T201310Z/decisions.jsonl'
OUTPUT = bench.ROOT / 'benchmarks/fpga'
FLEETS = (1, 2, 4, 8, 16)
SITES = (8, 16, 32, 64)
ITEMS = (4, 8, 16, 32)
COMMANDS = {
    'single': '无人机去B区',
    'multi': '无人机先去A区，再去通信塔，最后去B区',
    'parallel': '小车去医疗站，同时让无人机去通信塔',
}
MIB = 1 << 20


def read_gguf(path):
    with path.open('rb') as f:
        def read(fmt):
            return struct.unpack('<'+fmt, f.read(struct.calcsize('<'+fmt)))[0]
        def value(kind):
            # GGUF scalar types 0..12 include strings (8) and arrays (9).
            if kind == 8:
                return f.read(read("Q")).decode('utf-8')
            if kind == 9:
                typ, n = read("I"), read("Q")
                if n < 1000:
                    return [value(typ) for _ in range(n)]
                for _ in range(n):
                    value(typ)
                return None
            return read('BbHhIif?..Qqd'[kind])
        if f.read(4) != b'GGUF' or read('I') != 3:
            raise ValueError('Expected GGUF v3')
        n_tensors, n_kv = read("Q"), read("Q")
        meta = {}
        for _ in range(n_kv):
            key = value(8)
            val = value(read("I"))
            if key.startswith("tokenizer."):
                continue
            meta[key] = val
        tensors = {}
        for _ in range(n_tensors):
            key = value(8)
            shape = [read("Q") for _ in range(read("I"))]
            f.seek(12, 1)  # skip tensor type and data offset
            tensors[key] = shape
        return meta,tensors


def model_geometry(path):
    meta, tensors = read_gguf(path)
    if meta['general.architecture'] != 'lfm3':
        raise ValueError('Expected LFM3 model')
    a = {k.removeprefix('lfm3.attention.'): v for k, v in meta.items()
         if k.startswith('lfm3.attention.')}
    kv = a['head_count_kv']
    windowed = a['sliding_window_pattern']
    full = [i for i, n in enumerate(kv) if n and not windowed[i]]
    swa = [i for i, n in enumerate(kv) if n and windowed[i]]
    conv = [i for i, n in enumerate(kv) if not n]
    if len(kv) != meta['lfm3.block_count'] or len(kv) != len(windowed):
        raise ValueError('Inconsistent layer metadata')
    width = meta['lfm3.embedding_length']
    for i in full + swa:
        for name, length in [('k', a['key_length']), ('v', a['value_length'])]:
            if tensors[f'blk.{i}.attn_{name}.weight'] != [width, kv[i]*length]:
                raise ValueError('Attention dimensions do not match')
    conv_len = meta['lfm3.shortconv.l_cache']
    if any(tensors[f'blk.{i}.shortconv.conv.weight'] != [conv_len, width] for i in conv):
        raise ValueError('Unexpected convolution shape')
    return dict(full=full, sliding=swa, shortconv=conv, window=a['sliding_window'],
                kv_heads=kv, head_count=a['head_count'], key_dim=a['key_length'],
                value_dim=a['value_length'], conv_len=conv_len, width=width,
                block_mac=sum(prod(d) for k, d in tensors.items()
                              if k.startswith('blk.') and len(d) == 2),
                vocab_mac=prod(tensors.get('output.weight', tensors['token_embd.weight'])))


def kv_bytes(g, n, ring=True):
    # FP16 K and V. Sliding layers only need the most recent window.
    steps = min(n, g['window']) if ring else n
    retained = sum(g['kv_heads'][i] * (steps if i in g['sliding'] else n)
                   for i in g['full'] + g['sliding'])
    return 2 * retained * (g['key_dim'] + g['value_dim'])


def macs(g, n, cached=0):
    """Approximate MAC count for cached..n-1, one final vocabulary projection."""
    if not 0 <= cached < n:
        raise ValueError('Invalid prefix length')
    def pairs(t):
        w = min(t, g['window'])
        return (len(g['full']) * t*(t+1)//2 +
                len(g['sliding']) * (w*(w+1)//2 + (t-w)*w))
    attention = (pairs(n)-pairs(cached)) * g['head_count'] * (g['key_dim'] + g['value_dim'])
    return (n-cached)*g['block_mac'] + attention + g['vocab_mac']


def synthetic_schema(tree, sites, items):
    # Extend known enums on copies only, including nested arrays and business tools.
    if isinstance(tree, dict):
        return {k: synthetic_schema(v, sites, items) for k, v in tree.items()}
    if isinstance(tree, list):
        if tree == air.DESTINATIONS or tree == air.POINTS:
            return tree + sites
        if tree == list(air.INVENTORY):
            return tree + items
        return [synthetic_schema(v, sites, items) for v in tree]
    return tree


def request(count, n_sites, n_items, task):
    if count == 1 and task == 'parallel':
        raise ValueError('Parallel dispatch needs two devices')
    sites = [f'SITE_{i:02d}' for i in range(9, n_sites+1)]
    extra = [f'PKG{i:02d}' for i in range(5, n_items+1)]
    cargo = initial()['cargo'] + [
        dict(id=uid, label='补给品', kg=(.5, 2, 5, 8)[i % 4], site='DOCK', carrier=None)
        for i, uid in enumerate(extra)]
    tools = {s: {name: SimpleNamespace(description=d, inputSchema=synthetic_schema(t, sites, extra))
                 for name, (d, t) in s.TOOLS.items()} for s in (air, ground)}
    devices = []
    for i in range(count):
        spec = (air, ground)[i % 2]
        p = spec.PROFILE
        uid = p['agent_id'].split('-')[0] + f'-{1+i//2:02d}'
        profile = dict(p, agent_id=uid, sites=list(p['sites'])+sites,
                       state_uri=f'agent://{uid}/state', inspection_sites=list(p['inspection_sites'])+sites)
        state = dict(live=False, state='idle', done=True, sim_battery_pct=(97.016, 96.024)[i%2],
                     position_m=p.get('home_m', [0., 0., 0.]), payload_kg=0, cargo=cargo)
        devices.append((tools[spec], profile, state))
    return agent.local_request(agent.build_request(COMMANDS[task], devices))


async def tokenize(client, text):
    data = dict(content=text, parse_special=True, add_special=False)
    return (await client.post('/tokenize', json=data)).raise_for_status().json()['tokens']


async def prompt(client, payload):
    rendered = (await client.post('/apply-template', json=payload)).raise_for_status().json()['prompt']
    return rendered, await tokenize(client, rendered)


async def measure(client, geometry, limit):
    # Compare tokenizer and message boundaries against the archived CPU run.
    archive = [json.loads(line) for line in ARCHIVE.read_text().splitlines()]
    prefix_cache = {}
    async def count(payload):
        rendered, ids = await prompt(client, payload)
        marker = '<|im_start|>user\n'
        if rendered.count(marker) != 2:
            raise ValueError('Expected separate inventory and status messages')
        sizes = []
        for prefix in (rendered.split(marker)[0], rendered.rsplit(marker, 1)[0]):
            if prefix not in prefix_cache:
                prefix_cache[prefix] = await tokenize(client, prefix)
            seq = prefix_cache[prefix]
            if seq != ids[:len(seq)]:
                raise ValueError('Message boundary inside token')
            sizes.append(len(seq))
        return len(ids), *sizes

    previous = None
    for i, row in enumerate(archive):
        payload = row['request']
        n, start, stable = await count(payload)
        cached = 0 if i == 0 else (stable if previous == payload['messages'][1] else start)
        if n != row['prompt_tokens'] or cached != row['cached_tokens']:
            raise ValueError(f"Archived CPU calibration mismatch at {row['case']['id']}")
        previous = payload['messages'][1]
    rows = []
    for d, s, c, task in product(FLEETS, SITES, ITEMS, COMMANDS):
        if d == 1 and task == 'parallel':
            continue
        payload = request(d, s, c, task)
        n, fixed, stable = await count(payload)
        rows.append(dict(devices=d, sites=s, items=c, task=task, tools=len(payload['tools']),
                         prompt_tokens=n, system_tools_tokens=fixed, inventory_tokens=stable-fixed,
                         status_command_tokens=n-stable, inventory_change_tokens=n-fixed,
                         dynamic_pct=round((n-stable)*100/n, 2), fits_context=n+payload['max_tokens']<=limit,
                         kv_fp16_MiB=round(kv_bytes(geometry,n)/MIB, 3),
                         kv_full_fp16_MiB=round(kv_bytes(geometry,n,False)/MIB, 3),
                         cold_GMAC=round(macs(geometry,n)/1e9, 3),
                         warm_GMAC=round(macs(geometry,n,stable)/1e9, 3),
                         inventory_change_GMAC=round(macs(geometry,n,fixed)/1e9, 3),
                         decode_next_GMAC=round(macs(geometry,n+1,n)/1e9, 3)))
    return rows, len(archive)



def report(rows, metadata):
    g = metadata['geometry']
    def lookup(n=2, s=8, i=4, t='single'):
        return next(r for r in rows if (r['devices'],r['sites'],r['items'],r['task']) == (n,s,i,t))
    baseline, large = lookup(), lookup(s=64)
    worst = max(rows, key=lambda r: r['prompt_tokens'])
    overflow = sum(not r['fits_context'] for r in rows)
    conv_mib = 2*len(g['shortconv'])*g['width']*g['conv_len']/MIB
    repeat = json.dumps(request(2, 16, 4, 'single')['tools']).count('SITE_09')
    lines = [
        '# 面向 FPGA 的园区调度推理工作量',
        '',
        f"**新增地标会在多处工具参数中重复列出。** 固定 2 台设备与 4 件物资，地标从 8 增至 64 时，"
        f"单目标请求由 {baseline['prompt_tokens']:,} 增至 {large['prompt_tokens']:,} token。每个新增地标编号在工具定义中重复 {repeat} 次。"
        f"库存稳定时，两种规模的动态输入都是 {baseline['status_command_tokens']} token，但注意力仍要读取更长的前缀。",
        '',
        f"**容量风险**　{len(rows)} 组中有 {overflow} 组无法在当前 {metadata['context_limit']:,} token 上下文中预留"
        f" {metadata['reserved_output']} 个输出 token。最大的输入有 {worst['prompt_tokens']:,} token（{worst['devices']} 台设备、"
        f"{worst['sites']} 个地标、{worst['items']} 件物资）。超限行只做分词和理论估算，不能按当前配置直接推理。",
        '',
        '## 输入规模与缓存',
        '',
        '合成快照采用基线 Harness 的请求格式，经本地 LFM3 聊天模板及分词器处理。这里测量的是输入长度。'
        '缓存重算量按消息边界推算，存储和乘加量按 GGUF 几何参数估算。没有向设备派单，也没有进行 FPGA 实测。',
        '',
        '下表固定单目标指令，每行仅改变一项规模。动态列指库存消息可复用时的末段输入。库存变化列从库存消息开始计数。',
        '',
        '|设备|地标|物资|总 token|系统与工具|动态|动态占比|库存变化|FP16 KV（MiB）|',
        '|---:|---:|---:|---:|---:|---:|---:|---:|---:|',
    ]
    for r in ([lookup(n=n) for n in FLEETS] + [lookup(s=s) for s in SITES[1:]] +
              [lookup(i=i) for i in ITEMS[1:]]):
        lines.append(f"|{r['devices']}|{r['sites']}|{r['items']}|{r['prompt_tokens']}|{r['system_tools_tokens']}|"
                     f"{r['status_command_tokens']}|{r['dynamic_pct']:.2f}%|{r['inventory_change_tokens']}|{r['kv_fp16_MiB']:.2f}|")
    lines += [
        '',
        '设备数量增至两台时首次引入小车和并行工具，达到四台后同类设备需在移动工具中列出设备编号。'
        '扩充库存也会增加每台设备可装载清单的长度。不能按单设备的输入长度等比例外推。',
        '',
        '## 指令与计算量',
        '',
        '固定两台设备、八个地标、四件物资。输入阶段算到生成首个 token 的 logits，后续解码列为紧接着的一步。'
        '单位 GMAC 表示十亿次乘加。',
        '',
        '|指令|输入 token|空缓存 GMAC|库存不变 GMAC|库存变化 GMAC|后续一步 GMAC|',
        '|---|---:|---:|---:|---:|---:|',
    ]
    for t, text in COMMANDS.items():
        r = lookup(t=t)
        lines.append(f"|{text}|{r['prompt_tokens']}|{r['cold_GMAC']:.1f}|{r['warm_GMAC']:.1f}|"
                     f"{r['inventory_change_GMAC']:.1f}|{r['decode_next_GMAC']:.3f}|")
    lines += [
        '',
        '双机任务的输入只增加少量文字，输出长度却可能增加很多。下表把历史 CPU 跑分中的输出 token 数代入估算，'
        '首个输出已经包含在输入处理阶段，因此后续只计其余步数。',
        '',
        '|历史用例|输出 token|输入重算 token|输入 GMAC|后续解码 GMAC|',
        '|---|---:|---:|---:|---:|',
    ]
    for row in map(json.loads, ARCHIVE.read_text().splitlines()):
        if row['case']['id'] in ('nav03','nav04','pair01','pair02','cargo02'):
            n, out = row['prompt_tokens'], row['output_tokens']
            subsequent = sum(macs(g,k,k-1) for k in range(n+1, n+out))
            lines.append(f"|{row['case']['id']} · {row['case']['text']}|{out}|{row['prefill_tokens']}|"
                         f"{macs(g,n,row['cached_tokens'])/1e9:.1f}|{subsequent/1e9:.1f}|")
    lines += [
        '',
        '## 存储与运算假设',
        '',
        f"- 从 {metadata['weights']} 的 GGUF v3 头读取 {len(g['full'])} 层全注意力、{len(g['sliding'])} 层"
        f"滑窗注意力（窗口 {g['window']}）和 {len(g['shortconv'])} 层短卷积，用权重矩阵形状交叉核对。"
        '权重量化和 KV 数据类型分开考虑。',
        '- 单序列、FP16 KV，每个注意力层每个位置存 4 个 KV 头，每头包含 128 维 K 和 128 维 V。'
        '因此输入长度为 N 时，环形滑窗方案占用 `2048 × (6N + 5 × min(N,256))` 字节。'
        f"双机基准需 {baseline['kv_fp16_MiB']:.2f} MiB，若滑窗层也保留全部历史，则需 {baseline['kv_full_fp16_MiB']:.2f} MiB。"
        f"在 {metadata['context_limit']:,} token 时两者分别需 {kv_bytes(g,metadata['context_limit'])/MIB:.2f} 和"
        f" {kv_bytes(g,metadata['context_limit'],False)/MIB:.2f} MiB。",
        f"- 短卷积独立建模。保守预留 13 层各 7 个 2048 维 FP16 状态向量共 {conv_mib:.3f} MiB。"
        '没有计入检查点副本、对齐、并发、模型权重或运算临时空间。实际部署的分配量可能更高。',
        f"- 每个新 token 的块内线性层和卷积按二维块权重元素总数计 {g['block_mac']:,} MAC。"
        f"仅末位置计入一次 {g['vocab_mac']:,} MAC 的共享词表投影。"
        '注意力的 QK 和 AV 按 16 个查询头、每对位置 256 MAC/头以及各层的因果可见位置数计算。'
        '未计归一化、softmax、激活函数、逐元素门控和搬运。保留前缀时还假设各层卷积状态可一起复用。'
        '这些数字不直接等于运行时延、DDR 流量或能耗。',
        '',
        '## 建议的硬件验证顺序',
        '',
        '1. 先验证前缀恢复时 KV、滑窗指针和短卷积状态是否同步，再对照完整重算的 logits。',
        '2. 用地标扩展组测较长前缀的读带宽，用设备扩展组测动态输入的处理吞吐量。两类压力来自不同数据。',
        '3. 用配送与巡检并行任务单独测逐 token 解码。输入处理能复用，较长输出仍需多次访问权重。',
        '',
        '## 复现范围',
        '',
        f"本轮使用 {metadata['server']} 的本机离线模板与分词接口。"
        f"以 [CPU 归档](../runs/20261212T201310Z/report.md) 的 {metadata['calibration_rows']} 条请求校准，"
        '逐条输入长度和依据库存变化推算的消息前缀边界均吻合历史计数。扩展组的实际缓存命中率仍取决于运行时、插槽和请求顺序。',
        '',
        '设备按无人机和小车交替追加，装载状态均为空，坐标和电量取同类固定值。地标数包含 BASE，'
        '扩展编号使用 SITE_09 等名字。只扩充结构化枚举，不增加自然语言别名和建筑描述。'
        '库存按 PKG05 等编号扩充，重量循环取 0.5、2、5、8 kg。单设备跳过双机任务。'
        '这些数量只用于输入规模分析，不代表已完成实际接入或导航。',
        '',
        '在 campus-sim 根目录执行 `.runtime/mcp-venv/bin/python -B tools/fpga_workload.py --out benchmarks/fpga/recheck`'
        ' 可另存复测结果。需要本地 LFM3 权重和上述 CPU 归档。',
        '',
        '[224 组详细数据](workload.csv) · [模型参数与源码摘要](model.json)',
        '',
    ]
    return '\n'.join(lines)


async def run(output):
    geometry = model_geometry(bench.WEIGHTS)
    limit = int(bench.FLAGS[bench.FLAGS.index('-c')+1])
    async with bench.isolated_server():
        base = agent.LOCAL_URL.removesuffix('/v1')
        async with httpx.AsyncClient(base_url=base, timeout=20, trust_env=False) as client:
            rows, calibration = await measure(client, geometry, limit)
    output.mkdir(exist_ok=True, parents=True)
    with (output/'workload.csv').open('w', encoding='utf-8-sig', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=rows[0])
        writer.writeheader()
        writer.writerows(rows)
    metadata = dict(reserved_output=request(2,8,4,'single')['max_tokens'], weights=bench.WEIGHTS.name, sha256=bench.digest(bench.WEIGHTS),
                    server=bench.SERVER.parent.name, context_limit=limit, commands=COMMANDS,
                    geometry=geometry, calibration_rows=calibration,
                    source={p:bench.digest(bench.ROOT/'tools'/p) for p in
                            ['agent.py', 'skill_dispatch.py','mcp_contract.py', 'rover_contract.py']})
    (output/'model.json').write_text(json.dumps(metadata, indent=2, ensure_ascii=False)+'\n')
    (output/'report.md').write_text(report(rows,metadata), encoding='utf-8')
    print('Measured', len(rows), 'requests and checked', calibration, 'archived examples')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, default=OUTPUT)
    asyncio.run(run(parser.parse_args().out))
