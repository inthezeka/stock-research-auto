/* Composite fair price card under the Deep Dive metrics (research view).
   Data: data/fair-price.json, rebuilt daily by scripts/update_fair_price.mjs.
   Follows whichever stock the Deep Dive shows; not used in scores or signals. */
(function(){
  'use strict';
  const card=document.getElementById('fairPriceCard');
  if(!card)return;
  const st=document.createElement('style');
  st.textContent=`
#fairPriceCard .fp-head{display:flex;justify-content:space-between;align-items:flex-start;gap:10px;flex-wrap:wrap}
#fairPriceCard h3{margin:0;font-size:17px}#fairPriceCard .fp-sub{font-size:12px;color:#5D6C80;margin-top:3px;line-height:1.6}
#fairPriceCard .fp-chips{display:flex;gap:6px;flex-wrap:wrap}
#fairPriceCard .fp-chip{white-space:nowrap;padding:5px 10px;border-radius:999px;font-size:12px;font-weight:800;border:1px solid #dce6ef;background:#f8fafc;color:#4e6076}
#fairPriceCard .fp-chip.up{color:#067a5d;background:#eafaf3;border-color:#b5e5d4}#fairPriceCard .fp-chip.down{color:#b33340;background:#fdeef0;border-color:#f3c5cb}#fairPriceCard .fp-chip.warn{color:#8a5208;background:#fff7e6;border-color:#f3dfb1}
#fairPriceCard .fp-main{display:flex;align-items:baseline;gap:6px 14px;flex-wrap:wrap;margin:14px 0 2px;font-variant-numeric:tabular-nums}
#fairPriceCard .fp-main b{font-size:26px;letter-spacing:-.6px;color:#0B1F3A}#fairPriceCard .fp-main span{font-size:13px;color:#475467}
#fairPriceCard .fp-chart{position:relative;height:118px;margin:8px 4px 4px}
#fairPriceCard .fp-axis{position:absolute;left:0;right:0;top:58px;height:10px;border-radius:5px;background:#EEF2F7}
#fairPriceCard .fp-band{position:absolute;top:58px;height:10px;border-radius:5px;background:#A9C8F7}
#fairPriceCard .fp-dot{position:absolute;top:53px;width:20px;height:20px;margin-left:-10px;border-radius:50%;background:#1769E0;color:#fff;font-size:11px;font-weight:800;display:grid;place-items:center;border:2px solid #fff;box-sizing:border-box}
#fairPriceCard .fp-line{position:absolute;width:2px;margin-left:-1px;background:#0B1F3A}#fairPriceCard .fp-line.now{top:38px;height:42px;background:#D92D20}#fairPriceCard .fp-line.tp{top:18px;height:62px;background:#98A2B3}#fairPriceCard .fp-line.mid{top:46px;height:46px}
#fairPriceCard .fp-lab{position:absolute;white-space:nowrap;font-size:12px;line-height:1.35;transform:translateX(-50%);font-variant-numeric:tabular-nums}
#fairPriceCard .fp-lab.now{top:20px;color:#B42318;font-weight:800}#fairPriceCard .fp-lab.tp{top:0;color:#667085}#fairPriceCard .fp-lab.mid{top:94px;color:#0B1F3A;font-weight:800}
#fairPriceCard .fp-lab.l{transform:none}#fairPriceCard .fp-lab.r{transform:translateX(-100%)}
#fairPriceCard .fp-rows{display:grid;gap:8px;margin-top:10px}
#fairPriceCard .fp-row{display:grid;grid-template-columns:24px 170px 210px minmax(0,1fr);gap:4px 12px;align-items:center;border:1px solid #E4E7EC;border-radius:10px;padding:10px 12px;font-variant-numeric:tabular-nums}
#fairPriceCard .fp-row i{width:20px;height:20px;border-radius:50%;background:#1769E0;color:#fff;font:800 11px/20px inherit;font-style:normal;text-align:center;font-size:11px}
#fairPriceCard .fp-row.off i{background:#98A2B3}#fairPriceCard .fp-row>b{font-size:13.5px}#fairPriceCard .fp-row>b small{display:block;font-weight:500;font-size:11.5px;color:#5D6C80;margin-top:1px}
#fairPriceCard .fp-row>span{font-size:14.5px;font-weight:800;color:#0B1F3A}#fairPriceCard .fp-row>span small{font-weight:600;font-size:12px;color:#5D6C80;margin-left:6px}
#fairPriceCard .fp-row>p{margin:0;font-size:12.5px;line-height:1.6;color:#475467;word-break:keep-all}
#fairPriceCard dl{display:grid;grid-template-columns:128px minmax(0,1fr);gap:8px 12px;margin:14px 0 0;padding:14px;border-radius:12px;background:#F7F9FC;font-size:13px;line-height:1.65;word-break:keep-all}
#fairPriceCard dt{font-weight:800;color:#344054}#fairPriceCard dd{margin:0;color:#344054}
#fairPriceCard details{margin-top:12px;font-size:12.5px;line-height:1.75;color:#475467}#fairPriceCard summary{cursor:pointer;font-weight:800;font-size:13px;color:#1769E0}#fairPriceCard details p{margin:8px 0 0}
@media(max-width:820px){#fairPriceCard .fp-row{grid-template-columns:24px minmax(0,1fr) auto}#fairPriceCard .fp-row>p{grid-column:2/-1}#fairPriceCard .fp-row>span{text-align:right}#fairPriceCard .fp-row>span small{display:block;margin:0}}
@media(max-width:560px){#fairPriceCard dl{grid-template-columns:1fr;gap:2px}#fairPriceCard dd{margin-bottom:8px}#fairPriceCard .fp-main b{font-size:22px}#fairPriceCard .fp-lab{font-size:11px}}`;
  document.head.appendChild(st);

  const ok=v=>typeof v==='number'&&Number.isFinite(v);
  const won=v=>Math.round(v).toLocaleString('ko-KR')+'원';
  const sig=v=>{const u=v>=1e6?1e4:v>=1e5?1e3:v>=1e4?100:v>=1e3?10:1;return Math.round(v/u)*u};   // no false precision on the estimate
  const about=v=>'약 '+won(sig(v));
  const pct=v=>(v>0?'+':v<0?'−':'')+Math.abs(v).toFixed(Math.abs(v)<100?1:0)+'%';
  const num=v=>v>=10?v.toFixed(1):v.toFixed(2);
  const el=(tag,cls,text)=>{const n=document.createElement(tag);if(cls)n.className=cls;if(text!=null)n.textContent=text;return n};
  let D=null,C=null,F=null,code=null;

  function currentCode(){
    const m=String(document.querySelector('[data-key="topPickTicker"]')?.textContent||'').trim().match(/^([0-9A-Z]{6})\b/);
    return m?m[1]:null;
  }
  function chart(o,target){
    const box=el('div','fp-chart'),vals=[o.lo,o.hi,o.p,target].filter(ok),a=Math.log(Math.min(...vals)),b=Math.log(Math.max(...vals)),pad=Math.max(.08,(b-a)*.06);
    const X=v=>(Math.log(v)-a+pad)/(b-a+pad*2)*100,at=(n,v)=>{n.style.left=X(v)+'%';box.append(n);return n};
    const lab=(cls,v,t)=>at(el('span','fp-lab '+cls+(X(v)<16?' l':X(v)>84?' r':''),t),v);
    box.setAttribute('role','img');box.setAttribute('aria-label','적정가 범위 '+won(sig(o.lo))+'에서 '+won(sig(o.hi))+', 가운데 '+won(sig(o.f))+', 현재가 '+won(o.p)+(ok(target)?', 증권사 목표가 '+won(target):''));
    box.append(el('div','fp-axis'));
    const band=at(el('div','fp-band'),o.lo);band.style.width=(X(o.hi)-X(o.lo))+'%';
    at(el('i','fp-line mid'),o.f);if(ok(target)){at(el('i','fp-line tp'),target);lab('tp',target,'증권사 목표가 '+won(target))}
    at(el('i','fp-line now'),o.p);lab('now',o.p,'현재가 '+won(o.p));lab('mid',o.f,'가운데 값 '+won(sig(o.f)));
    [['1',o.v],['2',o.per],['3',o.pbr]].forEach(([k,v])=>{if(v>0)at(el('span','fp-dot',k),v)});
    return box;
  }
  function row(k,name,uses,v,price,text){
    const r=el('div','fp-row'+(v>0?'':' off')),b=el('b','',name),s=el('span','',v>0?won(sig(v)):'계산 안 함');
    b.append(el('small','',uses));if(v>0)s.append(el('small','','현재가의 '+num(v/price)+'배'));
    r.append(el('i','',k),b,s,el('p','',text));return r;
  }
  function past(o,B){
    const t=(o.ok?B.agree:B.split)[o.z],up=t[3].filter(v=>v>0).length,g=['현재가의 절반 아래','현재가의 0.5~0.8배','현재가와 비슷(0.8~1.25배)','현재가의 1.25~2배','현재가의 2배 이상'][o.z];
    const say=Math.abs(t[1])<2?'뚜렷한 차이가 없었습니다.':t[1]>0?'조금 앞섰지만 매년 그랬던 것은 아닙니다.':'뒤처진 편이었습니다.';
    return '적정가가 '+g+'이고 신뢰도가 '+(o.ok?'보통이었던':'낮았던')+' 과거 '+t[0]+'건은 이후 1년 수익률의 중앙값이 전체 종목보다 '+(t[1]?Math.abs(t[1]).toFixed(1)+'%p '+(t[1]>0?'높았고':'낮았고'):'같은 수준이었고')+', 앞선 비율은 '+t[2]+'%였습니다. 다섯 해 가운데 '+up+'해에 앞섰습니다. '+say;
  }
  function render(){
    if(!D)return;
    card.replaceChildren();
    F=typeof SR_FUND!=='undefined'&&SR_FUND?SR_FUND:F;
    const o=code?D.items[code]:null,fi=F?.items?.[code],q=C?.items?.[code],m=fi?.metrics||{},name=document.querySelector('[data-key="topPickName"]')?.textContent||'선택 종목';
    const head=el('div','fp-head'),ttl=el('div'),chips=el('div','fp-chips');
    ttl.append(el('h3','','적정 주가 종합 · '+name));head.append(ttl,chips);card.append(head);
    const sub=t=>ttl.append(el('div','fp-sub',t));
    if(!o){sub('Fundamental 분석 대상 밖 종목이라 계산하지 않습니다.');return}
    sub('EPS, PER, PBR, ROE, 이익률, 배당, WACC로 계산한 세 가지 적정가를 같은 비중으로 합쳤습니다. '+String(D.meta.asof).replaceAll('-','.')+' 종가 기준');
    const price=o.p||fi?.price;
    if(!o.f)sub(o.why+'. '+(/벌어져/.test(o.why)?'일회성 이익이나 주식 수 변화가 있었는지 먼저 확인하세요.':'두 가지 이상 계산돼야 합친 값을 냅니다.'));
    else{
      const v=o.x>=1.25?['up','가운데 값보다 싼 가격']:o.x<.8?['down','가운데 값보다 비싼 가격']:['','가운데 값과 비슷한 가격'];
      chips.append(el('span','fp-chip '+(o.ok?v[0]:''),v[1]),el('span','fp-chip '+(o.ok?'':'warn'),o.ok?'신뢰도 보통':'신뢰도 낮음 · 참고만'));
      const main=el('div','fp-main');main.append(el('b','',about(o.lo).replace('원','')+' ~ '+won(sig(o.hi))),el('span','','가운데 값 '+won(sig(o.f))+' · 현재가 대비 '+pct((o.f/price-1)*100)));card.append(main,chart(o,m.target>0?m.target:null));
    }
    const rows=el('div','fp-rows'),ke=q?.ke,bps=m.bps>0?m.bps:o.pbr&&o.bm?o.pbr/o.bm:null,eps=(o.fwd?m.fwd_eps:m.ttm_eps)??(o.per?o.per/o.pm:null);
    rows.append(
      row('1','내재가치','EPS · ROE · 배당 · WACC',o.v,price,o.v?'앞으로 받을 배당과 이익을 자기자본비용 '+ke.toFixed(1)+'%로 할인한 값입니다. IRR이 '+(q.fin?'자기자본비용과':'WACC와')+' 같아지는 주가이기도 합니다. 시장위험프리미엄이 7~9%로 바뀌면 '+won(sig(o.vl))+' ~ '+won(sig(o.vh))+'입니다.':q?.why?'계산하지 않는 이유: '+q.why+'.':'계산에 필요한 자료가 없습니다.'),
      row('2','업종 PER','PER · EPS',o.per,price,o.per?'같은 업종의 '+(o.fwd?'예상 PER ':'PER ')+num(o.pm)+'배 × '+(o.fwd?'앞으로 12개월 예상 EPS':'최근 4분기 EPS')+' '+won(eps)+'. 업종 배수는 이 종목을 빼고 구한 중앙값을 시장 평균 쪽으로 조금 보정했습니다.':'이익이 적자라 PER을 쓸 수 없습니다.'),
      row('3','설명 가능한 PBR','PBR · ROE · 이익률 · 성장률 · 부채',o.pbr,price,o.pbr?'ROE, 이익률, 성장률, 부채비율, 규모, 업종이 비슷한 회사가 받는 PBR '+num(o.bm)+'배 × 주당순자산 '+won(bps)+'.':'PBR 모델 값이 없습니다.'));
    card.append(rows);
    if(o.f){
      const dl=el('dl'),add=(a,b)=>{if(b)dl.append(el('dt','',a),el('dd','',b))},sp=o.hi/o.lo,B=D.meta.backtest;
      add('얼마나 믿을까',(o.ok?'세 방법의 값이 '+num(sp)+'배 안에 모여 있습니다. 그래도 한 가격이 아니라 범위로 보세요.':o.n<3?'한 가지 방법을 쓸 수 없어 두 방법만으로 계산했습니다. 참고만 하세요.':'세 방법의 값이 '+num(sp)+'배까지 벌어집니다. 가운데 값은 의미가 작습니다.'+(m.peak_margin?' 이익률이 최근 3년 최고치를 크게 넘어, PER과 PBR로 구한 값은 이익 정점 때문에 높게 나왔을 수 있습니다.':o.v===o.lo?' 내재가치는 10년 뒤 성장을 0으로 보아, 성장이 큰 회사라면 낮게 나온 것일 수 있습니다.':''))+' '+(price<o.lo?'현재가는 모든 방법의 값보다 낮습니다.':price>o.hi?'현재가는 모든 방법의 값보다 높습니다.':'현재가는 이 범위 안에 있습니다.'));
      add('주가에 담긴 기대',ok(o.nd)?'내재가치로 지금 주가를 설명하려면 이익과 ROE가 지금 가정의 '+num(o.nd)+'배여야 합니다. '+(o.nd>1.15?'예상보다 더 좋아진다는 기대가 들어 있습니다.':o.nd<.85?'예상보다 나빠질 것을 이미 반영한 가격입니다.':'지금 가정과 비슷한 수준을 반영한 가격입니다.'):'');
      add('과거에는',past(o,B));
      add('목표가가 아닌 이유','적정가가 위에 있던 종목이 1년 안에 그 가격까지 오른 비율은 '+Math.round(B.reach.up[0])+'%였고, 아무 종목이나 골라도 '+Math.round(B.reach.up[1])+'%였습니다. 언제까지 얼마에 간다는 뜻으로 쓰면 안 됩니다.');
      card.append(dl);
      const d=el('details'),p=t=>d.append(el('p','',t));d.append(el('summary','','계산 방법과 한계 보기'));
      p('세 값을 같은 비중으로 곱해 평균(기하평균)했습니다. 성적이 좋아 보이도록 비중을 조정하지 않았습니다. 세 방법이 모두 있고 가장 큰 값이 가장 작은 값의 2배 이내일 때만 신뢰도를 보통으로 표시하고, 5배를 넘으면 합치지 않습니다.');
      p('자사의 과거 평균 PER과 PBR도 시험했지만 이후 주가와 관계가 약해 뺐습니다. ROIC, CAPEX, 추정치 Revision, 증권사 목표가는 계산에 넣지 않았습니다. ROIC는 ROE와 겹치고, 목표가는 다른 사람의 결론이라 비교용으로만 표시합니다.');
      p('내재가치는 10년 뒤 성장을 0으로 보므로 성장주는 낮게 나옵니다. PER과 PBR은 이익이 정점인 경기민감주에서 높게 나옵니다. 아래 적정 멀티플 카드는 업종 비교만 쓰므로 값이 다릅니다.');
      p('과거 시험은 2022~2026년 매년 4월 1일에 그때까지 공시된 연간 실적만으로 계산하고 이후 1년(2026년은 12월 24일까지)을 본 것입니다. '+B.note+'. 지금 화면의 값은 컨센서스도 쓰므로 시험과 조건이 완전히 같지는 않습니다. 매수 신호가 아니며 Fundamental 점수에 넣지 않습니다.');
      card.append(d);
    }
  }
  function sync(){const c=currentCode();if(c&&c!==code){code=c;render()}}
  const target=document.querySelector('[data-key="topPickTicker"]');
  if(target)new MutationObserver(sync).observe(target,{childList:true,characterData:true,subtree:true});
  card.append(el('div','fp-sub','적정 주가 자료를 불러오는 중…'));
  const get=u=>fetch(u+'?v='+Math.floor(Date.now()/600000)).then(r=>{if(!r.ok)throw new Error('HTTP '+r.status);return r.json()});
  Promise.all([get('data/fair-price.json'),get('data/capital-cost.json').catch(()=>null),typeof window.srLoadFundamentals==='function'?Promise.resolve(window.srLoadFundamentals()).catch(()=>null):null])
    .then(([d,c])=>{D=d;C=c;code=currentCode();render()})
    .catch(e=>{card.replaceChildren(el('div','fp-sub','적정 주가 자료를 불러오지 못했습니다 ('+e.message+')'))});
})();
