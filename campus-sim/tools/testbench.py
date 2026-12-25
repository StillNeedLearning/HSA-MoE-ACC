"""Run the sole frozen dispatch benchmark without starting any vehicle."""
import argparse
import asyncio
from collections import Counter
import getpass
import json
import os
from pathlib import Path
import statistics
import sys

import httpx
import model_config
from harness_v2 import inference
from parallel import Rejected
from harness_v2.native import Catalog

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'benchmarks/testbench'))
import protocol as tb


def score(c, row):
    if row['id'] != c['id'] or row['suite'] != tb.digest(json.loads((tb.ROOT/'freeze.json').read_text())):
        raise ValueError('结果与冻结题目不一致')
    view = tb.scene(c)
    choice, = row['choices']
    try:
        if row['engine'] == 'lfm3':
            decoded = Catalog(view).decode(choice)
        else:
            message = choice['message']
            if message.get('tool_calls'):
                raise Rejected('Unexpected tool call')
            decoded = inference.parse(message['content'], view.links, choice['finish_reason'])
    except (Rejected, KeyError, ValueError, TypeError, AttributeError):
        decoded = None
    if decoded != row['decision']:
        raise ValueError(f"{c['id']} 原始答卷与解析结果不一致")
    status = tb.grade(c, row['decision'])
    if status != row['status']:
        raise ValueError(f"{c['id']} 评分结果发生变化")
    return status


def report(cases, records):
    if len(records) != len(cases) or len({r['engine'] for r in records}) != 1:
        raise ValueError('需同一后端的完整结果')
    counts = Counter()
    for c, row in zip(cases, records, strict=True):
        counts[c['group'], score(c, row)] += 1
    for group in dict.fromkeys(c['group'] for c in cases):
        print(group, {k: n for (g, k), n in counts.items() if g == group})
    totals = Counter(row['status'] for row in records)
    times = sorted(row['metrics']['elapsed_ms'] for row in records)
    print(f"正确 {totals['good'] + totals['refused']}/{len(cases)}，错放 {totals['admitted']}，"
          f"请求 P50/P95 {statistics.median(times)}/{times[(95*len(times)-1)//100]} ms")


async def run(args, cases):
    local = args.command == 'lfm3'
    key = None
    if not local:
        if model_config.ENDPOINT != 'https://api.deepseek.com/chat/completions':
            raise ValueError('只允许 DeepSeek 官方地址')
        key = os.environ.pop('DEEPSEEK_API_KEY', '').strip() or getpass.getpass('DeepSeek API key: ').strip()
        if not key:
            raise SystemExit('缺少 API 密钥')
    suite = tb.digest(json.loads((tb.ROOT/'freeze.json').read_text()))
    def payload(c):
        view = tb.scene(c)
        packet = inference.request(view, c['text'], local)
        if args.command == 'audit':
            from audit import messages
            packet['messages'] = messages(view, c['text'])
        return packet

    def request_hash(c):
        return tb.digest(payload(c))
    output = args.path
    saved = {}
    if output.exists():
        for line in output.read_text().splitlines():
            r = json.loads(line)
            if r['id'] in saved or r['engine'] != args.command:
                raise ValueError('结果重复或后端不同')
            saved[r['id']] = r
    if len(saved) == len(cases):
        raise SystemExit('已有完整记录，请用 replay 复核或为新测指定新文件名')
    if not saved.keys() <= {c['id'] for c in cases}:
        raise ValueError('题号不匹配')
    for c in cases:
        if c['id'] in saved:
            r = saved[c['id']]
            score(c, r)
            if r['request_sha'] != request_hash(c):
                raise ValueError('输入已发生变化，请使用新的输出文件')
    output.parent.mkdir(exist_ok=True, parents=True)
    async with httpx.AsyncClient(timeout=180 if local else 45, trust_env=False) as http:
        with output.open('a', encoding='utf-8') as stream:
            async def ask(c):
                job = dict(engine=args.command, text=c['text'], metrics={})
                view = tb.scene(c)
                class Client:
                    async def post(self, *a, **kw):
                        try:
                            if args.command == 'audit':
                                kw['json'] = payload(c)
                            response = await http.post(*a, **kw)
                        except httpx.HTTPError as e:
                            raise RuntimeError(type(e).__name__) from None
                        if response.status_code != 200:
                            raise RuntimeError(f"HTTP {response.status_code}")
                        job['model'] = response.json().get('model')
                        return response
                try:
                    decision = await inference.infer(job, view, key, Client())
                except Rejected as e:
                    if not job['metrics']:
                        raise RuntimeError('API 响应不可用') from None
                    decision = None
                row = dict(id=c['id'], suite=suite, engine=args.command, model=job.get('model'),
                           request_sha=request_hash(c), metrics=job['metrics'],
                           choices=job['modelOutput']['choices'], decision=decision,
                           status=tb.grade(c, decision))
                stream.write(json.dumps(row, ensure_ascii=False)+'\n')
                stream.flush()
                saved[c['id']] = row
                if len(saved) % 20 == 0 or len(saved) == 1:
                    print(len(saved), row['model'], dict(Counter(r['status'] for r in saved.values())), flush=True)
            pending = [c for c in cases if c['id'] not in saved]
            if pending and not saved:
                await ask(pending.pop(0))
            width = 1 if local else 5
            for i in range(0, len(pending), width):
                batch = await asyncio.gather(*(ask(c) for c in pending[i:i+width]), return_exceptions=True)
                for result in batch:
                    if isinstance(result, BaseException):
                        raise result
    records = [saved[c['id']] for c in cases]
    report(cases, records)
    ordered = output.with_suffix('.jsonl.tmp')
    ordered.write_text(''.join(json.dumps(r, ensure_ascii=False)+'\n' for r in records))
    ordered.replace(output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['check', 'replay', 'deepseek', 'lfm3', 'audit'], nargs='?', default='check')
    parser.add_argument('path', type=Path, nargs='?')
    args = parser.parse_args()
    if tb.digest(json.loads((tb.ROOT/'freeze.json').read_text())) != (
            '99019641425963436142d99a129d11e02ea41a3e60db92313e442316f32b890d'):
        raise SystemExit('TB-240 冻结清单漂移，停止测试')
    cases = tb.verify()
    if args.command == 'check':
        return
    if not args.path:
        parser.error('请指定 JSONL 结果路径')
    if args.path.suffix != '.jsonl':
        parser.error('答卷文件扩展名应为 .jsonl')
    if args.command == 'replay':
        report(cases, [json.loads(line) for line in args.path.read_text().splitlines()])
    else:
        try:
            asyncio.run(run(args, cases))
        except RuntimeError as e:
            raise SystemExit(f'本次未完成，已收到的答卷已保存。{e}') from None


if __name__ == '__main__':
    main()
