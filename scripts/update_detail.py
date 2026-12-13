#!/usr/bin/env python3
"""Deep Dive detail data for every listed KRX common stock outside the 582 Fundamental universe.

Display only: these stocks get no Fundamental score and never enter any ranking.
For each code it reads WiseReport(FnGuide) the same way as the universe collectors:
  * cF1001 annual  (update_fin_summary)  -> annual P&L/EPS, cash-flow quality (update_fundamentals.derive_fin)
  * cF1001 quarter (update_fin_quarter)  -> quarterly cash flow, TTM EPS, BPS
  * cF4002 ROIC    (update_roic)
  * c1020001 headcount + separate P&L (update_productivity)

Output: one small file per stock, data/detail/<code>.json (written only when its content changes,
so the daily commit stays small), plus data/detail-index.json with per-code fetch times and the
collector health (last successful run, consecutive failed runs) that the page uses for the
"수집 지연" badge.

Stocks are refreshed when older than DETAIL_REFRESH_DAYS (default 7), oldest first, at most
DETAIL_MAX_PER_RUN codes inside DETAIL_TIME_BUDGET seconds, so the first fill spreads over a few runs.
Offline: DETAIL_FIXTURE_DIR=<dir> reads <code>_cf1001.html, <code>_cf1001q.html, <code>_cf4002.json,
<code>_c1020001.html, <code>_cf4002s.json.
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import update_fin_summary as fs  # noqa: E402
import update_fin_quarter as fq  # noqa: E402
import update_roic as rc  # noqa: E402
import update_productivity as pr  # noqa: E402
import update_fundamentals as uf  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
THEME_PATH = ROOT / "config" / "fundamental_themes.json"
UNIVERSE_PATH = ROOT / "stock-universe.json"
OUT_DIR = ROOT / "data" / "detail"
INDEX_PATH = ROOT / "data" / "detail-index.json"
KST = timezone(timedelta(hours=9))
FIXTURE_DIR = os.environ.get("DETAIL_FIXTURE_DIR")
TIME_BUDGET = float(os.environ.get("DETAIL_TIME_BUDGET", "420"))
REFRESH_DAYS = float(os.environ.get("DETAIL_REFRESH_DAYS", "7"))
MAX_PER_RUN = int(os.environ.get("DETAIL_MAX_PER_RUN", "600"))
WORKERS = int(os.environ.get("DETAIL_WORKERS", "6"))
QUARTER_KEEP = fq.KEEP + ("eps", "bps")


def detail_codes(universe, themes):
    """All listed common stocks outside the Fundamental universe (no preferred shares, SPACs)."""
    core = {str(c).zfill(6) for s in themes.get("sectors") or [] for c in s.get("codes") or []}
    out = {}
    for x in universe.get("items") or []:
        code = str(x.get("code") or "").zfill(6)
        name = str(x.get("name") or "")
        if not re.fullmatch(r"\d{5}0", code) or code in core:
            continue
        if "스팩" in name or re.search(r"SPAC|기업인수목적", name, re.I):
            continue
        out[code] = x
    return out


def _read(name):
    p = Path(FIXTURE_DIR) / name
    return p.read_text(encoding="utf-8") if p.exists() else ""


def fetch_all(code):
    if FIXTURE_DIR:
        return (_read(f"{code}_cf1001.html"), _read(f"{code}_cf1001q.html"), _read(f"{code}_cf4002.json"),
                (_read(f"{code}_c1020001.html"), _read(f"{code}_cf4002s.json")))
    ann = fs.fetch_html(code)
    try:
        qtr = fq.fetch_html(code)
    except Exception:
        qtr = ""
    try:
        roic = rc.fetch_json(code)
    except Exception:
        roic = ""
    try:
        prod = pr.fetch(code)
    except Exception:
        prod = ("", "")
    return ann, qtr, roic, prod


def _parse_quarter(txt):
    old = fq.KEEP
    fq.KEEP = QUARTER_KEEP
    try:
        return fq.parse_quarter(txt)
    finally:
        fq.KEEP = old


def _last(vals):
    return next((v for v in reversed(vals or []) if v is not None), None)


def build(code, uni_item, raw, asof):
    ann_txt, q_txt, roic_txt, prod_raw = raw
    fin_item = fs.parse_cf1001(ann_txt)
    if not fin_item:
        return None
    per_, est, rows = fin_item["periods"], fin_item.get("est") or [], fin_item.get("rows") or {}
    col = lambda k: rows.get(k) or [None] * len(per_)  # noqa: E731
    npo = [a if a is not None else b for a, b in zip(col("np_owner"), col("np"))]
    annual = []
    for i, y in enumerate(per_):
        rev, op = col("rev")[i], col("op")[i] if col("op")[i] is not None else col("op_reported")[i]
        if rev is None and op is None and col("eps")[i] is None:
            continue
        annual.append({"p": f"{y}{'E' if i < len(est) and est[i] else 'A'}", "rev": rev, "op": op, "np": npo[i],
                       "eps": col("eps")[i], "roe": col("roe")[i], "opm": col("opm")[i]})
    quarter = _parse_quarter(q_txt) if q_txt else None
    price = uni_item.get("close") or uni_item.get("reference_close")
    price = float(price) if price else None
    mcap = uni_item.get("marketcap")
    m = {}
    idx_a = [i for i, e in enumerate(est) if not e]
    if idx_a:
        la = idx_a[-1]
        m["debt_ratio"] = col("debt_ratio")[la]
        m["div_yield"] = col("div_yield")[la]
    q_eps = ((quarter or {}).get("rows") or {}).get("eps") or []
    if len(q_eps) >= 4 and all(v is not None for v in q_eps[-4:]):
        m["eps_ttm"] = round(sum(q_eps[-4:]), 2)
    bps = _last(((quarter or {}).get("rows") or {}).get("bps")) or (_last([col("bps")[i] for i in idx_a]) if idx_a else None)
    if price and m.get("eps_ttm") and m["eps_ttm"] > 0:
        m["per"] = round(price / m["eps_ttm"], 2)
    if price and bps and bps > 0:
        m["pbr"] = round(price / bps, 2)
    if quarter and quarter.get("periods"):
        y, mth = (int(x) for x in quarter["periods"][-1].split("/"))
        m["latest_q"] = uf.q_label(y, mth)
    it = {"metrics": m, "price": price, "marketcap": mcap}
    uf.derive_fin(it, fin_item, None, asof)
    for k in ("n_reports_3m", "n_brokers_3m", "tp_up", "tp_down", "tp_revised", "target_trend", "report_mean_target", "last_report"):
        m.pop(k, None)
    out = {
        "code": code, "name": uni_item.get("name"), "market": uni_item.get("market"), "detail_only": True,
        "price": price, "marketcap": mcap, "metrics": uf.round_floats(m),
        "annual": annual, "fin": it.get("fin"), "quarter": quarter,
        "roic": rc.parse_cf4002(roic_txt) if roic_txt else None,
        "prod": pr.build(*prod_raw) if any(prod_raw) else None,
    }
    if out["fin"]:
        out["fin"].pop("fetched_at", None)
    return out


def load_json(p, default=None):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except Exception:
        return default


def main():
    themes = load_json(THEME_PATH, {}) or {}
    universe = load_json(UNIVERSE_PATH, {}) or {}
    targets = detail_codes(universe, themes)
    only = {c.strip() for c in os.environ.get("DETAIL_CODES", "").split(",") if c.strip()}
    if only:  # manual / test run for a few codes
        targets = {c: v for c, v in targets.items() if c in only}
    prev = load_json(INDEX_PATH, {}) or {}
    idx = dict(prev.get("items") or {})
    pmeta = prev.get("meta") or {}
    now = datetime.now(KST)
    try:
        asof = date.fromisoformat(str(universe.get("as_of"))[:10])
    except ValueError:
        asof = now.date()

    def age_days(c):
        try:
            return (now - datetime.fromisoformat((idx.get(c) or {}).get("t"))).total_seconds() / 86400
        except Exception:
            return 1e9

    due = sorted([c for c in targets if age_days(c) >= REFRESH_DAYS or FIXTURE_DIR], key=lambda c: -age_days(c))[:MAX_PER_RUN]
    deadline = time.time() + TIME_BUDGET
    ok, written, failed, empty, skipped = 0, 0, [], 0, 0

    def work(code):
        if time.time() > deadline:
            return code, None, "budget"
        try:
            return code, build(code, targets[code], fetch_all(code), asof), None
        except Exception as exc:
            return code, None, str(exc)[:120]

    if due and not FIXTURE_DIR:
        for mod, boot in ((fs, fs._refresh_enc), (rc, rc._refresh_enc), (pr, pr._refresh_enc)):
            try:
                boot(due[0])
            except Exception as exc:
                print(f"WARNING: encparam bootstrap failed ({mod.__name__}): {exc}")
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(max_workers=1 if FIXTURE_DIR else WORKERS) as ex:
        for code, res, err in ex.map(work, due):
            if err == "budget":
                skipped += 1
                continue
            if err:
                failed.append(code)
                continue
            entry = {"t": now.isoformat(timespec="seconds")}
            p = OUT_DIR / f"{code}.json"
            if res:
                body = json.dumps(res, ensure_ascii=False, separators=(",", ":"))
                if not p.exists() or p.read_text(encoding="utf-8") != body:
                    p.write_text(body, encoding="utf-8")
                    written += 1
                entry["ok"] = 1
                ok += 1
            else:
                entry["ok"] = 0  # source has no financial table (new listing, etc.)
                empty += 1
            idx[code] = entry
    # drop delisted codes
    for c in list(idx) if not only else []:
        if c not in targets:
            idx.pop(c, None)
            (OUT_DIR / f"{c}.json").unlink(missing_ok=True)
    attempted = ok + empty + len(failed)
    healthy = attempted == 0 or (ok + empty) >= max(1, attempted) * 0.5
    meta = {
        "generated_at": now.isoformat(timespec="seconds"),
        "source": "WiseReport(FnGuide) cF1001 연간·분기 · cF4002 ROIC · 기업개요 인원 현황 (점수 미산출 · 상세 전용)",
        "targets": len(targets), "cached": sum(1 for v in idx.values() if v.get("ok")),
        "refresh_days": REFRESH_DAYS, "attempted": attempted, "ok": ok, "written": written,
        "no_data": empty, "failed": failed[:50], "deferred": skipped + max(0, len([c for c in targets if age_days(c) >= REFRESH_DAYS]) - len(due)),
        "last_success_at": now.isoformat(timespec="seconds") if (healthy and ok) else pmeta.get("last_success_at"),
        "consecutive_failed_runs": 0 if healthy else int(pmeta.get("consecutive_failed_runs") or 0) + 1,
    }
    INDEX_PATH.write_text(json.dumps({"meta": meta, "items": dict(sorted(idx.items()))}, ensure_ascii=False, separators=(",", ":")),
                          encoding="utf-8")
    print(json.dumps(meta, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
