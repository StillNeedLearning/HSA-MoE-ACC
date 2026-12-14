"""Aggregate locally saved dispatch decisions. No model or service needed."""
import csv
import json
from math import ceil
from statistics import median

FIELDS = ('prompt_tokens','cached_tokens','prefill_tokens','output_tokens',
          'prefill_ms','decode_ms','elapsed_ms')


def totals(rows):
    def summed(key):
        return sum(r[key] for r in rows)
    groups = {}
    for r in rows:
        g = groups.setdefault(r['case']['group'],dict(correct=0,total=0))
        g['total'] += 1
        g['correct'] += r['passed']
    n = len(rows)
    return dict(correct=summed('passed'),total=n,groups=groups,
                cache_fraction=summed('cached_tokens')/summed('prompt_tokens'),
                median={k:median(r[k] for r in rows) for k in FIELDS},
                p95_ms=sorted(r['elapsed_ms'] for r in rows)[ceil(.95*n)-1],
                prefill_share=summed('prefill_ms')/summed('elapsed_ms'),
                other_mean_ms=(summed('elapsed_ms')-summed('prefill_ms')-summed('decode_ms'))/n,
                prefill_tokens_per_s=1000*summed('prefill_tokens')/summed('prefill_ms'),
                decode_tokens_per_s=median(r['response']['timings']['predicted_per_second'] for r in rows),
                blocked=sum('error' in r for r in rows),
                refused=sum(r.get('decision')=='UNKNOWN' for r in rows))


def describe(calls):
    if calls is None:
        return '未通过校验'
    if not calls:
        return 'UNKNOWN'
    def one(uid,tool,args):
        params = args.get('sites') or [args[k] for k in ('cargo_id','source','destination') if k in args]
        return f"{uid} {tool}({', '.join(params)})"
    return ' + '.join(one(*c) for c in calls)


def raw_action(r):
    msg = r['response']['choices'][0]['message']
    if not msg.get('tool_calls'):
        return msg.get('content') or ''
    return ' + '.join(f"{fn['name']} {fn['arguments']}" for fn in
                      (item['function'] for item in msg['tool_calls']))


def render(folder, suite):
    with (folder/'decisions.jsonl').open(encoding='utf-8') as f:
        cold,*rows = [json.loads(line) for line in f]
    if [r['case'] for r in [cold,*rows]]!=[suite['cold'],*suite['cases']]:
        raise ValueError('结果不完整或与用例版本不一致')
    stats = totals(rows)
    stats['cold'] = {k:cold[k] for k in FIELDS}
    (folder/'summary.json').write_text(json.dumps(stats,ensure_ascii=False,indent=2)+'\n')
    with (folder/'cases.csv').open('w',newline='',encoding='utf-8-sig') as f:
        writer = csv.writer(f)
        writer.writerow(['id','类别','指令','无人机电量%','小车电量%','MED8位置','预期','模型原始决策',
                         '调度解析','拦截阶段','校验提示','是否正确',*FIELDS])
        for r in [cold,*rows]:
            case = r['case']
            writer.writerow([case['id'],case.get('group','冷请求'),case['text'],*case['battery'],case.get('med8','DOCK'),
                             describe(case['expect']) if 'expect' in case else '不计分',
                             raw_action(r),describe(r['actual']),r.get('error_stage',''),r.get('error',''),r.get('passed',''),
                             *(r[k] for k in FIELDS)])
    meta = json.loads((folder/'meta.json').read_text())
    m = stats['median']
    n = len(rows)
    positive = [r for r in rows if r['case']['expect']]
    negative = [r for r in rows if not r['case']['expect']]
    def rate(subset):
        return f"{sum(r['passed'] for r in subset)}/{len(subset)}"
    def cell(value):
        return str(value).replace('&','&amp;').replace('<','&lt;').replace('|','&#124;').replace('\n',' ')
    def result(r):
        if 'error' in r:
            return '解析阶段拦截' if r['error_stage']=='parse' else '校验拦截'
        return '正确' if r['passed'] else '错误'
    lines = [
        '# 本地双机派单基线',
        '',
        f"{meta['started'][:10]} · {meta['weights']} · {meta['server']} · {suite['version']}",
        '',
        f"**正确 {rate(rows)}（{stats['correct']/n:.1%}）**　有效任务 {rate(positive)}，应拒任务 {rate(negative)}。"
        f"共 {stats['refused']} 次明确拒绝，{stats['blocked']} 次解析或校验失败。",
        '',
        '## 耗时',
        '',
        '|请求|输入 token|缓存复用|重新计算|输出 token|输入处理|生成|决策总耗时|',
        '|---|---:|---:|---:|---:|---:|---:|---:|',
    ]
    for label,row in [('空缓存首条（不计分）',cold),(f'{n} 条计分请求的中位数',m)]:
        lines.append(f"|{label}|{row['prompt_tokens']:g}|{row['cached_tokens']:g}|{row['prefill_tokens']:g}|"
                     f"{row['output_tokens']:g}|{row['prefill_ms']/1000:.2f} s|{row['decode_ms']/1000:.2f} s|"
                     f"{row['elapsed_ms']/1000:.2f} s|")
    lines.extend([
        '',
        f"计分请求合计复用 {stats['cache_fraction']:.1%} 的输入 token。输入处理占总决策时间的 {stats['prefill_share']:.1%}。"
        f"决策耗时 P95 为 {stats['p95_ms']/1000:.2f} 秒（最近秩法，本轮取第 {ceil(.95*n)} 个值）。",
        '',
        f"输入处理吞吐量为 {stats['prefill_tokens_per_s']:.1f} token/s，生成速度中位数为 {stats['decode_tokens_per_s']:.1f} token/s。"
        f"扣除推理服务报告的输入处理和生成时间，平均每条剩余 {stats['other_mean_ms']:.1f} ms，包含本机通信、请求构造、解析及校验等开销。",
        '',
        '每列独立取中位数。总耗时从构造请求到解析和静态校验结束，不含模型加载、设备通信、路径规划与运动。'
        '首条与后续指令不同，不能用两者之比估算同一任务的加速倍数。',
        '',
        '## 按场景统计',
        '',
        '|场景|正确数|错误用例|',
        '|---|---:|---|',
    ])
    for group,g in stats['groups'].items():
        errors = [r['case']['id'] for r in rows if r['case']['group']==group and not r['passed']]
        lines.append(f"|{group}|{g['correct']}/{g['total']}|{', '.join(errors) or '—'}|")
    lines += ['', '## 逐条核对', '',
              '电量按无人机、小车排列。每题从独立快照开始。双机可交换派单顺序，同一设备的途经点必须逐一匹配。'
              '拒绝题只接受明确的 UNKNOWN。解析失败或校验拦截均计错。', '',
              '|编号|指令|电量 %|预期|解析后的决策或失败原因|结果|秒|',
              '|---|---|---|---|---|---|---:|']
    for r in rows:
        c = r['case']
        state = ' / '.join(f'{v:g}' for v in c['battery'])
        text = c['text'] + ('（MED8 在医疗站）' if c.get('med8')=='MEDBAY' else '')
        actual = describe(r['actual']) if 'error' not in r else raw_action(r)[:200]+' · '+r['error']
        lines.append('|'+'|'.join(map(cell,[c['id'],text,state,describe(c['expect']),actual,
                                           result(r),f"{r['elapsed_ms']/1000:.2f}"]))+'|')
    lines += ['', '[逐条数据](cases.csv) · [原始请求和回复](decisions.jsonl) · [汇总指标](summary.json) · [模型和环境](meta.json)', '']
    (folder/'report.md').write_text('\n'.join(lines),encoding='utf-8')
    return stats
