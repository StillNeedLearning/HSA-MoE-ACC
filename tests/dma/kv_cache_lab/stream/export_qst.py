"""Optional original FP32 inputs of the QST producer. Uses the same L4 source."""
import sys
from pathlib import Path
import numpy as np
from common import LAB,HERE,need
sys.path.insert(0,str(LAB.parents[2]/'third_party/opentpu'))
import opentpu.fp32 as F

def export(source):
    a=np.load(source,allow_pickle=False)['v']
    v,s=F.quantize(a)
    need(a.shape==(513,4,128) and a.dtype==np.float32,'L4 shape')
    expected=b''.join(bytes.fromhex(x)[::-1] for x in (LAB/'data/incoming.hex').read_text().splitlines())
    need(v.tobytes()==expected,'QST input mismatch')
    for t in range(513):
        for h in range(4):
            yield s[t,h].tobytes()[::-1].hex()+a[t,h].tobytes()[::-1].hex()

if __name__=='__main__':
    target=Path(sys.argv[2]) if len(sys.argv)>2 else HERE/'qst.hex'
    target.write_text('\n'.join(export(sys.argv[1]))+'\n',encoding='ascii',newline='\n')
    print('Saved full FP32 L4 values and reference V scales.')
