// Campus coordinates are ENU metres. Map labels, previews and traces share this projection.
const P=(x,y,z=0)=>[460+33*x+6.4*y,274+3.7*x-20*y-21*z]
const pts=a=>a.map(p=>P(...p).join(',')).join(' ')
const poly=(a,c)=>'<polygon points="'+pts(a)+'" fill="'+c+'"/>'
const rect=(x,y,w,h,c,rx=0)=>`<rect x="${x}" y="${y}" width="${w}" height="${h}" rx="${rx}" fill="${c}"/>`
const line=(a,b,color,w=1)=>`<line x1="${a[0]}" y1="${a[1]}" x2="${b[0]}" y2="${b[1]}" stroke="${color}" stroke-width="${w}"/>`
const at=(x,y,html)=>`<g transform="translate(${x} ${y})">${html}</g>`
const ground=html=>'<g transform="matrix(33 3.7 6.4 -20 460 274)">'+html+'</g>'
const shade='<defs><linearGradient id="lawn" x1="0" y1="0" x2="0.8" y2="1"><stop stop-color="#dcefe3"/><stop offset="1" stop-color="#c8e5d4"/></linearGradient><filter id="shadow" x="-45%" y="-70%" width="200%" height="280%"><feDropShadow dx="0" dy="2" stdDeviation="2.4" flood-color="#345972" flood-opacity=".2"/></filter><pattern id="grid" width="38" height="38" patternUnits="userSpaceOnUse"><path d="M0 0H38V38" fill="none" stroke="#bed7ca" stroke-width="1"/></pattern></defs>'
function block(x,y,w,d,z,h,colors){
  const [top,front,side]=colors, a=x-w/2,b=x+w/2,c=y-d/2,e=y+d/2,f=z+h
  return poly([[a,c,z],[a,c,f],[b,c,f],[b,c,z]],front)+poly([[a,c,z],[a,c,f],[a,e,f],[a,e,z]],side)+poly([[a,c,f],[a,e,f],[b,e,f],[b,c,f]],top)
}
function tower(){
  let out=block(0,9.25,1.1,1,0,.35,['#fff','#9ab0b9','#798d9d'])
  const [x,y]=P(0,9.25,.3)
  for(let i=0;i<5;i++){
    const a=13-i*1.9,b=a-1.9,k=y-12*i, c=i%2?'#f6fafc':'#e4604c'
    for(const j of [-1,1])out+=line([x+j*a,k],[x-j*b,k-12],c,2)+line([x+j*a,k],[x+j*b,k-12],c,3)
    out+=line([x-a,k],[x+a,k],c,2)
  }
  return out+at(x,y-61,'<path d="M0 4V-15M-12 0H12" stroke="#394e69" stroke-width="3"/><circle cy="-16" r="4" fill="#ef6547"/>'+rect(-15,-8,6,16,'#678298',2)+rect(9,-8,6,16,'#678298',2))
}
function building(x,y,w,d,h,kind=''){
  const accent=({med:'#f27773',zone:'#638fd1',dock:'#e4a458',service:'#8ea5bd'})[kind]||'#83aab8'
  const white=['#f8fbff','#e0e8f3','#b5c8da'],trim=['#fff','#b6c6d4','#9eafc3']
  let out=ground(rect(x-w/2-.38,y-d/2-.24,w+.52,d+.65,'#aec9c7',.2))
  out+=block(x,y,w,d,0,h,['#f1f7fc','#cddde8','#a7bed0'])
  const rows=h>1.9?3:2
  for(let j=0;j<rows;j++){
    let z=.22+j*(h-.18)/rows,t=(h-.4)/rows*.7
    out+=block(x,y,w+.04,d+.04,z,t,['#dbe6f4','#7397b2','#4f728f'])
    for(let i=0;i<w-.3;i+=.46){
      out+=block(x-w/2+i+.16,y-d/2-.034,.065,.04,z,t,white)
    }
    for(let i=0;i<d-.25;i+=.5)out+=block(x-w/2-.03,y-d/2+i+.12,.04,.055,z,t,trim)
    out+=block(x,y,w+.09,d+.09,z+t,.12,white)
  }
  out+=block(x,y-d/2,.58,.12,0,.73,['#fcfdff','#496985','#2e465c'])
  out+=block(x,y-d/2-.12,.89,.41,.73,.1,[accent,accent,'#8498b3'])
  out+=block(x,y,w+.18,d+.18,h,.18,white)+block(x,y,w-.16,d-.16,h+.18,.03,['#dce6ee','#cfdeea','#eef4fc'])
  if(kind==='med'){
    for(let [a,b] of [[1.37,.43],[.43,1.37]])out+=block(x,y,a,b,h+.22,.06,['#ee686a','#c94956','#c94956'])
  }else if(kind==='service'){
    for(let dx of [-.82,.82])for(let dy of [-.81,.81]){
      out+=block(x+dx,y+dy,1.27,1.26,h+.23,.25,trim)
      out+=at(...P(x+dx,y+dy,h+.5),'<ellipse rx="15" ry="10" fill="#96aec4"/><ellipse rx="11" ry="7" fill="none" stroke="#e2eef5" stroke-width="2"/><ellipse rx="4" ry="3" fill="#d2deed"/>')
    }
  }else{
    let nx=Math.max(1,Math.floor((w-.8)/.54)),ny=Math.min(3,Math.floor((d-.4)/.54))
    for(let i=0;i<nx;i++)for(let j=0;j<ny;j++)out+=block(x-w/2+.49+i*.54,y-d/2+.5+j*.54,.49,.49,h+.22,.09,['#6087ae','#36577a','#4a708e'])
    for(let i=0;i<(w>3?3:1);i++)out+=block(x+w/2-.49,y+d/2-.52-i*.64,.52,.49,h+.22,.23,white)
  }
  return out
}
function tree(x,y,k){
  return at(...P(x,y),`<g transform="scale(${k})"><ellipse cx="-6" cy="1" rx="13" ry="5" fill="#669d8040"/><path d="M0 -14V1" stroke="#678675" stroke-width="3"/><ellipse cy="-16" rx="10" ry="13" fill="#63ab8e"/><ellipse cx="2" cy="-19" rx="8" ry="10" fill="#82c4a1"/><ellipse cx="4" cy="-23" rx="5" ry="6" fill="#9dd6a6"/></g>`)
}
function base(layout){
  let out=shade+rect(-2200,-1700,4400,3400,'url(#lawn)')+rect(-2200,-1700,4400,3400,'url(#grid)')
  let paths=layout.roads.map(a=>'M'+a.map(p=>p.join(' ')).join('L')).join('')
  paths+='M-13 -10H13V10.8H-13Z M-13 0H-8 M8 0H13 M0 8V10.8 M0 -6V-10'
  let lawn=''
  for(let [x,y,w,h] of [[-5.4,-5.34,4.65,4.67],[-5.85,1,4.8,4.83],[.9,1,6.94,4.25],[.8,-5.66,5.35,4.23],[-4.4,7.3,3.42,2.6],[-4.8,-7.98,9.84,1.31]])lawn+=rect(x,y,w,h,'#badfc8',.4)
  for(let [color,w] of [['#b8cdd1',1.54],['#f6f9fa',1.45],['#bbcbd3',1.17]]){
    lawn+=`<path d="${paths}" stroke="${color}" stroke-width="${w}" fill="none" stroke-linejoin="round" stroke-linecap="round"/>`
  }
  lawn+=`<path d="${paths}" fill="none" stroke="#f6fafb" stroke-width=".052" stroke-dasharray=".34 .27"/>`
  for(let [x,y] of [[-3.9,0],[1,0],[0,-5],[-3,-6],[7,-2],[4,6],[-6,-3.9],[0,3.9]]){
    for(let j=-2;j<=2;j++)lawn+=Number.isInteger(y)&&y!==0&&x!=-3&&x!=4?rect(x-.48,y+j*.155,.96,.08,'#f6fafb'):rect(x+j*.155,y-.48,.08,.96,'#f6fafb')
  }
  lawn+='<circle r="1.38" fill="#8ea9ba" stroke="white" stroke-width=".09"/><circle r="1.1" stroke="#dceafa" stroke-width=".055" fill="none"/>'
  out+=ground(lawn)
  const objects=[]
  let seed=18
  function rand(){seed=(seed*16807)%2147483647;return seed/2147483647}
  function grove(x,y,w,d,n){
    for(let i=0;i<n;i++){
      const a=x+rand()*w,b=y+rand()*d
      objects.push([b,tree(a,b,.59+rand()*.68)])
    }
  }
  for(let x of [-16,10.8])grove(x,-12,5,25,92)
  for(let y of [-15,11.7])grove(-15,y,30,3.6,115)
  for(let a of [[-5.15,-5,3.7,.53,9],[-4.9,-1.6,3,.55,7],[-8.1,1.7,.95,2.7,6],[-5.2,7.6,3,1.5,8],[1.7,7.3,3,1.35,10],[9.56,2.75,.64,2.8,5],[-1.65,2,.6,2.5,5],[-8.8,-8.91,2,.58,4],[7.7,-9.16,2.6,.91,8],[-3.1,-7.64,6,.38,9],[1.4,1.76,.2,2,4],[-10.1,5.6,.35,3.4,6]])grove(...a)
  for(let b of [[-8,-2.18,2.3,2.25,1.8,'med'],[-4,4,3,3,1.9],[5,2.5,5,4,2.6],[3.5,-3.5,4,4,1.6,'service'],[8.35,7.2,2.7,2.3,2.2,'zone'],[9,-6.8,1.5,1.6,1.55],[-8.4,-6.65,2.9,2.55,2.6,'zone'],[9.52,0,1.44,2.4,1.52,'dock']])objects.push([b[1],building(...b)])
  objects.push([9,tower()])
  for(let i=0;i<3;i++){
    const x=-9.23+.63*i
    objects.push([6.51,block(x,6.51,.45,.49,0,1.25,['#fff','#effcf7','#7aa497'])+block(x,6.26,.3,.1,.56,.44,['#74c3a2','#229d70','#327267'])])
    objects.push([-2.8,block(9.25,-1.9-i*.63,1.3,.56,0,.48,i%2?['#ebaa6a','#cd7b44','#a86131']:['#75aace','#5586bd','#315b8c'])])
  }
  out+=objects.sort((a,b)=>b[0]-a[0]).map(a=>a[1]).join('')
  out+=at(...P(0,0),'<text fill="#f7fbff" text-anchor="middle" y="8" font-weight="700" font-size="22">H</text>')
  for(const zone of layout.noFly||[]){
    const [x,y]=zone.min_xy,[u,v]=zone.max_xy
    out+='<polygon points="'+pts([[x,y,2],[x,v,2],[u,v,2],[u,y,2]])+'" fill="#ffdbd4" fill-opacity=".86" stroke="#d35b46" stroke-width="2" stroke-dasharray="5 3"/>'
    out+=at(...P((x+u)/2,(y+v)/2,2),'<text text-anchor="middle" y="4" font-size="13" font-weight="700" fill="#ae3427">禁飞区</text>')
  }
  for(let [id,xy] of Object.entries(layout.sites)){
    let [x,y]=P(...xy)
    let dy=id==='BASE'?48:id==='TOWER'?-5:id==='ZONE_A'?-18:id==='MEDBAY'?-23:id==='DOCK'?22:-18
    if(id==='TOWER')x+=48
    let name=layout.names[id],w=16+name.length*15
    out+=at(x,y+dy,`<g data-site="${id}" filter="url(#shadow)"><rect x="${-w/2}" y="-14" width="${w}" height="28" fill="white" rx="7"/><text text-anchor="middle" font-size="15" font-weight="600" y="5" fill="#354661">${name}</text></g>`)
  }
  return out
}
export function initMap(layout,icon,select){
  const svg=document.querySelector('#scene')
  svg.innerHTML=base(layout)+'<g id="paths" pointer-events="none"></g><g id="markers"></g>'
  let scale=1,ox=0,oy=0,drag=null
  const render=()=>svg.setAttribute('viewBox',[460+ox-460/scale,270+oy-270/scale,920/scale,540/scale].join(' '))
  const zoom=f=>{scale=Math.max(.78,Math.min(3,scale*f));render()}
  document.querySelector('#plus').onclick=()=>zoom(1.22)
  document.querySelector('#minus').onclick=()=>zoom(1/1.22)
  document.querySelector('#reset').onclick=()=>{scale=1;ox=oy=0;render()}
  svg.onwheel=e=>{e.preventDefault();zoom(e.deltaY<0?1.1:1/1.1)}
  svg.onpointerdown=e=>{
    const hit=e.target.closest('[data-site],[data-device]')
    if(hit){select(hit.dataset);return}
    svg.setPointerCapture(e.pointerId)
    drag=[e.clientX,e.clientY,ox,oy]
  }
  svg.onpointermove=e=>{
    if(!drag)return
    let k=svg.getScreenCTM().a
    ox=Math.max(-385,Math.min(385,drag[2]-(e.clientX-drag[0])/k))
    oy=Math.max(-238,Math.min(238,drag[3]-(e.clientY-drag[1])/k));render()
  }
  svg.onlostpointercapture=()=>{drag=null}
  return function update(s){
    let paths='',markers=''
    for(const [id,dev] of Object.entries(s.devices)){
      const air=dev.profile.can_fly,c=air?'#235ef1':'#ed7919'
      const named=Object.values(s.devices).filter(v=>v.profile.can_fly===air).length>1
      const job=s.activeJobs?.find(j=>j.assigned?.includes(id)) || s.job
      for(let leg of job?.plans[id]||[]){
        paths+=`<polyline points="${pts(leg.points_m)}" fill="none" stroke="${c}" stroke-linecap="round" stroke-width="3.2" stroke-dasharray="6 7"/>`
      }
      const trace=job?.tracks[id]||[]
      if(trace.length>1)paths+=`<polyline points="${pts(trace)}" fill="none" stroke="${c}" stroke-width="3.7" stroke-linejoin="round"/>`
      if(!dev.position)continue
      const [x,y]=P(...dev.position),z=dev.position[2]*21
      const glyph=icon(air?'drone':'car')
      const label=named?at(0,-64,rect(-5-id.length*4,-10,10+id.length*8,18,'#253852',5)+'<text y="3" text-anchor="middle" fill="white" font-size="13">'+id+'</text>'):''
      markers+=at(x,y,`<g data-device="${id}">${label}<ellipse cy="${z}" rx="22" ry="13" fill="${c}" opacity=".22"/><path d="M0 0V${z}" stroke="${c}" stroke-width="2" stroke-dasharray="3 3"/><circle r="6" fill="${c}" stroke="white" stroke-width="2"/><g transform="translate(0 -31)" filter="url(#shadow)"><path d="M-8 15 0 26 8 15" fill="${c}"/><circle r="20" fill="${c}" stroke="white" stroke-width="2.5"/><g transform="translate(-12 -12)" stroke="white" stroke-width="1.9" fill="none" stroke-linecap="round" stroke-linejoin="round">${glyph}</g></g></g>`)
    }
    for(let [id,val] of [['paths',paths],['markers',markers]]){
      const group=document.querySelector('#'+id)
      if(group.cache!==val){group.innerHTML=val;group.cache=val}
    }
  }
}
