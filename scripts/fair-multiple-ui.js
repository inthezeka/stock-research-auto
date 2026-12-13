/* Fair multiple card under the Deep Dive summary (research view).
   Data: data/fair-multiple.json, rebuilt daily by scripts/update_fair_multiple.py.
   Follows whichever stock the Deep Dive shows; not used in scores or signals. */
(function(){
  'use strict';
  const card=document.getElementById('fairMultipleCard');
  if(!card)return;
  const css=`
#fairMultipleCard .fm-head{display:flex;justify-content:space-between;align-items:flex-start;gap:12px;flex-wrap:wrap;margin-bottom:10px}
#fairMultipleCard .fm-head h3{margin:0;font-size:17px}#fairMultipleCard .fm-sub{font-size:12px;color:#66758A;margin-top:3px}
#fairMultipleCard .fm-chip{display:inline-flex;white-space:nowrap;padding:5px 10px;border-radius:999px;font-size:12px;font-weight:850;border:1px solid #dce6ef;background:#f8fafc;color:#4e6076}
#fairMultipleCard .fm-chip.up{color:#067a5d;background:#eafaf3;border-color:#b5e5d4}#fairMultipleCard .fm-chip.down{color:#b33340;background:#fdeef0;border-color:#f3c5cb}#fairMultipleCard .fm-chip.flat{color:#9e5e0a;background:#fff7e6;border-color:#f3dfb1}
#fairMultipleCard .fm-chip.sm{padding:2px 8px;font-size:11px;margin:2px 2px 2px 0}
#fairMultipleCard .fm-warn{border:1px solid #f3dfb1;background:#fffaf0;color:#7a4b0a;border-radius:10px;padding:10px 13px;font-size:12.5px;line-height:1.65;margin-bottom:10px}
#fairMultipleCard .fm-drivers{font-size:12.5px;line-height:2;margin-top:10px}
#fairMultipleCard .fm-in{font-size:11.5px;color:#66758A;margin-top:4px;line-height:1.6}
#fairMultipleCard details{margin-top:12px;border-top:1px solid #E4E7EC;padding-top:10px}
#fairMultipleCard summary{cursor:pointer;font-weight:850;font-size:13px;color:#1769E0}
#fairMultipleCard .fm-ctl{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin:10px 0}
#fairMultipleCard .fm-ctl select{font:inherit;font-size:13px;border:1px solid #E4E7EC;border-radius:9px;padding:6px 9px;background:#fff}
#fairMultipleCard .fm-seg{display:inline-flex;border:1px solid #E4E7EC;border-radius:9px;overflow:hidden}
#fairMultipleCard .fm-seg button{border:0;background:#f7f9fc;padding:6px 11px;font:inherit;font-size:12px;font-weight:800;color:#5a6b80;cursor:pointer}
#fairMultipleCard .fm-seg button+button{border-left:1px solid #E4E7EC}#fairMultipleCard .fm-seg button.on{background:#0B1F3A;color:#fff}
#fairMultipleCard .fm-scroll{max-width:100%;overflow-x:auto;border:1px solid #E4E7EC;border-radius:10px}
#fairMultipleCard table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}
#fairMultipleCard th,#fairMultipleCard td{padding:8px 10px;border-bottom:1px solid #EEF1F4;text-align:right;font-size:12.5px;white-space:nowrap}
#fairMultipleCard th{background:#F7F9FC;color:#4a5b70;font-size:11.5px}#fairMultipleCard th:first-child,#fairMultipleCard td:first-child{text-align:left}
#fairMultipleCard td small{display:block;color:#75849a;font-size:10.5px}
#fairMultipleCard tr[data-code]{cursor:pointer}#fairMultipleCard tr[data-code]:hover td{background:#F4F8FF}
#fairMultipleCard .fm-grid2{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px;margin-top:12px}
#fairMultipleCard .fm-note{font-size:12px;line-height:1.7;color:#5D6C80;margin-top:10px}
#fairMultipleCard .pos{color:#067647}#fairMultipleCard .neg{color:#B42318}#fairMultipleCard .muted{color:#8090a4}
@media(max-width:820px){#fairMultipleCard .fm-grid2{grid-template-columns:1fr}}`;
  const st=document.createElement('style');st.textContent=css;document.head.appendChild(st);

  const esc=s=>String(s==null?'':s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const ok=v=>typeof v==='number'&&Number.isFinite(v);
  const won=v=>ok(v)?Math.round(v).toLocaleString('ko-KR')+'원':'—';
  const x=(v,d=1)=>ok(v)?v.toFixed(d)+'x':'—';
  const pct=(v,d=1)=>ok(v)?(v>0?'+':'')+v.toFixed(d)+'%':'—';
  const plain=v=>ok(v)?v.toFixed(1)+'%':'—';
  const cap=v=>!ok(v)?'—':v>=1e12?(v/1e12).toFixed(1)+'조':Math.round(v/1e8).toLocaleString('ko-KR')+'억';
  const gapChip=(g,sm)=>!ok(g)?'<span class="fm-chip'+(sm?' sm':'')+'">산출 불가</span>':
    '<span class="fm-chip '+(g<=-15?'up':g>=15?'down':'flat')+(sm?' sm':'')+'">'+pct(g)+' · '+(g<=-15?'저평가':g>=15?'고평가':'적정권')+'</span>';
  let D=null,items=[],code=null,side='under',sector='all',showLow=false;

  function currentCode(){
    const el=document.querySelector('[data-key="topPickTicker"]');
    const m=el&&String(el.textContent||'').trim().match(/^([0-9A-Z]{6})\b/);
    return m?m[1]:null;
  }
  function metric(label,val,help,cls){
    return '<div class="metric"><div class="m-label">'+label+'</div><div class="m-val'+(cls?' '+cls:'')+'">'+val+'</div><div class="m-help">'+help+'</div></div>';
  }
  function drivers(m){
    return m&&m.drivers?m.drivers.map(d=>'<span class="fm-chip sm '+(d.effect_pct>=0?'up':'down')+'">'+esc(d.label)+' '+pct(d.effect_pct,0)+'</span>').join(''):'';
  }
  function body(){
    const it=D&&code?D.items[code]:null;
    const nameEl=document.querySelector('[data-key="topPickName"]');
    if(!it){
      return '<div class="fm-head"><div><h3>적정 멀티플</h3><div class="fm-sub">'+esc(nameEl?nameEl.textContent:'선택 종목')+' · 분석 유니버스('+(D?D.universe:'—')+'종목) 밖이라 산출하지 않았습니다.</div></div></div>';
    }
    const f=it.fper,p=it.pbr,inp=it.inputs||{},sec=(D.sector_labels||{})[it.sector]||it.sector||'—';
    const warn=it.confidence==='LOW'?'<div class="fm-warn"><b>신뢰도 낮음</b> · '+(it.flags||[]).map(esc).join(' / ')+'</div>':'';
    const multCell=(m,d,label)=>m?(x(m.multiple,d)+' → <b>'+x(m.fair,d)+'</b>'):'<span class="muted">'+label+'</span>';
    return '<div class="fm-head"><div><h3>적정 멀티플 · '+esc(it.name)+'</h3><div class="fm-sub">'+esc(sec)+' · 업종·재무 조건이 비슷한 기업들의 시장 배수로 추정 · 기준 '+esc(D.as_of)+'</div></div>'+gapChip(it.gap_pct)+'</div>'+warn+
      '<div class="metrics">'+
        metric('종합 적정주가',won(it.fair_price),it.status==='OK'?'Forward PER·PBR 두 모델의 오차 가중 평균':esc(it.reason||'산출 불가'))+
        metric('적정가 대비 현재가',pct(it.gap_pct),'현재가 '+won(it.price)+' · 음수면 적정가보다 싸게 거래',ok(it.gap_pct)?(it.gap_pct<0?'pos':'neg'):'')+
        metric('Forward PER 현재 → 적정',multCell(f,1,'컨센서스 없음'),f?'범위 '+x(f.fair_low)+' ~ '+x(f.fair_high)+' · 적정주가 '+won(f.fair_price)+(f.status!=='OK'?' · '+esc(f.reason):''):'Forward PER 모델 미적용')+
        metric('PBR 현재 → 적정',multCell(p,2,'—'),p?'범위 '+x(p.fair_low,2)+' ~ '+x(p.fair_high,2)+' · 적정주가 '+won(p.fair_price)+(p.status!=='OK'?' · '+esc(p.reason):''):'—')+
      '</div>'+
      '<div class="fm-drivers"><b>적정 배수를 움직인 요인</b> <span class="muted">(시장 평균 기업 대비)</span><br>'+(f?'Forward PER '+drivers(f)+'<br>':'')+(p?'PBR '+drivers(p):'')+'</div>'+
      '<div class="fm-in">입력값 · 매출 성장률 '+plain(inp.sales_growth)+' · 영업이익 증가율 '+plain(inp.op_growth)+' · 영업이익률 '+plain(inp.opm)+' · ROE '+plain(inp.roe)+' · 부채비율 '+plain(inp.debt)+' · 시가총액 '+cap(inp.marketcap)+' · 성장률 기준 '+(inp.consensus?'컨센서스 차기 연도':'최근 연간 실적')+'</div>';
  }
  function extra(){
    const fm=D.models.fper,pm=D.models.pbr,bt=(D.backtest&&D.backtest.years)||[];
    return '<details id="fmMore"><summary>전체 종목 괴리 순위 · 변수 영향 · 검증 결과 보기</summary>'+
      '<div class="fm-ctl"><b style="font-size:13px">적정가 대비 괴리 순위</b> <span class="muted" id="fmCount" style="font-size:12px"></span><span style="flex:1"></span>'+
      '<label style="font-size:12px;color:#66758A;display:inline-flex;gap:4px;align-items:center"><input type="checkbox" id="fmLow">신뢰도 낮음 포함</label>'+
      '<select id="fmSectorSel" aria-label="업종"></select><div class="fm-seg" id="fmSide"><button type="button" data-v="under" class="on">저평가 순</button><button type="button" data-v="over">고평가 순</button></div></div>'+
      '<div class="fm-scroll" id="fmTbl"></div><div class="fm-note">행을 누르면 Deep Dive가 해당 종목으로 바뀝니다. 괴리 = 현재가 ÷ 종합 적정주가 − 1.</div>'+
      '<div class="fm-grid2"><div><b style="font-size:13px">변수 영향 (1 표준편차 높을 때 배수 변화)</b><div class="fm-scroll" id="fmCoef" style="margin-top:6px"></div></div>'+
      '<div><b style="font-size:13px">업종별 기준 배수 (다른 조건이 평균일 때)</b><div class="fm-scroll" id="fmSector" style="margin-top:6px;max-height:360px"></div></div></div>'+
      '<div class="fm-note"><b>계산 방법</b> · ln(적정 배수) = 업종 효과 + 매출 성장률 + 영업이익 증가율 + 영업이익률 + ROE + 부채비율 + 시가총액 규모 (+ 컨센서스 보유·적자 여부). Ridge 회귀, 벌점은 5-fold 교차검증으로 선택. Forward PER 모델 '+fm.fitted+'종목(교차검증 R² '+fm.validation.r2.toFixed(2)+'), PBR 모델 '+pm.fitted+'종목(R² '+pm.validation.r2.toFixed(2)+'). 학습 범위 밖 입력값, 두 모델 적정가 2배 초과 차이, 괴리 60% 초과는 신뢰도 낮음으로 표시합니다.</div>'+
      '<div class="fm-note"><b>한계</b> · 목표주가나 매수 신호가 아니며 Fundamental 점수에 반영하지 않습니다. 과거 검증(연말 PBR 모델 → 다음 해 주가 중앙값): '+bt.map(y=>y.year+'년 저평가 '+pct(y.q1_median)+' / 고평가 '+pct(y.q5_median)).join(', ')+'. 현재 상장 종목만 대상이라 생존편향이 있습니다.</div>'+
      '</details>';
  }
  function table(){
    const tbl=document.getElementById('fmTbl');if(!tbl)return;
    let rows=items.filter(i=>i.status==='OK'&&ok(i.gap_pct)&&(sector==='all'||i.sector===sector)&&(showLow||i.confidence!=='LOW'));
    rows.sort((a,b)=>side==='under'?a.gap_pct-b.gap_pct:b.gap_pct-a.gap_pct);
    const n=rows.length;rows=rows.slice(0,30);
    document.getElementById('fmCount').textContent=n+'개 중 상위 '+rows.length+'개'+(showLow?' · 신뢰도 낮음 포함':'');
    tbl.innerHTML='<table><thead><tr><th>종목</th><th>업종</th><th>현재가</th><th>종합 적정주가</th><th>괴리</th><th>Fwd PER 현재→적정</th><th>PBR 현재→적정</th></tr></thead><tbody>'+
      rows.map(i=>'<tr data-code="'+esc(i.code)+'"><td><b>'+esc(i.name)+'</b><small>'+esc(i.code)+' · '+esc(i.market)+'</small></td><td style="text-align:left">'+esc((D.sector_labels||{})[i.sector]||i.sector)+'</td><td>'+won(i.price)+'</td><td><b>'+won(i.fair_price)+'</b></td><td>'+gapChip(i.gap_pct,true)+(i.confidence==='LOW'?'<small>신뢰도 낮음</small>':'')+'</td><td>'+(i.fper?x(i.fper.multiple)+' → <b>'+x(i.fper.fair)+'</b>':'—')+'</td><td>'+(i.pbr?x(i.pbr.multiple,2)+' → <b>'+x(i.pbr.fair,2)+'</b>':'—')+'</td></tr>').join('')+'</tbody></table>';
  }
  function tables(){
    const by=k=>Object.fromEntries(D.models[k].coefficients.map(c=>[c.key,c]));
    const f=by('fper'),p=by('pbr');
    const cell=c=>c?'<span class="'+(c.per_1sd_pct>=0?'pos':'neg')+'">'+pct(c.per_1sd_pct)+'</span>':'—';
    document.getElementById('fmCoef').innerHTML='<table><thead><tr><th>변수</th><th>Fwd PER</th><th>PBR</th></tr></thead><tbody>'+
      D.models.fper.coefficients.map(c=>'<tr><td>'+esc(c.label)+'</td><td>'+cell(f[c.key])+'</td><td>'+cell(p[c.key])+'</td></tr>').join('')+'</tbody></table>';
    const ps=Object.fromEntries(D.models.pbr.sectors.map(s=>[s.key,s.base]));
    document.getElementById('fmSector').innerHTML='<table><thead><tr><th>업종</th><th>기준 Fwd PER</th><th>기준 PBR</th></tr></thead><tbody>'+
      D.models.fper.sectors.map(s=>'<tr><td>'+esc(s.label)+'</td><td>'+x(s.base)+'</td><td>'+x(ps[s.key],2)+'</td></tr>').join('')+'</tbody></table>';
    const secs=[...new Set(items.map(i=>i.sector).filter(Boolean))].sort((a,b)=>((D.sector_labels||{})[a]||a).localeCompare((D.sector_labels||{})[b]||b,'ko'));
    const sel=document.getElementById('fmSectorSel');
    sel.innerHTML='<option value="all">전체 업종</option>'+secs.map(s=>'<option value="'+esc(s)+'">'+esc((D.sector_labels||{})[s]||s)+'</option>').join('');
    sel.value=sector;
    document.getElementById('fmLow').checked=showLow;
    document.querySelectorAll('#fmSide button').forEach(b=>b.classList.toggle('on',b.dataset.v===side));
    table();
  }
  function render(){
    if(!D)return;
    const open=!!document.getElementById('fmMore')?.open;
    card.innerHTML=body()+extra();
    if(open)document.getElementById('fmMore').open=true;
    tables();
  }
  function sync(){
    const c=currentCode();
    if(c&&c!==code){code=c;render()}
  }
  card.addEventListener('change',e=>{
    if(e.target.id==='fmSectorSel'){sector=e.target.value;table()}
    if(e.target.id==='fmLow'){showLow=e.target.checked;table()}
  });
  card.addEventListener('click',e=>{
    const b=e.target.closest('#fmSide button');
    if(b){side=b.dataset.v;document.querySelectorAll('#fmSide button').forEach(x=>x.classList.toggle('on',x===b));table();return}
    const tr=e.target.closest('tr[data-code]');
    if(!tr||typeof window.analyzeSearchItem!=='function')return;
    const c=tr.dataset.code,u=(window.fullStockUniverse||[]).find(i=>i.code===c),it=D.items[c]||{};
    window.analyzeSearchItem(u||{code:c,name:it.name,market:it.market},document.getElementById('stockSearchStatus')||document.createElement('div'),null);
  });
  const target=document.querySelector('[data-key="topPickTicker"]');
  if(target)new MutationObserver(sync).observe(target,{childList:true,characterData:true,subtree:true});
  card.innerHTML='<div class="fm-sub">적정 멀티플 데이터를 불러오는 중…</div>';
  fetch('data/fair-multiple.json?v='+Math.floor(Date.now()/600000))
    .then(r=>{if(!r.ok)throw new Error('HTTP '+r.status);return r.json()})
    .then(d=>{D=d;items=Object.entries(d.items||{}).map(([c,v])=>Object.assign({code:c},v));code=currentCode();render()})
    .catch(e=>{card.innerHTML='<div class="fm-sub">적정 멀티플 데이터를 불러오지 못했습니다 ('+esc(e.message)+')</div>'});
})();
