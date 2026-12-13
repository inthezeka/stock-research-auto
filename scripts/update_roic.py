#!/usr/bin/env python3
"""Annual ROIC (with NOPLAT and invested capital) for the Korean Fundamental universe.

Source: WiseReport(FnGuide) 투자지표 > 수익성 (navercomp.wisereport.co.kr cF4002, rpt=1, 연간, 주재무제표)
  ROIC = NOPLAT(세후영업이익) / IC(영업투하자본, 기초·기말 평균) x 100
  5 actual years + the consensus year (FY0E) when WiseReport publishes it.

Display/reference data only: it is NOT used by the Fundamental score or any buy signal.
Each code is refreshed when its cache entry is older than ROIC_REFRESH_DAYS (default 0.9),
oldest first, inside ROIC_TIME_BUDGET seconds; un-refreshed codes keep the cached values.

Output: data/roic.json {meta, items:{code:{fetched_at, basis, periods, est, roic, noplat, ic}}}
  noplat / ic are in 억원; ic is the period-end value (the ROIC itself uses the average).
Offline: ROIC_FIXTURE_DIR=<dir> reads <code>_cf4002.json.
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
THEME_PATH = ROOT / "config" / "fundamental_themes.json"
OUT_PATH = ROOT / "data" / "roic.json"
KST = timezone(timedelta(hours=9))
FIXTURE_DIR = os.environ.get("ROIC_FIXTURE_DIR")
TIME_BUDGET = float(os.environ.get("ROIC_TIME_BUDGET", "150"))
REFRESH_DAYS = float(os.environ.get("ROIC_REFRESH_DAYS", "0.9"))
WORKERS = int(os.environ.get("ROIC_WORKERS", "6"))
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
BASE = "https://navercomp.wisereport.co.kr/v2/company/"

_ENC = {"enc": None}


def _get(url, referer=None, timeout=12):
    h = {"User-Agent": UA, "Accept": "application/json,text/html,*/*"}
    if referer:
        h["Referer"] = referer
    with urlopen(Request(url, headers=h), timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def _refresh_enc(code):
    page = _get(f"{BASE}c1040001.aspx?cmp_cd={code}")
    enc = re.search(r"encparam\s*:\s*'([^']+)'", page)
    if not enc:
        raise RuntimeError("encparam not found")
    _ENC["enc"] = enc.group(1)


def fetch_json(code):
    if FIXTURE_DIR:
        p = Path(FIXTURE_DIR) / f"{code}_cf4002.json"
        return p.read_text(encoding="utf-8") if p.exists() else ""
    last = None
    for attempt in range(3):
        try:
            if not _ENC["enc"] or attempt:
                _refresh_enc(code)
            txt = _get(f"{BASE}cF4002.aspx?cmp_cd={code}&frq=0&rpt=1&finGubun=MAIN&frqTyp=0&cn=&encparam={_ENC['enc']}",
                       referer=f"{BASE}c1040001.aspx?cmp_cd={code}")
            if txt.lstrip().startswith("{"):
                return txt
            last = "non-JSON response"
        except Exception as exc:  # network hiccups are expected
            last = exc
        time.sleep(0.5 * (attempt + 1))
    raise RuntimeError(f"cF4002 {code}: {last}")


def _num(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return round(f, 2) if f == f else None


def parse_cf4002(txt):
    """cF4002 JSON -> {basis, periods:[2021,...], est:[False,...], roic:[...], noplat:[...], ic:[...]} or None."""
    if not txt:
        return None
    try:
        j = json.loads(txt)
    except ValueError:
        return None
    heads = []
    for i, label in enumerate(j.get("YYMM") or []):
        m = re.match(r"\s*(\d{4})/(\d{2})\s*(\(E\))?", str(label))
        if m:
            heads.append((i + 1, int(m.group(1)), bool(m.group(3)), str(label)))
    if not heads:
        return None
    rows = j.get("DATA") or []
    roic_row = next((r for r in rows if str(r.get("ACC_NM") or "").strip().upper() == "ROIC"), None)
    if not roic_row:
        return None
    parent = roic_row.get("ACCODE")

    def child(name):
        return next((r for r in rows if r.get("P_ACCODE") == parent and str(r.get("ACC_NM") or "").strip().upper() == name), None)

    noplat_row, ic_row = child("NOPLAT"), child("IC")

    def series(row):
        return [_num(row.get(f"DATA{i}")) if row else None for i, _, _, _ in heads]

    roic = series(roic_row)
    if all(v is None for v in roic):
        return None
    basis = re.search(r"\(([^()]*IFRS[^()]*|[^()]*GAAP[^()]*)\)", heads[0][3])
    return {
        "basis": basis.group(1) if basis else "",
        "periods": [y for _, y, _, _ in heads],
        "est": [e for _, _, e, _ in heads],
        "roic": roic,
        "noplat": series(noplat_row),
        "ic": series(ic_row),
    }


def load_json(p, default=None):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except Exception:
        return default


def main():
    themes = load_json(THEME_PATH, {}) or {}
    codes = sorted({str(c).zfill(6) for s in themes.get("sectors") or [] for c in s.get("codes") or []})
    prev = load_json(OUT_PATH, {}) or {}
    items = dict(prev.get("items") or {})
    now = datetime.now(KST)

    def age_days(c):
        ts = (items.get(c) or {}).get("fetched_at")
        try:
            return (now - datetime.fromisoformat(ts)).total_seconds() / 86400
        except Exception:
            return 1e9

    due = sorted([c for c in codes if age_days(c) >= REFRESH_DAYS or FIXTURE_DIR], key=lambda c: -age_days(c))
    deadline = time.time() + TIME_BUDGET
    ok, failed, empty, skipped = 0, [], 0, 0

    def work(code):
        if time.time() > deadline:
            return code, None, "budget"
        try:
            return code, parse_cf4002(fetch_json(code)), None
        except Exception as exc:
            return code, None, str(exc)[:120]

    if due and not FIXTURE_DIR:
        try:
            _refresh_enc(due[0])
        except Exception as exc:
            print(f"WARNING: encparam bootstrap failed: {exc}")
    with ThreadPoolExecutor(max_workers=1 if FIXTURE_DIR else WORKERS) as ex:
        for code, parsed, err in ex.map(work, due):
            if err == "budget":
                skipped += 1
            elif parsed:
                parsed["fetched_at"] = now.isoformat(timespec="seconds")
                items[code] = parsed
                ok += 1
            elif err:
                failed.append(code)
            else:
                # The source answered but has no ROIC (e.g. financials): drop any stale value.
                items.pop(code, None)
                empty += 1
    items = {c: v for c, v in sorted(items.items()) if c in set(codes)}
    out = {
        "meta": {
            "generated_at": now.isoformat(timespec="seconds"),
            "source": "WiseReport(FnGuide) 투자지표 수익성 cF4002 · 연간 주재무제표 (실적 5년 + 컨센서스 FY0E)",
            "formula": "ROIC = NOPLAT(세후영업이익) / IC(영업투하자본, 기초·기말 평균) x 100",
            "unit": {"roic": "%", "noplat": "억원", "ic": "억원(기말)"},
            "refresh_days": REFRESH_DAYS, "universe": len(codes), "cached": len(items),
            "refreshed": ok, "no_roic": empty, "failed": failed[:50], "deferred": skipped,
        },
        "items": items,
    }
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(json.dumps(out["meta"], ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
