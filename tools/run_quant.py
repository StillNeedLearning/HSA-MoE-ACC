"""Run QUANT and QUANT + ACT RAM in XSim. Use --hsa for the B implementation."""
import argparse
import csv
from datetime import datetime
from pathlib import Path
import subprocess

import numpy as np

if __package__:
    from .quant_golden import qact, qst
else:
    from quant_golden import qact, qst

ROOT = Path(__file__).resolve().parents[1]
TB = ROOT / "tests/quant"
RTL = ROOT / "third_party/opentpu/rtl"


def prepare(out, joint, hsa=False, seed=0):
    tmem = np.zeros(32768 if hsa else 65536, "f")
    commands, cases = [], []
    cursor = 0

    def allocate(data):
        nonlocal cursor
        addr = cursor
        tmem[addr:addr+data.size] = data.ravel()
        cursor += data.size
        return addr

    def act(name, data, ab, *, dup=False, row=False, stall=False, col=None, rs=None, pad=0):
        x = np.atleast_2d(data).astype("f")
        rows, cols = x.shape
        src = allocate(np.pad(x, ((0, 0), (0, pad)), constant_values=-999))
        cs = allocate(col) if col is not None else 0
        rscale = allocate(rs) if rs is not None else 0
        flags = int(row) + 2*(col is not None) + 4*(rs is not None) + 8*dup
        commands.extend([0x21 + (flags << 8), src, (cols//128 << 16) + (ab << 8) + rows,
                         cols + pad, cs, rscale, 0, 0, int(stall)])
        cases.append((name, qact(x, ab=ab, dup=dup, row_mode=row, cscale=col, rscale=rs)))

    act("手算单块", np.repeat([1, -.25, .0625, 0], 32), 0)
    act("同址改写为全零", np.zeros(128), 0)
    ties = np.zeros(128)
    ties[:9] = [127, .5, 1.5, 2.5, -.5, -1.5, -2.5, -127, 126.5]
    act("正负边界与半整数舍入", ties, 127, row=True)
    act("子块偏移上限", np.repeat([1., 2.**-31, -2.**-35, 0.], 32), 4)
    rng = np.random.default_rng(2026)
    pc12 = rng.standard_normal((1, 2048)).astype("f")
    pc12 *= np.exp2(rng.integers(-32, 3, (1, 64))).repeat(32, axis=1)
    pc12_src = cursor
    act("PC 12 同形状 · 16 块", pc12, 0)
    act("同一输入 · 间歇暂停", pc12, 0, stall=True)
    act("PC 302 同形状 · 列缩放与跨行步长", rng.normal(size=(4, 128)), 34,
        col=rng.normal(size=128), pad=1)
    act("两行 DUP · 行列缩放与末块", rng.normal(size=(2, 384)), 125, dup=True,
        col=rng.normal(size=384), rs=np.array([-.25, 2]), stall=True)
    act("三行尾组 · ROW", rng.normal(size=(3, 256)), 48, row=True)
    act("16 行跨行组", rng.normal(size=(16, 128)), 36, stall=True)
    long_src = cursor
    act("整行 128 块 · 超出行缓冲", rng.normal(size=(1, 16384)), 0, stall=True)
    if not joint or hsa:
        for name, kb, es, row in [("K 连续写", 1, 1, True), ("V 转置写", 1, 128, True),
                                  ("非 ROW 尺度补齐", 5, 1, False)]:
            x = rng.normal(size=(2, kb*128)).astype("f")
            x[:, :128] *= .125
            drs = kb*128 if es == 1 else 1
            dst, sdst = 1024, 20000
            commands.extend([0x22 + (int(row)<<8), allocate(x), dst, sdst, (kb<<16)+2,
                             kb*128, drs, es, 1])
            # Two different initial images distinguish all written bytes from holes.
            images = [np.full(32768, fill, "u1") for fill in (0, 255)]
            for img in images:
                qst(x, img, dst=dst, sdst=sdst, drs=drs, es=es, row_mode=row)
            cases.append((name, {int(a): int(images[0][a]) for a in np.flatnonzero(images[0]==images[1])}))
    if hsa:
        # Reuse case 05's exact data, this time with the full W8 DUP flag.
        commands.extend([0x821, pc12_src, 0x100001, 2048, 0, 0, 0, 0, 0])
        cases.append(("PC 12 同形状 · 单行 DUP", qact(pc12, dup=True)))
        act("PC 52 同形状 · 行列缩放和 DUP", rng.normal(size=(1, 2048)), 32,
            dup=True, stall=True, col=rng.normal(size=2048), rs=np.array([-.375]))
        act("PC 63 同形状 · 6 块和 DUP", rng.normal(size=(1, 768)), 48, dup=True)
        # Keep the original scenario numbers and reuse scenario 11's data
        # around the 1024 x 8 FP32 row-buffer boundary.
        special = np.zeros((2, 128), "f")
        special[0, :4] = [np.inf, -np.inf, 1, -0.]
        special[1, :4] = [np.nan, 1, -1, 0]
        special[:, 32] = 2.
        special[:, 64] = np.finfo("f").max
        special[:, 96] = np.nextafter(np.float32(0), np.float32(1))
        special_src = allocate(special)
        if cursor > len(tmem)-129:
            raise ValueError("No space for final TMEM boundary test")
        src = cursor = len(tmem)-129
        boundary = rng.normal(size=128).astype("f")
        boundary[-1] = 16
        act("末字 32767 · 仅行缩放", boundary, 127, rs=np.array([.125]), stall=True)
        # Reuse a complete source row. The peak in the second half must still
        # determine the scale for HALF, even though only 64 codes are stored.
        for name, half in [("V 转置写 · 最后一个字节", False), ("ROW HALF · 整行定尺度", True)]:
            dst, sdst = 1024+127, 20000
            commands.extend([0x122 + (int(half)<<9), src, dst, sdst, 0x10001, 128, 1, 128, 1])
            image = np.zeros(32768, "u1")
            qst(boundary, image, dst=dst, sdst=sdst, drs=1, es=128, half=half)
            addresses = [dst+128*i for i in range(64 if half else 128)] + list(range(sdst, sdst+4))
            cases.append((name, {a: int(image[a]) for a in addresses}))
        for kb in (63, 64, 65):
            cols = kb*128
            commands.extend([0x21, long_src, (kb << 16)+1, cols, 0, 0, 0, 0, 1])
            cases.append((f"缓冲边界 · {kb} 块", qact(tmem[long_src:long_src+cols])))
        commands.extend([0x21, special_src, 0x10002, 128, 0, 0, 0, 0, 0])
        cases.append(("特殊值 · Inf、NaN 和非规格化数", qact(special)))
        # V at positions 127 and 128: split into two one-row stores, retaining
        # the previous tile. The next tile begins 128 x 128 bytes later.
        for pos, address in [(127, 1024+127), (128, 1024+128*128)]:
            offset = long_src + (pos-127)*128
            scale = 40960 + 4*pos
            commands.extend([0x122, offset, address, scale, 0x10001, 128, 1, 128, 1])
            img = np.full(65536, 0xA5, "u1")
            qst(tmem[offset:offset+128], img, dst=address, sdst=scale, drs=1, es=128)
            dests = [address+i*128 for i in range(128)] + list(range(scale, scale+4))
            cases.append((f"V 跨 tile · 位置 {pos}", {a: int(img[a]) for a in dests}))
    np.savetxt(out/"inputs.mem", tmem.view("u4"), fmt="%08x")
    if not 0 <= seed <= 0xffff or len(commands) > 1022:
        raise ValueError("Invalid replay seed or program size")
    np.savetxt(out/"commands.mem", [len(cases), *commands, *([0]*(1022-len(commands))), seed], fmt="%08x")
    return cases


def simulate(out, joint, bindir, count, hsa=False):
    sources = ["vpu/otpu_fp.sv", "vpu/otpu_fpipe.sv", "top/otpu_pkg.sv",
               "tech/generic/otpu_tech_ram.sv", "vpu/otpu_quant.sv"]
    if joint:
        sources.append("mem/otpu_actram.sv")
    flags = ["-d", "WITH_ACT"] if joint else []
    if hsa:
        flags += ["-d", "HSA_QUANT_TEST", "-i", TB]
        unit = "hsa_quant_actram" if joint else "hsa_quant"
        sources = []
        for line in (ROOT/f"rtl/filelists/{unit}.f").read_text(encoding="utf8").splitlines():
            item = line.strip()
            if item.startswith("+incdir+"):
                flags += ["-i", ROOT/item.removeprefix("+incdir+")]
            elif item and not item.startswith("//"):
                sources.append(ROOT/item)
    for tool, args in [
        ("xvlog", ["--sv", *flags, *[RTL/s for s in sources], TB/"tb_quant.sv"]),
        ("xelab", ["-debug", "typical", "-timescale", "1ns/1ps", "work.tb_quant", "-s", "quant_sim"]),
        ("xsim", ["quant_sim", "-wdb", "wave.wdb", "-tclbatch", (TB/"run.tcl").as_posix()]),
    ]:
        log = out/(tool+".txt")
        cmd = [str(bindir/(tool+".bat")), *map(str, args)]
        with log.open("wb") as f:
            proc = subprocess.run(cmd, cwd=out, stdout=f, stderr=subprocess.STDOUT, timeout=300)
        output = log.read_text(errors="replace")
        if proc.returncode or "ERROR:" in output:
            raise RuntimeError(f"{log}\n{output[-1500:]}")
        if tool == "xsim":
            required = {f"QUANT_COMPLETE cases={count}"}
            if hsa and count == 26:
                required.update({"PASS q8 primitive", "PASS command guards", "PASS reset and relaunch"})
                required.update(f"PASS QACT cancel phase {i}" for i in range(3))
            missing = required.difference(output.splitlines())
            if missing:
                raise RuntimeError(f"{log}: missing {sorted(missing)}\n{output[-1500:]}")
        print(tool, "OK", out)


def verify(out, joint, cases, hsa=False, seed=0, *, make_html=True):
    def records(name):
        with (out/name).open() as f:
            data = list(csv.DictReader(f))
        if any(not 1 <= int(r["case"]) <= len(cases) for r in data):
            raise ValueError(f"Unexpected scenario in {name}")
        return data

    logs = [records(n) for n in ("cycles.csv", "writes.csv", "readback.csv", "qst.csv")]
    events = records("handshakes.csv") if hsa else []
    summary = []
    for number, (name, golden) in enumerate(cases, 1):
        cycles, writes, reads, stores = [[r for r in log if int(r["case"]) == number] for log in logs]
        def check(condition, msg):
            if not condition:
                raise ValueError(f"case {number}: {msg}")
        start, = [int(r["ns"]) for r in cycles if r["start"]=="1" and r["rdy"]=="1"]
        done, = [int(r["ns"]) for r in cycles if r["done"]=="1"]
        pauses = sum(r["gnt"]=="0" for r in cycles)
        if hsa:
            edges = [r for r in events if int(r["case"]) == number]
            check(len(edges)==len(cycles), "missing handshake samples")
            pauses = sum(r["step"]=="0" for r in edges)
            if not seed and len(cases) == 26 and number in (6, 16):
                check(any(r["held"]=="1" and r["step"]=="1" for r in edges), "missing held response")
        item = dict(case=number, name=name, start_ns=start, done_sample_ns=done,
                    stalls=pauses, writes=len(writes), scales=0, qst_bytes=0,
                    blocks=len(reads), first_read_ns=reads[0]["sample_ns"] if reads else "",
                    cycles=(done-start)//10, last_write_ns="", drain_cycles="")
        if isinstance(golden, dict):
            check(not writes and not reads and stores, "unexpected ACT output or missing QST")
            actual = {}
            for r in stores:
                mask, word = int(r["mask"], 16), int(r["data"], 16)
                check(0 < mask <= 15, "bad byte mask")
                for lane in range(4):
                    if mask & (1<<lane):
                        addr = int(r["word_addr"])*4+lane
                        check(addr not in actual, f"repeated byte {addr}")
                        actual[addr] = (word >> (lane*8)) & 255
            for addr in sorted(actual.keys() | golden.keys()):
                check(actual.get(addr) == golden.get(addr),
                      f"QST byte {addr:#x}: expected {golden.get(addr)}, got {actual.get(addr)}")
            last_store = int(stores[-1]["ns"])
            item.update(last_write_ns=last_store, drain_cycles=(done-last_store)//10)
            if hsa:
                check(len(stores)==sum(r["accepted"]=="1" for r in edges), "SW accept count")
                check(any(r["sw_req"]=="1" and r["sw_rdy"]=="0" for r in edges), "missing SW stall")
                if number == 12 and not seed:
                    check(any(r["sw_req"]=="1" and r["sw_rdy"]=="0" and r["wr_idle"]=="1"
                              and int(stores[-2]["ns"])<int(r["ns"])<last_store for r in edges),
                          "missing blocked tail")
                if not seed:
                    check(done >= last_store+210 and all(r["wr_idle"]=="0" for r in edges
                          if last_store <= int(r["ns"]) <= last_store+200), "early QST completion")
            else:
                if not seed:
                    check(last_store+50 <= done, "QST done before drain")
                check(any(r["a_want"]=="1" and r["gnt"]=="0" for r in cycles), "missing backpressure")
            item["qst_bytes"] = len(actual)
        else:
            check(not stores and len(writes)*8 == golden.q.size, "QACT write count")
            if hsa:
                passes = 2 if golden.q.shape[1] > 1024*8 else 1
                count = sum(int(r["src_mask"],16).bit_count() for r in edges if r["gnt"]=="1")
                check(count == golden.q.size*passes, "unexpected TMEM read count")
            for i, w in enumerate(writes):
                row, offset = divmod(i*8, golden.q.shape[1])
                check(int(w["row"])==row and int(w["idx"])==128*golden.ab+offset and
                      w["mask"].lower()=="ff" and int(w["dup"])==golden.dup and
                      int(w["off"])==len(golden.q), f"ACT address/control at {w['ns']}")
                want = golden.q[row, offset:offset+8].tobytes()
                got = bytes.fromhex(w["data"])[::-1]
                if got != want:
                    lane = next(i for i in range(8) if got[i] != want[i])
                    raise ValueError(f"case {number} at {w['ns']} ns, row {row}, block "
                                     f"{golden.ab+offset//128}, offset {offset}, lane {lane}: "
                                     f"expected {want[lane]:02x}, got {got[lane]:02x}")
                check(int(w["swe"])==(offset%128==0), "scale strobe")
                if offset%128==0:
                    k = offset//128
                    check(int(w["srow"])==row and int(w["block"])==golden.ab+k and
                          int(w["scale"],16)==int(golden.records[row,k]), f"scale at {w['ns']}")
                    item["scales"] += 1
            last = int(writes[-1]["ns"])
            item["last_write_ns"] = last
            check(done == last+20, "QACT done must be sampled at t+2")
            if joint:
                expected = {(row,b): (codes.tobytes(), scale) for row,b,codes,scale in golden.blocks()}
                check(int(reads[0]["sample_ns"]) == last+(50 if hsa else 41), "first read timing")
                check(next(int(r["ns"]) for r in cycles if r["r_use"]=="1")==last+40, "first use timing")
                for r in reads:
                    key = int(r["row"]), int(r["block"])
                    check(expected.pop(key, None)==(bytes.fromhex(r["data"])[::-1],int(r["scale"],16)),
                          f"ACT read mismatch at {key}")
                check(not expected, "missing read")
            else:
                check(not reads, "unexpected RAM read")
        summary.append(item)
        print(f"PASS {number:02} {name}")
    with (out/"summary.csv").open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(summary[0]))
        writer.writeheader()
        writer.writerows(summary)
    for waveform in ("wave.wdb", "wave.vcd"):
        if not (out/waveform).stat().st_size:
            raise ValueError("Missing waveform")
    if not seed and make_html:
        make_report(out, joint, summary, logs, events)
    return summary


def make_report(out, joint, summary, logs, events):
    hsa = bool(events)
    cycles, writes, reads, stores = logs
    first = [r for r in writes if r["case"] == "1"]
    tail = [r for r in cycles if r["case"] == "1" and int(r["ns"]) >= int(first[-1]["ns"])][:5]
    mode = "06　QUANT + ACT RAM" if joint else "05　QUANT"
    total = sum(s["qst_bytes"] for s in summary)
    extra = f"{len(reads)} 个完整块读回" if joint else f"{total:,} 个 QST 有效字节"
    if hsa and joint:
        extra += f" · {total:,} 个 QST 有效字节"
    heading = "从 QUANT 写出，到 ACT RAM 读回" if joint else "从 FP32 输入到 INT8 量化结果"
    if joint:
        labels = [("ns","时刻 / ns"), ("act_we","量化写使能"), ("we_i","第一级"),
                  ("we_h","第二级"), ("commit_col0","RAM 写提交"), ("done","完成通知"),
                  ("r_use","实际取用")]
        grid = ""
        for key, title in labels:
            grid += f"<tr><th>{title}</th>"
            for r in tail:
                style = ' class="on"' if key != "ns" and int(r[key],16) else ""
                grid += f'<td{style}>{r[key].upper()}</td>'
            grid += "</tr>"
        scale = reads[0]["scale"].upper()
        detail = f"""<p>从场景 01 的最后一笔写入开始看。每一列是一次时钟上升沿采样到的信号，绿色表示有效。前面连续写入的请求也在流水线中。</p>
        <div><table>{grid}</table></div>
        <p>done 在 895 ns 上升沿后变高，下一上升沿采样到 1。915 ns 最后一次写入落入 RAM。测试平台在 925 ns 模拟 MXU 读取，{reads[0]['sample_ns']} ns 检查全部码与尺度。读回的尺度为 <code>{scale}</code>。</p>"""
    else:
        grid = ""
        for r in first[::4]:
            n = int(r["idx"])
            q = int.from_bytes(bytes.fromhex(r["data"][-2:]), "little", signed=True)
            grid += f'<tr><td>{n}～{n+31}</td><td>{r["ns"]}</td><td>{r["data"].upper()}</td><td>{q}</td></tr>'
        detail = f"""<p>场景 01 的 128 个输入依次为 32 个 1、32 个 −0.25、32 个 0.0625 和 32 个 0。每个有效写周期输出 8 个码。下表各取一组的第一笔写。</p>
        <div><table><tr><th>元素编号</th><th>上升沿 / ns</th><th>act_data</th><th>单个有符号码</th></tr>{grid}</table></div>
        <p>块首一次性输出尺度 <code>{first[0]['scale'].upper()}</code>。最低 32 位是行尺度，其余字节从低到高给出偏移 0、2、4、0。第一组和第三组的码相同，第三组恢复时还要除以 16。</p>"""
    sections = ""
    for item in summary:
        idx = item["case"]
        group = [r for r in (stores if item["qst_bytes"] else reads if joint else writes)
                 if int(r["case"]) == idx]
        if item["qst_bytes"]:
            columns = "上升沿 ns", "字地址", "掩码", "写总线（十六进制）"
            fields = ("ns", "word_addr", "mask", "data")
            count = f'{item["qst_bytes"]} 有效字节'
        elif joint:
            columns = "采样 ns", "行", "块", "低 64 位", "尺度"
            fields = ("sample_ns", "row", "block", "data", "scale")
            count = f'{len(group)} 块'
        else:
            columns = "上升沿 ns", "行", "码偏移", "写数据", "有效尺度"
            fields = ("ns", "row", "idx", "data", "scale")
            count = f'{len(group)} 次写入'
        table = "<tr>"+"".join(f"<th>{c}</th>" for c in columns)+"</tr>"
        for r in (group if len(group)<=8 else group[:4]+group[-4:]):
            vals = [r[k][-16:].upper() if k != "scale" or r.get("swe")!="0" else "—" for k in fields]
            table += "<tr>"+"".join(f"<td>{v}</td>" for v in vals)+"</tr>"
        sections += f"""<details><summary><b>{idx:02}</b> {item['name']} <small>{count}　通过</small></summary>
        <p>命令采样 {item['start_ns']} ns　·　完成采样 {item['done_sample_ns']} ns　·　暂停 {item['stalls']} 拍</p>
        <div><table>{table}</table></div></details>"""
    links = ["summary.csv","cycles.csv","writes.csv","readback.csv" if joint else "qst.csv",
             "wave.wdb","wave.vcd","xsim.txt"]
    if hsa:
        links += ["handshakes.csv"] + (["qst.csv"] if joint else [])
        def samples(rows, signals):
            head = "".join(f"<th>{s}</th>" for s in signals)
            body = ""
            for row in rows:
                body += f"<tr><td>{row['ns']}</td>"
                for key in signals:
                    style = ' class="on"' if row[key]=="1" else ""
                    body += f'<td{style}>{row[key]}</td>'
                body += "</tr>"
            return f"<div><table><tr><th>采样 ns</th>{head}</tr>{body}</table></div>"

        read = [r for r in events if r["case"]=="6"]
        stop = next(i for i,r in enumerate(read) if r["step"]=="0")
        detail += f"""<h2>06　读到一半暂停，上一拍的数据怎么办？</h2>
        <p>与场景 05 使用同一行输入。reading 表示有读请求，gnt 表示 TMEM 授权。
        表格逐拍展示首次暂停，held 表示暂存中有数据，step 表示量化流水线可以前进。</p>
        {samples(read[stop-1:stop+4], ['reading','gnt','held','step'])}
        <p>第 1 拍的请求获得授权。第 2 拍返回数据时，新请求被拒，QUANT 保存返回值。
        第 4 拍 held 和 step 同时为 1，流水线取走暂存的数据，同时新请求获得授权。
        全程暂停 {summary[5]['stalls']} 拍，写出的 2048 个码和 16 条尺度与场景 05 一致。</p>"""
        last = int([r for r in stores if r["case"]=="12"][-1]["ns"])
        done = summary[11]["done_sample_ns"]
        drain = [{**e, "done": c["done"]} for e,c in zip(events, cycles)
                 if e["case"]=="12" and int(e["ns"]) in (last-10,last,last+200,last+210,done)]
        detail += f"""<h2>12　最后一笔写入什么时候才算完成？</h2>
        <p>以下选取 5 个关键上升沿，时间有跳跃。sw_req 和 sw_rdy 同时为 1 时，前端接收一笔写入，记为 accepted。</p>
        {samples(drain, ['sw_req','sw_rdy','accepted','wr_idle','done'])}
        <p>第一行虽然外部已空，最后一笔仍在 QUANT 内。{last} ns 前端接收这笔写入后，测试台再延迟 20 拍。
        {last+210} ns 首次采到排空，{done} ns 采到完成。QST 场景仅统计已接收的写入。
        测试台模拟前端，未连接 DDR。非法命令、复位和重启检查见 xsim.txt。</p>"""
    values = dict(TARGET="HSA-Omni-ACC · B" if hsa else "OpenTPU",
                  MODE=mode, HEADING=heading, DETAIL=detail, CASES=sections,
                  TOTAL=f"{len(summary)} 个场景全部通过", DATE=datetime.now().strftime("%Y-%m-%d %H:%M"),
                  DESCRIPTION=f"{len(writes):,} 笔 QACT 写入 · {sum(x['scales'] for x in summary)} 条尺度 · {extra}",
                  LINKS="　".join(f'<a href="{link}">{link}</a>' for link in links),
                  NOTE="测试平台模拟 MXU，逐块比较读回的 128 个码和 64 位尺度，包含 DUP 副本。"
                  if joint else "检查 QUANT 输出。QST 以字节掩码还原目标地址和有效数据，未连接实际 DDR。")
    page = (TB/"report.html").read_text(encoding="utf8")
    for key, value in values.items():
        page = page.replace("@"+key+"@", value)
    (out/"report.html").write_text(page, encoding="utf8")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--bin", type=Path, default=Path("D:/Xilinx/Vivado/2018.3/bin"))
    parser.add_argument("--hsa", action="store_true", help="Run non-scaffold B QUANT with 32K TMEM")
    parser.add_argument("--step", type=int, choices=[5, 6])
    parser.add_argument("--paired", type=lambda s: int(s, 0), metavar="SEED",
                        help="Replay both joint designs using the same nonzero 16-bit seed")
    parser.add_argument("--out", type=Path, default=ROOT/"output")
    args = parser.parse_args()
    if args.paired is not None:
        if args.step or args.hsa or not 1 <= args.paired <= 0xffff:
            parser.error("--paired runs both joint designs and needs a seed from 1 to 65535")
        if __package__:
            from .compare_quant_runs import compare_pair
        else:
            from compare_quant_runs import compare_pair
        root = args.out.resolve()/f"paired-{args.paired:04x}"
        for hsa in (False, True):
            out = root/("hsa" if hsa else "opentpu")
            out.mkdir(exist_ok=True, parents=True)
            # Feed the exact same B command file and 32K-word data to the raw core.
            cases = prepare(out, joint=True, hsa=True, seed=args.paired)
            simulate(out, True, args.bin.resolve(), len(cases), hsa)
            verify(out, True, cases, hsa, args.paired)
        compare_pair(root, args.paired)
        return
    for step in ([args.step] if args.step else [5, 6]):
        joint = step == 6
        out = args.out.resolve()/(("hsa-" if args.hsa else "") + ("quant-actram" if joint else "quant"))
        out.mkdir(exist_ok=True, parents=True)
        (out/"report.html").write_text("Incomplete. See logs.", encoding="utf8")
        cases = prepare(out, joint, args.hsa)
        simulate(out, joint, args.bin.resolve(), len(cases), args.hsa)
        verify(out, joint, cases, args.hsa)


if __name__ == "__main__":
    main()
