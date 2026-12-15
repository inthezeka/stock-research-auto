"""Close-only KRX breadth. Never treat the discovery quote as a daily bar.

Store rolling inputs separately from watchlist prices in stock-universe.json.
The UI joins each aggregate to the same session's saved KR composite.
"""
from datetime import datetime, timezone
from math import isfinite
import re

SCAN = 'https://scanner.tradingview.com/korea/scan'
FIELDS = ['time', 'open', 'high', 'low', 'close', 'volume']
COLUMNS = [k + suffix for suffix in ('', '[1]', '[2]') for k in FIELDS]


def valid_close(values):
    if not all(isinstance(x, (float, int)) and isfinite(x) for x in values):
        raise ValueError('incomplete OHLCV')
    o, h, l, c, v = values
    if v <= 0 or (h == l and v <= 1):
        return None
    if not (0 < l <= min(o, c) <= max(o, c) <= h):
        raise ValueError('inconsistent OHLC')
    return c


def summarize(day, rows):
    eligible = below = low = 0
    for v in rows.values():
        if len(v) != 6 or not all(p is not None and p > 0 for p in v):
            continue
        eligible += 1
        below += 4 * v[-1] < sum(v[1:5])  # strictly below SMA5 including today
        low += v[-1] < min(v[:5])         # strictly below the previous five closes
    if eligible < 0.90 * len(rows) or not eligible:
        raise ValueError('six-session coverage insufficient')
    return dict(date=day, universe=len(rows), eligible=eligible, below=below, low=low)


def read_bars(session, listings, yahoo, day):
    payload = {'columns': COLUMNS, 'symbols': {'tickers': ['KRX:' + c for c in listings]},
               'range': [0, 5000]}
    response = session.post(SCAN, json=payload, timeout=(4, 20))
    response.raise_for_status()
    result = response.json()
    bars = {}
    if result.get('totalCount') != len(result['data']):
        raise ValueError('truncated regular-session response')
    for item in result['data']:
        symbol, d = item['s'], item['d']
        code = symbol.removeprefix('KRX:')
        if not symbol.startswith('KRX:') or code not in listings or code in bars or len(d) != 18:
            raise ValueError('unexpected or duplicate symbol')
        series = bars[code] = {}
        for i in (0, 6, 12):
            if d[i] is None:
                continue
            date = datetime.fromtimestamp(d[i], timezone.utc).date().isoformat()
            if date > day or date in series:
                raise ValueError('wrong session in scanner')
            series[date] = d[i+1:i+6]
    # Some letter-suffixed preferred issues have no scanner row. Only use
    # dated unadjusted daily candles; never silently shrink the denominator.
    missing = set(listings) - bars.keys()
    if len(missing) > 8:
        raise ValueError('incomplete scanner coverage')
    for code in sorted(missing):
        bars[code] = dated_regular_bars(session, listings[code], day)
    return bars


def dated_regular_bars(session, listing, day):
    # KRX letter suffixes can map to a different feed on foreign providers.
    # Resolve the exact local symbol, then check the session and turnover.
    code = listing['itemcode']
    url = f'https://fchart.stock.naver.com/sise.nhn?symbol={code}&timeframe=day&count=6&requestType=0'
    result = session.get(url, timeout=(4, 8))
    result.raise_for_status()
    if f'symbol="{code}"' not in result.text:
        raise ValueError('symbol mismatch: ' + code)
    rows = {}
    for raw in re.findall(r'<item\s+data="([0-9.|]+)"', result.text):
        stamp, *values = raw.split('|')
        key = datetime.strptime(stamp, '%Y%m%d').date().isoformat()
        if key in rows or key > day or len(values) != 5:
            raise ValueError('invalid regular session: ' + code)
        rows[key] = list(map(float, values))
        valid_close(rows[key])
    if day not in rows or rows[day][-1] != float(listing['tradeVolume']):
        raise ValueError('unmatched daily volume: ' + code)
    return rows


def confirmed_no_trade(session, listing, day):
    if str(listing.get('tradeVolume')) != '0' or str(listing.get('tradeAmount')) != '0':
        return False
    return dated_regular_bars(session, listing, day)[day][-1] == 0


def refresh(previous, page, market, asof, now, session, yahoo, kr_day):
    calendars = [sorted({kr_day(row['date']) for row in market[k]['rows'][-12:]} - {''})[-6:]
                 for k in ('kospi', 'kosdaq')]
    dates = calendars[0]
    if dates != calendars[1] or len(dates) != 6 or dates[-1] != kr_day(asof):
        raise ValueError('index session mismatch')
    day = dates[-1]
    today = now.date().isoformat()
    old_dates = previous.get('dates', [])
    if (day > today or (day == today and (now.hour, now.minute) < (15, 40))
            or (old_dates and day < old_dates[-1])):
        return previous
    if not page or len(page) >= 5000:
        raise ValueError('unavailable or capped listing')
    listings = {}
    for x in page:
        if str(x.get('sosok')) not in ('0', '1') or x.get('type') == 'PF':
            continue
        c = x['itemcode']
        if (not re.fullmatch('[0-9A-Z]{6}', c) or c in listings or not x.get('type')
                or x.get('tradeStopYn') not in ('N', 'Y')):
            raise ValueError('invalid listing: ' + c)
        # A listing can be trading after hours while its KRX daily bar is final.
        # Use this feed for membership only. Prices always come from dated KRX
        # daily candles or the regular-only fallback, never from nowPrice.
        if (x.get('marketStatus') != 'CLOSE' and
                x.get('tradingSessionType') not in ('AFTER_MARKET', 'AFTER_HOURS', 'POST_MARKET')):
            raise ValueError('unconfirmed session: %s %s %s' % (
                c, x.get('marketStatus'), x.get('tradingSessionType')))
        if kr_day(x.get('tradableStatusUpdatedAt')) != day:
            raise ValueError('listing session mismatch')
        listings[c] = x
    old_rows = previous.get('rows', {})
    if (len(listings) < 2500 or len(listings.keys() & old_rows.keys()) < .995 * len(old_rows)
            or min(sum(str(x['sosok']) == m for x in listings.values()) for m in ('0', '1')) < 800):
        raise ValueError('incomplete KOSPI/KOSDAQ universe')
    bars = read_bars(session, listings, yahoo, day)
    # Use exchange sessions, not previous available observations. Two prior
    # scanner bars bridge missed jobs. After a longer gap rebuild the window
    # while retaining the previous published aggregates, never forward-fill.
    available = set(old_dates) | set(dates[-3:])
    keep = [date for date in dates if date in available]
    rows = {}
    for c, x in listings.items():
        history = dict(zip(old_dates, old_rows.get(c, [])))
        listed = datetime.strptime(x['listedDate'], '%Y%m%d').date().isoformat()
        # For local fallback bars also correct the previous sessions in the
        # rolling window; leave historical published aggregates untouched.
        for date in dates:
            if date not in dates[-3:] and date not in bars[c]:
                continue
            if date < listed:
                history[date] = None
            elif date in bars[c]:
                history[date] = valid_close(bars[c][date])
                if date == day and history[date] is None and float(x.get('tradeVolume') or 0) > 1:
                    raise ValueError('missing regular-session trade: ' + c)
            elif date == day:
                if x['tradeStopYn'] != 'Y' and not confirmed_no_trade(session, x, day):
                    raise ValueError('missing current session: ' + c)
                history[date] = None
            elif date not in history:
                history[date] = None  # no bar on this exchange session
        rows[c] = [history.get(date) for date in keep]
    if any(sum(v[i] is not None for v in rows.values()) < .90 * len(rows) for i in range(len(keep))):
        raise ValueError('incomplete session coverage')
    points = {p['date']: p for p in previous.get('points', [])}
    if len(keep) == 6:
        points[day] = summarize(day, rows)
    return dict(dates=keep, rows=rows, points=[points[k] for k in sorted(points)[-6:]])


def publish_breadth(u, market, day, kr):
    """Only replace the rolling KRX window, not prices, research or as_of."""
    import json
    if (kr.get('last_date') != day or kr.get('intraday') or not kr.get('fresh')
            or kr.get('close_log', {}).get(day) != kr.get('score')
            or not isinstance(kr.get('score'), (int, float)) or not 0 <= kr['score'] <= 100):
        raise ValueError('unconfirmed daily KR composite')
    path = u.UNIVERSE_PATH
    data = json.loads(path.read_text(encoding='utf8'))
    if data.get('as_of', '') > day:
        raise ValueError('newer universe already published')
    current = refresh(data.get('kr_breadth') or {}, u._naver_universe_page(), market,
                      day, u.NOW, u.SESSION, u.yahoo_chart, u._kr_day)
    points = current.get('points') or []
    if not points or points[-1]['date'] != day:
        raise ValueError('waiting for six complete sessions')
    p = points[-1]
    n = p['eligible']
    if not (p['universe'] >= 2500 and .90*p['universe'] <= n <= p['universe']
            and 0 <= p['low'] <= p['below'] <= n):
        raise ValueError('invalid breadth totals')
    score = .30*kr['score'] + 40*(1-p['below']/n) + 30*max(0, 1-p['low']/n/.4)
    data['kr_breadth'] = current
    tmp = path.with_suffix('.json.tmp')
    tmp.write_text(json.dumps(data, ensure_ascii=False, separators=(',', ':')), encoding='utf8')
    tmp.replace(path)
    print('NEW FEAR KRX', p, 'score', round(score, 1), flush=True)
    return p
