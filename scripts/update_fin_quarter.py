#!/usr/bin/env python3
"""Quarterly cash-flow summary for the Korean Fundamental universe (Deep Dive quarterly view).

Source: WiseReport(FnGuide) "주요재무정보" (navercomp.wisereport.co.kr cF1001, freq_typ=Q, IFRS 연결)
  The latest 5 actual quarters (stand-alone quarter values, not year-to-date):
  매출액 · 영업이익 · 당기순이익(지배) · 영업/투자/재무활동현금흐름 · CAPEX · FCF.
Display only: not used by the Fundamental score.

Each code is refreshed when its cache entry is older than FINQ_REFRESH_DAYS (default 0.9),
oldest first, inside FINQ_TIME_BUDGET seconds; un-refreshed codes keep the cached values.

Output: data/fin-quarter.json {meta, items:{code:{fetched_at, basis, periods:["2025/09",...], rows:{key:[...]}}}}
Offline: FINQ_FIXTURE_DIR=<dir> reads <code>_cf1001q.html.
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import update_fin_summary as fs  # noqa: E402  (shared WiseReport session helpers)

ROOT = Path(__file__).resolve().parents[1]
OUT_PATH = ROOT / "data" / "fin-quarter.json"
FIXTURE_DIR = os.environ.get("FINQ_FIXTURE_DIR")
TIME_BUDGET = float(os.environ.get("FINQ_TIME_BUDGET", "180"))
REFRESH_DAYS = float(os.environ.get("FINQ_REFRESH_DAYS", "0.9"))
WORKERS = int(os.environ.get("FINQ_WORKERS", "6"))
KEEP = ("rev", "op", "np", "np_owner", "ocf", "icf", "fcf_fin", "capex", "fcf")


def fetch_html(code):
    if FIXTURE_DIR:
        p = Path(FIXTURE_DIR) / f"{code}_cf1001q.html"
        return p.read_text(encoding="utf-8") if p.exists() else ""
    last = None
    for attempt in range(3):
        try:
            if not fs._ENC["enc"] or attempt:
                fs._refresh_enc(code)
            txt = fs._get(f"{fs.BASE}ajax/cF1001.aspx?cmp_cd={code}&fin_typ=0&freq_typ=Q&encparam={fs._ENC['enc']}&id={fs._ENC['id']}",
                          referer=f"{fs.BASE}c1010001.aspx?cmp_cd={code}")
            if "주요재무정보" in txt:
                return txt
            last = "empty table"
        except Exception as exc:  # network hiccups are expected
            last = exc
        time.sleep(0.5 * (attempt + 1))
    raise RuntimeError(f"cF1001(Q) {code}: {last}")


def parse_quarter(txt):
    """Quarterly table -> {basis, periods:["2025/09",...], rows:{key:[...]}} (actual quarters only)."""
    if not txt or "주요재무정보" not in txt:
        return None
    start = txt.find("분기")
    seg = txt[start:] if start >= 0 else txt
    end = seg.find("</table>")
    seg = seg[:end] if end > 0 else seg
    heads = re.findall(r"<th[^>]*>\s*(\d{4})/(\d{2})\s*(\(E\))?([^<]*)", seg)
    if not heads:
        return None
    labels = [f"{y}/{m}" for y, m, _, _ in heads]
    est = [bool(e) for _, _, e, _ in heads]
    basis = re.search(r"\(([^()]*(?:IFRS|GAAP)[^()]*)\)", seg)
    rows = {}
    for tr in re.findall(r"<tr>(.*?)</tr>", seg, flags=re.S):
        th = re.search(r"<th[^>]*>(.*?)</th>", tr, flags=re.S)
        if not th:
            continue
        key = fs.ROW_KEYS.get(re.sub(r"<[^>]+>|&nbsp;", "", th.group(1)).strip())
        if key not in KEEP:
            continue
        vals = []
        for attrs, inner in re.findall(r"<td([^>]*)>(.*?)</td>", tr, flags=re.S)[:len(labels)]:
            tm = re.search(r'title="([^"]*)"', attrs)
            v = fs._num(tm.group(1)) if tm else None
            if v is None:
                v = fs._num(re.sub(r"<[^>]+>", "", inner))
            vals.append(v)
        vals += [None] * (len(labels) - len(vals))
        rows[key] = vals
    keep_idx = [i for i, e in enumerate(est) if not e]
    if "ocf" not in rows or not keep_idx:
        return None
    rows = {k: [v[i] for i in keep_idx] for k, v in rows.items()}
    if all(x is None for x in rows["ocf"]):
        return None
    return {"basis": basis.group(1).strip() if basis else "", "periods": [labels[i] for i in keep_idx], "rows": rows}


def main():
    themes = fs.load_json(fs.THEME_PATH, {}) or {}
    codes = sorted({str(c).zfill(6) for s in themes.get("sectors") or [] for c in s.get("codes") or []})
    prev = fs.load_json(OUT_PATH, {}) or {}
    items = dict(prev.get("items") or {})
    now = datetime.now(fs.KST)

    def age_days(c):
        ts = (items.get(c) or {}).get("fetched_at")
        try:
            return (now - datetime.fromisoformat(ts)).total_seconds() / 86400
        except Exception:
            return 1e9

    due = sorted([c for c in codes if age_days(c) >= REFRESH_DAYS or FIXTURE_DIR], key=lambda c: -age_days(c))
    deadline = time.time() + TIME_BUDGET
    ok, failed, skipped = 0, [], 0

    def work(code):
        if time.time() > deadline:
            return code, None, "budget"
        try:
            return code, parse_quarter(fetch_html(code)), None
        except Exception as exc:
            return code, None, str(exc)[:120]

    if due and not FIXTURE_DIR:
        try:
            fs._refresh_enc(due[0])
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
            else:
                failed.append(code)
    items = {c: v for c, v in sorted(items.items()) if c in set(codes)}
    out = {
        "meta": {
            "generated_at": now.isoformat(timespec="seconds"),
            "source": "WiseReport(FnGuide) 주요재무정보 cF1001 · 분기 IFRS 연결 (최근 실적 5개 분기, 분기 단독 값)",
            "unit": "억원",
            "refresh_days": REFRESH_DAYS, "universe": len(codes), "cached": len(items),
            "refreshed": ok, "failed": failed[:50], "deferred": skipped,
        },
        "items": items,
    }
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(json.dumps(out["meta"], ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
