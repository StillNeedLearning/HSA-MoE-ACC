"""Export a readable side-by-side table from the two frozen reference runs."""
import csv
import json
from pathlib import Path

root = Path(__file__).resolve().parent
labels = dict(good='正确派单', refused='正确拒答', false_refusal='合法任务误拒',
              parse='格式错误', blocked='静态拦截', admitted='错误放行')


def records(name):
    with (root/name).open(encoding='utf-8') as stream:
        yield from map(json.loads, stream)


def describe(tasks):
    if not tasks:
        return 'UNKNOWN'
    return ' + '.join(' '.join([uid, tool, json.dumps(args, ensure_ascii=False)])
                      for uid, tool, args in tasks)


def main():
    rows = json.loads((root/'cases.json').read_text())
    with (root/'review.csv').open('w', encoding='utf-8-sig', newline='') as stream:
        writer = csv.writer(stream, lineterminator='\n')
        writer.writerow(['题号','原编号','分组','指令','无人机电量%','小车电量%','MED8初始位置',
                         '携带货物','可接受的完整方案','拒答依据','控制台输出','控制台判分','复核输出','复核判分'])
        for c, a, b in zip(rows, records('deepseek.jsonl'), records('audit.jsonl'), strict=True):
            if c['id'] != a['id'] or c['id'] != b['id']:
                raise ValueError(c['id'])
            expected = ' 或 '.join(describe(p) for p in [c['expect'], *c.get('alternatives', [])])
            cargo, uid = c.get('onboard', ('',''))
            fields = [c['id'], c['source'], c['group'], c['text'], *c['battery'],
                      uid if cargo == 'MED8' else c['med8'], ' '.join([uid,cargo]).strip(),
                      expected, c.get('reason', '')]
            for r in [a, b]:
                fields.extend([r['choices'][0]['message']['content'], labels[r['status']]])
            writer.writerow(fields)


if __name__ == '__main__':
    main()
