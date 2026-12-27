// FLOW 06 research snapshot. Run after embed_fallback.py; no writes to FLOW 05.
import {readFile,writeFile,rename} from 'node:fs/promises';
const target='data/cta-position.json';
const json=async p=>JSON.parse(await readFile(p,'utf8'));
const old=await json(target).catch(()=>({}));
const out={version:1,kr:{},us:{},retained:[]};
const now=new Date(Date.now()+9*3600000).toISOString(),today=now.slice(0,10);
const dayOK=d=>typeof d==='string' && /^\d{4}-\d{2}-\d{2}$/.test(d) && d<=today && Number.isFinite(Date.parse(d)) && new Date(d).toISOString().slice(0,10)===d;
const check=(b,s)=>{if(!b)throw new Error(s)};
const num=Number.isFinite,round=n=>+n.toFixed(2);
const source={KS200:['73','코스피200','KOSPI','K2I'],KQ150:['31','코스닥150','KOSDAQ','KQI']};
const contracts={ES:['13874A','E-MINI S&P 500'],NQ:['209742','NASDAQ MINI']};
const tff='https://publicreporting.cftc.gov/resource/gpe5-46if.json?'+new URLSearchParams({
 '$select':'report_date_as_yyyy_mm_dd,cftc_contract_market_code,contract_market_name,lev_money_positions_long,lev_money_positions_short,futonly_or_combined',
 '$where':"cftc_contract_market_code in ('13874A','209742') AND futonly_or_combined='FutOnly'",
 '$order':'report_date_as_yyyy_mm_dd DESC,cftc_contract_market_code ASC','$limit':'140'
});
async function get(url,options={}){
 for(let i=0;i<2;i++)try{
  const res=await fetch(url,{...options,signal:AbortSignal.timeout(10000),headers:{Accept:'application/json','User-Agent':'Mozilla/5.0 (compatible; MYStockRoom/1.0)',...options.headers}});
  check(res.ok,'HTTP '+res.status);return await res.json();
 }catch(e){if(i)console.warn('Source unavailable:',new URL(url).hostname,e.message)}
 return null;
}
const html=await readFile('index.html','utf8');
const flows=JSON.parse(html.match(/^const flow05Data=(.+);$/m)?.[1]||'{}');
const [positions,ks,kq,cash]=await Promise.all([get(tff),...Object.values(source).map(([c])=>get('https://stock.nett.kr/data/index/'+c+'.json')),json('data/foreign-flow.json').catch(()=>null)]);
const spots={KS200:ks,KQ150:kq};
function series(key){
 const [code,name]=contracts[key];check(Array.isArray(positions),'CFTC response');
 const rows=positions.filter(t=>t.cftc_contract_market_code===code).map(t=>{
  check(t.contract_market_name.trim()===name && t.futonly_or_combined==='FutOnly','unexpected contract');
  const d=t.report_date_as_yyyy_mm_dd.slice(0,10),v=[t.lev_money_positions_long,t.lev_money_positions_short];
  check(dayOK(d)&&v.every(x=>/^\d+$/.test(String(x))&&Number.isSafeInteger(+x))&&v.some(x=>+x>0),'invalid CFTC row');
  return [d,...v.map(Number)];
 }).sort((a,b)=>a[0].localeCompare(b[0]));
 check(rows.length>=20&&rows.every((r,i)=>!i||r[0]>rows[i-1][0]),'short or duplicate CFTC history');
 check(rows.at(-1)[0]>=(old.us?.[key]?.at(-1)?.[0]||''),'stale CFTC data');
 return rows.slice(-60);
}
try{
 const es=series('ES'),nq=series('NQ');
 check(es.length===nq.length&&es.every((r,i)=>r[0]===nq[i][0]),'CFTC dates differ');out.us={ES:es,NQ:nq};
}catch(e){out.us=old.us||{};out.retained.push('US');console.warn('CFTC: kept prior data:',e.message)}
async function krx(key,date){
 const d=date.replaceAll('-',''),p=source[key][3];
 const url='https://data.krx.co.kr/comm/bldAttendant/getJsonData.cmd?prodId01=KR___FU'+p+'&prodId=KR___FU'+p+'&aggBasTpCd=0&trdDdBox1='+d+'&trdDdBox2='+d+'&trdDd='+d;
 const data=await get(url,{method:'POST',headers:{Referer:'https://data.krx.co.kr/contents/MMC/ISIF/isif/MMCISIF011.cmd','Content-Type':'application/x-www-form-urlencoded; charset=UTF-8'},body:'bld=dbms%2FMDC%2FSTAT%2Fstandard%2FMDCSTAT12501'});
 const value=v=>/^-?\d+(?:\.\d+)?$/.test(String(v).replaceAll(',',''))?Number(String(v).replaceAll(',','')):null;
 return (data?.output||[]).flatMap(x=>{
  const m=/^(코스피200|코스닥150) F (\d{6}) \(주간\)$/.exec(x.ISU_NM);
  if(x.SECUGRP_ID!=='FU'||!m||m[1]!==source[key][1]||!x.ISU_CD||m[2]<d.slice(0,6))return [];
  return [{code:x.ISU_CD,month:m[2],close:value(x.TDD_CLSPRC),oi:value(x.ACC_OPNINT_QTY),spot:value(x.SPOT_PRC),volume:value(x.ACC_TRDVOL)}];
 }).sort((a,b)=>a.month.localeCompare(b.month));
}
async function regular(key,bars){
 try{
  const [a,b]=await Promise.all(bars.slice(0,2).map(r=>krx(key,r[0])));
  const last=a[0],prev=b.find(x=>x.code===last?.code);
  check(last&&prev&&[last,prev].every(t=>t.volume>0&&t.close>0&&t.oi>0&&Number.isSafeInteger(t.oi)),'missing KRX pair');
  check(Math.abs(last.close-bars[0][4])<0.01,'front month mismatch');
  return {month:last.month,price:last.close,delta:round(last.close-prev.close),oi:last.oi,change:last.oi-prev.oi,spot:last.spot,roll:b[0]?.code!==last.code};
 }catch(e){
  console.warn(key,'KRX comparison withheld:',e.message);
  const prior=old.kr?.[key];
  return prior?.day===bars[0][0]&&prior?.regular?.price===bars[0][4]?prior.regular:null;
 }
}
async function korea(key){
 const [code,name,broad]=source[key],s=spots[key],flow=flows[key],bars=flow.rows;
 check(s?.kind==='index'&&String(s.code)===code&&s.name.replace(/\s/g,'')===name,'wrong index');
 check(s.d.length===s.c.length&&s.d.at(-1)===s.asof,'index lengths');
 const day=bars[0][0];
 check(day>=(old.kr?.[key]?.day||'') && dayOK(day) && bars.length>=49,'old or short futures history');
 check(!(day===today && now.slice(11,16)<'15:45'),'open session');
 const reg=await regular(key,bars);
 const px=s.d.map((d,i)=>[d,s.c[i]]).filter(r=>r[0]<=day).slice(-270);
 // Published index history is often T+1. Only append a close for the next verified session.
 if(px.at(-1)?.[0]!==day){
  const close=reg?.spot>0?reg.spot:flow.spot?.[0]===day?flow.spot[1]:null;
  check(px.at(-1)?.[0]===bars[1][0]&&close>0,'spot lag');px.push([day,close]);
 }
 check(px.length>=231&&px.every(([d,p],i)=>dayOK(d)&&num(p)&&p>0&&(!i||d>px[i-1][0]&&Date.parse(d)-Date.parse(px[i-1][0])<=12*86400000)),'incomplete index prices');
 check(bars.slice(0,49).every(([d,,f,,p],i)=>px.at(-1-i)[0]===d&&num(f)&&num(p)&&p>0),'futures calendar mismatch');
 const close=px.at(-1)[1];
 check(!(reg?.spot>0)||Math.abs(reg.spot-close)<0.01,'spot disagreement');
 const cashRows=cash?.markets?.[broad]?.filter(r=>r[0]<=day)?.slice(-5);
 const spot5=cash?.unit==='억원'&&cashRows?.length===5&&cashRows.every(([d,x],i)=>num(x)&&d===bars[4-i][0])?cashRows.reduce((acc,r)=>acc+r[1],0):null;
 const sum=(i,n)=>bars.slice(i,i+n).reduce((a,r)=>a+r[2],0);
 const ticks=px.map(r=>Math.round(r[1]*100));
 const levels=i=>[20,60,120,200].map(n=>{
  const end=ticks.length-i,total=ticks.slice(end-n,end).reduce((a,b)=>a+b,0);
  const sign=Math.sign(ticks[end-1]*n-total);
  const before=Math.sign(ticks[end-2]*n-(total-ticks[end-1]+ticks[end-1-n]));
  return [n,total/(100*n),sign,sign>0&&before<=0?1:sign<0&&before>=0?-1:0];
 });
 // A descriptive regime, not a position, trading instruction or fitted probability.
 const hist=Array.from({length:30},(_,i)=>{
  const ma=levels(i), f5=sum(i,5),f20=sum(i,20);
  const up=ma.filter(x=>x[2]>0).length,dn=ma.filter(x=>x[2]<0).length;
  const state=up>=3&&f5>0&&f20>0?1:dn>=3&&f5<0&&f20<0?-1:0;
  return [bars[i][0],f5,state,f20];
 }).reverse();
 return {day,close,levels:levels(0),today:bars[0][2],spot5,hist,regular:reg};
}
const keys=Object.keys(source),results=await Promise.allSettled(keys.map(korea));
for(const [i,r] of results.entries()){
 const k=keys[i];
 if(r.status==='fulfilled')out.kr[k]=r.value;
 else{if(old.kr?.[k])out.kr[k]=old.kr[k];out.retained.push(k);console.warn(k,'kept prior data:',r.reason.message)}
}
if(out.retained.length)console.warn('::warning::FLOW 06 retained or withheld: '+out.retained.join(', '));
const text=JSON.stringify(out)+'\n';
if(text!==JSON.stringify(old)+'\n'){
 await writeFile(target+'.tmp',text);await rename(target+'.tmp',target);
}
console.log('FLOW 06:',Object.entries(out.kr).map(([k,r])=>[k,r.day,r.hist.at(-1),r.regular?.change]),out.us.ES?.at(-1),out.us.NQ?.at(-1));
