#!/usr/bin/env python3
"""Daily OHLCV bars for the DEEP DIVE "차트" tab -> data/kr-ohlc/{code}.json.

* Codes: every stock in data/fundamentals.json (the Fundamental TOP 20 / deep-dive set) plus the
  configured watch list in data/verified-stock-bars.json.
* Source: the dashboard's own verified daily bars (data/verified-stock-bars.json) when the stock is
  on that list; otherwise Naver fchart daily bars. Naver's bars follow its combined KRX+NXT quote,
  so the latest bar's close is aligned to the dashboard's KRX close (data/fundamentals.json) of the
  same day, keeping the chart and the card's 현재가 identical.
* Keeps the latest BARS sessions per code as [yyyymmdd, open, high, low, close, volume].
* Today's bar is kept only after the 15:30 close. A file is rewritten only when its bars change.
The browser cannot call Naver directly (CORS), so the page reads these files from Pages or raw.
"""
import json
import re
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'data' / 'kr-ohlc'
KST = timezone(timedelta(hours=9))
URL = 'https://fchart.stock.naver.com/sise.nhn?symbol={code}&timeframe=day&count={count}&requestType=0'
UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
      '(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36')
BARS = 250  # about one year
ITEM = re.compile(r'<item data="(\d{8})\|(\d+)\|(\d+)\|(\d+)\|(\d+)\|(\d+)"')


def load(name):
    try:
        items = json.loads((ROOT / 'data' / name).read_text(encoding='utf-8')).get('items') or {}
        return items if isinstance(items, dict) else {str(x.get('code')): x for x in items}
    except Exception as exc:  # noqa: BLE001
        print(f'::warning::{name} unreadable: {exc}')
        return {}


def verified_rows(item, today, after_close):
    rows = []
    for r in (item or {}).get('rows') or []:
        try:
            d = str(r['date']).replace('-', '')
            c = int(round(float(r['close'])))
            o = int(round(float(r.get('open') or c))) or c
            h = int(round(float(r.get('high') or c))) or c
            l = int(round(float(r.get('low') or c))) or c
            v = int(round(float(r.get('volume') or 0)))
        except (KeyError, TypeError, ValueError):
            continue
        if c <= 0 or not re.fullmatch(r'\d{8}', d) or d > today or (d == today and not after_close):
            continue
        rows.append([int(d), o, max(h, o, c), min(l, o, c), c, v])
    return sorted(rows)[-BARS:]


def align_last(rows, fund):
    """Naver's latest close can be the combined KRX+NXT quote; use the dashboard KRX close."""
    try:
        price, day = int(round(float(fund['price']))), str(fund['price_date']).replace('-', '')
    except (KeyError, TypeError, ValueError):
        return False
    last = rows[-1]
    if str(last[0]) != day or price <= 0 or price == last[4] or abs(price / last[4] - 1) > 0.05:
        return False
    last[4] = price
    last[2], last[3] = max(last[2], price), min(last[3], price)
    return True


def fetch(code, today, after_close):
    last = None
    for attempt in range(3):
        try:
            req = urllib.request.Request(URL.format(code=code, count=BARS + 5),
                                         headers={'User-Agent': UA, 'Referer': 'https://finance.naver.com/'})
            with urllib.request.urlopen(req, timeout=15) as r:
                text = r.read().decode('euc-kr', 'replace')
            rows = []
            for d, o, h, l, c, v in ITEM.findall(text):
                if d > today or (d == today and not after_close):
                    continue
                o, h, l, c, v = int(o), int(h), int(l), int(c), int(v)
                if c <= 0:
                    continue
                if o <= 0 or h <= 0 or l <= 0:  # no trade: flat bar at the close
                    o = h = l = c
                rows.append([int(d), o, max(h, o, c), min(l, o, c), c, v])
            rows.sort()
            if rows:
                return code, rows[-BARS:], None
            last = 'no bars'
        except Exception as exc:  # noqa: BLE001
            last = f'{type(exc).__name__}: {exc}'[:160]
        time.sleep(1.5 * (attempt + 1))
    return code, None, last


def main():
    now = datetime.now(KST)
    today = now.strftime('%Y%m%d')
    after_close = (now.hour, now.minute) >= (15, 31)
    fund, verified = load('fundamentals.json'), load('verified-stock-bars.json')
    todo = sorted(c for c in set(fund) | set(verified) if re.fullmatch(r'[0-9A-Z]{6}', c or ''))
    if len(todo) < 50:
        raise RuntimeError(f'only {len(todo)} codes found')
    OUT.mkdir(parents=True, exist_ok=True)
    written = same = aligned = 0
    failed = []
    latest = {}
    own = {c: verified_rows(verified.get(c), today, after_close) for c in todo if c in verified}
    own = {c: r for c, r in own.items() if len(r) >= 120}
    naver = [c for c in todo if c not in own]
    with ThreadPoolExecutor(max_workers=8) as pool:
        fetched = list(pool.map(lambda c: fetch(c, today, after_close), naver))
    results = [(c, r, None, '대시보드 검증 일봉(KRX 종가)') for c, r in own.items()]
    results += [(c, r, e, 'Naver 일봉(마지막 종가는 KRX 종가)') for c, r, e in fetched]
    for code, rows, err, source in results:
        if not rows:
            failed.append(f'{code}({err})')
            continue
        if code not in own and code in fund and align_last(rows, fund[code]):
            aligned += 1
        day = str(rows[-1][0])
        as_of = f'{day[:4]}-{day[4:6]}-{day[6:]}'
        latest[as_of] = latest.get(as_of, 0) + 1
        path = OUT / f'{code}.json'
        data = {'code': code, 'as_of': as_of, 'source': source, 'fields': ['date', 'open', 'high', 'low', 'close', 'volume'], 'rows': rows}
        try:
            old = json.loads(path.read_text(encoding='utf-8'))
            if old.get('rows') == rows and old.get('source') == source:
                same += 1
                continue
        except Exception:  # noqa: BLE001
            pass
        path.write_text(json.dumps(data, separators=(',', ':')) + '\n', encoding='utf-8')
        written += 1
    print(f'codes {len(todo)} (verified {len(own)}, naver {len(naver)}) · written {written} · unchanged {same} · '
          f'last close aligned to KRX {aligned} · failed {len(failed)} · latest {dict(sorted(latest.items())[-3:])}')
    if failed:
        print('failed: ' + ' '.join(failed[:30]))
    if len(failed) > len(todo) * 0.2:
        raise RuntimeError(f'too many failures ({len(failed)}/{len(todo)})')


if __name__ == '__main__':
    try:
        main()
    except RuntimeError as exc:
        print('::error::' + str(exc))
        sys.exit(1)
