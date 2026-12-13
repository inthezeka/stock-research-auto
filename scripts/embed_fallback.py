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
