"""Regenerate the night run report from complete, atomic per-request files."""
from collections import Counter, defaultdict
import csv
import io
import json
from math import ceil
from statistics import median
from pathlib import Path

from night_data import OUT, now, write
from night_batch import rows_in


def read(path):
    return json.loads(path.read_text()) if path.exists() else {}


def mid(rows,k):
    values=[r[k] for r in rows if r.get(k) is not None]
    return median(values) if values else None


def stats(rows):
    if not rows:
        return {}
    lat=sorted(r['elapsed_ms'] for r in rows)
    rejected=[r for r in rows if not r['case']['expect']]
    moves=[r for r in rows if r['case']['expect']]
    return dict(n=len(rows), correct=sum(r['passed'] for r in rows),
                moves=len(moves),moves_ok=sum(r['passed'] for r in moves),
                reject=len(rejected),refused=sum(r['passed'] for r in rejected),
                intercepted=sum(r.get('error_stage') in ('parse','validate') for r in rows),
                transport=sum(r.get('error_stage')=='transport' for r in rows),
                false_accept=sum(bool(r['actual']) for r in rejected),
                wrong_actions=sum(bool(r['actual']) and not r['passed'] for r in rows),
                p50_ms=median(lat),p95_ms=lat[ceil(.95*len(rows))-1],
                **{k:mid(rows,k) for k in ('prompt_tokens','prefill_tokens','output_tokens','prefill_ms','decode_ms')})


def seconds(v):
    return '—' if v is None else f'{v/1000:.2f}'


def group_lines(name,rows):
    groups=defaultdict(list)
    for r in rows:
        groups[r['case']['group']].append(r)
    return ['|'+name+'|'+group+f"|{s['correct']}/{s['n']}|{s['false_accept']}|{seconds(s['p50_ms'])}|"
            for group,v in groups.items() if (s:=stats(v))]


def stability(name,rows):
    lines=[]
    sessions=defaultdict(list)
    for r in rows:
        sessions[r['session']].append(r)
    for session,items in sessions.items():
        window=min(100,len(items)//2)
        if not window:
            continue
        usage=[r['server_rss_kib']/1024 for r in items if r.get('server_rss_kib')]
        rss=f'{usage[0]:.0f} → {usage[-1]:.0f}，峰值 {max(usage):.0f} MiB' if usage else '无读数'
        lines.append(f"- {name} 进程批次 {session} 共 {len(items)} 次请求，首尾各 {window} 条的耗时中位数为 "
                     f"{seconds(mid(items[:window],'elapsed_ms'))} 和 {seconds(mid(items[-window:],'elapsed_ms'))} 秒。服务进程常驻内存 {rss}。")
    return lines


def render():
    status=read(OUT/'status.json')
    frozen=read(OUT/'frozen.json')
    end=read(OUT/'conclusion.json')
    report=['# 园区双机调度夜间实验','',f"更新于 {now()}（UTC）。计划在亚速尔当地 12 月 13 日 05:35 前收尾。"]
    if end:
        from verified_profile import recommended
        deployed=recommended() or 'baseline'
        report.extend(['',f"**独立验收结果**　冻结配置 `{end['profile']}`，验收状态 `{end['state']}`。"
                       f"按当前复核条件，下次启动控制台采用 `{deployed}`。已运行的控制台不会热切换。"])
        for label,key in [('基线','baseline'),('冻结方案','candidate')]:
            row=end.get(key)
            if row:
                report.append(f"- {label}答对 {row['correct']}/{row['n']}，错误放行 {row['false_accept']} 条，决策中位数 {seconds(row['median_ms'])} 秒。")
    elif frozen:
        report+=['',f"已冻结 `{frozen['profile']}`，正在进行最终验收。"]
    else:
        report+=['','**实验进行中**　目前尚未选定最终方案。只用开发集筛选，验收集不参与调优。']
    report+=['',f"最近状态为 `{status.get('state','准备')}`，进度见 [status.json](status.json)。",
             '','[方法和运行说明](README.md) · [详细统计](summary.json) · [逐题结果](results.csv) · [FPGA 工作量分析](../fpga/report.md)',
             '','## 各批次实测','',
             '每行独立统计。时间单位为秒，空缓存请求单列。输入、重算和输出为 token 数中位数。网络耗时和本地耗时不可直接换算硬件性能。',
             '','|批次|状态|正确|有效任务|主动拒绝|错误放行|校验拦截|传输错误|冷请求|P50|P95|输入|重算|输出|',
             '|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|']
    groups=[]
    soak=[]
    data={}
    raw=io.StringIO(newline='')
    writer=csv.writer(raw)
    writer.writerow(['batch','id','group','text','correct','expected','actual','error_stage','error','ms','prefill_ms','decode_ms','prefill_tokens','out_tokens','rss_kib'])
    def display(v):
        return '—' if v is None else f'{v:g}'
    for folder in sorted(f for f in OUT.iterdir() if f.is_dir() and ((f/'meta.json').exists() or f.name=='cloud-dev')):
        name=folder.name
        rows=rows_in(folder)
        cloud=name=='cloud-dev'
        failed=read(folder/'failed.json')
        state='中断' if failed else '完成' if (folder/'done.json').exists() or cloud and len(rows)==100 else '部分'
        s=stats(rows)
        cold=[read(f) for f in sorted(folder.glob('cold-*.json'))]
        first=mid(cold,'elapsed_ms')
        data[name]=dict(status=state,stats=s,cold_ms=first,failure=failed,meta=read(folder/'meta.json'))
        if not rows:
            report.append('|'+name+'|'+state+'|'+'—|'*12)
            continue
        report.append(f"|{name}|{state}|{s['correct']}/{s['n']}|{s['moves_ok']}/{s['moves']}|{s['refused']}/{s['reject']}|"
                      f"{s['false_accept']}|{s['intercepted']}|{s['transport']}|{seconds(first)}|{seconds(s['p50_ms'])}|"
                      f"{seconds(s['p95_ms'])}|{display(s['prompt_tokens'])}|{display(s['prefill_tokens'])}|{display(s['output_tokens'])}|")
        if name.startswith(('dev-','test-','cloud-')):
            groups.extend(group_lines(name,rows))
        if name in ('soak','restart-check'):
            soak.extend(stability(name,rows))
        if cloud:
            data[name]['usage']={k:sum(r.get(k) or 0 for r in rows) for k in ('prompt_tokens','output_tokens','cached_tokens')}
        for row in rows:
            c=row['case']
            writer.writerow([name,c['id'],c['group'],c['text'],row['passed'],
                json.dumps([c['expect'],*c.get('alternatives',[])],ensure_ascii=False),json.dumps(row['actual'],ensure_ascii=False),
                row.get('error_stage',''),row.get('error',''),row['elapsed_ms'],row.get('prefill_ms'),row.get('decode_ms'),
                row.get('prefill_tokens'),row.get('output_tokens'),row.get('server_rss_kib')])
    report+=['','错误放行表示应拒绝的指令产生了通过静态校验的非空派单。校验拦截包含格式和业务校验失败，两者均未向设备发出动作。'
              '分数包含传输失败，出现传输错误的批次不参加选型。','',
              '## 分组结果','','|批次|场景|正确|错误放行|P50 秒|','|---|---|---:|---:|---:|',*groups,
              '','## 长时间运行','',*(soak or ['暂无足够样本。']),
              '','重复运行使用打乱顺序的开发题，不能当作新的独立样本。内存变化包含模型页载入和前缀缓存，单次增长不能直接判定泄漏。','']
    write(OUT/'summary.json',data)
    write(OUT/'results.csv','\ufeff'+raw.getvalue())
    write(OUT/'report.md','\n'.join(report))


if __name__=='__main__':
    render()
