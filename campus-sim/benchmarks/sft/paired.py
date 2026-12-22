"""Fixed, never trained-on catalog transfer scenarios. Separate process per checkpoint."""
import sys, json, hashlib, time
from pathlib import Path
from engine import load,torch,PeftModel
from evaluate import evaluate,watchdog,sha
from mask import make
if __name__=='__main__':
    tag,source,deadline=sys.argv[1:]
    deadline=int(deadline)
    watchdog(deadline)
    if source!='-':
        print('adapter sha',sha(Path(source)/'adapter_model.safetensors'))
    m,t=load()
    if source!='-':
        m=PeftModel.from_pretrained(m,source,is_trainable=False)
    for k,p in [('hold','tools.json'),('rename','rename.tools.json')]:
        if not evaluate(m,t,k+'.input.jsonl',tag+'_'+k,deadline,make(t,p)):sys.exit(2)
