#!/usr/bin/env python3
"""Daily OHLCV bars for the DEEP DIVE "차트" tab -> data/kr-ohlc/{code}.json.

* Codes: every stock in data/fundamentals.json (the Fundamental TOP 20 / deep-dive set) plus the
  configured watch list in data/verified-stock-bars.json.
* Source: Naver fchart daily bars (KRX regular session, adjusted the way Naver charts show them).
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


def codes():
    out = set()
    for path, key in ((ROOT / 'data' / 'fundamentals.json', 'items'), (ROOT / 'data' / 'verified-stock-bars.json', 'items')):
        try:
            items = json.loads(path.read_text(encoding='utf-8')).get(key) or {}
            out.update(items.keys() if isinstance(items, dict) else [str(x.get('code')) for x in items])
        except Exception as exc:  # noqa: BLE001
            print(f'::warning::{path.name} unreadable: {exc}')
    return sorted(c for c in out if re.fullmatch(r'[0-9A-Z]{6}', c or ''))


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
    todo = codes()
    if len(todo) < 50:
        raise RuntimeError(f'only {len(todo)} codes found')
    OUT.mkdir(parents=True, exist_ok=True)
    written = same = 0
    failed = []
    latest = {}
    with ThreadPoolExecutor(max_workers=8) as pool:
        for code, rows, err in pool.map(lambda c: fetch(c, today, after_close), todo):
            if not rows:
                failed.append(f'{code}({err})')
                continue
            day = str(rows[-1][0])
            as_of = f'{day[:4]}-{day[4:6]}-{day[6:]}'
            latest[as_of] = latest.get(as_of, 0) + 1
            path = OUT / f'{code}.json'
            data = {'code': code, 'as_of': as_of, 'source': 'Naver 일봉(KRX)', 'fields': ['date', 'open', 'high', 'low', 'close', 'volume'], 'rows': rows}
            try:
                old = json.loads(path.read_text(encoding='utf-8'))
                if old.get('rows') == rows:
                    same += 1
                    continue
            except Exception:  # noqa: BLE001
                pass
            path.write_text(json.dumps(data, separators=(',', ':')) + '\n', encoding='utf-8')
            written += 1
    print(f'codes {len(todo)} · written {written} · unchanged {same} · failed {len(failed)} · latest {dict(sorted(latest.items())[-3:])}')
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
