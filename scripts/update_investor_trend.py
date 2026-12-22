#!/usr/bin/env python3
"""Investor net buying by market (KOSPI / KOSDAQ) -> data/investor-trend.json.

Feeds investor-trend.html ("수급상세"), opened from the KOSPI card in "① 오늘의 시장 판단".

* Source: Naver Stock 투자자별 매매동향 (KRX regular session, cash market).
* Values are net buying amounts in KRW million (백만원), exactly as published.
* Columns follow the Naver table: 외국인 = 9000 + 9001, 투신(사모) = 3000 + 3100,
  연기금등 = 6000 + 7000, 기관계 = the sum of the six institution columns.
* Unlike foreign-flow.json, today's intraday row is kept and labelled through `stage`.
* The file is rewritten only when a value or the stage changes.
"""
import json
import re
import sys
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'data' / 'investor-trend.json'
KST = timezone(timedelta(hours=9))
BASE = 'https://stock.naver.com/api/domestic/market/trend/'
UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
      '(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36')
SESSIONS = 120  # the page needs 60 for the 3-month total; the API maximum is 200
COLUMNS = ['individual', 'foreign', 'institution', 'fin_invest', 'insurance',
           'trust', 'bank', 'other_fin', 'pension', 'other_corp']


def fetch(path):
    last = None
    for attempt in range(3):
        try:
            req = urllib.request.Request(BASE + path, headers={
                'User-Agent': UA, 'Referer': 'https://stock.naver.com/'})
            with urllib.request.urlopen(req, timeout=25) as r:
                return json.loads(r.read().decode('utf-8'))
        except Exception as exc:  # noqa: BLE001
            last = f'{type(exc).__name__}: {exc}'[:200]
        time.sleep(4 * (attempt + 1))
    raise RuntimeError(f'Naver investor trend unavailable: {path} ({last})')


def values(item):
    """The ten table columns in KRW million, or None when the row is unusable."""
    net = {a.get('investorGubun'): a.get('diffValue') for a in item.get('netAmounts') or []}
    if any(net.get(k) in (None, '') for k in ('1000', '8000', '9000', '7100')):
        return None
    v = {k: round(int(x or 0) / 1e6) for k, x in net.items()}
    g = lambda *keys: sum(v.get(k, 0) for k in keys)  # noqa: E731
    parts = [g('1000'), g('2000'), g('3000', '3100'), g('4000'), g('5000'), g('6000', '7000')]
    row = [g('8000'), g('9000', '9001'), sum(parts), *parts, g('7100')]
    return row if any(row) else None


def daily(market):
    rows = {}
    data = fetch(f'daily?tradeType=KRX&marketType={market}&startIdx=0&pageSize={SESSIONS}')
    for item in data.get('content') or []:
        d = str(item.get('bizdate') or '')
        row = values(item)
        if re.fullmatch(r'\d{8}', d) and row:
            rows[f'{d[:4]}-{d[4:6]}-{d[6:]}'] = row
    if len(rows) < 60:
        raise RuntimeError(f'{market}: only {len(rows)} daily rows')
    out = [[d, *rows[d]] for d in sorted(rows)]
    for r in out:  # every buy has a seller, so the four groups must net to about zero
        gap = r[1] + r[2] + r[3] + r[10]
        if abs(gap) > 1000:
            print(f'::warning::{market} {r[0]} groups do not net to zero ({gap:+,} KRW mn)')
    return out


def intraday(market, day):
    """Cumulative net buying of the latest session: the last print of each 10 minutes."""
    buckets = {}
    for page in range(6):  # startIdx is a page number here
        data = fetch(f'time?tradeType=KRX&marketType={market}&startIdx={page}&pageSize=200')
        for item in data.get('content') or []:
            t, row = str(item.get('time') or ''), values(item)
            if str(item.get('bizdate') or '') != day.replace('-', '') or not re.fullmatch(r'\d{6}', t) or not row:
                continue
            key = t[:3]
            if key not in buckets or t > buckets[key][0]:
                buckets[key] = (t, row)
        if data.get('last') is not False:
            break
    return [[f'{t[:2]}:{t[2:4]}', *row] for t, row in (buckets[k] for k in sorted(buckets))]


def stage_of(day, now):
    if day != now.date().isoformat():
        return 'settled'
    clock = now.hour * 60 + now.minute
    return 'intraday' if clock < 15 * 60 + 31 else 'close' if clock < 19 * 60 + 30 else 'settled'


def main():
    now = datetime.now(KST)
    old = json.loads(OUT.read_text(encoding='utf-8')) if OUT.exists() else {}
    markets = {}
    for m in ('KOSPI', 'KOSDAQ'):
        rows = daily(m)
        day = rows[-1][0]
        ticks = intraday(m, day)
        before = (old.get('markets') or {}).get(m, {}).get('intraday') or {}
        if not ticks and before.get('date') == day:
            ticks = before.get('rows') or []  # Naver clears the series before the next session
        markets[m] = {'daily': rows, 'intraday': {'date': day, 'rows': ticks}}
    days = {m: v['daily'][-1][0] for m, v in markets.items()}
    if days['KOSPI'] != days['KOSDAQ']:
        raise RuntimeError(f'KOSPI and KOSDAQ end on different sessions {days}')
    dataset = {
        'source': 'Naver Stock 투자자별 매매동향(KRX 정규장 현물)',
        'unit': '백만원',
        'columns': COLUMNS,
        'as_of': days['KOSPI'],
        'stage': stage_of(days['KOSPI'], now),
        'markets': markets,
    }
    if {k: old.get(k) for k in dataset} == dataset:
        print('No change; latest', dataset['as_of'], dataset['stage'])
        return
    dataset['fetched_at'] = now.isoformat(timespec='seconds')
    OUT.write_text(json.dumps(dataset, ensure_ascii=False, separators=(',', ':')) + '\n', encoding='utf-8')
    k = markets['KOSPI']['daily'][-1]
    print(f'Saved {len(markets["KOSPI"]["daily"])} sessions · {k[0]} {dataset["stage"]} · 코스피 '
          f'개인 {k[1] / 100:+,.0f}억 외국인 {k[2] / 100:+,.0f}억 기관 {k[3] / 100:+,.0f}억')


if __name__ == '__main__':
    try:
        main()
    except RuntimeError as exc:
        print('::error::' + str(exc))
        sys.exit(1)
