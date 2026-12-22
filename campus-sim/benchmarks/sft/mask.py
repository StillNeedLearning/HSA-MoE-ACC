"""Static B-neutral token branches built from advertised signatures, no user text or answer lookup."""
import json
from pathlib import Path
from collections import defaultdict
import torch
from transformers import LogitsProcessor
def graph(t,schema_path="tools.json"):
    schema=json.loads(Path(schema_path).read_text(encoding='utf8'))
    edges=[]
    def node():
        edges.append(defaultdict(set))
        return len(edges)-1
    def path(start,text,end=None):
        ids=t.encode(text,add_special_tokens=False)
        assert t.decode(ids,skip_special_tokens=False,clean_up_tokenization_spaces=False)==text
        if end is None:end=node()
        for j,tok in enumerate(ids):
            n=end if j==len(ids)-1 else node()
            edges[start][tok].add(n)
            start=n
        return end
    root=node()
    done=node()
    refuse=node()
    path(root,'UNKNOWN',refuse)
    path(root,'<tool_call>\n<function=UNKNOWN>\n</function>\n</tool_call>',refuse)
    edges[refuse][t.eos_token_id].add(done)
    for i in range(8):
        prefix=path(root,'<tool_call>\n<function=')
        nxt=node()
        for name,sch in schema.items():
            if name=='UNKNOWN':continue
            s=path(prefix,name+'>\n')
            for key,field in sch['properties'].items():
                start=path(s,'<parameter='+key+'>\n')
                end=node()
                if key=='sites':
                    pos=path(start,'["')
                    for j in range(field['maxItems']):
                        last=node()
                        for site in field['items']['enum']:
                            path(pos,site,last)
                        path(last,'"]\n',end)
                        if j+1<field['maxItems']:pos=path(last,'", "')
                else:
                    for cand in field['enum']:path(start,cand+'\n',end)
                s=path(end,'</parameter>\n')
            path(s,'</function>\n</tool_call>',nxt)
        edges[nxt][t.eos_token_id].add(done)
        if i<7:root=path(nxt,'\n\n')
    return edges,done
def step(edges,current,token):
    nxt={z for v in current for z in edges[v].get(token,())}
    if not nxt: raise ValueError((current,token))
    return nxt
def make(t,schema_path="tools.json"):
    edges,done=graph(t,schema_path)
    class StaticMask(LogitsProcessor):
        def __init__(self,offset):
            self.offset=offset
            self.state={0}
        def __call__(self,input_ids,scores):
            assert len(input_ids)==1
            if input_ids.shape[1]>self.offset:
                self.state=step(edges,self.state,input_ids[0,-1].item())
            options=sorted({tok for n in self.state for tok in edges[n]})
            if not options:raise ValueError("empty choice")
            result=torch.full_like(scores,-float("inf"))
            result[:,options]=scores[:,options]
            return result
    return StaticMask
def trace(t,edges,done,answer):
    state={0}; flags=[]
    for token in answer:
        flags.append(len({k for s in state for k in edges[s]})>1)
        state=step(edges,state,token)
    if done not in state:raise ValueError('unfinished answer')
    return flags
