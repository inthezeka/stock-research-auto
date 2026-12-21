#!/usr/bin/env python3
"""美10년 급등 필터 -> data/us10y-filter.json (MY Stock Room "US 10Y" 카드, 루틴 보고).

Rule (알상무 백테스트와 같은 정의, 연구 참고):
* 한국 거래일 d의 美10년 값 = d 이전 날짜의 가장 최근 美 종가 (예: 12/21(월) -> 12/18(금) 종가).
* n일 변화 = d 값 - (n 한국 거래일 전 날짜에 같은 방식으로 잡은 값), bp = x100. 1일 / 5일 / 20일.
* 판정은 한국 종가 시점, 체결은 다음 거래일 시가.
  20일 +30bp 이상 = 금리 급등, 코스피200 비중 축소(현금) / 미만 = 보유. +20bp 이상은 "주의".
* d 값은 d 아침(뉴욕 종가 직후)에 이미 정해지므로, 아직 판정되지 않은 다음 거래일 값을 preview로 함께 쓴다.

Source: Naver 증권 Reuters US10YT=RR 일별 종가(뉴욕 17:05 무렵). 백테스트 원자료인 TradingView TVC:US10Y
종가와 1~4bp 다를 수 있어 카드에 출처를 적는다. KRX 거래일 = Naver fchart KOSPI 일봉 날짜(오늘은 15:30 마감 뒤에만).
The browser cannot call Naver (CORS), so the page and the routine read the JSON from Pages or raw.githubusercontent.
Offline test: python update_us10y_filter.py --us us.json --kr kospi.xml --now 2026-12-21T22:00 --out x.json
"""
import argparse
import bisect
import json
import re
import sys
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'data' / 'us10y-filter.json'
KST = timezone(timedelta(hours=9))
UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
      '(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36')
US_URL = 'https://stock.naver.com/api/securityService/marketindex/bond/US10YT%3DRR/prices?page={page}&pageSize=60'
KR_URL = 'https://fchart.stock.naver.com/sise.nhn?symbol=KOSPI&timeframe=day&count=320&requestType=0'
WARN_BP, CASH_BP, LOOKBACK = 20.0, 30.0, 20
KEEP = 260  # KRX sessions written (about one year)
SOURCE = 'Naver 증권 · Reuters US10YT=RR 일별 종가(뉴욕 17:05 무렵)'
SOURCE_NOTE = ('백테스트 원자료(TradingView TVC:US10Y 종가)와 값이 1~4bp 다를 수 있음 '
               '(예: 12/18 美 종가 Naver 4.979% vs TVC 4.985%, 11/20 4.912% vs 4.95%)')


def get(url, referer, enc='utf-8'):
    last = None
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, headers={'User-Agent': UA, 'Referer': referer,
                                                       'Accept': 'application/json, text/plain, */*'})
            with urllib.request.urlopen(req, timeout=20) as r:
                return r.read().decode(enc, 'replace')
        except Exception as exc:  # noqa: BLE001
            last = f'{type(exc).__name__}: {exc}'[:200]
        time.sleep(2 * (attempt + 1))
    raise RuntimeError(f'{url[:90]} -> {last}')


def parse_us(rows, now):
    out = {}
    for x in rows:
        stamp = str(x.get('localTradedAt') or '')
        try:
            ts = datetime.fromisoformat(stamp)
            v = float(x['closePrice'])
        except (KeyError, TypeError, ValueError):
            continue
        if ts > now or not 0 < v < 20:  # a quote stamped in the future is not a close yet
            continue
        out[stamp[:10]] = round(v, 4)
    return out


def us_closes(now):
    rows = []
    for page in range(1, 7):  # 60 rows a page (API maximum), about 17 months
        got = json.loads(get(US_URL.format(page=page), 'https://stock.naver.com/marketindex/bond/US10YT=RR'))
        if not isinstance(got, list) or not got:
            break
        rows += got
        if len(got) < 60:
            break
    return parse_us(rows, now)


def parse_kr(text, now):
    today = now.astimezone(KST).strftime('%Y%m%d')
    after_close = (now.astimezone(KST).hour, now.astimezone(KST).minute) >= (15, 31)
    days = sorted({d for d in re.findall(r'<item data="(\d{8})\|', text) if d < today or (d == today and after_close)})
    return [f'{d[:4]}-{d[4:6]}-{d[6:]}' for d in days]


def state(bp):
    if bp is None:
        return None
    return 'cash' if bp >= CASH_BP else 'warn' if bp >= WARN_BP else 'hold'


def bp(a, b):
    return None if a is None or b is None else round((a - b) * 100, 2)


def build(us, days, now):
    if len(us) < 120:
        raise RuntimeError(f'US closes too few: {len(us)}')
    if len(days) < LOOKBACK + 30:
        raise RuntimeError(f'KRX sessions too few: {len(days)}')
    us_dates = sorted(us)

    def before(d):
        i = bisect.bisect_left(us_dates, d) - 1
        return (us_dates[i], us[us_dates[i]]) if i >= 0 else (None, None)

    rows = []
    for d in days:
        ud, v = before(d)
        rows.append({'date': d, 'us_date': ud, 'value': v})
    for i, r in enumerate(rows):
        for k in (1, 5, LOOKBACK):
            r[f'bp{k}'] = bp(r['value'], rows[i - k]['value']) if i >= k else None
        r['base_date'] = rows[i - LOOKBACK]['date'] if i >= LOOKBACK else None
        r['state'] = state(r[f'bp{LOOKBACK}'])
    for i, r in enumerate(rows):
        prev = rows[i - 1]['state'] if i else None
        r['event'] = ('on' if r['state'] == 'cash' and prev != 'cash' and prev is not None else
                      'off' if prev == 'cash' and r['state'] not in ('cash', None) else None)
    n = len(rows)
    last = rows[-1]
    streak = 0
    for r in reversed(rows):
        if r['state'] != 'cash':
            break
        streak += 1
    base = rows[n - 1 - LOOKBACK]
    latest = {
        'date': last['date'], 'us_date': last['us_date'], 'value': last['value'],
        'bp1': last['bp1'], 'bp5': last['bp5'], 'bp20': last['bp20'],
        'base_date': base['date'], 'base_us_date': base['us_date'], 'base_value': base['value'],
        'state': last['state'], 'prev_state': rows[-2]['state'], 'event': last['event'],
        'cash_streak': streak, 'room_bp': round(CASH_BP - last['bp20'], 2),
    }
    preview = None
    newest = us_dates[-1]
    if newest > (last['us_date'] or ''):
        v = us[newest]
        pb = rows[n - LOOKBACK]
        b20 = bp(v, pb['value'])
        st = state(b20)
        preview = {
            'note': '다음 한국 거래일 판정 예정값(美 종가가 이미 나와 값이 정해짐, 장 마감 때 확정)',
            'us_date': newest, 'value': v, 'bp1': bp(v, last['value']), 'bp5': bp(v, rows[n - 5]['value']),
            'bp20': b20, 'base_date': pb['date'], 'base_us_date': pb['us_date'], 'base_value': pb['value'],
            'state': st, 'room_bp': round(CASH_BP - b20, 2),
            'event': 'on' if st == 'cash' and last['state'] != 'cash' else 'off' if last['state'] == 'cash' and st != 'cash' else None,
        }
    keep = rows[-KEEP:]
    episodes, cur = [], None
    for r in keep:
        if r['state'] == 'cash':
            if cur is None:
                cur = {'start': r['date'], 'end': r['date'], 'days': 0, 'max_bp': r['bp20']}
                episodes.append(cur)
            cur['end'], cur['days'] = r['date'], cur['days'] + 1
            cur['max_bp'] = max(cur['max_bp'], r['bp20'])
        else:
            cur = None
    return {
        'generated_at': now.astimezone(KST).isoformat(timespec='minutes'),
        'as_of': last['date'],
        'source': SOURCE,
        'source_note': SOURCE_NOTE,
        'rule': {
            'lookback': LOOKBACK, 'warn_bp': WARN_BP, 'cash_bp': CASH_BP,
            'value': '한국 거래일 d의 값 = d 이전 날짜의 가장 최근 美 10년물 종가',
            'change': '20일 변화 = d 값 - 20 한국 거래일 전 날짜의 같은 방식 값 (bp)',
            'action': '판정 한국 종가, 체결 다음 거래일 시가. +30bp 이상 코스피200 비중 축소(현금), 미만 보유',
            'status': '연구 참고 · 매매 규칙 채택은 사용자 승인 전',
        },
        'latest': latest,
        'preview': preview,
        'episodes': episodes,
        'fields': ['date', 'us_date', 'us10y', 'bp1', 'bp5', 'bp20'],
        'rows': [[r['date'], r['us_date'], r['value'], r['bp1'], r['bp5'], r['bp20']] for r in keep],
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--us')
    ap.add_argument('--kr')
    ap.add_argument('--now')
    ap.add_argument('--out', default=str(OUT))
    a = ap.parse_args()
    now = datetime.fromisoformat(a.now).replace(tzinfo=KST) if a.now else datetime.now(KST)
    us = parse_us(json.loads(Path(a.us).read_text(encoding='utf-8')), now) if a.us else us_closes(now)
    text = Path(a.kr).read_bytes().decode('euc-kr', 'replace') if a.kr else get(KR_URL, 'https://finance.naver.com/', 'euc-kr')
    data = build(us, parse_kr(text, now), now)
    out = Path(a.out)
    try:
        old = json.loads(out.read_text(encoding='utf-8'))
        if {k: v for k, v in old.items() if k != 'generated_at'} == {k: v for k, v in data.items() if k != 'generated_at'}:
            print(f'unchanged · as_of {data["as_of"]}')
            return
    except Exception:  # noqa: BLE001
        pass
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(data, ensure_ascii=False, separators=(',', ':')) + '\n', encoding='utf-8')
    L, P = data['latest'], data['preview']
    print(f'as_of {L["date"]} (美 {L["us_date"]} {L["value"]}%) · 1일 {L["bp1"]} · 5일 {L["bp5"]} · 20일 {L["bp20"]}bp '
          f'(기준 {L["base_date"]} → 美 {L["base_us_date"]} {L["base_value"]}%) · {L["state"]} · event {L["event"]}')
    if P:
        print(f'preview 美 {P["us_date"]} {P["value"]}% · 20일 {P["bp20"]}bp · {P["state"]} · event {P["event"]}')
    print('episodes ' + ' '.join(f'{e["start"]}~{e["end"]}({e["max_bp"]})' for e in data['episodes']))


if __name__ == '__main__':
    try:
        main()
    except RuntimeError as exc:
        print('::error::' + str(exc))
        sys.exit(1)
