"""Verify raw responses against TB-240 and export paired results. No inference."""
from collections import Counter, defaultdict
import argparse
from pathlib import Path
import csv
import json
from math import ceil
import statistics
from run import HERE, VERSIONS, SUITE, runner, bench, ARCHIVE, ROOT

tb = runner.tb
PASS = {'good', 'refused'}
LABEL = {'good': '正确派单', 'refused': '正确拒答', 'admitted': '错误放行',
         'false_refusal': '误拒', 'parse': '解析失败', 'blocked': '静态拦截'}


def checked(cases, path, interface):
    rows = list(map(json.loads, path.read_text().splitlines()))
    for case, row in zip(cases, rows, strict=True):
        expected = interface(tb.scene(case)).packet(case['text'])
        if (row['engine'] != 'lfm3' or row['model'] != expected['model']
                or row['request_sha'] != tb.digest(expected)):
            raise ValueError(f"{path.name} {case['id']} inconsistent request")
        runner.score(case, row)
    return rows


def status(row):
    return row['status'] in PASS


def change(a, b):
    return {(True, True): '均对', (False, False): '均错', (True, False): '退步',
            (False, True): '改对'}[status(a), status(b)]


def describe(result):
    if result['decision'] is None:
        msg = result['choices'][0]['message']
        return '未解析 ' + json.dumps(msg, ensure_ascii=False, separators=(',', ':'))
    if 'refusal' in result['decision']:
        return 'UNKNOWN'
    return ' + '.join(t['agent_id']+' '+t['tool']+' '+json.dumps(t['args'],ensure_ascii=False)
                      for t in result['decision']['tasks'])


def timing(rows):
    ms = [r['metrics']['elapsed_ms'] for r in rows]
    times = sorted(ms[1:])
    metrics = {k: round(statistics.median(r['metrics'][k] for r in rows[1:]), 2) for k in
               ('prompt_tokens','recomputed_tokens','completion_tokens','decode_tps')}
    return dict(first_ms=ms[0], warm_p50_ms=statistics.median(times),
                warm_p95_ms=times[ceil(.95*len(times))-1], all_p50_ms=statistics.median(ms),
                all_p95_ms=sorted(ms)[ceil(.95*len(ms))-1], total_ms=sum(ms), **metrics)


def compare(out):
    if tb.digest(json.loads((tb.ROOT/'freeze.json').read_text())) != SUITE:
        raise ValueError('TB-240 freeze mismatch')
    cases = tb.verify()
    config = json.loads((out/'settings.json').read_text())
    for file in [HERE/'run.py', ARCHIVE/'candidate.py', ROOT/'tools/harness_v2/native.py',
                 ROOT/'tools/harness_v2/inference.py', ROOT/'tools/testbench.py']:
        if bench.digest(file) != config['sha256'][file.name]:
            raise ValueError(f'Unexpected version of {file.name}')
    records = {version:checked(cases, out/(version+'.jsonl'), interface)
               for version,interface in VERSIONS.items()}
    a,b = records.values()
    summary = {}
    pairs = defaultdict(list)
    for i,c in enumerate(cases):
        pairs[c['text']].append(i)
    paired = [ids for ids in pairs.values() if len(ids)==2]
    for group in ['全卷','常用','状态','组合','拒答','可执行']:
        ids = [i for i,c in enumerate(cases) if group in ('全卷', c['group'])
               or (group == '可执行' and c['expect'])]
        entry = {'n':len(ids), 'paired':Counter(change(a[i],b[i]) for i in ids)}
        for version, rows in records.items():
            entry[version] = dict(correct=sum(status(rows[i]) for i in ids),
                                  counts=Counter(rows[i]['status'] for i in ids))
        summary[group] = entry
    summary['state_pair_both_correct'] = {k:sum(all(status(rows[i]) for i in ids) for ids in paired)
                                         for k,rows in records.items()}
    summary['state_pairs'] = len(paired)
    summary['timing'] = {k:timing(v) for k,v in records.items()}
    summary['changes'] = {key:[c['id'] for c,x,y in zip(cases,a,b) if change(x,y)==key]
                          for key in ('改对','退步')}
    with (out/'paired.csv').open('w',encoding='utf-8-sig',newline='') as f:
        w = csv.writer(f,lineterminator='\n')
        w.writerow(['题号','类别','原始指令','无人机电量%','小车电量%','MED8位置','已装货','变化',
                    'V2判分','候选判分','V2决策','候选决策','V2耗时ms','候选耗时ms','允许方案','拒答原因'])
        for c,x,y in zip(cases,a,b,strict=True):
            item,owner = c.get('onboard',('',''))
            w.writerow([c['id'], c['group'], c['text'], *c['battery'],
                        owner if item=='MED8' else c['med8'], (owner+' '+item).strip(), change(x,y),
                        LABEL[x['status']], LABEL[y['status']], describe(x), describe(y),
                        x['metrics']['elapsed_ms'],y['metrics']['elapsed_ms'],
                        ' 或 '.join(describe(dict(decision=tb.plan(t))) for t in
                                   [c['expect'], *c.get('alternatives',[])]), c.get('reason','')])
    (out/'summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2)+'\n')
    for k,v in summary.items():
        print(k,json.dumps(v,ensure_ascii=False))


if __name__=='__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('folder',type=Path,nargs='?',default=HERE)
    compare(parser.parse_args().folder)
