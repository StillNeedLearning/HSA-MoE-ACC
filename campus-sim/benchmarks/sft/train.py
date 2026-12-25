"""Small, reproducible BF16+LoRA pilot. No dev labels are read. No device dispatch."""
import argparse, math, time, random, json
from pathlib import Path
from engine import torch, load, wrap, encode
from evaluate import watchdog, sha, rows, evaluate, clock
from mask import graph,trace,make

def tensors(t,path):
    edges,end=graph(t)
    data=[]
    for row in rows(path):
        head=encode(t,row['messages'])
        target=t.encode(row['answer'],add_special_tokens=False)+[t.eos_token_id]
        text=t.apply_chat_template(row['messages']+[dict(role='assistant',content=row['answer'])],
                                   tokenize=False,add_generation_prompt=False)
        combined=t.encode(text,add_special_tokens=False)
        assert combined[:len(head)+len(target)]==head+target,row['id']
        assert len(head)+len(target)<=1024
        flags=trace(t,edges,end,target)
        assert any(flags)
        data.append((row['id'],head,target,flags))
    print('train samples',len(data),'max input',max(len(x[1]) for x in data),
          'max total',max(len(x[1])+len(x[2]) for x in data),'answer tokens',sum(len(x[2]) for x in data),
          'choice tokens',sum(sum(x[3]) for x in data))
    return data

def run(a):
    watchdog(a.deadline)
    prefix=Path(a.name)
    if prefix.exists():raise ValueError('choose a new path for each training run')
    model,t=load()
    train=tensors(t,a.train)
    torch.manual_seed(a.seed)
    rng=random.Random(a.seed)
    assert len(train)%a.accum==0
    steps=a.epochs*len(train)//a.accum
    config=dict(**vars(a),sha256=sha(a.train),steps=steps,torch=torch.__version__,
                loss=a.reduction+' mean, assistant incl EOS only',alpha=a.rank*2,clip=1.0,weight_decay=0.0)
    prefix.mkdir()
    (prefix/'run.json').write_text(json.dumps(config,indent=2))
    print('setup',config)
    model=wrap(model,targets=a.targets.split(','),rank=a.rank)
    trainable=[p for p in model.parameters() if p.requires_grad]
    assert all('lora_' in n for n,p in model.named_parameters() if p.requires_grad)
    opt=torch.optim.AdamW(trainable,lr=a.lr,weight_decay=0.0)
    step=0
    if a.checkpoint:
        model.gradient_checkpointing_enable(gradient_checkpointing_kwargs={'use_reentrant':False})
    model.train()
    start=clock()
    with open(prefix/'metrics.jsonl','w',encoding='utf8') as f:
        for epoch in range(1,a.epochs+1):
            rng.shuffle(train)
            for i in range(0,len(train),a.accum):
                if time.time()>a.deadline-45:
                    model.save_pretrained(prefix/'partial',save_embedding_layers=False)
                    print('partial',step)
                    return
                step+=1
                lr=a.lr*min(1.,step/4)*(0.2+0.8*(1+math.cos(math.pi*step/steps))/2)
                opt.param_groups[0]['lr']=lr
                opt.zero_grad(set_to_none=True)
                losses=[]
                ntok=sum(len(item[2]) for item in train[i:i+a.accum])
                with torch.autocast(device_type='cuda',dtype=torch.bfloat16,cache_enabled=False):
                    for uid,head,tail,flags in train[i:i+a.accum]:
                        # logit at last input predicts the first target, and so on.
                        x=torch.tensor([head+tail[:-1]],device='cuda')
                        y=torch.tensor(tail,device='cuda')
                        keep=len(tail)
                        logits=model(input_ids=x,use_cache=False,logits_to_keep=keep).logits[0]
                        ce=torch.nn.functional.cross_entropy(logits.float(),y,reduction='none')
                        choices=torch.tensor(flags,dtype=torch.bool,device='cuda')
                        weights=1+(a.boost-1)*choices.float()
                        loss=(ce*weights).sum()/weights.sum()
                        losses.append((uid,loss.detach().item(),ce[choices].mean().detach().item()))
                        if a.reduction=='token':
                            assert a.boost==1
                            (loss*(keep/ntok)).backward()
                        else:
                            (loss/a.accum).backward()
                        del x,y,loss,logits,ce
                norm=torch.nn.utils.clip_grad_norm_(trainable,1.0,error_if_nonfinite=True).item()
                opt.step()
                record=dict(step=step,epoch=epoch,lr=lr,norm=norm,examples=losses,
                            seconds=round(clock()-start,3),peak_mib=torch.cuda.max_memory_allocated()//2**20)
                f.write(json.dumps(record)+'\n')
                f.flush()
                if step%5==0 or step==1:
                    print('train',step,epoch,round(sum(l[1] for l in losses)/a.accum,4),
                          'grad',round(norm,3),record['seconds'],record['peak_mib'],flush=True)
            model.save_pretrained(prefix/f'epoch{epoch}',safe_serialization=True,save_embedding_layers=False)
            print('epoch stored',epoch,step,flush=True)
    if a.checkpoint:model.gradient_checkpointing_disable()
    opt.zero_grad(set_to_none=True)
    del opt
    torch.cuda.empty_cache()
    for mode in a.assess.split(','):
        if mode=='none':break
        assert mode in ('mask','raw')
        proc=make(t) if mode=='mask' else None
        if not evaluate(model,t,a.dev,a.name+'_'+mode,a.deadline,proc):break

if __name__=='__main__':
    ap=argparse.ArgumentParser()
    ap.add_argument('name');ap.add_argument('deadline',type=int)
    ap.add_argument('--train',default='train.input.jsonl')
    ap.add_argument('--dev',default='dev.input.jsonl')
    ap.add_argument('--seed',type=int,default=421)
    ap.add_argument('--epochs',type=int,default=2)
    ap.add_argument('--accum',type=int,default=4)
    ap.add_argument('--rank',type=int,default=8)
    ap.add_argument('--lr',type=float,default=0.0002)
    ap.add_argument('--targets',default='q_proj,v_proj')
    ap.add_argument('--reduction',choices=['example','token'],default='example')
    ap.add_argument('--boost',type=float,default=1.)
    ap.add_argument('--checkpoint',action='store_true')
    ap.add_argument('--assess',default='mask,raw')
    run(ap.parse_args())
