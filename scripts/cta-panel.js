// FLOW 06 is read-only: no input to FLOW 05, the trading rules or rankings.
(()=>{
'use strict';
const root=document.getElementById('cta'),body=document.getElementById('cta-content');
if(!root||!body)return;
const style=document.createElement('style');
style.textContent=`
#cta{color:var(--navy,#0b1f3a);font-size:14px;line-height:1.52;min-width:0;word-break:keep-all;overflow-wrap:anywhere;font-variant-numeric:tabular-nums;container-type:inline-size}
#cta *{box-sizing:border-box}#cta .ct-head,#cta .ct-row,#cta .ct-band{display:flex;align-items:center;gap:6px 12px;flex-wrap:wrap;justify-content:space-between}
#cta h2,#cta h3,#cta h4,#cta p{margin:0;letter-spacing:-.025em;line-height:1.46}#cta h2{font-size:clamp(20px,1.6vw,25px);font-weight:800}#cta h2 span{font-size:.84em;letter-spacing:.02em;color:var(--blue,#1769e0);margin-right:8px}
#cta .ct-pill{font-weight:750;font-size:12px;border-radius:14px;padding:4px 10px;background:#eef2f7;color:#40536f}#cta .ct-pill{border-radius:7px;font-size:13px;display:inline-block}
#cta .ct-band{margin:19px 0 9px;gap:8px 15px}#cta h3{display:flex;align-items:center;gap:8px;flex-wrap:wrap;font-size:16px;font-weight:800}#cta h3>span{padding:3px 6px;border-radius:5px;background:#e4efff;color:#1457af;font-size:11px;letter-spacing:.06em}#cta .ct-am h3>span{background:#e0f3f2;color:#096761}
#cta .ct-duo{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:14px}#cta .ct-box{padding:15px 17px;border:1px solid #dce6f3;border-radius:14px;min-width:0;background:#f8faff;box-shadow:none}
#cta h4{font-size:16px;font-weight:800}#cta .ct-date,#cta .ct-note,#cta .ct-chart-label,#cta .ct-foot,#cta .ct-sub{color:#51647e;font-size:12px;letter-spacing:-.01em;font-weight:500}#cta .ct-note{margin-top:6px;line-height:1.6}#cta .ct-date{margin-left:6px;white-space:nowrap}
#cta .ct-summary{font-size:14px;font-weight:700;margin:8px 0 9px;color:#293f5e}#cta .ct-levels{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:6px}
#cta .ct-level{background:white;border:1px solid #dfe7f3;border-radius:8px;padding:7px 8px;font-size:12px;color:#4e617b;text-align:center;min-width:0}#cta .ct-level b{font-size:14px;color:var(--navy);display:block;margin:2px 0}#cta .ct-level strong{font-size:12px;font-weight:750}
#cta .ct-pos{color:#b32938}#cta .ct-neg{color:#1659b6}#cta .ct-pill.ct-pos{color:#a62834;background:#ffe9e9}#cta .ct-pill.ct-neg{color:#164d9b;background:#e1ebff}#cta .ct-stale{background:#fff0d3;color:#815006;border-radius:6px;padding:3px 7px;font-size:12px;font-weight:700}
#cta .ct-stats{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:6px;margin:11px 0 5px}#cta .ct-stats>div{border-left:1px solid #dce4ef;padding-left:12px;min-width:0}#cta .ct-stats>div:first-child{padding-left:0;border:0}#cta .ct-stats span{display:block;color:#53637a;font-size:12px}#cta .ct-stats b{display:block;font-size:clamp(15px,1.15vw,19px);letter-spacing:-.035em;line-height:1.45}#cta .ct-small{display:block;font-size:12px;font-weight:650}
#cta .ct-divider{border-top:1px solid #dce5f0;margin-top:10px;padding-top:9px}#cta .ct-oi{display:flex;flex-wrap:wrap;gap:3px 14px;margin:4px 0;font-size:13px}#cta .ct-oi b{white-space:nowrap}#cta .ct-oi strong{color:#253f5e}#cta .ct-oi-info{font-size:13px;font-weight:700;color:#324967}
#cta .ct-chart-label{display:flex;gap:6px 12px;align-items:baseline;flex-wrap:wrap;justify-content:space-between;margin-top:10px}#cta .ct-chart{width:100%;display:block;height:65px;overflow:visible;margin:4px 0 0}#cta .ct-chart rect:hover{stroke:#162d50;stroke-width:1.5;cursor:crosshair}#cta .ct-dates{display:flex;justify-content:space-between;color:#576a85;font-size:11px}
#cta .ct-switch{display:inline-flex;gap:2px;border:1px solid #d9e3f0;padding:3px;background:#f4f7fc;border-radius:9px}#cta .ct-switch button{cursor:pointer;background:none;border:0;box-shadow:none;letter-spacing:-.01em;font:inherit;font-size:12px;border-radius:6px;font-weight:700;padding:5px 12px;color:#425674;min-height:29px}#cta button[aria-pressed=true]{background:#154f9f;color:white}#cta :is(button,summary,a):focus-visible{outline:3px solid #ae7421;outline-offset:2px}

/* Net exposure direction = hue, change = shape + icon + text. */
#cta .ct-phase{display:inline-flex;align-items:center;justify-content:center;gap:5px;padding:4px 10px;border:1px solid var(--edge);border-radius:7px;font-weight:800;font-size:13px;line-height:1.35;letter-spacing:-.015em;background:var(--paper);color:var(--ink);vertical-align:middle;white-space:nowrap}
#cta .ct-phase svg{width:16px;height:16px;flex:none;display:block;stroke:currentColor;stroke-width:1.9;stroke-linecap:round;stroke-linejoin:round;fill:none}
#cta [data-phase="short-flip"]{--paper:#1749a3;--ink:#fff;--edge:#1749a3}
#cta [data-phase="short-grow"]{--paper:#dcecff;--ink:#114985;--edge:#85b4ee}
#cta [data-phase="short-ease"]{--paper:#f7fbff;--ink:#126078;--edge:#588dab}
#cta [data-phase="short-hold"]{--paper:#e9eef6;--ink:#455770;--edge:#c9d4e2}
#cta [data-phase="long-flip"]{--paper:#ac233e;--ink:#fff;--edge:#ac233e}
#cta [data-phase="long-grow"]{--paper:#ffe3e5;--ink:#9b1c32;--edge:#ec9eaa}
#cta [data-phase="long-ease"]{--paper:#fffbf5;--ink:#93421f;--edge:#c78862}
#cta [data-phase="long-hold"]{--paper:#f6ebee;--ink:#724957;--edge:#e2ced3}
#cta [data-phase="flat"]{--paper:#f1f3f5;--ink:#414c5b;--edge:#d1d6dc}
#cta .ct-phase[data-phase$="-ease"]{border-style:dashed}
#cta .ct-compare{display:flex;align-items:center;flex-wrap:wrap;gap:5px 12px;padding:8px 11px;margin:10px 0 7px;border:1px solid #deebe9;border-radius:9px;background:#fff;font-size:13px;line-height:1.45}
#cta .ct-compare>span{display:inline-flex;align-items:baseline;flex-wrap:wrap;gap:2px 7px;min-width:0}#cta .ct-compare time{color:#5c6a80;font-size:12px}#cta .ct-compare b{font-weight:750;white-space:nowrap}#cta .ct-compare svg{flex:none;width:21px;height:13px;stroke:#718698;stroke-width:1.6;stroke-linecap:round;stroke-linejoin:round;fill:none}
#cta .ct-key{display:grid;grid-template-columns:auto auto minmax(0,1fr);gap:7px 9px;align-items:center;font-size:13px;color:#374e65;margin:9px 0 12px}
#cta .ct-key .ct-phase,#cta .ct-log .ct-phase{font-size:11.5px;padding:3px 6px;gap:3px;border-radius:5px}#cta .ct-log .ct-phase svg,#cta .ct-key .ct-phase svg{width:13px;height:13px}#cta .ct-key .ct-both{grid-column:1/3;justify-self:start}
@container (max-width:445px){#cta .ct-compare{display:grid;grid-template-columns:minmax(0,1fr) 16px minmax(0,1fr);padding:7px 8px;gap:6px;font-size:12px}#cta .ct-compare>span{flex-direction:column;gap:1px}#cta .ct-compare>span:last-child{align-items:flex-end}#cta .ct-compare svg{width:16px}#cta .ct-compare time{font-size:11px}#cta .ct-key{grid-template-columns:1fr 1fr;gap:5px 8px}#cta .ct-key .ct-why{grid-column:1/-1;margin-bottom:5px;font-size:12px}#cta .ct-phase{padding:4px 7px;font-size:12px}#cta .ct-log .ct-phase{font-size:11px;padding:2px 4px}}

#cta details .ct-duo>div,#cta .ct-log{min-width:0;max-width:100%}
@container (max-width:310px){#cta .ct-compare{gap:3px;padding:6px 4px;grid-template-columns:minmax(0,1fr) 12px minmax(0,1fr)}#cta .ct-compare b{font-size:11px;letter-spacing:-.03em}#cta .ct-compare svg{width:12px}#cta .ct-phase{padding:3px 6px;gap:3px}#cta .ct-compare>span{max-width:100%}}
#cta .ct-us{background:#f6fbfa;border-color:#d4e8e5}#cta .ct-us .ct-stats>div:not(:first-child){border-color:#d7e7e4}#cta .ct-us .ct-note{color:#36595b}
#cta .ct-foot{margin:10px 0 0;line-height:1.65}#cta details{margin-top:12px;border-top:1px solid #e2e9f2;padding:10px 0 0}#cta summary{font-size:13px;cursor:pointer;color:#1656a0;font-weight:750}#cta details p,#cta details li{color:#3a4f68;font-size:13px;line-height:1.7}#cta details p{margin:6px 0}#cta details ol{margin:8px 0;padding-left:20px}#cta details a{color:#1656a0;text-decoration:underline;text-underline-offset:3px}#cta .ct-log{max-height:255px;overflow:auto;margin-top:9px;border:1px solid #dce7ef;border-radius:8px}#cta table{border-collapse:collapse;background:white;width:100%;font-size:12px;min-width:0;table-layout:auto}#cta th,#cta td{padding:5px 6px;text-align:right;white-space:nowrap;border-bottom:1px solid #edf0f6}#cta th{position:sticky;top:0;background:#eaf1f9;color:#344965;z-index:1}#cta td:first-child,#cta th:first-child{text-align:left}
@container (max-width:860px){#cta .ct-duo{grid-template-columns:1fr}#cta .ct-band{margin-top:15px}#cta .ct-stats b{font-size:17px}}
@container (max-width:445px){#cta .ct-box{padding:12px 11px}#cta .ct-levels{grid-template-columns:repeat(2,minmax(0,1fr));gap:5px}#cta .ct-level{padding:6px 4px;line-height:1.38}#cta .ct-level b{display:inline;font-size:13px;margin:0 4px}#cta .ct-level strong{display:block}#cta .ct-stats>div{padding-left:5px}#cta .ct-stats{gap:3px}#cta .ct-stats span{font-size:11px}#cta .ct-stats b{font-size:clamp(13px,4.4cqi,16px)}#cta .ct-small{font-size:11px}#cta .ct-date{display:block;margin:2px 0 0}#cta .ct-oi{gap:3px 10px}#cta h3{font-size:15px}#cta .ct-switch button{padding:5px 10px}#cta .ct-summary{font-size:13px}#cta .ct-chart{height:55px}#cta .ct-duo{gap:10px}#cta th,#cta td{font-size:11px;padding:5px 4px}}
@media(max-width:540px){#cta{padding:13px}#cta h2{font-size:19px}#cta h2 span{display:inline-block;font-size:15px;margin-right:4px}}
`;
root.prepend(style);
const n=Number.isFinite,fmt=(v,p=0)=>n(v)?v.toLocaleString('ko-KR',{minimumFractionDigits:p,maximumFractionDigits:p}):'확인 대기';
const signed=(x,p=0)=>n(x)?(x>0?'+':x<0?'−':'')+fmt(Math.abs(x),p):'확인 대기';
const cls=x=>x>0?'ct-pos':x<0?'ct-neg':'';
const s=(v,unit='',p=0)=>n(v)?`<b class="${cls(v)}">${signed(v,p)}${unit}</b>`:'확인 대기';
const day=d=>typeof d==='string'&&/^\d{4}-\d\d-\d\d$/.test(d)&&Number.isFinite(Date.parse(d));
const md=d=>day(d)?d.slice(5).replace('-','/'):'자료 없음';
const ago=d=>Math.floor((Date.now()+9*3600000)/86400000)-Date.parse(d)/86400000;
const usd={NQ:'나스닥100 E-mini',ES:'S&P 500 E-mini'},krd={KS200:'코스피200',KQ150:'코스닥150'};
const net=t=>t[1]-t[2];
const none=name=>`<div class="ct-box"><h4>${name}</h4><p class="ct-note">검증 가능한 자료가 부족해 판정을 보류합니다.</p></div>`;
const stat=(label,val,extra='')=>`<div><span>${label}</span>${val}${extra}</div>`;
const tag=(t,x)=>`<span class="ct-pill ${cls(x)}">${t}</span>`;
const warn=msg=>`<span class="ct-stale">${msg}</span>`;
function plot(rows,label,unit){
 const values=rows.map(p=>p[1]),max=Math.max(...values,0),min=Math.min(...values,0),range=max-min||1;
 const y=v=>3+(max-v)*53/range,zero=y(0),w=360/rows.length;
 return `<div class="ct-chart-label"><span>${label}</span><span>${md(rows.at(-1)[0])} 기준 ${s(values.at(-1),unit)}</span></div>
 <svg class="ct-chart" role="img" aria-label="${label}, 최저 ${signed(min===0?Math.min(...values):min)}${unit}, 최고 ${signed(Math.max(...values))}${unit}" viewBox="0 0 360 60" preserveAspectRatio="none"><line x1="0" x2="360" y1="${zero}" y2="${zero}" stroke="#a7b6c9" stroke-width="1"/>${rows.map(([d,v],i)=>`<rect x="${i*w+w*.12}" width="${w*.76}" rx="1.4" y="${Math.min(y(v),zero)}" height="${Math.max(.7,Math.abs(y(v)-zero))}" fill="${v>0?'#d65260':v<0?'#3576c7':'#8b9aab'}" opacity="${i===rows.length-1?1:.76}"><title>${d} · ${signed(v)}${unit}</title></rect>`).join('')}</svg><div class="ct-dates"><span>${md(rows[0][0])}</span><span>${md(rows.at(-1)[0])}</span></div>`;
}
const phase=x=>x>0?'유입 우세':x<0?'이탈 우세':'혼조';
const side=x=>x>0?'순매수':x<0?'순매도':'중립';
const rollText=(a,b)=>Math.sign(a)===Math.sign(b)?`5·20일 ${side(a)}`:`5일 ${side(a)} · 20일 ${side(b)}`;
function paired(q){
 if(!q||!/^\d{6}$/.test(q.month)||![q.oi,q.change,q.delta,q.price].every(n))return '<div class="ct-divider ct-note">주간 선물·미결제약정 비교 대기 · 같은 월물 자료가 필요합니다.</div>';
 const text=q.delta===0||q.change===0?'변동 방향 불분명':q.delta>0?(q.change>0?'가격 상승 · 미결제 증가':'가격 상승 · 미결제 감소'):(q.change>0?'가격 하락 · 미결제 증가':'가격 하락 · 미결제 감소');
 return `<div class="ct-divider"><div class="ct-row"><span class="ct-oi-info">${text}</span><span class="ct-sub">${q.month.slice(0,4)}년 ${Number(q.month.slice(4))}월물 · 정규장</span></div><div class="ct-oi"><span>선물 ${fmt(q.price,2)} (${s(q.delta,'pt',2)})</span><span>미결제 ${fmt(q.oi)} (${s(q.change,'계약')})</span></div>${q.roll?'<div class="ct-note">월물 교체일 · 새 월물의 전일 값과 비교</div>':''}</div>`;
}
function krValid(a){return a&&day(a.day)&&n(a.close)&&a.levels?.length===4&&a.levels.every(t=>t.length===4&&t.every(n))&&a.hist?.length===30&&a.hist.at(-1)[0]===a.day&&a.hist.every(t=>day(t[0])&&t.length===4&&t.slice(1).every(n))}
function usValid(arr){return arr?.length>=2&&arr.every(t=>day(t[0])&&n(t[1])&&n(t[2]))}
function kr(key,a,retained,flowDay){
 if(!krValid(a))return none(krd[key]);
 const [,f5,state,f20]=a.hist.at(-1),up=a.levels.filter(l=>l[2]>0).length;
 const stale=retained||ago(a.day)>4||flowDay&&flowDay!==a.day;
 const broad=key==='KS200'?'코스피':'코스닥';
 return `<article class="ct-box"><div class="ct-row"><h4>${krd[key]} <span class="ct-date">${a.day} · 종가 ${fmt(a.close,2)}</span></h4>${stale?warn('이전 자료 · 판정 보류'):tag(phase(state),state)}</div>
 <p class="ct-summary">이평선 4개 중 ${up}개 상회 · 외국인 선물 ${rollText(f5,f20)}</p>
 <div class="ct-levels">${a.levels.map(([period,v,sign,cross])=>`<div class="ct-level">${period}일선<b>${fmt(v,2)}</b><strong class="${cls(sign)}">${cross>0?'상향 돌파':cross<0?'하향 이탈':sign>0?'상회':sign<0?'하회':'일치'} ${signed((a.close/v-1)*100,2)}%</strong></div>`).join('')}</div>
 <div class="ct-stats">${stat('외국인 선물 당일',s(a.today,'억'))}${stat('5일 누적',s(f5,'억'))}${stat('20일 누적',s(f20,'억'))}</div>
 <div class="ct-sub">참고 · ${broad} 시장 전체 외국인 현물 5일 ${s(a.spot5,'억')}</div>
 <div data-ct-plot="${key}">${flowPlot(a,5)}</div>${paired(a.regular)}</article>`;
}
const flowPlot=(a,n)=>plot(a.hist.map(t=>[t[0],t[n===5?1:3]]),`외국인 선물 ${n}일 누적 추이 · 30거래일`,'억');
// Compare signed net positions, not the sign of the latest change.
function positionPhase(prior,current){
 if(current===0)return 'flat';
 const side=current>0?'long':'short';
 const diff=Math.abs(current)-Math.abs(prior);
 const mode=Math.sign(current)!==Math.sign(prior)?'flip':diff>0?'grow':diff<0?'ease':'hold';
 return side+'-'+mode;
}
const phaseIcons={flip:'M3 6h14m-4-4 4 4-4 4M17 14H3m4-4-4 4 4 4',grow:'M8 10H2m4-4-4 4 4 4m6-4h6m-4-4 4 4-4 4',ease:'M1 10h6M4 6l4 4-4 4m15-4h-6m3-4-4 4 4 4',hold:'M4 7h12M4 13h12',flat:'M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0M7 10h6'};
const phaseKinds={flip:['전환','직전과 반대 방향이 되거나 중립에서 새 방향이 생겼습니다.'],grow:['확대','같은 방향에서 순포지션 규모가 커졌습니다.'],ease:['축소','같은 방향에서 순포지션 규모가 줄었습니다.'],hold:['유지','방향과 순포지션 규모가 모두 같습니다.'],flat:['중립','롱과 숏 계약 수가 같아 순포지션이 0입니다.']};
function phaseBadge(key){
 const [side,kind='flat']=key.split('-'),[action,why]=phaseKinds[kind];
 const title=(side==='long'?'순롱':side==='short'?'순숏':'순포지션')+' '+action;
 return '<span class="ct-phase" data-phase="'+key+'" title="'+why+'"><svg aria-hidden="true" viewBox="0 0 20 20"><path d="'+phaseIcons[kind]+'"/></svg>'+title+'</span>';
}
const phaseGuide=()=>'<div class="ct-key">'+Object.entries(phaseKinds).map(([k,[,why]])=>(k==='flat'?'<span class="ct-both">'+phaseBadge('flat')+'</span>':phaseBadge('long-'+k)+phaseBadge('short-'+k))+'<span class="ct-why">'+why+'</span>').join('')+'</div>';
function exposure(d,v){return '<span><time datetime="'+d+'">'+md(d)+'</time><b class="'+cls(v)+'">'+(v>0?'순롱 ':v<0?'순숏 ':'중립 ')+fmt(Math.abs(v))+'계약</b></span>'}
function positionCompare(p,t){return '<div class="ct-compare" role="group" aria-label="직전 공시와 현재 순포지션 비교">'+exposure(p[0],net(p))+'<svg viewBox="0 0 22 14" aria-hidden="true"><path d="M2 7h17m-5-5 5 5-5 5"/></svg>'+exposure(t[0],net(t))+'</div>'}
function positionLog(arr){
 return arr.map((t,i)=>[t[0],i?phaseBadge(positionPhase(net(arr[i-1]),net(t))):'<span title="이전 공시 자료 없음">비교 전</span>',signed(net(t)),fmt(t[1]),fmt(t[2])]).reverse();
}
function us(key,arr,retained){
 if(!usValid(arr))return none(usd[key]);
 const t=arr.at(-1),p=arr.at(-2),v=net(t),prior=net(p),delta=v-prior;
 const trend=positionPhase(prior,v);
 const count=(name,x,d,signedNum=false)=>stat(name,`<b class="${signedNum?cls(x):''}">${signedNum?signed(x):fmt(x)}</b>`,`<small class="ct-small ${cls(d)}">${signed(d)}</small>`);
 return `<article class="ct-box ct-us"><div class="ct-row"><h4>${usd[key]} <span class="ct-date">${t[0]} 기준</span></h4>${retained||ago(t[0])>10?warn('이전 공시 · 갱신 확인 필요'):phaseBadge(trend)}</div>
 ${positionCompare(p,t)}
 <p class="ct-note">보유 계약 수 · 아래 숫자는 직전 공시(${md(p[0])}) 대비 증감</p>
 <div class="ct-stats">${count('롱',t[1],t[1]-p[1])}${count('숏',t[2],t[2]-p[2])}${count('순포지션',v,delta,true)}</div>
 ${plot(arr.slice(-24).map(x=>[x[0],net(x)]),'순포지션 · 최근 '+Math.min(24,arr.length)+'회','계약')}</article>`;
}
function log(title,heads,rows){return `<div class="ct-log" tabindex="0" role="region" aria-label="${title}"><table><thead><tr>${heads.map(h=>`<th scope="col">${h}</th>`).join('')}</tr></thead><tbody>${rows.map(row=>`<tr>${row.map(v=>`<td>${v}</td>`).join('')}</tr>`).join('')}</tbody></table></div>`}
function render(data){
 if(data?.version!==1)throw Error('unsupported snapshot');
 const old=k=>data.retained?.includes(k),flow={};
 // Only check the date; never write into the existing panel or its controls.
 try{const j=JSON.parse(document.querySelector('#flow05 script').textContent.match(/^const flow05Data=(.+);$/m)[1]);for(const k of Object.keys(krd))flow[k]=j[k].rows[0][0]}catch{}
 const krList=Object.keys(krd),usList=Object.keys(usd);
 body.innerHTML=`<p class="ct-note">국내는 지수 추세와 외국인 선물 수급을 비교합니다. 미국은 레버리지 펀드 전체의 공시 포지션입니다. CTA만의 매매는 구분할 수 없습니다.</p>
 <div class="ct-band"><h3><span>KR</span> 국내 추세추종 수급 추정</h3><div role="group" aria-label="외국인 선물 그래프 누적 기간" class="ct-switch"><button type="button" data-days="5" aria-pressed="true">5일 누적</button><button type="button" data-days="20" aria-pressed="false">20일 누적</button></div></div>
 <div class="ct-duo">${krList.map(k=>kr(k,data.kr[k],old(k),flow[k])).join('')}</div>
 <p class="ct-foot">국내 판정은 이평선 4개 중 3개 이상과 외국인 선물 5·20일 누적 방향이 모두 같을 때만 유입·이탈 우세로 표시합니다. 주간 미결제약정은 참고용이며 위 FLOW 05의 야간 수치와 다릅니다.</p>
 <div class="ct-band ct-am"><h3><span>US</span> 미국 레버리지 펀드 포지션</h3><span class="ct-sub">CFTC · TFF 선물 전용 · 옵션 제외</span></div>
 <div class="ct-duo">${usList.map(k=>us(k,data.us[k],old('US'))).join('')}</div>
 <p class="ct-foot">순포지션 = 롱 − 숏. 빨강은 양수, 파랑은 음수입니다. 미국 수치는 보유 기준일의 잔고이며, 한국 주식 매수 여부를 뜻하지 않습니다.</p>
 <details><summary>판정 기준 · 데이터 출처</summary><ol>
 <li>국내 현물지수의 종가를 당일 포함 20·60·120·200거래일 단순이평과 비교합니다. 전일 이평 이하에서 당일 위로 올라가면 돌파, 전일 이상에서 아래로 내려가면 이탈입니다. 비교에는 반올림 전 값을 씁니다.</li>
 <li>이평선 3개 이상 상회 + 외국인 선물 5일·20일 모두 순매수면 ‘유입 우세’, 3개 이상 하회 + 두 기간 모두 순매도면 ‘이탈 우세’, 나머지는 ‘혼조’입니다. 차트 기간 전환은 그래프만 바꿉니다. 확률이나 실제 CTA 매매 내역이 아닙니다.</li>
 <li>외국인 선물 금액은 <a href="#flow05">FLOW 05</a>의 주간 수급, 현물은 <a href="#foreignWeekly">국내 시장 전체</a>의 외국인·기타외국인 합계입니다. 기준일을 맞출 수 없는 항목은 대기 처리합니다. 수급 데이터에서 매수 주체의 전략은 식별할 수 없습니다.</li>
 <li><a href="https://data.krx.co.kr/contents/MMC/ISIF/isif/MMCISIF011.cmd" target="_blank" rel="noopener noreferrer">KRX 정규장</a> 표준선물 최근월물의 종가와 미결제약정을 같은 월물의 전 거래일 값과 비교합니다. OI 증가는 미청산 계약 증가이며 롱·숏 양쪽이 있습니다. 만기 전후 월물 이동에 유의하세요. OI와 현물은 판정에 넣지 않습니다.</li>
 <li>지수 이력은 금융위원회 지수시세정보(<a href="https://stock.nett.kr/index/73/" target="_blank" rel="noopener noreferrer">코스피200</a> · <a href="https://stock.nett.kr/index/31/" target="_blank" rel="noopener noreferrer">코스닥150</a>), 마지막 하루가 미공표면 같은 거래일 KRX 현물 값 또는 FLOW 05 검증 종가를 사용합니다.</li>
 <li><a href="https://publicreportinghub.cftc.gov/d/gpe5-46if" target="_blank" rel="noopener noreferrer">CFTC TFF Futures Only</a>의 Leveraged Funds(헤지펀드·CTA 등) 보유 계약 수입니다. 나스닥100은 209742, S&P 500은 13874A입니다. 롱 증가와 숏 감소는 모두 순포지션을 늘릴 수 있습니다. 숏 증감은 숏 계약 수의 증감이지 매수 방향이 아닙니다. <a href="https://www.cftc.gov/MarketReports/CommitmentsofTraders/ReleaseSchedule/index.htm" target="_blank" rel="noopener noreferrer">발표 일정</a>에 따라 시차가 있습니다.</li>
 </ol><p><b>미국 순포지션 상태 읽는 법</b> · 순롱은 롱이 더 많고, 순숏은 숏이 더 많습니다. 규모는 롱과 숏의 차이를 절댓값으로 비교합니다.</p>${phaseGuide()}<p>일일 데이터 갱신에 맞춰 다시 계산하며 실시간이 아닙니다. 수집이 실패하면 직전 검증 자료를 표시합니다. 기존 FLOW 05, 매매법과 알림에는 반영하지 않습니다.</p></details>
 <details><summary>과거 기록 보기 · 국내 30거래일 / 미국 최대 60회</summary><div class="ct-duo">${krList.map(k=>{const a=data.kr[k];if(!krValid(a))return '';const rows=a.hist.slice().reverse();return `<div><p><b>${krd[k]} · 외국인 선물(억원)</b></p><p>${[1,0,-1].map(x=>phase(x)+' '+rows.filter(t=>t[2]===x).length+'일').join(' · ')}</p>${log(krd[k],['거래일','5일 누적','20일 누적','판정'],rows.map(t=>[t[0],signed(t[1]),signed(t[3]),phase(t[2])]))}</div>`}).join('')}${usList.map(k=>{const arr=data.us[k];if(!usValid(arr))return '';return `<div><p><b>${usd[k]} · 계약</b></p>${log(usd[k],['기준일','상태','순포지션','롱','숏'],positionLog(arr))}</div>`}).join('')}</div><p>위 기록은 날짜별 상태를 재계산한 것입니다. 수익률이나 승률 검증 결과는 아닙니다.</p></details>`;
 const buttons=body.querySelectorAll('[data-days]');
 for(const button of buttons)button.addEventListener('click',()=>{
  for(const b of buttons)b.setAttribute('aria-pressed',String(b===button));
  for(const box of body.querySelectorAll('[data-ct-plot]'))box.innerHTML=flowPlot(data.kr[box.dataset.ctPlot],Number(button.dataset.days));
 });
}
async function load(){
 for(const url of ['data/cta-position.json','https://raw.githubusercontent.com/inthezeka/stock-research-auto/main/data/cta-position.json'])try{
  const r=await fetch(url,{cache:'no-store',signal:AbortSignal.timeout(8000)});if(!r.ok)continue;
  const data=await r.json();render(data);return;
 }catch{}
 body.innerHTML='<p class="ct-note">수급 자료를 확인하지 못해 판정을 보류합니다. <button type="button">다시 불러오기</button></p>';
 body.querySelector('button').onclick=load;
}
load();
})();
