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

Score = 100-point sector-aware Fundamental model
  Growth · Profitability · Valuation · Estimate revision · Financial stability
  - Risk penalty (max 15). No chart, technical, or short-term flow inputs.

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
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
THEME_PATH = ROOT / "config" / "fundamental_themes.json"
UNIVERSE_PATH = ROOT / "stock-universe.json"
SECTOR_CLOSE_PATH = ROOT / "data" / "sector-closes.json"
OUT_PATH = ROOT / "data" / "fundamentals.json"
KST = timezone(timedelta(hours=9))
FIXTURE_DIR = os.environ.get("FUND_FIXTURE_DIR")
WORKERS = int(os.environ.get("FUND_WORKERS", "8"))
# Hard time budget for network collection. Codes not reached in time keep the
# previous day's fundamentals (marked stale) so a slow/throttled source can never
# stall the whole daily workflow.
TIME_BUDGET = float(os.environ.get("FUND_TIME_BUDGET", "900"))
_DEADLINE = [None]
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"

MODEL_VERSION = "fundamental-v2-20261210"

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
    est = [x for x in seq if x["est"] and period_end(x["year"], x["month"]) >= asof]
    fy0 = est[0] if est else None
    fy1 = est[1] if len(est) > 1 else None
    last_a = actual[-1] if actual else None
    m["fy0"] = f"{fy0['year']}E" if fy0 else None
    m["fy1"] = f"{fy1['year']}E" if fy1 else None

    # ----- 12M forward EPS (time-weighted FY0/FY1 blend) -----
    fwd_eps, fwd_basis = None, None
    if fy0 and fy1 and fy0.get("eps") is not None and fy1.get("eps") is not None:
        w0 = min(1.0, months_between(asof, period_end(fy0["year"], fy0["month"])) / 12)
        fwd_eps = w0 * fy0["eps"] + (1 - w0) * fy1["eps"]
        fwd_basis = f"12M Fwd ({fy0['year']}E {w0*100:.0f}% · {fy1['year']}E {100-w0*100:.0f}%)"
    elif fy0 and fy0.get("eps") is not None:
        fwd_eps, fwd_basis = fy0["eps"], f"{fy0['year']}E"
    elif integ.get("cns_eps") is not None:
        fwd_eps, fwd_basis = integ["cns_eps"], "Naver 추정EPS"
    m["fwd_eps"] = fwd_eps
    m["fwd_basis"] = fwd_basis
    m["fper"] = price / fwd_eps if (price and fwd_eps and fwd_eps > 0) else None
    m["fwd_eps_negative"] = bool(fwd_eps is not None and fwd_eps <= 0)

    # Consensus growth: next fiscal year vs current fiscal year.
    if fy0 and fy1:
        m["op_growth_fwd"] = growth_with_turnaround(fy1.get("op"), fy0.get("op"))
        m["eps_growth_fwd"] = growth_with_turnaround(fy1.get("eps"), fy0.get("eps"))
        m["sales_growth_fwd"] = pct_change(fy1.get("rev"), fy0.get("rev"))
        m["growth_basis"] = f"{fy1['year']}E vs {fy0['year']}E"
    elif fy0 and last_a:
        m["op_growth_fwd"] = growth_with_turnaround(fy0.get("op"), last_a.get("op"))
        m["eps_growth_fwd"] = growth_with_turnaround(fy0.get("eps"), last_a.get("eps"))
        m["sales_growth_fwd"] = pct_change(fy0.get("rev"), last_a.get("rev"))
        m["growth_basis"] = f"{fy0['year']}E vs {last_a['year']}A"
    else:
        m["op_growth_fwd"] = m["eps_growth_fwd"] = m["sales_growth_fwd"] = None
        m["growth_basis"] = None
    # EPS CAGR (last actual -> FY1) for PEG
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
    m["book_yield"] = (roe / m["pbr"]) if (roe is not None and m.get("pbr") and m["pbr"] > 0) else None
    peg_growth = m.get("eps_cagr")
    if peg_growth is None and m.get("eps_growth_fwd") is not None:
        peg_growth = m["eps_growth_fwd"]  # loss year in the base -> use next-year consensus growth
    m["peg_growth"] = peg_growth
    m["peg"] = (m["fper"] / peg_growth) if (m.get("fper") and peg_growth and peg_growth > 0) else None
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
            for x in (actual[-3:] + [e for e in seq if e["est"]][:3])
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
    "eps_growth_fwd": [(-30, 0), (0, .35), (10, .55), (20, .7), (40, .85), (80, 1)],
    "sales_growth_fwd": [(-15, 0), (0, .3), (5, .5), (10, .65), (20, .82), (40, 1)],
    "op_yoy_q": [(-40, 0), (-10, .2), (0, .38), (15, .6), (30, .75), (60, .9), (100, 1)],
    "np_yoy_q": [(-40, 0), (-10, .2), (0, .38), (15, .6), (30, .75), (60, .9), (100, 1)],
    "roe": [(-10, 0), (0, .15), (5, .35), (10, .55), (15, .72), (20, .85), (30, 1)],
    "opm_ttm": [(-10, 0), (0, .15), (5, .4), (10, .6), (15, .75), (25, .9), (35, 1)],
    "opm_delta": [(-5, 0), (-2, .25), (0, .45), (2, .65), (4, .82), (8, 1)],
    "fper": [(3, 1), (8, .9), (12, .75), (18, .55), (25, .38), (40, .18), (80, 0)],
    "peg": [(.3, 1), (.6, .9), (1, .7), (1.5, .5), (2.5, .25), (4, 0)],
    "book_yield": [(0, 0), (3, .3), (6, .55), (10, .75), (15, .9), (20, 1)],
    "div_yield": [(0, 0), (1, .3), (2, .55), (3, .72), (5, .9), (7, 1)],
    "psr": [(.5, 1), (1, .85), (2, .65), (4, .45), (8, .25), (15, .1), (30, 0)],
    "revision": [(-15, 0), (-5, .2), (0, .45), (3, .6), (8, .8), (15, 1)],
    "upside": [(-10, 0), (0, .2), (10, .45), (20, .65), (35, .85), (50, 1)],
    "recomm": [(2, .1), (3, .4), (3.5, .6), (4, .8), (4.5, 1)],
    "debt_ratio": [(30, 1), (60, .85), (100, .65), (150, .45), (200, .25), (300, 0)],
    "quick_ratio": [(50, .1), (80, .35), (100, .55), (150, .8), (200, 1)],
    "consistency": [(0, 0), (1, 1)],
}
# Metrics where "lower is better" when computing sector percentiles.
LOWER_BETTER = {"fper", "peg", "psr", "debt_ratio"}
# Metrics blended 50/50 with the percentile inside the stock's own Sector.
RELATIVE = {"opm_ttm", "roe", "fper", "book_yield", "op_growth_fwd", "psr", "sales_growth_fwd"}

LABELS = {
    "op_growth_fwd": "영업이익 성장(컨센서스)", "eps_growth_fwd": "EPS 성장(컨센서스)",
    "sales_growth_fwd": "매출 성장(컨센서스)", "op_yoy_q": "최근 분기 영업이익 YoY",
    "np_yoy_q": "최근 분기 순이익 YoY", "roe": "ROE", "opm_ttm": "영업이익률(TTM)",
    "opm_delta": "영업이익률 개선(YoY)", "fper": "12M Forward PER", "peg": "PEG",
    "book_yield": "ROE/PBR(장부 수익률)", "div_yield": "배당수익률", "psr": "PSR",
    "revision": "영업이익 추정치 Revision", "upside": "목표주가 상승여력", "recomm": "투자의견",
    "debt_ratio": "부채비율", "quick_ratio": "당좌비율", "consistency": "이익 일관성",
}
GROUPS = {
    "growth": "성장성", "profitability": "수익성", "valuation": "밸류에이션",
    "estimates": "실적 전망·Revision", "stability": "재무안정성",
}
MODELS = {
    "default": {"label": "제조·서비스 표준모델", "items": [
        ("growth", "op_growth_fwd", 9), ("growth", "eps_growth_fwd", 6), ("growth", "op_yoy_q", 8), ("growth", "sales_growth_fwd", 7),
        ("profitability", "roe", 10), ("profitability", "opm_ttm", 8), ("profitability", "opm_delta", 7),
        ("valuation", "fper", 8), ("valuation", "peg", 5), ("valuation", "book_yield", 4), ("valuation", "div_yield", 3),
        ("estimates", "revision", 8), ("estimates", "upside", 4), ("estimates", "recomm", 3),
        ("stability", "debt_ratio", 4), ("stability", "quick_ratio", 3), ("stability", "consistency", 3)]},
    "financial": {"label": "금융·보험 모델 (ROE·PBR·배당)", "items": [
        ("growth", "eps_growth_fwd", 8), ("growth", "np_yoy_q", 7), ("growth", "op_growth_fwd", 5),
        ("profitability", "roe", 18), ("profitability", "opm_delta", 7),
        ("valuation", "book_yield", 10), ("valuation", "fper", 8), ("valuation", "div_yield", 12),
        ("estimates", "revision", 8), ("estimates", "upside", 4), ("estimates", "recomm", 3),
        ("stability", "consistency", 10)]},
    "bio": {"label": "바이오 모델 (매출성장·PSR·현금안정성)", "items": [
        ("growth", "sales_growth_fwd", 12), ("growth", "op_yoy_q", 8), ("growth", "op_growth_fwd", 6), ("growth", "eps_growth_fwd", 4),
        ("profitability", "opm_ttm", 8), ("profitability", "opm_delta", 7), ("profitability", "roe", 5),
        ("valuation", "psr", 7), ("valuation", "fper", 5), ("valuation", "book_yield", 3),
        ("estimates", "revision", 8), ("estimates", "upside", 4), ("estimates", "recomm", 3),
        ("stability", "debt_ratio", 6), ("stability", "quick_ratio", 8), ("stability", "consistency", 6)]},
    "holding": {"label": "지주사 모델 (PBR·배당·ROE)", "items": [
        ("growth", "eps_growth_fwd", 8), ("growth", "op_yoy_q", 7), ("growth", "op_growth_fwd", 5),
        ("profitability", "roe", 12), ("profitability", "opm_ttm", 5), ("profitability", "opm_delta", 3),
        ("valuation", "book_yield", 12), ("valuation", "fper", 6), ("valuation", "div_yield", 12),
        ("estimates", "revision", 8), ("estimates", "upside", 4), ("estimates", "recomm", 3),
        ("stability", "debt_ratio", 8), ("stability", "consistency", 7)]},
}
MODEL_BY_SECTOR = {"finance": "financial", "insurance": "financial", "bio": "bio",
                   "holding_conglomerate": "holding"}
NEUTRAL = 0.4  # missing data is scored slightly below the middle and lowers coverage


def fmt_reason(key, m):
    v = m.get(key)
    if v is None:
        return "데이터 없음 · 중립 이하 처리"
    if key in ("op_growth_fwd", "eps_growth_fwd", "sales_growth_fwd"):
        return f"{v:+.1f}% · {m.get('growth_basis') or ''}"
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
    if key == "peg":
        return f"{v:.2f} · EPS 성장 {m.get('peg_growth') or 0:.1f}%"
    if key == "book_yield":
        return f"{v:.1f}% · ROE {m.get('roe') or 0:.1f}% ÷ PBR {m.get('pbr') or 0:.2f}x"
    if key == "div_yield":
        return f"{v:.2f}%"
    if key == "psr":
        return f"{v:.2f}x"
    if key == "revision":
        parts = []
        if m.get("rev_op_1m") is not None:
            parts.append(f"1M {m['rev_op_1m']:+.1f}%")
        if m.get("rev_op_3m") is not None:
            parts.append(f"3M {m['rev_op_3m']:+.1f}%")
        return (" · ".join(parts) or f"{v:+.1f}%") + f" · {m.get('revision_fy') or ''} 영업이익 컨센서스"
    if key == "upside":
        return f"{v:+.1f}% · 목표가 {m.get('target') or 0:,.0f}원"
    if key == "recomm":
        return f"{v:.2f} / 5"
    if key == "debt_ratio":
        return f"{v:.0f}%"
    if key == "quick_ratio":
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


def metric_value_for_score(key, m):
    v = m.get(key)
    if key == "fper" and m.get("fwd_eps_negative"):
        return "NEG"
    if key == "peg" and v is None and m.get("fper") and m.get("peg_growth") is not None and m["peg_growth"] <= 0:
        return "NOGROWTH"
    return v


def score_item(code, m, model_key, peer_values, all_values):
    model = MODELS[model_key]
    detail, groups = [], {g: {"earned": 0.0, "max": 0.0, "label": GROUPS[g]} for g in GROUPS}
    available = 0.0
    total_w = 0.0
    for group, key, weight in model["items"]:
        total_w += weight
        v = metric_value_for_score(key, m)
        if v == "NEG":
            s, has = 0.0, True
        elif v == "NOGROWTH":
            s, has = 0.15, True
        elif v is None:
            s, has = NEUTRAL, False
        else:
            has = True
            s = band(v, BANDS[key])
            if key in RELATIVE:
                pool = peer_values.get(key) or []
                p = percentile(pool, v, key in LOWER_BETTER)
                if p is None:
                    p = percentile(all_values.get(key) or [], v, key in LOWER_BETTER)
                if p is not None:
                    s = 0.5 * s + 0.5 * p
        if has:
            available += weight
        earned = round(weight * max(0.0, min(1.0, s)), 2)
        groups[group]["earned"] += earned
        groups[group]["max"] += weight
        detail.append({"group": group, "key": key, "label": LABELS[key], "weight": weight,
                       "earned": earned, "has": has, "reason": fmt_reason(key, m) if v not in ("NEG", "NOGROWTH") else
                       ("Forward EPS 적자 · 0점" if v == "NEG" else "EPS 성장 없음 · PEG 산출 불가")})
    base = sum(d["earned"] for d in detail)
    # ----- Risk penalty (max 15) -----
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
    if m.get("rev_op_3m") is not None and m["rev_op_3m"] < -10:
        pen.append((3, f"3개월 영업이익 컨센서스 {m['rev_op_3m']:+.1f}% 하향"))
    if m.get("op_qoq_down2") and (m.get("op_yoy_q") or 0) < 0:
        pen.append((2, "영업이익 2개 분기 연속 감소 + 전년동기 대비 감소"))
    if m.get("eps_growth_fwd") is not None and m["eps_growth_fwd"] < -20:
        pen.append((2, f"차기 EPS 컨센서스 {m['eps_growth_fwd']:+.1f}% 역성장"))
    penalty = min(15, sum(p for p, _ in pen))
    total = max(0.0, base - penalty)
    coverage = available / total_w if total_w else 0
    status = "OK" if coverage >= 0.6 else ("LOW" if coverage >= 0.45 else "INSUFFICIENT")
    # Compact layout: detail rows = [group, metricKey, weight, earned, hasData(1/0), reason].
    # Labels live once in meta.labels / meta.groups to keep the JSON small.
    return {
        "total": round(total, 1), "base": round(base, 1), "penalty": penalty,
        "penalties": [[p, l] for p, l in pen],
        "model": model_key,
        "coverage": round(coverage, 2), "status": status,
        "groups": {g: [round(v["earned"], 1), v["max"]] for g, v in groups.items() if v["max"]},
        "detail": [[d["group"], d["key"], d["weight"], d["earned"], 1 if d["has"] else 0, d["reason"]] for d in detail],
    }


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
        ests = [x for x in raw["wr_annual"] if x["est"]]
        today = datetime.strptime(ymd, "%Y%m%d").date()
        fut = [x for x in ests if period_end(x["year"], x["month"]) >= today]
        fy1 = fut[1] if len(fut) > 1 else (fut[0] if fut else None)
        if fy1:
            yymm = f"{fy1['year']}{fy1['month']:02d}"
            try:
                raw["trend"] = parse_wr_trend(get_wr_trend(code, ymd, yymm))
            except Exception as exc:
                errors.append(f"wr:trend:{exc}")
    except Exception as exc:
        errors.append(f"wr:annual:{exc}")
    return code, raw, errors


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
        primary.setdefault(c, keys[0])
    codes = sorted(code_sectors)
    print(f"Fundamental universe: {len(codes)} codes in {len(sectors)} sectors · as_of {asof_s}")

    # Financials/consensus are collected once per trading day. Later runs on the same
    # trading date (20:30 / next 07:00) reuse the file instead of hitting Naver/WiseReport
    # again. Set FUND_FORCE=1 to force a full re-collection.
    prev_meta = previous.get("meta") or {}
    if (not FIXTURE_DIR and os.environ.get("FUND_FORCE") != "1"
            and prev_meta.get("as_of") == asof_s
            and prev_meta.get("model_version") == MODEL_VERSION
            and set(codes) <= set(prev_items)
            and int(prev_meta.get("collected") or 0) >= 0.9 * max(1, int(prev_meta.get("universe") or 0))):
        print(f"fundamentals.json already collected for {asof_s} at {prev_meta.get('generated_at')}; skip (FUND_FORCE=1 to force)")
        return 0

    t0 = time.time()
    if not FIXTURE_DIR:
        _DEADLINE[0] = t0 + TIME_BUDGET
    with ThreadPoolExecutor(max_workers=WORKERS) as ex:
        results = list(ex.map(lambda c: collect(c, ymd), codes))
    print(f"Collected in {time.time()-t0:.0f}s")

    items, fetch_fail, stale = {}, [], []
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
                old = dict(prev_items[code])
                old["stale"] = True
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
            "metrics": metrics, "annual": tables["annual"], "quarters": tables["quarters"],
            "data_date": asof_s,
        }
        if errors:
            items[code]["errors"] = errors[:3]

    ok_ratio = (len(codes) - len(fetch_fail)) / max(1, len(codes))
    if ok_ratio < 0.5 and prev_items:
        print(f"WARNING: only {ok_ratio:.0%} collected; keeping previous fundamentals.json")
        return 0

    # ----- scoring with sector-relative percentiles -----
    rel_keys = list(RELATIVE)
    peers, everything = {}, {k: [] for k in rel_keys}
    for code, it in items.items():
        if it.get("stale") and "score" in it:
            continue
        m = it["metrics"]
        p = peers.setdefault(it["primary_sector"], {k: [] for k in rel_keys})
        for k in rel_keys:
            v = m.get(k)
            if k == "fper" and m.get("fwd_eps_negative"):
                v = None
            if v is not None:
                p[k].append(v)
                everything[k].append(v)
    for code, it in items.items():
        if it.get("stale") and "score" in it:
            continue
        model_key = MODEL_BY_SECTOR.get(it["primary_sector"], "default")
        sc = score_item(code, it["metrics"], model_key, peers.get(it["primary_sector"], {}), everything)
        sc["grade"] = grade(sc["total"], sc["status"])
        it["score"] = sc

    # ----- rankings -----
    def rank_key(c):
        it = items[c]
        return (-(it["score"]["total"]), -(it.get("marketcap") or 0))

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
                       "op_growth_fwd": med("op_growth_fwd"), "revision": med("revision")},
            "avg_top5": round(sum(items[c]["score"]["total"] for c in ranked[:5]) / max(1, len(ranked[:5])), 1),
        }
    all_ranked = sorted([c for c, it in items.items() if it.get("score") and it["score"]["status"] != "INSUFFICIENT"], key=rank_key)

    cons_cov = sum(1 for it in items.values() if (it.get("metrics") or {}).get("has_consensus"))
    rev_cov = sum(1 for it in items.values() if (it.get("metrics") or {}).get("revision") is not None)
    out = {
        "meta": {
            "as_of": asof_s,
            "generated_at": datetime.now(KST).isoformat(timespec="seconds"),
            "model_version": MODEL_VERSION,
            "universe": len(codes), "collected": len(codes) - len(fetch_fail),
            "stale": stale, "failed": fetch_fail[:50],
            "scored": len(all_ranked), "consensus_coverage": cons_cov, "revision_coverage": rev_cov,
            "sources": [
                "Naver Stock 재무(연간·분기)·투자지표·목표주가 Consensus",
                "WiseReport(FnGuide) 연간 실적·컨센서스(FY0E~FY2E)·추정치 추이(1W/1M/3M/1Y)",
                "KRX 일봉 종가(data/sector-closes.json)",
            ],
            "method": "Sector별 100점 Fundamental 모델 = 성장성 + 수익성 + 밸류에이션 + 실적 전망·Revision + 재무안정성 − Risk Penalty(최대 15). "
                      "차트·기술지표·단기수급은 점수에 넣지 않습니다. 결측 항목은 중립 이하(40%)로 처리하고 Coverage가 45% 미만이면 순위에서 제외합니다.",
            "models": {k: {"label": v["label"], "weights": [[GROUPS[g], LABELS[key], w] for g, key, w in v["items"]]} for k, v in MODELS.items()},
            "grade_rule": "85+ Best · 75+ 매력 · 65+ 관심 · 55+ 중립 · 45+ 주의 · 35+ 경고 · 35 미만 위험",
            "labels": LABELS, "groups": GROUPS,
        },
        "sectors": sector_out,
        "overall": all_ranked[:100],
        "items": items,
    }
    out = round_floats(out)
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(json.dumps({k: out["meta"][k] for k in ("as_of", "universe", "collected", "scored", "consensus_coverage", "revision_coverage")}, ensure_ascii=False))
    if all_ranked:
        top = items[all_ranked[0]]
        print(f"Overall #1: {top['name']} {top['score']['total']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
