#!/usr/bin/env python3
"""VIX 실전 체크 3단계 -> data/vix-check.json (MY Stock Room ① 오늘의 시장 판단 맨 오른쪽 "VIX 체크" 카드).

체크 (참고 지표, 매매 규칙 아님):
1. 변동폭 압축: VIX 종가의 20일 표준편차(볼린저밴드 폭과 같은 개념)가 2006년 이후 분포의 하위 15% 이하.
   Thrasher(2017, CMT Dow Award "Forecasting a Volatility Tsunami")는 2006-05~2016-06 하위 15%(0.86) 아래로
   처음 내려온 날 뒤 3주(15거래일) 안에 VIX 급등(+30%)이 이어진 경우가 많았다고 보고. 신호는 10거래일 만에 처음 진입한 날.
2. 기간구조: VIX / VIX3M. <0.85 가파른 콘탱고(안심) · 0.85~0.95 정상 · 0.95~1.00 평탄화(스트레스 누적) · 1.00 이상 역전(스트레스 발생).
3. 저점권 서서히 상승: VIX 20일 이평이 10거래일째 올라가고(오늘 > 5일 전 > 10일 전) VIX < 20, 63일 저점 대비 +30% 미만.
   63일 저점 대비 +30% 이상(저점 20거래일 안)이면 "급등 진행". 급등 전 VIX가 바닥에서 서서히 먼저 오른다는 Thrasher 관찰을
   옮긴 Aside 설계 규칙. 변형 8개 중 2006~2026 성적이 가장 나은 것을 골라 과최적화 위험이 있고 2016년 이후는 약함.
통계: 각 체크가 켜진 날 뒤 15거래일 안 VIX 최고치가 그날보다 +30% 이상 오른 비율(전체 날짜 평균과 비교), 21거래일 뒤 VIX 변화 중앙값.

Source: Cboe VIX_History.csv / VIX3M_History.csv (무료 일별 종가), 실패하면 FRED VIXCLS / VXVCLS.
Offline test: python update_vix_check.py --vix vix.csv --vix3m vix3m.csv --out x.json
"""
import argparse
import csv
import io
import json
import statistics
import sys
import time
import urllib.request
from bisect import bisect_right
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'data' / 'vix-check.json'
KST = timezone(timedelta(hours=9))
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36'
CBOE = 'https://cdn.cboe.com/api/global/us_indices/daily_prices/{}_History.csv'
FRED = 'https://fred.stlouisfed.org/graph/fredgraph.csv?id={}'
SD_N, SD_PCT, SD_FRESH = 20, 15.0, 10
THRASHER_SD = 0.86
LOW_N, RISE_SPIKE, RISE_TO, MA_LAG, RISE_VIX_MAX = 63, 0.30, 20, 5, 20.0
SPLIT = '2016-01-01'
FWD_MAX, SPIKE, FWD_CHG = 15, 0.30, 21
STATS_FROM = '2006-01-01'
KEEP = 260
ZONES = [(0, 0.85, 'calm', '가파른 콘탱고'), (0.85, 0.95, 'normal', '정상 콘탱고'),
         (0.95, 1.0, 'flat', '평탄화'), (1.0, 9, 'inverted', '역전(백워데이션)')]


def get(url):
    last = None
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, headers={'User-Agent': UA, 'Accept': 'text/csv,*/*'})
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.read().decode('utf-8', 'replace')
        except Exception as exc:  # noqa: BLE001
            last = f'{type(exc).__name__}: {exc}'[:200]
        time.sleep(3 * (attempt + 1))
    raise RuntimeError(f'{url[:90]} -> {last}')


def parse_csv(text):
    """Cboe (DATE mm/dd/yyyy, ..., CLOSE) or FRED (observation_date yyyy-mm-dd, value)."""
    out = {}
    rows = list(csv.reader(io.StringIO(text)))
    if not rows:
        return out
    head = [h.strip().upper() for h in rows[0]]
    ci = head.index('CLOSE') if 'CLOSE' in head else len(head) - 1
    for r in rows[1:]:
        if len(r) <= ci:
            continue
        d, v = r[0].strip(), r[ci].strip()
        try:
            day = datetime.strptime(d, '%m/%d/%Y') if '/' in d else datetime.strptime(d, '%Y-%m-%d')
            x = float(v)
        except ValueError:
            continue
        if 0 < x < 200:
            out[day.strftime('%Y-%m-%d')] = round(x, 2)
    return out


def series(name, fred_id, path=None):
    if path:
        return parse_csv(Path(path).read_text(encoding='utf-8')), 'file'
    try:
        s = parse_csv(get(CBOE.format(name)))
        if len(s) > 1000:
            return s, 'Cboe'
    except RuntimeError as exc:
        print(f'::warning::Cboe {name}: {exc}')
    return parse_csv(get(FRED.format(fred_id))), 'FRED'


def pct_rank(sorted_vals, x):
    return round(100.0 * bisect_right(sorted_vals, x) / len(sorted_vals), 1) if sorted_vals else None


def zone(r):
    if r is None:
        return None
    for lo, hi, key, _ in ZONES:
        if lo <= r < hi:
            return key
    return None


def build(vix, vix3m, now, src):
    days = sorted(vix)
    if len(days) < 2000:
        raise RuntimeError(f'VIX closes too few: {len(days)}')
    v = [vix[d] for d in days]
    n = len(days)
    sd = [None] * n
    ma = [None] * n
    for i in range(SD_N - 1, n):
        w = v[i - SD_N + 1:i + 1]
        sd[i] = round(statistics.pstdev(w), 3)
        ma[i] = round(sum(w) / SD_N, 2)
    hist = sorted(x for d, x in zip(days, sd) if x is not None and d >= STATS_FROM)
    sd_cut = hist[max(0, int(len(hist) * SD_PCT / 100) - 1)]
    rows = []
    for i, d in enumerate(days):
        x3 = vix3m.get(d)
        ratio = round(v[i] / x3, 3) if x3 else None
        lo_i = None
        if i >= LOW_N - 1:
            win = v[i - LOW_N + 1:i + 1]
            lo = min(win)
            lo_i = i - (LOW_N - 1 - max(k for k, x in enumerate(win) if x == lo))
        low = v[lo_i] if lo_i is not None else None
        since = i - lo_i if lo_i is not None else None
        rise = round(v[i] / low - 1, 4) if low else None
        compressed = sd[i] is not None and sd[i] <= sd_cut
        ma_up = (i >= 2 * MA_LAG + SD_N and ma[i] > ma[i - MA_LAG] > ma[i - 2 * MA_LAG])
        if rise is not None and since is not None and since <= RISE_TO and rise >= RISE_SPIKE:
            rst = 'spike'
        elif ma_up and v[i] < RISE_VIX_MAX and rise is not None and rise < RISE_SPIKE:
            rst = 'rising'
        elif since is not None and since <= 2:
            rst = 'floor'
        else:
            rst = 'none'
        rows.append({'date': d, 'vix': v[i], 'vix3m': x3, 'ratio': ratio, 'sd': sd[i], 'ma': ma[i], 'ma_up': bool(ma_up),
                     'ma5': ma[i - MA_LAG] if i >= MA_LAG else None, 'ma10': ma[i - 2 * MA_LAG] if i >= 2 * MA_LAG else None,
                     'low': low, 'low_date': days[lo_i] if lo_i is not None else None, 'since': since,
                     'rise': rise, 'compressed': compressed, 'rise_state': rst, 'zone': zone(ratio)})
    for i, r in enumerate(rows):
        r['sd_pct'] = pct_rank(hist, r['sd']) if r['sd'] is not None else None
        r['compress_new'] = r['compressed'] and not any(rows[k]['compressed'] for k in range(max(0, i - SD_FRESH), i))
        fut = v[i + 1:i + 1 + FWD_MAX]
        r['fwd_max'] = round(max(fut) / v[i] - 1, 4) if len(fut) == FWD_MAX else None
        r['fwd21'] = round(v[i + FWD_CHG] / v[i] - 1, 4) if i + FWD_CHG < n else None

    def one(sel, a0, a1):
        a = [r for r in rows if a0 <= r['date'] < a1 and r['fwd_max'] is not None and sel(r)]
        if not a:
            return {'n': 0}
        c = [r['fwd21'] for r in a if r['fwd21'] is not None]
        return {'n': len(a), 'hit': round(100 * sum(r['fwd_max'] >= SPIKE for r in a) / len(a), 1),
                'med21': round(100 * statistics.median(c), 1) if c else None}

    def summary(sel):
        s = one(sel, STATS_FROM, '9999')
        s['p1'] = one(sel, STATS_FROM, SPLIT)
        s['p2'] = one(sel, SPLIT, '9999')
        return s

    base = summary(lambda r: True)
    stats = {
        'from': STATS_FROM, 'to': rows[-1 - FWD_MAX]['date'], 'split': SPLIT,
        'base': base,
        'compress_new': summary(lambda r: r['compress_new']),
        'compressed': summary(lambda r: r['compressed']),
        'thrasher_086': summary(lambda r: r['sd'] is not None and r['sd'] <= THRASHER_SD),
        'rising': summary(lambda r: r['rise_state'] == 'rising'),
        'floor': summary(lambda r: r['rise_state'] == 'floor'),
        'both': summary(lambda r: r['compressed'] and r['rise_state'] == 'rising'),
        'zones': {key: {**summary(lambda r, k=key: r['zone'] == k), 'label': lab, 'lo': lo, 'hi': hi}
                  for lo, hi, key, lab in ZONES},
    }
    r = rows[-1]
    if r['ratio'] is None:  # VIX3M not posted yet for the newest day: use the last day that has both
        for q in reversed(rows):
            if q['ratio'] is not None:
                r = {**r, 'ratio': q['ratio'], 'zone': q['zone'], 'ratio_date': q['date']}
                break
    p = rows[-2]
    pts = int(r['compressed']) + int(r['zone'] in ('flat', 'inverted')) + int(r['rise_state'] in ('rising', 'spike'))
    if r['zone'] == 'inverted' or r['rise_state'] == 'spike':
        level = 'stress'
    elif pts >= 2:
        level = 'alert'
    elif pts == 1:
        level = 'watch'
    else:
        level = 'calm'
    latest = {k: r.get(k) for k in ('date', 'vix', 'vix3m', 'ratio', 'zone', 'sd', 'sd_pct', 'ma', 'ma5', 'ma10', 'ma_up',
                                    'low', 'low_date', 'since', 'rise', 'compressed', 'compress_new', 'rise_state',
                                    'ratio_date')}
    latest.update({'chg1': round(r['vix'] / p['vix'] - 1, 4), 'prev_vix': p['vix'], 'points': pts, 'level': level,
                   'sd_cut': sd_cut, 'sd_cut_gap': round(r['sd'] - sd_cut, 3) if r['sd'] is not None else None,
                   'vix_vs_ma': round(r['vix'] / r['ma'] - 1, 4) if r['ma'] else None})
    keep = rows[-KEEP:]
    return {
        'generated_at': now.astimezone(KST).isoformat(timespec='minutes'),
        'as_of': rows[-1]['date'],
        'source': f'{src} 일별 종가 (VIX, VIX3M)',
        'rule': {
            'sd_n': SD_N, 'sd_pct': SD_PCT, 'sd_fresh': SD_FRESH, 'sd_cut': sd_cut, 'thrasher_sd': THRASHER_SD,
            'zones': [{'key': k, 'label': lab, 'lo': lo, 'hi': hi} for lo, hi, k, lab in ZONES],
            'low_n': LOW_N, 'rise_spike': RISE_SPIKE, 'rise_to': RISE_TO, 'ma_lag': MA_LAG, 'rise_vix_max': RISE_VIX_MAX,
            'fwd_max': FWD_MAX, 'spike': SPIKE, 'fwd_chg': FWD_CHG,
            'status': '참고 지표 · 매매 규칙 아님',
        },
        'latest': latest,
        'stats': stats,
        'fields': ['date', 'vix', 'vix3m', 'ratio', 'sd20', 'sd_pct', 'ma20', 'rise', 'compressed', 'rise_state'],
        'rows': [[q['date'], q['vix'], q['vix3m'], q['ratio'], q['sd'], q['sd_pct'], q['ma'], q['rise'],
                  1 if q['compressed'] else 0, q['rise_state']] for q in keep],
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--vix')
    ap.add_argument('--vix3m')
    ap.add_argument('--out', default=str(OUT))
    a = ap.parse_args()
    now = datetime.now(KST)
    vix, s1 = series('VIX', 'VIXCLS', a.vix)
    vix3m, s2 = series('VIX3M', 'VXVCLS', a.vix3m)
    data = build(vix, vix3m, now, s1 if s1 == s2 else f'{s1}/{s2}')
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
    L, S = data['latest'], data['stats']
    print(f'as_of {L["date"]} VIX {L["vix"]} ({L["chg1"]:+.2%}) · VIX3M {L["vix3m"]} · ratio {L["ratio"]} {L["zone"]} · '
          f'sd20 {L["sd"]} (pct {L["sd_pct"]}, cut {L["sd_cut"]}) compressed {L["compressed"]} · '
          f'low {L["low"]} {L["low_date"]} +{L["rise"]:.1%} {L["rise_state"]} · {L["level"]} ({L["points"]})')
    print('stats', json.dumps(S, ensure_ascii=False))


if __name__ == '__main__':
    try:
        main()
    except RuntimeError as exc:
        print('::error::' + str(exc))
        sys.exit(1)
