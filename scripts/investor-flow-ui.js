/* MY Stock Room investor net buying (shares) over 5, 20 and 60 sessions, display-only.
   Never changes Trading Score, ranking, or any pricing data.
   Data: data/investor-flow/0..9.json (60 sessions, scripts/update_sector_flow.mjs). If those files cannot be read,
   the 5-session data/investor-flow.json is shown instead. */
const INVESTOR_FLOW_URL='data/investor-flow.json';
const FLOW_DAYS=5;
let investorFlowData=null,investorFlowPromise=null;
async function srLoadInvestorFlowCache(){
  if(investorFlowPromise)return investorFlowPromise;
  investorFlowPromise=srFetchJson(INVESTOR_FLOW_URL+'?v='+Date.now())
    .then(v=>{investorFlowData=v?.meta&&v?.items?v:{meta:{},items:{}};return investorFlowData})
    .catch(err=>{console.warn('Investor flow unavailable',err);investorFlowData={meta:{},items:{}};return investorFlowData});
  return investorFlowPromise;
}
function srFlowStock(code){
  const c=String(code||'').split('.')[0].padStart(6,'0');
  if(!/^[0-9]{6}$/.test(c))return null;
  const meta=investorFlowData?.meta||{},raw=investorFlowData?.items?.[c];
  if(meta.unit!=='shares'||!meta.market_date||meta.market_date!==stockUniverseMeta?.as_of||
    !raw||raw.stale||raw.unit!=='shares'||!Array.isArray(raw.rows))return null;
  const rows=raw.rows.filter(r=>/^[0-9]{4}-[0-9]{2}-[0-9]{2}$/.test(String(r.date))&&r.date<=meta.market_date)
    .sort((a,b)=>a.date.localeCompare(b.date)).slice(-FLOW_DAYS);
  if(!rows.length)return null;
  return{code:c,rows,asOf:rows.at(-1).date,marketAsOf:meta.market_date,
    lagged:rows.at(-1).date<meta.market_date,source:raw.source||meta.source||'확인 필요'};
}
function srFlowSum(flow,kind){
  if(!flow||flow.rows.length<FLOW_DAYS)return null;
  if(flow.rows.some(r=>r[kind]==null||!Number.isSafeInteger(Number(r[kind]))))return null;
  return flow.rows.reduce((a,r)=>a+Number(r[kind]),0);
}
function srFlowSignClass(n){return n==null?'flow-neutral':n>0?'flow-pos':n<0?'flow-neg':'flow-neutral'}
function srFlowNumber(n){
  if(n==null||!Number.isFinite(Number(n)))return '—';
  const abs=Math.abs(Number(n));
  const label=abs>=1e8?(abs/1e8).toLocaleString('ko-KR',{maximumFractionDigits:2})+'억주':abs>=10000?(abs/10000).toLocaleString('ko-KR',{maximumFractionDigits:abs>=1e7?0:abs>=1e6?1:2})+'만주':Math.round(abs).toLocaleString('ko-KR')+'주';
  return(n>0?'+':n<0?'−':'')+label;
}
function srFlowExactNumber(n){
  return n==null?'자료 없음':(n>0?'+':n<0?'−':'')+Math.abs(n).toLocaleString('ko-KR')+'주';
}
function srFlowSourceLink(flow,code){
  const c=String(code||'').split('.')[0].padStart(6,'0');
  if(flow?.source?.startsWith('KIS investor'))
    return '<a href="https://apiportal.koreainvestment.com/" target="_blank" rel="noopener noreferrer">KIS 데이터 안내 ↗</a>';
  if(flow?.source?.startsWith('KRX user-authorized'))
    return '<a href="https://data.krx.co.kr/" target="_blank" rel="noopener noreferrer">KRX 데이터 안내 ↗</a>';
  return /^[0-9]{6}$/.test(c)
    ?'<a href="https://finance.naver.com/item/frgn.naver?code='+c+'" target="_blank" rel="noopener noreferrer">수급 원자료 확인 ↗</a>':'';
}
function srFlowMini(code){
  const flow=srFlowStock(code);
  if(!flow||flow.rows.length<FLOW_DAYS)
    return '<div class="flow-mini flow-mini-empty"><strong>5D 자료 미확인</strong><small>최근 5거래일 수급 조회 대기</small></div>';
  const actors=[['foreign','외국인'],['institution','기관'],['individual','개인']];
  return '<div class="flow-mini" aria-label="최근 5거래일 투자자별 순매수 수량">'+
    '<div class="flow-mini-grid">'+actors.map(([key,name])=>{
      const n=srFlowSum(flow,key);
      return '<div class="flow-mini-item" title="'+srEsc(name+' · '+srFlowExactNumber(n))+'">'+
        '<span class="flow-mini-name">'+name+'</span>'+
        '<strong class="flow-mini-value '+srFlowSignClass(n)+'">'+srFlowNumber(n)+'</strong></div>';
    }).join('')+'</div>'+
    '<div class="flow-mini-date">수급 '+srEsc(flow.asOf)+(flow.lagged?' · 종가 기준일과 다름':'')+'</div></div>';
}
function srFlowAxisLabel(n){
  if(!Number.isFinite(n))return '—';
  const v=Math.abs(n),f=(x,u)=>x.toLocaleString('ko-KR',{maximumFractionDigits:2})+u;
  return (n<0?'−':'')+(v>=1e8?f(v/1e8,'억'):v>=10000?f(v/10000,'만'):f(v,''));
}

/* ---- 5·20·60 sessions ---- */
const FLOW_PERIODS=[5,20,60];
const FLOW_ACTORS=[['foreign','외국인','#3F71C9'],['institution','기관','#0B9A88'],['individual','개인','#D99139']];
const FLOW_RAW='https://raw.githubusercontent.com/inthezeka/stock-research-auto/main/';
const flowLongFiles={};
let flowPeriod=20,flowView=null,flowResize=null;
function srFlowCode(code){const c=String(code||'').split('.')[0].padStart(6,'0');return /^[0-9A-Z]{6}$/.test(c)?c:''}
/* The collector commits without a deploy, so the copy on Pages can be older than the repository. */
function srLoadFlowLong(c){
  const file='data/investor-flow/'+parseInt(c[4],36)%10+'.json';
  const get=async u=>{
    try{const r=await fetch(u+'?v='+Math.floor(Date.now()/6e4),{cache:'no-store',signal:AbortSignal.timeout(8000)});const d=r.ok?await r.json():null;
      return d?.unit==='shares'&&Array.isArray(d.days)&&d.items?d:null}catch(e){return null}
  };
  return flowLongFiles[file]??=Promise.all([get(FLOW_RAW+file),get(file)]).then(([a,b])=>{
    const d=a&&b?(b.asof>a.asof?b:a):a||b;
    if(!d)delete flowLongFiles[file];
    return d;
  });
}
function srFlowLong(d,c){
  const a=d?.items?.[c];
  if(!Array.isArray(a)||!a.length)return null;
  const days=d.days.slice(-a.length);
  const rows=a.map((v,i)=>v===0?{date:days[i],foreign:0,institution:0,individual:0,idle:true}
    :Array.isArray(v)?{date:days[i],foreign:v[0],institution:v[1],individual:v[2]}
    :{date:days[i],foreign:null,institution:null,individual:null});
  while(rows.length&&rows.at(-1).foreign==null)rows.pop();
  if(!rows.length)return null;
  return{code:c,rows,asOf:rows.at(-1).date,stage:rows.at(-1).date===d.asof?d.stage:'settled',newly:a.length<d.days.length,
    events:d.ev?.[c]||[],source:'네이버 증권 투자자별 매매동향',long:true};
}
function srFlowTotal(flow,n,key){
  const rows=flow.rows.slice(-n);
  return rows.length<n||rows.some(r=>r[key]==null)?null:rows.reduce((s,r)=>s+r[key],0);
}
function srFlowHas(flow,n){return flow.rows.length>=n}
function srFlowTicks(lo,hi){
  const raw=(hi-lo)/4||1,p=10**Math.floor(Math.log10(raw)),step=Math.max(1,[1,2,2.5,5,10].find(k=>k*p>=raw)*p),out=[];
  for(let v=Math.floor(lo/step)*step;v<hi+step*.999;v+=step)out.push(Math.round(v));
  return out;
}
function srFlowChart(flow,n,width){
  const rows=flow.rows.slice(-n);
  const series=FLOW_ACTORS.map(([key,name,color])=>{let t=0;return{key,name,color,values:[0,...rows.map(r=>t+=r[key])]}});
  const all=series.flatMap(s=>s.values),ticks=srFlowTicks(Math.min(...all),Math.max(...all)),lo=ticks[0],hi=ticks.at(-1);
  const small=width<560,H=small?250:310,x0=small?56:74,x1=width-(small?14:26),y0=14,y1=H-34;
  const x=i=>x0+(x1-x0)*i/n,y=v=>y1-(v-lo)/(hi-lo||1)*(y1-y0);
  const grid=ticks.map(v=>'<line x1="'+x0+'" x2="'+x1+'" y1="'+y(v).toFixed(1)+'" y2="'+y(v).toFixed(1)+'" stroke="'+(v===0?'#8D9DB2':'#E8EEF5')+'" stroke-width="'+(v===0?1.5:1)+'"'+(v===0?' stroke-dasharray="5 5"':'')+'/>'+
    '<text x="'+(x0-10)+'" y="'+(y(v)+4).toFixed(1)+'" text-anchor="end" fill="#5E7086" font-size="12">'+srFlowAxisLabel(v)+'</text>').join('');
  const want=n===5?5:small?4:n===20?7:10,gap=Math.max(1,Math.round((n-1)/(want-1))),marks=[];
  for(let i=n;i>=1;i-=gap)marks.push(i);
  const dates=marks.map(i=>'<text x="'+x(i).toFixed(1)+'" y="'+(H-10)+'" font-size="12.5" font-weight="650" text-anchor="'+(i===n&&n>5?'end':'middle')+'" fill="#5E7086">'+srEsc(rows[i-1].date.slice(5).replace('-','.'))+'</text>').join('');
  const lines=series.map(s=>'<polyline fill="none" stroke="'+s.color+'" stroke-width="'+(n===60?2.4:3)+'" stroke-linecap="round" stroke-linejoin="round" points="'+s.values.map((v,i)=>x(i).toFixed(1)+','+y(v).toFixed(1)).join(' ')+'"/>'+
    (n===5?s.values.slice(1).map((v,i)=>[v,i+1]):[[s.values[n],n]]).map(([v,i])=>'<circle cx="'+x(i).toFixed(1)+'" cy="'+y(v).toFixed(1)+'" r="4.2" stroke="'+s.color+'" stroke-width="2.5" fill="#FFF"/>').join('')).join('');
  const html='<svg class="flow-chart" width="'+width+'" height="'+H+'" viewBox="0 0 '+width+' '+H+'" tabindex="0" role="img" aria-label="'+srEsc('최근 '+n+'거래일 투자자별 누적 순매수 수량. '+series.map(s=>s.name+' '+srFlowNumber(s.values[n])).join(', '))+'">'+
    grid+lines+dates+'<g class="flow-cross" visibility="hidden"><line y1="'+y0+'" y2="'+y1+'" stroke="#5E7086" stroke-width="1"/>'+
    series.map(s=>'<circle r="4.6" stroke="#FFF" stroke-width="2" fill="'+s.color+'"/>').join('')+'</g></svg><div class="flow-tip" hidden></div>';
  return{html,rows,series,x,y,x0,x1,n,width};
}
function srFlowBindChart(box,c){
  const svg=box.querySelector('svg'),g=svg.querySelector('.flow-cross'),tip=box.querySelector('.flow-tip');
  let at=c.n;
  const hide=()=>{g.setAttribute('visibility','hidden');tip.hidden=true};
  const show=i=>{
    at=Math.min(c.n,Math.max(1,i));
    const r=c.rows[at-1],px=c.x(at);
    g.setAttribute('visibility','visible');
    const l=g.querySelector('line');l.setAttribute('x1',px);l.setAttribute('x2',px);
    g.querySelectorAll('circle').forEach((e,k)=>{e.setAttribute('cx',px);e.setAttribute('cy',c.y(c.series[k].values[at]))});
    tip.innerHTML='<b>'+srEsc(r.date.replaceAll('-','.'))+(r.idle?' · 거래 없음':'')+'</b><table><thead><tr><th></th><th>누적</th><th>당일</th></tr></thead><tbody>'+
      c.series.map(s=>'<tr><th><i style="background:'+s.color+'"></i>'+s.name+'</th><td>'+srFlowNumber(s.values[at])+'</td><td class="'+srFlowSignClass(r[s.key])+'">'+srFlowNumber(r[s.key])+'</td></tr>').join('')+'</tbody></table>';
    tip.hidden=false;
    const w=tip.offsetWidth,left=px+14+w>c.width?px-14-w:px+14;
    tip.style.left=Math.max(0,Math.min(c.width-w,left))+'px';
  };
  const move=e=>{const b=svg.getBoundingClientRect();show(Math.round(((e.clientX-b.left)*c.width/b.width-c.x0)/(c.x1-c.x0)*c.n))};
  svg.addEventListener('pointermove',move);svg.addEventListener('pointerdown',move);
  svg.addEventListener('pointerleave',hide);svg.addEventListener('blur',hide);
  svg.addEventListener('keydown',e=>{const d={ArrowLeft:-1,ArrowRight:1}[e.key];if(d){e.preventDefault();show(tip.hidden?c.n:at+d)}else if(e.key==='Escape')hide()});
}
function srFlowDrawChart(){
  const box=document.querySelector('#stockInvestorFlow .flow-chart-frame');
  if(!box||!flowView)return;
  const width=Math.floor(box.clientWidth);
  if(!width||box.dataset.w===String(width))return;
  box.dataset.w=width;
  const c=srFlowChart(flowView.flow,flowView.n,width);
  box.innerHTML=c.html;srFlowBindChart(box,c);
}
function srFlowDetails(flow,code){
  const link=srFlowSourceLink(flow,code);
  if(!flow||!srFlowHas(flow,5)){
    return '<div class="flow-detail flow-detail-empty">'+
      '<div class="flow-empty-icon" aria-hidden="true">↗</div><strong>투자자 수급 자료 확인 중</strong>'+
      '<p>검증된 5거래일 데이터가 없으면 임의의 수치를 표시하지 않습니다.</p>'+
      '<div class="flow-source">'+link+'</div></div>';
  }
  const usable=FLOW_PERIODS.filter(p=>srFlowHas(flow,p)),n=usable.includes(flowPeriod)?flowPeriod:usable.at(-1),rows=flow.rows.slice(-n);
  const why=p=>flow.long?(flow.newly?'상장 후 '+flow.rows.length+'거래일':'자료 '+flow.rows.length+'거래일'):'20일·60일 자료를 불러오지 못했습니다';
  const seg='<div class="flow-seg" role="group" aria-label="수급 기간">'+FLOW_PERIODS.map(p=>'<button type="button" data-flow-n="'+p+'" aria-pressed="'+(p===n)+'"'+(usable.includes(p)?'':' disabled title="'+srEsc(why(p))+'"')+'>'+p+'일</button>').join('')+'</div>';
  const idle=rows.filter(r=>r.idle).length;
  const stats=FLOW_ACTORS.map(([key,name,color])=>{
    const v=srFlowTotal(flow,n,key),state=v==null?'일부 날짜 자료 없음':idle===n?'거래 없음':v>0?n+'일 누적 순매수':v<0?n+'일 누적 순매도':'매수·매도 균형';
    const rest=usable.filter(p=>p!==n).map(p=>{const w=srFlowTotal(flow,p,key);return '<span>'+p+'일 <b class="'+srFlowSignClass(w)+'" title="'+srEsc(srFlowExactNumber(w))+'">'+srFlowNumber(w)+'</b></span>'}).join('');
    return '<div class="flow-stat"><span class="flow-stat-name"><i style="background:'+color+'"></i>'+name+'</span>'+
      '<strong class="flow-stat-value '+srFlowSignClass(v)+'" title="'+srEsc(srFlowExactNumber(v))+'">'+srFlowNumber(v)+'</strong>'+
      '<span class="flow-stat-state">'+state+'</span>'+(rest?'<span class="flow-stat-rest">'+rest+'</span>':'')+'</div>';
  }).join('');
  const price=typeof stockUniverseMeta==='object'&&stockUniverseMeta?.as_of||'';
  const lag=price&&price!==flow.asOf?' · 주가 기준일은 '+srEsc(price):'';
  const ready=rows.every(r=>FLOW_ACTORS.every(([k])=>r[k]!=null));
  const notes=[];
  if(!usable.includes(60))notes.push(flow.long?(flow.newly?'상장 후 '+flow.rows.length+'거래일이라 더 긴 기간은 표시하지 않습니다.':'확인된 자료가 '+flow.rows.length+'거래일입니다.'):'20일·60일 자료를 불러오지 못해 5일만 표시합니다.');
  if(ready&&idle<n){
    const etc=-FLOW_ACTORS.reduce((s,[k])=>s+srFlowTotal(flow,n,k),0);
    notes.push('세 주체를 뺀 나머지(기타법인 등, 회사의 자사주 매입 포함)는 '+n+'일 동안 '+srFlowNumber(etc)+'입니다.');
  }
  if(idle)notes.push('이 기간에 거래가 없던 날 '+idle+'일이 포함됩니다.');
  for(const [d,m] of (flow.events||[]).filter(e=>e[0]>rows[0].date))
    notes.push(d.replaceAll('-','.')+' 주식 수 변경('+(m>1?m.toLocaleString('ko-KR')+'배':(1/m).toLocaleString('ko-KR',{maximumFractionDigits:2})+'주를 1주로')+')에 맞춰 이전 수량을 환산했습니다.');
  return '<div class="flow-detail">'+
    '<div class="flow-panel-heading"><div><p class="flow-eyebrow">INVESTOR FLOW · '+n+'D</p>'+
    '<h3 class="flow-panel-title">외국인 · 기관 · 개인</h3>'+
    '<div class="flow-date">'+srEsc(rows[0].date.replaceAll('-','.'))+' ~ '+srEsc(flow.asOf.replaceAll('-','.'))+(flow.stage==='preliminary'?' (당일 잠정)':'')+lag+'</div></div>'+seg+'</div>'+
    '<div class="flow-stats">'+stats+'</div>'+
    '<div class="flow-viz"><div class="flow-viz-heading"><div><h4>최근 '+n+'거래일 누적 수급 추이</h4>'+
    '<p>기간 시작점을 0으로 두고 매일의 순매수 수량을 더했습니다.</p></div>'+
    '<span class="flow-unit">단위 · 주</span></div>'+
    '<div class="flow-chart-legend">'+FLOW_ACTORS.map(a=>'<span class="flow-legend-item"><i style="background:'+a[2]+'"></i>'+a[1]+'</span>').join('')+'</div>'+
    (ready?'<div class="flow-chart-frame"></div>':'<div class="flow-viz-empty">일부 날짜의 수급 자료가 없어 추이를 그리지 않습니다.</div>')+'</div>'+
    (notes.length?'<div class="flow-notes">'+notes.map(t=>'<p>'+srEsc(t)+'</p>').join('')+'</div>':'')+
    '<div class="flow-foot"><span>출처: '+srEsc(flow.source)+' · 순매수 수량 기준</span>'+link+'</div></div>';
}
function srFlowPaint(el,flow,code){
  el.innerHTML=srFlowDetails(flow,code);
  const on=el.querySelector('[data-flow-n][aria-pressed=true]');
  flowView=on?{flow,n:+on.dataset.flowN}:null;
  el.querySelectorAll('[data-flow-n]').forEach(b=>b.addEventListener('click',()=>{
    flowPeriod=+b.dataset.flowN;srFlowPaint(el,flow,code);
    el.querySelector('[data-flow-n="'+flowPeriod+'"]')?.focus({preventScroll:true});
  }));
  srFlowDrawChart();
  if(!flowResize&&typeof ResizeObserver==='function'){flowResize=new ResizeObserver(()=>srFlowDrawChart());flowResize.observe(el)}
}
async function srRenderDeepDiveInvestorFlow(profile){
  const el=document.getElementById('stockInvestorFlow');if(!el)return;
  const code=profile?.stock_code||profile?.code||'',c=srFlowCode(code);
  if(el.dataset.code!==c){el.dataset.code=c;flowView=null;el.innerHTML='<div class="flow-viz-empty">수급 자료를 불러오는 중입니다.</div>'}
  const flow=c?srFlowLong(await srLoadFlowLong(c),c):null;
  if(el.dataset.code!==c)return;
  srFlowPaint(el,flow||srFlowStock(code),code);
}
