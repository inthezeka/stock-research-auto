/* MY Stock Room | Display only. Values and ordering come from the page data. */
(function installRoomCompare(){
 'use strict';
 const css=`.roomcmp{background:#fff;border:1px solid #dce5ee;border-radius:14px;color:#152e48;box-shadow:0 3px 12px #122f4a04;padding:17px 19px;margin:13px 0 16px;line-height:1.45;font-size:13px;min-width:0;font-variant-numeric:tabular-nums;box-sizing:border-box}
.roomcmp *{box-sizing:border-box}.roomcmp .rc-head,.roomcmp .rc-foot{display:flex;flex-wrap:wrap;justify-content:space-between;align-items:center;gap:8px 14px}.roomcmp .rc-name{font-size:15px;font-weight:850;letter-spacing:-.25px}.roomcmp .rc-tabs{display:flex;flex-wrap:wrap;gap:3px;border-radius:9px;background:#f0f4f8;padding:3px;max-width:100%}.roomcmp button{cursor:pointer;border:0;margin:0;font:inherit;box-shadow:none;text-align:left;background:none;color:inherit;min-width:0}.roomcmp .rc-tabs button{border-radius:7px;padding:6px 11px;font-weight:750;font-size:12px;color:#4f647a;text-align:center}.roomcmp .rc-tabs button[aria-pressed=true]{background:#102c4b;color:white}.roomcmp button:focus-visible{outline:2px solid #1e63bc;outline-offset:1px}.roomcmp .rc-list{display:grid;margin:12px 0 9px;gap:3px;grid-template-columns:minmax(0,1fr)}
.roomcmp .rc-row{display:grid;grid-template-columns:minmax(137px,25%) minmax(0,1fr);align-items:center;gap:12px;padding:6px 9px;border-radius:7px;width:100%;min-width:0;line-height:1.35}.roomcmp .rc-row:nth-child(even){background:#f7f9fc}.roomcmp button.rc-row:hover,.roomcmp .rc-row.rc-current{background:#ebf3ff}.roomcmp .rc-row.rc-current{box-shadow:inset 3px 0 #2364b0}.roomcmp .rc-label{font-size:12.5px;display:flex;gap:8px;font-weight:750;align-items:center;min-width:0;overflow-wrap:anywhere}.roomcmp .rc-label em{font-size:11px;color:#5a708a;min-width:16px;font-weight:650;font-style:normal;flex:none}.roomcmp .rc-label small{font-size:11px;display:block;color:#617691;font-weight:550;margin-top:2px}.roomcmp .rc-label i{font-style:normal;font-size:10px;color:#19559c;background:#dfebff;display:inline-block;border-radius:5px;padding:1px 5px;margin-left:6px}
.roomcmp .rc-lines{display:grid;gap:3px;min-width:0}.roomcmp .rc-line{display:grid;grid-template-columns:minmax(0,1fr) 64px;gap:8px;align-items:center;line-height:1.3}.roomcmp .rc-track{height:9px;position:relative;display:block;border-radius:3px;background:#ecf1f6}.roomcmp .rc-track.rc-dual:after{content:'';position:absolute;left:50%;width:1px;top:-2px;bottom:-2px;background:#738ba5}.roomcmp .rc-bar{position:absolute;top:0;height:100%;border-radius:3px;background:var(--paint)}.roomcmp .rc-line b{white-space:nowrap;font-size:12px;text-align:right;font-weight:750;color:#1b3654}.roomcmp .rc-foot{color:#536881;font-size:11.5px;border-top:1px solid #e6ecf3;padding-top:10px}.roomcmp .rc-key{display:flex;gap:13px;align-items:center;flex-wrap:wrap}.roomcmp .rc-key span:before{content:'';display:inline-block;background:var(--paint);width:9px;height:9px;border-radius:2px;margin-right:5px}.roomcmp .rc-note{flex:1;min-width:min(210px,100%)}.roomcmp .rc-sector .rc-row{grid-template-columns:minmax(0,42%) minmax(0,1fr);min-height:36px}.roomcmp .rc-sector .rc-label{color:#153f70}.roomcmp .rc-sector .rc-line{grid-template-columns:minmax(0,1fr) 54px}.roomcmp .rc-sector .rc-row:hover .rc-label{text-decoration:underline;text-underline-offset:3px}
@media(min-width:1200px),(min-width:830px) and (max-width:900px){.roomcmp .rc-sector{grid-template-columns:repeat(2,minmax(0,1fr));grid-template-rows:repeat(5,auto);grid-auto-flow:column;column-gap:24px}.roomcmp .rc-sector .rc-row:nth-child(n+6){border-left:1px solid #e7edf5}}
@media(max-width:640px){.roomcmp{padding:12px;margin:10px 0 13px}.roomcmp .rc-tabs{width:100%}.roomcmp .rc-tabs button{flex:1 1 auto;padding:7px 4px;font-size:11px;white-space:nowrap}.roomcmp .rc-name{font-size:14px}.roomcmp .rc-row,.roomcmp .rc-sector .rc-row{padding:6px 5px;gap:6px;grid-template-columns:minmax(0,40%) minmax(0,1fr)}.roomcmp .rc-label{font-size:11.5px;gap:4px}.roomcmp .rc-label em{font-size:10px;min-width:13px}.roomcmp .rc-line,.roomcmp .rc-sector .rc-line{gap:4px;grid-template-columns:minmax(0,1fr) 52px}.roomcmp .rc-line b{font-size:11px}.roomcmp .rc-foot{font-size:11px}.roomcmp .rc-label small{font-size:10.5px}.roomcmp .rc-track{height:7px}}`;
 const style=document.createElement('style');style.textContent=css;document.head.appendChild(style);
 const make=(tag,cls,text)=>{const node=document.createElement(tag);node.className=cls;if(text!=null)node.textContent=text;return node};
 const blue='#2566ad',orange='#d37323',soft='#8da2b8',fmt=(v,d=1)=>Number(v).toLocaleString('ko-KR',{minimumFractionDigits:d,maximumFractionDigits:d});
 function draw(id,{title,rows,modes,kind='',pick}){
  const host=document.getElementById(id);if(!host)return;
  if(!rows.length||!modes.length){host.replaceChildren();host.hidden=true;return;}
  const active=Math.max(0,modes.findIndex(v=>v.key===host.dataset.metric));
  host.hidden=false;host.className='roomcmp';host.setAttribute('role','region');host.setAttribute('aria-label',title);
  const head=make('div','rc-head'),tabs=make('div','rc-tabs'),list=make('div','rc-list '+kind),foot=make('div','rc-foot');
  tabs.setAttribute('role','group');tabs.setAttribute('aria-label',title+' 지표');list.setAttribute('aria-live','polite');
  head.append(make('div','rc-name',title),tabs);host.replaceChildren(head,list,foot);
  const paint=i=>{
    const m=modes[i],d=m.digits??1;host.dataset.metric=m.key;
    [...tabs.children].forEach((b,j)=>b.setAttribute('aria-pressed',String(i===j)));
    const values=rows.map(r=>m.values(r)),nums=values.flat().filter(Number.isFinite);
    const both=!!m.both||nums.some(v=>v<0),max=m.max||Math.max(.001,...nums.map(Math.abs)),base=both?50:0;
    list.replaceChildren();foot.replaceChildren();
    rows.forEach((r,k)=>{
      const row=make(pick?'button':'div','rc-row'+(r.current?' rc-current':''));
      if(pick){row.type='button';row.title=r.name+' 종목 보기';row.addEventListener('click',()=>pick(r));}
      const label=make('span','rc-label'),name=make('span','rc-title',r.name);
      if(r.rank)label.append(make('em','',r.rank));if(r.current)name.append(make('i','','현재'));
      if(r.sub)name.append(make('small','',r.sub));label.append(name);
      const lines=make('span','rc-lines');
      values[k].forEach((v,j)=>{
        const ok=Number.isFinite(v),w=ok?Math.min(1,Math.abs(v)/max)*(100-base):0;
        const color=m.pair?[blue,orange][j]:m.both?(v<0?blue:orange):r.muted?soft:blue;
        const value=ok?((m.signed&&v>0?'+':'')+fmt(v,d)+(m.unit||'')):'미확인';
        const line=make('span','rc-line'),track=make('span','rc-track'+(both?' rc-dual':'')),bar=make('span','rc-bar');
        bar.style.setProperty('--paint',color);bar.style.left=(v<0?base-w:base)+'%';bar.style.width=w+'%';
        line.title=[r.name,m.pair?.[j],m.name,value].filter(Boolean).join(' · ');line.setAttribute('aria-label',line.title);track.setAttribute('aria-hidden','true');track.append(bar);line.append(track,make('b','',value));lines.append(line);
      });row.append(label,lines);list.append(row);
    });
    const labels=m.pair||(m.both?['음수','양수']:[]);if(labels.length){const key=make('div','rc-key');labels.forEach((l,j)=>{const el=make('span','',l);el.style.setProperty('--paint',j?orange:blue);key.append(el)});foot.append(key)}
    foot.append(make('span','rc-note',m.note));
  };
  modes.forEach((m,i)=>{const b=make('button','',m.name);b.type='button';b.addEventListener('click',()=>paint(i));tabs.append(b)});paint(active);
 }
 function sectors(raw,asof,pick){
  const rows=raw.map((r,i)=>({...r,rank:i+1,name:r.label||r.key}));
  const intro=(asof?asof+' · ':'')+'투자점수 순위 고정. 섹터를 누르면 해당 종목을 볼 수 있습니다.';
  draw('roomSectors',{title:'상위 섹터 비교',rows,pick,kind:'rc-sector',modes:[
    {key:'score',name:'투자점수',values:r=>[r.score],max:100,unit:'점',note:'100점 기준 · '+intro},
    ...[20,60].map(n=>({key:'r'+n,name:n+'일 수익률',values:r=>[r['r'+n]],both:true,unit:'%',signed:true,note:'가운데 0% · 수익률은 점수에 미반영. '+intro}))
  ]});
 }
 window.RoomCompare={draw,sectors};
})();
