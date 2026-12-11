/* MY Stock Room US v3 (2026-12-11): fundamental-only US page. KR fundamental-v3 structure applied to US index members. */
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
  ((s.flags||[]).includes('peak_margin')?'<small>피크 마진 상한</small>':'');
}
function growthCell(m){
 return '<span class="'+css(m.eps_growth_fwd)+'">'+pct1(m.eps_growth_fwd)+'</span> / <span class="'+css(m.eps_growth_fwd2)+'">'+pct1(m.eps_growth_fwd2)+'</span>'+
  '<small>EPS 올해 / 내년 · 매출 '+pct1(m.sales_growth_fwd)+'</small>';
}
function profitCell(m){return (valid(m.roe)?'ROE '+number(m.roe,1)+'%':'ROE —')+'<small>영업이익률 '+(valid(m.opm_ttm)?number(m.opm_ttm,1)+'%':'—')+'</small>'}
function valueCell(m){return (valid(m.fper)?number(m.fper,1)+'배':(m.fwd_eps_negative?'적자':'—'))+'<small>PEG '+(valid(m.peg)?number(m.peg,2):'—')+' · PBR '+(valid(m.pbr)?number(m.pbr,2):'—')+'</small>'}
function estCell(m){return '<span class="'+css(m.revision_3m)+'">'+pct1(m.revision_3m)+'</span><small>1M '+pct1(m.revision_1m)+' · 목표가 '+pct1(m.upside)+'</small>'}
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
   return domRow(t,[i+1,'<b>'+esc(t.name)+'</b><small>'+esc(t.ticker)+'</small>',
    '<span class="tiny">'+esc(t.sector_key||'—')+'</span><br>'+esc(t.sector_label||'미분류'),
    '<b class="mono">'+number(t.fundamental_score,1)+'</b>',gradeCell(t),
    growthCell(m),profitCell(m),valueCell(m),estCell(m),
    '<small>'+esc(sel[s.model]||s.model||'—')+'</small>']);
 }).join('')||'<tr><td colspan="10">'+(fundError?'Fundamental 데이터를 불러오지 못했습니다.':'이 범위에는 점수가 발행된 종목이 없습니다.')+'</td></tr>';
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
function renderThemes(){
 const themes=(data.theme_popularity||[]).filter(t=>Number(t.members||0)>0);
 const verified=themes.filter(t=>valid(t.popularity_score));
 const monitor=themes.sort((a,b)=>{
  return Number(b.popularity_score??-1)-Number(a.popularity_score??-1)||
     Number(b.price_momentum_20d??-999)-Number(a.price_momentum_20d??-999);
 }).slice(0,10);
 $('themeTitle').textContent=verified.length?'미국 인기 Theme TOP10':'미국 Theme 가격 모니터링 10';
 $('themeNotice').textContent=verified.length?
  '검증된 Popularity Score 기준. 종목별 수혜 단계는 VERIFIED REVENUE / CONTRACT / NARRATIVE ONLY로 구분합니다.':
  'Theme 인기점수는 뉴스·실적 수혜와 거래대금 증가 근거가 부족하여 미발행입니다. 아래 테마는 해당 종목들의 20D 가격 변화로만 정렬한 관심 목록이며 실제 인기 순위나 매출 수혜 확정이 아닙니다.';
 $('themeRows').innerHTML=monitor.map((t,i)=>{
  const breadth=valid(t.price_breadth)?number(Number(t.price_breadth)*100,1)+'%':'—';
  return '<tr><td>'+(verified.length&&valid(t.popularity_score)?i+1:chip('관찰'))+'</td>'+
    '<td><b>'+esc(t.theme)+'</b></td><td>'+number(t.members,0)+'</td>'+
    '<td>'+number(t.sector_count,0)+'개</td>'+
    '<td>'+esc((t.representative_tickers||[]).slice(0,3).join(' · ')||'—')+'</td>'+
    '<td class="'+css(t.price_momentum_20d)+'">'+pct(t.price_momentum_20d)+'</td>'+
    '<td>'+breadth+'</td>'+
    '<td>'+(valid(t.popularity_score)?number(t.popularity_score,1):chip('미발행'))+'</td>'+
    '<td>'+chip(t.monetization_stage||'NARRATIVE ONLY')+'</td></tr>';
 }).join('')||'<tr><td colspan="9">Theme 가격 확인 대상이 없습니다.</td></tr>';
}
function renderThemeTop3(){
 const byName=new Map();
 data.items.filter(t=>inIndexScope(t) &&
 (!query||(t.ticker+' '+t.name).toLowerCase().includes(query))).forEach(t=>{
  (t.primary_themes||[]).forEach(theme=>{
   if(!byName.has(theme.theme))byName.set(theme.theme,[]);
   byName.get(theme.theme).push({stock:t,theme});
  });
 });
 let shown=0;
 const rows=[];
 for(const th of data.themes||[]){
  const list=byName.get(th.name)||[];
  if(!list.length)continue;
  shown++;
  list.sort((a,b)=>Number(confident(b.stock))-Number(confident(a.stock))||
   Number(b.stock.fundamental_score||0)-Number(a.stock.fundamental_score||0)||
   Number(b.stock.close!=null)-Number(a.stock.close!=null)||
   a.stock.ticker.localeCompare(b.stock.ticker));
  const top=list.slice(0,3),labels=top.map(x=>'<button class="btn" data-choose="'+esc(x.stock.ticker)+'">'+esc(x.stock.ticker)+'</button>').join(' ');
  const stages=new Set(top.map(x=>x.theme.status));
  rows.push('<tr><td><b>'+esc(th.name)+'</b><small>관련 후보 '+list.length+'개</small></td><td>'+
    new Set(top.map(x=>x.stock.sector_key).filter(Boolean)).size+'개</td>'+
    '<td>'+labels+'</td><td>'+chip(stages.size===1?[...stages][0]:'NARRATIVE ONLY')+'</td></tr>');
 }
 $('themeTop3Rows').innerHTML=rows.join('')||'<tr><td colspan="4">검증 가능한 Theme 연결 후보가 없습니다.</td></tr>';
 $('themeTop3Status').textContent='32개 Theme 중 근거 또는 명시된 초기 후보 사전에 의해 연결된 '+shown+'개 Theme만 표시합니다. NARRATIVE ONLY는 실적 수혜 확인이 아닙니다.';
}
function renderInvestment(){
 const summary=data.investment_best5||{};
 $('investmentStatus').textContent=summary.note||'Risk/Reward·Catalyst 등 검증된 정보가 부족하여 Investment BEST5는 미발행입니다.';
 const results=(summary.ranking||[]).filter(x=>valid(x.investment_score)).slice(0,5);
 $('best5TableWrap').style.display=results.length?'block':'none';
 $('best5Rows').innerHTML=results.map((r,i)=>'<tr><td>'+(i+1)+'</td><td>'+esc(r.ticker)+'</td>'+
   '<td>'+number(r.fundamental_score,1)+'</td><td>'+number(r.investment_score,1)+'</td>'+
   '<td>'+esc(r.risk_reward||'미확인')+'</td><td>'+esc(r.evidence||'검증 미완료')+'</td></tr>').join('')||
  '<tr><td colspan="6">Fundamental 60 + Valuation/RR 20 + Catalyst 10 + Technical 5 + Liquidity 5의 검증이 완료되지 않아 BEST5를 발행하지 않습니다.</td></tr>';
}
function renderAll(){
 const scopeRows=relevant(),fundRows=scopeRows.filter(t=>valid(t.fundamental_score));
 $('universeInfo').textContent=(selectedIndex==='INDEX3'?'3대 대표지수 통합 · ':selectedIndex==='ALL'?'미국 전체 (지수 외 종목은 점수 없음) · ':'선택 지수 · ')+
  '현재 '+scopeRows.length.toLocaleString('ko-KR')+
  '개 / 동일 거래일 종가 '+scopeRows.filter(t=>valid(t.close)).length+
  '개 / Fundamental 점수 '+fundRows.length+'개';
 renderSectorRank();renderFundamental();renderThemes();
 renderSectorTop3();renderThemeTop3();renderInvestment();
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
function details(t){
 const f=t.fund||{},m=f.metrics||{},s=f.score||{},meta=fund.meta||{};
 const labels=meta.labels||{},groupNames=meta.groups||{},models=meta.models||{};
 const score=valid(t.fundamental_score)?number(t.fundamental_score,1):'미발행';
 const g=t.fundamental_grade||'데이터 부족';
 const themeHtml=(t.primary_themes||[]).map(x=>chip(x.theme+' · '+x.status)).join(' ');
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
  (pens?'<br>'+pens:'')+'</div>'+
  facts([['현재 종가',usd(t.close||f.price)],['Fundamental',score],['시가총액',marketCapUSD(m.mcap||t.screener_marketcap_usd)],
   ['12M Forward PER',valid(m.fper)?number(m.fper,1)+'배':(m.fwd_eps_negative?'적자':'—')],['PEG',valid(m.peg)?number(m.peg,2):'—'],
   ['EPS 성장 올해 / 내년',pct1(m.eps_growth_fwd)+' / '+pct1(m.eps_growth_fwd2)],['매출 성장(올해 컨센서스)',pct1(m.sales_growth_fwd)],
   ['ROE · 영업이익률',(valid(m.roe)?number(m.roe,1)+'%':'—')+' · '+(valid(m.opm_ttm)?number(m.opm_ttm,1)+'%':'—')],
   ['EPS Revision 3M / 1M',pct1(m.revision_3m)+' / '+pct1(m.revision_1m)],['평균 목표가 · 상승여력',usd(m.target)+' · '+pct1(m.upside)],
   ['배당수익률',valid(m.div_yield)?number(m.div_yield,2)+'%':'—'],['순차입금/EBITDA',m.debt_ebitda===-1?'순현금':m.debt_ebitda===99?'EBITDA 적자':times(m.debt_ebitda)]])+
  '<div class="twocol section-spacing"><div><h3>최근 일봉 · 가격 추이</h3>'+chart(t.chart||[])+
  '<p class="detail-note">USD 종가 · '+esc(t.price_date||'거래일 미확인')+' · '+esc(t.price_source||'검증 소스 미확인')+'. 가격·차트는 Fundamental 점수에 넣지 않습니다.</p></div>'+
  '<div><h3>Fundamental 5개 영역</h3><div class="score-dash">'+groupHtml+'</div>'+
  '<p class="detail-note">성장 25 · 수익성 20 · 밸류에이션 25 · 실적 전망 20 · 재무안정성 10 (업종 모델별 배점 차이). 데이터가 없는 항목은 0점이 아니라 중립 50%로 계산합니다.</p></div></div>'+
  (detailRows?'<h3 class="section-spacing">항목별 점수 · 근거</h3><div class="scroll"><table class="tbl us-table-compact"><thead><tr><th>영역</th><th>항목</th><th>점수</th><th>근거</th></tr></thead><tbody>'+detailRows+'</tbody></table></div>':'')+
  '<h3 class="section-spacing">Theme 후보 · 수익화 단계</h3><div class="detail-kpi">'+(themeHtml||chip('테마 관련성 검증 필요'))+'</div>';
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
function choose(ticker){
 const t=byTicker.get(ticker);if(!t)return;
 selected=t;details(t);
 $('deepdive').scrollIntoView({behavior:'smooth',block:'start'});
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
  setUsMode('fundamental',false);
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
