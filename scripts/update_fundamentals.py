#!/usr/bin/env python3
"""Fundamental-only stock selection dataset for the Korean market page.

Why this exists
---------------
The browser cannot call Naver/FnGuide APIs from GitHub Pages (CORS), so the
old in-browser Fundamental TOP20 silently fell back to neutral default scores.
This script collects every number server-side once a day and publishes
``data/fundamentals.json``. The page only reads that file.

Sources (all public, no API key)
  * Naver Stock mobile API   finance/annual · finance/quarter · integration
  * WiseReport (FnGuide)     annual actual + consensus FY0E/FY1E/FY2E
                             FY1 consensus trend (now / 1W / 1M / 3M / 1Y)
  * KRX daily close          data/sector-closes.json (dated OHLC) or
                             stock-universe.json listing quote as reference

Score = 100-point sector-aware Fundamental model (v4.1)
  Growth 25 · Profitability 20 · Valuation 25 · Estimate revision 20 · Financial stability 10
  - Risk penalty (max 15). No chart, technical, or short-term flow inputs.
  Missing items = neutral 50% (coverage shrinkage). Cyclical sectors use PBR / normalised PER,
  a peak-margin cap and an FY+2 slowdown penalty.

Sector TOP10 = bottom-up aggregate of member fundamentals (see build_sector_rank);
  prices are display-only; semiconductor value chain capped at 3 sectors.

Offline test: FUND_FIXTURE_DIR=<dir> reads <code>_annual.json, <code>_quarter.json,
<code>_integration.json, <code>_wr2.json, <code>_wr4_<yyyymm>.json instead of HTTP.
"""
from __future__ import annotations

import json
import math
import os
import re
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
THEME_PATH = ROOT / "config" / "fundamental_themes.json"
UNIVERSE_PATH = ROOT / "stock-universe.json"
SECTOR_CLOSE_PATH = ROOT / "data" / "sector-closes.json"
OUT_PATH = ROOT / "data" / "fundamentals.json"
FIN_PATH = ROOT / "data" / "fin-summary.json"
RESEARCH_PATH = ROOT / "data" / "analyst-research-cache.json"
HIST_PATH = ROOT / "data" / "fundamentals-history.json"
QUARTER_PATH = ROOT / 'data' / 'fin-quarter.json'
BASELINE_PATH = ROOT / 'data' / 'kr-fundamental-baseline.json'
HIST_KEEP = 70
# TOP20 eligibility: estimates must exist and the company must be investable in size.
MIN_MCAP_TOP20 = 1000e8
KST = timezone(timedelta(hours=9))
FIXTURE_DIR = os.environ.get("FUND_FIXTURE_DIR")
WORKERS = int(os.environ.get("FUND_WORKERS", "8"))
# Hard time budget for network collection. Codes not reached in time keep the
# previous day's fundamentals (marked stale) so a slow/throttled source can never
# stall the whole daily workflow.
TIME_BUDGET = float(os.environ.get("FUND_TIME_BUDGET", "900"))
_DEADLINE = [None]
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"

MODEL_VERSION = "fundamental-v4.1-20261226"

# --------------------------------------------------------------------------
# HTTP / fixtures
# --------------------------------------------------------------------------

def _http_json(url: str, referer: str | None = None, tries: int = 3):
    last = None
    for attempt in range(tries):
        if _DEADLINE[0] and time.time() > _DEADLINE[0]:
            raise RuntimeError("time budget exceeded")
        try:
            headers = {"User-Agent": UA, "Accept": "application/json,text/plain,*/*"}
            if referer:
                headers["Referer"] = referer
            with urlopen(Request(url, headers=headers), timeout=12) as r:
                raw = r.read().decode("utf-8", "replace").strip()
            if not raw or raw[0] not in "[{":
                raise ValueError("non-JSON response")
            return json.loads(raw)
        except Exception as exc:  # network hiccups are expected
            last = exc
            time.sleep(0.6 * (attempt + 1))
    raise RuntimeError(f"{url}: {last}")


def _fixture(name: str):
    p = Path(FIXTURE_DIR) / name
    if not p.exists():
        raise FileNotFoundError(name)
    return json.loads(p.read_text(encoding="utf-8"))


def get_naver(code: str, kind: str):
    if FIXTURE_DIR:
        return _fixture(f"{code}_{kind}.json")
    url = (f"https://m.stock.naver.com/api/stock/{code}/integration" if kind == "integration"
           else f"https://m.stock.naver.com/api/stock/{code}/finance/{kind}")
    return _http_json(url, "https://m.stock.naver.com/")


WR_REF = "https://comp.wisereport.co.kr/"


def get_wr_annual(code: str, ymd: str):
    if FIXTURE_DIR:
        return _fixture(f"{code}_wr2.json")
    url = ("https://comp.wisereport.co.kr/company/ajax/c1050001_data.aspx?flag=2"
           f"&cmp_cd={code}&finGubun=MAIN&frq=0&sDT={ymd}&chartType=svg")
    return _http_json(url, WR_REF)


def get_wr_trend(code: str, ymd: str, yymm: str):
    if FIXTURE_DIR:
        try:
            return _fixture(f"{code}_wr4_{yymm}.json")
        except FileNotFoundError:
            alt = sorted(Path(FIXTURE_DIR).glob(f"{code}_wr4_*.json"))
            if not alt:
                raise
            return json.loads(alt[-1].read_text(encoding="utf-8"))
    url = ("https://comp.wisereport.co.kr/company/ajax/c1050001_data.aspx?flag=4"
           f"&cmp_cd={code}&finGubun=MAIN&frq=0&sDT={ymd}&yymm={yymm}&acc_cd=121500&chartType=svg")
    return _http_json(url, WR_REF)


# --------------------------------------------------------------------------
# Parsing
# --------------------------------------------------------------------------

def num(v):
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v) if math.isfinite(v) else None
    s = str(v).strip().replace(",", "").replace("배", "").replace("원", "").replace("%", "")
    if s in ("", "-", "N/A", "NA", "—", "null"):
        return None
    try:
        x = float(s)
        return x if math.isfinite(x) else None
    except ValueError:
        return None


def parse_korean_amount(v):
    """'1조 737억' -> 10737 (억원)."""
    s = str(v or "").replace(",", "").replace(" ", "")
    if not s:
        return None
    total = 0.0
    m = re.search(r"([\d.]+)조", s)
    if m:
        total += float(m.group(1)) * 10000
    m = re.search(r"([\d.]+)억", s)
    if m:
        total += float(m.group(1))
    return total or None


def parse_naver_finance(j):
    info = (j or {}).get("financeInfo") or {}
    cols = []
    for t in info.get("trTitleList") or []:
        key = str(t.get("key") or "")
        if not key:
            continue
        cols.append((key, str(t.get("isConsensus") or "N").upper() == "Y"))
    rows = {}
    for r in info.get("rowList") or []:
        title = str(r.get("title") or "").replace(" ", "")
        cells = r.get("columns") or {}
        rows[title] = {k: num((cells.get(k) or {}).get("value")) for k, _ in cols}

    def g(title, key):
        return (rows.get(title) or {}).get(key)

    out = []
    for key, est in cols:
        yyyy, mm = int(key[:4]), int(key[4:6])
        np_owner = g("지배주주순이익", key)
        out.append({
            "key": key, "year": yyyy, "month": mm, "est": est,
            "rev": g("매출액", key), "op": g("영업이익", key),
            "np": np_owner if np_owner is not None else g("당기순이익", key),
            "opm": g("영업이익률", key), "roe": g("ROE", key),
            "debt": g("부채비율", key), "quick": g("당좌비율", key),
            "eps": g("EPS", key), "bps": g("BPS", key), "dps": g("주당배당금", key),
            "per": g("PER", key), "pbr": g("PBR", key),
        })
    summary = " ".join(
        str(((j or {}).get("corporationSummary") or {}).get(k) or "").strip()
        for k in ("comment1", "comment2", "comment3")
    ).strip()
    return out, summary


def parse_integration(j):
    j = j or {}
    info = {str(x.get("code") or ""): x.get("value") for x in j.get("totalInfos") or []}
    cons = j.get("consensusInfo") or {}
    return {
        "name": j.get("stockName"),
        "per": num(info.get("per")),
        "eps": num(info.get("eps")),
        "pbr": num(info.get("pbr")),
        "bps": num(info.get("bps")),
        "cns_per": num(info.get("cnsPer")),
        "cns_eps": num(info.get("cnsEps")),
        "div_yield": num(info.get("dividendYieldRatio")),
        "dps": num(info.get("dividend")),
        "last_close": num(info.get("lastClosePrice")),
        "marketcap_eok": parse_korean_amount(info.get("marketValue")),
        "foreign_rate": num(info.get("foreignRate")),
        "target": num(cons.get("priceTargetMean")),
        "recomm": num(cons.get("recommMean")),
        "cons_date": cons.get("createDate"),
        "industry_code": j.get("industryCode"),
        "peers": [[str(x.get("itemCode") or ""), str(x.get("stockName") or "")]
                  for x in (j.get("industryCompareInfo") or [])
                  if x.get("itemCode") and x.get("itemCode") != j.get("itemCode")][:6],
    }


def parse_wr_annual(j):
    out = []
    for r in (j or {}).get("JsonData") or []:
        label = str(r.get("YYMM") or "")
        m = re.match(r"(\d{4})\.(\d{2})\((A|E)\)", label)
        if not m:
            continue
        out.append({
            "year": int(m.group(1)), "month": int(m.group(2)), "est": m.group(3) == "E",
            "rev": num(r.get("SALES")), "op": num(r.get("OP")), "np": num(r.get("NP")),
            "eps": num(r.get("EPS")), "bps": num(r.get("BPS")), "per": num(r.get("PER")),
            "pbr": num(r.get("PBR")), "roe": num(r.get("ROE")),
        })
    out.sort(key=lambda x: (x["year"], x["month"]))
    return out


TREND_KEYS = {"610100": "opinion", "121000": "rev", "121500": "op", "122710": "np", "312000": "eps", "211500": "roe"}


def parse_wr_trend(j):
    out = {}
    for r in (j or {}).get("JsonData") or []:
        key = TREND_KEYS.get(str(r.get("ACC_CD") or ""))
        if key:
            out[key] = [num(r.get(f"VAL{i}")) for i in range(1, 6)]  # now, 1W, 1M, 3M, 1Y
    return out


# --------------------------------------------------------------------------
# Metrics
# --------------------------------------------------------------------------

def pct_change(new, old):
    if new is None or old is None or old <= 0:
        return None
    return (new / old - 1) * 100


def growth_with_turnaround(new, old):
    """Percent growth that also understands loss -> profit turnarounds."""
    if new is None or old is None:
        return None
    if old > 0:
        return (new / old - 1) * 100
    if old <= 0 < new:
        return 100.0  # 흑자전환
    if new <= 0 and old <= 0:
        return -50.0 if new < old else 0.0
    return None


def period_end(year: int, month: int) -> date:
    nxt = date(year + (month // 12), month % 12 + 1, 1)
    return nxt - timedelta(days=1)


def months_between(a: date, b: date) -> float:
    return max(0.0, (b - a).days / 30.44)


def q_label(year, month):
    return f"{year}Q{(month + 2) // 3}" + ("" if month in (3, 6, 9, 12) else f"({month:02d})")


def growth_window(rows, asof):
    """Roll the estimate pair on reported results, not on an arbitrary January 1.
    Only a just-ended, still-estimated FY may bridge the reporting lag.
    """
    latest = max((period_end(r['year'], r['month']) for r in rows if not r['est']), default=date.min)
    return [r for r in rows if r['est'] and period_end(r['year'], r['month']) > latest
            and period_end(r['year'], r['month']) >= asof - timedelta(days=120)]


def forward_eps_pair(rows, asof):
    """Consecutive, non-overlapping 12M windows with the same fiscal weights."""
    seq = [r for r in growth_window(rows, asof) if period_end(r['year'], r['month']) >= asof]
    if seq and (period_end(seq[0]['year'], seq[0]['month']) - asof).days > 366:
        return None, None, None, None
    if not seq:
        return None, None, None, None
    a = seq[0]
    by_year = {(r['year'], r['month']): r.get('eps') for r in seq}
    y, mo = a['year'], a['month']
    e0, e1, e2 = [by_year.get((y+i, mo)) for i in range(3)]
    w = min(1., max(0., months_between(asof, period_end(y, mo)) / 12))
    if e0 is None or e1 is None:
        return e0, None, f'{y}E' if e0 is not None else None, None
    front = w*e0 + (1-w)*e1
    label = f'12M Fwd ({y}E {w*100:.0f}% · {y+1}E {100*(1-w):.0f}%)'
    if e2 is None and w < .95:
        return front, None, label, None
    # During the first part of a new FY the outer year may not be available yet.
    nxt = e1 if e2 is None else w*e1 + (1-w)*e2
    basis = f'{y+1}E 근사(비중 95% 이상)' if e2 is None else f'{y+1}E {w*100:.0f}% · {y+2}E {100*(1-w):.0f}%'
    return front, nxt, label, basis


def compute_metrics(raw, price, asof: date):
    annual_n, quarters, integ, wr_annual, trend = (
        raw.get("annual") or [], raw.get("quarter") or [], raw.get("integration") or {},
        raw.get("wr_annual") or [], raw.get("trend") or {})
    m = {}

    # ----- annual actual / estimate sequence (WiseReport has FY+2) -----
    seq = [x for x in wr_annual if any(x.get(k) is not None for k in ("rev", "op", "eps"))]
    if not seq:
        seq = [x for x in annual_n if any(x.get(k) is not None for k in ("rev", "op", "eps"))]
    actual = [x for x in seq if not x["est"]]
    est = growth_window(seq, asof)
    fy0 = est[0] if est else None
    fy1 = est[1] if len(est) > 1 and est[1]['year'] == fy0['year']+1 and est[1]['month'] == fy0['month'] else None
    last_a = actual[-1] if actual else None
    m["fy0"] = f"{fy0['year']}E" if fy0 else None
    m["fy1"] = f"{fy1['year']}E" if fy1 else None

    fwd_eps, _, fwd_basis, _ = forward_eps_pair(seq, asof)
    if fwd_eps is None and integ.get('cns_eps') is not None:
        fwd_eps, fwd_basis = integ['cns_eps'], 'Naver 추정EPS'
    m['fy_month'] = (fy0 or last_a or {}).get('month', 12)
    m['fwd_eps'], m['fwd_basis'] = fwd_eps, fwd_basis
    m["fper"] = price / fwd_eps if (price and fwd_eps and fwd_eps > 0) else None
    m["fwd_eps_negative"] = bool(fwd_eps is not None and fwd_eps <= 0)

    # Consensus growth: next fiscal year vs current fiscal year.
    if fy0 and fy1:
        m["op_growth_fwd"] = growth_with_turnaround(fy1.get("op"), fy0.get("op"))
        m["eps_growth_fwd"] = growth_with_turnaround(fy1.get("eps"), fy0.get("eps"))
        m["sales_growth_fwd"] = pct_change(fy1.get("rev"), fy0.get("rev"))
        m["growth_basis"] = f"{fy1['year']}E vs {fy0['year']}E"
    elif fy0 and last_a and fy0['year'] == last_a['year']+1 and fy0['month'] == last_a['month']:
        m["op_growth_fwd"] = growth_with_turnaround(fy0.get("op"), last_a.get("op"))
        m["eps_growth_fwd"] = growth_with_turnaround(fy0.get("eps"), last_a.get("eps"))
        m["sales_growth_fwd"] = pct_change(fy0.get("rev"), last_a.get("rev"))
        m["growth_basis"] = f"{fy0['year']}E vs {last_a['year']}A"
    else:
        m["op_growth_fwd"] = m["eps_growth_fwd"] = m["sales_growth_fwd"] = None
        m["growth_basis"] = None
    # Legacy actual-to-estimate CAGR for display only, never used to score PEG.
    base_eps = last_a.get("eps") if last_a else None
    tgt = fy1 or fy0
    if base_eps and base_eps > 0 and tgt and tgt.get("eps") and tgt["eps"] > 0:
        yrs = max(1, tgt["year"] - last_a["year"])
        m["eps_cagr"] = ((tgt["eps"] / base_eps) ** (1 / yrs) - 1) * 100
    else:
        m["eps_cagr"] = None
    if len(actual) >= 4 and actual[-4].get("rev") and actual[-1].get("rev") and actual[-4]["rev"] > 0:
        m["sales_cagr3"] = ((actual[-1]["rev"] / actual[-4]["rev"]) ** (1 / 3) - 1) * 100
    else:
        m["sales_cagr3"] = None

    # ----- quarterly (Naver: 5 actual + 1 consensus) -----
    qa = [q for q in quarters if not q["est"] and (q.get("rev") is not None or q.get("op") is not None)]
    qe = [q for q in quarters if q["est"]]
    latest = qa[-1] if qa else None
    yoy = None
    if latest:
        yoy = next((q for q in qa if q["year"] == latest["year"] - 1 and q["month"] == latest["month"]), None)
    m["latest_q"] = q_label(latest["year"], latest["month"]) if latest else None
    # The quarterly ROE on Naver's FnGuide table is already trailing-four-quarter.
    # Never infer it from PBR/PER: end-of-period equity is not average equity.
    m['quarter_roe'] = latest.get('roe') if latest else None
    m["op_yoy_q"] = growth_with_turnaround(latest.get("op"), yoy.get("op")) if (latest and yoy) else None
    m["sales_yoy_q"] = pct_change(latest.get("rev"), yoy.get("rev")) if (latest and yoy) else None
    m["np_yoy_q"] = growth_with_turnaround(latest.get("np"), yoy.get("np")) if (latest and yoy) else None
    if latest and yoy and latest.get("opm") is not None and yoy.get("opm") is not None:
        m["opm_delta"] = latest["opm"] - yoy["opm"]
    else:
        m["opm_delta"] = None
    last4 = qa[-4:]
    if len(last4) == 4 and all(q.get("rev") is not None and q.get("op") is not None for q in last4):
        ttm_rev = sum(q["rev"] for q in last4)
        ttm_op = sum(q["op"] for q in last4)
        m["ttm_rev"], m["ttm_op"] = ttm_rev, ttm_op
        m["ttm_np"] = sum((q.get("np") or 0) for q in last4)
        m["opm_ttm"] = ttm_op / ttm_rev * 100 if ttm_rev > 0 else None
    else:
        m["ttm_rev"] = m["ttm_op"] = m["ttm_np"] = m["opm_ttm"] = None
        if latest and latest.get("opm") is not None:
            m["opm_ttm"] = latest["opm"]
    # Consecutive QoQ operating profit declines
    ops = [q.get("op") for q in qa[-3:]]
    m["op_qoq_down2"] = bool(len(ops) == 3 and None not in ops and ops[2] < ops[1] < ops[0])
    pos_q = sum(1 for q in qa[-4:] if (q.get("op") or 0) > 0)
    pos_a = sum(1 for a in actual[-3:] if (a.get("op") or 0) > 0)
    m["consistency"] = (pos_q + pos_a) / 7 if (qa or actual) else None
    m["profit_quarters"] = f"{pos_q}/{len(qa[-4:])}Q · {pos_a}/{len(actual[-3:])}Y"
    m["next_q"] = q_label(qe[0]["year"], qe[0]["month"]) + "E" if qe else None

    # ----- profitability / stability -----
    roe = None
    if fy0 and fy0.get("roe") is not None:
        roe, m["roe_basis"] = fy0["roe"], f"{fy0['year']}E"
    else:
        a_roe = next((a for a in reversed(annual_n) if not a["est"] and a.get("roe") is not None), None)
        if a_roe:
            roe, m["roe_basis"] = a_roe["roe"], f"{a_roe['year']}A"
    m["roe"] = roe
    # Prefer the latest quarter for balance-sheet ratios
    bs = next((q for q in reversed(qa) if q.get("debt") is not None), None) or \
        next((a for a in reversed(annual_n) if not a["est"] and a.get("debt") is not None), None)
    m["debt_ratio"] = bs.get("debt") if bs else None
    qk = next((q for q in reversed(qa) if q.get("quick") is not None), None) or \
        next((a for a in reversed(annual_n) if not a["est"] and a.get("quick") is not None), None)
    m["quick_ratio"] = qk.get("quick") if qk else None
    bps = integ.get("bps") or (next((q.get("bps") for q in reversed(qa) if q.get("bps")), None))
    m["bps"] = bps
    m["pbr"] = (price / bps) if (price and bps and bps > 0) else integ.get("pbr")
    m["per"] = (price / integ["eps"]) if (price and integ.get("eps") and integ["eps"] > 0) else None
    m["ttm_eps"] = integ.get("eps")
    # derive_value_metrics() computes the matched-window PEG after annual data validation.
    m["div_yield"] = (integ["dps"] / price * 100) if (price and integ.get("dps")) else integ.get("div_yield")
    m["dps"] = integ.get("dps")
    mcap = raw.get("marketcap")
    m["marketcap"] = mcap
    m["psr"] = (mcap / (m["ttm_rev"] * 1e8)) if (mcap and m.get("ttm_rev") and m["ttm_rev"] > 0) else None

    # ----- consensus / revisions -----
    tp = integ.get("target")
    m["target"] = tp
    m["upside"] = (tp / price - 1) * 100 if (tp and price) else None
    m["recomm"] = integ.get("recomm")
    m["cons_date"] = integ.get("cons_date")
    op_t, eps_t = trend.get("op") or [], trend.get("eps") or []

    def rev(series, idx):
        if len(series) > idx and series[0] is not None and series[idx] not in (None, 0):
            base = series[idx]
            if base > 0:
                return (series[0] / base - 1) * 100
            return None
        return None
    m["rev_op_1m"], m["rev_op_3m"] = rev(op_t, 2), rev(op_t, 3)
    m["rev_eps_1m"], m["rev_eps_3m"] = rev(eps_t, 2), rev(eps_t, 3)
    parts = [x for x in (m["rev_op_1m"], m["rev_op_3m"]) if x is not None]
    if not parts:
        parts = [x for x in (m["rev_eps_1m"], m["rev_eps_3m"]) if x is not None]
    m["revision"] = sum(parts) / len(parts) if parts else None
    m["revision_fy"] = m.get("fy1") or m.get("fy0")
    m["has_consensus"] = bool(fwd_eps is not None and (fy0 or fy1))

    tables = {
        "annual": [
            {"p": f"{x['year']}{'E' if x['est'] else 'A'}", "rev": x.get("rev"), "op": x.get("op"),
             "np": x.get("np"), "eps": x.get("eps"), "roe": x.get("roe"),
             "opm": (x["op"] / x["rev"] * 100) if (x.get("op") is not None and x.get("rev")) else None}
            for x in (actual[-3:] + est[:4])
        ],
        "quarters": [
            {"p": q_label(q["year"], q["month"]) + ("E" if q["est"] else ""), "rev": q.get("rev"),
             "op": q.get("op"), "np": q.get("np"), "opm": q.get("opm"), "eps": q.get("eps")}
            for q in (qa[-5:] + qe[:1])
        ],
    }
    return m, tables


# --------------------------------------------------------------------------
# Scoring
# --------------------------------------------------------------------------

def band(x, pts):
    """Piecewise-linear 0..1 score. pts=[(x0,s0),(x1,s1),...] with ascending x."""
    if x is None:
        return None
    if x <= pts[0][0]:
        return pts[0][1]
    for (x0, s0), (x1, s1) in zip(pts, pts[1:]):
        if x <= x1:
            return s0 + (s1 - s0) * (x - x0) / (x1 - x0)
    return pts[-1][1]


BANDS = {
    "op_growth_fwd": [(-30, 0), (0, .35), (10, .55), (20, .7), (40, .85), (80, 1)],
    "op_growth_fwd2": [(-20, 0), (0, .35), (5, .5), (15, .72), (30, .88), (50, 1)],
    "eps_growth_fwd": [(-30, 0), (0, .35), (10, .55), (20, .7), (40, .85), (80, 1)],
    "sales_growth_fwd": [(-15, 0), (0, .3), (5, .5), (10, .65), (20, .82), (40, 1)],
    "op_yoy_q": [(-40, 0), (-10, .2), (0, .38), (15, .6), (30, .75), (60, .9), (100, 1)],
    "np_yoy_q": [(-40, 0), (-10, .2), (0, .38), (15, .6), (30, .75), (60, .9), (100, 1)],
    "roe": [(-10, 0), (0, .15), (5, .35), (10, .55), (15, .72), (20, .85), (30, 1)],
    "opm_ttm": [(-10, 0), (0, .15), (5, .4), (10, .6), (15, .75), (25, .9), (35, 1)],
    "opm_delta": [(-5, 0), (-2, .25), (0, .45), (2, .65), (4, .82), (8, 1)],
    "fper": [(3, 1), (8, .9), (12, .75), (18, .55), (25, .38), (40, .18), (80, 0)],
    "peg": [(.15, 1), (.4, .85), (.7, .70), (1, .55), (1.5, .38), (2.5, .2), (4, 0)],
    "pbr_relative": [(.5, 1), (.75, .75), (1, .5), (1.5, .25), (2.5, 0)],
    "div_yield": [(0, 0), (1, .3), (2, .55), (3, .72), (5, .9), (7, 1)],
    "psr": [(.5, 1), (1, .85), (2, .65), (4, .45), (8, .25), (15, .1), (30, 0)],
    "pbr": [(.3, 1), (.6, .85), (1, .65), (1.5, .45), (2.5, .25), (4, .08), (6, 0)],
    "norm_per": [(3, 1), (6, .85), (10, .65), (15, .45), (25, .2), (40, 0)],
    "revision_3m": [(-15, 0), (-5, .2), (0, .45), (3, .6), (8, .8), (15, 1)],
    "revision_accel": [(-8, 0), (-3, .22), (0, .5), (3, .78), (8, 1)],
    # Target-price upside is capped at +30%: a falling price (and stale targets) inflate it mechanically.
    "upside": [(-10, 0), (0, .2), (10, .5), (20, .8), (30, 1)],
    # Average change of each broker's target over the last 3 months (direction of analyst conviction).
    "target_trend": [(-15, 0), (-5, .2), (0, .45), (5, .7), (10, .85), (20, 1)],
    "debt_ratio": [(30, 1), (60, .85), (100, .65), (150, .45), (200, .25), (300, 0)],
    "quick_ratio": [(50, .1), (80, .35), (100, .55), (150, .8), (200, 1)],
    "consistency": [(0, 0), (1, 1)],
}
# Metrics where "lower is better" when computing sector percentiles.
BANDS['per'] = BANDS['fper']
TTM_GROWTH = {'op_growth_fwd':'ttm_op_yoy', 'sales_growth_fwd':'ttm_sales_yoy', 'eps_growth_fwd':'ttm_np_yoy'}
for _forecast, _actual in TTM_GROWTH.items():
    BANDS[_actual] = BANDS[_forecast]
LOWER_BETTER = {"per", "fper", "peg", "psr", "debt_ratio", "pbr", "norm_per"}
# Metrics blended 50/50 with the percentile inside the stock's own Sector.
RELATIVE = {"opm_ttm", "roe", "fper", "per", "roe_ttm", "op_growth_fwd", "psr", "sales_growth_fwd", "pbr", "norm_per"}

LABELS = {
    "op_growth_fwd": "영업이익 성장(컨센서스)", "op_growth_fwd2": "내후년 영업이익 성장(지속성)",
    "eps_growth_fwd": "EPS 성장(컨센서스)",
    "sales_growth_fwd": "매출 성장(컨센서스)", "op_yoy_q": "최근 분기 영업이익 YoY",
    "np_yoy_q": "최근 분기 순이익 YoY", "roe": "ROE", "opm_ttm": "영업이익률(TTM)",
    "opm_delta": "영업이익률 개선(YoY)", "fper": "12M Forward PER", "peg": "선행 PEG (향후 12개월 대비 다음 12개월)",
    "pbr_relative": "자체 PBR 이력 대비 현재 수준",
    'per': '최근 12개월 PER', 'ttm_np_yoy':'실적 대체 · 순이익 TTM 전년비',
    'ttm_op_yoy':'실적 대체 · 영업이익 TTM 전년비', 'ttm_sales_yoy':'실적 대체 · 매출 TTM 전년비',
    "div_yield": "배당수익률", "psr": "PSR",
    "pbr": "PBR", "norm_per": "정상화 PER(다년 평균 EPS)",
    "revision_3m": "이익 추정치 Revision 3M", "revision_accel": "이익 추정치 1개월 속도차 (3개월 월평균 대비)",
    "revision": "영업이익 추정치 Revision", "upside": "목표주가 상승여력(30% 상한)", "recomm": "투자의견",
    "target_trend": "목표주가 추이(증권사별 3M 변경)",
    "debt_ratio": "부채비율", "quick_ratio": "당좌비율", "consistency": "이익 일관성",
}
GROUPS = {
    "growth": "성장성", "profitability": "수익성", "valuation": "밸류에이션",
    "estimates": "실적 전망·Revision", "stability": "재무안정성",
}
# Estimate block shared by every model: Revision 14 (3M 10 + acceleration 4) + target-price trend 3 + capped upside 3.
# Analyst rating (recomm) is no longer scored: 94% of covered stocks are rated 4.0 (Buy).
# Thin coverage (0~1 broker in 3M) shrinks the whole block halfway toward neutral.
_EST = [("estimates", "revision_3m", 10), ("estimates", "revision_accel", 4),
        ("estimates", "target_trend", 3), ("estimates", "upside", 3)]
_STAB = [("stability", "debt_ratio", 4), ("stability", "quick_ratio", 3), ("stability", "consistency", 3)]
MODELS = {
    "default": {"label": "제조·서비스 표준모델", "items": [
        ("growth", "op_growth_fwd", 9), ("growth", "sales_growth_fwd", 6), ("growth", "op_yoy_q", 6), ("growth", "op_growth_fwd2", 4),
        ("profitability", "roe", 10), ("profitability", "opm_ttm", 6), ("profitability", "opm_delta", 4),
        ("valuation", "fper", 10), ("valuation", "peg", 5),
        ("valuation", "pbr_relative", 7), ("valuation", "div_yield", 3),
        *_EST, *_STAB]},
    "cyclical": {"label": "경기민감 모델 (PBR·정상화 PER·이익 지속성)", "items": [
        ("growth", "op_growth_fwd", 9), ("growth", "sales_growth_fwd", 6), ("growth", "op_yoy_q", 5), ("growth", "op_growth_fwd2", 5),
        ("profitability", "roe", 10), ("profitability", "opm_ttm", 6), ("profitability", "opm_delta", 4),
        ("valuation", "pbr", 9), ("valuation", "norm_per", 8), ("valuation", "fper", 4), ("valuation", "div_yield", 4),
        *_EST, *_STAB]},
    "financial": {"label": "금융·보험 모델 (ROE·PBR·배당)", "items": [
        ("growth", "eps_growth_fwd", 10), ("growth", "np_yoy_q", 6), ("growth", "op_growth_fwd2", 4),
        ("profitability", "roe", 16), ("profitability", "opm_delta", 4),
        ("valuation", "pbr", 7), ("valuation", "pbr_relative", 3), ("valuation", "fper", 8), ("valuation", "div_yield", 12),
        *_EST,
        ("stability", "consistency", 10)]},
    "bio": {"label": "바이오 모델 (매출성장·PSR·현금안정성)", "items": [
        ("growth", "sales_growth_fwd", 12), ("growth", "op_yoy_q", 6), ("growth", "op_growth_fwd", 6), ("growth", "op_growth_fwd2", 4),
        ("profitability", "opm_ttm", 7), ("profitability", "opm_delta", 5), ("profitability", "roe", 5),
        ("valuation", "psr", 7), ("valuation", "fper", 5), ("valuation", "pbr", 3),
        *_EST,
        ("stability", "debt_ratio", 6), ("stability", "quick_ratio", 8), ("stability", "consistency", 6)]},
    "holding": {"label": "지주사 모델 (PBR·배당·ROE)", "items": [
        ("growth", "eps_growth_fwd", 7), ("growth", "op_growth_fwd", 6), ("growth", "op_yoy_q", 5),
        ("profitability", "roe", 12), ("profitability", "opm_ttm", 5),
        ("valuation", "pbr", 7), ("valuation", "pbr_relative", 5), ("valuation", "fper", 6), ("valuation", "div_yield", 12),
        *_EST,
        ("stability", "debt_ratio", 8), ("stability", "consistency", 7)]},
}
for _k, _v in MODELS.items():
    assert sum(w for _, _, w in _v["items"]) == 100, f"model {_k} weights must sum to 100"
# Cyclical sectors: earnings peak when margins look best, so PER/ROE flatter them at the top.
CYCLICAL_SECTORS = {"semi_memory_ai", "materials", "nonferrous", "shipbuilding",
                    "shipping_logistics", "energy_lng_refining", "display_oled", "petrochemical"}
MODEL_BY_SECTOR = {"finance": "financial", "insurance": "financial", "securities": "financial",
                   "reits": "financial", "drug_discovery": "bio", "cdmo": "bio", "bio": "bio",
                   "holding_conglomerate": "holding", **{k: "cyclical" for k in CYCLICAL_SECTORS}}
# Missing data = neutral 50%. Equivalent to rescaling the available items to 100 and then
# pulling the result toward 50 in proportion to the missing weight (coverage shrinkage).
NEUTRAL = 0.5
# Cyclical stocks whose current margin is far above their own recent peak: profitability capped.
# 50% when the cycle already shows fatigue (FY+2 decline or 3M estimate cuts); 75% while estimates
# are still rising and FY+2 still grows (up-cycle confirmed by consensus).
PEAK_CAP = 0.5
PEAK_CAP_RISING = 0.75
EST_KEYS = {"revision_3m", "revision_accel", "target_trend", "upside"}
NON_OPERATING_MODELS = {"financial"}


def peak_cap_for(m):
    if (m.get("revision_3m") or 0) > 0 and (m.get("op_growth_fwd2") is not None and m["op_growth_fwd2"] > 0):
        return PEAK_CAP_RISING
    return PEAK_CAP


def _q_end_from_label(label):
    mm = re.match(r"(\d{4})Q(\d)", str(label or ""))
    if not mm:
        return None
    y, q = int(mm.group(1)), int(mm.group(2))
    return period_end(y, q * 3)


def derive_fin(it, fin_item, research_rows, asof):
    """Cash-flow quality, valuation band, leverage, shareholder return/dilution and analyst
    coverage from data/fin-summary.json + data/analyst-research-cache.json."""
    m = it.get("metrics")
    if m is None:
        return
    price, mcap = it.get("price"), it.get("marketcap")
    f = {}
    if fin_item and fin_item.get("periods"):
        per_, est, rows = fin_item["periods"], fin_item.get("est") or [], fin_item.get("rows") or {}
        idx_a = [i for i, e in enumerate(est) if not e]
        last3 = idx_a[-3:]

        def col(key, idxs):
            vals = rows.get(key) or []
            return [vals[i] if i < len(vals) else None for i in idxs]
        years = [per_[i] for i in last3]
        ocf, npo, fcf, capex = col("ocf", last3), col("np_owner", last3), col("fcf", last3), col("capex", last3)
        npo = [a if a is not None else b for a, b in zip(npo, col("np", last3))]
        f["years"] = years
        f["ocf"], f["np"], f["fcf"], f["capex"] = ocf, npo, fcf, capex
        # Investing / financing cash flow (display only): ocf + icf + fin_cf ~= change in cash
        f["icf"], f["fin_cf"] = col("icf", last3), col("fcf_fin", last3)
        ratios, bad = [], 0
        for o, n in zip(ocf, npo):
            if o is None or n is None or n <= 0:
                ratios.append(None)
                continue
            r = o / n
            ratios.append(round(r, 2))
            if r < 0.5:
                bad += 1
        f["ocf_ni"] = ratios
        f["ocf_ni_bad"] = bad
        f["fcf_neg_years"] = sum(1 for x in fcf if x is not None and x < 0)
        f["fcf_3y"] = sum(x for x in fcf if x is not None) if any(x is not None for x in fcf) else None
        last_fcf = next((x for x in reversed(fcf) if x is not None), None)
        f["fcf_yield"] = (last_fcf * 1e8 / mcap * 100) if (last_fcf is not None and mcap) else None
        # Leverage: interest-bearing debt vs operating profit / equity (latest actual year)
        la = idx_a[-1] if idx_a else None
        if la is not None:
            d = (rows.get("debt_int") or [None] * len(per_))[la]
            op_ = (rows.get("op") or [None] * len(per_))[la]
            if op_ is None:
                op_ = (rows.get("op_reported") or [None] * len(per_))[la]
            eq = (rows.get("equity") or [None] * len(per_))[la]
            f["debt_int"] = d
            f["debt_op"] = (d / op_) if (d is not None and op_ and op_ > 0) else None
            f["debt_equity"] = (d / eq * 100) if (d is not None and eq and eq > 0) else None
            f["payout"] = (rows.get("payout") or [None] * len(per_))[la]
            f["dps"] = (rows.get("dps") or [None] * len(per_))[la]
            f["last_year"] = per_[la]
        # Dilution / buy-back proxy over 3 years. Raw share counts jump on bonus issues and splits,
        # so the scored value uses implied average shares = net income / EPS (EPS is restated
        # for splits and bonus issues); the raw count is kept for display only.
        sh = [x for x in col("shares", idx_a[-4:]) if x]
        f["shares_raw_chg_3y"] = ((sh[-1] / sh[0] - 1) * 100) if len(sh) >= 2 and sh[0] > 0 else None
        imp = []
        for n_, e_ in zip(col("np_owner", idx_a[-4:]), col("eps", idx_a[-4:])):
            imp.append(n_ * 1e8 / e_ if (n_ and e_ and n_ > 0 and e_ > 0) else None)
        imp = [x for x in imp if x]
        f["shares_chg_3y"] = ((imp[-1] / imp[0] - 1) * 100) if len(imp) >= 2 else None
        # Dividend trend (DPS growth over actual years)
        dps_a = [x for x in col("dps", idx_a[-4:]) if x is not None]
        f["dps_trend"] = ((dps_a[-1] / dps_a[0] - 1) * 100) if len(dps_a) >= 2 and dps_a[0] > 0 else None
        # Valuation band from year-end PER/PBR of the actual years (up to 5)
        for key, cur, label in (("per", m.get("fper") or m.get("per"), "fwd" if m.get("fper") else "ttm"),
                                ("pbr", m.get("pbr"), "cur")):
            hist = [x for x in col(key, idx_a[-5:]) if x is not None and x > 0 and (key != "per" or x < 300)]
            if len(hist) >= 3:
                hs = sorted(hist)
                band_ = {"min": hs[0], "med": _median(hs), "max": hs[-1], "n": len(hs), "cur": cur, "basis": label}
                if cur is not None and hs[-1] > hs[0]:
                    band_["pos"] = max(0.0, min(1.0, (cur - hs[0]) / (hs[-1] - hs[0])))
                    band_["vs_med"] = (cur / band_["med"] - 1) * 100 if band_["med"] else None
                f[key + "_band"] = band_
        f["fetched_at"] = fin_item.get("fetched_at")
    it["fin"] = f or None
    # ----- analyst coverage + target-price trend from the 3M research cache -----
    if research_rows is None:  # cache unavailable: unknown coverage, never treat as thin
        for k in ("n_reports_3m", "n_brokers_3m", "tp_up", "tp_down", "tp_revised", "target_trend",
                  "report_mean_target", "last_report"):
            m[k] = None
        research_rows = []
        skip_research = True
    else:
        skip_research = False
    cutoff = (asof - timedelta(days=92)).isoformat()
    rows3 = [r for r in research_rows or [] if cutoff <= str(r.get("date") or "") <= asof.isoformat()]
    brokers = {}
    for r in sorted(rows3, key=lambda r: str(r.get("date") or "")):
        tp = r.get("targetPrice")
        b = str(r.get("broker") or "").strip()
        if b:
            brokers.setdefault(b, [])
            if tp:
                brokers[b].append(float(tp))
    changes = [(v[-1] / v[0] - 1) * 100 for v in brokers.values() if len(v) >= 2 and v[0] > 0]
    if not skip_research:
        m["n_reports_3m"] = len(rows3)
        m["n_brokers_3m"] = len(brokers)
        m["tp_up"] = sum(1 for c in changes if c > 0.5)
        m["tp_down"] = sum(1 for c in changes if c < -0.5)
        m["tp_revised"] = len(changes)
        m["target_trend"] = (sum(changes) / len(changes)) if changes else None
        latest_tps = [v[-1] for v in brokers.values() if v]
        m["report_mean_target"] = (sum(latest_tps) / len(latest_tps)) if latest_tps else None
        m["last_report"] = max((str(r.get("date")) for r in rows3), default=None)
    # ----- next earnings filing deadline (KRX: quarter +45 days, fiscal year-end +90 days) -----
    qe = _q_end_from_label(m.get("latest_q"))
    if qe:
        nq = period_end(qe.year + (1 if qe.month == 12 else 0), 3 if qe.month == 12 else qe.month + 3)
        due = nq + timedelta(days=90 if nq.month == 12 else 45)
        m["next_report_q"] = q_label(nq.year, nq.month)
        m["next_report_due"] = due.isoformat()


def derive_extra(it):
    """Metrics derived from the stored tables so a model change can re-score without re-fetching."""
    m = it.get("metrics")
    if m is None:
        return
    ann = it.get("annual") or []
    act = [a for a in ann if str(a.get("p", "")).endswith("A")]
    est = [a for a in ann if str(a.get("p", "")).endswith("E")]
    # FY+2 operating-profit growth (persistence of the up-cycle)
    m["fy2"], m["op_growth_fwd2"] = None, None
    fy1 = m.get("fy1")
    idx = next((i for i, a in enumerate(est) if a.get("p") == fy1), None) if fy1 else None
    if idx is not None and idx + 1 < len(est) and int(est[idx+1]['p'][:4]) == int(fy1[:4])+1:
        f1, f2 = est[idx], est[idx + 1]
        m["fy2"] = f2.get("p")
        m["op_growth_fwd2"] = growth_with_turnaround(f2.get("op"), f1.get("op"))
    # Margin vs own recent history (last 3 actual years)
    act_opm = [a.get("opm") for a in act if a.get("opm") is not None]
    m["opm_hist_max"] = max(act_opm) if act_opm else None
    fy0_row = next((a for a in est if a.get("p") == m.get("fy0")), None)
    cur = [x for x in (m.get("opm_ttm"), (fy0_row or {}).get("opm")) if x is not None]
    hist = m["opm_hist_max"]
    m["peak_margin"] = bool(hist is not None and cur and max(cur) >= 15 and max(cur) > max(hist, 0) * 1.15 + 3)
    # Normalised (multi-year average) EPS -> PER on mid-cycle earnings
    eps = [a.get("eps") for a in ann if a.get("eps") is not None]
    m["norm_eps"] = sum(eps) / len(eps) if len(eps) >= 4 else None
    m["norm_eps_years"] = len(eps)
    price = it.get("price")
    m["norm_per"] = (price / m["norm_eps"]) if (price and m["norm_eps"] and m["norm_eps"] > 0) else None
    # Revisions split into 3M and 1M (operating profit first, EPS as fallback)
    m["revision_3m"] = m.get("rev_op_3m") if m.get("rev_op_3m") is not None else m.get("rev_eps_3m")
    m["revision_1m"] = m.get("rev_op_1m") if m.get("rev_op_1m") is not None else m.get("rev_eps_1m")
    m["revision_basis"] = "OP" if (m.get("rev_op_3m") is not None or m.get("rev_op_1m") is not None) else (
        "EPS" if (m.get("revision_3m") is not None or m.get("revision_1m") is not None) else None)


def derive_value_metrics(it, asof):
    m, f = it['metrics'], it.get('fin') or {}
    price = it.get('price')
    seq = [dict(year=int(r['p'][:4]), month=m.get('fy_month') or 12, est=True, eps=r.get('eps'))
           for r in it.get('annual') or [] if str(r.get('p', '')).endswith('E')]
    eps, nxt, fwd_label, outer_label = forward_eps_pair(seq, asof)
    if eps is not None and price:
        m.update(fwd_eps=eps, fwd_basis=fwd_label, fwd_eps_negative=eps <= 0,
                 fper=price/eps if eps > 0 else None)
    # No backward-growth fallback, never divide by a loss or reward a tiny EPS base.
    g = pct_change(nxt, eps)
    m['peg_growth_raw'] = g
    m['peg_growth'] = min(g, 40.) if g is not None else None
    m['peg'] = (m['fper']/m['peg_growth'] if m.get('fper') and g is not None and g > 0 else None)
    m['peg_basis'] = (f'다음 12개월({outer_label}) / 선행 12개월' if outer_label else '연속 추정 EPS 부족')
    b = f.get('pbr_band') or {}
    med = b.get('med')
    m['pbr_relative'] = (m['pbr']/med if (b.get('n') or 0) >= 3 and (med or 0) > 0 and (m.get('pbr') or 0) > 0 else None)
    m['pbr_history_n'], m['pbr_history_med'] = b.get('n'), med
    # No-dividend is different from missing. Prefer the latest quote if available.
    if m.get('div_yield') is None and f.get('dps') == 0 and f.get('last_year') in (asof.year, asof.year-1, asof.year-2):
        m['div_yield'], m['div_basis'] = 0., f"{f['last_year']}A DPS 0원"
    # Keep raw 1M and 3M for the sector model; only the stock score uses acceleration.
    m['revision_accel'] = None
    metric = 'op' if m.get('rev_op_3m') is not None else 'eps'
    r1, r3 = m.get('rev_'+metric+'_1m'), m.get('rev_'+metric+'_3m')
    if r1 is not None and r3 is not None and r3 > -100:
        m['revision_accel'] = r1 - ((1+r3/100)**(1/3)-1)*100
    m['rev_score_basis'] = metric.upper()


def fmt_reason(key, m, note=None):
    v = m.get(key)
    if v is None:
        return "데이터 없음 · 중립(50%) 처리"
    if key in ("op_growth_fwd", "eps_growth_fwd", "sales_growth_fwd"):
        return f"{v:+.1f}% · {m.get('growth_basis') or ''}"
    if key == "op_growth_fwd2":
        return f"{v:+.1f}% · {m.get('fy2') or ''} vs {m.get('fy1') or ''}"
    if key in ("op_yoy_q", "np_yoy_q"):
        return f"{v:+.1f}% · {m.get('latest_q') or ''} vs 전년동기"
    if key == "roe":
        return f"{v:.1f}% · {m.get('roe_basis') or ''}"
    if key == "opm_ttm":
        return f"{v:.1f}%"
    if key == "opm_delta":
        return f"{v:+.1f}%p · {m.get('latest_q') or ''} YoY"
    if key == "fper":
        return f"{v:.1f}x · {m.get('fwd_basis') or ''}"
    if key == 'peg':
        cap = ' · 성장률 상한 40%' if (m.get('peg_growth_raw') or 0) > 40 else ''
        return f"{v:.2f} · EPS 성장 {m['peg_growth_raw']:+.1f}%{cap} · {m['peg_basis']}"
    if key == 'pbr_relative':
        return f"{v:.2f}배 · PBR {m['pbr']:.2f} / 최근 {m['pbr_history_n']}개 결산 중앙값 {m['pbr_history_med']:.2f}"
    if key == 'revision_accel':
        return f"{v:+.1f}%p · {m['rev_score_basis']} 최근 1M 변동률 − 3M 월복리 평균"
    if key == 'per':
        return f"{v:.2f}x · 최근 12개월 EPS {m.get('ttm_eps') or 0:,.0f}원 · 선행 PER 미사용"
    if key in TTM_GROWTH.values():
        return f"{v:+.1f}% · {m.get('ttm_basis', '')} · 전망 대신 확정 실적, 중립 대비 차이 50%만 반영"
    if key == "div_yield":
        return f"{v:.2f}%" + (" · " + m["div_basis"] if m.get('div_basis') else '')
    if key in ("psr", "pbr"):
        return f"{v:.2f}x"
    if key == "norm_per":
        return f"{v:.1f}x · {m.get('norm_eps_years') or 0}개년 평균 EPS {m.get('norm_eps') or 0:,.0f}원"
    if key in ("revision_3m", "revision_1m"):
        return f"{v:+.1f}% · {m.get('revision_fy') or ''} {'영업이익' if m.get('rev_score_basis') == 'OP' else 'EPS'} 컨센서스"
    if key == "revision":
        return f"{v:+.1f}%"
    if key == "upside":
        cap = " (30% 상한 적용)" if v > 30 else ""
        return f"{v:+.1f}% · Consensus 목표가 {m.get('target') or 0:,.0f}원{cap}"
    if key == "target_trend":
        return (f"{v:+.1f}% · 3M 내 목표가 변경 증권사 {m.get('tp_revised') or 0}곳 "
                f"(상향 {m.get('tp_up') or 0} · 하향 {m.get('tp_down') or 0})")
    if key == "recomm":
        return f"{v:.2f} / 5"
    if key in ("debt_ratio", "quick_ratio"):
        return f"{v:.0f}%"
    if key == "consistency":
        return f"영업흑자 {m.get('profit_quarters') or ''}"
    return f"{v}"


def percentile(values, x, lower_better=False):
    vals = sorted(v for v in values if v is not None)
    if x is None or len(vals) < 5:
        return None
    below = sum(1 for v in vals if v < x)
    equal = sum(1 for v in vals if v == x)
    p = (below + 0.5 * equal) / len(vals)
    return 1 - p if lower_better else p


def _q_index(label):
    match = re.fullmatch(r'(\d{4})Q([1-4])', str(label))
    return int(match[1])*4 + int(match[2])-1 if match else None


def _close_enough(x, y):
    # DART vs WiseReport: same basis, up to reporting precision / 0.2%.
    return x is not None and y is not None and abs(x-y) <= max(.15, .002*abs(y))


def derive_actuals(it, old, qfile, seed, asof):
    """Use published trailing ROE and comparable, non-overlapping actuals.
    All forward fields stay forward-only. Retain the last eight quarters to roll
    beyond the five-quarter source. Never stitch across accounting basis changes.
    """
    m = it['metrics']
    last = m.get('latest_q')
    m.pop('book_yield', None)
    old_series = (old or {}).get('actual_history') or {}
    observed = [a for a in it.get('quarters') or [] if not a['p'].endswith('E')]
    row = observed[-1] if observed else {}
    anchor = [row.get(k) for k in ('p','rev','op','np','eps')]
    # Anchor only upgrades the legacy snapshot which did not retain quarterly ROE.
    if 'quarter_roe' not in m:
        m['quarter_roe'] = seed.get('roe') if seed.get('anchor') == anchor and last == row.get('p') else None
    use_ttm = not m.get('has_consensus') or not str(m.get('roe_basis') or '').endswith('E')
    m['uses_ttm_roe'] = use_ttm
    m['roe_ttm'] = m.get('quarter_roe') if use_ttm and last and last == row.get('p') else None
    if use_ttm:
        if str(m.get('roe_basis') or '').endswith('A'):
            m['reported_roe'], m['reported_roe_basis'] = m.get('roe'), m.get('roe_basis')
        m['roe'] = m['roe_ttm']
        m['roe_basis'] = f'{last} TTM' if m['roe'] is not None else 'TTM 미확인'
    # Quote EPS is trailing; don't fall back to an older fiscal year's earnings.
    m['per'] = it['price']/m['ttm_eps'] if (m.get('ttm_eps') or 0) > 0 and it.get('price') else None
    for name in TTM_GROWTH.values():
        m[name] = None
    m['ttm_basis'] = None
    n = _q_index(last)
    if n is None or (it.get('quality') or {}).get('state') == 'error':
        if old_series:
            it['actual_history'] = old_series
        else:
            it.pop('actual_history', None)
        return
    if _q_end_from_label(last) > asof:
        if old_series:
            it['actual_history'] = old_series
        return
    # A published five-quarter snapshot is the only source for the latest period.
    # Reuse archived rows for that same period if the current cache is temporarily missing.
    qfile = qfile or {}
    periods, cols = qfile.get('periods') or [], qfile.get('rows') or {}
    # A source with unknown basis or unverified publication date cannot revise the archive.
    try:
        published = date.fromisoformat(str(qfile.get('fetched_at') or '')[:10]) <= asof
    except ValueError:
        published = False
    source_basis = qfile.get('basis') if published else None
    basis = source_basis or old_series.get('basis')
    latest = {}
    if source_basis:
        for i, date_label in enumerate(periods):
            if not re.fullmatch(r'\d{4}/(03|06|09|12)',date_label):
                continue
            label = date_label[:4] + 'Q' + str(int(date_label[-2:])//3)
            if not n-7 <= _q_index(label) <= n:
                continue
            latest[label] = [(cols[k][i] if i < len(cols.get(k) or []) else None) for k in ('rev','op','np')]
    if not basis:
        return
    saved = {r[0]:list(r[1:]) for r in old_series.get('rows',[]) if old_series.get('basis') == basis
             and _q_index(r[0]) is not None and n-7 <= _q_index(r[0]) <= n}
    # Seed only during the initial matched period. The source supplies one complete,
    # filed 8Q series per column; reject stale, gapped or revised overlapping amounts.
    seed_rows = seed.get('rows') or []
    if (not saved and seed.get('basis') == basis and seed.get('filed')
            and seed['filed'] <= asof.isoformat() and len(seed_rows) == 8
            and [_q_index(r[0]) for r in seed_rows] == list(range(n-7,n+1))):
        for i in range(3):
            if all(_close_enough(r[i+1],latest.get(r[0],[None]*3)[i]) for r in seed_rows[-5:]):
                for r in seed_rows[:3]:
                    saved.setdefault(r[0],[None]*3)[i] = r[i+1]
    for i in range(3):
        if any(saved[p][i] is not None and latest[p][i] is not None and not _close_enough(saved[p][i],latest[p][i])
               for p in saved.keys() & latest.keys()):
            for vals in saved.values():
                vals[i] = None
    saved.update(latest)
    # Score the exact same amounts we persist, including on day one after bootstrap.
    saved = round_floats(saved)
    labels = sorted(saved)
    it['actual_history'] = {'basis':basis, 'rows':[[k]+saved[k] for k in labels]}
    if len(labels) != 8 or [_q_index(k) for k in labels] != list(range(n-7,n+1)):
        return
    m['ttm_basis'] = f'{basis} {labels[4]}~{labels[7]} / {labels[0]}~{labels[3]}'
    for i, name in enumerate(('ttm_sales_yoy','ttm_op_yoy','ttm_np_yoy')):
        vals = [saved[k][i] for k in labels]
        if any(x is None or not math.isfinite(x) for x in vals):
            continue
        cur, prior = sum(vals[4:]), sum(vals[:4])
        if prior <= 0:
            continue  # no numeric YoY on a negative or zero base
        m[name] = pct_change(cur, prior)


def metric_value_for_score(key, m):
    """Returns (value, note). value may be the sentinels NEG / NOGROWTH."""
    v = m.get(key)
    if key == "fper":
        if m.get("fwd_eps_negative"):
            return "NEG", None
    if key == 'per' and m.get('ttm_eps') is not None and m['ttm_eps'] <= 0:
        return 'NEG', 'ttm'
    if key == "peg" and v is None and m.get("fper") and m.get("peg_growth") is not None and m["peg_growth"] <= 0:
        return "NOGROWTH", None
    if key == "norm_per" and v is None and m.get("norm_eps") is not None and m["norm_eps"] <= 0:
        return "NEG", None
    return v, None


def score_item(code, m, model_key, peer_values, all_values, fin=None):
    model = MODELS[model_key]
    peak_margin = model_key == "cyclical" and bool(m.get("peak_margin"))
    cap = peak_cap_for(m)
    nb = m.get("n_brokers_3m")
    thin = nb is not None and nb <= 1
    detail, groups = [], {g: {"earned": 0.0, "max": 0.0, "label": GROUPS[g]} for g in GROUPS}
    available = 0.0
    total_w = 0.0
    proxy_weight = 0
    for group, key, weight in model["items"]:
        total_w += weight
        if key == 'fper' and m.get('fper') is None and not m.get('fwd_eps_negative'):
            key = 'per'
        if key in TTM_GROWTH and m.get(key) is None and m.get(TTM_GROWTH[key]) is not None:
            key = TTM_GROWTH[key]
            proxy_weight += weight
        v, note = metric_value_for_score(key, m)
        reason = None
        if v == "NEG":
            s, has = 0.0, True
            reason = {'per':'최근 12개월 EPS 0 이하 · 0점', 'fper':'Forward EPS 0 이하 · 0점',
                      'norm_per':'다년 평균 EPS 0 이하 · 0점'}[key]
        elif v == "NOGROWTH":
            s, has = 0.15, True
            reason = "EPS 성장 없음 · PEG 산출 불가"
        elif v is None:
            s, has = NEUTRAL, False
        else:
            has = True
            s = band(v, BANDS[key])
            if key == 'pbr_relative' and s > .5 and ((m.get('ttm_op') or 0) < 0 or (m.get('roe') or 0) < 0):
                s = .5
                reason = fmt_reason(key, m) + ' · 영업적자 또는 ROE 음수로 할인 가점 제한'
            if key in RELATIVE:
                # Keep observed ROE/PER separate from forward peers, also in the fallback pool.
                pool_key = 'roe_ttm' if key == 'roe' and m.get('uses_ttm_roe') else key
                pool = peer_values.get(pool_key) or []
                p = percentile(pool, v, key in LOWER_BETTER)
                if p is None:
                    p = percentile(all_values.get(pool_key) or [], v, key in LOWER_BETTER)
                if p is not None:
                    s = 0.5 * s + 0.5 * p
            if key == 'pbr' and model_key != 'cyclical' and s > NEUTRAL and (
                    (m.get('ttm_op') or 0) < 0 or (m.get('roe') or 0) < 0 or (m.get('bps') or 0) <= 0):
                s = NEUTRAL
                reason = fmt_reason(key, m) + ' · 손실 또는 양의 BPS 미확인, 저PBR 가점 제한'
            if key in TTM_GROWTH.values():
                s = NEUTRAL + 0.5 * (s - NEUTRAL)
            if peak_margin and key in ("roe", "opm_ttm", "opm_delta") and s > cap:
                s = cap
                why = ("추정치 상향·내후년 성장 지속 → 완화 상한 75%" if cap > PEAK_CAP
                       else "내후년 둔화 또는 추정치 하향 → 상한 50%")
                reason = fmt_reason(key, m) + f" · 최근 3년 최고 마진 {m.get('opm_hist_max') or 0:.0f}% 크게 초과 · {why}"
            if thin and key in EST_KEYS:
                s = NEUTRAL + (s - NEUTRAL) * 0.5
                reason = fmt_reason(key, m) + f" · 3M 커버 증권사 {nb}곳 → 중립 쪽 50% 축소"
        if has:
            available += weight
        earned = round(weight * max(0.0, min(1.0, s)), 2)
        groups[group]["earned"] += earned
        groups[group]["max"] += weight
        detail.append({"group": group, "key": key, "label": LABELS[key], "weight": weight,
                       "earned": earned, "has": has, "reason": reason or fmt_reason(key, m, note)})
    base = sum(d["earned"] for d in detail)
    # ----- Risk penalty (max 15). Estimate cuts / EPS declines are already in the score itself. -----
    pen = []
    if m.get("ttm_op") is not None and m["ttm_op"] < 0:
        pen.append((3 if model_key == "bio" else 6, "최근 4분기 누적 영업적자"))
    if model_key != "financial":
        if m.get("debt_ratio") is not None and m["debt_ratio"] > 300:
            pen.append((4, f"부채비율 {m['debt_ratio']:.0f}% (300% 초과)"))
        if m.get("bps") is not None and m["bps"] <= 0:
            pen.append((4, "자본잠식 우려 (BPS ≤ 0)"))
        if m.get("quick_ratio") is not None and m["quick_ratio"] < 50:
            pen.append((2, f"당좌비율 {m['quick_ratio']:.0f}% (단기 유동성 부담)"))
    if m.get("op_qoq_down2") and (m.get("op_yoy_q") or 0) < 0:
        pen.append((2, "영업이익 2개 분기 연속 감소 + 전년동기 대비 감소"))
    g1, g2 = m.get("op_growth_fwd"), m.get("op_growth_fwd2")
    if model_key == "cyclical" and g1 is not None and g2 is not None and g1 >= 15 and g2 <= g1 / 3 and g2 < 15:
        pen.append((3, f"이익 정점 신호: {m.get('fy2') or 'FY+2'} 영업이익 {g2:+.1f}% (내년 {g1:+.1f}%의 1/3 이하)"))
    fin = fin or {}
    if model_key not in NON_OPERATING_MODELS:
        if (fin.get("ocf_ni_bad") or 0) >= 2:
            pen.append((2, f"이익의 질: 최근 3년 중 {fin['ocf_ni_bad']}년 영업현금흐름 < 순이익의 50%"))
        if (fin.get("fcf_neg_years") or 0) >= 3 and (fin.get("debt_equity") or 0) > 100:
            pen.append((1, f"FCF 3년 연속 적자 + 차입금/자본 {fin['debt_equity']:.0f}%"))
    if fin.get("shares_chg_3y") is not None and fin["shares_chg_3y"] > 10:
        pen.append((2, f"주식 희석: 발행주식수 3년 {fin['shares_chg_3y']:+.1f}%"))
    penalty = min(15, sum(p for p, _ in pen))
    total = max(0.0, base - penalty)
    missing = total_w - available
    # Mechanical missing-component extremes; never an uncertainty interval for returns.
    lo = max(0.0, base - NEUTRAL*missing - penalty)
    hi = min(100., max(0.0, base + (1-NEUTRAL)*missing - penalty))
    coverage = available / total_w if total_w else 0
    status = "OK" if coverage >= 0.6 else ("LOW" if coverage >= 0.4 else "INSUFFICIENT")
    # Compact layout: detail rows = [group, metricKey, weight, earned, hasData(1/0), reason].
    # Labels live once in meta.labels / meta.groups to keep the JSON small.
    out = {
        "total": round(total, 1), "base": round(base, 1), "penalty": penalty,
        "penalties": [[p, l] for p, l in pen],
        "model": model_key,
        "coverage": round(coverage, 2), "status": status,
        'missing_weight': int(missing), 'proxy_weight':proxy_weight,
        'range': [round(lo,1), round(hi,1)] if missing else [round(total,1),round(total,1)],
        "groups": {g: [round(v["earned"], 1), v["max"]] for g, v in groups.items() if v["max"]},
        "detail": [[d["group"], d["key"], d["weight"], d["earned"], 1 if d["has"] else 0, d["reason"]] for d in detail],
    }
    flags = []
    if peak_margin:
        flags.append("peak_margin")
        out["peak_cap"] = cap
    if proxy_weight:
        flags.append('actual_growth')
    if thin:
        flags.append("thin_coverage")
    if flags:
        out["flags"] = flags
    return out


def restore_inputs(items, previous, asof, *, fresh=True):
    """Don't confuse a failed endpoint with genuine lack of coverage.
    Keep annual estimates together; don't mix forecast years or cross a new report.
    Reprice any reused snapshot. Partial failures count even when repaired.
    """
    day, counts = asof.isoformat(), Counter()
    old_day = (previous.get('meta') or {}).get('as_of') or ''
    prior = previous.get('items') or {}
    for code, it in items.items():
        it.pop('trend', None)
        m = it.get('metrics') or {}
        old = prior.get(code) or {}
        om = old.get('metrics') or {}
        oq = old.get('quality') or {}
        if not fresh and it.get('quality'):
            counts['affected'] += 1
            continue
        failures = {':'.join(e.split(':')[:2]) for e in it.get('errors', [])}
        if it.get('stale'):
            failures.add('snapshot')
        same_q = om.get('latest_q') == m.get('latest_q')
        old_actual = [a['p'] for a in (old.get('annual') or []) if a['p'].endswith('A')]
        new_actual = [a['p'] for a in (it.get('annual') or []) if a['p'].endswith('A')]
        same_annual = old_actual[-1:] == new_actual[-1:]
        same_fy = bool(om.get('revision_fy') and om.get('revision_fy') == m.get('revision_fy'))
        if same_q and same_annual and om.get('fy1') and (not m.get('fy1') or
                (om.get('fwd_eps') is not None and m.get('fwd_eps') is None)):
            failures.add('wr:annual')
        if same_fy and same_q and om.get('revision_3m') is not None and all(
                m.get(k) is None for k in ['rev_op_3m','rev_eps_3m','rev_op_1m','rev_eps_1m']):
            failures.add('wr:trend')
        if not failures:
            it.pop('quality', None)
            continue
        counts['affected'] += 1
        for key in failures:
            counts[key] += 1
        # A failed trend fetch for a company with no forecast is not a missing observation.
        if failures <= {'wr:trend','wr:annual'} and om and not m.get('has_consensus') and not om.get('has_consensus') and not it.get('stale'):
            it['quality'] = {'state': 'limited', 'note': '추정치 추이 미수신 · 컨센서스 없음'}
            continue
        origin = oq.get('as_of') or old.get('data_date') or old_day
        age = int(oq.get('sessions', 0)) + int(old_day != day)
        if old_day and old.get('stale') and not oq:
            age += 1
        try:
            elapsed = (asof-date.fromisoformat(origin)).days
        except (ValueError, TypeError):
            elapsed = 999
        # Never under-count the missing weekdays if an entire run was held.
        if 0 <= elapsed <= 7:
            age = max(age, sum((asof - timedelta(days=i)).weekday() < 5 for i in range(elapsed)))
        valid = (om and old_day and old_day <= day and 0 <= elapsed <= 7 and age <= 3
                 and (it.get('price') or 0) > 0 and it.get('price_date') == day
                 and oq.get('state') not in ('error','limited')
                 and (not old.get('errors') or oq.get('state') == 'carry')
                 and same_q and same_annual and (not it.get('stale') or origin[:4] == day[:4]))
        if failures == {'wr:trend'} and valid and same_fy and om.get('revision_3m') is not None:
            for k in ('rev_op_1m','rev_op_3m','rev_eps_1m','rev_eps_3m','revision','revision_fy'):
                m[k] = om.get(k)
            kind = '추정치 변경률'
        elif valid and failures != {'wr:trend'} and (not m.get('fy1') or om.get('fy1') == m.get('fy1')):
            # Entire coherent snapshot when primary annual data were lost. Never
            # retain yesterday's market multiples for a new close.
            for key in ('annual','quarters','summary','data_date'):
                it[key] = old.get(key)
            it['metrics'] = m = dict(om)
            px, cap = it.get('price'), it.get('marketcap')
            if px and old.get('price'):
                for key, base in (('fper','fwd_eps'),('per','ttm_eps'),('pbr','bps')):
                    if (m.get(base) or 0) > 0:
                        m[key] = px / m[base]
                    elif m.get(key):
                        m[key] *= px/old['price']
                if m.get('target'):
                    m['upside'] = (m['target']/px-1)*100
                if m.get('dps') is not None:
                    m['div_yield'] = 100*m['dps']/px
                elif m.get('div_yield') is not None:
                    m['div_yield'] *= old['price']/px
                m['marketcap'] = cap
                if cap and (m.get('ttm_rev') or 0) > 0:
                    m['psr'] = cap/(m['ttm_rev']*1e8)
            kind = '재무·추정 묶음'
        else:
            it['quality'] = {'state':'error', 'note':'수집 오류 · 동일 기준의 정상값 없음, 순위 보류'}
            continue
        it['quality'] = {'state':'carry', 'as_of':origin, 'sessions':age,
                         'note':f'{kind} {origin} 기준 · {age}거래일 이월'}
    return dict(counts)


def batch_unsafe(stats, universe):
    # A broad outage changes the peer distributions even for healthy stocks.
    return stats.get('affected', 0) > universe*.05


def quality_status(it, score):
    q = (it.get('quality') or {}).get('state')
    if q == 'error':
        score['status'] = 'INSUFFICIENT'
        return '수집 오류'
    if q == 'carry':
        return '이월'
    m = it.get('metrics') or {}
    if q == 'limited' or score.get('proxy_weight') or score['coverage'] < .8 or not m.get('has_consensus') or (m.get('n_brokers_3m') or 0) <= 1:
        return '제한'
    return '정상'


def top20_eligibility(it):
    """Eligibility is independent of score rank."""
    m, sc = it.get("metrics") or {}, it.get("score") or {}
    why = []
    if (it.get('quality') or {}).get('state') in ('error', 'carry'):
        why.append('수집 오류 또는 이월 자료')
    if not m.get("has_consensus"):
        why.append("컨센서스 없음")
    elif m.get("revision_3m") is None and m.get("target") is None:
        why.append("추정치 추이·목표가 없음")
    if (it.get("marketcap") or 0) < MIN_MCAP_TOP20:
        why.append(f"시총 {(it.get('marketcap') or 0) / 1e8:,.0f}억 (1,000억 미만)")
    if sc.get("status") != "OK" and sc.get("reliability") != "수집 오류":
        why.append("데이터 Coverage 부족")
    return why


def grade(total, status):
    if status == "INSUFFICIENT":
        return "데이터 부족"
    # Same bands as the page (srFundScoreAttractiveness); calibrated to the score distribution.
    if total >= 85:
        return "Best"
    if total >= 75:
        return "매력"
    if total >= 65:
        return "관심"
    if total >= 55:
        return "중립"
    if total >= 45:
        return "주의"
    if total >= 35:
        return "경고"
    return "위험"


# --------------------------------------------------------------------------
# Main
# --------------------------------------------------------------------------

def round_floats(o, nd=2):
    if isinstance(o, float):
        return round(o, nd) if math.isfinite(o) else None
    if isinstance(o, dict):
        return {k: round_floats(v, nd) for k, v in o.items()}
    if isinstance(o, list):
        return [round_floats(v, nd) for v in o]
    return o


def load_json(p, default=None):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except Exception:
        return default


def collect(code, ymd):
    raw, errors = {}, []
    if _DEADLINE[0] and time.time() > _DEADLINE[0]:
        return code, raw, ["skipped: time budget exceeded"]
    for kind in ("annual", "quarter", "integration"):
        try:
            j = get_naver(code, kind)
            if kind == "integration":
                raw["integration"] = parse_integration(j)
            else:
                rows, summary = parse_naver_finance(j)
                raw[kind] = rows
                if summary and kind == "annual":
                    raw["summary"] = summary
        except Exception as exc:
            errors.append(f"naver:{kind}:{exc}")
    try:
        raw["wr_annual"] = parse_wr_annual(get_wr_annual(code, ymd))
        today = datetime.strptime(ymd, "%Y%m%d").date()
        fut = growth_window([r for r in raw['wr_annual'] if any(r.get(k) is not None for k in ('rev','op','eps'))], today)
        fy1 = fut[1] if len(fut) > 1 and fut[1]['year'] == fut[0]['year']+1 and fut[1]['month'] == fut[0]['month'] else (fut[0] if fut else None)
        if fy1:
            yymm = f"{fy1['year']}{fy1['month']:02d}"
            try:
                raw["trend"] = parse_wr_trend(get_wr_trend(code, ymd, yymm))
            except Exception as exc:
                errors.append(f"wr:trend:{exc}")
    except Exception as exc:
        errors.append(f"wr:annual:{exc}")
    return code, raw, errors


# --------------------------------------------------------------------------
# Sector TOP10 (bottom-up from member fundamentals; prices are display-only)
# --------------------------------------------------------------------------

# Semiconductor value chain is split into six sectors; at most SEMI_CAP of them in TOP10.
SEMI_CHAIN = ["semi_memory_ai", "semi_materials", "semi_parts", "semi_equipment", "pcb_packaging", "it_hardware"]
SEMI_CAP = 3
SECTOR_WEIGHTS = [
    ("revision", "영업이익 Revision 3M(중앙값)", 20),
    ("breadth", "추정치 상향 순비율 1M", 10),
    ("growth1", "합산 영업이익 성장 FY+1", 15),
    ("growth2", "합산 영업이익 성장 FY+2", 10),
    ("val1", "밸류에이션 ① 합산 Fwd PER (경기민감: PBR)", 10),
    ("val2", "밸류에이션 ② PEG (경기민감: 정상화 PER)", 10),
    ("quality", "Fundamental 65점+ 종목 비율", 15),
    ("structural", "구조적 성장(3년 매출 CAGR 중앙값 · 실적)", 10),
]
assert sum(w for _, _, w in SECTOR_WEIGHTS) == 100
SECTOR_MODEL_VERSION = 'sector-v2-20261226'
SECTOR_MISSING = 0.5
SECTOR_MIN_PEG = 3
SECTOR_FULL_N = 6


def _median(vals):
    v = sorted(x for x in vals if x is not None)
    if not v:
        return None
    n = len(v)
    return v[n // 2] if n % 2 else (v[n // 2 - 1] + v[n // 2]) / 2


def _ret(rows, n):
    cl = [r.get("close") for r in rows or [] if r.get("close")]
    return (cl[-1] / cl[-1 - n] - 1) * 100 if len(cl) > n and cl[-1 - n] else None


def _cap_weighted(pairs):
    """Market-cap weighted harmonic mean of a multiple (aggregate PER/PBR)."""
    pairs = [(mc, x) for mc, x in pairs if mc and x and x > 0]
    if not pairs:
        return None
    return sum(mc for mc, _ in pairs) / sum(mc / x for mc, x in pairs)


def _sec_valid(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _sec_positive(value):
    return _sec_valid(value) and value > 0


def _sector_multiple(mem, key):
    pairs = [(it.get('marketcap'), it['metrics'].get(key)) for it in mem]
    valid = [(cap, val) for cap, val in pairs if _sec_positive(cap) and _sec_positive(val)]
    return _cap_weighted(valid), len(valid)


def _sector_peg(mem, turnaround):
    # Use the same issuers and the same forward windows on both sides of PEG.
    # Market cap / P/E estimates attributable earnings at current share count.
    # peg_growth_raw is calculated BEFORE the single-stock PEG cap.
    members = []
    for it in mem:
        m, cap = it['metrics'], it.get('marketcap')
        pe, growth = m.get('fper'), m.get('peg_growth_raw')
        if not (_sec_positive(cap) and _sec_positive(pe) and _sec_valid(growth)):
            continue
        if not str(m.get('fwd_basis') or '').startswith('12M Fwd') or m.get('fwd_eps_negative'):
            continue
        if not str(m.get('peg_basis') or '').startswith('다음 12개월(') or '근사' in str(m['peg_basis']):
            continue  # no annual proxy for the second rolling window
        members.append((cap, cap/pe, growth))
    base = sum(x[1] for x in members)
    pe = sum(x[0] for x in members)/base if base else None
    growth = sum(profit*g for _, profit, g in members)/base if base else None
    n = len(members)
    val = None
    if turnaround:
        status, note = 'turnaround', '합산 영업이익 흑자전환 예상 · 일반 성장률과 비교하지 않고 중립'
    elif n < SECTOR_MIN_PEG:
        status, note = 'missing', '선행·다음 12개월 공통 표본 3개 미만 · 중립'
    elif growth <= 0:
        status, note = 'nonpositive', '공통 표본 순이익 환산 성장률 0% 이하 · 하위 10% 기준 후 표본 보정'
    else:
        val = pe / growth
        status = 'thin' if n < SECTOR_FULL_N else 'ok'
        note = '선행 12개월 PER ÷ 다음 12개월 순이익 환산 성장률(%)'
    if n:
        note += f' · 공통 {n}개: {pe:.2f}배 / {growth:+.2f}%'
    return dict(n_peg=n, peg_pe=pe, peg_growth=growth, peg=val, peg_status=status, peg_note=note)


def _sector_concentration(full, op, years, s0, s1, g1):
    # Absolute changes make the concentration measure bounded even when gains
    # and losses cancel. Exclusion removes the issuer from both comparison years.
    changes = [(abs(op(it, years[1])-op(it, years[0])), it) for it in full]
    den = sum(v for v, _ in changes)
    if not den:
        return None
    amount, lead = min(changes, key=lambda x: (-x[0], x[1]['code']))
    rest = pct_change(s1-op(lead, years[1]), s0-op(lead, years[0]))
    share = 100*amount/den
    warn = share >= 50 or (g1 is not None and (rest is None or abs(rest-g1) >= 20))
    return dict(code=lead['code'], name=lead['name'], share_pct=share,
                ex_growth=rest, warning=warn)


def _sector_label(score):
    if score >= 80:
        return "매우 우호"
    if score >= 70:
        return "우호"
    if score >= 60:
        return "관심"
    if score >= 50:
        return "중립"
    if score >= 40:
        return "둔화"
    if score >= 30:
        return "약세"
    return "회피"


def build_sector_rank(items, sectors, closes, asof_s):
    fy0s = Counter((it.get("metrics") or {}).get("fy0") for it in items.values() if (it.get("metrics") or {}).get("fy0"))
    y0 = fy0s.most_common(1)[0][0] if fy0s else None
    y0n = int(y0[:4]) if y0 else datetime.now(KST).year
    years = [f"{y0n}E", f"{y0n + 1}E", f"{y0n + 2}E"]
    last_a = f"{y0n - 1}A"
    q_items = closes.get("items") or {}

    def op(it, p):
        return next((a.get("op") for a in it.get("annual") or [] if a.get("p") == p), None)

    raw = []
    for s in sectors:
        key = s["key"]
        codes = list(dict.fromkeys(str(c).zfill(6) for c in s.get("codes") or []))
        mem = [items[c] for c in codes if c in items and items[c].get("score") and (items[c].get("quality") or {}).get("state") != "error"]
        ranked = sorted([it for it in mem if it["score"]["status"] != "INSUFFICIENT"],
                        key=lambda it: (-it["score"]["total"], -(it.get("marketcap") or 0)))
        full = [it for it in mem if all(_sec_valid(op(it, p)) for p in years)]
        s0 = sum(op(it, years[0]) for it in full)
        s1 = sum(op(it, years[1]) for it in full)
        s2 = sum(op(it, years[2]) for it in full)
        g1 = (s1 / s0 - 1) * 100 if full and s0 > 0 else None
        g2 = (s2 / s1 - 1) * 100 if full and s1 > 0 else None
        cagr = ((s2 / s0) ** 0.5 - 1) * 100 if full and s0 > 0 and s2 > 0 else None
        fa = [it for it in full if _sec_valid(op(it, last_a))]
        sa, s0a = sum(op(it, last_a) for it in fa), sum(op(it, years[0]) for it in fa)
        g0 = (s0a / sa - 1) * 100 if fa and sa > 0 else None
        turnaround = bool(full and s0 <= 0 < s1)
        rev3 = [(it["metrics"].get("revision_3m")) for it in mem if _sec_valid(it["metrics"].get("revision_3m"))]
        rev1 = [(it["metrics"].get("revision_1m")) for it in mem if _sec_valid(it["metrics"].get("revision_1m"))]
        breadth = (sum(1 for x in rev1 if x > 0.5) - sum(1 for x in rev1 if x < -0.5)) / len(rev1) * 100 if rev1 else None
        cyc = key in CYCLICAL_SECTORS
        agg_pe, n_pe = _sector_multiple(mem, 'fper')
        agg_pbr, n_pbr = _sector_multiple(mem, 'pbr')
        agg_npe, n_npe = _sector_multiple(mem, 'norm_per')
        peg_info = _sector_peg(mem, turnaround)
        concentration = _sector_concentration(full, op, years, s0, s1, g1)
        quality = sum(1 for it in ranked if it["score"]["total"] >= 65) / len(ranked) * 100 if ranked else None
        r20 = _median([_ret((q_items.get(it["code"]) or {}).get("rows"), 20) for it in mem])
        r60 = _median([_ret((q_items.get(it["code"]) or {}).get("rows"), 60) for it in mem])
        raw.append({
            "key": key, "label": s.get("label"), "cyclical": cyc, "semi_chain": key in SEMI_CHAIN,
            # Structural growth is measured, not hand-set: median 3-year actual sales CAGR of members.
            "structural_base": _median([it["metrics"].get("sales_cagr3") for it in mem if _sec_valid(it["metrics"].get("sales_cagr3"))]),
            "n_structural": sum(1 for it in mem if _sec_valid(it["metrics"].get("sales_cagr3"))),
            "structural_manual": s.get("structural_base"),
            "n_members": len(codes), "n_scored": len(mem), "n_ranked": len(ranked), "n_growth": len(full),
            "n_rev": len(rev3), "n_rev1": len(rev1),
            "n_consensus": sum(1 for it in mem if it["metrics"].get("has_consensus")),
            "turnaround": turnaround,
            "rev3m": _median(rev3), "breadth": breadth, "g0": g0, "g1": g1, "g2": g2, "cagr2": cagr,
            "agg_pe": agg_pe, "agg_pbr": agg_pbr, "agg_norm_pe": agg_npe,
            'n_pe': n_pe, 'n_pbr': n_pbr, 'n_norm_pe': n_npe, **peg_info,
            'concentration': concentration,
            "quality": quality, "median_score": _median([it["score"]["total"] for it in ranked]),
            "r20": r20, "r60": r60,
            "reps": [{"code": it["code"], "name": it["name"], "score": it["score"]["total"]} for it in ranked[:3]],
        })

    def pct(vals, v, lower=False):
        vals = [x for x in vals if x is not None]
        if v is None or not vals:
            return None
        below = sum(1 for x in vals if x < v)
        eq = sum(1 for x in vals if x == v)
        p = (below + 0.5 * eq) / len(vals)
        return 1 - p if lower else p

    col = {k: [r[k] for r in raw] for k in ("rev3m", "breadth", "g1", "g2", "agg_pe", "agg_pbr", "agg_norm_pe", "peg", "quality", "structural_base")}
    # Preserve the cross-sector reference pool. No PEG for unmatched or turnaround data.
    for r in raw:
        vals = {
            "revision": (r["rev3m"], pct(col["rev3m"], r["rev3m"]), r["n_rev"]),
            "breadth": (r["breadth"], pct(col["breadth"], r["breadth"]), r["n_rev1"]),
            "growth1": (r["g1"], pct(col["g1"], r["g1"]), r["n_growth"]),
            "growth2": (r["g2"], pct(col["g2"], r["g2"]), r["n_growth"]),
            "quality": (r["quality"], pct(col["quality"], r["quality"]), r["n_ranked"]),
            "structural": (r["structural_base"], pct(col["structural_base"], r["structural_base"]), r["n_structural"]),
        }
        if r["cyclical"]:
            vals["val1"] = (r["agg_pbr"], pct(col["agg_pbr"], r["agg_pbr"], True), r["n_pbr"])
            vals["val2"] = (r["agg_norm_pe"], pct(col["agg_norm_pe"], r["agg_norm_pe"], True), r["n_norm_pe"])
        else:
            vals["val1"] = (r["agg_pe"], pct(col["agg_pe"], r["agg_pe"], True), r["n_pe"])
            peg_p = 0.1 if r['peg_status'] == 'nonpositive' else pct(col['peg'], r['peg'], True)
            vals['val2'] = (r['peg'], peg_p, r['n_peg'])
        factors, total, coverage = {}, 0.0, 0.0
        for k, label, w in SECTOR_WEIGHTS:
            v, p, n = vals[k]
            is_peg = k == 'val2' and not r['cyclical']
            status = 'ok' if n >= SECTOR_FULL_N else 'thin'
            note = ''
            if p is None:
                p, status, note = SECTOR_MISSING, 'missing', '자료 부족 · 중립 50%'
                if k == 'growth1' and r['turnaround']:
                    status, note = 'turnaround', '영업이익 흑자전환 예상 · 중립 50%'
                elif k in ('growth1', 'growth2') and n:
                    note = '비교 기준 합산 영업이익 0 이하 · 중립 50%'
            else:
                coverage += w * n / max(1, r['n_members'])
                p = 0.5 + (p - 0.5) * min(1.0, n / SECTOR_FULL_N)
            if is_peg:
                status, note = r['peg_status'], r['peg_note']
            if k == 'val1':
                label = '합산 PBR' if r['cyclical'] else '합산 선행 PER'
            elif k == 'val2':
                label = '합산 정상화 PER' if r['cyclical'] else '동일 기업 선행 PEG'
            if n < SECTOR_FULL_N and status in ('thin','nonpositive'):
                note = (note+' · ' if note else '') + f'유효 {n}개, 중립 방향 보정'
            pts = w * p
            total += pts
            factors[k] = dict(label=label, value=v, pts=round(pts, 1), max=w, n=n,
                              status=status, note=note)
        # Descriptive data coverage, never an extra reward or a deduction.
        r['coverage_pct'] = round(coverage, 1)
        gaps = [x for x in factors.values() if x['status'] in ('missing', 'turnaround')]
        small = [x for x in factors.values() if x['status'] in ('thin','nonpositive') and x['n'] < SECTOR_FULL_N]
        limited = r['coverage_pct'] < 40 or any(x['n'] < 3 for x in factors.values()) or len(gaps) >= 2
        high = r['coverage_pct'] >= 70 and not small and not gaps
        r['reliability'] = '제한' if limited else '높음' if high else '보통'
        r['reliability_note'] = (f"배점가중 자료 커버리지 {r['coverage_pct']:.1f}% · "
                                 f"소표본 보정 {len(small)}항목 · 중립 처리 {len(gaps)}항목 · 신뢰도는 점수 미반영")
        r["score"] = round(total, 1)
        r["factors"] = factors
        r["earnings_score"] = round(sum(factors[k]["pts"] for k in ("revision", "breadth", "growth1", "growth2")) / 55 * 100, 1)
        r["attractiveness"] = _sector_label(r["score"])
        # Earnings cycle
        peak, peak_sig, rec_sig = False, [], []
        g0, g1, g2, rv = r["g0"], r["g1"], r["g2"], r["rev3m"]
        if g1 is not None and g2 is not None and g1 >= 15 and g2 <= g1 / 3 and g2 < 15:
            peak = True
            peak_sig.append(f"{years[2]} 합산 영업이익 {g2:+.0f}% (FY+1 {g1:+.0f}%의 1/3 이하)")
        if rv is not None and rv < -3 and g1 is not None and g1 >= 15:
            peak_sig.append(f"고성장 중 3M 추정치 {rv:+.1f}% 하향")
        early = bool(g0 is not None and g0 < 0 and g1 is not None and g1 > 10 and rv is not None and rv >= 0)
        if early:
            rec_sig.append(f"{years[0]} 이익 {g0:+.0f}% 감소 후 {years[1]} {g1:+.0f}% 반등 · 추정치 {rv:+.1f}%")
        if early:
            cyc_label = "초기회복"
        elif peak:
            cyc_label = "Peak 경계"
        elif g1 is None:
            cyc_label = "흑자전환 기대" if r.get("turnaround") else "확인 필요"
        elif g1 >= 25 and (g2 or 0) >= 12:
            cyc_label = "고성장"
        elif g1 >= 8:
            cyc_label = "성장"
        elif g1 >= 0:
            cyc_label = "완만"
        elif g1 >= -10:
            cyc_label = "둔화"
        else:
            cyc_label = "침체"
        if rv is not None and cyc_label not in ("확인 필요", "흑자전환 기대"):
            cyc_label += " · 추정↑" if rv > 1 else (" · 추정↓" if rv < -1 else "")
        r.update({"cycle": cyc_label, "peak_warning": peak, "peak_signals": peak_sig,
                  "early_recovery": early, "recovery_signals": rec_sig})
        parts = []
        if rv is not None:
            parts.append(f"Revision 3M {rv:+.1f}%")
        if r["breadth"] is not None:
            parts.append(f"상향 순비율 {r['breadth']:+.0f}%")
        if g1 is not None:
            parts.append(f"OP {years[1][:4]}E {g1:+.0f}%" + (f" · {years[2][:4]}E {g2:+.0f}%" if g2 is not None else ""))
        if r["cyclical"] and r["agg_pbr"]:
            parts.append(f"PBR {r['agg_pbr']:.2f}x" + (f" · 정상화 PER {r['agg_norm_pe']:.1f}x" if r["agg_norm_pe"] else ""))
        elif not r['cyclical'] and r["agg_pe"]:
            parts.append(f"Fwd PER {r['agg_pe']:.1f}x" + (f" · PEG {r['peg']:.2f}" if r["peg"] else ""))
        if r["quality"] is not None:
            parts.append(f"65점+ {r['quality']:.0f}%")
        r["reason"] = " · ".join(parts)

    raw.sort(key=lambda r: (-r["score"], r["key"]))
    top10, semi_n = [], 0
    for i, r in enumerate(raw, 1):
        r["rank"] = i
        r["top10_rank"] = None
        r["capped"] = False
        if len(top10) >= 10:
            continue
        if r["semi_chain"]:
            if semi_n >= SEMI_CAP:
                r["capped"] = True
                continue
            semi_n += 1
        top10.append(r["key"])
        r["top10_rank"] = len(top10)
    return {
        "as_of": asof_s,
        "model_version": SECTOR_MODEL_VERSION,
        "years": years,
        "method": "Sector 투자점수 100 = 영업이익 Revision 3M 20 + 추정치 상향 순비율 10 + 합산 영업이익 성장 FY+1 15 + FY+2 10 "
                  "+ 밸류에이션 20(합산 Fwd PER·PEG / 경기민감은 PBR·정상화 PER) + Fundamental 65점+ 종목 비율 15 + 구조적 성장 10(소속 종목 3년 매출 CAGR 중앙값, 실적 기준). "
                  f"각 항목은 {len(sectors)}개 Sector 내 백분위로 환산하고, 데이터 종목 수가 6개 미만이면 중립 쪽으로 축소합니다. "
                  "일반 PEG는 동일 기업의 선행 PER / 다음 12개월 환산 순이익 성장률(%). 흑자전환·공통 3개 미만·결측은 중립 50%. "
                  "자료 신뢰도: 배점가중 커버리지 40% 미만 또는 3개 미만 항목 존재 또는 중립 처리 2개 이상은 제한, "
                  "70% 이상이고 전 항목 6개 이상 산출 시 높음, 나머지 보통. 주가 수익률(20D/60D)은 참고용이며 점수에 넣지 않습니다.",
        "weights": [[k, label, w] for k, label, w in SECTOR_WEIGHTS],
        "semi_chain": SEMI_CHAIN, "semi_cap": SEMI_CAP,
        "top10": top10,
        "rows": raw,
    }


# --------------------------------------------------------------------------
# Main
# --------------------------------------------------------------------------

def _collected_after_close(asof_s, ts):
    """A collection dated as_of is final only if it ran after that day's KRX close (15:30 KST).
    An intraday run (e.g. a delayed schedule at 13:30) must not block the post-close refresh."""
    try:
        t = datetime.fromisoformat(str(ts)).astimezone(KST)
        close_dt = datetime.strptime(asof_s, "%Y-%m-%d").replace(hour=15, minute=40, tzinfo=KST)
        return t >= close_dt
    except Exception:
        return False


def main():
    themes = load_json(THEME_PATH, {}) or {}
    universe = load_json(UNIVERSE_PATH, {}) or {}
    closes = load_json(SECTOR_CLOSE_PATH, {}) or {}
    previous = load_json(OUT_PATH, {}) or {}
    prev_items = previous.get("items") or {}

    sectors = themes.get("sectors") or []
    uni = {x.get("code"): x for x in universe.get("items") or []}
    asof_s = closes.get("as_of") or universe.get("as_of") or datetime.now(KST).strftime("%Y-%m-%d")
    asof = datetime.strptime(asof_s, "%Y-%m-%d").date()
    ymd = asof.strftime("%Y%m%d")

    code_sectors, primary = {}, {}
    for s in sectors:
        seeds = {str(c).zfill(6) for c in (s.get("seed_codes") or [])}
        for c in s.get("codes") or []:
            c = str(c).zfill(6)
            code_sectors.setdefault(c, []).append(s["key"])
            if c in seeds and c not in primary:
                primary[c] = s["key"]
    for c, keys in code_sectors.items():
        preferred = (themes.get('primary_overrides') or {}).get(c)
        if preferred in keys:
            primary[c] = preferred
        primary.setdefault(c, keys[0])
    codes = sorted(code_sectors)
    print(f"Fundamental universe: {len(codes)} codes in {len(sectors)} sectors · as_of {asof_s}")

    # Financials/consensus are collected once per trading day. Later runs on the same
    # trading date (20:30 / next 07:00) reuse the file instead of hitting Naver/WiseReport
    # again. Set FUND_FORCE=1 to force a full re-collection. If only the scoring model
    # changed, the stored metrics are re-scored without any network calls.
    prev_meta = previous.get("meta") or {}
    prev_ts = prev_meta.get("collected_at") or prev_meta.get("generated_at")
    same_day = (not FIXTURE_DIR and os.environ.get("FUND_FORCE") != "1"
                and prev_meta.get("as_of") == asof_s
                and _collected_after_close(asof_s, prev_ts)
                and set(codes) <= set(prev_items)
                and not prev_meta.get('stale')
                and int(prev_meta.get("collected") or 0) >= 0.9 * max(1, int(prev_meta.get("universe") or 0)))
    if os.environ.get('FUND_RESCORE_ONLY') == '1':
        if not prev_items or prev_meta.get('as_of') != asof_s or set(codes)-set(prev_items)-set(prev_meta.get('failed') or []):
            raise RuntimeError('Offline rescore requires the same session and recorded universe')
        same_day = True
    membership_ok = (set(codes) == set(prev_items) and
                     set(previous.get('sectors') or {}) == {s['key'] for s in sectors} and
                     all(prev_items[c].get('sectors') == code_sectors[c] and
                         prev_items[c].get('primary_sector') == primary[c] for c in codes) and
                     all(previous['sectors'][s['key']].get('label') == s['label'] for s in sectors))
    fin_timestamp = (load_json(FIN_PATH, {}).get('meta') or {}).get('generated_at')
    quarter_timestamp = (load_json(QUARTER_PATH, {}).get('meta') or {}).get('generated_at')
    fin_unchanged = (fin_timestamp == (prev_meta.get('fin_summary') or {}).get('generated_at')
                     and quarter_timestamp == prev_meta.get('fin_quarter_at'))
    if (same_day and membership_ok and fin_unchanged and prev_meta.get('model_version') == MODEL_VERSION
            and (previous.get('sector_rank') or {}).get('model_version') == SECTOR_MODEL_VERSION
            and os.environ.get('FUND_RESCORE_ONLY') != '1'):
        print(f"fundamentals.json already collected for {asof_s} at {prev_meta.get('generated_at')}; skip (FUND_FORCE=1 to force)")
        return 0

    if same_day:
        print('Re-scoring the same market session with current membership, financial summary and models')
        items = {}
        for c in codes:
            if c not in prev_items:
                continue
            it = dict(prev_items[c])
            it["sectors"], it["primary_sector"] = code_sectors[c], primary[c]
            items[c] = it
        fetch_fail = list(prev_meta.get("failed") or [])
        stale = list(prev_meta.get("stale") or [])
        collected_at = prev_meta.get("collected_at") or prev_meta.get("generated_at")
    else:
        t0 = time.time()
        if not FIXTURE_DIR:
            _DEADLINE[0] = t0 + TIME_BUDGET
        # On a same-session expansion, preserve verified observations and fetch the delta only.
        reusable = (not FIXTURE_DIR and os.environ.get('FUND_FORCE') != '1' and
                    prev_meta.get('as_of') == asof_s and _collected_after_close(asof_s, prev_ts))
        cached = {c for c in codes if reusable and c in prev_items and
                  prev_items[c].get('data_date') == asof_s and not prev_items[c].get('stale') and not prev_items[c].get('errors') and not prev_items[c].get('quality') and
                  prev_items[c].get('metrics')}
        pending = sorted((c for c in codes if c not in cached),
                         key=lambda c: ((prev_items.get(c) or {}).get('data_date') or '', c))
        print(f'Keeping {len(cached)} same-session fundamentals, collecting {len(pending)}')
        with ThreadPoolExecutor(max_workers=WORKERS) as ex:
            results = list(ex.map(lambda c: collect(c, ymd), pending))
        print(f"Collected in {time.time()-t0:.0f}s")
        collected_at = datetime.now(KST).isoformat(timespec="seconds")

        items, fetch_fail, stale = {}, [], []
        for c in sorted(cached):
            items[c] = dict(prev_items[c], sectors=code_sectors[c], primary_sector=primary[c])
        for code, raw, errors in results:
            u = uni.get(code) or {}
            q = (closes.get("items") or {}).get(code) or {}
            price, price_date, price_src = None, None, None
            if q.get("close") and q.get("date") == asof_s:
                price, price_date, price_src = float(q["close"]), q["date"], "KRX 일봉 종가"
            elif u.get("close") and u.get("close_date") == asof_s:
                price, price_date, price_src = float(u["close"]), u["close_date"], "KRX 일봉 종가"
            elif u.get("reference_close"):
                price, price_date, price_src = float(u["reference_close"]), asof_s, "네이버 시세(참고)"
            elif (raw.get("integration") or {}).get("last_close"):
                price, price_date, price_src = raw["integration"]["last_close"], None, "네이버 전일종가(참고)"
            naver_ok = bool(raw.get("annual") or raw.get("quarter"))
            if not naver_ok:
                fetch_fail.append(code)
                if code in prev_items:
                    old = dict(prev_items[code], errors=errors[:3])
                    old['marketcap'] = u.get('marketcap') or old.get('marketcap')
                    old["stale"] = True
                    old["sectors"], old["primary_sector"] = code_sectors[code], primary[code]
                    if price is not None and price_date:
                        # keep yesterday's financials but show today's KRX close
                        old.update({"price": price, "price_date": price_date, "price_source": price_src})
                    items[code] = old
                    stale.append(code)
                continue
            raw["marketcap"] = u.get("marketcap") or (
                (raw.get("integration") or {}).get("marketcap_eok") or 0) * 1e8 or None
            metrics, tables = compute_metrics(raw, price, asof)
            name = u.get("name") or (raw.get("integration") or {}).get("name") or code
            items[code] = {
                "code": code, "name": name, "market": u.get("market") or "",
                "sectors": code_sectors[code], "primary_sector": primary[code],
                "price": price, "price_date": price_date, "price_source": price_src,
                "marketcap": raw.get("marketcap"),
                "summary": (raw.get("summary") or "")[:420],
                "peers_naver": (raw.get("integration") or {}).get("peers") or (prev_items.get(code) or {}).get("peers_naver") or [],
                "metrics": metrics, "annual": tables["annual"], "quarters": tables["quarters"],
                "data_date": asof_s,
            }
            if errors:
                items[code]["errors"] = errors[:3]

        ok_ratio = (len(codes) - len(fetch_fail)) / max(1, len(codes))
        if ok_ratio < 0.5 and prev_items:
            raise RuntimeError(f'Only {ok_ratio:.0%} collected; keeping previous fundamentals.json')

    # A rescore may have fewer companies than the target universe (unsupported listings).
    # It must never request a new quote or replace the recorded trading date.
    repair_source = load_json(os.environ['FUND_PREVIOUS_SNAPSHOT'], {}) if os.environ.get('FUND_PREVIOUS_SNAPSHOT') else ({} if same_day else previous)
    if repair_source and (repair_source.get('meta') or {}).get('as_of', '') > asof_s:
        raise ValueError('Future snapshot is not allowed')
    incidents = restore_inputs(items, repair_source, asof, fresh=not same_day)
    incidents['missing'] = len(codes) - len(items)
    incidents['affected'] = incidents.get('affected', 0) + incidents['missing']
    if batch_unsafe(incidents, len(codes)):
        raise RuntimeError(f'Fundamental batch held: {incidents}; previous data and history preserved')

    # ----- price basis: a run before the 15:30 close carries intraday prices, not closes -----
    price_basis = "close" if _collected_after_close(asof_s, collected_at) else "intraday"
    if price_basis == "intraday":
        hhmm = str(collected_at)[11:16]
        for it in items.values():
            if it.get("price_date") == asof_s and str(it.get("price_source") or "").startswith("KRX"):
                it["price_source"] = f"KRX 장중 시세({hhmm} 수집)"

    # ----- external annual summary (cash flow, band, leverage) + 3M analyst research -----
    fin_all = (load_json(FIN_PATH, {}) or {}).get("items") or {}
    research = load_json(RESEARCH_PATH, None)
    research_items = (research or {}).get("items") if research else None

    quarters_all = (load_json(QUARTER_PATH, {}) or {}).get('items') or {}
    baseline = load_json(BASELINE_PATH, {}) or {}
    base_items = (baseline.get('items') or {}) if (baseline.get('meta') or {}).get('as_of') == asof_s else {}
    # ----- derived metrics + scoring with sector-relative percentiles -----
    for code, it in items.items():
        derive_actuals(it, prev_items.get(code), quarters_all.get(code), base_items.get(code) or {}, asof)
        derive_extra(it)
        derive_fin(it, fin_all.get(code), None if research_items is None else (research_items.get(code) or []), asof)
        derive_value_metrics(it, asof)
    rel_keys = list(RELATIVE)
    peers, everything = {}, {k: [] for k in rel_keys}
    for code, it in items.items():
        m = it.get("metrics")
        if not m or (it.get('quality') or {}).get('state') == 'error':
            continue
        p = peers.setdefault(it["primary_sector"], {k: [] for k in rel_keys})
        for k in rel_keys:
            v = m.get(k)
            if k == 'roe' and m.get('uses_ttm_roe'):
                continue
            if k == 'per' and (m.get('ttm_eps') or 0) <= 0:
                continue
            if k == "fper" and m.get("fwd_eps_negative"):
                v = None
            if v is not None:
                p[k].append(v)
                everything[k].append(v)
    for code, it in items.items():
        if not it.get("metrics"):
            continue
        model_key = MODEL_BY_SECTOR.get(it["primary_sector"], "default")
        sc = score_item(code, it["metrics"], model_key, peers.get(it["primary_sector"], {}), everything, it.get("fin"))
        sc['reliability'] = quality_status(it, sc)
        sc["grade"] = grade(sc["total"], sc["status"])
        it["score"] = sc
        why = top20_eligibility(it)
        sc["eligible"] = not why
        if why:
            sc["excluded"] = why

    # Pure scores for ranking. Only the separate research list uses eligibility.
    def rank_key(c):
        it = items[c]
        return (-(it["score"]["total"]), -(it.get("marketcap") or 0), c)

    sector_out = {}
    for s in sectors:
        members = [str(c).zfill(6) for c in s.get("codes") or []]
        scored = [c for c in members if c in items and items[c].get("score")]
        ranked = sorted([c for c in scored if items[c]["score"]["status"] != "INSUFFICIENT"], key=rank_key)
        insufficient = [c for c in scored if items[c]["score"]["status"] == "INSUFFICIENT"]

        def med(key):
            vals = sorted(items[c]["metrics"].get(key) for c in scored if items[c]["metrics"].get(key) is not None)
            return vals[len(vals) // 2] if vals else None
        sector_out[s["key"]] = {
            "label": s.get("label"), "count": len(members), "scored": len(ranked),
            "ranked": ranked, "insufficient": insufficient,
            "median": {"fper": med("fper"), "roe": med("roe"), "opm_ttm": med("opm_ttm"),
                       "op_growth_fwd": med("op_growth_fwd"), "revision": med("revision_3m")},
            "avg_top5": round(sum(items[c]["score"]["total"] for c in ranked[:5]) / max(1, len(ranked[:5])), 1),
        }
    all_ranked = sorted([c for c, it in items.items() if it.get("score") and it["score"]["status"] != "INSUFFICIENT"], key=rank_key)
    picks = [c for c in all_ranked if items[c]['score']['eligible']]
    pick_position = {c: i+1 for i,c in enumerate(picks)}
    sector_rank = build_sector_rank(items, sectors, closes, asof_s)

    # ----- score history: daily [score, overall rank] for trend / new-entry badges -----
    hist = load_json(HIST_PATH, {}) or {}
    by_date = hist.get("by_date") or {}
    today = {c: [items[c]["score"]["total"], i + 1] for i, c in enumerate(all_ranked)}
    # Preserve legacy history, but never present a methodology change as daily alpha.
    versions = dict(hist.get('version_by_date') or {})
    legacy = (hist.get('meta') or {}).get('model_version', 'legacy')
    for d in by_date:
        versions.setdefault(d, legacy)
    past_dates = sorted(d for d in by_date if d < asof_s and versions[d] == MODEL_VERSION)
    prev_d = past_dates[-1] if past_dates else None
    # Per-sector pairs: [investment score, earnings momentum]. Use the last
    # completed session, never another run from the same trading date.
    sector_days = hist.get("sector_by_date") or {}
    sector_versions = dict(hist.get('sector_version_by_date') or {})
    for d in sector_days:
        sector_versions.setdefault(d, 'legacy')
    if (prev_d and prev_d not in sector_days and prev_meta.get("price_basis") == "close"
            and (previous.get("sector_rank") or {}).get("as_of") == prev_d):
        sector_versions[prev_d] = previous['sector_rank'].get('model_version', 'legacy')
        sector_days[prev_d] = {r["key"]: [r.get("score"), r.get("earnings_score")]
                               for r in previous["sector_rank"].get("rows", [])}
    sector_prev = prev_d if prev_d and sector_versions.get(prev_d) == SECTOR_MODEL_VERSION else None
    sector_rank["previous"] = {"as_of": sector_prev, "scores": sector_days.get(sector_prev, {})}
    if price_basis == "close":
        sector_versions[asof_s] = SECTOR_MODEL_VERSION
        sector_days[asof_s] = {r["key"]: [r["score"], r["earnings_score"]]
                               for r in sector_rank["rows"]}
    month_ago = (asof - timedelta(days=28)).isoformat()
    base_d = next((d for d in reversed(past_dates) if d <= month_ago), None)
    for c, (sc_, rk) in today.items():
        tr = {'rank': rk, 'recommendation_rank': pick_position.get(c)}
        for tag, d in (("1d", prev_d), ("4w", base_d)):
            old = (by_date.get(d) or {}).get(c) if d else None
            if old:
                tr["d_score_" + tag] = round(sc_ - old[0], 1)
                tr["prev_rank_" + tag] = old[1]
                tr["date_" + tag] = d
        tr["new_top20"] = bool(prev_d and rk <= 20 and (tr.get("prev_rank_1d") or 999) > 20)
        items[c]["trend"] = tr
    if price_basis == "close":
        versions[asof_s] = MODEL_VERSION
        by_date[asof_s] = today
        keep = sorted(by_date)[-HIST_KEEP:]
        HIST_PATH.write_text(json.dumps({"meta": {"updated_at": datetime.now(KST).isoformat(timespec="seconds"),
                                                   "note": "일별 [Fundamental 점수, 전체 순위] · 장마감 후 수집분만 기록",
                                                   "model_version": MODEL_VERSION},
                                          'version_by_date': {d: versions[d] for d in keep},
                                          "sector_version_by_date": {d: sector_versions[d] for d in keep if d in sector_days},
                                          "sector_by_date": {d: sector_days[d] for d in keep if d in sector_days},
                                          "by_date": {d: by_date[d] for d in keep}},
                                         ensure_ascii=False, separators=(",", ":")), encoding="utf-8")

    cons_cov = sum(1 for it in items.values() if (it.get("metrics") or {}).get("has_consensus"))
    rev_cov = sum(1 for it in items.values() if (it.get("metrics") or {}).get("revision_3m") is not None)
    out = {
        "meta": {
            "as_of": asof_s,
            "generated_at": datetime.now(KST).isoformat(timespec="seconds"),
            "collected_at": collected_at,
            "price_basis": price_basis,
            "history_dates": {"prev": prev_d, "base_4w": base_d},
            "history_basis": "같은 산식의 종가끼리만 비교 · 4주는 실제 28일 이상 경과 시 표시",
            'top20_rule': '종합 순위는 점수순(동점은 시총·코드순). 추천 TOP20은 컨센서스와 추정 추이 또는 목표가, 시총 1,000억원 이상, 커버리지 60% 이상, 오류·이월 없는 종목만 추립니다.',
            'incidents': incidents,
            'carried': sum((it.get('quality') or {}).get('state')=='carry' for it in items.values()),
            "fin_summary": {"generated_at": ((load_json(FIN_PATH, {}) or {}).get("meta") or {}).get("generated_at"),
                            "coverage": sum(1 for it in items.values() if it.get("fin"))},
            'fin_quarter_at': quarter_timestamp,
            'actual_history_fields': ['period','revenue','operating_profit','net_income'],
            "research_coverage": sum(1 for it in items.values() if (it.get("metrics") or {}).get("n_brokers_3m")),
            "model_version": MODEL_VERSION,
            "universe": len(codes), "collected": len(codes) - len(fetch_fail),
            "stale": stale, "failed": fetch_fail[:50],
            "scored": len(all_ranked), "consensus_coverage": cons_cov, "revision_coverage": rev_cov,
            "sources": [
                "Naver Stock 재무(연간·분기)·투자지표·목표주가 Consensus",
                "WiseReport(FnGuide) 연간 실적·컨센서스(FY0E~FY2E)·추정치 추이(1W/1M/3M/1Y)",
                "KRX 일봉 종가(data/sector-closes.json)",
                "WiseReport(FnGuide) 주요재무정보(현금흐름·CAPEX·FCF·이자발생부채·PER/PBR 5년·배당성향·발행주식수, data/fin-summary.json)",
                'Naver Stock 분기 ROE(직전 4분기), WiseReport 분기 실적 및 KRXVIZ DART 정기보고서 8분기 대조(krxviz.com/earnings/{code})',
                "Naver Stock Research 3개월 리포트(커버 증권사 수·증권사별 목표가 변경, data/analyst-research-cache.json)",
            ],
            'method': 'v4.1 · 코스피·코스닥 공통. 표준 성장성 25 + 수익성 20 + 밸류 25 + 실적 전망 20 + 안정성 10 − 위험감점 최대 15. 업종별 배점은 아래 참조. '
                      '이익수익률(ROE/PBR) 중복 채점을 없애고 PBR 또는 자기 과거 결산 PBR 중앙값(3~5개년) 대비 수준으로 대체. 지주사는 PBR 7·상대 PBR 5·PER 6·배당 12. '
                      '미커버는 최근 4분기(TTM) ROE·PER 사용. 실제 EPS 0 이하는 PER 0점, 확인 안 된 값은 중립. '
                      '전망 성장률이 비면 8개 연속 확정 분기로 매출·영업이익·순이익(예상 EPS 대신) 전년비를 계산해 중립 대비 차이만 50% 반영. 추정·추천 자격은 별도. '
                      'PEG 성장 상한 40%, 3개월 추정치 변화 및 1개월 가속도 반영. 증권사 1곳 이하는 전망을 중립 쪽으로 절반 축소. '
                      '결측은 배점 절반. 범위는 결측만 0~만점으로 가정한 점수이며 예측구간이 아닙니다. 이월은 3거래일 이내·추천 제외, 복원 불가나 커버리지 40% 미만은 순위 보류.',
            "models": {k: {"label": v["label"], "weights": [[GROUPS[g], LABELS[key], w] for g, key, w in v["items"]]} for k, v in MODELS.items()},
            "grade_rule": "85+ Best · 75+ 매력 · 65+ 관심 · 55+ 중립 · 45+ 주의 · 35+ 경고 · 35 미만 위험",
            "labels": LABELS, "groups": GROUPS,
        },
        "sectors": sector_out,
        "sector_rank": sector_rank,
        "overall": all_ranked[:100], "recommendations": picks[:20],
        "items": items,
    }
    out = round_floats(out)
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(json.dumps({k: out["meta"][k] for k in ("as_of", "universe", "collected", "scored", "consensus_coverage", "revision_coverage")}, ensure_ascii=False))
    if all_ranked:
        top = items[all_ranked[0]]
        print(f"Overall #1: {top['name']} {top['score']['total']}")
    print("Sector TOP10: " + " > ".join(f"{r['label']} {r['score']}" for r in sorted(
        [r for r in sector_rank["rows"] if r["top10_rank"]], key=lambda r: r["top10_rank"])))
    return 0


if __name__ == "__main__":
    sys.exit(main())
