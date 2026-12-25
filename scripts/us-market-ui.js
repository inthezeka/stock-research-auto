/* MY Stock Room US v3.2 (2026-12-11): fundamental-only US page. KR fundamental-v3 structure applied to US index members.
   v3.2: macro strip + stale badge, analyst coverage, rank change / new TOP20, earnings D-n, cash-flow quality,
   shareholder return / dilution, valuation band, surprise history, peer table. Theme / BEST5 sections removed. */
(()=>{'use strict';
const $=id=>document.getElementById(id);
const esc=v=>String(v==null?'':v).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const valid=v=>v!==null&&v!==undefined&&v!==''&&Number.isFinite(Number(v));
const number=(v,d=2)=>valid(v)?Number(v).toLocaleString('en-US',{minimumFractionDigits:d,maximumFractionDigits:d}):'—';
const pct=v=>valid(v)?(Number(v)>0?'+':'')+number(v,2)+'%':'—';
const pct1=v=>valid(v)?(Number(v)>0?'+':'')+number(v,1)+'%':'—';
const css=v=>!valid(v)?'muted':Number(v)>0?'pos':Number(v)<0?'neg':'muted';
const usd=v=>valid(v)&&Number(v)>0?'$'+number(v):'—';
const times=v=>valid(v)?number(v,1)+'배':'—';
const marketCapUSD=v=>!valid(v)||Number(v)<=0?'—':Number(v)>=1e12?'$'+number(Number(v)/1e12,2)+'T':Number(v)>=1e9?'$'+number(Number(v)/1e9,2)+'B':'$'+number(Number(v)/1e6,1)+'M';
const chip=(txt,extra='')=>'<span class="status-chip '+extra+'">'+esc(txt)+'</span>';
const gradeClass=g=>['Best','매력'].includes(g)?'good':['주의','경고','위험','데이터 부족'].includes(g)?'low':'';
const sectorClass=a=>['매우 우호','우호'].includes(a)?'good':['둔화','약세','회피'].includes(a)?'low':'';
let data={meta:{},indices:{},sectors:[],items:[],sector_cycles:[],theme_popularity:[]};
let fund={meta:{},items:{},sector_rank:{rows:[],top10:[]}},fundError='';
let byTicker=new Map(), selectedIndex='INDEX3', sectorKey='ALL', query='', selected=null;

function inIndexScope(t){return selectedIndex==='ALL'||(selectedIndex==='INDEX3'?(t.indices||[]).length>0:(t.indices||[]).includes(selectedIndex))}
function scope(t){return inIndexScope(t)&&
 (sectorKey==='ALL'||t.sector_key===sectorKey) &&
 (!query||(String(t.ticker||'')+' '+String(t.name||'')).toLowerCase().includes(query))}
function relevant(){return data.items.filter(scope)}
function domRow(t,values){
 return '<tr tabindex="0" role="button" data-ticker="'+esc(t.ticker)+'" aria-label="'+esc(t.name||t.ticker)+' 상세보기">'+
 values.map(x=>'<td>'+x+'</td>').join('')+'</tr>';
}
function listenRows(){
 document.querySelectorAll('tr[data-ticker]').forEach(tr=>{
  const select=()=>choose(tr.dataset.ticker);
  tr.addEventListener('click',select);
  tr.addEventListener('keydown',e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();select()}});
 });
}
// Attach us-fundamentals.json scores to the market items (one object per ticker).
function attachFund(){
 for(const t of data.items){
  const f=(fund.items||{})[t.ticker]||null;
  t.fund=f;
  const s=f&&f.score;
  t.fundamental_score=s&&s.status!=='INSUFFICIENT'?s.total:null;
  t.fundamental_confidence=s?s.status:'INSUFFICIENT';
  t.fundamental_coverage=s?s.coverage:0;
  t.fundamental_grade=f?f.grade:null;
 }
}
function confident(t){return valid(t.fundamental_score)&&t.fundamental_confidence==='OK'}
// The page has a single analysis mode (Fundamental). Kept as a function so nav links re-render.
function setUsMode(_mode,scroll=false){
 renderAll();
 if(scroll)$('us-analysis').scrollIntoView({behavior:'smooth',block:'start'});
}
function indexCards(){
 const names=[['NASDAQ100','NASDAQ-100'],['SP500','S&P 500'],['DOW30','DOW 30'],['NASDAQCOMP','NASDAQ Composite']];
 $('indexCards').innerHTML=names.map(([key,label])=>{
  const item=(data.indices||{})[key]||{};
  return '<div class="card mcap"><span>'+esc(label)+'</span><strong>'+number(item.close)+'</strong>'+
    '<em class="'+css(item.change_pct)+'">'+pct(item.change_pct)+' · '+esc(item.date||'미확인')+'</em></div>';
 }).join('');
}
function renderSectors(){
 const arr=data.items.filter(inIndexScope);
 const counts=new Map();arr.forEach(t=>counts.set(t.sector_key,(counts.get(t.sector_key)||0)+1));
 const controls=[{key:'ALL',label:'전체 US Sector'},...(data.sectors||[])];
 $('sectorButtons').innerHTML=controls.map(t=>'<button class="sector'+(sectorKey===t.key?' active':'')+'" data-sector="'+esc(t.key)+'">'+
  esc(t.key==='ALL'?'전체 US Sector':t.key+' · '+t.label)+' <span class="cnt">'+(t.key==='ALL'?arr.length:(counts.get(t.key)||0))+'</span></button>').join('');
 const label=controls.find(x=>x.key===sectorKey)?.label||'전체 US Sector';
 $('sectorLabel').textContent=label;
 $('sectorButtons').querySelectorAll('[data-sector]').forEach(btn=>btn.addEventListener('click',()=>{
  sectorKey=btn.dataset.sector;renderSectors();renderAll();}));
}
function fundamentalOrder(rows){
 return rows.slice().sort((a,b)=>
  (Number(b.fundamental_score||0)-Number(a.fundamental_score||0)) ||
  Number(b.fund?.metrics?.mcap||0)-Number(a.fund?.metrics?.mcap||0) ||
  a.ticker.localeCompare(b.ticker));
}
function gradeCell(t){
 const g=t.fundamental_grade||'데이터 부족';
 const s=t.fund?.score||{};
 return chip(g,gradeClass(g))+(s.penalty?'<small>감점 −'+number(s.penalty,0)+'</small>':'')+
  ((s.flags||[]).includes('peak_margin')?'<small>피크 마진 상한 '+number(Number(s.peak_cap||.5)*100,0)+'%</small>':'');
}
function growthCell(m){
 return '<span class="'+css(m.eps_growth_fwd)+'">'+pct1(m.eps_growth_fwd)+'</span> / <span class="'+css(m.eps_growth_fwd2)+'">'+pct1(m.eps_growth_fwd2)+'</span>'+
  '<small>EPS 올해 / 내년 · 매출 '+pct1(m.sales_growth_fwd)+'</small>';
}
function profitCell(m){return (valid(m.roe)?'ROE '+number(m.roe,1)+'%':'ROE —')+'<small>영업이익률 '+(valid(m.opm_ttm)?number(m.opm_ttm,1)+'%':'—')+'</small>'}
function valueCell(m){return (valid(m.fper)?number(m.fper,1)+'배':(m.fwd_eps_negative?'적자':'—'))+'<small>PEG '+(valid(m.peg)?number(m.peg,2):'—')+' · PBR '+(valid(m.pbr)?number(m.pbr,2):'—')+'</small>'}
function analystTxt(m){const n=Math.max(Number(m.n_est||0),Number(m.n_target||0));return n?'애널리스트 '+number(n,0)+'명':'애널리스트 없음'}
function estCell(m){return '<span class="'+css(m.revision_3m)+'">'+pct1(m.revision_3m)+'</span><small>1M '+pct1(m.revision_1m)+' · 목표가 '+pct1(m.upside)+'</small>'+
 '<small'+(m.thin_coverage?' class="neg"':'')+'>'+analystTxt(m)+(m.thin_coverage?' · 커버리지 얇음':'')+'</small>'}
function earnBadge(m){const d=m&&m.days_to_earnings;return valid(d)&&d>=0&&d<=14?' '+chip('실적 D-'+d,'low'):''}
function deltaTxt(v,unit){if(!valid(v)||Number(v)===0)return '<span class="muted">0</span>';return '<span class="'+css(v)+'">'+(Number(v)>0?'▲':'▼')+number(Math.abs(v),unit==='점'?1:0)+'</span>'}
function changeCell(f){
 const h=(f&&f.hist)||{};
 if(!h.d1&&!h.d4w)return '<small class="muted">이력 누적 중</small>';
 return (h.new_top20?chip('신규 진입','good')+'<br>':'')+
  '<small>전일 순위 '+(h.d1?deltaTxt(h.d1[1]):'—')+' · 점수 '+(h.d1?deltaTxt(h.d1[0],'점'):'—')+'</small>'+
  '<small>4주 순위 '+(h.d4w?deltaTxt(h.d4w[1]):'—')+' · 점수 '+(h.d4w?deltaTxt(h.d4w[0],'점'):'—')+'</small>';
}
function renderFundamental(){
 const rows=relevant();
 const rated=fundamentalOrder(rows.filter(confident));
 const low=fundamentalOrder(rows.filter(x=>x.fundamental_confidence==='LOW'&&valid(x.fundamental_score)));
 const missing=rows.filter(x=>!x.fund||x.fundamental_confidence==='INSUFFICIENT').sort((a,b)=>
    Number((b.indices||[]).length>0)-Number((a.indices||[]).length>0)||
    Number(b.screener_marketcap_usd||0)-Number(a.screener_marketcap_usd||0)||a.ticker.localeCompare(b.ticker));
 const secLabel=sectorKey==='ALL'?'미국':(data.sectors.find(s=>s.key===sectorKey)?.label||'미국');
 $('fundTitle').textContent=secLabel+' Fundamental TOP20';
 const fm=fund.meta||{};
 $('fundNotice').textContent=(fundError?'Fundamental 데이터 오류: '+fundError+' · ':'')+
  (rated.length?('현재 범위 '+rows.length.toLocaleString('ko-KR')+'종목 중 점수 발행 '+rated.length+'종목 상위 20개'):'현재 범위에 점수가 발행된 종목이 없습니다.')+
  ' · 기준일 '+(fm.as_of||'미확인')+' ET · '+(fm.method||'');
 const sel=(fund.meta?.models)||{};
 $('fundRows').innerHTML=rated.slice(0,20).map((t,i)=>{
   const m=t.fund.metrics||{},s=t.fund.score||{};
   return domRow(t,[i+1,'<b>'+esc(t.name)+'</b>'+earnBadge(m)+'<small>'+esc(t.ticker)+'</small>',
    '<span class="tiny">'+esc(t.sector_key||'—')+'</span><br>'+esc(t.sector_label||'미분류'),
    '<b class="mono">'+number(t.fundamental_score,1)+'</b>',gradeCell(t),changeCell(t.fund),
    growthCell(m),profitCell(m),valueCell(m),estCell(m),
    '<small>'+esc(sel[s.model]||s.model||'—')+'</small>']);
 }).join('')||'<tr><td colspan="11">'+(fundError?'Fundamental 데이터를 불러오지 못했습니다.':'이 범위에는 점수가 발행된 종목이 없습니다.')+'</td></tr>';
 $('fundWatchRows').innerHTML=rated.slice(20,50).map((t,i)=>{
   const m=t.fund.metrics||{};
   return domRow(t,[i+21,'<b>'+esc(t.ticker)+'</b><small>'+esc(t.name)+'</small>',esc(t.sector_label||'—'),
    '<b class="mono">'+number(t.fundamental_score,1)+'</b>',gradeCell(t),valueCell(m),estCell(m),
    marketCapUSD(m.mcap||t.screener_marketcap_usd)+'<small>'+(m.mcap?'Yahoo 기준':'Nasdaq Screener')+'</small>']);
 }).join('')||'<tr><td colspan="8">21위 이하 종목이 없습니다.</td></tr>';
 $('fundPendingRows').innerHTML=[...low,...missing].slice(0,30).map(t=>{
  const s=t.fund?.score||{};
  return domRow(t,['<b>'+esc(t.ticker)+'</b><small>'+esc(t.name)+'</small>',esc(t.sector_label||'업종 확인 필요'),
   valid(t.fundamental_score)?number(t.fundamental_score,1):'발행 보류',
   chip(t.fundamental_confidence||'INSUFFICIENT','low')+'<small>Coverage '+number(Number(t.fundamental_coverage||0)*100,0)+'%</small>',
   usd(t.close),esc(t.fund?(s.status==='LOW'?'컨센서스·재무 항목 일부 누락 (중립 50% 처리 비중 큼)':'핵심 데이터 부족'):((t.indices||[]).length?'Yahoo 수집 실패 또는 대기':'3대 지수 외 종목 · 평가 범위 밖'))]);
 }).join('')||'<tr><td colspan="6">현재 범위에서 데이터 부족 종목이 없습니다.</td></tr>';
}
function factorTitle(r){
 return Object.values(r.factors||{}).map(f=>f.label+' '+number(f.pts,1)+'/'+f.max).join('\n');
}
function renderSectorRank(){
 const sr=fund.sector_rank||{},rows=sr.rows||[];
 const top=(sr.top10||[]).map(k=>rows.find(r=>r.key===k)).filter(Boolean);
 if(window.RoomCompare)RoomCompare.sectors(top,sr.as_of||fund.meta?.as_of,r=>{
   const s=[...$('sectorButtons').querySelectorAll('[data-sector]')].find(b=>b.dataset.sector===r.key);
   if(s){s.click();$('fundamental').scrollIntoView({block:'start',behavior:'smooth'});}
 });
 const capped=rows.filter(r=>r.capped);
 $('cycleTitle').textContent='미국 Sector TOP10 · 펀더멘털 기준';
 $('cycleNotice').innerHTML=esc(sr.method||'Sector 순위 데이터를 불러오는 중입니다.')+
  (capped.length?'<br><b>반도체 체인 상한 '+esc(sr.semi_cap||3)+'개</b> · 점수상 TOP10이지만 제외: '+capped.map(r=>esc(r.key+' '+r.label)+' ('+number(r.score,1)+')').join(', '):'');
 const repBtns=r=>(r.reps||[]).map(x=>'<button class="btn" data-choose="'+esc(x.ticker)+'" title="'+esc(x.name)+' '+number(x.score,1)+'">'+esc(x.ticker)+'</button>').join(' ')||'—';
 $('cycleRows').innerHTML=top.map(r=>'<tr title="'+esc(factorTitle(r))+'"><td>'+r.top10_rank+'</td>'+
   '<td><b>'+esc(r.key)+' · '+esc(r.label)+'</b><small>평가 '+number(r.n_ranked,0)+' / '+number(r.n_members,0)+'종목'+(r.cyclical?' · 경기민감':'')+'</small></td>'+
   '<td><b class="mono">'+number(r.score,1)+'</b></td><td>'+chip(r.attractiveness,sectorClass(r.attractiveness))+'</td>'+
   '<td>'+esc(r.cycle)+((r.peak_signals||[]).length?'<small>'+esc(r.peak_signals.join(' · '))+'</small>':'')+((r.recovery_signals||[]).length?'<small>'+esc(r.recovery_signals.join(' · '))+'</small>':'')+'</td>'+
   '<td><small>'+esc(r.reason||'—')+'</small></td><td>'+repBtns(r)+'</td>'+
   '<td><span class="'+css(r.r20)+'">'+pct1(r.r20)+'</span> / <span class="'+css(r.r60)+'">'+pct1(r.r60)+'</span></td></tr>').join('')||
   '<tr><td colspan="8">'+(fundError?'Sector 순위 데이터를 불러오지 못했습니다.':'Sector 순위 계산 대기 중입니다.')+'</td></tr>';
 const all=rows.filter(r=>r.n_members>0);
 $('sectorAllRows').innerHTML=all.map(r=>'<tr><td>'+r.rank+(r.top10_rank?'':(r.capped?' '+chip('상한 제외','low'):''))+'</td>'+
   '<td><b>'+esc(r.key)+' · '+esc(r.label)+'</b></td><td>'+number(r.n_ranked,0)+'/'+number(r.n_members,0)+'</td>'+
   '<td><b class="mono">'+number(r.score,1)+'</b></td><td>'+chip(r.attractiveness,sectorClass(r.attractiveness))+'</td><td>'+esc(r.cycle)+'</td>'+
   ['revision','breadth','growth1','growth2','val1','val2','quality','surprise'].map(k=>'<td class="mono">'+number((r.factors||{})[k]?.pts,1)+'</td>').join('')+'</tr>').join('')||
   '<tr><td colspan="14">데이터 없음</td></tr>';
}
function renderSectorTop3(){
 const inScope=data.items.filter(x=>inIndexScope(x)&&
   (!query||(x.ticker+' '+x.name).toLowerCase().includes(query)));
 const rank=new Map(((fund.sector_rank||{}).rows||[]).map(r=>[r.key,r]));
 const rows=[];let present=0;
 const secs=(data.sectors||[]).slice().sort((a,b)=>(rank.get(a.key)?.rank||99)-(rank.get(b.key)?.rank||99));
 for(const sec of secs){
  const candidates=fundamentalOrder(inScope.filter(x=>x.sector_key===sec.key&&confident(x)));
  if(!candidates.length)continue;
  present++;
  const top=candidates.slice(0,3);
  const cells=top.map(t=>'<button class="btn" data-choose="'+esc(t.ticker)+'" title="'+esc(t.name)+'">'+esc(t.ticker)+' '+number(t.fundamental_score,1)+'</button>');
  while(cells.length<3)cells.push('<span class="score-missing">해당 없음</span>');
  const r=rank.get(sec.key);
  rows.push('<tr><td><b>'+esc(sec.key)+' · '+esc(sec.label)+'</b><small>점수 발행 '+candidates.length+'종목</small></td>'+
   cells.map(c=>'<td>'+c+'</td>').join('')+'<td>'+(r?chip('#'+r.rank+' · '+number(r.score,1)+' '+r.attractiveness,sectorClass(r.attractiveness)):'—')+'</td></tr>');
 }
 $('sectorTop3Rows').innerHTML=rows.join('')||'<tr><td colspan="5">현재 필터에는 점수가 발행된 Sector별 후보가 없습니다.</td></tr>';
 $('sectorTop3Status').textContent='미국 전용 44개 Sector 중 점수 발행 종목이 있는 '+present+'개 Sector를 Sector 순위 순으로 표시합니다. 종목 옆 숫자는 Fundamental 점수입니다.';
}
function expectedSession(){
 // Latest US session that should be published: today after 16:30 ET, otherwise the previous weekday (holidays not modelled).
 const parts=Object.fromEntries(new Intl.DateTimeFormat('en-US',{timeZone:'America/New_York',year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false}).formatToParts(new Date()).map(p=>[p.type,p.value]));
 let d=new Date(Date.UTC(+parts.year,+parts.month-1,+parts.day));
 const mins=(+parts.hour%24)*60+(+parts.minute);
 if(mins<16*60+30)d=new Date(d.getTime()-864e5);
 while([0,6].includes(d.getUTCDay()))d=new Date(d.getTime()-864e5);
 return d.toISOString().slice(0,10);
}
function staleBadge(){
 const fm=fund.meta||{},exp=expectedSession(),asof=fm.as_of||(data.meta||{}).as_of;
 const el=$('staleBadge');if(!el)return;
 if(asof&&asof<exp){el.innerHTML=chip('데이터 지연 · 기대 '+exp+' / 현재 '+asof,'low');el.title='미국 휴장일이면 정상입니다. 수집 실패 시 이전 데이터를 유지합니다.';}
 else el.innerHTML=asof?chip('최신 · '+asof+' ET','good'):'';
}
function macroCards(){
 const mac=(fund.meta||{}).macro||{},idx=data.indices||{};
 const order=[['us10y',v=>number(v,2)+'%'],['dxy',v=>number(v,2)],['vix',v=>number(v,2)],['wti',v=>'$'+number(v,2)]];
 const cards=order.map(([k,f])=>{const x=mac[k];if(!x)return '';
  return '<div class="card mcap"><span>'+esc(x.label)+'</span><strong>'+f(x.close)+'</strong><em class="'+css(x.chg)+'">'+pct(x.chg)+' · 1M '+pct1(x.chg_1m)+' · '+esc(x.date||'')+'</em></div>';}).join('');
 $('macroCards').innerHTML=cards||'<div class="card mcap"><span>매크로</span><strong>—</strong><em class="muted">금리·달러·VIX·유가 데이터 수집 대기</em></div>';
 const lines=[];
 const sp=idx.SP500||{},nq=idx.NASDAQCOMP||{};
 if(valid(sp.change_pct)&&valid(nq.change_pct)){
  const avg=(Number(sp.change_pct)+Number(nq.change_pct))/2;
  lines.push('지수: S&P 500 '+pct(sp.change_pct)+', Nasdaq '+pct(nq.change_pct)+' ('+esc(sp.date||'')+') · '+
   (avg<=-2?'급락 구간이라 가격보다 추정치 Revision과 밸류에이션 여유를 우선 확인합니다.':avg>=2?'급등 구간이라 밸류에이션 부담(Fwd PER·밴드 상단)을 함께 확인합니다.':'지수 변동이 크지 않아 종목별 실적 전망 변화가 순위를 좌우합니다.'));
 }
 const r=mac.us10y,v=mac.vix,dx=mac.dxy,o=mac.wti,parts=[];
 if(r&&valid(r.chg_1m))parts.push('10년물 '+number(r.close,2)+'% (1M '+pct1(r.chg_1m)+')'+(r.chg_1m>3?' → 고PER 성장주 밸류 부담':r.chg_1m<-3?' → 성장주 밸류에 우호':''));
 if(v&&valid(v.close))parts.push('VIX '+number(v.close,1)+(v.close>=30?' 공포 구간':v.close>=20?' 경계 구간':' 안정 구간'));
 if(dx&&valid(dx.chg_1m)&&Math.abs(dx.chg_1m)>=2)parts.push('달러 1M '+pct1(dx.chg_1m)+(dx.chg_1m>0?' → 해외매출 비중 큰 기업 이익 환산에 불리':' → 해외매출 기업 이익 환산에 유리'));
 if(o&&valid(o.chg_1m)&&Math.abs(o.chg_1m)>=10)parts.push('WTI 1M '+pct1(o.chg_1m)+(o.chg_1m>0?' → 에너지 이익↑, 운송·화학 원가 부담':' → 에너지 이익↓, 원가 부담 완화'));
 if(parts.length)lines.push('매크로: '+parts.join(' · '));
 const sr=fund.sector_rank||{},rows=sr.rows||[];
 const top=(sr.top10||[]).slice(0,3).map(k=>rows.find(x=>x.key===k)).filter(Boolean);
 if(top.length)lines.push('펀더멘털 상위 Sector: '+top.map(x=>x.label+' '+number(x.score,1)).join(' · ')+' (추정치 Revision·이익 성장 기준).');
 $('macroComment').innerHTML=lines.length?lines.map(l=>'<div>· '+esc(l)+'</div>').join(''):'매크로 데이터 수집 대기';
}
function renderAll(){
 const scopeRows=relevant(),fundRows=scopeRows.filter(t=>valid(t.fundamental_score));
 $('universeInfo').textContent=(selectedIndex==='INDEX3'?'3대 대표지수 통합 · ':selectedIndex==='ALL'?'미국 전체 (지수 외 종목은 점수 없음) · ':'선택 지수 · ')+
  '현재 '+scopeRows.length.toLocaleString('ko-KR')+
  '개 / 동일 거래일 종가 '+scopeRows.filter(t=>valid(t.close)).length+
  '개 / Fundamental 점수 '+fundRows.length+'개';
 renderSectorRank();renderFundamental();
 renderSectorTop3();
 listenRows();
 document.querySelectorAll('[data-choose]').forEach(btn=>btn.addEventListener('click',()=>choose(btn.dataset.choose)));
}
function chart(rows){
 if(!Array.isArray(rows)||rows.length<2)return '<p class="muted">검증된 일봉 데이터가 없습니다.</p>';
 const cand=rows.slice(-65).filter(x=>valid(x.close));if(cand.length<2)return '';
 const val=cand.map(x=>Number(x.close)),mn=Math.min(...val)*.98,mx=Math.max(...val)*1.02,w=680,h=210,l=58,top=18,diff=Math.max(.001,mx-mn);
 const xx=i=>l+i*w/(val.length-1),yy=v=>top+(mx-v)/diff*h;
 const guides=[0,.25,.5,.75,1].map(t=>'<line x1="'+l+'" x2="'+(l+w)+'" y1="'+(top+t*h)+'" y2="'+(top+t*h)+'" stroke="#e6edf5"/><text x="50" y="'+(top+t*h+4)+'" text-anchor="end" fill="#708099" font-size="12">'+number(mx-t*diff)+'</text>').join('');
 const points=val.map((v,i)=>xx(i).toFixed(1)+','+yy(v).toFixed(1)).join(' ');
 return '<svg class="chart" viewBox="0 0 760 260" role="img" aria-label="검증된 일봉 종가 차트">'+guides+
   '<polyline fill="none" stroke="#1769e0" stroke-width="3" stroke-linecap="round" stroke-linejoin="round" points="'+points+'"/>'+
   '<text x="'+l+'" y="249" font-size="12" fill="#66768b">'+esc(cand[0].date)+'</text>'+
   '<text x="'+(l+w)+'" y="249" text-anchor="end" font-size="12" fill="#66768b">'+esc(cand.at(-1).date)+'</text></svg>';
}
function facts(rows){
 return '<div class="facts">'+rows.map(([name,value])=>'<div class="fact"><small>'+esc(name)+'</small><strong>'+value+'</strong></div>').join('')+'</div>';
}
function mUSD(v){if(!valid(v))return '—';const x=Number(v);return Math.abs(x)>=1000?(x<0?'-':'')+'$'+number(Math.abs(x)/1000,1)+'B':(x<0?'-':'')+'$'+number(Math.abs(x),0)+'M'}
function smallTable(head,rows){return '<div class="scroll section-spacing"><table class="tbl us-table-compact" style="min-width:560px"><thead><tr>'+head.map(h=>'<th>'+esc(h)+'</th>').join('')+'</tr></thead><tbody>'+rows.join('')+'</tbody></table></div>'}
function cashSection(m,model){
 const fin=model==='financial';
 const cf=m.cf_hist||[];
 const rows=cf.map(r=>'<tr><td>'+esc(r[0])+'</td><td>'+mUSD(r[1])+'</td><td>'+mUSD(r[2])+'</td><td class="'+css(r[3])+'">'+mUSD(r[3])+'</td><td>'+mUSD(r[4])+'</td><td>'+(valid(r[1])&&valid(r[4])&&r[4]>0?number(r[1]/r[4],2)+'x':'—')+'</td></tr>');
 const q=fin?chip('금융업: 예대·트레이딩 자산 변동이 영업현금흐름에 섞여 이익의 질 판정 제외','low'):m.ocf_ni_weak?chip('이익의 질 경고 · OCF/순이익 0.5 미만 2년','low'):m.fcf_neg_3y?chip(m.regulated_capex?'FCF 적자(규제 유틸리티 설비투자 구조 · 감점 제외)':'FCF 3년 연속 적자','low'):cf.length?chip('현금흐름 양호','good'):'';
 return '<h3 class="section-spacing">현금흐름 · 이익의 질</h3>'+
  facts([['FCF 3년 합계',mUSD(m.fcf_3y)],['FCF 수익률',valid(m.fcf_yield)?number(m.fcf_yield,1)+'%':'—'],
   ['영업현금흐름/순이익 (최근)',valid(m.ocf_ni)?number(m.ocf_ni,2)+'x':'—'],['이자보상배율 (EBIT/이자)',valid(m.int_cover)?number(m.int_cover,1)+'x':'—']])+
  '<div class="detail-kpi">'+q+(m.net_debt!=null?chip('순차입금 '+mUSD(m.net_debt)+(m.net_debt<0?' (순현금)':'')):'')+'</div>'+
  (rows.length?smallTable(['회계연도','영업현금흐름','CAPEX','FCF','순이익','OCF/순이익'],rows):'<p class="detail-note">Yahoo 현금흐름 시계열이 없습니다.</p>');
}
function returnSection(m){
 const sc=m.share_chg_3y;
 return '<h3 class="section-spacing">주주환원 · 희석</h3>'+
  facts([['배당수익률',valid(m.div_yield)?number(m.div_yield,2)+'%':'—'],['배당성향',valid(m.payout)?number(m.payout,0)+'%':'—'],
   ['자사주 매입 수익률',valid(m.buyback_yield)?number(m.buyback_yield,2)+'%':'—'],['총주주환원 수익률',valid(m.shareholder_yield)?number(m.shareholder_yield,2)+'%':'—'],
   ['발행주식수 3년 변화','<span class="'+(valid(sc)?(sc>10?'neg':sc<0?'pos':''):'')+'">'+pct1(sc)+'</span>'+(valid(sc)&&sc>10?' '+chip('희석 감점','low'):valid(sc)&&sc<-3?' '+chip('주식수 감소','good'):'')]])+
  '<p class="detail-note">최근 회계연도 현금흐름표 기준(배당·자사주 매입 ÷ 현재 시가총액). 주식수는 Yahoo 분할 조정 기준이며 0.5~2배 밖 변화는 분할로 보고 제외합니다.</p>';
}
function bandSection(m){
 const bar=(label,cur,band,pos,fmt)=>{
  if(!band)return '<div><small>'+label+'</small><strong>—</strong><div class="tiny">이력 3개 연도 미만</div></div>';
  const p=valid(pos)?Number(pos):null;
  return '<div><small>'+label+' · 현재 '+fmt(cur)+'</small><strong>'+(p==null?'—':'하단부터 '+number(p,0)+'%')+'</strong>'+
   '<div class="evidence"><i style="width:'+(p==null?0:p.toFixed(0))+'%"></i></div><div class="tiny">범위 '+fmt(band[0])+' ~ '+fmt(band[2])+' · 중앙 '+fmt(band[1])+'</div></div>';
 };
 const hist=(m.val_hist||[]).map(r=>'<tr><td>'+esc(r[0])+'</td><td>'+(valid(r[1])?number(r[1],1)+'배':'—')+'</td><td>'+(valid(r[2])?number(r[2],2)+'배':'—')+'</td></tr>');
 return '<h3 class="section-spacing">밸류에이션 밴드 (회계연도 말 기준)</h3><div class="score-dash" style="grid-template-columns:repeat(2,minmax(0,1fr))">'+
  bar('TTM PER',m.per,m.per_band,m.per_band_pos,v=>valid(v)?number(v,1)+'배':'—')+bar('PBR',m.pbr,m.pbr_band,m.pbr_band_pos,v=>valid(v)?number(v,2)+'배':'—')+'</div>'+
  (hist.length?smallTable(['회계연도 말','PER','PBR'],hist):'')+
  '<p class="detail-note">각 회계연도 말 시가총액(월말 종가 비율 × 주식수 비율로 환산) ÷ 그 해 순이익·자본. 0%=과거 최저, 100%=과거 최고 수준입니다.</p>';
}
function earningsSection(m){
 const d=m.days_to_earnings,sh=(m.surprise_hist||[]).slice().reverse();
 const rows=sh.map(r=>'<tr><td>'+esc(r[0])+'</td><td>'+(valid(r[1])?number(r[1],2):'—')+'</td><td>'+(valid(r[2])?number(r[2],2):'—')+'</td><td class="'+css(r[3])+'">'+pct1(r[3])+'</td></tr>');
 return '<h3 class="section-spacing">실적 일정 · 서프라이즈</h3>'+
  facts([['다음 실적 발표',esc(m.next_earnings||'미확인')+(valid(d)&&d>=0?' (D-'+d+')':'')],['최근 4분기 평균 서프라이즈',pct1(m.surprise_avg)],
   ['애널리스트 (EPS / 목표가)',number(m.n_est,0)+'명 / '+number(m.n_target,0)+'명'],['평균 목표가 1M 변화',valid(m.target_chg_1m)?pct1(m.target_chg_1m):'이력 누적 중']])+
  (rows.length?smallTable(['분기','실제 EPS','예상 EPS','서프라이즈'],rows):'');
}
function peerSection(t){
 const peers=fundamentalOrder(data.items.filter(x=>x.sector_key&&x.sector_key===t.sector_key&&confident(x)));
 let list=peers.slice(0,5);if(confident(t)&&!list.includes(t))list=[...list,t];
 if(!list.length)return '';
 const rows=list.map(x=>{const m=x.fund.metrics||{};return '<tr'+(x===t?' style="background:#eef5ff"':'')+' data-ticker="'+esc(x.ticker)+'" tabindex="0" role="button"><td><b>'+esc(x.ticker)+'</b><small>'+esc(x.name)+'</small></td><td class="mono">'+number(x.fundamental_score,1)+'</td><td>'+(valid(m.fper)?number(m.fper,1)+'배':'—')+'</td><td>'+(valid(m.peg)?number(m.peg,2):'—')+'</td><td>'+pct1(m.eps_growth_fwd)+'</td><td>'+(valid(m.roe)?number(m.roe,1)+'%':'—')+'</td><td>'+(valid(m.opm_ttm)?number(m.opm_ttm,1)+'%':'—')+'</td><td>'+pct1(m.revision_3m)+'</td></tr>'});
 return '<h3 class="section-spacing">Peer 비교 · '+esc(t.sector_label||t.sector_key)+' 상위 5</h3>'+smallTable(['종목','점수','Fwd PER','PEG','EPS 성장','ROE','영업이익률','Revision 3M'],rows);
}
function histSection(f){
 const h=(f&&f.hist)||{},hm=(fund.meta||{}).history||{};
 return '<div class="detail-kpi">'+chip('순위·점수 이력 '+number(hm.sessions||0,0)+'거래일 누적')+(h.d1?chip('전일 대비 순위 '+(h.d1[1]>0?'▲':h.d1[1]<0?'▼':'')+number(Math.abs(h.d1[1]||0),0)+' · 점수 '+(h.d1[0]>0?'+':'')+number(h.d1[0],1)):'')+
  (h.d4w?chip('4주 대비 순위 '+(h.d4w[1]>0?'▲':h.d4w[1]<0?'▼':'')+number(Math.abs(h.d4w[1]||0),0)+' · 점수 '+(h.d4w[0]>0?'+':'')+number(h.d4w[0],1)):'')+(h.new_top20?chip('TOP20 신규 진입','good'):'')+'</div>';
}
function details(t){
 const f=t.fund||{},m=f.metrics||{},s=f.score||{},meta=fund.meta||{};
 const labels=meta.labels||{},groupNames=meta.groups||{},models=meta.models||{};
 const score=valid(t.fundamental_score)?number(t.fundamental_score,1):'미발행';
 const g=t.fundamental_grade||'데이터 부족';
 const groupHtml=Object.entries(s.groups||{}).map(([k,v])=>{
   const w=v[1]?Math.max(0,Math.min(100,v[0]/v[1]*100)):0;
   return '<div><small>'+esc(groupNames[k]||k)+'</small><strong>'+number(v[0],1)+'<span class="tiny"> / '+number(v[1],0)+'</span></strong>'+
    '<div class="evidence"><i style="width:'+w.toFixed(0)+'%"></i></div></div>';
 }).join('')||'<div><small>점수</small><strong>—</strong></div>';
 const detailRows=(s.detail||[]).map(d=>'<tr><td>'+esc(groupNames[d[0]]||d[0])+'</td><td>'+esc(labels[d[1]]||d[1])+'</td>'+
   '<td class="mono">'+number(d[3],1)+' / '+number(d[2],0)+'</td><td>'+(d[4]?'':chip('중립 50%','low')+' ')+'<small>'+esc(d[5]||'')+'</small></td></tr>').join('');
 const pens=(s.penalties||[]).map(p=>chip('−'+p[0]+' '+p[1],'low')).join(' ');
 $('stockDetail').innerHTML='<div class="dhead"><div><span class="eyebrow">'+esc(t.exchange||'US EXCHANGE')+' · '+esc((t.indices||[]).join(' / ')||'지수 외')+'</span>'+
  '<h3>'+esc(t.name)+' <span class="muted">('+esc(t.ticker)+')</span></h3>'+
  '<small>'+esc(t.sector_key||'—')+' · '+esc(t.sector_label||'업종 확인 필요')+' · '+esc(t.industry||'')+'</small></div>'+
  chip(g+(f.rank?' · 전체 '+f.rank+'위':''),gradeClass(g))+'</div>'+
  '<div class="principal">'+(t.fund?'모델: <b>'+esc(models[s.model]||s.model||'—')+'</b> · 점수 '+score+' / 100 (기본 '+number(s.base,1)+(s.penalty?' − 감점 '+number(s.penalty,0):'')+') · 데이터 Coverage '+number(Number(s.coverage||0)*100,0)+'% · 기준 '+esc(meta.as_of||'—')+' ET · 수집 '+esc(String(f.fetched_at||'').slice(0,10)||'—'):
   '이 종목은 Fundamental 평가 범위(3대 지수 구성종목)에 없거나 데이터 수집에 실패했습니다.')+
  (pens?'<br>'+pens:'')+'</div>'+(t.fund?histSection(f):'')+
  facts([['현재 종가',usd(t.close||f.price)],['Fundamental',score],['시가총액',marketCapUSD(m.mcap||t.screener_marketcap_usd)],
   ['12M Forward PER',valid(m.fper)?number(m.fper,1)+'배':(m.fwd_eps_negative?'적자':'—')],['PEG',valid(m.peg)?number(m.peg,2):'—'],
   ['EPS 성장 올해 / 내년',pct1(m.eps_growth_fwd)+' / '+pct1(m.eps_growth_fwd2)],['매출 성장(올해 컨센서스)',pct1(m.sales_growth_fwd)],
   ['ROE · 영업이익률',(valid(m.roe)?number(m.roe,1)+'%':'—')+' · '+(valid(m.opm_ttm)?number(m.opm_ttm,1)+'%':'—')],
   ['EPS Revision 3M / 1M',pct1(m.revision_3m)+' / '+pct1(m.revision_1m)],['평균 목표가 · 상승여력',usd(m.target)+' · '+pct1(m.upside)],['애널리스트',analystTxt(m)+(m.thin_coverage?' · 얇음':'')],['다음 실적 발표',esc(m.next_earnings||'미확인')+(valid(m.days_to_earnings)&&m.days_to_earnings>=0?' (D-'+m.days_to_earnings+')':'')],
   ['배당수익률',valid(m.div_yield)?number(m.div_yield,2)+'%':'—'],['순차입금/EBITDA',m.debt_ebitda===-1?'순현금':m.debt_ebitda===99?'EBITDA 적자':times(m.debt_ebitda)]])+
  '<div class="twocol section-spacing"><div><h3>최근 일봉 · 가격 추이</h3>'+chart(t.chart||[])+
  '<p class="detail-note">USD 종가 · '+esc(t.price_date||'거래일 미확인')+' · '+esc(t.price_source||'검증 소스 미확인')+'. 가격·차트는 Fundamental 점수에 넣지 않습니다.</p></div>'+
  '<div><h3>Fundamental 5개 영역</h3><div class="score-dash">'+groupHtml+'</div>'+
  '<p class="detail-note">성장 25 · 수익성 20 · 밸류에이션 25 · 실적 전망 20 · 재무안정성 10 (업종 모델별 배점 차이). 데이터가 없는 항목은 0점이 아니라 중립 50%로 계산합니다.</p></div></div>'+
  (detailRows?'<h3 class="section-spacing">항목별 점수 · 근거</h3><div class="scroll"><table class="tbl us-table-compact"><thead><tr><th>영역</th><th>항목</th><th>점수</th><th>근거</th></tr></thead><tbody>'+detailRows+'</tbody></table></div>':'')+
  (t.fund?'<div class="twocol section-spacing"><div>'+cashSection(m,s.model)+'</div><div>'+returnSection(m)+'</div></div>'+
   '<div class="twocol section-spacing"><div>'+bandSection(m)+'</div><div>'+earningsSection(m)+'</div></div>'+peerSection(t):'');
 document.querySelectorAll('#stockDetail tr[data-ticker]').forEach(tr=>tr.addEventListener('click',()=>choose(tr.dataset.ticker)));
 $('volumeFlow').innerHTML='<h3>'+esc(t.ticker)+' · 최근 5거래일 거래량</h3>'+
  facts([['5D 가격 변화',pct(t.return5d)],['상대거래량',valid(t.volume_ratio)?number(t.volume_ratio)+'×':'—'],
   ['5D OBV 방향',esc((t.flow5d||{}).obv_trend||'미확인')],['5D 거래량',(t.flow5d||{}).volume==null?'—':number(t.flow5d.volume,0)+'주']])+
  '<p class="detail-note">단기 거래량·OBV는 미국장 매매 압력의 간접 참고 지표이며, 한국처럼 외국인·기관·개인별 순매수로 식별할 수 없습니다.</p>';
 const lt=encodeURIComponent(t.ticker||'');
 $('researchLinks').innerHTML='<h3>'+esc(t.ticker)+' · 컨센서스 / 공시 원문 확인</h3>'+
  '<p class="desc">점수에 쓴 컨센서스(EPS·매출 추정치, 30/90일 추정 변화, 목표주가)는 Yahoo Finance 기준입니다. 원문은 아래에서 확인하세요.</p>'+
  '<div class="links"><a class="btn" href="https://finance.yahoo.com/quote/'+lt+'/analysis/" rel="noopener noreferrer" target="_blank">Yahoo 애널리스트 추정 ↗</a>'+
  '<a class="btn" href="https://www.nasdaq.com/market-activity/stocks/'+encodeURIComponent(String(t.ticker||'').toLowerCase())+'/earnings" rel="noopener noreferrer" target="_blank">Nasdaq 실적·서프라이즈 ↗</a>'+
  '<a class="btn" href="https://www.sec.gov/edgar/search/#/q='+lt+'" rel="noopener noreferrer" target="_blank">SEC EDGAR 공시 ↗</a></div>';
 document.title=t.ticker+' | US Stock Research · MY Stock Room';
}
function choose(ticker,scroll=true){
 const t=byTicker.get(ticker);if(!t)return;
 selected=t;details(t);
 if(scroll)$('deepdive').scrollIntoView({behavior:'smooth',block:'start'});
}
function search(){
 query=$('tickerSearch').value.trim().toLowerCase();
 renderAll();
 const exact=data.items.find(t=>t.ticker.toLowerCase()===query);
 if(exact){choose(exact.ticker);return}
 const entries=relevant();
 if(entries.length===1)choose(entries[0].ticker);
 if(entries.length===0)$('universeInfo').textContent='검색 결과 없음 · 티커를 확인하세요.';
}
async function boot(){
 try{
  const [response,fres]=await Promise.all([
   fetch('./data/us-market.json?v='+Date.now(),{cache:'no-store'}),
   fetch('./data/us-fundamentals.json?v='+Date.now(),{cache:'no-store'}).catch(e=>({ok:false,status:e.message}))]);
  if(!response.ok)throw new Error('HTTP '+response.status);
  const payload=await response.json();if(!payload||!Array.isArray(payload.items))throw new Error('Invalid US market payload');
  data=payload;byTicker=new Map(data.items.map(t=>[t.ticker,t]));
  try{
   if(!fres.ok)throw new Error('HTTP '+fres.status);
   const fp=await fres.json();if(!fp||!fp.items)throw new Error('invalid payload');
   fund=fp;
  }catch(e){fundError=e.message||String(e)}
  attachFund();
  const meta=data.meta||{},fm=fund.meta||{},stats=data.items.filter(t=>valid(t.close)).length;
  const scored=data.items.filter(t=>valid(t.fundamental_score)).length;
  $('usUniverseCount').textContent=number(data.items.length,0);
  $('usQuoteCount').textContent=number(stats,0);
  $('usSectorCount').textContent=number(data.items.filter(t=>t.sector_key).length,0);
  $('usFundCount').textContent=number(scored,0);
  $('updated').textContent='종가 '+(meta.as_of||'미확인')+' ET · Fundamental '+(fm.as_of||'미확인')+' ET';
  $('marketNotice').textContent='미국 상장 후보 '+data.items.length.toLocaleString('ko-KR')+'개 / 동일 거래일 종가 '+stats+'개 / Fundamental 점수 '+scored+'개 ('+(fm.universe||'3대 지수 구성종목')+'). '+
   'Fundamental은 '+(fm.source||'Yahoo Finance 컨센서스')+' 기준이며, KR 페이지와 같은 성장·수익·밸류·실적 전망·안정 5개 영역 100점 모델입니다. '+
   'US Investment Sector 44개는 내부 투자분류(공식 GICS 아님)입니다. 가격은 USD, 거래일은 ET.'+
   (fundError?' · Fundamental 데이터 오류: '+fundError:'');
  indexCards();renderSectors();
  try{macroCards();staleBadge();}catch(e){console.warn('macro',e)}
  setUsMode('fundamental',false);
  // Deep dive opens on Fundamental #1 (no empty placeholder state).
  const first=(fund.top20||[]).find(x=>byTicker.has(x))||fundamentalOrder(data.items.filter(confident))[0]?.ticker;
  if(first)choose(first,false);
  if(!data.items.length)$('stockDetail').textContent='미국장 검증 대상이 없습니다.';
 }catch(e){
  $('updated').textContent='미국장 데이터 확인 실패';
  $('marketNotice').textContent='미국장 데이터 오류: '+e.message+' · 임의 종가/점수 생성 없이 이전 페이지를 유지합니다.';
  $('universeInfo').textContent='수집 실패';$('fundRows').innerHTML='<tr><td colspan="10">검증된 자료가 없습니다.</td></tr>';
 }
}
document.querySelectorAll('[data-nav-mode]').forEach(btn=>btn.addEventListener('click',()=>setUsMode('fundamental',false)));
document.querySelectorAll('[data-index]').forEach(btn=>btn.addEventListener('click',()=>{
 selectedIndex=btn.dataset.index;sectorKey='ALL';
 document.querySelectorAll('[data-index]').forEach(x=>x.classList.toggle('active',x===btn));
 renderSectors();renderAll();
}));
$('tickerSearch').addEventListener('input',()=>{
 query=$('tickerSearch').value.trim().toLowerCase();renderAll();
});
$('tickerSearch').addEventListener('keydown',e=>{if(e.key==='Enter')search()});
$('searchButton').addEventListener('click',search);
boot();
})();
