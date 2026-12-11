#!/usr/bin/env python3
"""US Fundamental v3: the KR fundamental-v3 structure applied to US index members.

Scope   : S&P 500 / NASDAQ-100 / DOW 30 members listed in data/us-market.json.
Sources : Yahoo Finance quoteSummary (EPS/revenue consensus, 30/90-day EPS trend,
          30-day revision counts, mean target price, TTM ratios, dividend rate) and
          fundamentals-timeseries (last 4 fiscal years: revenue, operating income,
          net income, equity). One crumb, two requests per ticker.
Model   : growth 25 / profitability 20 / valuation 25 / estimates 20 / stability 10,
          missing items = neutral 50 %, sector variants (cyclical, financial, REIT, bio).
Sector  : bottom-up from member fundamentals (revision, breadth, aggregate EPS growth,
          valuation, 65+ share, earnings surprise); semiconductor chain capped at 3.
Output  : data/us-fundamentals.json (read by us.html) + data/us-fundamentals-raw.json (fetch cache).

Env: US_FUND_FIXTURES=<dir>  offline mode (one {TICKER}.json per ticker: {"qs":..., "ts":...})
     US_FUND_WORKERS (5), US_FUND_TIME_BUDGET seconds (480), US_FUND_FORCE=1 (ignore freshness),
     US_FUND_RESCORE_ONLY=1 (no network; re-score stored raw data).
"""
from __future__ import annotations

import json
import math
import os
import random
import sys
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
MARKET_PATH = ROOT / "data" / "us-market.json"
CONFIG_PATH = ROOT / "config" / "us_investment_sectors.json"
OUT_PATH = ROOT / "data" / "us-fundamentals.json"
RAW_PATH = ROOT / "data" / "us-fundamentals-raw.json"  # fetch cache (not loaded by the page)
FIXTURE_DIR = os.getenv("US_FUND_FIXTURES", "").strip()
WORKERS = min(8, max(1, int(os.getenv("US_FUND_WORKERS", "5"))))
TIME_BUDGET = float(os.getenv("US_FUND_TIME_BUDGET", "480"))
FORCE = os.getenv("US_FUND_FORCE", "") == "1"
RESCORE_ONLY = os.getenv("US_FUND_RESCORE_ONLY", "") == "1"
HISTORY_PATH = ROOT / "data" / "us-fundamentals-history.json"  # daily score/rank/target snapshots (~70 sessions)
HISTORY_KEEP = 70
# v3.1: ADR currency conversion, positive-base sector growth
# v3.2: cash-flow quality / dilution penalty, target-price signal (capped upside + 1M target change),
#       thin-coverage shrink, estimate-aware peak-margin cap, earnings calendar, valuation band, macro strip
MODEL_VERSION = "us-fundamental-v3.2-20261211"
try:
    ET = ZoneInfo("America/New_York")
except Exception:  # Windows without tzdata (offline tests only)
    ET = timezone(timedelta(hours=-5), "ET")
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/146.0.0.0 Safari/537.36")
MODULES = ("earningsTrend,financialData,defaultKeyStatistics,summaryDetail,"
           "earningsHistory,price,incomeStatementHistoryQuarterly,calendarEvents")
TS_TYPES = ("annualOperatingRevenue,annualOperatingIncome,annualNetIncome,"
            "annualStockholdersEquity,annualOperatingCashFlow,annualCapitalExpenditure,annualFreeCashFlow,"
            "annualRepurchaseOfCapitalStock,annualCashDividendsPaid,annualOrdinarySharesNumber,"
            "annualTotalDebt,annualCashAndCashEquivalents,annualInterestExpense,annualEBIT")
# Macro strip (Yahoo chart): key -> (symbol, label, unit)
MACRO = [("us10y", "^TNX", "미 10년물 금리", "%"), ("dxy", "DX-Y.NYB", "달러인덱스 DXY", ""),
         ("vix", "^VIX", "VIX 변동성", ""), ("wti", "CL=F", "WTI 유가", "$")]
STALE_DAYS = 10  # reuse a ticker's last successful fetch for at most this many days


# --------------------------------------------------------------------------
# Fetch
# --------------------------------------------------------------------------

class Yahoo:
    def __init__(self):
        import requests  # local import: offline tests do not need requests
        self.requests = requests
        self.s = requests.Session()
        self.s.headers.update({"User-Agent": UA, "Accept": "application/json,text/plain,*/*",
                               "Accept-Language": "en-US,en;q=0.9"})
        self.crumb = None
        self.lock = threading.Lock()

    def init_crumb(self, rounds=3):
        # Yahoo occasionally throttles a runner IP for a minute: retry a few rounds before giving up.
        with self.lock:
            for attempt in range(rounds):
                if attempt:
                    time.sleep(10 * attempt)
                for warm in ("https://fc.yahoo.com", "https://finance.yahoo.com/quote/AAPL/"):
                    try:
                        self.s.get(warm, timeout=12, allow_redirects=True)
                    except Exception:
                        pass
                    for host in ("query2", "query1"):
                        try:
                            r = self.s.get(f"https://{host}.finance.yahoo.com/v1/test/getcrumb", timeout=12)
                            txt = (r.text or "").strip()
                            if r.status_code == 200 and txt and "<" not in txt and len(txt) < 40:
                                self.crumb = txt
                                return True
                        except Exception:
                            pass
            return False

    def fx(self, ccy):
        """USD per 1 unit of `ccy` (Yahoo FX chart), or None."""
        for host in ("query1", "query2"):
            j, _ = self.get(f"https://{host}.finance.yahoo.com/v8/finance/chart/{ccy}USD=X",
                            {"range": "5d", "interval": "1d"}, tries=2)
            try:
                v = float(j["chart"]["result"][0]["meta"]["regularMarketPrice"])
                if v > 0 and math.isfinite(v):
                    return v
            except Exception:
                pass
        return None

    def get(self, url, params, tries=3):
        last = None
        for i in range(tries):
            try:
                if "crumb" in params:
                    params = {**params, "crumb": self.crumb}
                r = self.s.get(url, params=params, timeout=15)
                if r.status_code in (429, 500, 502, 503, 504):
                    last = r.status_code
                    time.sleep(2.0 * (i + 1) + random.random())
                    continue
                if r.status_code == 401 and "crumb" in params:
                    last = 401
                    self.init_crumb(rounds=1)
                    continue
                if r.status_code != 200:
                    return None, r.status_code
                return r.json(), 200
            except Exception as e:  # network / JSON
                last = type(e).__name__
                time.sleep(1.0 + i)
        return None, last


def fetch_bundle(yahoo, ticker):
    if FIXTURE_DIR:
        p = Path(FIXTURE_DIR) / f"{ticker}.json"
        if not p.exists():
            return None, "no_fixture"
        b = json.loads(p.read_text(encoding="utf-8"))
        return {"qs": b.get("qs"), "ts": b.get("ts"), "chart": b.get("chart")}, 200
    sym = yahoo.requests.utils.quote(ticker, safe="")
    qs, st = yahoo.get(f"https://query2.finance.yahoo.com/v10/finance/quoteSummary/{sym}",
                       {"modules": MODULES, "crumb": None})
    if qs is None:
        qs, st = yahoo.get(f"https://query1.finance.yahoo.com/v10/finance/quoteSummary/{sym}",
                           {"modules": MODULES, "crumb": None})
    if qs is None:
        return None, st
    now = int(time.time())
    ts, _ = yahoo.get(f"https://query2.finance.yahoo.com/ws/fundamentals-timeseries/v1/finance/timeseries/{sym}",
                      {"type": TS_TYPES, "period1": now - 6 * 366 * 86400, "period2": now})
    # Monthly closes (split-adjusted) for the fiscal-year-end valuation band.
    ch, _ = yahoo.get(f"https://query2.finance.yahoo.com/v8/finance/chart/{sym}",
                      {"range": "6y", "interval": "1mo"}, tries=2)
    return {"qs": qs, "ts": ts, "chart": ch}, 200


def fetch_macro(yahoo):
    """Daily close / 1D / 1M change for the macro strip. Never raises."""
    out = {}
    if yahoo is None:
        return out
    for key, sym, label, unit in MACRO:
        try:
            j, _ = yahoo.get(f"https://query2.finance.yahoo.com/v8/finance/chart/{yahoo.requests.utils.quote(sym, safe='')}",
                             {"range": "3mo", "interval": "1d"}, tries=2)
            res = j["chart"]["result"][0]
            rows = [(t, c) for t, c in zip(res.get("timestamp") or [], res["indicators"]["quote"][0].get("close") or [])
                    if c is not None]
            if len(rows) < 2:
                continue
            last_t, last = rows[-1]
            prev = rows[-2][1]
            d_last = datetime.fromtimestamp(last_t, timezone.utc).date()
            m1 = next((c for t, c in reversed(rows) if (d_last - datetime.fromtimestamp(t, timezone.utc).date()).days >= 28), None)
            out[key] = {"label": label, "symbol": sym, "unit": unit, "close": last,
                        "date": d_last.isoformat(),
                        "chg": (last / prev - 1) * 100 if prev else None,
                        "chg_1m": (last / m1 - 1) * 100 if m1 else None}
        except Exception:
            continue
    return out


def parse_monthly_chart(ch):
    """[(YYYY-MM, close)] from a Yahoo monthly chart payload."""
    try:
        res = ch["chart"]["result"][0]
        out = []
        for t, c in zip(res.get("timestamp") or [], res["indicators"]["quote"][0].get("close") or []):
            if c is not None and math.isfinite(c):
                out.append((datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m"), float(c)))
        return out
    except Exception:
        return []


# --------------------------------------------------------------------------
# Parse (price-independent facts)
# --------------------------------------------------------------------------

def rv(v):
    if isinstance(v, dict):
        v = v.get("raw")
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)) and math.isfinite(v):
        return float(v)
    return None


def pct(v):
    x = rv(v)
    return None if x is None else x * 100


def epoch_date(v):
    x = rv(v)
    if x is None or x <= 0:
        return None
    return datetime.fromtimestamp(x, timezone.utc).date().isoformat()


def parse_bundle(bundle):
    res = (((bundle or {}).get("qs") or {}).get("quoteSummary") or {}).get("result") or []
    q = res[0] if res else {}
    if not q:
        return None
    fd, ks = q.get("financialData") or {}, q.get("defaultKeyStatistics") or {}
    sd, pr = q.get("summaryDetail") or {}, q.get("price") or {}
    trend = {x.get("period"): x for x in (q.get("earningsTrend") or {}).get("trend") or []}

    def period(p):
        x = trend.get(p) or {}
        ee, re_ = x.get("earningsEstimate") or {}, x.get("revenueEstimate") or {}
        et, ev = x.get("epsTrend") or {}, x.get("epsRevisions") or {}
        return {"end": x.get("endDate"), "eps": rv(ee.get("avg")), "eps_ya": rv(ee.get("yearAgoEps")),
                "n": rv(ee.get("numberOfAnalysts")), "rev": rv(re_.get("avg")),
                "rev_ya": rv(re_.get("yearAgoRevenue")), "rev_g": pct(re_.get("growth")),
                "eps_30d": rv(et.get("30daysAgo")), "eps_90d": rv(et.get("90daysAgo")),
                "up30": rv(ev.get("upLast30days")), "down30": rv(ev.get("downLast30days"))}

    surprises, surprise_hist = [], []
    for h in (q.get("earningsHistory") or {}).get("history") or []:
        s = pct(h.get("surprisePercent"))
        if s is not None:
            surprises.append(round(s, 2))
        qd = epoch_date(h.get("quarter"))
        if qd and (rv(h.get("epsActual")) is not None or rv(h.get("epsEstimate")) is not None):
            surprise_hist.append([qd, rv(h.get("epsActual")), rv(h.get("epsEstimate")),
                                  round(s, 2) if s is not None else None])
    surprise_hist.sort(key=lambda x: x[0])
    cal = ((q.get("calendarEvents") or {}).get("earnings") or {})
    edates = sorted(d for d in (epoch_date(x) for x in cal.get("earningsDate") or []) if d)
    next_earn = edates[0] if edates else None
    qni = [rv(x.get("netIncome")) for x in
           ((q.get("incomeStatementHistoryQuarterly") or {}).get("incomeStatementHistory") or [])]
    series = {}
    for blk in (((bundle or {}).get("ts") or {}).get("timeseries") or {}).get("result") or []:
        typ = ((blk.get("meta") or {}).get("type") or [None])[0]
        if not typ:
            continue
        vals = [(a.get("asOfDate"), rv(a.get("reportedValue"))) for a in blk.get(typ) or [] if a]
        series[typ] = sorted(v for v in vals if v[0] and v[1] is not None)
    ends = sorted({d for k in ("annualOperatingRevenue", "annualOperatingIncome", "annualNetIncome")
                   for d, _ in series.get(k, [])})[-5:]
    monthly = dict(parse_monthly_chart((bundle or {}).get("chart")))
    annual = []
    for d in ends:
        def g(k):
            return next((v for dd, v in series.get(k, []) if dd == d), None)
        annual.append({"end": d, "rev": g("annualOperatingRevenue"), "op": g("annualOperatingIncome"),
                       "ni": g("annualNetIncome"), "eq": g("annualStockholdersEquity"),
                       "ocf": g("annualOperatingCashFlow"), "capex": g("annualCapitalExpenditure"),
                       "fcf": g("annualFreeCashFlow"), "buyback": g("annualRepurchaseOfCapitalStock"),
                       "div": g("annualCashDividendsPaid"), "shares": g("annualOrdinarySharesNumber"),
                       "debt": g("annualTotalDebt"), "cash": g("annualCashAndCashEquivalents"),
                       "int_exp": g("annualInterestExpense"), "ebit": g("annualEBIT"),
                       "px": monthly.get(d[:7])})
    return {
        "name": pr.get("longName") or pr.get("shortName"),
        # Estimates/statements are in the reporting currency; price, target and trailingEps in the quote currency.
        "fin_ccy": fd.get("financialCurrency"), "px_ccy": pr.get("currency"),
        "y_price": rv(fd.get("currentPrice")) or rv(pr.get("regularMarketPrice")),
        "mcap": rv(sd.get("marketCap")) or rv(pr.get("marketCap")),
        "y0": period("0y"), "y1": period("+1y"),
        "target": rv(fd.get("targetMeanPrice")), "n_target": rv(fd.get("numberOfAnalystOpinions")),
        "roe": pct(fd.get("returnOnEquity")), "opm": pct(fd.get("operatingMargins")),
        "npm": pct(fd.get("profitMargins")), "quick": rv(fd.get("quickRatio")),
        "debt": rv(fd.get("totalDebt")), "cash": rv(fd.get("totalCash")), "ebitda": rv(fd.get("ebitda")),
        "rev_ttm": rv(fd.get("totalRevenue")),
        "eg_q": pct(fd.get("earningsGrowth")) if rv(fd.get("earningsGrowth")) is not None else pct(ks.get("earningsQuarterlyGrowth")),
        "rg_q": pct(fd.get("revenueGrowth")),
        "eps_ttm": rv(ks.get("trailingEps")), "bv": rv(ks.get("bookValue")), "pb": rv(ks.get("priceToBook")),
        "div_rate": rv(sd.get("dividendRate")), "div_yield": pct(sd.get("dividendYield")),
        "has_summary": bool(sd),
        "mrq": epoch_date(ks.get("mostRecentQuarter")), "fy_end": epoch_date(ks.get("lastFiscalYearEnd")),
        "surprises": surprises[-4:], "q_ni": qni[:4], "annual": annual,
        "surprise_hist": surprise_hist[-4:], "next_earnings": next_earn,
    }


# --------------------------------------------------------------------------
# Metrics (price dependent)
# --------------------------------------------------------------------------

def growth_with_turnaround(new, old):
    """Percent growth that also understands loss -> profit turnarounds (same as KR)."""
    if new is None or old is None:
        return None
    if old > 0:
        return (new / old - 1) * 100
    if old <= 0 < new:
        return 100.0
    if new <= 0 and old <= 0:
        return -50.0 if new < old else 0.0
    return None


def _d(s):
    try:
        return date.fromisoformat(str(s)[:10])
    except Exception:
        return None


def compute_metrics(raw, price, today):
    m = {}
    y0, y1 = raw.get("y0") or {}, raw.get("y1") or {}
    ann = raw.get("annual") or []
    rev_ttm = raw.get("rev_ttm")
    # ADRs (PDD, ASML, ...) report estimates and statements in CNY/EUR while the quote is in USD.
    fin, px = raw.get("fin_ccy"), raw.get("px_ccy") or "USD"
    fx = 1.0 if (not fin or fin == px) else raw.get("fx")
    mixed = fx is None
    if fx not in (None, 1.0):
        def conv(d, keys):
            return {**d, **{k: (d[k] * fx if d.get(k) is not None else None) for k in keys}}
        y0 = conv(y0, ("eps", "eps_ya", "eps_30d", "eps_90d", "rev", "rev_ya"))
        y1 = conv(y1, ("eps", "eps_ya", "eps_30d", "eps_90d", "rev", "rev_ya"))
        ann = [conv(a, ("rev", "op", "ni", "eq", "ocf", "capex", "fcf", "buyback", "div", "debt", "cash",
                        "int_exp", "ebit")) for a in ann]
        rev_ttm = rev_ttm * fx if rev_ttm is not None else None
    m["fin_ccy"] = fin if fin and fin != px else None
    ann_all = ann  # up to 5 fiscal years: valuation band / cash-flow history
    ann = ann[-4:]  # scoring inputs keep the v3.1 four-year window
    e0, e1 = y0.get("eps"), y1.get("eps")
    end0 = _d(y0.get("end"))
    m["fy1"] = (y0.get("end") or "")[:7] or None
    m["fy2"] = (y1.get("end") or "")[:7] or None
    m["n_est"] = y0.get("n")
    m["has_consensus"] = e0 is not None or e1 is not None
    # --- growth
    m["eps_fy0"] = y0.get("eps_ya")
    m["eps_fy1"], m["eps_fy2"] = e0, e1
    m["eps_growth_fwd"] = growth_with_turnaround(e0, y0.get("eps_ya"))
    m["eps_growth_fwd2"] = growth_with_turnaround(e1, e0)
    sg = y0.get("rev_g")
    if sg is None and y0.get("rev") and y0.get("rev_ya") and y0["rev_ya"] > 0:
        sg = (y0["rev"] / y0["rev_ya"] - 1) * 100
    m["sales_growth_fwd"] = sg
    m["sales_growth_fwd2"] = y1.get("rev_g")
    m["np_yoy_q"] = raw.get("eg_q")
    # --- NTM EPS: time-weighted current / next fiscal year
    w = 0.5
    if end0:
        w = max(0.0, min(1.0, (end0 - today).days / 365.0))
    m["ntm_w"] = round(w, 3)

    def ntm(a, b):
        if a is None and b is None:
            return None
        if a is None:
            return b
        if b is None:
            return a
        return w * a + (1 - w) * b

    eps_ntm = ntm(e0, e1)
    m["eps_ntm"] = eps_ntm
    m["fwd_eps_negative"] = eps_ntm is not None and eps_ntm <= 0
    m["fper"] = price / eps_ntm if (price and eps_ntm and eps_ntm > 0) else None
    eps_ttm = raw.get("eps_ttm")
    m["eps_ttm"] = eps_ttm
    m["per"] = price / eps_ttm if (price and eps_ttm and eps_ttm > 0) else None
    base = y0.get("eps_ya")
    m["peg_growth"] = None
    if base and base > 0 and e1 is not None:
        m["peg_growth"] = ((e1 / base) ** 0.5 - 1) * 100 if e1 > 0 else -100.0
    m["peg"] = (m["fper"] / m["peg_growth"]) if (m["fper"] and m["peg_growth"] and m["peg_growth"] > 0) else None
    # --- estimate revisions (NTM-weighted EPS trend)
    cur, d30, d90 = eps_ntm, ntm(y0.get("eps_30d"), y1.get("eps_30d")), ntm(y0.get("eps_90d"), y1.get("eps_90d"))

    def chg(a, b):
        if a is None or b is None or abs(b) < 1e-9:
            return None
        return max(-60.0, min(60.0, (a - b) / abs(b) * 100))

    m["revision_3m"], m["revision_1m"] = chg(cur, d90), chg(cur, d30)
    ups = sum(x.get("up30") or 0 for x in (y0, y1))
    downs = sum(x.get("down30") or 0 for x in (y0, y1))
    m["rev_up30"], m["rev_down30"] = ups, downs
    tgt = raw.get("target")
    m["target"] = tgt
    m["n_target"] = raw.get("n_target")
    m["upside"] = (tgt / price - 1) * 100 if (tgt and price and (raw.get("n_target") or 0) >= 1) else None
    s = raw.get("surprises") or []
    m["surprise_avg"] = sum(max(-30, min(30, x)) for x in s) / len(s) if s else None
    # --- profitability
    neg_equity = raw.get("bv") is not None and raw["bv"] <= 0
    m["negative_equity"] = neg_equity
    m["roe"] = None if neg_equity else raw.get("roe")
    m["opm_ttm"] = raw.get("opm")
    opms = [(a["op"] / a["rev"] * 100) for a in ann if a.get("op") is not None and a.get("rev")]
    npms = [(a["ni"] / a["rev"] * 100) for a in ann if a.get("ni") is not None and a.get("rev")]
    mrq, fy_end = _d(raw.get("mrq")), _d(ann[-1]["end"]) if ann else None
    after_fy = bool(mrq and fy_end and (mrq - fy_end).days > 45)
    m["opm_delta"] = None
    if opms and raw.get("opm") is not None:
        m["opm_delta"] = (raw["opm"] - opms[-1]) if after_fy else ((opms[-1] - opms[-2]) if len(opms) >= 2 else None)
        m["margin_basis"] = "OP"
    elif npms and raw.get("npm") is not None:
        m["opm_delta"] = (raw["npm"] - npms[-1]) if after_fy else ((npms[-1] - npms[-2]) if len(npms) >= 2 else None)
        m["margin_basis"] = "NI"
    # Margin history = fiscal years that end at least ~3 quarters before the latest quarter, i.e. the
    # years before the current run-rate (KR: last 3 actual years vs TTM / current-year estimate).
    hist_opms = [(a["op"] / a["rev"] * 100) for a in ann if a.get("op") is not None and a.get("rev")
                 and (not mrq or not _d(a["end"]) or (mrq - _d(a["end"])).days >= 270)]
    m["opm_hist_max"] = max(hist_opms) if hist_opms else None
    cur_m = raw.get("opm")
    hist = m["opm_hist_max"]
    m["peak_margin"] = bool(hist is not None and cur_m is not None and cur_m >= 15 and cur_m > max(hist, 0) * 1.15 + 3)
    # --- valuation
    yp = raw.get("y_price") or price
    mcap = raw.get("mcap")
    if mcap and yp and price:
        mcap = mcap * price / yp
    m["mcap"] = mcap
    m["book_yield"] = (eps_ttm / price * 100) if (eps_ttm is not None and price) else None
    if raw.get("div_rate") and price:
        m["div_yield"] = raw["div_rate"] / price * 100
    elif raw.get("div_yield") is not None:
        m["div_yield"] = raw["div_yield"]
    elif raw.get("has_summary"):
        m["div_yield"] = 0.0
    else:
        m["div_yield"] = None
    eq = next((a["eq"] for a in reversed(ann) if a.get("eq")), None)
    pbr_ann = (mcap / eq) if (mcap and eq and eq > 0) else None
    pb = raw.get("pb")
    if pb is not None and price and yp:
        pb = pb * price / yp
    if pb is not None and 0.05 < pb < 200 and (pbr_ann is None or 0.33 < pb / pbr_ann < 3):
        m["pbr"] = pb
    else:
        m["pbr"] = pbr_ann
    m["psr"] = (mcap / rev_ttm) if (mcap and rev_ttm and rev_ttm > 0) else None
    shares = (mcap / price) if (mcap and price) else None
    nis = [a["ni"] for a in ann if a.get("ni") is not None]
    if shares:
        nis += [e * shares for e in (e0, e1) if e is not None]
    m["norm_years"] = len(nis)
    m["norm_ni"] = sum(nis) / len(nis) if len(nis) >= 4 else None
    m["norm_per"] = (mcap / m["norm_ni"]) if (mcap and m["norm_ni"] and m["norm_ni"] > 0) else None
    # Aggregation helpers for sector rank (earnings in USD)
    m["ni_fy0"] = base * shares if (shares and base is not None) else None
    m["ni_fy1"] = e0 * shares if (shares and e0 is not None) else None
    m["ni_fy2"] = e1 * shares if (shares and e1 is not None) else None
    m["rev_fy1"], m["rev_fy2"] = y0.get("rev"), y1.get("rev")
    # --- stability
    debt, cash, ebitda = raw.get("debt"), raw.get("cash"), raw.get("ebitda")
    nd = (debt or 0) - (cash or 0) if (debt is not None or cash is not None) else None
    if nd is None:
        m["debt_ebitda"] = None
    elif nd <= 0:
        m["debt_ebitda"] = -1.0  # net cash
    elif ebitda and ebitda > 0:
        m["debt_ebitda"] = nd / ebitda
    elif ebitda is not None:
        m["debt_ebitda"] = 99.0  # negative EBITDA with net debt
    else:
        m["debt_ebitda"] = None
    m["quick_ratio"] = raw["quick"] * 100 if raw.get("quick") is not None else None
    years = [a["ni"] for a in ann if a.get("ni") is not None]
    m["consistency"] = (sum(1 for x in years if x > 0) / len(years)) if len(years) >= 2 else None
    m["consistency_years"] = (sum(1 for x in years if x > 0), len(years))
    m["ttm_op_negative"] = raw.get("opm") is not None and raw["opm"] < 0
    qn = [x for x in (raw.get("q_ni") or []) if x is not None]
    m["ni_down2"] = len(qn) >= 3 and qn[0] < qn[1] < qn[2]
    extend_metrics(m, raw, ann_all, price, mcap, mixed, today)
    if mixed:
        # Reporting currency differs and no FX rate: never divide a USD price by a CNY/EUR estimate.
        for k in ("fper", "peg", "norm_per", "norm_ni", "psr", "ni_fy0", "ni_fy1", "ni_fy2", "rev_fy1", "rev_fy2",
                  "eps_ntm", "eps_fy0", "eps_fy1", "eps_fy2", "fcf_yield", "buyback_yield", "shareholder_yield",
                  "per_band", "pbr_band", "per_band_pos", "pbr_band_pos"):
            m[k] = None
        m["fwd_eps_negative"] = False
        if pbr_ann is not None and m.get("pbr") == pbr_ann:
            m["pbr"] = None
    return m


def _band_pos(cur, vals):
    vals = [v for v in vals if v is not None]
    if cur is None or len(vals) < 3:
        return None
    lo, hi = min(vals), max(vals)
    if hi - lo < 1e-9:
        return 50.0
    return max(0.0, min(100.0, (cur - lo) / (hi - lo) * 100))


def extend_metrics(m, raw, ann, price, mcap, mixed, today):
    """v3.2 display/risk metrics: cash-flow quality, shareholder return, dilution, coverage,
    interest cover, fiscal-year-end valuation band, earnings calendar (all USD after FX conversion)."""
    def r6(x):
        return round(x / 1e6, 1) if x is not None else None
    cf = [a for a in ann if a.get("ocf") is not None or a.get("fcf") is not None]
    m["cf_hist"] = [[a["end"][:7], r6(a.get("ocf")), r6(a.get("capex")),
                     r6(a.get("fcf") if a.get("fcf") is not None else
                        (a["ocf"] + a["capex"] if a.get("ocf") is not None and a.get("capex") is not None else None)),
                     r6(a.get("ni")), r6(a.get("buyback")), r6(a.get("div"))] for a in cf[-4:]]
    last3 = cf[-3:]
    fcfs = [x[3] for x in m["cf_hist"][-3:] if x[3] is not None]
    m["fcf_3y"] = sum(fcfs) if len(fcfs) >= 2 else None  # $M
    m["fcf_neg_3y"] = len(fcfs) >= 3 and all(x < 0 for x in fcfs)
    ratios = [(a["ocf"] / a["ni"]) for a in last3 if a.get("ocf") is not None and a.get("ni") and a["ni"] > 0]
    m["ocf_ni"] = ratios[-1] if ratios else None
    m["ocf_ni_weak"] = sum(1 for x in ratios if x < 0.5) >= 2
    lastcf = cf[-1] if cf else {}
    fcf_last = m["cf_hist"][-1][3] * 1e6 if m["cf_hist"] and m["cf_hist"][-1][3] is not None else None
    m["fcf_yield"] = fcf_last / mcap * 100 if (fcf_last is not None and mcap) else None
    bb = -(lastcf.get("buyback") or 0) if lastcf.get("buyback") is not None else None
    dv = -(lastcf.get("div") or 0) if lastcf.get("div") is not None else None
    m["buyback_yield"] = bb / mcap * 100 if (bb is not None and mcap) else None
    m["shareholder_yield"] = ((bb or 0) + (dv or 0)) / mcap * 100 if (mcap and (bb is not None or dv is not None)) else None
    ni_last = lastcf.get("ni")
    m["payout"] = dv / ni_last * 100 if (dv is not None and ni_last and ni_last > 0) else None
    # Share count change over ~3 fiscal years (Yahoo split-adjusts the series; ratios outside 0.5-2 are
    # treated as a split artefact rather than dilution).
    sh = [(a["end"], a["shares"]) for a in ann if a.get("shares")]
    m["share_chg_3y"] = None
    if len(sh) >= 3:
        old = sh[-4][1] if len(sh) >= 4 else sh[0][1]
        ratio = sh[-1][1] / old if old else None
        if ratio and 0.5 < ratio < 2:
            m["share_chg_3y"] = (ratio - 1) * 100
    # Interest coverage = EBIT / interest expense (latest year with both).
    ic = next(((a["ebit"] / a["int_exp"]) for a in reversed(ann)
               if a.get("ebit") is not None and a.get("int_exp") and a["int_exp"] > 0), None)
    m["int_cover"] = ic
    nd = next(((a["debt"] - a["cash"]) for a in reversed(ann) if a.get("debt") is not None and a.get("cash") is not None), None)
    m["net_debt"] = r6(nd)
    # Fiscal-year-end valuation band: market cap at each FY end ~= today's cap x price ratio x share ratio.
    pers, pbrs, band_rows = [], [], []
    sh_now = sh[-1][1] if sh else None
    for a in ann:
        px_t = a.get("px")
        if not (px_t and price and mcap):
            continue
        sr = (a["shares"] / sh_now) if (a.get("shares") and sh_now) else 1.0
        if not 0.5 < sr < 2:
            sr = 1.0
        mc_t = mcap * (px_t / price) * sr
        pe = mc_t / a["ni"] if (a.get("ni") and a["ni"] > 0) else None
        pb = mc_t / a["eq"] if (a.get("eq") and a["eq"] > 0) else None
        if pe is not None and pe > 300:
            pe = None
        pers.append(pe)
        pbrs.append(pb)
        band_rows.append([a["end"][:7], round(pe, 1) if pe else None, round(pb, 2) if pb else None])
    m["val_hist"] = band_rows
    pv = [x for x in pers if x]
    bv = [x for x in pbrs if x]
    m["per_band"] = [min(pv), _median(pv), max(pv)] if len(pv) >= 3 else None
    m["pbr_band"] = [min(bv), _median(bv), max(bv)] if len(bv) >= 3 else None
    m["per_band_pos"] = _band_pos(m.get("per"), pv) if m["per_band"] else None
    m["pbr_band_pos"] = _band_pos(m.get("pbr"), bv) if m["pbr_band"] else None
    # Earnings calendar / surprise history
    ne = raw.get("next_earnings")
    m["next_earnings"] = ne
    nd_ = _d(ne)
    m["days_to_earnings"] = (nd_ - today).days if nd_ else None
    m["surprise_hist"] = raw.get("surprise_hist") or []
    n_cov = max(m.get("n_est") or 0, m.get("n_target") or 0)
    m["thin_coverage"] = bool(m.get("has_consensus")) and n_cov < 3


# --------------------------------------------------------------------------
# Model (mirrors scripts/update_fundamentals.py fundamental-v3)
# --------------------------------------------------------------------------

def band(x, pts):
    if x is None:
        return None
    if x <= pts[0][0]:
        return pts[0][1]
    for (x0, s0), (x1, s1) in zip(pts, pts[1:]):
        if x <= x1:
            return s0 + (s1 - s0) * (x - x0) / (x1 - x0)
    return pts[-1][1]


BANDS = {
    "eps_growth_fwd": [(-30, 0), (0, .35), (10, .55), (20, .7), (40, .85), (80, 1)],
    "eps_growth_fwd2": [(-20, 0), (0, .35), (5, .5), (15, .72), (30, .88), (50, 1)],
    "sales_growth_fwd": [(-15, 0), (0, .3), (5, .5), (10, .65), (20, .82), (40, 1)],
    "np_yoy_q": [(-40, 0), (-10, .2), (0, .38), (15, .6), (30, .75), (60, .9), (100, 1)],
    "roe": [(-10, 0), (0, .15), (5, .35), (10, .55), (15, .72), (20, .85), (30, 1)],
    "opm_ttm": [(-10, 0), (0, .15), (5, .4), (10, .6), (15, .75), (25, .9), (35, 1)],
    "opm_delta": [(-5, 0), (-2, .25), (0, .45), (2, .65), (4, .82), (8, 1)],
    # US multiples run higher than KR: absolute bands shifted, then blended 50/50 with sector percentile.
    "fper": [(5, 1), (10, .9), (15, .75), (20, .6), (28, .42), (40, .22), (70, 0)],
    "peg": [(.3, 1), (.6, .9), (1, .7), (1.5, .5), (2.5, .25), (4, 0)],
    "book_yield": [(0, 0), (2, .3), (4, .55), (6, .72), (9, .88), (13, 1)],
    "div_yield": [(0, 0), (1, .3), (2, .55), (3, .72), (5, .9), (7, 1)],
    "psr": [(1, 1), (2, .85), (4, .65), (7, .45), (12, .25), (20, .1), (40, 0)],
    "pbr": [(.5, 1), (1, .8), (1.5, .65), (2.5, .45), (4, .25), (6, .08), (9, 0)],
    "norm_per": [(5, 1), (8, .85), (12, .68), (18, .48), (28, .22), (45, 0)],
    "revision_3m": [(-15, 0), (-5, .2), (0, .45), (3, .6), (8, .8), (15, 1)],
    "revision_1m": [(-8, 0), (-3, .2), (0, .45), (1.5, .6), (4, .8), (8, 1)],
    "upside": [(-10, 0), (0, .2), (10, .4), (20, .6), (35, .8), (50, 1)],
    # v3.2: upside saturates at +30% (targets lag in drawdowns), blended with the 1M change in the mean target.
    "target_signal": [(-10, 0), (0, .25), (10, .5), (20, .75), (30, 1)],
    "target_chg_1m": [(-10, 0), (-3, .25), (0, .5), (3, .7), (8, .9), (15, 1)],
    "debt_ebitda": [(-1, 1), (0, .95), (1, .8), (2, .62), (3, .45), (4, .25), (6, 0)],
    "quick_ratio": [(50, .1), (80, .35), (100, .55), (150, .8), (200, 1)],
    "consistency": [(0, 0), (1, 1)],
}
LOWER_BETTER = {"fper", "peg", "psr", "debt_ebitda", "pbr", "norm_per"}
RELATIVE = {"opm_ttm", "roe", "fper", "book_yield", "eps_growth_fwd", "psr", "sales_growth_fwd", "pbr", "norm_per"}
LABELS = {
    "eps_growth_fwd": "EPS 성장(올해 컨센서스)", "eps_growth_fwd2": "내년 EPS 성장(지속성)",
    "sales_growth_fwd": "매출 성장(올해 컨센서스)", "np_yoy_q": "최근 분기 순이익 YoY",
    "roe": "ROE", "opm_ttm": "영업이익률(TTM)", "opm_delta": "이익률 개선",
    "fper": "12M Forward PER", "peg": "PEG", "book_yield": "이익수익률(TTM EPS/주가)",
    "div_yield": "배당수익률", "psr": "PSR", "pbr": "PBR", "norm_per": "정상화 PER(다년 평균 이익)",
    "revision_3m": "EPS 추정치 Revision 3M", "revision_1m": "EPS 추정치 Revision 1M",
    "upside": "목표주가 상승여력", "target_signal": "목표가 신호(상승여력 30% 상한 + 1M 목표가 변화)",
    "debt_ebitda": "순차입금/EBITDA",
    "quick_ratio": "당좌비율", "consistency": "이익 일관성",
}
GROUPS = {"growth": "성장성", "profitability": "수익성", "valuation": "밸류에이션",
          "estimates": "실적 전망·Revision", "stability": "재무안정성"}
_EST = [("estimates", "revision_3m", 10), ("estimates", "revision_1m", 5), ("estimates", "target_signal", 5)]
COVERAGE_KEYS = {"revision_3m", "revision_1m", "target_signal"}  # shrunk toward neutral when < 3 analysts
MIN_ANALYSTS = 3
_STAB = [("stability", "debt_ebitda", 4), ("stability", "quick_ratio", 3), ("stability", "consistency", 3)]
MODELS = {
    "default": {"label": "표준모델 (성장·수익·밸류·전망·안정)", "items": [
        ("growth", "eps_growth_fwd", 9), ("growth", "sales_growth_fwd", 6), ("growth", "np_yoy_q", 6), ("growth", "eps_growth_fwd2", 4),
        ("profitability", "roe", 10), ("profitability", "opm_ttm", 6), ("profitability", "opm_delta", 4),
        ("valuation", "fper", 10), ("valuation", "peg", 8), ("valuation", "book_yield", 4), ("valuation", "div_yield", 3),
        *_EST, *_STAB]},
    "cyclical": {"label": "경기민감 모델 (PBR·정상화 PER·이익 지속성)", "items": [
        ("growth", "eps_growth_fwd", 9), ("growth", "sales_growth_fwd", 6), ("growth", "np_yoy_q", 5), ("growth", "eps_growth_fwd2", 5),
        ("profitability", "roe", 10), ("profitability", "opm_ttm", 6), ("profitability", "opm_delta", 4),
        ("valuation", "pbr", 9), ("valuation", "norm_per", 8), ("valuation", "fper", 4), ("valuation", "div_yield", 4),
        *_EST, *_STAB]},
    "financial": {"label": "금융·보험 모델 (ROE·이익수익률·배당)", "items": [
        ("growth", "eps_growth_fwd", 10), ("growth", "np_yoy_q", 6), ("growth", "eps_growth_fwd2", 4),
        ("profitability", "roe", 16), ("profitability", "opm_delta", 4),
        ("valuation", "book_yield", 10), ("valuation", "fper", 8), ("valuation", "div_yield", 12),
        *_EST,
        ("stability", "consistency", 10)]},
    "reit": {"label": "리츠 모델 (배당·PBR·매출성장·레버리지)", "items": [
        ("growth", "sales_growth_fwd", 10), ("growth", "eps_growth_fwd", 6), ("growth", "eps_growth_fwd2", 4),
        ("profitability", "opm_ttm", 10), ("profitability", "opm_delta", 5),
        ("valuation", "div_yield", 15), ("valuation", "pbr", 8), ("valuation", "fper", 7),
        *_EST,
        ("stability", "debt_ebitda", 8), ("stability", "consistency", 7)]},
    "bio": {"label": "바이오 모델 (매출성장·PSR·현금안정성)", "items": [
        ("growth", "sales_growth_fwd", 12), ("growth", "np_yoy_q", 6), ("growth", "eps_growth_fwd", 6), ("growth", "eps_growth_fwd2", 4),
        ("profitability", "opm_ttm", 7), ("profitability", "opm_delta", 5), ("profitability", "roe", 5),
        ("valuation", "psr", 7), ("valuation", "fper", 5), ("valuation", "book_yield", 3),
        *_EST,
        ("stability", "debt_ebitda", 6), ("stability", "quick_ratio", 8), ("stability", "consistency", 6)]},
}
for _k, _v in MODELS.items():
    assert sum(w for _, _, w in _v["items"]) == 100, f"model {_k} weights must sum to 100"
# Memory, energy E&P, battery/materials, metals, transport, fertilizer: earnings peak with margins.
CYCLICAL_SECTORS = {"US02", "US19", "US26", "US27", "US42", "US43"}
MODEL_BY_SECTOR = {"US32": "financial", "US33": "financial", "US34": "financial",
                   "US37": "reit", "US29": "bio", **{k: "cyclical" for k in CYCLICAL_SECTORS}}
NEUTRAL = 0.5
PEAK_CAP = 0.5          # peak margins with flat/falling estimates (KR rule)
PEAK_CAP_RISING = 0.75  # peak margins but estimates still rising: 3M revision > 0 and FY+2 growth > 0
QUALITY_PENALTY_MAX = 3
# Net debt / EBITDA penalty threshold: regulated utilities and REITs run structurally higher leverage.
LEVERAGE_LIMIT = {"US17": 7, "US21": 7, "US37": 8}
# Regulated utilities / renewables fund rate-base capex with debt: negative FCF is structural, not a quality flag.
REGULATED_CAPEX = {"US17", "US21"}


def fmt_reason(key, m, note=None):
    v = m.get(key)
    if key == "target_signal" and m.get("upside") is None and m.get("target_chg_1m") is None:
        return "목표가 없음 · 중립 50%"
    if v is None and key not in ("fper", "target_signal"):
        return "데이터 없음 · 중립 50%"
    try:
        if key == "eps_growth_fwd":
            return f"FY {m.get('fy1')} EPS {m['eps_fy1']:.2f} (전년 {m['eps_fy0']:.2f}) {v:+.1f}%"
        if key == "eps_growth_fwd2":
            return f"FY {m.get('fy2')} EPS {m['eps_fy2']:.2f} · {v:+.1f}%"
        if key == "sales_growth_fwd":
            return f"올해 매출 컨센서스 {v:+.1f}%"
        if key == "np_yoy_q":
            return f"최근 분기 순이익 {v:+.1f}% YoY"
        if key == "roe":
            return f"ROE {v:.1f}% (TTM)"
        if key == "opm_ttm":
            return f"영업이익률 {v:.1f}% (TTM)"
        if key == "opm_delta":
            basis = "순이익률" if m.get("margin_basis") == "NI" else "영업이익률"
            return f"{basis} {v:+.1f}%p (직전 회계연도 대비)"
        if key == "fper":
            if note == "ttm":
                return f"컨센서스 없음 · TTM PER {m['per']:.1f}배로 대체"
            if v is None:
                return "데이터 없음 · 중립 50%"
            return f"NTM EPS {m['eps_ntm']:.2f} → {v:.1f}배"
        if key == "peg":
            return f"PEG {v:.2f} (EPS 2년 CAGR {m['peg_growth']:.1f}%)"
        if key == "book_yield":
            return f"이익수익률 {v:.1f}% (TTM EPS ÷ 주가)"
        if key == "div_yield":
            return f"배당수익률 {v:.2f}%"
        if key == "psr":
            return f"PSR {v:.1f}배"
        if key == "pbr":
            return f"PBR {v:.2f}배"
        if key == "norm_per":
            return f"정상화 PER {v:.1f}배 ({m.get('norm_years')}개 연도 평균 순이익)"
        if key == "revision_3m":
            if note == "1m_proxy":
                return f"90일 추정 이력 없음 · 1M {m['revision_1m']:+.1f}%로 대체"
            return f"NTM EPS 90일 전 대비 {v:+.1f}%"
        if key == "revision_1m":
            return f"NTM EPS 30일 전 대비 {v:+.1f}% (상향 {m.get('rev_up30') or 0:.0f} / 하향 {m.get('rev_down30') or 0:.0f})"
        if key == "upside":
            return f"평균 목표가 ${m['target']:.2f} · {v:+.1f}% ({m.get('n_target') or 0:.0f}명)"
        if key == "target_signal":
            up = m.get("upside")
            base = (f"평균 목표가 ${m['target']:.2f} · 상승여력 {up:+.1f}%" + (" (30%에서 만점)" if up > 30 else "")
                    + f" · {m.get('n_target') or 0:.0f}명") if up is not None else "목표가 없음"
            tc = m.get("target_chg_1m")
            if tc is not None:
                return base + f" · 목표가 1M {tc:+.1f}% (상승여력 40% + 목표가 변화 60%)"
            return base + " · 목표가 이력 20거래일 미만 → 상승여력만 반영"
        if key == "debt_ebitda":
            if v == -1.0:
                return "순현금"
            if v == 99.0:
                return "EBITDA 적자 · 순차입"
            return f"순차입금/EBITDA {v:.1f}배"
        if key == "quick_ratio":
            return f"당좌비율 {v:.0f}%"
        if key == "consistency":
            k, n = m.get("consistency_years") or (0, 0)
            return f"최근 {n}개 회계연도 중 {k}년 흑자"
    except (TypeError, ValueError, KeyError):
        pass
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
    if key == "fper":
        if m.get("fwd_eps_negative"):
            return "NEG", None
        if v is None and m.get("per"):
            return m["per"], "ttm"
    if key == "peg" and v is None and m.get("fper") and m.get("peg_growth") is not None and m["peg_growth"] <= 0:
        return "NOGROWTH", None
    if key == "norm_per" and v is None and m.get("norm_ni") is not None and m["norm_ni"] <= 0:
        return "NEG", None
    if key == "revision_3m" and v is None and m.get("revision_1m") is not None:
        return m["revision_1m"], "1m_proxy"
    if key == "target_signal":
        up, tc = m.get("upside"), m.get("target_chg_1m")
        if up is None and tc is None:
            return None, None
        s_up = band(min(up, 30.0), BANDS["target_signal"]) if up is not None else None
        s_tc = band(tc, BANDS["target_chg_1m"]) if tc is not None else None
        if s_up is not None and s_tc is not None:
            return ("SCORE", 0.4 * s_up + 0.6 * s_tc), None
        return ("SCORE", s_up if s_up is not None else s_tc), None
    return v, None


def peak_cap_for(m):
    """Peak-margin cap (cyclicals): 75% while estimates still rise, otherwise 50%."""
    r3, g2 = m.get("revision_3m"), m.get("eps_growth_fwd2")
    rising = r3 is not None and r3 > 0 and g2 is not None and g2 > 0
    return (PEAK_CAP_RISING, "추정치 상향 중(Revision 3M·내년 성장 +) → 상한 75%") if rising else \
        (PEAK_CAP, "추정치 정체·하향 또는 내년 역성장 → 상한 50%")


def score_item(m, model_key, peer_values, all_values):
    model = MODELS[model_key]
    peak_margin = model_key == "cyclical" and bool(m.get("peak_margin"))
    cap, cap_note = peak_cap_for(m)
    thin = bool(m.get("thin_coverage"))
    n_cov = max(m.get("n_est") or 0, m.get("n_target") or 0)
    detail, groups = [], {g: {"earned": 0.0, "max": 0.0} for g in GROUPS}
    available = total_w = 0.0
    for group, key, weight in model["items"]:
        total_w += weight
        v, note = metric_value_for_score(key, m)
        reason = None
        if v == "NEG":
            s, has = 0.0, True
            reason = "NTM EPS 적자 · 0점" if key == "fper" else "다년 평균 순이익 적자 · 0점"
        elif v == "NOGROWTH":
            s, has = 0.15, True
            reason = "EPS 성장 없음 · PEG 산출 불가"
        elif v is None:
            s, has = NEUTRAL, False
        elif isinstance(v, tuple) and v[0] == "SCORE":
            s, has = v[1], True
        else:
            has = True
            s = band(v, BANDS["revision_1m" if note == "1m_proxy" else key])
            if key in RELATIVE:
                p = percentile(peer_values.get(key) or [], v, key in LOWER_BETTER)
                if p is None:
                    p = percentile(all_values.get(key) or [], v, key in LOWER_BETTER)
                if p is not None:
                    s = 0.5 * s + 0.5 * p
            if peak_margin and key in ("roe", "opm_ttm", "opm_delta") and s > cap:
                s = cap
                reason = fmt_reason(key, m) + f" · 최근 4개 회계연도 최고 이익률 {m.get('opm_hist_max') or 0:.0f}% 크게 초과 · {cap_note}"
        if has and thin and key in COVERAGE_KEYS:
            s = NEUTRAL + (s - NEUTRAL) * 0.5
            reason = (reason or fmt_reason(key, m, note)) + f" · 애널리스트 {n_cov:.0f}명(3명 미만) → 중립 쪽 50% 축소"
        if has:
            available += weight
        earned = round(weight * max(0.0, min(1.0, s)), 2)
        groups[group]["earned"] += earned
        groups[group]["max"] += weight
        detail.append([group, key, weight, earned, 1 if has else 0, reason or fmt_reason(key, m, note)])
    base = sum(d[3] for d in detail)
    pen = []
    if m.get("ttm_op_negative"):
        pen.append((3 if model_key == "bio" else 6, "최근 4분기(TTM) 영업적자"))
    if model_key != "financial":
        de, lim = m.get("debt_ebitda"), m.get("lev_limit") or 5
        if de == 99.0:
            pen.append((4, "EBITDA 적자 상태의 순차입"))
        elif de is not None and de > lim:
            pen.append((4, f"순차입금/EBITDA {de:.1f}배 ({lim}배 초과)"))
    if m.get("ni_down2") and (m.get("np_yoy_q") or 0) < 0:
        pen.append((2, "순이익 2개 분기 연속 감소 + 전년동기 대비 감소"))
    g1, g2 = m.get("eps_growth_fwd"), m.get("eps_growth_fwd2")
    if model_key == "cyclical" and g1 is not None and g2 is not None and g1 >= 15 and g2 <= g1 / 3 and g2 < 15:
        pen.append((3, f"이익 정점 신호: FY {m.get('fy2')} EPS {g2:+.1f}% (올해 {g1:+.1f}%의 1/3 이하)"))
    # v3.2 earnings quality / dilution (max 3): accrual-heavy profits, persistent cash burn, share issuance.
    q = []
    if model_key not in ("financial", "reit"):
        if m.get("ocf_ni_weak"):
            q.append((2, "이익의 질: 영업현금흐름/순이익 0.5 미만 (최근 3년 중 2년)"))
        elif m.get("fcf_neg_3y") and not m.get("regulated_capex"):
            q.append((2, "잉여현금흐름(FCF) 3년 연속 적자"))
    sc3 = m.get("share_chg_3y")
    if sc3 is not None and sc3 > 10:
        q.append((2, f"주식 희석: 발행주식수 3년 {sc3:+.1f}%"))
    if q:
        qsum = min(QUALITY_PENALTY_MAX, sum(p for p, _ in q))
        if len(q) > 1:
            pen.append((qsum, " + ".join(l for _, l in q)))
        else:
            pen.append((qsum, q[0][1]))
    penalty = min(15, sum(p for p, _ in pen))
    total = max(0.0, base - penalty)
    coverage = available / total_w if total_w else 0
    status = "OK" if coverage >= 0.6 else ("LOW" if coverage >= 0.4 else "INSUFFICIENT")
    out = {"total": round(total, 1), "base": round(base, 1), "penalty": penalty,
           "penalties": [[p, l] for p, l in pen], "model": model_key,
           "coverage": round(coverage, 2), "status": status,
           "groups": {g: [round(v["earned"], 1), v["max"]] for g, v in groups.items() if v["max"]},
           "detail": detail}
    flags = []
    if peak_margin:
        flags.append("peak_margin")
        out["peak_cap"] = cap
    if thin:
        flags.append("thin_coverage")
    if flags:
        out["flags"] = flags
    return out


def grade(total, status):
    if status == "INSUFFICIENT":
        return "데이터 부족"
    for cut, name in ((85, "Best"), (75, "매력"), (65, "관심"), (55, "중립"), (45, "주의"), (35, "경고")):
        if total >= cut:
            return name
    return "위험"


# --------------------------------------------------------------------------
# Sector rank (mirrors KR build_sector_rank; structural 10 -> earnings surprise 10)
# --------------------------------------------------------------------------

SEMI_CHAIN = ["US01", "US02", "US03", "US04", "US05", "US06"]
SEMI_CAP = 3
SECTOR_WEIGHTS = [
    ("revision", "EPS Revision 3M(중앙값)", 20),
    ("breadth", "추정치 상향 순비율 1M", 10),
    ("growth1", "합산 순이익 성장 FY+1(내년)", 15),
    ("growth2", "합산 매출 성장 FY+1(내년)", 10),
    ("val1", "밸류에이션 ① 합산 Fwd PER (경기민감: PBR)", 10),
    ("val2", "밸류에이션 ② PEG (경기민감: 정상화 PER)", 10),
    ("quality", "Fundamental 65점+ 종목 비율", 15),
    ("surprise", "실적 서프라이즈(최근 4분기 중앙값)", 10),
]
assert sum(w for _, _, w in SECTOR_WEIGHTS) == 100
SECTOR_MISSING = 0.4


def _median(vals):
    v = sorted(x for x in vals if x is not None)
    if not v:
        return None
    n = len(v)
    return v[n // 2] if n % 2 else (v[n // 2 - 1] + v[n // 2]) / 2


def _cap_weighted(pairs):
    pairs = [(mc, x) for mc, x in pairs if mc and x and x > 0]
    if not pairs:
        return None
    return sum(mc for mc, _ in pairs) / sum(mc / x for mc, x in pairs)


def _sector_label(score):
    for cut, name in ((80, "매우 우호"), (70, "우호"), (60, "관심"), (50, "중립"), (40, "둔화"), (30, "약세")):
        if score >= cut:
            return name
    return "회피"


def _sum_growth(pairs):
    """Aggregate growth over members with a positive base (loss-makers would distort the ratio)."""
    pairs = [(a, b) for a, b in pairs if a is not None and b is not None]
    if not pairs:
        return None, 0, False
    turn = sum(a for a, _ in pairs) <= 0 < sum(b for _, b in pairs)
    pos = [(a, b) for a, b in pairs if a > 0]
    if not pos:
        return None, len(pairs), turn
    s0, s1 = sum(a for a, _ in pos), sum(b for _, b in pos)
    return (s1 / s0 - 1) * 100, len(pos), turn


def build_sector_rank(items, sectors, market_items, asof):
    raw = []
    for s in sectors:
        key = s["key"]
        mem = [it for it in items.values() if it.get("sector_key") == key and it.get("score")]
        ranked = sorted([it for it in mem if it["score"]["status"] != "INSUFFICIENT"],
                        key=lambda it: (-it["score"]["total"], -(it["metrics"].get("mcap") or 0)))
        ms = [it["metrics"] for it in mem]
        g0, n0, _ = _sum_growth([(m.get("ni_fy0"), m.get("ni_fy1")) for m in ms])
        g1, n1, turn = _sum_growth([(m.get("ni_fy1"), m.get("ni_fy2")) for m in ms])
        rg1, nr, _ = _sum_growth([(m.get("rev_fy1"), m.get("rev_fy2")) for m in ms])
        full = [m for m in ms if m.get("ni_fy0") is not None and m["ni_fy0"] > 0 and m.get("ni_fy2") is not None]
        s0, s2 = sum(m["ni_fy0"] for m in full), sum(m["ni_fy2"] for m in full)
        cagr = ((s2 / s0) ** 0.5 - 1) * 100 if full and s0 > 0 and s2 > 0 else None
        rev3 = [m["revision_3m"] for m in ms if m.get("revision_3m") is not None]
        rev1 = [m["revision_1m"] for m in ms if m.get("revision_1m") is not None]
        breadth = (sum(1 for x in rev1 if x > 0.5) - sum(1 for x in rev1 if x < -0.5)) / len(rev1) * 100 if rev1 else None
        surpr = [m["surprise_avg"] for m in ms if m.get("surprise_avg") is not None]
        cyc = key in CYCLICAL_SECTORS
        agg_pe = _cap_weighted([(m.get("mcap"), m.get("fper")) for m in ms])
        agg_pbr = _cap_weighted([(m.get("mcap"), m.get("pbr")) for m in ms])
        agg_npe = _cap_weighted([(m.get("mcap"), m.get("norm_per")) for m in ms])
        peg = agg_pe / cagr if (agg_pe and cagr and cagr > 0) else None
        quality = sum(1 for it in ranked if it["score"]["total"] >= 65) / len(ranked) * 100 if ranked else None
        mk = [market_items.get(it["ticker"]) or {} for it in mem]
        raw.append({
            "key": key, "label": s.get("label"), "cyclical": cyc, "semi_chain": key in SEMI_CHAIN,
            "n_members": len(mem), "n_ranked": len(ranked), "n_growth": n1, "n_rev": len(rev3), "n_rev1": len(rev1),
            "n_surprise": len(surpr), "n_consensus": sum(1 for m in ms if m.get("has_consensus")),
            "turnaround": turn,
            "rev3m": _median(rev3), "breadth": breadth, "g0": g0, "g1": g1, "rg1": rg1, "cagr2": cagr,
            "agg_pe": agg_pe, "agg_pbr": agg_pbr, "agg_norm_pe": agg_npe, "peg": peg,
            "surprise": _median(surpr),
            "quality": quality, "median_score": _median([it["score"]["total"] for it in ranked]),
            "r20": _median([x.get("return20d") for x in mk]), "r60": _median([x.get("return60d") for x in mk]),
            "reps": [{"ticker": it["ticker"], "name": it.get("name"), "score": it["score"]["total"]} for it in ranked[:3]],
            "_nr": nr,
        })

    def pctl(vals, v, lower=False):
        vals = [x for x in vals if x is not None]
        if v is None or not vals:
            return None
        below = sum(1 for x in vals if x < v)
        eq = sum(1 for x in vals if x == v)
        p = (below + 0.5 * eq) / len(vals)
        return 1 - p if lower else p

    col = {k: [r[k] for r in raw] for k in ("rev3m", "breadth", "g1", "rg1", "agg_pe", "agg_pbr",
                                            "agg_norm_pe", "peg", "quality", "surprise")}
    for r in raw:
        vals = {
            "revision": (r["rev3m"], pctl(col["rev3m"], r["rev3m"]), r["n_rev"]),
            "breadth": (r["breadth"], pctl(col["breadth"], r["breadth"]), r["n_rev1"]),
            "growth1": (r["g1"], pctl(col["g1"], r["g1"]), r["n_growth"]),
            "growth2": (r["rg1"], pctl(col["rg1"], r["rg1"]), r.pop("_nr")),
            "quality": (r["quality"], pctl(col["quality"], r["quality"]), r["n_ranked"]),
            "surprise": (r["surprise"], pctl(col["surprise"], r["surprise"]), r["n_surprise"]),
        }
        if r["cyclical"]:
            vals["val1"] = (r["agg_pbr"], pctl(col["agg_pbr"], r["agg_pbr"], True), r["n_members"])
            vals["val2"] = (r["agg_norm_pe"], pctl(col["agg_norm_pe"], r["agg_norm_pe"], True), r["n_members"])
        else:
            vals["val1"] = (r["agg_pe"], pctl(col["agg_pe"], r["agg_pe"], True), r["n_members"])
            peg_p = pctl(col["peg"], r["peg"], True) if r["peg"] is not None else (0.1 if r["agg_pe"] else None)
            vals["val2"] = (r["peg"], peg_p, r["n_growth"])
        factors, total = {}, 0.0
        for k, label, w in SECTOR_WEIGHTS:
            v, p, n = vals[k]
            if p is None:
                p = SECTOR_MISSING
            else:
                p = 0.5 + (p - 0.5) * min(1.0, n / 6)
            pts = w * p
            total += pts
            factors[k] = {"label": label, "value": v, "pts": round(pts, 1), "max": w, "n": n}
        r["score"] = round(total, 1)
        r["factors"] = factors
        r["attractiveness"] = _sector_label(r["score"])
        g0, g1, rv3 = r["g0"], r["g1"], r["rev3m"]
        peak, peak_sig, rec_sig = False, [], []
        if g0 is not None and g1 is not None and g0 >= 15 and g1 <= g0 / 3 and g1 < 15:
            peak = True
            peak_sig.append(f"내년 합산 순이익 {g1:+.0f}% (올해 {g0:+.0f}%의 1/3 이하)")
        if rv3 is not None and rv3 < -3 and g0 is not None and g0 >= 15:
            peak_sig.append(f"고성장 중 3M 추정치 {rv3:+.1f}% 하향")
        early = bool(g0 is not None and g0 < 0 and g1 is not None and g1 > 10 and rv3 is not None and rv3 >= 0)
        if early:
            rec_sig.append(f"올해 이익 {g0:+.0f}% 감소 후 내년 {g1:+.0f}% 반등 · 추정치 {rv3:+.1f}%")
        if early:
            cyc_label = "초기회복"
        elif peak:
            cyc_label = "Peak 경계"
        elif g1 is None:
            cyc_label = "흑자전환 기대" if r.get("turnaround") else "확인 필요"
        elif g1 >= 25 and (g0 or 0) >= 12:
            cyc_label = "고성장"
        elif g1 >= 8:
            cyc_label = "성장"
        elif g1 >= 0:
            cyc_label = "완만"
        elif g1 >= -10:
            cyc_label = "둔화"
        else:
            cyc_label = "침체"
        if rv3 is not None and cyc_label not in ("확인 필요", "흑자전환 기대"):
            cyc_label += " · 추정↑" if rv3 > 1 else (" · 추정↓" if rv3 < -1 else "")
        r.update({"cycle": cyc_label, "peak_warning": peak, "peak_signals": peak_sig,
                  "early_recovery": early, "recovery_signals": rec_sig})
        parts = []
        if rv3 is not None:
            parts.append(f"Revision 3M {rv3:+.1f}%")
        if r["breadth"] is not None:
            parts.append(f"상향 순비율 {r['breadth']:+.0f}%")
        if g1 is not None:
            parts.append(f"순이익 올해 {g0:+.0f}% · 내년 {g1:+.0f}%" if g0 is not None else f"순이익 내년 {g1:+.0f}%")
        if r["cyclical"] and r["agg_pbr"]:
            parts.append(f"PBR {r['agg_pbr']:.2f}x" + (f" · 정상화 PER {r['agg_norm_pe']:.1f}x" if r["agg_norm_pe"] else ""))
        elif r["agg_pe"]:
            parts.append(f"Fwd PER {r['agg_pe']:.1f}x" + (f" · PEG {r['peg']:.2f}" if r["peg"] else ""))
        if r["quality"] is not None:
            parts.append(f"65점+ {r['quality']:.0f}%")
        r["reason"] = " · ".join(parts)

    raw.sort(key=lambda r: (-r["score"], r["key"]))
    top10, semi_n = [], 0
    for i, r in enumerate(raw, 1):
        r["rank"], r["top10_rank"], r["capped"] = i, None, False
        if len(top10) >= 10 or r["n_members"] == 0:
            continue
        if r["semi_chain"]:
            if semi_n >= SEMI_CAP:
                r["capped"] = True
                continue
            semi_n += 1
        top10.append(r["key"])
        r["top10_rank"] = len(top10)
    return {
        "as_of": asof,
        "method": "Sector 투자점수 100 = EPS Revision 3M 20 + 추정치 상향 순비율 10 + 합산 순이익 성장(내년) 15 "
                  "+ 합산 매출 성장(내년) 10 + 밸류에이션 20(합산 Fwd PER·PEG / 경기민감은 PBR·정상화 PER) "
                  "+ Fundamental 65점+ 종목 비율 15 + 실적 서프라이즈 10. 각 항목은 44개 Sector 내 백분위로 환산하고, "
                  "데이터 종목 수가 6개 미만이면 중립 쪽으로 축소합니다. 주가 수익률(20D/60D)은 참고용이며 점수에 넣지 않습니다.",
        "weights": [[k, label, w] for k, label, w in SECTOR_WEIGHTS],
        "semi_chain": SEMI_CHAIN, "semi_cap": SEMI_CAP,
        "top10": top10, "rows": raw,
    }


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


def load_json(p, default):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except Exception:
        return default


def _collected_after_close(prev, asof):
    """True when the previous collection already happened after the as-of session close (16:30 ET)."""
    try:
        got = datetime.fromisoformat(prev["meta"]["collected_at"]).astimezone(ET)
        d = date.fromisoformat(asof)
    except Exception:
        return False
    return got >= datetime(d.year, d.month, d.day, 16, 30, tzinfo=ET)


KEEP_METRICS = ("fy1", "fy2", "n_est", "has_consensus", "eps_fy0", "eps_fy1", "eps_fy2", "eps_ntm", "eps_ttm",
                "eps_growth_fwd", "eps_growth_fwd2", "sales_growth_fwd", "sales_growth_fwd2", "np_yoy_q",
                "fper", "per", "peg", "peg_growth", "revision_3m", "revision_1m", "rev_up30", "rev_down30",
                "target", "n_target", "upside", "surprise_avg", "roe", "opm_ttm", "opm_delta", "margin_basis",
                "opm_hist_max", "peak_margin", "negative_equity", "mcap", "book_yield", "div_yield", "pbr", "psr",
                "norm_per", "norm_years", "debt_ebitda", "quick_ratio", "consistency", "ttm_op_negative",
                "ni_fy0", "ni_fy1", "ni_fy2", "rev_fy1", "rev_fy2", "fwd_eps_negative", "norm_ni", "consistency_years",
                "fin_ccy",
                # v3.2
                "target_chg_1m", "thin_coverage", "cf_hist", "fcf_3y", "fcf_neg_3y", "ocf_ni", "ocf_ni_weak", "fcf_yield",
                "buyback_yield", "shareholder_yield", "payout", "share_chg_3y", "int_cover", "net_debt", "val_hist",
                "per_band", "pbr_band", "per_band_pos", "pbr_band_pos", "next_earnings", "days_to_earnings",
                "surprise_hist", "regulated_capex")


def load_history():
    h = load_json(HISTORY_PATH, {})
    rows = h.get("rows") if isinstance(h, dict) else None
    return rows if isinstance(rows, dict) else {}


def history_lookup(rows, asof, lo, hi):
    """Snapshot dated between asof-hi and asof-lo days (closest to the middle), or (None, None)."""
    d0 = _d(asof)
    if not d0:
        return None, None
    best = None
    for ds in rows:
        d = _d(ds)
        if not d:
            continue
        gap = (d0 - d).days
        if lo <= gap <= hi:
            key = abs(gap - (lo + hi) / 2)
            if best is None or key < best[0]:
                best = (key, ds)
    return (best[1], rows[best[1]]) if best else (None, None)


def previous_snapshot(rows, asof):
    prior = sorted(ds for ds in rows if ds < asof)
    return (prior[-1], rows[prior[-1]]) if prior else (None, None)


def main():
    market = load_json(MARKET_PATH, {})
    cfg = load_json(CONFIG_PATH, {})
    prev = load_json(OUT_PATH, {})
    prev_raw = load_json(RAW_PATH, {})
    prev_items = prev_raw.get("items") or {}
    mitems = {x["ticker"]: x for x in market.get("items") or [] if x.get("ticker")}
    universe = sorted(t for t, x in mitems.items() if x.get("indices"))
    if not universe:
        print("us-fundamentals: no index universe in us-market.json; keeping previous file")
        return 0
    asof = (market.get("meta") or {}).get("as_of") or datetime.now(ET).date().isoformat()
    today = datetime.now(ET).date()
    sectors = cfg.get("sectors") or []
    labels = {s["key"]: s["label"] for s in sectors}

    rescore_only = RESCORE_ONLY
    pm = prev.get("meta") or {}
    if (not rescore_only and not FORCE and not FIXTURE_DIR and prev_items and _collected_after_close(prev, asof)
            and pm.get("model_version") == MODEL_VERSION and pm.get("as_of") == asof):
        print(f"us-fundamentals: already collected after the {asof} close with {MODEL_VERSION}; nothing to do")
        return 0

    raws, fetch_meta = {}, {"ok": 0, "failed": 0, "stale_reused": 0, "skipped_budget": 0, "errors": Counter()}
    macro = pm.get("macro") or {}
    if rescore_only:
        for t in universe:
            if (prev_items.get(t) or {}).get("raw"):
                raws[t] = (prev_items[t]["raw"], prev_items[t].get("fetched_at"))
        fetch_meta["mode"] = "rescore"
    else:
        yahoo = None
        if not FIXTURE_DIR:
            yahoo = Yahoo()
            if not yahoo.init_crumb():
                print("us-fundamentals: Yahoo crumb unavailable; keeping previous data", file=sys.stderr)
                fetch_meta["crumb"] = False
        start = time.time()
        now_iso = datetime.now(timezone.utc).isoformat()

        def job(t):
            if time.time() - start > TIME_BUDGET:
                return t, None, "budget"
            if yahoo is not None and not yahoo.crumb:
                return t, None, "no_crumb"
            b, st = fetch_bundle(yahoo, t)
            if not b:
                return t, None, str(st)
            p = parse_bundle(b)
            return (t, p, "ok") if p else (t, None, "empty")

        with ThreadPoolExecutor(max_workers=1 if FIXTURE_DIR else WORKERS) as ex:
            for fut in as_completed([ex.submit(job, t) for t in universe]):
                t, p, st = fut.result()
                if p:
                    raws[t] = (p, now_iso)
                    fetch_meta["ok"] += 1
                    continue
                fetch_meta["failed" if st != "budget" else "skipped_budget"] += 1
                fetch_meta["errors"][st] += 1
                old = prev_items.get(t) or {}
                fa = _d(old.get("fetched_at"))
                if old.get("raw") and fa and (today - fa).days <= STALE_DAYS:
                    raws[t] = (old["raw"], old.get("fetched_at"))
                    fetch_meta["stale_reused"] += 1
        # FX for ADRs whose reporting currency differs from the USD quote (fetched raws only)
        need = sorted({r.get("fin_ccy") for r, f in raws.values()
                       if f == now_iso and r.get("fin_ccy") and r.get("fin_ccy") != (r.get("px_ccy") or "USD")})
        rates = {c: (yahoo.fx(c) if yahoo is not None else None) for c in need}
        for r, f in raws.values():
            c = r.get("fin_ccy")
            if f == now_iso and c in rates:
                r["fx"] = rates[c]
        fetch_meta["fx"] = {c: (round(v, 6) if v else None) for c, v in rates.items()}
        if yahoo is not None:
            macro = fetch_macro(yahoo) or macro
        fetch_meta["mode"] = "fixtures" if FIXTURE_DIR else "live"
        fetch_meta["seconds"] = round(time.time() - start, 1)
        if not FIXTURE_DIR and fetch_meta["ok"] < max(20, len(universe) * 0.3):
            print(f"us-fundamentals: only {fetch_meta['ok']} tickers fetched ({dict(fetch_meta['errors'])}); keeping previous file",
                  file=sys.stderr)
            return 0
    fetch_meta["errors"] = dict(fetch_meta["errors"])

    # metrics
    items = {}
    for t, (raw, fetched_at) in raws.items():
        mi = mitems.get(t) or {}
        price = mi.get("close") if (mi.get("close") and mi.get("price_date") == asof) else None
        price_src = "us-market close" if price else "Yahoo quote"
        price = price or raw.get("y_price")
        if not price:
            continue
        key = mi.get("sector_key")
        m = compute_metrics(raw, price, today)
        m["lev_limit"] = LEVERAGE_LIMIT.get(key, 5)
        m["regulated_capex"] = key in REGULATED_CAPEX
        items[t] = {"ticker": t, "name": mi.get("name") or raw.get("name"), "sector_key": key,
                    "sector_label": labels.get(key), "indices": mi.get("indices") or [],
                    "price": price, "price_src": price_src, "price_date": mi.get("price_date") if price_src == "us-market close" else None,
                    "fetched_at": fetched_at, "metrics": m, "raw": raw,
                    "model": MODEL_BY_SECTOR.get(key, "default")}
    # 1M change in the mean target price from the daily history (needs ~20 sessions of history)
    hist_rows = load_history()
    tdate, tsnap = history_lookup(hist_rows, asof, 25, 40)
    for t, it in items.items():
        m = it["metrics"]
        old = (tsnap or {}).get(t)
        old_t = old[2] if old and len(old) > 2 else None
        m["target_chg_1m"] = ((m["target"] / old_t - 1) * 100
                              if (m.get("target") and old_t and (m.get("n_target") or 0) >= 1) else None)
    # peer pools
    all_values, peers = {}, {}
    for it in items.values():
        for k in RELATIVE:
            v = it["metrics"].get(k)
            if v is not None:
                all_values.setdefault(k, []).append(v)
                peers.setdefault(it["sector_key"], {}).setdefault(k, []).append(v)
    for it in items.values():
        sc = score_item(it["metrics"], it["model"], peers.get(it["sector_key"]) or {}, all_values)
        it["score"] = sc
        it["grade"] = grade(sc["total"], sc["status"])
    sector_rank = build_sector_rank(items, sectors, mitems, asof)
    ranked = sorted((it for it in items.values() if it["score"]["status"] == "OK"),
                    key=lambda it: (-it["score"]["total"], -(it["metrics"].get("mcap") or 0)))
    for i, it in enumerate(ranked, 1):
        it["rank"] = i
    # Score / rank change vs the previous session and ~4 weeks ago; new TOP20 entries.
    pdate, psnap = previous_snapshot(hist_rows, asof)
    wdate, wsnap = history_lookup(hist_rows, asof, 21, 35)
    for t, it in items.items():
        h = {}
        for tag, snap in (("d1", psnap), ("d4w", wsnap)):
            old = (snap or {}).get(t)
            if old:
                ds = round(it["score"]["total"] - old[0], 1) if old[0] is not None else None
                dr = (old[1] - it["rank"]) if (old[1] and it.get("rank")) else None
                h[tag] = [ds, dr]
        if psnap is not None and it.get("rank") and it["rank"] <= 20:
            old = psnap.get(t)
            h["new_top20"] = not (old and old[1] and old[1] <= 20)
        if h:
            it["hist"] = h
    hist_rows[asof] = {t: [it["score"]["total"], it.get("rank"), it["metrics"].get("target")]
                       for t, it in sorted(items.items())}
    keep = sorted(hist_rows)[-HISTORY_KEEP:]
    hist_rows = {d: hist_rows[d] for d in keep}
    status_counts = Counter(it["score"]["status"] for it in items.values())
    out_items = {}
    raw_items = {}
    for t, it in sorted(items.items()):
        it["metrics"] = {k: it["metrics"].get(k) for k in KEEP_METRICS}
        raw_items[t] = {"raw": it.pop("raw"), "fetched_at": it["fetched_at"]}
        out_items[t] = it
    out = {
        "meta": {
            "model_version": MODEL_VERSION, "as_of": asof,
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "collected_at": (prev.get("meta") or {}).get("collected_at") if rescore_only else datetime.now(timezone.utc).isoformat(),
            "source": "Yahoo Finance quoteSummary (컨센서스 EPS·매출, 30/90일 EPS 추정 변화, 목표주가, TTM 지표) + fundamentals-timeseries (최근 4개 회계연도)",
            "universe": "S&P 500 · NASDAQ-100 · DOW 30 구성종목",
            "universe_count": len(universe), "count": len(items),
            "scored_count": status_counts.get("OK", 0), "status_counts": dict(status_counts),
            "fetch": fetch_meta,
            "macro": macro,
            "history": {"sessions": len(hist_rows), "prev": pdate, "four_weeks": wdate, "target_base": tdate},
            "labels": LABELS, "groups": GROUPS,
            "models": {k: v["label"] for k, v in MODELS.items()},
            "weights": {k: [[g, key, w] for g, key, w in v["items"]] for k, v in MODELS.items()},
            "method": "Fundamental 100 = 성장 25(올해 EPS 9·매출 6·최근 분기 순이익 6·내년 EPS 4) + 수익 20(ROE 10·영업이익률 6·개선 4) "
                      "+ 밸류 25(NTM PER 10·PEG 8·이익수익률 4·배당 3) + 실적 전망 20(EPS Revision 3M 10·1M 5·목표가 신호 5) "
                      "+ 안정 10(순차입금/EBITDA 4·당좌비율 3·이익 일관성 3). 데이터가 없는 항목은 중립 50%. "
                      "목표가 신호 = 상승여력(30%에서 만점) 40% + 평균 목표가 1M 변화 60%(이력 20거래일 미만이면 상승여력만). "
                      "애널리스트 3명 미만이면 Revision·목표가 점수를 중립 쪽으로 50% 축소. "
                      "이익의 질·희석 감점(최대 3): 영업현금흐름/순이익 0.5 미만 2년 또는 FCF 3년 적자, 발행주식수 3년 +10% 초과. "
                      "업종별 모델: 경기민감(PBR·정상화 PER, 피크 마진 상한: 추정치 상향 중 75% / 그 외 50%), 금융·보험, 리츠, 바이오.",
        },
        "sector_rank": sector_rank,
        "top20": [it["ticker"] for it in ranked[:20]],
        "items": out_items,
    }
    out = round_floats(out, 3)
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = OUT_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":"), allow_nan=False), encoding="utf-8")
    json.loads(tmp.read_text(encoding="utf-8"))
    tmp.replace(OUT_PATH)
    cache = round_floats({"meta": {"as_of": asof, "collected_at": out["meta"]["collected_at"],
                                   "model_version": MODEL_VERSION}, "items": raw_items}, 4)
    rtmp = RAW_PATH.with_suffix(".tmp")
    rtmp.write_text(json.dumps(cache, ensure_ascii=False, separators=(",", ":"), allow_nan=False), encoding="utf-8")
    json.loads(rtmp.read_text(encoding="utf-8"))
    rtmp.replace(RAW_PATH)
    htmp = HISTORY_PATH.with_suffix(".tmp")
    htmp.write_text(json.dumps(round_floats({"meta": {"model_version": MODEL_VERSION, "keep": HISTORY_KEEP,
                                                       "fields": ["score", "rank", "target"]},
                                              "rows": hist_rows}, 2),
                               ensure_ascii=False, separators=(",", ":"), allow_nan=False), encoding="utf-8")
    json.loads(htmp.read_text(encoding="utf-8"))
    htmp.replace(HISTORY_PATH)
    print(json.dumps({"as_of": asof, "items": len(items), "status": dict(status_counts), "fetch": fetch_meta,
                      "top5": [(it["ticker"], it["score"]["total"]) for it in ranked[:5]],
                      "sector_top10": sector_rank["top10"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
