#!/usr/bin/env python3
import json, re
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
html_path=ROOT/"index.html"
data_path=ROOT/"data/market-data.json"

data=json.loads(data_path.read_text(encoding="utf-8"))
payload=json.dumps(data,ensure_ascii=False,separators=(",",":"))
html=html_path.read_text(encoding="utf-8")

pat=r"const EMBEDDED_FALLBACK_DATA=.*?;\n"
replacement="const EMBEDDED_FALLBACK_DATA="+payload+";\n"
new,count=re.subn(pat,replacement,html,count=1,flags=re.S)
if count!=1:
    raise SystemExit("EMBEDDED_FALLBACK_DATA marker not found exactly once")
html_path.write_text(new,encoding="utf-8")
print("embedded fallback synchronized")

# FLOW 05: keep the latest verified day-session snapshot separately per market.
def refresh_flow05(text):
    from datetime import datetime, timedelta, timezone, date
    import math
    import requests
    from bs4 import BeautifulSoup
    from concurrent.futures import ThreadPoolExecutor
    marker = re.search(r'^const flow05Data=(.+);$', text, re.M)
    if not marker:
        return text
    saved = json.loads(marker[1])
    tz = timezone(timedelta(hours=9))
    now = datetime.now(tz)
    today = now.date().isoformat()
    def read(url):
        try:
            r = requests.get(url, timeout=12, headers={'User-Agent':'Mozilla/5.0 (compatible; StockResearch/1.0)'})
            r.raise_for_status()
            if 'stock.nett.kr' in url:
                return BeautifulSoup(r.content.decode('utf-8'), 'html.parser')
            return r.json()
        except Exception as exc:
            print('FLOW 05 unavailable:',url,type(exc).__name__)
    def num(x):
        return type(x) in (float,int) and math.isfinite(x)
    api = 'https://ws.yasun.gg/api/'
    contracts = {'KS200':('코스피200','73'), 'KQ150':('코스닥150','31')}
    urls = {'quotes':api+'prices', 'vol':'https://dashboard.subwayyy.kr/api/vkospi'}
    for key,(_,code) in contracts.items():
        urls[key] = api+'candles/daily?symbol=%5E'+key+'&limit=60'
        urls[key+'spot'] = 'https://stock.nett.kr/index/'+code+'/'
    with ThreadPoolExecutor(max_workers=4) as pool:
        res = dict(zip(urls,pool.map(read,urls.values())))
    for key,(name,_) in contracts.items():
        prev = saved[key]
        try:
            d = res[key]
            scope = d['investorScope']
            if d['symbol']!='^'+key or scope['kind']!='futures' or name+' 선물 · 주간 투자자 순매수'!=scope['label']:
                raise ValueError('unexpected instrument/session')
            flows = {x['date']:x for x in d['investor']}
            bars = sorted(d['rows'],key=lambda r:r['date'],reverse=True)
            # Investor series includes some holidays. Only join to actual session bars.
            # Keep previously verified older amounts when they leave the provider window.
            history = {row[0]:row for row in prev['rows']}
            oldest = min(flows)
            rows = []
            for b in bars:
                if len(rows) == 50:
                    break
                day = b['date']
                if day>today or (day==today and (now.hour,now.minute)<(15,45)):
                    continue
                if day not in flows and not rows:
                    continue
                a = flows.get(day,{})
                vals = [a.get(j) for j in ('retail','foreign','instit')]
                if day < oldest and day in history:
                    vals = history[day][1:4]
                if not all(map(num,vals)) or not num(b['close']) or b['close']<=0:
                    break
                if rows and rows[-1][0]<=day:
                    break
                date.fromisoformat(day)
                rows.append([day,*vals,b['close']])
            if len(rows)<max(20,len(prev['rows'])) or rows[0][0]<prev['rows'][0][0] or not any(rows[0][1:4]):
                raise ValueError('incomplete/stale series')
            prev['rows'] = rows
            prev['at'] = now.strftime('%Y-%m-%d %H:%M')
            print('FLOW 05',key,rows[0],len(rows))
        except Exception as exc:
            print('FLOW 05 retaining last observation',key,type(exc).__name__)
        day = prev['rows'][0][0]
        try:
            soup = res[key+'spot']
            if soup.select_one('.st-quote__name').get_text(strip=True).replace(' ','')==name and soup.select_one('.st-quote__asof').get_text(strip=True)==day+' 종가':
                price = float(soup.select_one('.st-quote__close').get_text(strip=True).replace(',',''))
                if num(price) and price>0:
                    prev['spot'] = [day,price]
        except Exception:
            print('FLOW 05 spot unavailable',key)
        try:
            q = next(x for x in res['quotes'] if x['symbol']=='^'+key)
            stamp = datetime.fromtimestamp(q['timestamp']/1000,tz).strftime('%Y-%m-%d %H:%M')
            if stamp>=prev['oi'][0] and num(q['oivolume']) and q['oivolume']>0 and num(q['oichange']):
                prev['oi'] = [stamp,q['oivolume'],q['oichange']]
        except Exception:
            print('FLOW 05 OI unavailable',key)
    vol = res['vol'] or {}
    if vol.get('meta',{}).get('mock') is False:
        series = sorted([r for r in vol['series'] if r['date']<=today and num(r['vkospi']) and r['vkospi']>0], key=lambda r:r['date'])
        if len(series)>1 and series[-1]['date']>=saved['vk'][0] and series[-2]['date']<series[-1]['date']:
            saved['vk'] = [series[-1]['date'],series[-1]['vkospi'],round(series[-1]['vkospi']-series[-2]['vkospi'],2)]
    payload = json.dumps(saved,ensure_ascii=False,separators=(',',':'),allow_nan=False)
    return text[:marker.start(1)] + payload + text[marker.end(1):]

try:
    synced = refresh_flow05(new)
    if synced != new:
        html_path.write_text(synced,encoding='utf-8')
except Exception as exc:
    print('FLOW 05 retained previous snapshot:',type(exc).__name__)

# Daily cash equity flows in KRW. Keep separate from the 5D share-count series.
def refresh_stock_cash(text):
    from concurrent.futures import ThreadPoolExecutor
    from datetime import date, datetime, timedelta, timezone
    from threading import Event
    from time import monotonic, sleep
    import requests

    match = re.search(r'^const SR_DAY_KRW=(.+);$', text, re.M)
    if not match:
        return text
    previous = json.loads(match[1])
    source = json.loads((ROOT/'data'/'investor-flow.json').read_text(encoding='utf-8'))
    meta = source['meta']
    cutoff = min(meta['market_date'],meta['published_cutoff'])
    now = datetime.now(timezone(timedelta(hours=9)))
    if date.fromisoformat(cutoff)>now.date() or (cutoff==now.date().isoformat() and (now.hour,now.minute)<(15,45)):
        return text
    codes = sorted({c for c in source['items'] if re.fullmatch(r'[0-9]{6}',c)} | {'356860'})
    # Collect after closing, then allow a final revision in the evening run.
    final_pass = cutoff==now.date().isoformat() and now.hour>=20
    cache = {c:previous[c] for c in codes if c in previous and previous[c][0]<=cutoff}
    need = [c for c in codes if final_pass or c not in cache or cache[c][0]!=cutoff]
    if not need:
        return text
    need.sort(key=lambda c:c!='356860')
    api = 'https://api.alphasquare.co.kr/data/'
    stop = Event()
    deadline = monotonic()+155
    def read(url):
        if stop.is_set() or monotonic()>=deadline:
            return None
        try:
            r = requests.get(api+url,timeout=(3,7),headers={'Accept':'application/json'})
            if r.status_code in (401,403,429):
                stop.set()
                print('Stock cash data provider unavailable:',r.status_code)
            r.raise_for_status()
            return r.json()
        except (requests.RequestException,ValueError):
            return None
    ids = {}
    for start in range(0,len(need),40):
        batch = need[start:start+40]
        info = read('v2/stock/details?code='+','.join(batch)) or {}
        for code in batch:
            detail = info.get(code) or {}
            if detail.get('code')==code and detail.get('currency')=='KRW' and type(detail.get('id')) is int:
                ids[code] = detail['id']
    def one(code):
        if stop.is_set() or monotonic()>=deadline:
            return code,None
        sleep(0.18)
        data = read('v3/investor/net-volume-valued/history/'+str(ids[code])+'?offset=0&limit=5') or {}
        for r in data.get('data') or []:
            if r.get('dt')!=cutoff:
                continue
            vals = [r.get('net_vol_valued_'+k) for k in ('individual','foreigner','institutional','other_corporations')]
            if all(type(x) is int and abs(x)<2**53 for x in vals) and sum(vals)==0 and any(vals):
                return code,[cutoff,*vals[:3]]
        return code,None
    with ThreadPoolExecutor(max_workers=4) as pool:
        for code,row in pool.map(one,ids):
            if row:
                cache[code]=row
    # Secondary source: only the dated, completed KRX table, in rounded hundred-million KRW.
    # Never mix sources within a stock/date, or infer value from shares and close.
    from bs4 import BeautifulSoup
    secondary_stop = Event()
    def krx_close(code):
        if secondary_stop.is_set() or monotonic()>=deadline:
            return code,None
        sleep(0.35)
        try:
            response = requests.get('https://www.alphapass.kr/stock/'+code+'/today',timeout=(3,7))
            if response.status_code in (401,403,429):
                secondary_stop.set()
                print('Secondary cash source unavailable:',response.status_code)
            response.raise_for_status()
            doc = BeautifulSoup(response.content.decode('utf-8'),'html.parser')
            stamp = doc.select_one('p.when time[datetime]')
            fact = doc.select_one('p.fact')
            if not stamp or stamp['datetime']!=cutoff or not fact or '('+code+')' not in fact.get_text():
                return code,None
            when = stamp.parent.get_text(strip=True)
            if '마감' not in when or '장중' in when:
                return code,None
            table = doc.find('table')
            if not table or '순매수' not in table.get_text() or 'KRX' not in doc.get_text():
                return code,None
            vals = {}
            for line in table.select('tbody tr'):
                name,amount = line.find('th'),line.find('td')
                if not name or not amount:
                    continue
                val = amount.get_text(strip=True).replace(',','').replace('−','-')
                if re.fullmatch(r'[+-]?\d+억',val):
                    vals[name.get_text(strip=True)] = int(val[:-1])*100_000_000
            data = [vals[x] for x in ('개인','외국인','기관')]
            if not any(data):
                return code,None
            return code,[cutoff,*data,'AP']
        except (requests.RequestException,ValueError,KeyError,TypeError,AttributeError):
            return code,None
    missing = [c for c in need if c not in cache or cache[c][0]!=cutoff or (final_pass and len(cache[c])==5)]
    if missing:
        # Validate availability on the featured stock first, including on the initial release.
        _,featured = krx_close('356860')
        print('Secondary KRX close check TLB',featured)
        if featured and '356860' in missing:
            cache['356860']=featured
            missing.remove('356860')
        with ThreadPoolExecutor(max_workers=3) as pool:
            for code,row in pool.map(krx_close,missing):
                if row:
                    cache[code]=row
    print('Stock cash amounts (KRW)',cutoff,'matched',sum(v[0]==cutoff for v in cache.values()),'of',len(codes),'TLB',cache.get('356860'))
    packed = json.dumps(cache,separators=(',',':'),sort_keys=True,allow_nan=False)
    return text[:match.start(1)]+packed+text[match.end(1):]

try:
    page_text=html_path.read_text(encoding='utf-8')
    with_cash=refresh_stock_cash(page_text)
    if with_cash!=page_text:
        html_path.write_text(with_cash,encoding='utf-8')
except Exception as exc:
    print('Retained previous stock cash data:',type(exc).__name__)
