#!/usr/bin/env python3
"""KR margin credit balance and investor deposits from KOFIA FreeSIS.

Feeds the credit card in "① 오늘의 시장 판단" (index.html reads data/credit-balance.json).

* 신용공여 잔고 추이 (STATSCU0100000070): 신용거래융자 전체 / 유가증권 / 코스닥
* 증시자금추이     (STATSCU0100000060): 투자자예탁금, 위탁매매 미수금, 실제 반대매매금액, 비중
* KOSPI / KOSDAQ daily closes (Naver fchart) only for dates that already have a credit row,
  so the card can compare credit growth with the index move over the same sessions.

FreeSIS publishes a session after brokers report on settlement basis, so the newest row is
normally the previous KRX session (one business day lag). There is no intraday figure.

Saved rows are kept; FreeSIS values for the same date replace them (revisions). The file is
rewritten only when the dataset changes, so runs without a new row make no commit.
Amounts are in KRW million (백만원), exactly as FreeSIS publishes them.

Not scheduled in GitHub Actions: FreeSIS times out for GitHub-hosted (overseas) runners
(tested 2026-12-21). The weekday collection runs from the owner's PC on a Korean network
(Aside routine "FreeSIS 신용잔고 → MY Stock Room"), which writes the same format and
commits data/credit-balance.json with [skip ci]; the next daily-update.yml release
(15:40 / 20:00 / 07:00 KST) publishes it. Run this script by hand on a Korean network to
rebuild the file, or pass raw responses saved elsewhere via CREDIT_INPUT_DIR
(credit.json, funds.json, KOSPI.xml, KOSDAQ.xml).
"""
import json
import os
import re
import sys
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'data' / 'credit-balance.json'
KST = timezone(timedelta(hours=9))
API = 'https://freesis.kofia.or.kr/meta/getMetaDataList.do'
CREDIT_OBJ = 'STATSCU0100000070BO'
FUNDS_OBJ = 'STATSCU0100000060BO'
KEEP_ROWS = 400
UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
      '(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36')
COLUMNS = ['date', 'credit_total', 'credit_kospi', 'credit_kosdaq', 'investor_deposit',
           'uncollected', 'forced_sale', 'forced_sale_pct', 'kospi_close', 'kosdaq_close']
FIXTURE = os.getenv('CREDIT_INPUT_DIR')  # saved raw responses: credit.json, funds.json, KOSPI.xml, KOSDAQ.xml


def _num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and x == x


def freesis(obj, start, end, name):
    if FIXTURE:
        return json.loads(Path(FIXTURE, name + '.json').read_text(encoding='utf-8'))['ds1']
    body = json.dumps({'dmSearch': {'tmpV40': '1000000', 'tmpV41': '1', 'tmpV1': 'D',
                                    'tmpV45': start, 'tmpV46': end, 'OBJ_NM': obj}}).encode()
    headers = {'Content-Type': 'application/json; charset=utf-8', 'X-Requested-With': 'XMLHttpRequest',
               'User-Agent': UA, 'Origin': 'https://freesis.kofia.or.kr',
               'Referer': 'https://freesis.kofia.or.kr/stat/FreeSIS.do?parentDivId=MSIS10000000000000&serviceId=' + obj[:-2]}
    last = None
    for attempt in range(3):
        try:
            req = urllib.request.Request(API, data=body, headers=headers, method='POST')
            with urllib.request.urlopen(req, timeout=30) as r:
                rows = json.loads(r.read().decode('utf-8')).get('ds1')
            if isinstance(rows, list) and rows:
                return rows
            last = 'empty ds1'
        except Exception as exc:  # noqa: BLE001
            last = f'{type(exc).__name__}: {exc}'[:240]
        time.sleep(4 * (attempt + 1))
    raise RuntimeError(f'FreeSIS {obj} unavailable ({last})')


def index_closes(symbol):
    if FIXTURE:
        text = Path(FIXTURE, symbol + '.xml').read_text(encoding='utf-8')
    else:
        url = f'https://fchart.stock.naver.com/sise.nhn?symbol={symbol}&timeframe=day&count=420&requestType=0'
        req = urllib.request.Request(url, headers={'User-Agent': UA, 'Referer': 'https://finance.naver.com/'})
        with urllib.request.urlopen(req, timeout=25) as r:
            text = r.read().decode('euc-kr', 'replace')
    out = {}
    for d, close in re.findall(r'data="(\d{8})\|[\d.]+\|[\d.]+\|[\d.]+\|([\d.]+)\|\d+"', text):
        out[f'{d[:4]}-{d[4:6]}-{d[6:]}'] = round(float(close), 2)
    return out


def iso(d):
    return f'{d[:4]}-{d[4:6]}-{d[6:8]}'


def main():
    now = datetime.now(KST)
    end, start = now.strftime('%Y%m%d'), (now - timedelta(days=560)).strftime('%Y%m%d')
    old = {}
    if OUT.exists():
        old = json.loads(OUT.read_text(encoding='utf-8'))
    saved = {r[0]: list(r) + [None] * (len(COLUMNS) - len(r)) for r in old.get('rows') or []}

    credit = freesis(CREDIT_OBJ, start, end, 'credit')
    try:
        funds = {str(r.get('TMPV1')): r for r in freesis(FUNDS_OBJ, start, end, 'funds')}
    except RuntimeError as exc:
        print('::warning::' + str(exc))
        funds = {}
    closes = {}
    for sym in ('KOSPI', 'KOSDAQ'):
        try:
            closes[sym] = index_closes(sym)
        except Exception as exc:  # noqa: BLE001
            print(f'::warning::{sym} closes unavailable: {type(exc).__name__}')
            closes[sym] = {}

    today = now.date().isoformat()
    fresh = 0
    for r in credit:
        d = str(r.get('TMPV1') or '')
        if not re.fullmatch(r'\d{8}', d) or iso(d) > today:
            continue
        total, kospi, kosdaq = r.get('TMPV2'), r.get('TMPV3'), r.get('TMPV4')
        if not all(_num(x) and x > 0 for x in (total, kospi, kosdaq)):
            continue
        if abs(total - kospi - kosdaq) > 5:
            raise SystemExit(f'FreeSIS split does not add up on {d}: {total} != {kospi} + {kosdaq}')
        day = iso(d)
        row = saved.get(day) or [day] + [None] * (len(COLUMNS) - 1)
        row[1:4] = [int(total), int(kospi), int(kosdaq)]
        f = funds.get(d)
        if f:
            dep, misu, forced, pct = (f.get(k) for k in ('TMPV2', 'TMPV5', 'TMPV6', 'TMPV7'))
            row[4] = int(dep) if _num(dep) and dep > 0 else row[4]
            row[5] = int(misu) if _num(misu) and misu >= 0 else row[5]
            row[6] = int(forced) if _num(forced) and forced >= 0 else row[6]
            row[7] = float(pct) if _num(pct) and pct >= 0 else row[7]
        row[8] = closes['KOSPI'].get(day, row[8])
        row[9] = closes['KOSDAQ'].get(day, row[9])
        saved[day] = row
        fresh += 1
    if fresh < 20:
        raise SystemExit(f'FreeSIS returned only {fresh} usable credit rows')

    rows = [saved[k] for k in sorted(saved)][-KEEP_ROWS:]
    last, prev = rows[-1], rows[-2]
    jump = abs(last[1] / prev[1] - 1)
    if jump > 0.1:
        print(f'::warning::Credit balance moved {jump:.1%} on {last[0]}; check FreeSIS before trusting the card')
    dataset = {
        'source': '금융투자협회 FreeSIS · 신용공여 잔고 추이(STATSCU0100000070) · 증시자금추이(STATSCU0100000060); '
                  '지수 종가 Naver',
        'unit': '백만원',
        'lag_note': '증권사 결제 기준 집계라 1영업일 늦게 공개 · 장중 실시간 수치 없음',
        'columns': COLUMNS,
        'as_of': last[0],
        'rows': rows,
    }
    if {k: old.get(k) for k in dataset} == dataset:
        print('No new FreeSIS rows; latest', last[0])
        return
    dataset['fetched_at'] = now.isoformat(timespec='seconds')
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(dataset, ensure_ascii=False, separators=(',', ':')) + '\n', encoding='utf-8')
    print(f'Saved {len(rows)} rows · latest {last[0]} · 신용융자 {last[1]:,} (코스피 {last[2]:,} / 코스닥 {last[3]:,}) 백만원'
          f' · 예탁금 {last[4] if last[4] is None else format(last[4], ",")}')


if __name__ == '__main__':
    try:
        main()
    except RuntimeError as exc:
        print('::error::' + str(exc))
        sys.exit(1)
