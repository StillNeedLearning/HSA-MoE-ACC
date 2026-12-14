"""Adopt only a completed, verified local profile when a new console starts."""
import json
import os
from pathlib import Path


def eligible(reference, candidate, count):
    return (candidate['n']==reference['n']==count and
            candidate['correct']>=reference['correct'] and
            candidate['false_accept']<=reference['false_accept'] and
            candidate['wrong_actions']<=reference['wrong_actions'] and
            (candidate['correct']>reference['correct'] or
             candidate['median_ms']<=reference['median_ms']))


def recommended():
    if os.environ.get('CAMPUS_LFM3_BASELINE')=='1':
        return None
    folder=Path(__file__).resolve().parents[1]/'benchmarks/overnight'
    try:
        if not (folder/'conclusion.json').exists():
            return None
        def data(name):
            return json.loads((folder/name).read_text())
        result=data('conclusion.json')
        cfg=result['recommendation']
        if (not result['accepted'] or result['state']!='complete' or cfg in ('baseline','qwen')
                or data('status.json')['state']!='complete'):
            return None
        import night_run
        if cfg not in night_run.NAMES or data('frozen.json')['profile']!=cfg:
            return None
        if data('experiment.json')['sources']!=night_run.b.sources():
            return None
        for phase,count in [('dev',100),('test',50),('legacy',18)]:
            original=night_run.summary(phase+'-baseline')
            candidate=night_run.summary(phase+'-'+cfg)
            if not original or not candidate or not eligible(original,candidate,count):
                return None
            if phase=='legacy':
                def correct(profile):
                    rows=night_run.b.rows_in(folder/('legacy-'+profile))
                    return {r['case']['id'] for r in rows if r['passed']}
                if not correct('baseline')<=correct(cfg):
                    return None
        return cfg
    except (OSError,AttributeError,ImportError,ValueError,KeyError,TypeError):
        return None
