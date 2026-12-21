#!/usr/bin/env python3
"""Foreign daily net buying for KOSPI / KOSDAQ -> data/foreign-flow.json.

Feeds the "외국인 주간 누적 순매수 · 4주 이평" card in "① 오늘의 시장 판단". The page sums each
calendar week (Mon-Fri) and draws the 4-week simple moving average of those weekly sums.

* Source: Naver Stock investor trend by market (KRX regular session, cash market, KRW).
* Foreign = 외국인(9000) + 기타외국인(9001), stored in 억원 (KRW 100 million).
* Today's row is kept only after the 15:30 close; the 19:35 run overwrites the provisional
  close figures with the settled ones. The file is rewritten only when a value changes.
"""
import json
import re
import sys
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'data' / 'foreign-flow.json'
KST = timezone(timedelta(hours=9))
URL = ('https://stock.naver.com/api/domestic/market/trend/daily'
       '?tradeType=KRX&marketType={market}&startIdx=0&pageSize={size}')
UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
      '(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36')
DAYS = 200  # API maximum per request (about 40 weeks)


def daily(market, now):
    last = None
    for attempt in range(3):
        try:
            req = urllib.request.Request(URL.format(market=market, size=DAYS),
                                         headers={'User-Agent': UA, 'Referer': 'https://stock.naver.com/'})
            with urllib.request.urlopen(req, timeout=25) as r:
                content = json.loads(r.read().decode('utf-8')).get('content') or []
            rows = {}
            for c in content:
                d = str(c.get('bizdate') or '')
                net = {a.get('investorGubun'): a.get('diffValue') for a in c.get('netAmounts') or []}
                if not re.fullmatch(r'\d{8}', d) or net.get('9000') in (None, ''):
                    continue
                day = f'{d[:4]}-{d[4:6]}-{d[6:]}'
                if day > now.date().isoformat():
                    continue
                if day == now.date().isoformat() and (now.hour, now.minute) < (15, 31):
                    continue  # intraday figures are not a session total
                won = int(net['9000']) + int(net.get('9001') or 0)
                rows[day] = round(won / 1e8)
            if len(rows) >= 100:
                return [[d, rows[d]] for d in sorted(rows)]
            last = f'only {len(rows)} rows'
        except Exception as exc:  # noqa: BLE001
            last = f'{type(exc).__name__}: {exc}'[:200]
        time.sleep(4 * (attempt + 1))
    raise RuntimeError(f'Naver investor trend {market} unavailable ({last})')


def main():
    now = datetime.now(KST)
    markets = {m: daily(m, now) for m in ('KOSPI', 'KOSDAQ')}
    if markets['KOSPI'][-1][0] != markets['KOSDAQ'][-1][0]:
        raise RuntimeError('KOSPI and KOSDAQ end on different sessions')
    dataset = {
        'source': 'Naver Stock 투자자별 매매동향(일별, KRX 정규장 현물)',
        'unit': '억원',
        'definition': '외국인(9000) + 기타외국인(9001) 순매수 금액',
        'as_of': markets['KOSPI'][-1][0],
        'markets': markets,
    }
    old = json.loads(OUT.read_text(encoding='utf-8')) if OUT.exists() else {}
    if {k: old.get(k) for k in dataset} == dataset:
        print('No change; latest', dataset['as_of'])
        return
    dataset['fetched_at'] = now.isoformat(timespec='seconds')
    OUT.write_text(json.dumps(dataset, ensure_ascii=False, separators=(',', ':')) + '\n', encoding='utf-8')
    k, q = markets['KOSPI'][-1], markets['KOSDAQ'][-1]
    print(f'Saved {len(markets["KOSPI"])} sessions · {k[0]} 외국인 코스피 {k[1]:+,}억 / 코스닥 {q[1]:+,}억')


if __name__ == '__main__':
    try:
        main()
    except RuntimeError as exc:
        print('::error::' + str(exc))
        sys.exit(1)
