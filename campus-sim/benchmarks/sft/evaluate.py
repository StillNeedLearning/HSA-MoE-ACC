"""One greedy call per prompt, no fallback. Writes only fully completed episodes."""
import sys,time,hashlib,json,os,threading
from pathlib import Path
from engine import load,encode,torch,PeftModel

def watchdog(deadline):
    def expire():
        time.sleep(max(0,deadline-time.time()))
        print('HARD TIME LIMIT',flush=True)
        os._exit(124)
    threading.Thread(target=expire,daemon=True).start()
def clock():
    torch.cuda.synchronize()
    return time.perf_counter()
def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def rows(path):
    return [json.loads(x) for x in Path(path).read_text(encoding="utf8").splitlines()]
def evaluate(m,t,source,stem,deadline,grammar=None):
    m.eval()
    output=Path(stem+'.jsonl')
    data=rows(source)
    if any('answer' in x for x in data):raise ValueError('Label in eval!')
    print(stem,'n',len(data),'input sha',sha(source),'suffix cap 192')
    prior=rows(output) if output.exists() else []
    assert [r['id'] for r in prior]==[r['id'] for r in data[:len(prior)]]
    assert all(r['source']==sha(source) for r in prior)
    with output.open('a',encoding='utf-8',newline='\n') as f,torch.inference_mode():
        for i,row in enumerate(data):
            if i<len(prior):continue
            if time.time()>deadline-30:
                print('paused by deadline');return False
            ids=encode(t,row['messages'])
            cap=min(192,1024-len(ids))
            assert cap>0
            x=torch.tensor([ids],device='cuda')
            params={} if grammar is None else {'logits_processor': [grammar(len(ids))]}
            st=clock()
            y=m.generate(input_ids=x,attention_mask=torch.ones_like(x),max_new_tokens=cap,
                         do_sample=False,use_cache=True,pad_token_id=t.pad_token_id,eos_token_id=t.eos_token_id,**params)
            elapsed=clock()-st
            out=y[0,len(ids):].tolist()
            end=out[-1]==t.eos_token_id
            raw=t.decode(out[:-1] if end else out,skip_special_tokens=False,clean_up_tokenization_spaces=False)
            result=dict(id=row['id'],source=sha(source),input_tokens=len(ids),tokens=out,stop=end,seconds=round(elapsed,4),raw=raw)
            f.write(json.dumps(result,ensure_ascii=False,separators=(',',':'))+'\n')
            f.flush()
            if i<2 or (i+1)%4==0:
                print(stem,i+1,len(ids),len(out),end,round(elapsed,2),ascii(raw[:100]),flush=True)
    print('completed',stem,sha(output),'gpu_peak_mb',torch.cuda.max_memory_allocated()//2**20)
    return True

if __name__=='__main__':
    source,stem,deadline,*opt=sys.argv[1:]
    deadline=int(deadline)
    watchdog(deadline)
    m,t=load()
    model_path=opt[0] if opt else '-'
    if model_path!='-':
        m=PeftModel.from_pretrained(m,model_path,is_trainable=False)
    mask=None
    if 'mask' in opt:
        from mask import make
        mask=make(t)
    if not evaluate(m,t,source,stem,deadline,mask):sys.exit(2)
