"""Optional one-time export of ACT blocks from A5a's layer4.npz. Only here is NumPy needed."""
from pathlib import Path
import numpy as np
import sys
from common import LAB,HERE,need
sys.path.insert(0,str(LAB.parents[2]/'third_party/opentpu'))
from opentpu import fp32 as F

def export(source):
    z=np.load(source,allow_pickle=False)
    codes,scales=F.quantize(z['v'])
    expected=b''.join(bytes.fromhex(x)[::-1] for x in (LAB/'data/incoming.hex').read_text().splitlines())
    need(codes.tobytes()==expected,'A5a V differs from saved input')
    # The same physical-slot order and FP32 quantizer as export_vectors.py.
    # Slots before the corpus starts are masked and get an exact zero.
    for t in range(513):
        slots=t-((t-np.arange(256))%256)
        valid=slots>=0
        hist=slots[valid]
        for lane in range(4):
            for h in range(4):
                q=z['q'][t,h*4+lane].astype(np.float64)
                k=z['k'][hist,h].astype(np.float64)
                score=(k@q)/np.sqrt(128.0)
                p=np.exp(score-score.max())
                x=np.zeros(256,dtype=np.float32)
                x[valid]=(p/p.sum())*scales[hist,h]
                a,s=F.quantize(x)
                for i in (0,128):
                    yield np.float32(s).tobytes()[::-1].hex()+a[i:i+128].tobytes()[::-1].hex()

if __name__=='__main__':
    data=list(export(sys.argv[1]))
    existing=(LAB/'data/act.hex').read_text().splitlines()
    for i,t in enumerate((256,255,257,512)):
        need(data[32*t:32*(t+1)]==existing[40*i+8:40*(i+1)],'legacy ACT mismatch')
    target=Path(sys.argv[2]) if len(sys.argv)>2 else HERE/'acts.hex'
    target.write_text('\n'.join(data)+'\n',encoding='ascii',newline='\n')
    print(len(data),'ACT blocks. Reproduced all 128 original Q-derived blocks.')
