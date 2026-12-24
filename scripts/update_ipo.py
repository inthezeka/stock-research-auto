#!/usr/bin/env python3
"""공모주 일정·수요예측 결과·신규상장 결과 -> data/ipo.json (MY Stock Room "공모주" 페이지).

* Source: 38커뮤니케이션 (www.38.co.kr) 공모주 메뉴. EUC-KR pages, parsed as published.
    - 청약일정        ?o=k   (종목명, 공모주일정, 확정공모가, 희망공모가, 청약경쟁률, 주간사)
    - 수요예측 결과   ?o=r1  (예측일, 희망가, 공모가, 공모금액, 기관경쟁률, 의무보유확약, 주간사)
    - 신규상장        ?o=nw  (신규상장일, 현재가, 공모가, 시초가, 첫날종가)
    - 종목 상세       ?o=v&no=N for every IPO that is not listed yet (시장, 업종, 수요예측일, 환불일, 상장일,
                      일반청약 주식수, 청약한도, 증거금률, 비례 경쟁률)
* No values are estimated. Missing values stay null.
* The browser cannot read 38.co.kr directly (CORS, EUC-KR), so the page reads this JSON.
Offline test: python update_ipo.py --offline DIR --now 2026-12-24T22:00 --out x.json
  (DIR has k1.html k2.html r1_1.html ... nw1.html ... v<no>.html as raw bytes)
"""
import argparse
import html
import json
import re
import sys
import time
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


def fetch(query):
    if OFFLINE:
        name = {'o=k&page=': 'k', 'o=r1&page=': 'r1_', 'o=nw&page=': 'nw', 'o=v&no=': 'v'}
        for pre, f in name.items():
            if query.startswith(pre):
                p = OFFLINE / (f + query[len(pre):] + '.html')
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


def detail(no):
    t = text_of(fetch(f'o=v&no={no}'))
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


def main():
    global OFFLINE
    ap = argparse.ArgumentParser()
    ap.add_argument('--offline')
    ap.add_argument('--now')
    ap.add_argument('--out')
    a = ap.parse_args()
    if a.offline:
        OFFLINE = Path(a.offline)
    now = datetime.fromisoformat(a.now).replace(tzinfo=KST) if a.now else datetime.now(KST)
    today = now.date()
    stop = (today - timedelta(days=400)).isoformat()

    sch = schedule()
    if not sch:
        raise RuntimeError('청약일정 표를 읽지 못했습니다 (페이지 구조 변경 가능)')
    fcs = forecasts()
    lst = listings(stop)

    # 상장 전 종목: 청약일정에 있고 신규상장 표에 없으며 청약 종료가 45일 이내이거나 미래
    upcoming = []
    for no, s in sch.items():
        if no in lst:
            continue
        if s['sub_end'] and s['sub_end'] < (today - timedelta(days=45)).isoformat():
            continue
        item = dict(s)
        f = fcs.get(no)
        if f:
            item.update({k: v for k, v in f.items() if v is not None and k not in ('name', 'no')})
        det = detail(no)
        time.sleep(0 if OFFLINE else 0.8)
        for k, v in det.items():
            if v is not None and (item.get(k) is None or k in ('retail_comp', 'prop_comp', 'inst_comp', 'lockup')):
                item[k] = v
        upcoming.append(item)
    upcoming.sort(key=lambda x: (x.get('sub_start') or '9999', x['name']))

    listed = []
    for no, l in lst.items():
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
    dest = Path(a.out) if a.out else OUT
    old = None
    if dest.exists():
        try:
            old = json.loads(dest.read_text(encoding='utf-8'))
        except Exception:  # noqa: BLE001
            old = None
    if old and {k: v for k, v in old.items() if k != 'generated_at'} == {k: v for k, v in out.items() if k != 'generated_at'}:
        print('No change')
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(out, ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
    print(f'upcoming {len(upcoming)} · listed {len(listed)} · forecasts {len(fcs)} · schedule {len(sch)}')


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:  # noqa: BLE001
        print(f'ERROR {exc}', file=sys.stderr)
        sys.exit(1)
