"""Offline text-only path using the pinned Omni checkpoint, no second model."""
import os, sys, time, json, types, hashlib, pathlib
from pathlib import Path
import scipy.linalg
import torch, transformers
from safetensors import safe_open
from transformers import TokenizersBackend
from peft import LoraConfig, get_peft_model, PeftModel
ROOT=Path(os.environ['CAMPUS_MODEL_DIR'])
def load():
    assert torch.cuda.is_available() and torch.cuda.is_bf16_supported()
    torch.manual_seed(421)
    print(torch.cuda.get_device_name(),torch.__version__,transformers.__version__,flush=True)
    manifest_path = Path(os.environ["CAMPUS_MODEL_MANIFEST"])
    manifest = json.loads(manifest_path.read_text(encoding="utf8"))["files"]
    required = {"configuration_lfm3.py", "modeling_lfm3.py", "config.json", "tokenizer.json"}
    if not required.issubset(manifest):
        raise ValueError("Missing text model files in manifest")
    for name in manifest:
        if name.endswith(('.py','.json','.jinja')):
            assert hashlib.sha256((ROOT/name).read_bytes()).hexdigest()==manifest[name]['sha256']
    pkg=types.ModuleType("campus_lfm3")
    pkg.__path__=[str(ROOT)]
    sys.modules[pkg.__name__]=pkg
    from campus_lfm3.configuration_lfm3 import Lfm3Config
    from campus_lfm3.modeling_lfm3 import Lfm3ForCausalLM
    cfg=Lfm3Config(**json.loads((ROOT/'config.json').read_text(encoding='utf8'))['text_config'])
    cfg._attn_implementation='sdpa'
    tok=TokenizersBackend.from_pretrained(str(ROOT),local_files_only=True)
    assert tok.eos_token_id==cfg.eos_token_id
    with torch.device('meta'):
        llm=Lfm3ForCausalLM(cfg)
    with safe_open(str(ROOT/'model.safetensors'),framework='pt',device='cpu') as f:
        state={k.replace('model.language_model.', 'model.',1):f.get_tensor(k) for k in f.keys() if k.startswith('model.language_model.')}
        assert cfg.tie_word_embeddings and 'lm_head.weight' not in f.keys()
        state['lm_head.weight']=state['model.embed_tokens.weight']
        print('state',len(state),list(state)[:2],[k for k in state if '.layers.2.' in k][:14], flush=True)
        llm.load_state_dict(state,strict=True,assign=True)
    llm.tie_weights()
    print('meta buffers', [n for n,b in llm.named_buffers() if b.is_meta])
    if any(b.is_meta for b in llm.buffers()):
        llm.model.rotary_emb = type(llm.model.rotary_emb)(cfg)
    assert not any(b.is_meta for b in llm.buffers())
    llm.to('cuda').eval()
    assert llm.lm_head.weight.data_ptr()==llm.model.embed_tokens.weight.data_ptr()
    print('loaded text weights',sum(p.numel() for p in llm.parameters()),torch.cuda.memory_allocated()//2**20,flush=True)
    return llm,tok

def wrap(model,targets=('q_proj','v_proj'),rank=8):
    cfg=LoraConfig(r=rank,lora_alpha=rank*2,lora_dropout=0.0,bias='none',task_type='CAUSAL_LM',target_modules=list(targets))
    m=get_peft_model(model,cfg)
    m.print_trainable_parameters()
    return m

def encode(tok,messages):
    text=tok.apply_chat_template(messages,tokenize=False,add_generation_prompt=True)
    return tok.encode(text,add_special_tokens=False)
