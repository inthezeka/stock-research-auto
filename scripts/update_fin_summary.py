#!/usr/bin/env python3
"""Annual cash-flow / balance-sheet / per-share summary for the Korean Fundamental universe.

Source: WiseReport(FnGuide) "주요재무정보" (navercomp.wisereport.co.kr cF1001, annual, IFRS 연결)
  5 actual years + 3 consensus years: 매출액 · 영업이익 · 당기순이익(지배) · 자산/부채/자본 ·
  영업활동현금흐름 · CAPEX · FCF · 이자발생부채 · PER · PBR · EPS · BPS · 현금DPS · 배당성향 · 발행주식수

Annual statements change at most once a quarter, so each code is refreshed when its cache
entry is older than FIN_REFRESH_DAYS (default 0.9 = daily), oldest first, inside FIN_TIME_BUDGET seconds.
A slow source therefore never blocks the daily run: un-refreshed codes keep the cached values.

Output: data/fin-summary.json  {meta, items:{code:{fetched_at, periods, est, rows:{key:[...]}}}}
Offline: FIN_FIXTURE_DIR=<dir> reads <code>_cf1001.html.
"""
from __future__ import annotations

import html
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
OUT_PATH = ROOT / "data" / "fin-summary.json"
KST = timezone(timedelta(hours=9))
FIXTURE_DIR = os.environ.get("FIN_FIXTURE_DIR")
TIME_BUDGET = float(os.environ.get("FIN_TIME_BUDGET", "240"))
REFRESH_DAYS = float(os.environ.get("FIN_REFRESH_DAYS", "0.9"))
WORKERS = int(os.environ.get("FIN_WORKERS", "6"))
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
BASE = "https://navercomp.wisereport.co.kr/v2/company/"

ROW_KEYS = {
    "매출액": "rev", "영업이익": "op", "영업이익(발표기준)": "op_reported", "당기순이익": "np", "당기순이익(지배)": "np_owner",
    "자산총계": "assets", "부채총계": "liab", "자본총계": "equity", "자본총계(지배)": "equity_owner",
    "영업활동현금흐름": "ocf", "투자활동현금흐름": "icf", "재무활동현금흐름": "fcf_fin",
    "CAPEX": "capex", "FCF": "fcf", "이자발생부채": "debt_int",
    "영업이익률": "opm", "ROE(%)": "roe", "부채비율": "debt_ratio",
    "EPS(원)": "eps", "PER(배)": "per", "BPS(원)": "bps", "PBR(배)": "pbr",
    "현금DPS(원)": "dps", "현금배당수익률": "div_yield", "현금배당성향(%)": "payout",
    "발행주식수(보통주)": "shares",
}

_ENC = {"enc": None, "id": None}


def _get(url, referer=None, timeout=12):
    h = {"User-Agent": UA, "Accept": "text/html,application/json,*/*"}
    if referer:
        h["Referer"] = referer
    with urlopen(Request(url, headers=h), timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def _refresh_enc(code):
    page = _get(f"{BASE}c1010001.aspx?cmp_cd={code}")
    enc = re.search(r"encparam\s*:\s*'([^']+)'", page)
    cid = re.search(r"\bid\s*:\s*'([^']+)'", page)
    if not enc:
        raise RuntimeError("encparam not found")
    _ENC["enc"], _ENC["id"] = enc.group(1), (cid.group(1) if cid else "")


def fetch_html(code):
    if FIXTURE_DIR:
        p = Path(FIXTURE_DIR) / f"{code}_cf1001.html"
        return p.read_text(encoding="utf-8") if p.exists() else ""
    last = None
    for attempt in range(3):
        try:
            if not _ENC["enc"] or attempt:
                _refresh_enc(code)
            txt = _get(f"{BASE}ajax/cF1001.aspx?cmp_cd={code}&fin_typ=0&freq_typ=Y&encparam={_ENC['enc']}&id={_ENC['id']}",
                       referer=f"{BASE}c1010001.aspx?cmp_cd={code}")
            if "주요재무정보" in txt:
                return txt
            last = "empty table"
        except Exception as exc:  # network hiccups are expected
            last = exc
        time.sleep(0.5 * (attempt + 1))
    raise RuntimeError(f"cF1001 {code}: {last}")


def _num(s):
    s = html.unescape(str(s or "")).replace(",", "").strip()
    if s in ("", "-", "N/A"):
        return None
    try:
        return float(s)
    except ValueError:
        return None


def parse_cf1001(txt):
    """Annual table -> {periods:[2021,...], est:[False,...], rows:{key:[values]}}"""
    if not txt or "주요재무정보" not in txt:
        return None
    # The annual table is the one whose header says 연간; take the first gHead01 table after it.
    start = txt.find("연간")
    seg = txt[start:] if start >= 0 else txt
    end = seg.find("</table>")
    seg = seg[:end] if end > 0 else seg
    heads = re.findall(r"<th[^>]*>\s*(\d{4})/(\d{2})\s*(\(E\))?", seg)
    periods = [int(y) for y, _, _ in heads]
    est = [bool(e) for _, _, e in heads]
    if not periods:
        return None
    rows = {}
    for tr in re.findall(r"<tr>(.*?)</tr>", seg, flags=re.S):
        th = re.search(r"<th[^>]*>(.*?)</th>", tr, flags=re.S)
        if not th:
            continue
        title = re.sub(r"<[^>]+>|&nbsp;", "", th.group(1)).strip()
        key = ROW_KEYS.get(title)
        if not key:
            continue
        tds = re.findall(r"<td([^>]*)>(.*?)</td>", tr, flags=re.S)
        vals = []
        for attrs, inner in tds[:len(periods)]:
            tm = re.search(r'title="([^"]*)"', attrs)
            v = _num(tm.group(1)) if tm else None
            if v is None:
                v = _num(re.sub(r"<[^>]+>", "", inner))
            vals.append(v)
        vals += [None] * (len(periods) - len(vals))
        rows[key] = vals
    if "ocf" not in rows and "per" not in rows:
        return None
    return {"periods": periods, "est": est, "rows": rows}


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
    ok, failed, skipped = 0, [], 0

    def work(code):
        if time.time() > deadline:
            return code, None, "budget"
        try:
            return code, parse_cf1001(fetch_html(code)), None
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
            else:
                failed.append(code)
    items = {c: v for c, v in items.items() if c in set(codes)}
    out = {
        "meta": {
            "generated_at": now.isoformat(timespec="seconds"),
            "source": "WiseReport(FnGuide) 주요재무정보 cF1001 · 연간 IFRS 연결 (실적 5년 + 컨센서스 3년)",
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

