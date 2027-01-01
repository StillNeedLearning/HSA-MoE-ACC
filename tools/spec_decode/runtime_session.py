"""Continuous ISA Verify with real team SDK + MockShellTransport commit.

Numerical compute is CPU ISA; DDR is a mock mirror. Never opens DevMemTransport.
This joins the control/commit paths without claiming board execution/coherency.
"""
import argparse
from dataclasses import asdict
import hashlib
import importlib.util
import json
from pathlib import Path
import sys

from .commit_protocol import CommitCoordinator, RoundIdentity, RuntimeCommitPort, make_lines
from .lfm3_target import ROOT, LFM3ISATarget, RandomWeights, reduced_architecture
from .multi_session import MultiSpecSession
from .rows import RowsKernel
from .session import NGramDraft
from .run_isa import ReferenceDraft
from .state_commit import publish_prefix


def team_sdk():
    name='_lsn_runtime_session_sdk'
    if name not in sys.modules:
        spec=importlib.util.spec_from_file_location(name,ROOT/'boards/zcu102/hsa_shell_runtime.py')
        module=importlib.util.module_from_spec(spec)
        sys.modules[name]=module
        spec.loader.exec_module(module)
    return sys.modules[name]


class MockRuntimeCommitter:
    backend_name='team-sdk-mock-ddr-verified-before-publication'

    def __init__(self, target, kernel, request='mock-session',epoch=0):
        self.epoch=epoch
        self.sdk=team_sdk()
        self.transport=self.sdk.MockShellTransport()
        self.runtime=self.sdk.HSAShellRuntime(self.transport,poll_s=.0001)
        self.runtime.preflight()
        self.port=RuntimeCommitPort(self.runtime,len(target.dram))
        self.target,self.kernel,self.request=target,kernel,request
        self.regions=tuple(target.B.state_regions(target.image))
        self.layout_hash=hashlib.sha256(json.dumps(self.regions).encode()).hexdigest()
        self.records=[]
        self.failed=False
        self.coordinator=None
        # Seed the mock committed state, retaining the entire lines for RMW.
        addresses=set()
        for base,size in self.regions:
            addresses.update(range(base&~63,(base+size+63)&~63,64))
        for address in sorted(addresses):
            self.runtime.write_ddr(address,target.dram[address:address+64].tobytes())

    def __call__(self,target,result,inputs,accepted):
        if self.failed or target is not self.target:
            raise RuntimeError('Commit backend poisoned or wrong target')
        if result.get('committed') or result['base_position']!=target.position or target.state_digest()!=result['base_state_sha256']:
            raise ValueError('Stale Verify result')
        if type(accepted) is not int or not 1<=accepted<=result['rows']:
            raise ValueError('Invalid prefix')
        program=self.kernel.programs[(target.position,result['rows'])]
        program_hash=hashlib.sha256(json.dumps([asdict(ins) for ins in program],sort_keys=True).encode()).hexdigest()
        identity=RoundIdentity(self.request,self.epoch,len(self.records),program_hash,self.layout_hash)
        prefix=result['prefix_states'][accepted-1]
        lines=make_lines(prefix['patches'],self.regions,self.port.capacity)
        coordinator=self.coordinator=CommitCoordinator(self.port,identity,target.position-1,result['rows'])
        try:
            # Mirror must equal the canonical prefix before any masked writes.
            for line in lines:
                if self.port.read(line.address,64)!=target.dram[line.address:line.address+64].tobytes():
                    raise IOError('Mock DDR mirror differs before commit')
            scores=result['logits'][accepted-1]
            pending=min(target.output_ids[i] for i,v in enumerate(scores) if v==scores.max())
            coordinator.decide(identity,accepted,pending,lines)
            receipt=coordinator.commit(identity)
            # Publish local records only after SDK has drained/read back every line.
            metrics=publish_prefix(target,result,inputs,accepted)
            self.records.append(receipt)
            return dict(metrics,runtime_commit=receipt)
        except Exception:
            self.failed=True
            # Local session restore cannot undo physical transport writes.
            # Backend remains unusable even if failure was after SDK completion.
            raise

    def close(self):
        self.runtime.close()


def probe():
    a=reduced_architecture()
    target=LFM3ISATarget(a,RandomWeights(a))
    kernel=RowsKernel(target,max_rows=2)
    prompt=[1,2,3,4,5,6]
    seed=target.prefill(prompt)
    initial=target.checkpoint()
    outputs=[seed]
    for _ in range(6):outputs.append(target.feed(outputs[-1],target.position))
    expected=list(target.records)
    cases=[]
    for reject in (None,0):
        target.restore(initial)
        committer=MockRuntimeCommitter(target,kernel,f'controlled-{reject}')
        try:
            session=MultiSpecSession(target,kernel,ReferenceDraft(prompt,outputs,a.vocab,reject),prompt,seed,committer=committer)
            actual=[seed]
            while len(actual)<len(outputs):
                actual.extend(session.advance(len(outputs)-len(actual),1).emitted_ids)
            if actual!=outputs or len(expected)!=len(target.records):raise AssertionError('Output/length differs')
            for x,y in zip(expected,target.records):
                for key in ('position','input_token','decision','logits_sha256','state_sha256'):
                    if x[key]!=y[key]:raise AssertionError(f'Serial mismatch {key}')
            for base,size in committer.regions:
                begin,end=base&~63,(base+size+63)&~63
                if committer.runtime.read_ddr(begin,end-begin)!=target.dram[begin:end].tobytes():
                    raise AssertionError('Final mock committed DDR differs')
            cases.append({'forced_reject_at':reject,'passed':True,'output_ids':actual,
                          'rounds':len(session.traces),'receipts':committer.records})
        finally:committer.close()
    return {'passed':True,'scope':'reduced random ISA compute + actual team SDK + mock DDR, no physical board',
            'cases':cases,'full_model':False,'hardware_performance':None}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    if args.output.exists():raise FileExistsError('Choose fresh evidence output')
    args.output.parent.mkdir(parents=True,exist_ok=True)
    report={'passed':False}
    try:report=probe()
    except Exception as exc:
        report['error']=f'{type(exc).__name__}: {exc}'
        raise
    finally:args.output.write_text(json.dumps(report,indent=2),encoding='utf-8')
    print('Continuous Runtime/Mock state commit passed',flush=True)


if __name__=='__main__':main()



def recover_mock_session(failed):
    """Rebuild a failed n-gram request in fresh mock DDR from published IDs."""
    old = failed.committer
    if not failed.failed or not isinstance(old, MockRuntimeCommitter) or not old.failed:
        raise ValueError("Expected a quarantined mock runtime")
    if type(failed.draft) is not NGramDraft:
        raise ValueError("Only stateless history n-gram recovery is supported")
    target = failed.target
    prefix = failed.published[:-1]
    digest = failed.traces[-1].state_digest if failed.traces else target.records[-1]["state_sha256"]
    if len(prefix) != target.position or failed.pending != failed.published[-1]:
        raise ValueError("Invalid committed prefix")
    old.close()
    target.reset()
    seed = target.prefill(prefix)
    if seed != failed.pending or target.state_digest() != digest:
        raise RuntimeError("Replayed prefix differs from trusted state")
    backend = MockRuntimeCommitter(target, failed.kernel, old.request, old.epoch + 1)
    return MultiSpecSession(target, failed.kernel, NGramDraft(failed.draft.max_ngram),
                            prefix, seed, failed.eos_ids, failed.last_input_pos, backend)
