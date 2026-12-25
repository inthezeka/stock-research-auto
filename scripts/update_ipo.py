#!/usr/bin/env python3
"""공모주 일정·수요예측 결과·신규상장 결과 -> data/ipo.json (MY Stock Room "공모주" 페이지).

* Source: 38커뮤니케이션 (www.38.co.kr) 공모주 메뉴. EUC-KR pages, parsed as published.
    - 청약일정        ?o=k   (종목명, 공모주일정, 확정공모가, 희망공모가, 청약경쟁률, 주간사)
    - 수요예측 결과   ?o=r1  (예측일, 희망가, 공모가, 공모금액, 기관경쟁률, 의무보유확약, 주간사)
    - 신규상장        ?o=nw  (신규상장일, 현재가, 공모가, 시초가, 첫날종가)
    - 종목 상세       ?o=v&no=N for every IPO that is not listed yet (시장, 업종, 수요예측일, 환불일, 상장일,
                      일반청약 주식수, 청약한도, 증거금률, 비례 경쟁률)
* 균등배정 필요금액용 자료는 DART(dart.fss.or.kr) 공시 원문에서 읽는다 (항목 eq).
    - 청약 전: 증권신고서 "모집 또는 매출절차 등에 관한 사항"의 증권사별 일반청약자 배정물량 · 청약단위 · 증거금률
    - 배정 후: 증권발행실적보고서 "청약 및 배정에 관한 사항"의 청약건수 · 청약단위별 균등배정 주수
    - DART를 읽지 못하면 이전 data/ipo.json의 eq 값을 그대로 이어 쓴다.
* No values are estimated. Missing values stay null.
* The browser cannot read 38.co.kr directly (CORS, EUC-KR), so the page reads this JSON.
Offline test: python update_ipo.py --offline DIR --now 2026-12-24T22:00 --out x.json
  (DIR has k1.html k2.html r1_1.html ... nw1.html ... v<no>.html as raw bytes, dart_*.html as UTF-8;
   files that were needed but missing are listed in DIR/missing.txt)
증권발행실적보고서는 최근 --backfill일(기본 400) 상장 종목 중 아직 읽지 못한 것을 최신순으로 한 번에 --limit개(기본 30)씩만 읽는다.
"""
import argparse
import html
import json
import re
import sys
import time
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'data' / 'ipo.json'
KST = timezone(timedelta(hours=9))
BASES = ['http://www.38.co.kr/html/fund/index.htm', 'https://www.38.co.kr/html/fund/index.htm']
UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
      '(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36')
PAGES = {'k': 2, 'r1': 6, 'nw': 5}
OFFLINE = None
MISSING = []
PAGE_V = {}
DART = 'https://dart.fss.or.kr'
DART_STATE = {'fail': 0, 'last': 0.0, 'calls': 0, 'left': 0}
PARSER = 3  # 실적보고서 파서 버전. 올리면 max를 읽지 못했던 종목만 다시 읽는다


def fetch(query):
    if OFFLINE:
        name = {'o=k&page=': 'k', 'o=r1&page=': 'r1_', 'o=nw&page=': 'nw', 'o=v&no=': 'v'}
        for pre, f in name.items():
            if query.startswith(pre):
                p = OFFLINE / (f + query[len(pre):] + '.html')
                if not p.exists():
                    MISSING.append(p.name)
                return p.read_bytes().decode('cp949', 'replace') if p.exists() else ''
        return ''
    last = None
    for attempt in range(3):
        for base in BASES:
            try:
                req = urllib.request.Request(base + '?' + query, headers={
                    'User-Agent': UA, 'Referer': 'http://www.38.co.kr/html/fund/', 'Accept-Language': 'ko-KR,ko;q=0.9'})
                with urllib.request.urlopen(req, timeout=25) as r:
                    return r.read().decode('cp949', 'replace')
            except Exception as exc:  # noqa: BLE001
                last = f'{base.split(":")[0]} {type(exc).__name__}: {exc}'[:200]
        time.sleep(3 * (attempt + 1))
    raise RuntimeError(f'38.co.kr unavailable: {query} ({last})')


class Table(HTMLParser):
    """Rows of the first <table summary="..."> whose summary matches. Each cell = (text, [hrefs])."""

    def __init__(self, summary):
        super().__init__(convert_charrefs=True)
        self.want, self.depth, self.rows, self.row, self.cell = summary, 0, [], None, None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == 'table':
            if self.depth:
                self.depth += 1
            elif (a.get('summary') or '') == self.want and not self.rows:
                self.depth = 1
            return
        if not self.depth:
            return
        if tag == 'tr':
            self.row = []
        elif tag in ('td', 'th') and self.row is not None:
            self.cell = ['', []]
        elif tag == 'a' and self.cell is not None and a.get('href'):
            self.cell[1].append(html.unescape(a['href']))
        elif tag == 'br' and self.cell is not None:
            self.cell[0] += ' '

    def handle_endtag(self, tag):
        if not self.depth:
            return
        if tag == 'table':
            self.depth -= 1
        elif tag in ('td', 'th') and self.cell is not None and self.row is not None:
            self.row.append((re.sub(r'\s+', ' ', self.cell[0].replace('\xa0', ' ')).strip(), self.cell[1]))
            self.cell = None
        elif tag == 'tr' and self.row is not None:
            if self.row:
                self.rows.append(self.row)
            self.row = None

    def handle_data(self, data):
        if self.depth and self.cell is not None:
            self.cell[0] += data


def table(page, summary):
    t = Table(summary)
    t.feed(page)
    return t.rows


def num(s):
    s = (s or '').replace(',', '').replace('원', '').replace('%', '').strip()
    try:
        return float(s)
    except ValueError:
        return None


def intn(s):
    v = num(s)
    return int(v) if v is not None else None


def ratio(s):
    m = re.search(r'([\d,.]+)\s*(?::\s*1)?', s or '')
    return num(m.group(1)) if m and (s or '').strip() not in ('', '-') else None


def no_of(cells):
    for _, hrefs in cells:
        for h in hrefs:
            m = re.search(r'[?&]no=(\d+)', h)
            if m:
                return int(m.group(1))
    return None


def band(s):
    m = re.search(r'([\d,]+)\s*~\s*([\d,]+)', s or '')
    return (intn(m.group(1)), intn(m.group(2))) if m else (None, None)


def ymd(s, sep='.'):
    m = re.search(r'(20\d\d)[./](\d\d)[./](\d\d)', s or '')
    return f'{m.group(1)}-{m.group(2)}-{m.group(3)}' if m else None


def period(s):
    """'2027.01.13~01.14' -> ('2027-01-13', '2027-01-14'); handles year change."""
    m = re.search(r'(20\d\d)\.(\d\d)\.(\d\d)\s*~\s*(?:(20\d\d)\.)?(\d\d)\.(\d\d)', s or '')
    if not m:
        return None, None
    y, mo, d, y2, mo2, d2 = m.groups()
    y2 = int(y2) if y2 else (int(y) + 1 if int(mo2) < int(mo) else int(y))
    return f'{y}-{mo}-{d}', f'{y2:04d}-{mo2}-{d2}'


def schedule():
    out = {}
    for p in range(1, PAGES['k'] + 1):
        for r in table(fetch(f'o=k&page={p}'), '공모주 청약일정'):
            if len(r) < 6 or r[0][0] in ('종목명', ''):
                continue
            no = no_of(r)
            if not no:
                continue
            s, e = period(r[1][0])
            lo, hi = band(r[3][0])
            out[no] = {'no': no, 'name': r[0][0], 'sub_start': s, 'sub_end': e, 'price': intn(r[2][0]),
                       'band_lo': lo, 'band_hi': hi, 'retail_comp': ratio(r[4][0]), 'underwriters': r[5][0]}
        time.sleep(0 if OFFLINE else 0.8)
    return out


def forecasts():
    out = {}
    for p in range(1, PAGES['r1'] + 1):
        for r in table(fetch(f'o=r1&page={p}'), '수요예측결과'):
            if len(r) < 8 or r[0][0] == '기업명':
                continue
            no = no_of(r)
            if not no:
                continue
            lo, hi = band(r[2][0])
            out[no] = {'no': no, 'name': r[0][0], 'fc_date': ymd(r[1][0]), 'band_lo': lo, 'band_hi': hi,
                       'price': intn(r[3][0]), 'amount_m': intn(r[4][0]), 'inst_comp': ratio(r[5][0]),
                       'lockup': num(r[6][0]) if r[6][0] not in ('', '-') else None, 'underwriters': r[7][0]}
        time.sleep(0 if OFFLINE else 0.8)
    return out


def listings(stop):
    out = {}
    for p in range(1, PAGES['nw'] + 1):
        rows = table(fetch(f'o=nw&page={p}'), '신규상장종목')
        oldest = None
        for r in rows:
            if len(r) < 9 or r[0][0] == '기업명':
                continue
            no = no_of(r)
            if not no:
                continue
            code = None
            for _, hrefs in r:
                for h in hrefs:
                    m = re.search(r'code=([0-9A-Z]{6})', h)
                    if m:
                        code = m.group(1)
            d = ymd(r[1][0])
            oldest = d if d and (oldest is None or d < oldest) else oldest
            out[no] = {'no': no, 'name': r[0][0], 'list_date': d, 'cur': intn(r[2][0]), 'cur_chg': num(r[3][0]),
                       'price': intn(r[4][0]), 'open': intn(r[6][0]), 'close1': intn(r[8][0]), 'code': code}
        if not rows or (oldest and oldest < stop):
            break
        time.sleep(0 if OFFLINE else 0.8)
    return out


def text_of(page):
    t = re.sub(r'(?is)<(script|style).*?</\1>', ' ', page)
    t = re.sub(r'(?i)<br\s*/?>|</(td|th|tr|p|div)>', '\n', t)
    t = html.unescape(re.sub(r'<[^>]+>', ' ', t)).replace('\xa0', ' ')
    return re.sub(r'[ \t]+', ' ', t)


def detail_page(no):
    if no not in PAGE_V:
        PAGE_V[no] = fetch(f'o=v&no={no}')
        time.sleep(0 if OFFLINE else 0.8)
    return PAGE_V[no]


def detail(no):
    t = text_of(detail_page(no))
    if not t.strip():
        return {}

    def g(pat, conv=lambda x: x.strip(), flags=0):
        m = re.search(pat, t, flags)
        return conv(m.group(1)) if m else None
    fc = re.search(r'수요예측일\s*(20[\d.]+)\s*~\s*(20[\d.]+)', t)
    comp = re.search(r'청약경쟁률\s*([\d,.]+)\s*:\s*1\s*\(\s*비례\s*([\d,.]+)\s*:\s*1', t)
    retail = re.search(r'일반청약자\s*([\d,]+(?:\s*~\s*[\d,]+)?)\s*주', t)
    margin = re.search(r'일반청약자.*?청약증거금율\s*:\s*(\d+)\s*%', t, re.S)
    limit = re.search(r'청약 최고한도\s*:\s*([\d,]+(?:\s*~\s*[\d,]+)?)\s*주', t)
    d = {
        'market': g(r'시장구분\s*\n?\s*([^\s\n]+)'),
        'code': g(r'종목코드\s*\n?\s*([0-9A-Z]{6})'),
        'industry': g(r'업종\s*\n\s*([^\n]+)'),
        'fc_start': ymd(fc.group(1)) if fc else None, 'fc_end': ymd(fc.group(2)) if fc else None,
        'refund_date': ymd(g(r'환불일\s*\n?\s*(20[\d.]+)') or ''),
        'list_date_plan': ymd(g(r'\n\s*상장일\s*\n?\s*(20[\d.]+)') or ''),
        'inst_comp': ratio(g(r'기관경쟁률\s*\n?\s*([\d,.]+\s*:\s*1)') or ''),
        'lockup': num(g(r'의무보유확약\s*\n?\s*([\d.]+)\s*%') or ''),
        'retail_comp': num(comp.group(1)) if comp else None,
        'prop_comp': num(comp.group(2)) if comp else None,
        'retail_shares': re.sub(r'\s+', '', retail.group(1)) if retail else None,
        'margin_pct': intn(margin.group(1)) if margin else None,
        'limit': re.sub(r'\s+', '', limit.group(1)) if limit else None,
        'amount_m': intn(g(r'공모금액\s*\n?\s*([\d,]+)\s*\(백만원\)') or ''),
    }
    if d['inst_comp'] is None:  # 수요예측 전에는 의무보유확약 칸에 0.00%가 미리 찍혀 있음
        d['lockup'] = None
    if d['industry'] and len(d['industry']) > 40:
        d['industry'] = d['industry'][:40]
    return {k: v for k, v in d.items() if v not in (None, '', '-')}


# ---------- DART: 균등배정 자료 ----------
def dart(name, path, form=None):
    """name = offline file name. Returns text, '' when unavailable."""
    if OFFLINE:
        p = OFFLINE / f'dart_{name}.html'
        if p.exists():
            return p.read_text(encoding='utf-8', errors='replace')
        MISSING.append(p.name + '\t' + path + '\t' + (urllib.parse.urlencode(form) if form else ''))
        return ''
    if DART_STATE['fail'] >= 3:
        return ''
    wait = 2.0 - (time.time() - DART_STATE['last'])  # DART blocks clients that send too many requests per minute
    if wait > 0:
        time.sleep(wait)
    try:
        req = urllib.request.Request(
            DART + path, data=urllib.parse.urlencode(form).encode() if form else None,
            headers={'User-Agent': UA, 'Referer': DART + '/', 'Accept-Language': 'ko-KR,ko;q=0.9',
                     'X-Requested-With': 'XMLHttpRequest'})
        with urllib.request.urlopen(req, timeout=25) as r:
            t = r.read().decode('utf-8', 'replace')
        DART_STATE['fail'] = 0
        DART_STATE['calls'] += 1
        return t
    except Exception as exc:  # noqa: BLE001
        DART_STATE['fail'] += 1
        print(f'DART {name}: {type(exc).__name__}: {exc}'[:160], file=sys.stderr)
        return ''
    finally:
        DART_STATE['last'] = time.time()


def dart_flat(page):
    t = re.sub(r'(?is)<(script|style).*?</\1>', ' ', page)
    t = re.sub(r'(?i)</(td|th|te|tu)>', '|', t)
    t = html.unescape(re.sub(r'<[^>]+>', ' ', t)).replace('\xa0', ' ')
    return re.sub(r'\s*\|\s*', '|', re.sub(r'\s+', ' ', t))


def dart_doc(rcp):
    """-> (corp code, [(section title, eleId, viewer path)])"""
    t = dart(f'main_{rcp}', f'/dsaf001/main.do?rcpNo={rcp}')
    corp = re.search(r"openCorpInfo\w*\('(\d{8})'", t)
    nodes = []
    for m in re.finditer(r"node\d+\['text'\]\s*=\s*\"([^\"]*)\";(.*?)cnt\+\+", t, re.S):
        v = {}
        for k in ('dcmNo', 'eleId', 'offset', 'length', 'dtd'):
            g = re.search(r"\['" + k + r"'\]\s*=\s*\"([^\"]*)\"", m.group(2))
            v[k] = g.group(1) if g else ''
        nodes.append((m.group(1).strip(), v['eleId'],
                      f"/report/viewer.do?rcpNo={rcp}&dcmNo={v['dcmNo']}&eleId={v['eleId']}"
                      f"&offset={v['offset']}&length={v['length']}&dtd={v['dtd']}"))
    return (corp.group(1) if corp else None), nodes


def dart_section(rcp, nodes, pat):
    for title, ele, path in nodes:
        if re.search(pat, title):
            return dart_flat(dart(f'view_{rcp}_{ele}', path))
    return ''


def filings(no):
    """38 상세 페이지의 공시 링크 -> [(접수번호, 제목)] 최신순"""
    out = {}
    for m in re.finditer(r"viewDetail\d*\('(\d{14})'\)[^>]*>(.*?)</a>", detail_page(no), re.S):
        title = re.sub(r'\s+', ' ', html.unescape(re.sub(r'<[^>]+>', '', m.group(2)))).strip()
        out.setdefault(m.group(1), title)
    return sorted(out.items(), reverse=True)


def firm(s):
    s = re.sub(r'\(주\)|㈜|주식회사|\s', '', s or '')
    m = re.search(r'([가-힣A-Za-z&]+?증권)', s)
    return m.group(1) if m else ''


def parse_offer(t):
    """증권신고서 청약 절차 문단 -> 증권사별 [{n, lo/hi 일반청약 배정물량, m 증거금률, min 최소 청약주수, u 청약단위표}]"""
    marks = [(m.start(), m.end(), m.group(1)) for m in re.finditer(r'[\[【]\s*([^\[\]【】|]{2,90}?)\s*[\]】]', t)]
    pools, units = [], []
    for i, (_, e, title) in enumerate(marks):
        seg = t[e:marks[i + 1][0] if i + 1 < len(marks) else e + 1500][:3000]
        if '배정물량' in title and '기관' not in title:
            for r in re.finditer(r'\|([^|]{2,30}증권[^|]{0,6})\|([\d,]+) ?주?(?: ?~ ?([\d,]+) ?주?)?[^|]{0,6}\|[^%]{0,80}?(\d{2,3}) ?%',
                                 '|' + seg):
                n = firm(r.group(1))
                if n and not any(p['n'] == n for p in pools):
                    lo = intn(r.group(2))
                    pools.append({'n': n, 'lo': lo, 'hi': intn(r.group(3)) or lo, 'm': int(r.group(4))})
        if '청약단위' in title.replace(' ', ''):
            steps = []
            for r in re.finditer(r'([\d,]+) ?주 ?(이상|초과)(?: ?~? ?([\d,]+) ?주 ?(?:이하|미만))?\|([\d,]+) ?주', seg):
                if (r.group(2) == '이상') == bool(steps):  # 첫 줄만 '이상', 나머지는 '초과'
                    break
                steps.append([intn(r.group(1)), intn(r.group(3)), intn(r.group(4))])
            if steps:
                units.append((firm(title), steps))
    out = []
    for p in pools:
        u = next((s for n, s in units if n and n == p['n']), None) or (units[0][1] if len(units) == 1 else None)
        if u and p['lo'] and 0 < p['m'] <= 100:
            out.append({**p, 'min': u[0][0], 'u': u})
    return out


def plan(no, old):
    """청약 전 균등배정 조건 (증권신고서). 새 신고서가 올라왔을 때만 다시 읽는다."""
    fs = [(r, t) for r, t in filings(no) if '증권신고서' in t]
    if not fs or (old and old.get('seen') == fs[0][0]):
        return old
    corp, got = (old or {}).get('corp'), None
    for rcp, _ in fs[:4]:  # 첨부정정 · 발행조건확정 문서에는 청약 절차 문단이 없어 직전 신고서를 읽는다
        c, nodes = dart_doc(rcp)
        corp = corp or c
        brokers = parse_offer(dart_section(rcp, nodes, r'모집 또는 매출\s*절차'))
        if brokers:
            got = {'rcp': rcp, 'brokers': brokers}
            break
    if not got:
        return old or ({'corp': corp} if corp else None)
    return {**(old or {}), 'corp': corp, 'seen': fs[0][0], **got}


def broker_rows(c, margin):
    """청약단위별 배정 표 한 개 -> 균등 상한(max)과 추가납입 없이 그만큼 받는 최소 청약주수(need)"""
    rows, i = [], 0
    c = [re.sub(r'^([\d,]+) ?(?:주|건|DR)$', r'\1', x) for x in c]
    while i + 7 < len(c):
        u, n, s, al = (intn(c[i + j]) for j in range(4))
        # 균등 배정은 청약주수를 넘을 수 없다. 이 조건이 비례배정 칸을 새 줄로 잘못 읽는 것을 막는다
        if (u and n and s and u >= 5 and u * n == s and (al is None or al <= n) and (intn(c[i + 4]) or 0) <= u
                and (not rows or u > rows[-1]['u'])):
            rows.append({'u': u, 'n': n, 'per': intn(c[i + 4]) or 0, 'add': intn(c[i + 5]) or 0,
                         'addper': intn(c[i + 6]) or 0, 'sum': intn(c[i + 7]) or 0})
            i += 7
        else:
            i += 1
    if not rows:
        return None
    top = max(x['per'] for x in rows)
    if len(rows) >= 4 and top > 5 and sum(1 for x in rows if x['per'] >= top - 1) < 2:
        cap = None  # 청약 미달: 상한 없이 신청한 만큼 배정
    else:
        cap = max(x['per'] + (1 if x['add'] > 0 and x['addper'] == 1 else 0) for x in rows)
        if not cap and any(x['sum'] > 0 for x in rows):
            cap = 1
    out = {'total': sum(x['n'] for x in rows), 'min': rows[0]['u'], 'max': cap}
    if cap is None:
        out['open'] = True
    if cap:
        out['need'] = next((x['u'] for x in rows if x['u'] * margin >= cap * 100), None)
    return out


def parse_report(t, margin):
    """증권발행실적보고서 -> cnt 청약건수, avg 1건당 균등 평균, 청약건수가 가장 많은 증권사의 min · max · need"""
    k = t.find('배정현황')
    t = t[k:] if k >= 0 else t
    r = re.search(r'일반\s?(?:투자자|청약자)[^|]{0,12}\|([\d,]+)\|[\d.,]+ ?%?\|([\d,]+)\|([\d,]+)\|', t)
    q = re.search(r'\|균등\s?(?:방식|배정)?[^|]{0,8}\|([\d,]+)\|[\d.,]+ ?%?\|', t)
    if not r or not q or not intn(r.group(2)):
        return None
    out = {'cnt': intn(r.group(2)), 'avg': round(intn(q.group(1)) / intn(r.group(2)), 2)}
    d = t.find('세부', r.end())  # 배정방식별 요약표와 세부표의 순서는 문서마다 다르다
    body = t[d if d >= 0 else r.end():]
    end = re.search(r'\d\. ?기관투자자', body)
    body = body[:end.start()] if end else body
    parts = re.split(r'[\[【<]\s*([^\[\]【】<>|]{0,40}증권[^\[\]【】<>|]{0,20})\s*[\]】>]', body)
    tables = [(None, parts[0])] + [(firm(parts[i]), parts[i + 1]) for i in range(1, len(parts) - 1, 2)]
    found = []
    for name, seg in tables:
        b = broker_rows([x.strip() for x in seg.split('|')], margin)
        if b:
            found.append((b['total'], name, b))
    if found:
        _, name, b = max(found, key=lambda x: x[0])
        out.update({k2: b[k2] for k2 in ('min', 'max', 'need', 'open') if b.get(k2)})
        if len(found) > 1 and name:
            out['firm'] = name
    return out


def result(no, old, sub_end, list_date, spac):
    """배정 후 실제 균등배정 결과 (증권발행실적보고서, 납입일 무렵 공시)."""
    old = dict(old or {})
    d0 = old.get('done')
    if d0 and (d0.get('max') or d0.get('open') or d0.get('v', 1) >= PARSER):
        return old
    if old.get('try', 0) >= 4 or not (sub_end or list_date):
        return old or None
    if not OFFLINE and (DART_STATE['left'] <= 0 or DART_STATE['fail'] >= 3):
        return old or None
    DART_STATE['left'] -= 1
    corp = old.get('corp')
    if not corp:
        for rcp, title in filings(no)[:4]:
            if '신고서' in title:
                corp, _ = dart_doc(rcp)
                if corp:
                    break
    if not corp:
        return old or None
    old['corp'] = corp
    base = date.fromisoformat(sub_end or list_date)
    a = (base - timedelta(days=0 if sub_end else 30)).strftime('%Y%m%d')
    b = (base + timedelta(days=30 if sub_end else 10)).strftime('%Y%m%d')
    t = dart(f'find_{corp}_{a}_{b}', '/dsab007/detailSearch.ax', {
        'currentPage': 1, 'maxResults': 50, 'maxLinks': 10, 'sort': 'date', 'series': 'desc',
        'textCrpCik': corp, 'startDate': a, 'endDate': b})
    hits = [m.group(1) for m in re.finditer(r'rcpNo=(\d{14})[^>]*>(.*?)</a>', t, re.S)
            if '증권발행실적보고서' in re.sub(r'<[^>]+>|\s', '', m.group(2))]
    margin = (old.get('brokers') or [{}])[0].get('m') or (100 if spac else 50)
    for rcp in hits[:2]:
        _, nodes = dart_doc(rcp)
        t = dart_section(rcp, nodes, r'청약 및 배정')
        got = parse_report(t, margin)
        if not OFFLINE:  # 공시 표 형식이 바뀌면 로그에서 바로 보이도록 앞부분을 남긴다
            k = t.find('세부')
            odd = not got or not got.get('max') or got['max'] > 3 * got['avg'] + 1
            print(f'report {no} {rcp} {got} | {t[max(k, 0):][:2500 if odd else 200]}')
        if got:
            old['done'] = {'rcp': rcp, 'm': margin, 'v': PARSER, **got}
            old.pop('try', None)
            return old
    if DART_STATE['fail'] == 0 and list_date:  # 접속은 됐는데 보고서가 없거나 표를 읽지 못함: 4번까지만 다시 시도
        old['try'] = old.get('try', 0) + 1
    return old


def main():
    global OFFLINE
    ap = argparse.ArgumentParser()
    ap.add_argument('--offline')
    ap.add_argument('--now')
    ap.add_argument('--out')
    ap.add_argument('--backfill', type=int, default=400)
    ap.add_argument('--limit', type=int, default=30)
    a = ap.parse_args()
    DART_STATE['left'] = a.limit
    if a.offline:
        OFFLINE = Path(a.offline)
    now = datetime.fromisoformat(a.now).replace(tzinfo=KST) if a.now else datetime.now(KST)
    today = now.date()
    stop = (today - timedelta(days=400)).isoformat()

    dest = Path(a.out) if a.out else OUT
    old = None
    if dest.exists():
        try:
            old = json.loads(dest.read_text(encoding='utf-8'))
        except Exception:  # noqa: BLE001
            old = None
    old_eq = {x['no']: x['eq'] for g in ('listed', 'upcoming') for x in (old or {}).get(g, []) if x.get('eq')}

    sch = schedule()
    if not sch:
        raise RuntimeError('청약일정 표를 읽지 못했습니다 (페이지 구조 변경 가능)')
    fcs = forecasts()
    lst = listings(stop)

    # 신규상장 표에는 상장일이 잡힌 종목이 거래 전부터 올라온다. 시초가가 나오기 전까지는 상장 전으로 본다
    t0 = today.isoformat()
    pending = {no for no, x in lst.items() if no in sch and x['list_date']
               and (x['list_date'] > t0 or (x['list_date'] == t0 and not x['open']))}

    # 상장 전 종목: 청약일정에 있고 아직 상장하지 않은 종목 (청약이 끝나도 상장할 때까지 남긴다. 60일은 공모 철회 대비)
    upcoming = []
    for no, s in sch.items():
        if no in lst and no not in pending:
            continue
        if no not in pending and s['sub_end'] and s['sub_end'] < (today - timedelta(days=60)).isoformat():
            continue
        item = dict(s)
        f = fcs.get(no)
        if f:
            item.update({k: v for k, v in f.items() if v is not None and k not in ('name', 'no')})
        det = detail(no)
        for k, v in det.items():
            if v is not None and (item.get(k) is None or k in ('retail_comp', 'prop_comp', 'inst_comp', 'lockup')):
                item[k] = v
        if no in pending:
            item['list_date_plan'] = lst[no]['list_date']
        eq = plan(no, old_eq.get(no))
        if s['sub_end'] and s['sub_end'] < today.isoformat():
            eq = result(no, eq, s['sub_end'], None, '스팩' in s['name'])
        if eq:
            item['eq'] = eq
        upcoming.append(item)
    upcoming.sort(key=lambda x: (x.get('sub_start') or '9999', x['name']))

    listed = []
    for no, l in sorted(lst.items(), key=lambda kv: kv[1].get('list_date') or '', reverse=True):
        if no in pending:
            continue
        item = dict(l)
        f = fcs.get(no)
        if f:
            for k in ('fc_date', 'band_lo', 'band_hi', 'amount_m', 'inst_comp', 'lockup', 'underwriters'):
                if f.get(k) is not None:
                    item[k] = f[k]
        s = sch.get(no)
        if s:
            item['sub_start'], item['sub_end'] = s['sub_start'], s['sub_end']
            if s.get('retail_comp') is not None:
                item['retail_comp'] = s['retail_comp']
            for k in ('band_lo', 'band_hi', 'underwriters'):
                if item.get(k) is None and s.get(k) is not None:
                    item[k] = s[k]
        item['spac'] = '스팩' in item['name']
        eq = old_eq.get(no)
        if item.get('list_date') and item['list_date'] >= (today - timedelta(days=a.backfill)).isoformat():
            eq = result(no, eq, item.get('sub_end'), item['list_date'], item['spac'])
        if eq:
            item['eq'] = eq
        listed.append(item)
    listed.sort(key=lambda x: x.get('list_date') or '', reverse=True)

    out = {
        'generated_at': now.strftime('%Y-%m-%dT%H:%M+09:00'),
        'as_of': today.isoformat(),
        'source': '38커뮤니케이션 공모주 청약일정 · 수요예측 결과 · 신규상장 · 종목 상세 (www.38.co.kr)',
        'note': '일정과 가격은 38커뮤니케이션 게시값 그대로이며, 청약 전 증권사·DART 공시로 다시 확인해야 합니다.',
        'upcoming': upcoming,
        'listed': listed,
    }
    if OFFLINE:
        (OFFLINE / 'missing.txt').write_text('\n'.join(dict.fromkeys(MISSING)), encoding='utf-8')
    if old and {k: v for k, v in old.items() if k != 'generated_at'} == {k: v for k, v in out.items() if k != 'generated_at'}:
        print('No change')
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(out, ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
    plans = sum(1 for x in upcoming if (x.get('eq') or {}).get('brokers'))
    dones = sum(1 for x in listed if (x.get('eq') or {}).get('done'))
    print(f'upcoming {len(upcoming)} · listed {len(listed)} · forecasts {len(fcs)} · schedule {len(sch)} · '
          f"eq plan {plans} · eq result {dones} · DART calls {DART_STATE['calls']} fail {DART_STATE['fail']}")


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:  # noqa: BLE001
        print(f'ERROR {exc}', file=sys.stderr)
        sys.exit(1)
