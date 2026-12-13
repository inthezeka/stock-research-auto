/* Fair multiple (research view). Data: data/fair-multiple.json, built daily by
   scripts/update_fair_multiple.py. Not used by Fundamental scores or signals. */
(function(){
  'use strict';
  const root=document.getElementById('fairmult');
  if(!root)return;
  const $=id=>document.getElementById(id);
  const esc=s=>String(s==null?'':s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const ok=v=>typeof v==='number'&&Number.isFinite(v);
  const won=v=>ok(v)?Math.round(v).toLocaleString('ko-KR')+'원':'—';
  const x=(v,d=1)=>ok(v)?v.toFixed(d)+'x':'—';
  const pct=(v,d=1)=>ok(v)?(v>0?'+':'')+v.toFixed(d)+'%':'—';
  const plain=(v,d=1,u='%')=>ok(v)?v.toFixed(d)+u:'—';
  const gapChip=g=>!ok(g)?'<span class="chip">산출 불가</span>':
    g<=-15?'<span class="chip up">'+pct(g)+' · 저평가</span>':g>=15?'<span class="chip down">'+pct(g)+' · 고평가</span>':'<span class="chip flat">'+pct(g)+' · 적정권</span>';
  const cap=v=>!ok(v)?'—':v>=1e12?(v/1e12).toFixed(1)+'조':Math.round(v/1e8).toLocaleString('ko-KR')+'억';
  let D=null,items=[],current='356860',side='under',sector='all',showLow=false;

  function kpis(){
    const f=D.models.fper,p=D.models.pbr,bt=(D.backtest&&D.backtest.years)||[];
    const spread=bt.map(y=>y.q1_median-y.q5_median).filter(ok);
    const avg=spread.length?spread.reduce((a,b)=>a+b,0)/spread.length:null;
    const valued=items.filter(i=>i.status==='OK').length,normal=items.filter(i=>i.confidence==='NORMAL').length;
    $('fmKpis').innerHTML=[
      ['분석 종목',valued.toLocaleString('ko-KR')+'개','전체 '+D.universe+'개 중 · 신뢰도 보통 '+normal+'개','기준 '+esc(D.as_of)],
      ['Forward PER 모델','R² '+f.validation.r2.toFixed(2),'교차검증 · 업종 중앙값 R² '+f.validation.r2_sector_median.toFixed(2),'컨센서스 '+f.fitted+'종목 학습'],
      ['PBR 모델','R² '+p.validation.r2.toFixed(2),'교차검증 · 업종 중앙값 R² '+p.validation.r2_sector_median.toFixed(2),p.fitted+'종목 학습'],
      ['과거 검증 (PBR)',ok(avg)?(avg>0?'+':'')+avg.toFixed(1)+'%p':'—','저평가 20% − 고평가 20% 다음 해 중앙 수익률',bt.length+'개 연도 평균 · '+bt.filter(y=>y.q1_median>y.q5_median).length+'개 연도 우위']
    ].map(([a,b,c,d])=>'<div class="card kpi"><small>'+a+'</small><strong>'+b+'</strong><div class="line">'+c+'</div><div class="asof">'+d+'</div></div>').join('');
  }

  function modelRow(label,m,key){
    if(!m)return '<tr><td>'+label+'</td><td colspan="5" class="muted">'+(key==='fper'?'컨센서스 없음 · 미적용':'—')+'</td></tr>';
    const note=m.status==='OK'?'':'<small>'+esc(m.reason||'')+'</small>';
    return '<tr><td><b>'+label+'</b>'+note+'</td><td>'+x(m.multiple,2)+'</td><td><b>'+x(m.fair,2)+'</b></td><td>'+x(m.fair_low,1)+' ~ '+x(m.fair_high,1)+'</td><td>'+won(m.basis)+'<small>'+(key==='fper'?'12M Fwd EPS':'BPS')+'</small></td><td><b>'+won(m.fair_price)+'</b></td></tr>';
  }
  function drivers(m){
    if(!m||!m.drivers)return '';
    return m.drivers.map(d=>'<span class="chip '+(d.effect_pct>=0?'up':'down')+'">'+esc(d.label)+' '+pct(d.effect_pct,0)+'</span>').join(' ');
  }
  function detail(){
    const it=D.items[current];
    const box=$('fmDetail');
    if(!it){box.innerHTML='<p class="muted">종목을 찾을 수 없습니다.</p>';return}
    const inp=it.inputs||{},sec=D.sector_labels[it.sector]||it.sector||'—';
    box.innerHTML=
      (it.confidence==='LOW'?'<div class="notice" style="margin:0 0 12px;border-color:#f3dfb1;background:#fffaf0;color:#7a4b0a"><b>신뢰도 낮음</b> · '+(it.flags||[]).map(esc).join(' / ')+'</div>':'')+'<div class="chead"><h3 style="margin:0">'+esc(it.name)+' <span class="muted" style="font-weight:600">'+esc(current)+' · '+esc(it.market)+' · '+esc(sec)+'</span></h3>'+gapChip(it.gap_pct)+'</div>'+
      '<div class="grid3" style="margin:6px 0 12px">'+
        '<div class="kpi"><small>현재가 ('+esc(it.price_date||'')+')</small><strong>'+won(it.price)+'</strong></div>'+
        '<div class="kpi"><small>종합 적정주가</small><strong>'+won(it.fair_price)+'</strong><div class="line">'+(it.status==='OK'?'두 모델의 오차 가중 평균':esc(it.reason||''))+'</div></div>'+
        '<div class="kpi"><small>적정가 대비 현재가</small><strong class="'+(ok(it.gap_pct)?(it.gap_pct<0?'pos':'neg'):'')+'">'+pct(it.gap_pct)+'</strong><div class="line">음수면 적정가보다 싸게 거래</div></div>'+
      '</div>'+
      '<div class="scroll"><table class="tbl"><thead><tr><th>모델</th><th>현재 배수</th><th>적정 배수</th><th>범위(±1σ)</th><th>기준 주당값</th><th>적정주가</th></tr></thead><tbody>'+
        modelRow('Forward PER',it.fper,'fper')+modelRow('PBR',it.pbr,'pbr')+'</tbody></table></div>'+
      '<div style="margin-top:12px;font-size:12.5px;line-height:2"><b>적정 배수를 움직인 요인</b> (시장 평균 기업 대비)<br>'+
        (it.fper?'Forward PER: '+drivers(it.fper)+'<br>':'')+(it.pbr?'PBR: '+drivers(it.pbr):'')+'</div>'+
      '<div class="cnote">입력값 · 매출 성장률 '+plain(inp.sales_growth)+' · 영업이익 증가율 '+plain(inp.op_growth)+' · 영업이익률 '+plain(inp.opm)+' · ROE '+plain(inp.roe)+' · 부채비율 '+plain(inp.debt)+' · 시가총액 '+cap(inp.marketcap)+' · 성장률 기준 '+(inp.consensus?'컨센서스 차기 연도':'최근 연간 실적')+'</div>';
  }

  function table(){
    let rows=items.filter(i=>i.status==='OK'&&ok(i.gap_pct)&&(sector==='all'||i.sector===sector)&&(showLow||i.confidence!=='LOW'));
    rows.sort((a,b)=>side==='under'?a.gap_pct-b.gap_pct:b.gap_pct-a.gap_pct);
    const n=rows.length;rows=rows.slice(0,30);
    $('fmCount').textContent=n+'개 중 상위 '+rows.length+'개'+(showLow?' · 신뢰도 낮음 포함':' · 신뢰도 보통만');
    $('fmTbl').innerHTML='<table class="tbl"><thead><tr><th>종목</th><th>업종</th><th>현재가</th><th>종합 적정주가</th><th>괴리</th><th>Fwd PER 현재 → 적정</th><th>PBR 현재 → 적정</th></tr></thead><tbody>'+
      rows.map(i=>'<tr data-code="'+esc(i.code)+'" style="cursor:pointer"><td><b>'+esc(i.name)+'</b><small>'+esc(i.code)+' · '+esc(i.market)+'</small></td><td style="text-align:left">'+esc(D.sector_labels[i.sector]||i.sector)+'</td><td>'+won(i.price)+'</td><td><b>'+won(i.fair_price)+'</b></td><td>'+gapChip(i.gap_pct)+(i.confidence==='LOW'?'<small title="'+esc((i.flags||[]).join(' / '))+'">신뢰도 낮음</small>':'')+'</td><td>'+(i.fper?x(i.fper.multiple)+' → <b>'+x(i.fper.fair)+'</b>':'<span class="muted">—</span>')+'</td><td>'+(i.pbr?x(i.pbr.multiple,2)+' → <b>'+x(i.pbr.fair,2)+'</b>':'—')+'</td></tr>').join('')+'</tbody></table>';
  }

  function coef(){
    const keys=D.models.fper.coefficients.map(c=>c.key);
    const by=k=>Object.fromEntries(D.models[k].coefficients.map(c=>[c.key,c]));
    const f=by('fper'),p=by('pbr');
    const cell=c=>c?'<span class="'+(c.per_1sd_pct>=0?'pos':'neg')+'">'+pct(c.per_1sd_pct)+'</span>':'—';
    $('fmCoef').innerHTML='<table class="tbl" style="min-width:0"><thead><tr><th>변수 (1 표준편차 높을 때)</th><th>Fwd PER</th><th>PBR</th></tr></thead><tbody>'+
      keys.map(k=>'<tr><td>'+esc(f[k].label)+'</td><td>'+cell(f[k])+'</td><td>'+cell(p[k])+'</td></tr>').join('')+'</tbody></table>';
    const fs=D.models.fper.sectors,ps=Object.fromEntries(D.models.pbr.sectors.map(s=>[s.key,s.base]));
    $('fmSector').innerHTML='<table class="tbl" style="min-width:0"><thead><tr><th>업종 (다른 조건이 평균일 때)</th><th>기준 Fwd PER</th><th>기준 PBR</th></tr></thead><tbody>'+
      fs.map(s=>'<tr><td>'+esc(s.label)+'</td><td>'+x(s.base)+'</td><td>'+x(ps[s.key],2)+'</td></tr>').join('')+'</tbody></table>';
  }

  function controls(){
    const opts=items.filter(i=>i.name).sort((a,b)=>a.name.localeCompare(b.name,'ko'));
    $('fmList').innerHTML=opts.map(i=>'<option value="'+esc(i.name+' '+i.code)+'">').join('');
    const input=$('fmSearch');
    const pick=()=>{const v=input.value.trim();const m=v.match(/[0-9A-Z]{6}$/);let code=m&&D.items[m[0]]?m[0]:null;
      if(!code){const hit=opts.find(i=>i.name===v)||opts.find(i=>i.name.includes(v)||i.code===v);code=hit&&hit.code}
      if(code){current=code;detail()}};
    input.addEventListener('change',pick);input.addEventListener('keydown',e=>{if(e.key==='Enter')pick()});
    const secs=[...new Set(items.map(i=>i.sector).filter(Boolean))].sort((a,b)=>(D.sector_labels[a]||a).localeCompare(D.sector_labels[b]||b,'ko'));
    $('fmSectorSel').innerHTML='<option value="all">전체 업종</option>'+secs.map(s=>'<option value="'+esc(s)+'">'+esc(D.sector_labels[s]||s)+'</option>').join('');
    $('fmSectorSel').addEventListener('change',e=>{sector=e.target.value;table()});
    const seg=$('fmSide');
    seg.innerHTML='<button type="button" data-v="under" class="on">저평가 순</button><button type="button" data-v="over">고평가 순</button>';
    seg.addEventListener('click',e=>{const b=e.target.closest('button');if(!b)return;side=b.dataset.v;seg.querySelectorAll('button').forEach(x=>x.classList.toggle('on',x===b));table()});
    $('fmLow').addEventListener('change',e=>{showLow=e.target.checked;table()});
    $('fmTbl').addEventListener('click',e=>{const tr=e.target.closest('tr[data-code]');if(!tr)return;current=tr.dataset.code;input.value='';detail();$('fmDetail').scrollIntoView({behavior:'smooth',block:'start'})});
  }

  function render(d){
    D=d;items=Object.entries(d.items||{}).map(([code,v])=>Object.assign({code},v));
    if(!D.items[current])current=(items.find(i=>i.status==='OK')||{}).code;
    $('fmAsOf').textContent='기준 '+d.as_of+' · '+d.model_version;
    kpis();controls();detail();table();coef();
    const bt=(d.backtest&&d.backtest.years)||[];
    $('fmNote').innerHTML='<b>한계</b> · 같은 업종·재무 조건의 기업들이 시장에서 받는 평균 배수를 추정한 값입니다. 목표주가나 매수 신호가 아니며 Fundamental 점수에 반영하지 않습니다. 교차검증 기준 Forward PER은 '+Math.round(d.models.fper.validation.within_30pct*100)+'%, PBR은 '+Math.round(d.models.pbr.validation.within_30pct*100)+'%의 종목만 실제 배수와 ±30% 이내로 맞았습니다. '+
      '과거 검증(연말 PBR 모델 → 다음 해 주가, 중앙값): '+bt.map(y=>y.year+'년 저평가 '+pct(y.q1_median)+' / 고평가 '+pct(y.q5_median)).join(', ')+'. '+esc(d.backtest&&d.backtest.note||'');
  }

  fetch('data/fair-multiple.json?v='+Math.floor(Date.now()/600000))
    .then(r=>{if(!r.ok)throw new Error('HTTP '+r.status);return r.json()})
    .then(render)
    .catch(e=>{$('fmDetail').innerHTML='<span class="err">적정 멀티플 데이터를 불러오지 못했습니다 ('+esc(e.message)+')</span>'});
})();
