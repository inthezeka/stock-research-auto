#!/usr/bin/env python3
"""Consolidated labor cost and depreciation from the DART annual report (display only).

Source: DART 사업보고서 > III. 재무에 관한 사항 > 연결재무제표 주석 > "비용의 성격별 분류"
  (companies without subsidiaries: 재무제표 주석). No OpenDART key is needed: the public
  search (dsab007/detailSearch.ax), report index (dsaf001/main.do) and section viewer
  (report/viewer.do) pages are read.

From the latest annual report's current-year column it keeps:
  labor = 종업원급여 (급여·퇴직급여·복리후생비·주식보상 등, 매출원가+판관비 전체)
  da    = 감가상각비·무형자산상각비·사용권자산상각비
  total = 표 합계 (= 매출원가 + 판매비와관리비)
all in 억원. The unit is read from the table and cross-checked with the consolidated
매출액 - 영업이익 from data/fin-summary.json ("check": "ok" | "unit_fixed" | "unverified" | "mismatch").

The site uses it for the consolidated contribution-margin estimate:
  공헌이익 = 영업이익 + da + labor ;  공헌이익률 = 공헌이익 / 매출액
Not used in any score.

Entries refresh every COST_REFRESH_DAYS (default 20; the source is annual), oldest first,
inside COST_TIME_BUDGET seconds. Output: data/cost-nature.json
Offline: COST_FIXTURE_DIR=<dir> reads <code>.json ({rcp,title,basis,node,segs:[html,...]}).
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
from urllib.parse import urlencode
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
THEME_PATH = ROOT / "config" / "fundamental_themes.json"
FUND_PATH = ROOT / "data" / "fundamentals.json"
FIN_PATH = ROOT / "data" / "fin-summary.json"
OUT_PATH = ROOT / "data" / "cost-nature.json"
KST = timezone(timedelta(hours=9))
FIXTURE_DIR = os.environ.get("COST_FIXTURE_DIR")
TIME_BUDGET = float(os.environ.get("COST_TIME_BUDGET", "150"))
REFRESH_DAYS = float(os.environ.get("COST_REFRESH_DAYS", "20"))
WORKERS = int(os.environ.get("COST_WORKERS", "1"))
# DART blocks an IP for a while after bursts of requests: keep one request at a time with a pause.
PAUSE = float(os.environ.get("COST_PAUSE", "1.5"))
_BLOCKED = [False]
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
DART = "https://dart.fss.or.kr"
UNITS = {"원": 1e-8, "천원": 1e-5, "백만원": 1e-2, "억원": 1.0}

LABOR_TOTAL = re.compile(r"종업원\s*급여|종업원\s*관련|인\s*건\s*비")
LABOR_PART = re.compile(r"급\s*여|임\s*금|상\s*여|퇴\s*직|복\s*리\s*후\s*생|주식\s*보상|주식기준보상")
LABOR_EXCL = re.compile(r"충당|미지급|환입|수수료|용역")
DA_ROW = re.compile(r"상\s*각")
DA_EXCL = re.compile(r"대\s*손|손상")
TOTAL_ROW = re.compile(r"^(합\s*계|총\s*계|계|영업비용\s*합계|비용\s*합계|합계\s*\(.*\))\s*(\(\*.*\))?$")


def _get(url, data=None, timeout=20):
    if _BLOCKED[0]:
        raise RuntimeError("DART unreachable; stop for this run")
    time.sleep(PAUSE)
    h = {"User-Agent": UA, "Accept": "text/html,*/*", "Referer": DART + "/dsab007/main.do"}
    body = None
    if data is not None:
        body = urlencode(data).encode()
        h["Content-Type"] = "application/x-www-form-urlencoded"
    with urlopen(Request(url, data=body, headers=h), timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def _text(s):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", s or ""))).strip()


def _num(s):
    t = _text(s).replace(",", "").replace(" ", "")
    neg = t.startswith("(") and t.endswith(")")
    t = t.strip("()")
    if t.startswith("△") or t.startswith("▲"):
        neg, t = True, t[1:]
    if not re.fullmatch(r"-?\d+(\.\d+)?", t):
        return None
    v = float(t)
    return -v if neg else v


def find_report(name, today=None):
    """Latest 사업보고서 receipt number for an exact company name."""
    today = today or datetime.now(KST)
    s = _get(DART + "/dsab007/detailSearch.ax", {
        "currentPage": "1", "maxResults": "30", "maxLinks": "10", "sort": "date", "series": "desc",
        "textCrpCik": "", "textCrpNm": name, "startDate": (today - timedelta(days=540)).strftime("%Y%m%d"),
        "endDate": today.strftime("%Y%m%d"), "publicType": "A001", "reportName": ""})
    for tr in re.findall(r"<tr>(.*?)</tr>", s, flags=re.S):
        tds = re.findall(r"<td[^>]*>(.*?)</td>", tr, flags=re.S)
        if len(tds) < 3:
            continue
        m = re.search(r'rcpNo=(\d+)"[^>]*>(.*?)</a>', tds[2], flags=re.S)
        corp = re.search(r"<a[^>]*>(.*?)</a>", tds[1], flags=re.S)
        if m and corp and _text(corp.group(1)) == name and "사업보고서" in _text(m.group(2)):
            return m.group(1), _text(m.group(2))
    return None, None


def fetch_notes(rcp):
    page = _get(f"{DART}/dsaf001/main.do?rcpNo={rcp}")
    nodes = re.findall(r"\['text'\]\s*=\s*\"([^\"]*)\";.*?\['rcpNo'\]\s*=\s*\"(\d+)\";\s*\S+\['dcmNo'\]\s*=\s*\"(\d+)\";"
                       r"\s*\S+\['eleId'\]\s*=\s*\"(\d+)\";\s*\S+\['offset'\]\s*=\s*\"(\d+)\";\s*\S+\['length'\]\s*=\s*\"(\d+)\";"
                       r"\s*\S+\['dtd'\]\s*=\s*\"([^\"]+)\"", page, flags=re.S)
    pick = next((n for n in nodes if re.search(r"연결재무제표\s*주석", n[0])), None)
    basis = "연결"
    if not pick:
        pick, basis = next((n for n in nodes if re.search(r"재무제표\s*주석", n[0])), None), "별도"
    if not pick:
        return None, None, None
    t, r, d, e, o, ln, dtd = pick
    body = _get(f"{DART}/report/viewer.do?rcpNo={r}&dcmNo={d}&eleId={e}&offset={o}&length={ln}&dtd={dtd}", timeout=40)
    return basis, t, body


def _segments(body):
    segs, i = [], -1
    while True:
        i = body.find("성격별", i + 1)
        if i < 0:
            return segs
        st = max(0, i - 1500)
        if segs and st < segs[-1][1]:
            continue
        segs.append((st, min(len(body), i + 30000)))


def _rows(table):
    out = []
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", table, flags=re.S | re.I):
        cells = re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", tr, flags=re.S | re.I)
        if cells:
            out.append(cells)
    return out


def parse_table_after(seg, pos):
    """First data table after `pos` in `seg`: (unit_text, rows[(label, value)])."""
    unit = None
    cur = pos
    low = seg.lower()
    for _ in range(4):
        a = low.find("<table", cur)
        if a < 0 or a - pos > 8000:
            return unit, None
        b = low.find("</table>", a)
        if b < 0:
            return unit, None
        tbl = seg[a:b]
        um = re.search(r"단위\s*[:：]\s*(백만원|천원|억원|원)", _text(seg[pos:b]))
        if um:
            unit = um.group(1)
        rows = _rows(tbl)
        heads = []
        for cells in rows[:4]:
            if any(_num(c) is not None for c in cells[1:]):
                break
            heads.append([_text(c) for c in cells])
        flat = [h.replace(" ", "") for row in heads for h in row]
        sub = [h.replace(" ", "") for h in (heads[-1] if heads else [])]
        has_cur = any(h.startswith("당기") for h in flat)
        sum_pos = [i for i, h in enumerate(sub) if re.search(r"합계$|^계$|총계$", h)]
        pick = 0  # first numeric column (당기)
        if sum_pos and has_cur and len(heads) >= 2:
            labels_in_sub = sum(1 for h in sub if not h) if sub and not sub[0] else 0
            numeric_cols = [h for h in sub if h]
            first_sum = next((k for k, h in enumerate(numeric_cols) if re.search(r"합계$|^계$|총계$", h)), None)
            pick = first_sum if first_sum is not None else 0
            _ = labels_in_sub
        elif sum_pos:
            pick = -1  # columns are 매출원가 / 판관비 / 합계 -> take the total
        data = []
        for cells in rows[len(heads):]:
            label = _text(cells[0])
            nums = [_num(c) for c in cells[1:]]
            nums = [v for v in nums if v is not None]
            if not label or not nums:
                continue
            if pick == -1:
                v = nums[-1]
            else:
                v = nums[pick] if pick < len(nums) else nums[0]
            data.append((label, v))
        if len(data) >= 4:
            return unit, data
        cur = b + 8
    return unit, None


def extract(segs):
    """Pick the 'nature of expense' table and sum labor / D&A rows (raw units)."""
    for seg in segs:
        for m in re.finditer(r"성격별", seg):
            unit, data = parse_table_after(seg, m.end())
            if not data:
                continue
            labels = [lab for lab, _ in data]
            if not any(LABOR_TOTAL.search(l) or LABOR_PART.search(l) for l in labels):
                continue
            def is_total(lab):
                s = lab.replace(" ", "")
                if LABOR_TOTAL.search(s) or LABOR_PART.search(s) or DA_ROW.search(s):
                    return False
                return bool(TOTAL_ROW.match(s) or re.search(r"(합계|총계)(\(.*\))?$", s) or re.fullmatch(r"(계속영업,)?성격별비용", s))
            tot = [v for lab, v in data if is_total(lab)]
            total = max(tot) if tot else None
            lt = [(lab, v) for lab, v in data if LABOR_TOTAL.search(lab) and not LABOR_EXCL.search(lab) and not re.search(r"기타장기|분류$", lab)]
            lp = [(lab, v) for lab, v in data if LABOR_PART.search(lab) and not LABOR_EXCL.search(lab) and not DA_ROW.search(lab)]
            if lt:
                # Hierarchical (XBRL) tables repeat the total and list its parts: take the largest total row.
                top = max(lt, key=lambda x: abs(x[1]))
                labor, labor_rows = top[1], [top[0]]
            elif lp:
                labor, labor_rows = sum(v for _, v in lp), [l for l, _ in lp]
            else:
                continue
            da_rows = [(lab, v) for lab, v in data if DA_ROW.search(lab) and not DA_EXCL.search(lab)]
            combo = [x for x in da_rows if re.search(r"감가상각비?\s*(와|과|및|,)|상각비\s*\(|및\s*무형|와\s*상각", x[0])]
            if combo:
                top = max(combo, key=lambda x: abs(x[1]))
                da, da_names = top[1], [top[0]]
            elif da_rows:
                da, da_names = sum(v for _, v in da_rows), [l for l, _ in da_rows]
            else:
                da, da_names = None, []
            if not labor:
                continue
            return {"unit": unit, "labor": labor, "da": da, "total": total, "labor_rows": labor_rows, "da_rows": da_names}
    return None


def resolve_unit(x, expected_cost):
    """Convert to 억원 using the stated unit, cross-checked against 매출액-영업이익 (억원)."""
    stated = UNITS.get(x.get("unit") or "")
    check = "unverified"
    f = stated
    if x.get("total") and expected_cost and expected_cost > 0:
        fits = [k for k, fac in UNITS.items() if 0.8 <= x["total"] * fac / expected_cost <= 1.25]
        if stated and 0.8 <= x["total"] * stated / expected_cost <= 1.25:
            check = "ok"
        elif len(fits) == 1:
            f, check = UNITS[fits[0]], "unit_fixed"
        else:
            check = "mismatch"
    elif expected_cost and expected_cost > 0 and f:
        # No total row: accept when labor is a plausible share of operating costs.
        share = x["labor"] * f / expected_cost
        check = "plausible" if 0.005 <= share <= 0.7 else "mismatch"
    if f is None:
        return None
    return {"labor": round(x["labor"] * f, 2), "da": None if x["da"] is None else round(x["da"] * f, 2),
            "total": None if x["total"] is None else round(x["total"] * f, 2), "check": check,
            "labor_rows": x["labor_rows"][:6], "da_rows": x["da_rows"][:4]}


def load_json(p, default=None):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except Exception:
        return default


def expected_cost(fin_item, year):
    if not fin_item or year is None:
        return None
    try:
        i = next(k for k, (p, e) in enumerate(zip(fin_item["periods"], fin_item.get("est") or [])) if p == year and not e)
    except StopIteration:
        return None
    rows = fin_item.get("rows") or {}
    rev = (rows.get("rev") or [None] * 9)[i]
    op = (rows.get("op") or [None] * 9)[i]
    if op is None:
        op = (rows.get("op_reported") or [None] * 9)[i]
    return rev - op if rev is not None and op is not None else None


def collect(code, name):
    if FIXTURE_DIR:
        p = Path(FIXTURE_DIR) / f"{code}.json"
        raw = load_json(p, {}) if p.exists() else {}
        if "fetch" in str(raw.get("err") or "").lower() or not raw:
            raise RuntimeError("fixture: not collected")
        return raw.get("rcp"), raw.get("title"), raw.get("basis"), raw.get("segs") or []
    rcp, title = find_report(name)
    if not rcp:
        return None, None, None, []
    basis, _, body = fetch_notes(rcp)
    if not body:
        return rcp, title, None, []
    return rcp, title, basis, [body[a:b] for a, b in _segments(body)]


def main():
    themes = load_json(THEME_PATH, {}) or {}
    codes = sorted({str(c).zfill(6) for s in themes.get("sectors") or [] for c in s.get("codes") or []})
    names = {c: (v or {}).get("name") for c, v in ((load_json(FUND_PATH, {}) or {}).get("items") or {}).items()}
    fin = (load_json(FIN_PATH, {}) or {}).get("items") or {}
    prev = load_json(OUT_PATH, {}) or {}
    items = dict(prev.get("items") or {})
    now = datetime.now(KST)

    def age_days(c):
        ts = (items.get(c) or {}).get("fetched_at")
        try:
            return (now - datetime.fromisoformat(ts)).total_seconds() / 86400
        except Exception:
            return 1e9

    due = sorted([c for c in codes if names.get(c) and (age_days(c) >= REFRESH_DAYS or FIXTURE_DIR)], key=lambda c: -age_days(c))
    deadline = time.time() + TIME_BUDGET
    ok, none, failed, skipped = 0, 0, [], 0

    def work(code):
        if time.time() > deadline:
            return code, None, "budget"
        try:
            return code, collect(code, names[code]), None
        except Exception as exc:
            if not FIXTURE_DIR and ("timed out" in str(exc) or "Connection" in str(exc) or "Remote end" in str(exc)):
                _BLOCKED[0] = True  # likely rate-limited: keep cached values, retry next run
            return code, None, str(exc)[:120]

    with ThreadPoolExecutor(max_workers=1 if FIXTURE_DIR else WORKERS) as ex:
        for code, res, err in ex.map(work, due):
            if err == "budget":
                skipped += 1
                continue
            if err:
                failed.append(code)
                continue
            rcp, title, basis, segs = res
            ym = re.search(r"\((\d{4})\.(\d{2})\)", title or "")
            year = int(ym.group(1)) if ym else None
            entry = {"fetched_at": now.isoformat(timespec="seconds"), "rcp": rcp, "report": title, "year": year, "basis": basis}
            x = extract(segs) if segs else None
            r = resolve_unit(x, expected_cost(fin.get(code), year)) if x else None
            if r:
                entry.update(r)
                ok += 1
            else:
                entry["none"] = "no_report" if not rcp else "no_table"
                none += 1
            items[code] = entry
    items = {c: v for c, v in sorted(items.items()) if c in set(codes)}
    out = {
        "meta": {
            "generated_at": now.isoformat(timespec="seconds"),
            "source": "DART 사업보고서 연결재무제표 주석(없으면 재무제표 주석) · 비용의 성격별 분류 · 당기",
            "unit": "억원", "refresh_days": REFRESH_DAYS, "universe": len(codes), "cached": len(items),
            "with_labor": sum(1 for v in items.values() if v.get("labor") is not None),
            "refreshed_ok": ok, "no_table": none, "failed": failed[:50], "deferred": skipped,
        },
        "items": items,
    }
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(json.dumps(out["meta"], ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
