#!/usr/bin/env python3
"""Productivity / contribution-margin inputs for the Korean Fundamental universe (display only).

Sources (WiseReport/FnGuide, navercomp.wisereport.co.kr):
  * c1020001 기업개요 > 인원 현황 : 기말인원 · 당기급여총액(누적) · 평균근속 · 1인평균급여
    (사업보고서 직원 현황 = 별도 법인 기준, 최근 4개 보고기간)
  * cF4002 투자지표 > 수익성 (finGubun=IFRSS 별도, 없으면 주재무제표) : 매출액 · 영업이익 · EBITDA 5년

The site derives, for the latest fiscal year that has both headcount and payroll:
  1인당 매출액 = 매출액 / 기말인원
  추정 공헌이익 = 영업이익 + 감가상각비(EBITDA - 영업이익) + 급여총액  (고정비 = 감가상각 + 급여 가정)
  추정 공헌이익률 = 추정 공헌이익 / 매출액 ;  영업레버리지(DOL) = 추정 공헌이익 / 영업이익
Variable costs are not disclosed, so the contribution margin is an estimate. Not used in any score.

Refreshed every PROD_REFRESH_DAYS (default 7; headcount changes quarterly), oldest first,
inside PROD_TIME_BUDGET seconds. Output: data/productivity.json
Offline: PROD_FIXTURE_DIR=<dir> reads <code>_c1020001.html and <code>_cf4002s.json.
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
OUT_PATH = ROOT / "data" / "productivity.json"
KST = timezone(timedelta(hours=9))
FIXTURE_DIR = os.environ.get("PROD_FIXTURE_DIR")
TIME_BUDGET = float(os.environ.get("PROD_TIME_BUDGET", "150"))
REFRESH_DAYS = float(os.environ.get("PROD_REFRESH_DAYS", "7"))
WORKERS = int(os.environ.get("PROD_WORKERS", "6"))
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
BASE = "https://navercomp.wisereport.co.kr/v2/company/"
ACC = {"121000": "rev", "121500": "op", "123000": "ebitda"}

_ENC = {"enc": None}


def _get(url, referer=None, timeout=12):
    h = {"User-Agent": UA, "Accept": "text/html,application/json,*/*"}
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


def _num(s):
    s = html.unescape(re.sub(r"<[^>]+>", "", str(s or ""))).replace(",", "").strip()
    try:
        return float(s)
    except ValueError:
        return None


def parse_overview(txt):
    """c1020001 HTML -> {fy_month, periods:[{p, emp, pay, tenure, avg_pay}]} (pay/avg_pay in 백만원)."""
    if not txt:
        return None
    fy = re.search(r"(\d{1,2})월\s*결산", txt)
    i = txt.find("인원 현황")
    if i < 0:
        return {"fy_month": int(fy.group(1)) if fy else None, "periods": []}
    body = txt[i:]
    tb = body.find("<tbody")
    end = body.find("</tbody>", tb)
    body = body[tb:end] if tb >= 0 and end > tb else ""
    groups, cur = [], None
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", body, flags=re.S):
        pm = re.search(r'<td[^>]*class="c1[^"]*"[^>]*>\s*(\d{4}/\d{2})\s*</td>', tr)
        if pm:
            cur = {"p": pm.group(1), "rows": []}
            groups.append(cur)
        if cur is None:
            continue
        title = re.search(r'class="c2[^"]*"[^>]*title="([^"]*)"', tr)
        cells = {k: v for k, v in re.findall(r'<td[^>]*class="(c[3-8])[^"]*"[^>]*>(.*?)</td>', tr, flags=re.S)}
        cur["rows"].append((html.unescape(title.group(1)) if title else "", cells))
    periods = []
    for g in groups:
        rows = g["rows"]
        pick = next((c for t, c in rows if t.replace(" ", "") == "총계"), None)
        if pick is None and len(rows) == 1:
            pick = rows[0][1]
        if pick is None:
            continue
        emp = _num(pick.get("c5"))
        if not emp:
            continue
        periods.append({"p": g["p"], "emp": int(emp), "pay": _num(pick.get("c6")),
                        "tenure": _num(pick.get("c7")), "avg_pay": _num(pick.get("c8"))})
    return {"fy_month": int(fy.group(1)) if fy else None, "periods": periods}


def parse_profit(txt):
    """cF4002 rpt=1 JSON -> {basis, periods:[2021,..], est:[..], rev, op, ebitda} (억원)."""
    try:
        j = json.loads(txt or "")
    except ValueError:
        return None
    heads = []
    for i, label in enumerate(j.get("YYMM") or []):
        m = re.match(r"\s*(\d{4})/(\d{2})\s*(\(E\))?", str(label))
        if m:
            heads.append((i + 1, f"{m.group(1)}/{m.group(2)}", bool(m.group(3)), str(label)))
    if not heads:
        return None
    out = {}
    for r in j.get("DATA") or []:
        key = ACC.get(str(r.get("ACCODE")))
        if key and key not in out:
            out[key] = [None if r.get(f"DATA{i}") is None else round(float(r[f"DATA{i}"]), 2) for i, _, _, _ in heads]
    if not out.get("rev") or all(v is None for v in out["rev"]):
        return None
    basis = re.search(r"\(([^()]*(?:IFRS|GAAP)[^()]*)\)", heads[0][3])
    return {"basis": basis.group(1) if basis else "", "periods": [p for _, p, _, _ in heads],
            "est": [e for _, _, e, _ in heads], **{k: out.get(k) for k in ("rev", "op", "ebitda")}}


def fetch(code):
    if FIXTURE_DIR:
        d = Path(FIXTURE_DIR)
        a, b = d / f"{code}_c1020001.html", d / f"{code}_cf4002s.json"
        return (a.read_text(encoding="utf-8") if a.exists() else "", b.read_text(encoding="utf-8") if b.exists() else "")
    ov = _get(f"{BASE}c1020001.aspx?cmp_cd={code}")
    prof, last = "", None
    for gubun in ("IFRSS", "MAIN"):
        for attempt in range(2):
            try:
                if not _ENC["enc"] or attempt:
                    _refresh_enc(code)
                prof = _get(f"{BASE}cF4002.aspx?cmp_cd={code}&frq=0&rpt=1&finGubun={gubun}&frqTyp=0&cn=&encparam={_ENC['enc']}",
                            referer=f"{BASE}c1040001.aspx?cmp_cd={code}")
                if parse_profit(prof):
                    return ov, prof
                break
            except Exception as exc:  # network hiccups are expected
                last = exc
                time.sleep(0.5 * (attempt + 1))
    if last and not prof:
        raise RuntimeError(f"cF4002 {code}: {last}")
    return ov, prof


def build(ov_txt, prof_txt):
    ov, pr = parse_overview(ov_txt), parse_profit(prof_txt)
    if not ov and not pr:
        return None
    return {"fy_month": (ov or {}).get("fy_month"), "emp": (ov or {}).get("periods") or [], "fin": pr}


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
            return code, build(*fetch(code)), None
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
    items = {c: v for c, v in sorted(items.items()) if c in set(codes)}
    out = {
        "meta": {
            "generated_at": now.isoformat(timespec="seconds"),
            "source": "WiseReport(FnGuide) 기업개요 인원 현황(사업보고서 직원 현황, 별도) + 투자지표 수익성(별도 우선) 매출액·영업이익·EBITDA",
            "formula": {"rev_per_emp": "매출액 / 기말인원",
                        "contribution": "영업이익 + 감가상각비(EBITDA-영업이익) + 급여총액 (추정, 변동비 미공시)"},
            "unit": {"pay": "백만원", "fin": "억원"},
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
