
import {operators as op} from './lab.js'
export const host={
 tokenizer:['分词与模板','Tokenizer','字符串 → token ID','PC 按对话模板生成序列，按位置准备嵌入。','omni_web.py'],
 embedding:['文本嵌入','Text Embedding','ID → [1, 2048]','PC 读取词表中的一行，写入输入区。LM Head 使用打包后的输出权重。','isa_text.py · TextImage.inputs'],
 vision:['视觉编码','Vision Encoder','图像 → 视觉特征','PC 上运行图像编码分支，特征经投影后替换指定输入行。','vision_features.py'],
 audio:['语音编码','Audio Encoder','语音 → 音频特征','首期在 PC 处理音频，编码器内部不在语言指令轨迹内。','omni_web.py'],
 projector:['媒体投影','Media Projector','多模态特征 → [N, 2048]','在 PC 侧对齐语言主干维度并插入序列，PL 从统一输入区读入。','vision_features.py / omni_web.py'],
 sampling:['采样','Sampling','[128000] → token ID','此轨迹取全量 logits 的最大值，PC 将下一个 ID 转为输入行。','compare_reduced_isa.py · main'],
 audioOut:['音频输出','Audio Decoder','编码序列 → 波形','语音输出留在 PC 侧。当前文本样本没有音频解码轨迹。','omni_web.py']
}
for(const [k,[cn,en,shape,detail,source]] of Object.entries(host))op[k]={cn,en,shape,detail,source,state:'PC 运行时',precision:'取决于主机实现',tip:'先量化主机耗时和传输量，再判断是否迁移。'}
const tail=['outProj','postOpNorm','residual1','ffnNorm','gate','up','silu','mul','down','postFfnNorm','residual2']
export const kinds=type=>type==='conv'?['opNorm','inProj','split','bx','historyStore','historyLoad','conv','convGate',...tail]:
 ['opNorm','qProj','kProj','vProj','gateProj','qNorm','kNorm','ropeTable','ropeQ','ropeK','kv','qk','mask','softmax','pv','attnGate',...tail]
export const layerName=t=>({conv:'短卷积',full_attention:'全注意力',sliding_attention:'滑窗注意力'}[t]||'')
export const lid=i=>i<0?'IN':i===24?'OUT':'L'+String(i).padStart(2,'0')
export const lcolor=t=>t==='conv'?'teal':t==='full_attention'?'violet':'blue'
export const label=k=>({ropeQ:'RoPE · Q',ropeK:'RoPE · K',ropeTable:'cos / sin 装载',opNorm:'Operator RMSNorm',ffnNorm:'FFN RMSNorm',postOpNorm:'Post-Op RMSNorm',postFfnNorm:'Post-FFN RMSNorm',finalNorm:'Final RMSNorm',softmax:'Online Softmax',control:'控制指令',mul:'SwiGLU · 逐元素乘',down:'Down Projection',gate:'FFN Gate',up:'Up Projection',conv:'七抽头短卷积',historyLoad:'读取历史',historyStore:'写入历史',convGate:'C 门控',attnGate:'逐头门控',residual1:'Residual Add ①',residual2:'Residual Add ②'}[k]||op[k]?.en||k)
export function modelGraph(type,current){
 const conv=type==='conv', nodes=[], edges=[]
 const node=(k,x,y,w=125)=>nodes.push(`<g data-kind="${k}"><title>${op[k].cn} · ${op[k].shape}</title><rect x="${x-w/2}" y="${y-16}" width="${w}" height="32" rx="6" fill="${current===k?'var(--pale)':'var(--panel)'}" stroke="${current===k?'var(--accent)':'var(--grid)'}"/><text x="${x}" y="${y+5}" text-anchor="middle" fill="var(--ink)" font-size="13">${label(k)}</text></g>`)
 const e=(d,c='muted')=>edges.push(`<path d="${d}" stroke="var(--${c})" fill="none" stroke-width="1.4" marker-end="url(#arrow)"/>`)
 nodes.push('<text x="480" y="-24" font-size="13" text-anchor="middle" fill="var(--ink)">输入 x</text>');e('M480 -19V10');node('opNorm',480,26,170)
 if(conv){
   node('inProj',480,79,150);node('split',480,130,148);node('bx',380,181);node('historyStore',168,181);node('historyLoad',168,239);node('conv',380,239);node('convGate',480,301)
   e('M480 42V63');e('M480 95V114');e('M480 146V154H380V165');e('M317 181H231','teal');e('M380 197V223');e('M231 239H317','teal');e('M380 255V270H480V285');e('M554 130H665V301H543','violet')
 }else{
   for(const [i,k] of ['qProj','kProj','vProj','gateProj'].entries()){const x=155+i*220;node(k,x,85,156);e(`M480 42V56H${x}V69`)}
   for(const [i,k] of ['qNorm','kNorm'].entries()){const x=155+i*220;node(k,x,140);node(i?'ropeK':'ropeQ',x,194);e(`M${x} 101V124`);e(`M${x} 156V178`)}
   node('ropeTable',494,165,145);e('M422 165H266V194H218','teal');e('M481 181V194H438','teal')
   node('kv',505,247,155);node('qk',155,247);node('mask',155,301,144);node('softmax',375,301,146);node('pv',595,301,146);node('attnGate',480,358)
   e('M155 210V231');e('M375 210V221H461V231');e('M595 101V227H557V231');e('M427 247H218','teal');e('M155 263V285');e('M227 301H302');e('M448 301H522');e('M545 263V278H595V285','teal');e('M595 317V358H543');e('M815 101V328H480V342','violet')
 }
 const t=conv?358:415
 node('outProj',480,t,160);e(`M480 ${t-41}V${t-16}`)
 node('postOpNorm',480,t+53,160);node('residual1',480,t+106,160);node('ffnNorm',480,t+159,160)
 for(let i=0;i<3;i++)e(`M480 ${t+i*53+16}v21`)
 e(`M480 -13H36V${t+106}H400`,'blue')
 node('gate',295,t+211);node('up',660,t+211);node('silu',295,t+263);node('mul',480,t+263,160)
 e(`M480 ${t+175}v9H295v11`);e(`M480 ${t+175}v9H660v11`);e(`M295 ${t+227}v20`);e(`M358 ${t+263}H400`);e(`M660 ${t+227}v36H560`)
 for(const [i,k] of ['down','postFfnNorm','residual2'].entries()){node(k,480,t+316+i*53,174);e(`M480 ${t+279+i*53}v21`)}
 e(`M560 ${t+106}H897V${t+422}H567`,'blue')
 return `<svg viewBox="0 -45 940 ${t+495}"><defs><marker id="arrow" markerWidth="6" markerHeight="6" refX="5" refY="3" orient="auto"><path d="M0 0L6 3L0 6Z" fill="var(--muted)"/></marker></defs>${edges.join('')}${nodes.join('')}</svg>`
}
