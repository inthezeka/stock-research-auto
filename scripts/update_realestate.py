#!/usr/bin/env python3
"""Real-estate leading indicators -> data/realestate.json (realestate.html, "부동산정보").

All sources are keyless, so the workflow needs no secrets:

* KB부동산 데이터허브 API (data-api.kbland.kr, api.kbland.kr)
  weekly apartment sale / jeonse change (%), sale index, 매수우위지수, 매매거래지수, 전세수급지수
  (weekly, 25 regions + Seoul's 25 districts), 매매가격전망지수, 선도아파트50, 전세가율 (monthly),
  apartment move-in and pre-sale volumes (monthly, incl. future schedule).
* Bank of Korea ECOS OpenAPI with the public "sample" key (max 10 rows per call, so calls are paged)
  주택담보대출 금리, 기준금리, 주택가격전망CSI, 가계대출 잔액, 미분양, 주택 인허가, 아파트 실거래가격지수.
* Seoul Open Data 부동산 실거래가 (tbLnOpendataRtmsV, "sample" key): list_total_count per
  contract day = number of Seoul apartment sale contracts reported so far for that day.
  Reports are due within 30 days, so the last 30 days are still filling up and are re-read every run.
* Google News RSS: recent headlines for policy / auction / subscription / market.

Every source is independent. When one fails, its previous block is kept and marked stale
(`sources[*].ok = false`), so a partial outage never blanks the page.
Signals at the end are simple, transparent rules for reference only (not a forecast model).

Offline test: RE_CACHE_DIR=<dir> reads <dir>/<name>.txt instead of the network.
"""
import json
import os
import re
import ssl
import sys
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'data' / 'realestate.json'
KST = timezone(timedelta(hours=9))
UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
      '(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36')
CACHE_DIR = os.environ.get('RE_CACHE_DIR')
TODAY = (datetime.strptime(os.environ['RE_TODAY'], '%Y-%m-%d').date()
         if os.environ.get('RE_TODAY') else datetime.now(KST).date())

KBB = 'https://data-api.kbland.kr/bfmstat/weekMnthlyHuseTrnd/'
KBL = 'https://api.kbland.kr/land-extra/lots/v1/api/'
ECOS = 'https://ecos.bok.or.kr/api/StatisticSearch/sample/json/kr/{s}/{e}/{code}/M/{start}/{end}/{item}'
SEOUL = 'http://openapi.seoul.go.kr:8088/sample/json/tbLnOpendataRtmsV/1/1/'
GNEWS = 'https://news.google.com/rss/search?hl=ko&gl=KR&ceid=KR:ko&q='

WEEKS = 156          # weekly history kept for charts (3 years)
GU_WEEKS = 12        # Seoul district table
MONTHS = 36          # monthly history kept
TRADE_START = date(2024, 1, 1)
TRADE_REFRESH = 45   # days re-read every run (30-day reporting window + margin)

# KB region names kept for the weekly charts (names exactly as KB publishes them).
REGIONS = ['전국', '서울', '강남11개구', '강북14개구', '수도권', '경기', '인천', '5개광역시', '기타지방',
           '부산', '대구', '광주', '대전', '울산', '세종']

ECOS_SERIES = [
    # key, stat code, item path, name, unit
    ('mortgage_rate', '121Y006', 'BECBLA0302', '예금은행 주택담보대출 금리(신규취급액)', '%'),
    ('base_rate', '722Y001', '0101000', '한국은행 기준금리', '%'),
    ('house_csi', '511Y002', 'FMFB/99988', '주택가격전망CSI(소비자동향조사)', 'pt'),
    ('hh_loan', '151Y005', '1110000', '예금취급기관 가계대출 잔액', '십억원'),
    ('hh_house_loan', '151Y005', '11100A0', '예금취급기관 주택관련대출 잔액', '십억원'),
    ('unsold_all', '901Y074', 'I410A', '미분양주택 전국', '호'),
    ('unsold_metro', '901Y074', 'I410R', '미분양주택 수도권', '호'),
    ('unsold_seoul', '901Y074', 'I410B', '미분양주택 서울', '호'),
    ('permit_all', '901Y105', 'ALL', '주택건설 인허가 전국(연초 누계)', '호'),
    ('permit_seoul', '901Y105', 'SEO', '주택건설 인허가 서울(연초 누계)', '호'),
    ('rtms_idx_all', '901Y089', '100', '아파트 매매 실거래가격지수 전국(부동산원)', 'pt'),
    ('rtms_idx_seoul', '901Y089', '200', '아파트 매매 실거래가격지수 서울(부동산원)', 'pt'),
]

NEWS = [
    ('policy', '정책·대출', '부동산 대책 OR 대출규제 OR 토지거래허가 when:7d'),
    ('market', '거래·매물', '아파트 매매 거래량 OR 매물 OR 신고가 when:7d'),
    ('auction', '경매', '아파트 낙찰가율 OR 경매 응찰자 when:14d'),
    ('subscription', '청약·분양', '청약 경쟁률 OR 미계약 OR 미분양 when:7d'),
]


# ----------------------------------------------------------------------------- fetch
def get_text(name, url, params=None, timeout=30):
    if params:
        url = url + '?' + urllib.parse.urlencode(params)
    if CACHE_DIR:
        p = Path(CACHE_DIR) / f'{name}.txt'
        if p.exists():
            return p.read_text('utf-8')
        raise RuntimeError(f'no cached response: {name}')
    last = None
    for attempt in range(3):
        ctx = None if attempt < 2 else ssl._create_unverified_context()  # noqa: SLF001 (KB chain fallback)
        try:
            req = urllib.request.Request(url, headers={'User-Agent': UA, 'Accept': '*/*',
                                                       'Accept-Language': 'ko-KR,ko;q=0.9'})
            with urllib.request.urlopen(req, timeout=timeout, context=ctx) as r:
                return r.read().decode('utf-8', 'replace')
        except Exception as exc:  # noqa: BLE001
            last = f'{type(exc).__name__}: {exc}'[:180]
        time.sleep(2 * (attempt + 1))
    raise RuntimeError(f'{name} unavailable ({last})')


def kb(name, url, params):
    j = json.loads(get_text(name, url, params))
    code = str((j.get('dataHeader') or {}).get('resultCode'))
    if code != '10000':
        raise RuntimeError(f'{name}: KB resultCode {code}')
    return j['dataBody']['data']


def rnd(v, n=3):
    try:
        return None if v is None else round(float(v), n)
    except (TypeError, ValueError):
        return None


def ymd(s):
    s = str(s)
    return f'{s[:4]}-{s[4:6]}-{s[6:8]}' if len(s) == 8 else f'{s[:4]}-{s[4:6]}'


# ----------------------------------------------------------------------------- KB
def kb_list_series(data, names=None, ndig=3):
    """Series whose dataList is a list of numbers aligned to 날짜리스트 (first n values)."""
    dates = [ymd(d) for d in data['날짜리스트']]
    out = {}
    for row in data['데이터리스트']:
        nm = row.get('지역명')
        if names and nm not in names:
            continue
        vals = row.get('dataList') or []
        out[nm] = dict(zip(dates, [rnd(v, ndig) for v in vals[:len(dates)]]))
    return out, dates


def kb_dict_series(data, field, names=None):
    """maktTrnd: dataList items carry their own 기준날짜."""
    out = {}
    for row in data['데이터리스트']:
        nm = row.get('지역명')
        if names and nm not in names:
            continue
        s = {}
        for it in row.get('dataList') or []:
            if isinstance(it, dict) and it.get('기준날짜') and it.get(field) is not None:
                s[ymd(it['기준날짜'])] = rnd(it[field], 2)
        out[nm] = s
    return out


def percentile(series, value):
    vals = [v for v in series.values() if v is not None]
    if not vals or value is None:
        return None
    return round(100 * sum(1 for v in vals if v <= value) / len(vals))


def align(series_by_region, dates):
    return {nm: [s.get(d) for d in dates] for nm, s in series_by_region.items()}


def collect_kb():
    w = {'월간주간구분코드': '02', '매물종별구분': '01'}
    sale, _ = kb_list_series(kb('kb_chg_sale', KBB + 'prcIndxInxrdcRt', {**w, '매매전세코드': '01'}), REGIONS)
    jeon, _ = kb_list_series(kb('kb_chg_jeonse', KBB + 'prcIndxInxrdcRt', {**w, '매매전세코드': '02'}), REGIONS)
    idx_d = kb('kb_idx_sale', KBB + 'priceIndex', {**w, '매매전세코드': '01'})
    idx, _ = kb_list_series(idx_d, REGIONS)
    m1 = kb('kb_mkt_01', KBB + 'maktTrnd', {'메뉴코드': '01', '월간주간구분코드': '02'})
    m2 = kb('kb_mkt_02', KBB + 'maktTrnd', {'메뉴코드': '02', '월간주간구분코드': '02'})
    m3 = kb('kb_mkt_03', KBB + 'maktTrnd', {'메뉴코드': '03', '월간주간구분코드': '02'})
    buyer_all = kb_dict_series(m1, '매수우위지수', REGIONS)
    trade_all = kb_dict_series(m2, '매매거래지수', REGIONS)
    jsup_all = kb_dict_series(m3, '전세수급지수', REGIONS)

    dates = sorted(set(sale['서울']) | set(buyer_all['서울']))[-WEEKS:]
    weekly = {
        'as_of': dates[-1], 'kb_updated': ymd(idx_d.get('업데이트일자', '')),
        'dates': dates,
        'sale_chg': align(sale, dates), 'jeonse_chg': align(jeon, dates),
        'sale_idx': align(idx, dates),
        'buyer': align(buyer_all, dates), 'trade': align(trade_all, dates), 'jsupply': align(jsup_all, dates),
        # where the latest reading sits in the full history since 2003 (0 = lowest, 100 = highest)
        'pct_since': min(buyer_all['서울']) if buyer_all.get('서울') else None,
        'pct': {k: {nm: percentile(s, s.get(dates[-1])) for nm, s in src.items()}
                for k, src in (('buyer', buyer_all), ('trade', trade_all), ('jsupply', jsup_all))},
    }

    # Seoul districts (지역코드 11 -> 서울 + 25 gu)
    gs, _ = kb_list_series(kb('kb_chg_sale_seoul', KBB + 'prcIndxInxrdcRt',
                              {**w, '매매전세코드': '01', '지역코드': '11'}))
    gj, _ = kb_list_series(kb('kb_chg_jeonse_seoul', KBB + 'prcIndxInxrdcRt',
                              {**w, '매매전세코드': '02', '지역코드': '11'}))
    gdates = sorted(gs.get('서울', {}))[-52:]
    gu = {'dates': gdates[-GU_WEEKS:], 'sale_chg': {}, 'jeonse_chg': {}, 'sale_cum': {}, 'jeonse_cum': {}}
    for src, key, cum in ((gs, 'sale_chg', 'sale_cum'), (gj, 'jeonse_chg', 'jeonse_cum')):
        for nm, s in src.items():
            seq = [s.get(d) for d in gdates]
            gu[key][nm] = seq[-GU_WEEKS:]
            c = {}
            for n in (4, 12, 52):
                part = [v for v in seq[-n:] if v is not None]
                prod = 1.0
                for v in part:
                    prod *= 1 + v / 100
                c[f'{n}w'] = round((prod - 1) * 100, 2) if part else None
            gu[cum][nm] = c

    # monthly
    m5 = kb('kb_mkt_05', KBB + 'maktTrnd', {'메뉴코드': '05', '월간주간구분코드': '01'})
    outlook = kb_dict_series(m5, '매매상승하락전망지수', REGIONS)
    om = sorted(outlook.get('서울', {}))[-MONTHS:]
    l5 = kb('kb_lead50', KBB + 'leadApt50Indx', {})
    ld = [ymd(d) for d in l5['날짜리스트']][-MONTHS:]
    n = len(ld)
    jr_raw, _ = kb_list_series(kb('kb_jratio', KBB + 'dealCntstTnantRato', {'매물종별구분': '01'}), REGIONS, 2)
    jm = sorted(jr_raw.get('서울', {}))[-MONTHS:]
    monthly = {
        'outlook': {'dates': om, 'values': align(outlook, om)},
        'lead50': {'dates': ld,
                   'index': [rnd(v, 2) for v in l5['선도50지수리스트'][-n:]],
                   'mom': [rnd(v, 2) for v in l5['전월대비증감률리스트'][-n:]],
                   'yoy': [rnd(v, 2) for v in l5['전년동월대비증감률리스트'][-n:]]},
        'jeonse_ratio': {'dates': jm, 'values': align(jr_raw, jm)},
    }

    # supply: move-in (입주) incl. the published future schedule, pre-sale (분양)
    def chart(name, ep, params):
        d = kb(name, KBL + ep, params)
        rows = []
        for it in d.get('차트데이터') or []:
            m = str(it.get('일정', ''))
            if len(m) != 6 or m < '202301':
                continue
            rows.append({'m': ymd(m),
                         'metro': (it.get('수도권') or {}).get('세대수'),
                         'nonmetro': (it.get('비수도권') or {}).get('세대수'),
                         'total': (it.get('합계') or {}).get('세대수')})
        return rows
    supply = {
        'movin_all': chart('kb_movin_all', 'aptMovinCnt', {'기간구분': '0', '법정동코드': '0000000000'}),
        'movin_seoul': chart('kb_movin_seoul', 'aptMovinCnt', {'기간구분': '0', '법정동코드': '1100000000'}),
        'presale_all': chart('kb_selot_all', 'aptSelotCnt',
                             {'기간구분': '0', '상세비중구분': '0', '법정동코드': '0000000000'}),
    }
    return {'weekly': weekly, 'seoul_gu': gu, 'monthly': monthly, 'supply': supply}


# ----------------------------------------------------------------------------- ECOS
def ecos_series(code, item, start, end):
    rows, s = [], 1
    while s < 400:
        name = f'ecos_{code}_{item.replace("/", "_")}_{s}'
        txt = get_text(name, ECOS.format(s=s, e=s + 9, code=code, start=start, end=end, item=item))
        j = json.loads(txt)
        o = j.get('StatisticSearch')
        if not o:
            msg = (j.get('RESULT') or {}).get('MESSAGE', txt[:120])
            if rows:
                break
            raise RuntimeError(f'ECOS {code}/{item}: {msg}')
        rows += o.get('row') or []
        if s + 9 >= int(o.get('list_total_count') or 0):
            break
        s += 10
        if not CACHE_DIR:
            time.sleep(0.15)
    out = {}
    for r in rows:
        t = str(r.get('TIME', ''))
        try:
            out[ymd(t)] = float(r.get('DATA_VALUE'))
        except (TypeError, ValueError):
            pass
    return out


def collect_ecos():
    start = f'{TODAY.year - 3}{TODAY.month:02d}'
    end = f'{TODAY.year}{TODAY.month:02d}'
    out, errors = {}, []
    for key, code, item, name, unit in ECOS_SERIES:
        try:
            s = ecos_series(code, item, start, end)
            ds = sorted(s)[-MONTHS:]
            out[key] = {'name': name, 'unit': unit, 'stat': f'{code}/{item}',
                        'dates': ds, 'values': [s[d] for d in ds]}
        except Exception as exc:  # noqa: BLE001
            errors.append(f'{key}: {exc}'[:160])
    if not out:
        raise RuntimeError('all ECOS series failed: ' + '; '.join(errors)[:160])
    # permits are published as year-to-date totals -> monthly flow
    for key in ('permit_all', 'permit_seoul'):
        if key in out:
            ds, vs = out[key]['dates'], out[key]['values']
            flow = []
            for i, d in enumerate(ds):
                if d.endswith('-01') or i == 0 or ds[i - 1][:4] != d[:4]:
                    flow.append(vs[i] if d.endswith('-01') else None)
                else:
                    flow.append(vs[i] - vs[i - 1])
            out[key]['monthly'] = flow
    for key in ('hh_loan', 'hh_house_loan'):
        if key in out:
            vs = out[key]['values']
            out[key]['mom'] = [None] + [round(vs[i] - vs[i - 1], 1) for i in range(1, len(vs))]
    return out, errors


# ----------------------------------------------------------------------------- Seoul trades
def seoul_count(day):
    params = [' '] * 9 + [day, '아파트']
    url = SEOUL + '/'.join(urllib.parse.quote(p) for p in params)
    j = json.loads(get_text(f'seoul_{day}', url, timeout=20))
    o = j.get('tbLnOpendataRtmsV')
    if o:
        return int(o.get('list_total_count') or 0)
    code = (j.get('RESULT') or {}).get('CODE', '')
    if code == 'INFO-200':  # no data for that day
        return 0
    raise RuntimeError(f'Seoul API {code}: {(j.get("RESULT") or {}).get("MESSAGE", "")[:80]}')


def collect_trades(prev):
    daily = dict((prev or {}).get('daily') or {})
    want = []
    d = TRADE_START
    while d <= TODAY:
        k = d.strftime('%Y%m%d')
        if k not in daily or (TODAY - d).days <= TRADE_REFRESH:
            want.append(k)
        d += timedelta(days=1)
    fails = 0
    for k in want:
        try:
            daily[k] = seoul_count(k)
        except Exception:  # noqa: BLE001
            fails += 1
            if fails >= 8:
                raise
        if not CACHE_DIR:
            time.sleep(0.05)
    daily = dict(sorted(daily.items()))
    monthly = {}
    for k, n in daily.items():
        monthly[f'{k[:4]}-{k[4:6]}'] = monthly.get(f'{k[:4]}-{k[4:6]}', 0) + n

    def window(a, b):  # days ago, inclusive a > b
        tot = 0
        for i in range(b, a + 1):
            tot += daily.get((TODAY - timedelta(days=i)).strftime('%Y%m%d'), 0)
        return tot
    # month is final once the 30-day reporting window after its last day has passed
    final = {}
    for m in monthly:
        y, mo = int(m[:4]), int(m[5:])
        last = (date(y + (mo == 12), mo % 12 + 1, 1) - timedelta(days=1))
        final[m] = (TODAY - last).days > 30
    return {
        'daily': daily, 'monthly': monthly, 'final': final,
        # complete 30-day window ending 31 days ago vs the three windows before it
        'roll': {'recent': window(60, 31), 'prev3_avg': round((window(150, 61)) / 3),
                 'recent_range': [(TODAY - timedelta(days=60)).isoformat(),
                                  (TODAY - timedelta(days=31)).isoformat()]},
        'requests': len(want), 'failures': fails,
    }


# ----------------------------------------------------------------------------- news
def collect_news():
    out = {}
    for key, label, q in NEWS:
        txt = get_text(f'news_{key}', GNEWS + urllib.parse.quote(q))
        root = ET.fromstring(txt)
        items, seen = [], set()
        for it in root.iter('item'):
            title = (it.findtext('title') or '').strip()
            src = (it.findtext('source') or '').strip()
            if src and title.endswith(' - ' + src):
                title = title[: -len(src) - 3].strip()
            norm = re.sub(r'\W+', '', title)[:40]
            if not title or norm in seen:
                continue
            seen.add(norm)
            try:
                pub = parsedate_to_datetime(it.findtext('pubDate')).astimezone(KST)
            except Exception:  # noqa: BLE001
                pub = None
            items.append({'title': title, 'source': src, 'link': (it.findtext('link') or '').strip(),
                          'at': pub.strftime('%Y-%m-%d %H:%M') if pub else ''})
        items.sort(key=lambda x: x['at'], reverse=True)
        out[key] = {'label': label, 'query': q, 'items': items[:7]}
    return out


# ----------------------------------------------------------------------------- signals
def last_n(vals, n=1):
    v = [x for x in vals if x is not None]
    return v[-n:] if len(v) >= n else None


def build_signals(data):
    sig = []

    def add(group, key, label, value, change, s, rule, as_of, src):
        sig.append({'group': group, 'key': key, 'label': label, 'value': value, 'change': change,
                    'signal': s, 'rule': rule, 'as_of': as_of, 'source': src})

    def pm(x, d=2, unit=''):
        return '—' if x is None else f'{x:+.{d}f}{unit}'

    kbd = data.get('kb') or {}
    wk = kbd.get('weekly') or {}
    ec = data.get('ecos') or {}
    tr = data.get('seoul_trades') or {}

    # 1 거래량 (서울 아파트, 신고기한 지난 30일 vs 직전 90일 월평균)
    roll = tr.get('roll') or {}
    if roll.get('prev3_avg'):
        r = roll['recent'] / roll['prev3_avg']
        s = 1 if r >= 1.15 else -1 if r <= 0.85 else 0
        add('선행', 'trades', '서울 아파트 매매 거래량', f"{roll['recent']:,}건/30일",
            f'직전 3개월 평균 대비 {(r - 1) * 100:+.0f}%', s,
            '신고기한이 지난 최근 30일 거래량이 직전 90일 월평균보다 15% 이상 많으면 상승, 15% 이상 적으면 하락 신호',
            roll['recent_range'][1], '서울 열린데이터광장 실거래')

    def wk_rule(key, field, label, thr, rule, src='KB 주간'):
        vals = (wk.get(field) or {}).get('서울') or []
        v = last_n(vals, 5)
        if not v:
            return
        ch = v[-1] - v[0]
        s = 1 if ch >= thr else -1 if ch <= -thr else 0
        pc = ((wk.get('pct') or {}).get(field) or {}).get('서울')
        add('선행' if field != 'jsupply' else '동행', key, label, f'{v[-1]:.1f}' + (f' (2003년 이후 백분위 {pc})' if pc is not None else ''),
            f'4주 {pm(ch, 1)}', s, rule, wk.get('as_of'), src)
    wk_rule('buyer', 'buyer', '서울 매수우위지수', 3,
            '4주 전보다 3pt 이상 오르면 상승, 3pt 이상 내리면 하락 신호 (100 초과 = 매수자 우위)')
    wk_rule('trade', 'trade', '서울 매매거래지수', 2,
            '4주 전보다 2pt 이상 오르면 상승, 2pt 이상 내리면 하락 신호 (거래 활발 응답 비중)')

    def ecos_rule(group, key, label, sk, months, thr, invert, rule, d=2, unit=''):
        e = ec.get(sk)
        if not e or len(e['values']) <= months:
            return
        v, p = e['values'][-1], e['values'][-1 - months]
        ch = v - p
        s = 1 if ch >= thr - 1e-9 else -1 if ch <= -thr + 1e-9 else 0
        if invert:
            s = -s
        cu = '%p' if unit == '%' else unit
        add(group, key, label, f'{v:,.{d}f}{unit}', f'{months}개월 {pm(ch, d, cu)}', s, rule,
            e['dates'][-1], 'ECOS ' + e['stat'])
    ecos_rule('선행', 'csi', '주택가격전망CSI', 'house_csi', 3, 5, False,
              '3개월 전보다 5pt 이상 오르면 상승, 5pt 이상 내리면 하락 신호 (100 초과 = 상승 전망 우세)', 0)
    ecos_rule('선행', 'mrate', '주택담보대출 금리', 'mortgage_rate', 3, 0.10, True,
              '3개월 전보다 0.10%p 이상 내리면 상승(매수 여력↑), 0.10%p 이상 오르면 하락 신호', 2, '%')
    ecos_rule('선행', 'brate', '한국은행 기준금리', 'base_rate', 6, 0.25, True,
              '6개월 전보다 인하됐으면 상승, 인상됐으면 하락 신호', 2, '%')

    hl = ec.get('hh_house_loan')
    if hl and hl.get('mom') and len([x for x in hl['mom'] if x is not None]) >= 6:
        mom = [x for x in hl['mom'] if x is not None]
        rec, prv = sum(mom[-3:]) / 3, sum(mom[-6:-3]) / 3
        tol = max(abs(prv) * 0.1, 300)
        s = 1 if rec - prv > tol else -1 if rec - prv < -tol else 0
        add('선행', 'loan', '주택관련 가계대출 증가액', f'월 {mom[-1] / 1000:+.1f}조',
            f'최근 3개월 평균 {rec / 1000:+.1f}조 (직전 3개월 {prv / 1000:+.1f}조)', s,
            '최근 3개월 월평균 증가액이 직전 3개월보다 의미 있게(10% 또는 0.3조 이상) 늘면 상승, 줄면 하락 신호',
            hl['dates'][-1], 'ECOS ' + hl['stat'])

    l5 = (kbd.get('monthly') or {}).get('lead50') or {}
    if l5.get('mom'):
        v = l5['mom'][-1]
        s = 1 if v >= 0.2 else -1 if v <= -0.2 else 0
        add('선행', 'lead50', 'KB 선도아파트50 지수', f"{l5['index'][-1]:.1f}", f'전월비 {pm(v, 2, "%")}', s,
            '전월 대비 +0.2% 이상이면 상승, -0.2% 이하이면 하락 신호 (대장 단지가 시장보다 먼저 움직임)',
            l5['dates'][-1], 'KB 월간')

    sc = (wk.get('sale_chg') or {}).get('서울') or []
    v4 = last_n(sc, 4)
    if v4:
        a = sum(v4) / 4
        s = 1 if a >= 0.02 else -1 if a <= -0.02 else 0
        add('동행', 'price', '서울 아파트 매매가 (KB 주간)', f'최근 주 {pm(v4[-1], 2, "%")}', f'4주 평균 {pm(a, 3, "%")}', s,
            '최근 4주 평균 주간 변동률이 +0.02% 이상이면 상승, -0.02% 이하이면 하락 신호', wk.get('as_of'), 'KB 주간')
    wk_rule('jsupply', 'jsupply', '서울 전세수급지수', 10,
            '4주 전보다 10pt 이상 오르면 상승(전세 부족 심화 → 매매 전환 압력), 10pt 이상 내리면 하락 신호')

    jr = ((kbd.get('monthly') or {}).get('jeonse_ratio') or {})
    jv = last_n((jr.get('values') or {}).get('서울') or [], 4)
    if jv:
        ch = jv[-1] - jv[0]
        s = 1 if ch >= 0.5 else -1 if ch <= -0.5 else 0
        add('동행', 'jratio', '서울 아파트 전세가율', f'{jv[-1]:.1f}%', f'3개월 {pm(ch, 2, "%p")}', s,
            '3개월 전보다 0.5%p 이상 오르면 상승(갭 축소), 0.5%p 이상 내리면 하락 신호', jr['dates'][-1], 'KB 월간')

    mv = ((kbd.get('supply') or {}).get('movin_seoul')) or []
    if mv:
        cur = TODAY.strftime('%Y-%m')
        past = [r['total'] or 0 for r in mv if r['m'] < cur][-12:]
        fut = [r['total'] or 0 for r in mv if r['m'] >= cur][:12]
        if len(past) == 12 and len(fut) == 12 and sum(past):
            r = sum(fut) / sum(past)
            s = 1 if r <= 0.8 else -1 if r >= 1.2 else 0
            add('구조', 'movein', '서울 아파트 입주물량', f'향후 12개월 {sum(fut):,}세대',
                f'지난 12개월 {sum(past):,}세대 대비 {(r - 1) * 100:+.0f}%', s,
                '향후 12개월 입주 예정이 지난 12개월보다 20% 이상 적으면 상승(공급 부족), 20% 이상 많으면 하락 신호',
                cur, 'KB 입주물량')

    un = ec.get('unsold_metro')
    if un and len(un['values']) > 3:
        v, p = un['values'][-1], un['values'][-4]
        r = (v / p - 1) * 100 if p else 0
        s = 1 if r <= -5 else -1 if r >= 5 else 0
        add('구조', 'unsold', '수도권 미분양', f'{v:,.0f}호', f'3개월 {r:+.1f}%', s,
            '3개월 전보다 5% 이상 줄면 상승, 5% 이상 늘면 하락 신호', un['dates'][-1], 'ECOS ' + un['stat'])

    score = sum(x['signal'] for x in sig)
    up = sum(1 for x in sig if x['signal'] > 0)
    down = sum(1 for x in sig if x['signal'] < 0)
    verdict = ('상승 우위' if score >= 4 else '약한 상승' if score >= 2 else
               '하락 우위' if score <= -4 else '약한 하락' if score <= -2 else '혼조')
    by = {x['key']: x['signal'] for x in sig}
    early = all(by.get(k) == 1 for k in ('trades', 'buyer', 'mrate'))
    return {'items': sig, 'score': score, 'up': up, 'down': down, 'neutral': len(sig) - up - down,
            'verdict': verdict, 'early_up_pattern': early,
            'note': '단순 규칙 집계(참고용). 같은 방향 신호가 많을수록 의미가 커집니다.'}


# ----------------------------------------------------------------------------- main
def main():
    prev = {}
    if OUT.exists():
        try:
            prev = json.loads(OUT.read_text('utf-8'))
        except Exception:  # noqa: BLE001
            prev = {}
    now = datetime.now(KST).strftime('%Y-%m-%d %H:%M')
    data = {'schema': 1, 'checked_at': now}
    sources = dict(prev.get('sources') or {})

    def run(key, fn, label):
        try:
            res = fn()
            sources[key] = {'label': label, 'ok': True, 'checked_at': now, 'ok_at': now, 'error': None}
            return res
        except Exception as exc:  # noqa: BLE001
            old = sources.get(key) or {}
            sources[key] = {'label': label, 'ok': False, 'checked_at': now, 'ok_at': old.get('ok_at'),
                            'error': f'{type(exc).__name__}: {exc}'[:200]}
            print(f'[warn] {key}: {exc}', file=sys.stderr)
            return prev.get(key)

    data['kb'] = run('kb', collect_kb, 'KB부동산 데이터허브')
    ec = run('ecos', collect_ecos, '한국은행 ECOS')
    if isinstance(ec, tuple):
        ec, errs = ec
        if errs:
            sources['ecos']['partial'] = errs
            old = prev.get('ecos') or {}
            for e in errs:  # keep previous values for a failed series
                k = e.split(':', 1)[0]
                if k in old:
                    ec[k] = old[k]
    data['ecos'] = ec
    data['seoul_trades'] = run('seoul_trades', lambda: collect_trades(prev.get('seoul_trades')),
                               '서울 열린데이터광장 실거래')
    data['news'] = run('news', collect_news, 'Google 뉴스 RSS')
    data['sources'] = sources
    data['signals'] = build_signals(data)
    for k in ('kb', 'ecos', 'seoul_trades'):
        if sources.get(k, {}).get('ok'):
            data.setdefault('updated', {})[k] = now
        else:
            data.setdefault('updated', {})[k] = (prev.get('updated') or {}).get(k)

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(data, ensure_ascii=False, separators=(',', ':')), 'utf-8')
    ok = [k for k, v in sources.items() if v.get('ok')]
    bad = [k for k, v in sources.items() if not v.get('ok')]
    sg = data['signals']
    print(f"realestate.json written: ok={ok} failed={bad} signals={sg['up']}↑ {sg['down']}↓ "
          f"score={sg['score']} ({sg['verdict']})")
    if not ok:
        sys.exit(1)


if __name__ == '__main__':
    main()
