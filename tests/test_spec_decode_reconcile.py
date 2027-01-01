from tools.spec_decode.reconcile import *
from tools.spec_decode.lfm3_target import reduced_architecture,RandomWeights
from tools.spec_decode.workload import compare

def test_reference_and_boundaries():
    a=reduced_architecture()
    t=LFM3ISATarget(a,RandomWeights(a))
    p=[1,2,3,4,5,6]
    c=compare(t,RowsKernel(t,2),p,8)
    c.update(name='fixture',domain='fixture',max_new=8,prompt_ids=p)
    assert serial(t,json.loads(json.dumps(c)),[])['passed']
    rows=[]
    boundaries(t,1,rows.append)
    assert len(rows)==13
