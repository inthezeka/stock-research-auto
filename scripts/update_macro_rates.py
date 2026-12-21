#!/usr/bin/env python3
"""DXY · 국고채 3년/10년 · 한미 10년 금리차 · 한은 기준금리 -> data/macro-rates.json
(MY Stock Room "USD/KRW 환율" 카드의 참고 수치. 백테스트 안 함, 신호·배지 없음.)

* DXY: Naver 증권 달러인덱스(ICE, 10분 지연) 현재값과 일별 종가(뉴욕 18:10). 1일 = Naver 전일 대비,
  5일·20일 = 현재값 / 5·20 거래일 전 종가 - 1.
* 국고채 3년·10년: Naver 증권 Reuters KR3YT=RR / KR10YT=RR 일별 종가(16시 무렵 게시).
  1일·5일·20일 변화는 bp. 오늘 값은 16:20 이후에만 쓴다(장중 값 제외).
* 한미 10년 금리차 = 美10년 - 韓10년 (bp). 美10년은 US 10Y 카드(급등 필터)와 같은 정의:
  한국 거래일 d의 값 = d 이전 날짜의 가장 최근 美 종가 (Naver Reuters US10YT=RR).
* 한은 기준금리: Naver 증권 주요 기준금리(KROCRT=ECIX), 바뀐 날짜와 폭.
The browser cannot call Naver (CORS), so the page reads this JSON from Pages or raw.githubusercontent.
Offline test: python update_macro_rates.py --offline DIR --now 2026-12-21T22:00 --out x.json
  (DIR has dxy-daily.json, dxy-now.json, kr3y.json, kr10y.json, std.json, us10y-naver.json)
"""
import argparse
import bisect
import json
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import update_us10y_filter as u10  # noqa: E402  (shares the Naver fetch and US10Y close parsing)

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'data' / 'macro-rates.json'
KST = u10.KST
BASE = 'https://stock.naver.com/api/securityService/marketindex/'
REF = 'https://stock.naver.com/marketindex'
KEEP = 30
SOURCE = ('Naver 증권 · DXY: ICE 달러인덱스(10분 지연) · 국고채: Reuters KR3YT=RR·KR10YT=RR 종가 · '
          '美10년: Reuters US10YT=RR 종가 · 기준금리: 한국은행')


def jget(path):
    return json.loads(u10.get(BASE + path, REF))


def num(x):
    try:
        return float(str(x).replace(',', ''))
    except (TypeError, ValueError):
        return None


def series(rows, now, kr=False):
    out = {}
    for x in rows or []:
        stamp = str(x.get('localTradedAt') or '')
        v = num(x.get('closePrice'))
        try:
            ts = datetime.fromisoformat(stamp)
        except ValueError:
            continue
        if v is None or ts > now:
            continue
        if kr:  # today's Korean bond row is final only after the 16:00 posting
            k = now.astimezone(KST)
            if stamp[:10] == k.strftime('%Y-%m-%d') and (k.hour, k.minute) < (16, 20):
                continue
        out[stamp[:10]] = v
    return sorted(out.items())


def bp(a, b):
    return None if a is None or b is None else round((a - b) * 100, 2)


def bond(rows):
    if len(rows) < 25:
        raise RuntimeError(f'bond rows too few: {len(rows)}')
    v = [r[1] for r in rows]
    return {'date': rows[-1][0], 'value': round(v[-1], 4), 'bp1': bp(v[-1], v[-2]), 'bp5': bp(v[-1], v[-6]),
            'bp20': bp(v[-1], v[-21]), 'rows': [[d, round(x, 4)] for d, x in rows[-KEEP:]]}


def dxy_block(daily, now_item):
    if len(daily) < 25:
        raise RuntimeError(f'DXY closes too few: {len(daily)}')
    cur, stamp = num(now_item.get('closePrice')), str(now_item.get('localTradedAt') or '')
    s = list(daily)
    if cur is not None and stamp[:10] > s[-1][0]:
        s.append((stamp[:10], cur))
    elif cur is not None:
        s[-1] = (s[-1][0], cur)
    else:
        cur, stamp = s[-1][1], s[-1][0]
    pct = lambda k: round((s[-1][1] / s[-1 - k][1] - 1) * 100, 2) if len(s) > k else None  # noqa: E731
    try:
        at_kst = datetime.fromisoformat(stamp).astimezone(KST).strftime('%Y-%m-%d %H:%M')
    except ValueError:
        at_kst = stamp[:16]
    return {'value': round(cur, 2), 'at': stamp, 'at_kst': at_kst,
            'change_pct': num(now_item.get('fluctuationsRatio')), 'change': num(now_item.get('fluctuations')),
            'prev_close': round(daily[-1][1], 2) if daily[-1][0] < stamp[:10] else round(daily[-2][1], 2),
            'chg5_pct': pct(5), 'chg20_pct': pct(20), 'delay': now_item.get('delayTimeName') or '',
            'closes': [[d, round(x, 2)] for d, x in daily[-KEEP:]]}


def build(raw, now):
    k3, k10 = bond(series(raw['kr3y'], now, kr=True)), bond(series(raw['kr10y'], now, kr=True))
    us = u10.parse_us(raw['us10y'], now)
    us_dates = sorted(us)

    def us_before(d):
        i = bisect.bisect_left(us_dates, d) - 1
        return (us_dates[i], us[us_dates[i]]) if i >= 0 else (None, None)

    rows10 = k10['rows']
    spread = None
    if rows10:
        d, kv = rows10[-1]
        ud, uv = us_before(d)
        spread = {'date': d, 'us_date': ud, 'us10y': uv, 'kr10y': kv, 'bp': bp(uv, kv)}
        if len(rows10) > 20:
            d0, kv0 = rows10[-21]
            ud0, uv0 = us_before(d0)
            spread.update({'base_date': d0, 'bp20_change': None if bp(uv0, kv0) is None or spread['bp'] is None
                           else round(spread['bp'] - bp(uv0, kv0), 2)})
    bok = next((x for x in raw['std'] or [] if x.get('reutersCode') == 'KROCRT=ECIX'), None)
    bok = {'rate': num(bok.get('closePrice')), 'date': str(bok.get('localTradedAt') or '')[:10],
           'change': num(bok.get('fluctuations'))} if bok else None
    return {
        'generated_at': now.astimezone(KST).isoformat(timespec='minutes'),
        'source': SOURCE,
        'note': '참고 수치 · 백테스트 안 함 · 신호 아님',
        'dxy': dxy_block(series(raw['dxy_daily'], now), raw['dxy_now'] or {}),
        'kr3y': k3,
        'kr10y': k10,
        'spread10y': spread,
        'bok': bok,
    }


def fetch_raw(now):
    pages = lambda code: jget(f'bond/{code}/prices?page=1&pageSize=60')  # noqa: E731  (60 sessions)
    return {
        'dxy_daily': jget('exchange/.DXY/prices?page=1&pageSize=60'),
        'dxy_now': jget('exchange/.DXY'),
        'kr3y': pages('KR3YT%3DRR'),
        'kr10y': pages('KR10YT%3DRR'),
        'std': jget('majors/standardInterest'),
        'us10y': sum((jget(f'bond/US10YT%3DRR/prices?page={p}&pageSize=60') for p in (1, 2)), []),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--offline')
    ap.add_argument('--now')
    ap.add_argument('--out', default=str(OUT))
    a = ap.parse_args()
    now = datetime.fromisoformat(a.now).replace(tzinfo=KST) if a.now else datetime.now(KST)
    if a.offline:
        d = Path(a.offline)
        rd = lambda n: json.loads((d / n).read_text(encoding='utf-8'))  # noqa: E731
        raw = {'dxy_daily': rd('dxy-daily.json'), 'dxy_now': rd('dxy-now.json'), 'kr3y': rd('kr3y.json'),
               'kr10y': rd('kr10y.json'), 'std': rd('std.json'), 'us10y': rd('us10y-naver.json')}
    else:
        raw = fetch_raw(now)
    data = build(raw, now)
    out = Path(a.out)
    try:
        old = json.loads(out.read_text(encoding='utf-8'))
        if {k: v for k, v in old.items() if k != 'generated_at'} == {k: v for k, v in data.items() if k != 'generated_at'}:
            print('unchanged')
            return
    except Exception:  # noqa: BLE001
        pass
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(data, ensure_ascii=False, separators=(',', ':')) + '\n', encoding='utf-8')
    x, k3, k10, s, b = data['dxy'], data['kr3y'], data['kr10y'], data['spread10y'], data['bok']
    print(f'DXY {x["value"]} ({x["change_pct"]}%, 5일 {x["chg5_pct"]}%, 20일 {x["chg20_pct"]}%) @ {x["at_kst"]} KST')
    print(f'韓3년 {k3["value"]}% {k3["date"]} · 1일 {k3["bp1"]} · 5일 {k3["bp5"]} · 20일 {k3["bp20"]}bp')
    print(f'韓10년 {k10["value"]}% {k10["date"]} · 1일 {k10["bp1"]} · 5일 {k10["bp5"]} · 20일 {k10["bp20"]}bp')
    if s:
        print(f'한미 10년 {s["bp"]}bp (美 {s["us_date"]} {s["us10y"]} - 韓 {s["date"]} {s["kr10y"]}) · 20일 {s.get("bp20_change")}bp')
    if b:
        print(f'기준금리 {b["rate"]}% ({b["date"]}, {b["change"]})')


if __name__ == '__main__':
    try:
        main()
    except RuntimeError as exc:
        print('::error::' + str(exc))
        sys.exit(1)
