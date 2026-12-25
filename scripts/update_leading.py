#!/usr/bin/env python3
"""Leading indicators that usually arrive before sell-side reports.

Writes data/leading-indicators.json for leading.html.

Sources (all public, no paid data):
  1) Memory spot prices      DRAMeXchange home page (DRAM / LPDDR / NAND spot tables)
                             -> history is accumulated here, one point per update date.
  2) Taiwan substrate makers FinMind TaiwanStockMonthRevenue (Unimicron 3037, Nan Ya PCB 8046, Kinsus 3189)
  3) Korea customs exports   customs.go.kr press releases (1-10 / 1-20 day and monthly releases, .hwpx attachment)
                             optional: data.go.kr item trade API for HS 8534 (PCB) / 854232 (memory)
                             when the DATA_GO_KR_KEY secret is set.
  4) Hyperscaler capex       SEC XBRL companyconcept PaymentsToAcquirePropertyPlantAndEquipment
                             + company guidance kept in config/leading_guidance.json (manual, sourced).

  5) Free cash flow        Reported operating cash flow less matched cash Capex, USD.
  6) US policy rates       FRED target bounds and the Fed meeting calendar.

Every block fails independently: a broken source keeps the previous values and is reported in meta.errors.
Standard library only, so it can run anywhere.  LEADING_FIXTURE_DIR=<dir> replays saved responses for tests.
"""
from __future__ import annotations

import html as htmllib
import io
import gzip
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
import zipfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "leading-indicators.json"
GUIDANCE = ROOT / "config" / "leading_guidance.json"
KST = timezone(timedelta(hours=9))
UA = "Mozilla/5.0 (compatible; stock-research-auto/1.0; +https://github.com/inthezeka/stock-research-auto)"
# SEC fair-access policy rejects requests whose User-Agent lacks a "Name email" contact (HTTP 403).
SEC_UA = os.environ.get("SEC_USER_AGENT") or "stock-research-auto inthezeka@users.noreply.github.com"
FIXTURE = os.environ.get("LEADING_FIXTURE_DIR")
errors: list[str] = []

TW_COMPANIES = [
    {"code": "3037", "name": "Unimicron", "name_ko": "유니마이크론", "role": "ABF·HDI·PCB (대만 최대 기판사)"},
    {"code": "8046", "name": "Nan Ya PCB", "name_ko": "난야PCB", "role": "ABF·BT 패키지 기판"},
    {"code": "3189", "name": "Kinsus", "name_ko": "킨서스", "role": "BT·ABF 패키지 기판 (메모리·모바일)"},
]
CAPEX_COMPANIES = [
    {"ticker": "MSFT", "name": "Microsoft", "cik": "0000789019", "fy_note": "회계연도 7월 시작"},
    {"ticker": "GOOGL", "name": "Alphabet", "cik": "0001652044", "fy_note": ""},
    {"ticker": "AMZN", "name": "Amazon", "cik": "0001018724", "fy_note": ""},
    {"ticker": "META", "name": "Meta", "cik": "0001326801", "fy_note": ""},
    {"ticker": "ORCL", "name": "Oracle", "cik": "0001341439", "fy_note": "회계연도 6월 시작"},
]
EXPORT_ITEMS = ["반도체", "컴퓨터주변기기", "무선통신기기", "석유제품", "승용차"]


# --------------------------------------------------------------------------- http
def _fixture_name(url: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "_", url)[:180]


def get(url: str, *, binary: bool = False, headers: dict | None = None, timeout: int = 30, tries: int = 3):
    if FIXTURE:
        p = Path(FIXTURE) / _fixture_name(url)
        if not p.exists():
            raise FileNotFoundError(f"fixture missing: {p.name}")
        data = p.read_bytes()
        return data if binary else data.decode("utf-8", "replace")
    h = {"User-Agent": UA, "Accept-Language": "ko,en;q=0.8"}
    h.update(headers or {})
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers=h)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                data = r.read()
                if r.headers.get("Content-Encoding", "").lower() == "gzip":
                    data = gzip.decompress(data)
            return data if binary else data.decode("utf-8", "replace")
        except Exception as e:  # noqa: BLE001
            last = e
            if getattr(e, 'code', 0) in (400, 401, 403, 404) or i+1 == tries:
                break
            time.sleep(1.5 * (i + 1))
    raise RuntimeError(f"GET failed {url}: {last}")


def num(s):
    if s is None:
        return None
    s = str(s).strip().replace(",", "").replace("%", "").replace(" ", "")
    neg = s.startswith("△") or s.startswith("▽") or s.startswith("-")
    s = s.lstrip("△▽-+")
    try:
        v = float(s)
    except ValueError:
        return None
    return -v if neg else v


def pct(a, b):
    if a is None or b in (None, 0):
        return None
    return round((a / b - 1) * 100, 2)


def load_prev() -> dict:
    try:
        return json.loads(OUT.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}


# --------------------------------------------------------------------------- 1) memory spot
MONTHS = {m: i for i, m in enumerate(["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"], 1)}
# key -> (start marker, label). The wafer table re-uses a generic tbody id, so locate by section marker.
SPOT_TABLES = {
    "dram": ('id="NationalDramSpotPrice_show_day"', "DRAM 현물 (일간)"),
    "nand": ('id="NationalFlashSpotPrice_show_day"', "NAND 칩 현물"),
    "wafer": ("<!-- Wafer Spot Price -->", "NAND 웨이퍼 현물 (주간)"),
}


def _cell_text(c: str) -> str:
    return re.sub(r"\s+", " ", htmllib.unescape(re.sub(r"<[^>]+>", " ", c))).strip()


def parse_dramx(page: str) -> dict:
    out = {}
    for key, (marker, label) in SPOT_TABLES.items():
        s = page.find(marker)
        if s < 0:
            continue
        m = re.compile(r"Last Update:\s*([A-Za-z]{3})\.(\d{1,2})\s+(\d{4})\s+(\d{1,2}:\d{2})").search(page, s, s + 1500)
        as_of = None
        if m:
            as_of = date(int(m.group(3)), MONTHS.get(m.group(1), 1), int(m.group(2))).isoformat()
        item_at = page.find(">Item<", s)
        i = page.rfind("<tbody", s, item_at) if item_at > 0 else -1
        if i < 0:
            continue
        j = page.find("</tbody>", i)
        rows = []
        for r in re.findall(r"<tr[^>]*>([\s\S]*?)</tr>", page[i:j]):
            cells = [_cell_text(c) for c in re.findall(r"<td[^>]*>([\s\S]*?)</td>", r)]
            if len(cells) < 7 or cells[0] in ("Item", ""):
                continue
            avg = num(cells[5])
            if avg is None:
                continue
            rows.append({
                "item": cells[0], "daily_high": num(cells[1]), "daily_low": num(cells[2]),
                "session_high": num(cells[3]), "session_low": num(cells[4]),
                "avg": avg, "chg_pct": num(cells[6]),
            })
        if rows:
            out[key] = {"as_of": as_of, "label": label, "rows": rows}
    if "dram" not in out:
        raise ValueError("DRAM spot table not found")
    return out


def update_memory(prev: dict) -> dict:
    old = prev.get("memory") or {}
    history = old.get("history") or {}
    page = get("https://www.dramexchange.com/")
    tables = parse_dramx(page)
    for name in SPOT_TABLES:
        stamp = tables.get(name, {}).get('as_of')
        if not stamp or stamp < (old.get('tables', {}).get(name, {}).get('as_of') or ''):
            raise ValueError(f'{name}: missing or older price table')
    for key, t in tables.items():
        d = t.get("as_of")
        if not d:
            continue
        for r in t["rows"]:
            hk = f"{key}|{r['item']}"
            pts = [p for p in history.get(hk, []) if p[0] != d]
            pts.append([d, r["avg"]])
            pts.sort(key=lambda p: p[0])
            history[hk] = pts[-500:]
    # derived changes from accumulated history (5 points / 20 points back)
    for key, t in tables.items():
        for r in t["rows"]:
            pts = history.get(f"{key}|{r['item']}", [])
            r["chg_5"] = pct(pts[-1][1], pts[-6][1]) if len(pts) >= 6 else None
            r["chg_20"] = pct(pts[-1][1], pts[-21][1]) if len(pts) >= 21 else None
            r["points"] = len(pts)
    first = min((p[0][0] for p in history.values() if p), default=None)
    return {"source": "DRAMeXchange (TrendForce) spot price, session average", "url": "https://www.dramexchange.com/",
            "tables": tables, "history": history, "history_since": first,
            "note": "현물가 이력은 이 사이트가 매일 수집해 쌓은 값입니다(과거 이력은 무료 공개 원천이 없음)."}


# --------------------------------------------------------------------------- 2) Taiwan substrate revenue
def update_taiwan(prev: dict) -> dict:
    start = (date.today().replace(day=1) - timedelta(days=365 * 3)).isoformat()
    comps = []
    agg: dict[str, float] = {}
    agg_n: dict[str, int] = {}
    for c in TW_COMPANIES:
        url = ("https://api.finmindtrade.com/api/v4/data?dataset=TaiwanStockMonthRevenue"
               f"&data_id={c['code']}&start_date={start}")
        js = json.loads(get(url))
        rows = js.get("data") or []
        if not rows:
            raise ValueError(f"FinMind empty for {c['code']}: {js.get('msg')}")
        by = {}
        for r in rows:
            ym = f"{int(r['revenue_year']):04d}-{int(r['revenue_month']):02d}"
            by[ym] = {"ym": ym, "revenue": float(r["revenue"]), "recorded_at": (r.get("create_time") or "")[:10] or None}
        yms = sorted(by)
        series = []
        for ym in yms:
            y, m = map(int, ym.split("-"))
            prev_y = f"{y-1:04d}-{m:02d}"
            pm = f"{y if m > 1 else y-1:04d}-{(m-1) or 12:02d}"
            rec = dict(by[ym])
            rec["yoy"] = pct(rec["revenue"], by.get(prev_y, {}).get("revenue"))
            rec["mom"] = pct(rec["revenue"], by.get(pm, {}).get("revenue"))
            series.append(rec)
            agg[ym] = agg.get(ym, 0) + rec["revenue"]
            agg_n[ym] = agg_n.get(ym, 0) + 1
        comps.append({**c, "series": series[-36:]})
        time.sleep(0.6)
    full = sorted(k for k, n in agg_n.items() if n == len(TW_COMPANIES))
    prior = (prev.get('taiwan_pcb') or {}).get('aggregate') or []
    if not full or (prior and full[-1] < prior[-1]['ym']):
        raise ValueError('Taiwan: incomplete or regressed month')
    aggregate = []
    for ym in full:
        y, m = map(int, ym.split("-"))
        py = f"{y-1:04d}-{m:02d}"
        aggregate.append({"ym": ym, "revenue": agg[ym], "yoy": pct(agg[ym], agg.get(py) if py in full else None)})
    for i, a in enumerate(aggregate):
        last3 = [x for x in aggregate[max(0, i - 2): i + 1]]
        prev3 = []
        for x in last3:
            y, m = map(int, x["ym"].split("-"))
            k = f"{y-1:04d}-{m:02d}"
            if k in agg and k in full:
                prev3.append(agg[k])
        a["yoy_3m"] = pct(sum(x["revenue"] for x in last3), sum(prev3)) if len(prev3) == len(last3) == 3 else None
    return {"source": "FinMind TaiwanStockMonthRevenue (TWSE/TPEx 월매출 공시)", "unit": "TWD",
            "companies": comps, "aggregate": aggregate[-36:],
            "note": "대만 상장사는 매월 10일까지 전월 매출을 공시합니다."}


# --------------------------------------------------------------------------- 3) Korea customs exports
CUSTOMS_LIST = ("https://www.customs.go.kr/kcs/na/ntt/selectNttList.do?mi=2891&bbsId=1362&searchType=sj"
                "&searchValue=" + urllib.parse.quote("수출입 현황") + "&listCo=50")
CUSTOMS_VIEW = "https://www.customs.go.kr/kcs/na/ntt/selectNttInfo.do?mi=2891&bbsId=1362&nttSn={id}&nttSnUrl={url}"
CUSTOMS_FILE = "https://www.customs.go.kr/common/nttFileDownload.do?fileKey={key}"


def parse_customs_list(page: str) -> list[dict]:
    out = []
    for tr in re.findall(r"<tr>([\s\S]*?)</tr>", page):
        m = re.search(r'data-id="(\d+)" data-url="([0-9a-f]+)"[^>]*title="([^"]+)"', tr)
        d = re.search(r'data-table="date">\s*([\d.]+)\s*<', tr)
        if not m:
            continue
        title = re.sub(r"\s+", " ", htmllib.unescape(m.group(3))).strip()
        out.append({"id": m.group(1), "url": m.group(2), "title": title,
                    "posted": d.group(1).replace(".", "-") if d else None})
    return out


def classify(title: str):
    if "수출입 현황" not in title or "기업규모" in title:
        return None
    m = re.search(r"(\d{4})년\s*(\d{1,2})월\s*1일\s*~\s*\d{1,2}월\s*(\d{1,2})일", title)
    if m:
        y, mo, end = int(m.group(1)), int(m.group(2)), int(m.group(3))
        return {"kind": f"{end}d", "year": y, "month": mo, "end_day": end,
                "label": f"{y}.{mo:02d} 1~{end}일", "order": f"{y:04d}-{mo:02d}-{end:02d}"}
    m = re.search(r"(\d{4})년\s*(\d{1,2})월\s*월간\s*수출입 현황\s*\[확정치\]", title)
    if m:
        y, mo = int(m.group(1)), int(m.group(2))
        return {"kind": "confirmed", "year": y, "month": mo, "end_day": 31,
                "label": f"{y}.{mo:02d} 월간 확정", "order": f"{y:04d}-{mo:02d}-32"}
    m = re.search(r"(?:(\d{4})년|’(\d\d)년)\s*(\d{1,2})월\s*(?:및 연간\s*)?수출입 현황\s*\[잠정치\]", title)
    if m:
        y = int(m.group(1)) if m.group(1) else 2000 + int(m.group(2))
        mo = int(m.group(3))
        return {"kind": "month", "year": y, "month": mo, "end_day": 31,
                "label": f"{y}.{mo:02d} 월간 잠정", "order": f"{y:04d}-{mo:02d}-31"}
    return None


def hwpx_tokens(blob: bytes) -> list[str]:
    z = zipfile.ZipFile(io.BytesIO(blob))
    toks: list[str] = []
    for n in sorted(z.namelist()):
        if n.startswith("Contents/section") and n.endswith(".xml"):
            x = z.read(n).decode("utf-8", "replace")
            toks += [htmllib.unescape(t).strip() for t in re.findall(r"<hp:t(?:\s[^>]*)?>([^<]*)", x)]
    return [t for t in toks if t]


def parse_release(tokens: list[str], kind: str, view_text: str) -> dict:
    flat = re.sub(r"\s+", " ", " ".join(tokens))
    rec: dict = {"items": {}}
    m = re.search(r"수출은\s*([\d,.]+)\s*억\s*달러\s*로\s*전년동기대비\s*(△?[\d.]+)%\s*(증가|감소)", flat)
    if m:
        rec["total"] = {"amt_100m_usd": num(m.group(1)), "yoy": num(m.group(2)) * (-1 if m.group(3) == "감소" and num(m.group(2)) > 0 else 1)}
    else:
        m = re.search(r"수출\s*은\s*(△?[\d.]+)%\s*(증가|감소)한\s*([\d,.]+)\s*억\s*달러", flat)
        if m:
            y = num(m.group(1))
            rec["total"] = {"amt_100m_usd": num(m.group(3)), "yoy": -abs(y) if m.group(2) == "감소" else y}
    norm = [re.sub(r"\s+", "", t) for t in tokens]
    if kind in ("10d", "20d"):
        try:
            start = norm.index("붙임")
        except ValueError:
            start = 0
        for name in EXPORT_ITEMS:
            for i in range(start, len(norm) - 2):
                if norm[i] == name and num(norm[i + 1]) is not None and num(norm[i + 2]) is not None:
                    rec["items"][name] = {"amt_musd": num(norm[i + 1]), "yoy": num(norm[i + 2])}
                    break
    elif kind == "confirmed":
        alias = {"반도체": "(반도체)", "컴퓨터주변기기": None, "무선통신기기": "-무선통신기기", "석유제품": "ㅇ석유제품", "승용차": "(승용자동차)"}
        try:
            start = norm.index("가.품목별")
        except ValueError:
            start = 0
        for name, key in alias.items():
            if not key:
                continue
            for i in range(start, len(norm) - 3):
                if norm[i] == key and num(norm[i + 1]) is not None and num(norm[i + 2]) is not None:
                    rec["items"][name] = {"amt_musd": num(norm[i + 2]), "prev_musd": num(norm[i + 1]), "yoy": num(norm[i + 3])}
                    break
    tot = (rec.get("total") or {}).get("amt_100m_usd")
    semi = rec["items"].get("반도체", {}).get("amt_musd")
    if tot and semi:
        rec["semi_share"] = round(semi / (tot * 100) * 100, 1)
    vt = re.sub(r"\s+", " ", view_text)
    m = re.search(r"조업일수\s*\[\s*\(’?\d\d\)\s*([\d.]+)\s*일\s*,\s*\(’?\d\d\)\s*([\d.]+)\s*일", vt)
    if m:
        rec["workdays"] = {"prev": num(m.group(1)), "cur": num(m.group(2))}
    m = re.search(r"일평균수출액\s*\[\s*\(’?[\d.]+\)\s*([\d.]+)\s*,\s*\(’?[\d.]+\)\s*([\d.]+)\s*억\s*달러\s*\]\s*(△?[\d.]+)%\s*(증가|감소)", vt)
    if m:
        y = num(m.group(3))
        rec["daily_avg"] = {"prev_100m_usd": num(m.group(1)), "cur_100m_usd": num(m.group(2)),
                            "yoy": -abs(y) if m.group(4) == "감소" else y}
    return rec


def update_customs(prev: dict) -> dict:
    old = prev.get("kr_exports") or {}
    cache = {r["id"]: r for r in (old.get("releases") or []) if r.get("id")}
    # Retry the smaller filtered list, then the unfiltered official bulletin.
    listing = []
    small = CUSTOMS_LIST.replace('listCo=50', 'listCo=10')
    general = 'https://www.customs.go.kr/kcs/na/ntt/selectNttList.do?bbsId=1362&mi=2891&listCo=50'
    last = 'empty'
    for url, limit in ((small if cache else CUSTOMS_LIST, 14), (CUSTOMS_LIST, 23), (general, 18), (small, 28)):
        try:
            found = [i for i in parse_customs_list(get(url, tries=1, timeout=limit)) if classify(i['title'])]
            if found and max(i['posted'] or '' for i in found) >= max((r.get('posted') or '' for r in cache.values() if r.get('parsed_ok')), default=''):
                listing = found
                break
        except Exception as exc:
            last = type(exc).__name__
        time.sleep(2)
    if not listing:
        raise ValueError(f'관세청 목록 응답 지연 또는 최신 발표 확인 불가 ({last})')
    cutoff = (date.today() - timedelta(days=400)).isoformat()
    fetched = 0
    pending = []
    deadline = time.monotonic() + 85
    for it in listing:
        cls = classify(it["title"])
        if not cls or (it["posted"] and it["posted"] < cutoff):
            continue
        if it["id"] in cache and cache[it["id"]].get("parsed_ok"):
            continue
        if fetched >= int(os.environ.get('LEADING_MAX_CUSTOMS','40')) or time.monotonic() > deadline:
            pending.append(it['posted'])
            break
        rec = {"id": it["id"], "title": it["title"], "posted": it["posted"], **cls,
               "url": CUSTOMS_VIEW.format(id=it["id"], url=it["url"])}
        try:
            view = get(rec["url"], timeout=15, tries=2)
            files = re.findall(r"nttFileDownload\.do\?fileKey=([0-9a-f]+)[^>]*>([\s\S]{0,200}?)</a>", view)
            hw = next((k for k, label in files if "hwpx" in label.lower()), None)
            view_text = htmllib.unescape(re.sub(r"<[^>]+>", " ", view.replace("&nbsp;", " ")))
            if not hw:
                raise ValueError("hwpx attachment not found")
            blob = get(CUSTOMS_FILE.format(key=hw), binary=True, timeout=18, tries=2)
            rec.update(parse_release(hwpx_tokens(blob), cls["kind"], view_text))
            if not rec.get('total') or (cls['kind'] in ('10d','20d') and not rec.get('items',{}).get('반도체')):
                raise ValueError('필수 수출 항목 누락')
            rec['parsed_ok'] = True
        except Exception as e:  # noqa: BLE001
            rec["parsed_ok"] = False
            rec["error"] = str(e)[:200]
        if not rec['parsed_ok']:
            pending.append(it['posted'])
            continue
        cache[it['id']] = rec
        fetched += 1
        time.sleep(0.4)
    releases = sorted(cache.values(), key=lambda r: (r.get("order") or "", r.get("posted") or ""), reverse=True)[:60]
    if pending:
        errors.append(f'kr_exports: 첨부 자료 확인 필요 ({pending[0]})')
    if not any(r.get('parsed_ok') for r in releases):
        raise ValueError('관세청 유효 수출 자료 없음')
    return {"source": "관세청 보도자료(수출입 현황 잠정치·확정치)", "list_url": CUSTOMS_LIST,
            "releases": releases,
            "note": "1~10일·1~20일 값은 해당 월 1일부터의 누계 잠정치입니다. 조업일수 차이를 함께 보세요."}


def update_hs_monthly(old: dict) -> dict:
    key = os.environ.get("DATA_GO_KR_KEY", "").strip()
    if not key:
        return {"enabled": False, "reason": "DATA_GO_KR_KEY 미설정 (공공데이터포털 '관세청_품목별 수출입실적(GW)' 키를 GitHub Secret으로 등록하면 활성화)",
                "series": old.get("series") or {}}
    end = date.today().replace(day=1) - timedelta(days=1)
    start = date(end.year - 1, end.month, 1)
    series = {}
    for hs, label in (("8534", "인쇄회로(PCB) HS 8534"), ("854232", "메모리 반도체 HS 8542.32")):
        url = ("https://apis.data.go.kr/1220000/Itemtrade/getItemtradeList?serviceKey=" + urllib.parse.quote(key, safe="%")
               + f"&strtYymm={start:%Y%m}&endYymm={end:%Y%m}&hsSgn={hs}")
        try:
            xml = get(url + "&numOfRows=1000", timeout=12, tries=2)
            pts = []
            for item in re.findall(r"<item>([\s\S]*?)</item>", xml):
                f = dict(re.findall(r"<(\w+)>([^<]*)</\1>", item))
                ym = (f.get("year") or "").replace(".", "-")
                if not re.match(r"\d{4}-\d{2}$", ym):
                    continue
                pts.append({"ym": ym, "exp_usd": num(f.get("expDlr")), "imp_usd": num(f.get("impDlr"))})
            agg = {}
            for p in pts:
                a = agg.setdefault(p["ym"], {"ym": p["ym"], "exp_usd": 0.0, "imp_usd": 0.0})
                a["exp_usd"] += p["exp_usd"] or 0
                a["imp_usd"] += p["imp_usd"] or 0
            if not agg or any(not r['exp_usd'] for r in agg.values()):
                raise ValueError('empty response')
            merged = {p['ym']: p for p in (old.get('series') or {}).get(hs, {}).get('points', [])}
            merged.update(agg)
            pts2 = [merged[k] for k in sorted(merged)][-36:]
            for p in pts2:
                y, m = map(int, p["ym"].split("-"))
                py = merged.get(f"{y-1:04d}-{m:02d}")
                p["yoy"] = pct(p["exp_usd"], py["exp_usd"]) if py else None
            series[hs] = {"label": label, "points": pts2}
        except Exception as e:  # noqa: BLE001
            errors.append(f'hs {hs}: 관세청 품목 통계 응답 확인 필요')
            if (old.get("series") or {}).get(hs):
                series[hs] = old["series"][hs]
    return {"enabled": True, "series": series}


# --------------------------------------------------------------------------- 4) hyperscaler capex
def quarters_from_concept(js: dict) -> list[dict]:
    facts = (js.get("units") or {}).get("USD") or []
    best: dict[tuple, dict] = {}
    for f in facts:
        if not f.get("start") or not f.get("end") or f.get("form") not in ("10-Q", "10-K", "10-Q/A", "10-K/A"):
            continue
        k = (f["start"], f["end"])
        if k not in best or (f.get("filed") or "") > (best[k].get("filed") or ""):
            best[k] = f
    q: dict[str, dict] = {}
    by_start: dict[str, list] = {}
    for (s, e), f in best.items():
        by_start.setdefault(s, []).append(f)
        dur = (date.fromisoformat(e) - date.fromisoformat(s)).days
        if 80 <= dur <= 100:
            q[e] = {"end": e, "start": s, "value": float(f["val"]), "fy": f.get("fy"), "fp": f.get("fp"), "derived": False}
    for s, fs in by_start.items():
        fs.sort(key=lambda f: f["end"])
        for a, b in zip(fs, fs[1:]):
            dur = (date.fromisoformat(b["end"]) - date.fromisoformat(a["end"])).days
            if 80 <= dur <= 100 and b["end"] not in q:
                q[b["end"]] = {"end": b["end"], "start": a["end"], "value": float(b["val"]) - float(a["val"]),
                               "fy": b.get("fy"), "fp": b.get("fp"), "derived": True}
    out = sorted(q.values(), key=lambda r: r["end"])
    for r in out:
        e = date.fromisoformat(r["end"])
        prior = [x for x in out if 350 <= (e - date.fromisoformat(x["end"])).days <= 380]
        r["yoy"] = pct(r["value"], prior[-1]["value"]) if prior else None
        r["cq"] = f"{e.year}Q{(e.month - 1) // 3 + 1}" if e.day > 20 else f"{(e - timedelta(days=25)).year}Q{((e - timedelta(days=25)).month - 1) // 3 + 1}"
    return out


def backup_quarters(c, old):
    # Prefer cash purchases of PPE, not guidance or consensus. SEC history wins.
    symbol = c['ticker']
    end = int(time.time())
    url = (f'https://query1.finance.yahoo.com/ws/fundamentals-timeseries/v1/finance/timeseries/{symbol}'
           f'?symbol={symbol}&type=quarterlyCapitalExpenditure,quarterlyPurchaseOfPPE&period1={end-3*366*86400}&period2={end}')
    text = (Path(FIXTURE) / ('yahoo_' + symbol)).read_text('utf-8') if FIXTURE else get(url, timeout=10, tries=2)
    rows = json.loads(text)['timeseries']['result']
    history = {r['end']:dict(r) for r in old['quarters']}
    last = max(history)
    for field in ('quarterlyPurchaseOfPPE', 'quarterlyCapitalExpenditure'):
        prices = {}
        for block in rows:
            if block.get('meta',{}).get('symbol') != [symbol]:
                continue
            for item in block.get(field) or []:
                if not item or item.get('currencyCode') != 'USD' or item.get('periodType') != '3M':
                    continue
                day = item['asOfDate']
                amount = item['reportedValue']['raw']
                if amount < 0 and day <= date.today().isoformat():
                    prices[day] = -amount
        common = set(prices).intersection(history)
        if last not in common or len(common) < 2 or any(prices[k] != history[k]['value'] for k in common):
            continue
        seq = [dict(r) for r in sorted(history.values(), key=lambda r:r['end'])]
        for day in sorted(d for d in prices if d > last):
            dt = date.fromisoformat(day)
            prior = date.fromisoformat(seq[-1]['end'])
            if not 80 <= (dt-prior).days <= 100:
                raise ValueError('nonconsecutive quarters')
            year_ago = next((r for r in seq if 350 <= (dt-date.fromisoformat(r['end'])).days <= 380), None)
            seq.append(dict(start=(prior+timedelta(days=1)).isoformat(), end=day, value=prices[day],
                            cq=f'{dt.year}Q{(dt.month-1)//3+1}', derived=False, source='Yahoo Finance',
                            yoy=pct(prices[day], year_ago['value']) if year_ago else None))
        return seq, field
    raise ValueError('no matching quarterly cash flow')


def update_capex(prev: dict) -> dict:
    comps = []
    prev_comps = {x.get("ticker"): x for x in ((prev.get("capex") or {}).get("companies") or [])}
    fresh = 0
    for c in CAPEX_COMPANIES:
        qs, used, source = [], None, 'SEC'
        old = prev_comps.get(c['ticker'])
        last = old['quarters'][-1]['end'] if old else ''
        for tag in ('PaymentsToAcquirePropertyPlantAndEquipment', 'PaymentsToAcquireProductiveAssets'):
            url = f"https://data.sec.gov/api/xbrl/companyconcept/CIK{c['cik']}/us-gaap/{tag}.json"
            try:
                raw = get(url, headers={'User-Agent':SEC_UA, 'Accept':'application/json', 'Accept-Encoding':'gzip'}, timeout=9, tries=1)
                cand = quarters_from_concept(json.loads(raw))
                if len(cand) >= 12 and cand[-1]['end'] >= last:
                    qs, used = cand, tag
                    break
            except Exception as exc:
                if '403' in str(exc) or '429' in str(exc):
                    break
            time.sleep(0.35)
        if not qs and old:
            try:
                qs, used = backup_quarters(c, old)
                source = 'Yahoo Finance'
            except Exception:
                pass
        if not qs:
            errors.append(f"capex {c['ticker']}: SEC 및 대체 현금흐름 검증 실패")
            if not old:
                raise ValueError(f"no quarterly capex for {c['ticker']}")
            comps.append({**old, "stale": True})
            continue
        fresh += 1
        if (date.today() - date.fromisoformat(qs[-1]["end"])).days > 150:
            errors.append(f"capex {c['ticker']}: latest quarter {qs[-1]['end']} looks stale")
        last4 = qs[-4:]
        prev4 = qs[-8:-4]
        comps.append({**{k: c[k] for k in ("ticker", "name", "fy_note")}, "source": source, "tag": used, "quarters": qs[-12:],
                      "ttm": sum(x["value"] for x in last4) if len(last4) == 4 else None,
                      "ttm_yoy": pct(sum(x["value"] for x in last4), sum(x["value"] for x in prev4)) if len(prev4) == 4 else None})
        time.sleep(0.3)
    # calendar-quarter sum across the five (only quarters where all five reported)
    bucket: dict[str, dict] = {}
    for c in comps:
        for x in c["quarters"]:
            b = bucket.setdefault(x["cq"], {"cq": x["cq"], "value": 0.0, "n": 0})
            b["value"] += x["value"]
            b["n"] += 1
    if not fresh:
        raise ValueError("SEC unreachable for all companies")
    total = [b for b in sorted(bucket.values(), key=lambda b: b["cq"]) if b["n"] == len(comps)]
    for b in total:
        y, qn = b["cq"].split("Q")
        pb = bucket.get(f"{int(y)-1}Q{qn}")
        b["yoy"] = pct(b["value"], pb["value"]) if pb and pb["n"] == len(comps) else None
    try:
        guidance = json.loads(GUIDANCE.read_text(encoding="utf-8"))
    except Exception as e:  # noqa: BLE001
        errors.append(f"guidance config: {e}")
        guidance = (prev.get("capex") or {}).get("guidance") or {}
    return {"source": "SEC XBRL / Yahoo Finance (현금흐름표 유형자산 취득)",
            "companies": comps, "total_by_cq": total[-12:], "guidance": guidance,
            "note": "SEC 수치는 현금 기준 유형자산 취득액이라 회사가 말하는 capex(금융리스 포함 등)와 다를 수 있습니다. Oracle·Microsoft는 회계연도가 달라 달력 분기로 묶었습니다."}



# Match cash flow and cash Capex on the exact reporting end, not fiscal labels.
def quarterly_ocf(c, costs):
    symbol = c['ticker']
    tag = 'NetCashProvidedByUsedInOperatingActivities'
    url = f"https://data.sec.gov/api/xbrl/companyconcept/CIK{c['cik']}/us-gaap/{tag}.json"
    try:
        raw = get(url, headers={'User-Agent': SEC_UA, 'Accept-Encoding': 'gzip'}, timeout=8, tries=1)
        js = json.loads(raw)
        if int(js['cik']) == int(c['cik']) and js['tag'] == tag:
            ocf = {q['end']: int(q['value']) for q in quarters_from_concept(js) if q['end'] in costs}
            if len(ocf) >= 2 and max(costs) in ocf:
                return ocf, 'SEC'
    except Exception:
        pass
    # On EDGAR rate limits, verify the Yahoo 3M USD statement against both
    # published PPE payments and the provider's own free cash flow identity.
    end = int(time.time())
    fields = ('quarterlyOperatingCashFlow', 'quarterlyPurchaseOfPPE',
              'quarterlyCapitalExpenditure', 'quarterlyFreeCashFlow')
    url = (f'https://query1.finance.yahoo.com/ws/fundamentals-timeseries/v1/finance/timeseries/{symbol}'
           f"?symbol={symbol}&type={','.join(fields)}&period1={end-3*366*86400}&period2={end}")
    raw = (Path(FIXTURE) / ('cash_' + symbol)).read_text('utf-8') if FIXTURE else get(url, timeout=9, tries=2)
    data = {key: {} for key in fields}
    for block in json.loads(raw)['timeseries']['result']:
        if block.get('meta', {}).get('symbol') != [symbol]:
            continue
        for key in fields:
            for r in block.get(key) or []:
                if r and r.get('currencyCode') == 'USD' and r.get('periodType') == '3M':
                    data[key][r['asOfDate']] = int(r['reportedValue']['raw'])
    flow, ppe, spend, cash = (data[k] for k in fields)
    verified = {}
    for day in flow.keys() & costs.keys():
        cost = int(costs[day]['value'])
        if ppe.get(day, spend.get(day)) == -cost and cash.get(day) == flow[day] - cost:
            verified[day] = flow[day]
    if len(verified) < 2 or max(costs) not in verified:
        raise ValueError('cash flow mismatch')
    return verified, 'Yahoo Finance'


def update_fcf(prev, capex):
    prior = {c['ticker']: c for c in prev.get('fcf', {}).get('companies', [])}
    by_ticker = {c['ticker']: c for c in capex.get('companies', [])}
    companies = []
    for c in CAPEX_COMPANIES:
        sym = c['ticker']
        old = prior.get(sym, {})
        try:
            base = by_ticker[sym]
            costs = {q['end']: q for q in base['quarters']}
            if base.get('stale') or (date.today() - date.fromisoformat(max(costs))).days > 150:
                raise ValueError('stale cash Capex')
            values, source = quarterly_ocf(c, costs)
            rows = {r['end']: r for r in old.get('quarters', []) if r['end'] in costs
                    and r['capex'] == costs[r['end']]['value']}
            for day, ocf in values.items():
                q = costs[day]
                cost = int(q['value'])
                rows[day] = dict(cq=q['cq'], end=day, ocf=ocf, capex=cost, fcf=ocf-cost, source=source)
            result = sorted(rows.values(), key=lambda r: r['end'])[-12:]
            if len({q['cq'] for q in result}) != len(result) or (old.get('quarters') and
                    result[-1]['end'] < old['quarters'][-1]['end']):
                raise ValueError('reporting quarter mismatch')
            companies.append(dict(ticker=sym, name=c['name'], cik=c['cik'], source=source, quarters=result))
        except Exception:
            errors.append('FCF ' + sym + ': 동일 분기 현금흐름 검증 실패')
            companies.append(dict(old or dict(ticker=sym, name=c['name'], cik=c['cik'], quarters=[]), stale=True))
        if not FIXTURE:
            time.sleep(0.25)
    return {'companies': companies, 'unit': 'USD'}


FED_SITE = 'https://www.federalreserve.gov/monetarypolicy/'


def target_history():
    try:
        series = []
        for code in ('DFEDTARL', 'DFEDTARU'):
            url = 'https://fred.stlouisfed.org/graph/fredgraph.csv?id=' + code + '&cosd=2024-01-01'
            txt = get(url, timeout=9, tries=2)
            if code not in txt.splitlines()[0]:
                raise ValueError('FRED series')
            series.append({d: float(v) for d, v in re.findall(r'(?m)^(\d{4}-\d\d-\d\d),([0-9.]+)\s*$', txt) if v != '.'})
        lo, hi = series
        dates = sorted(lo.keys() & hi.keys())
        if len(dates) < 90 or (date.today() - date.fromisoformat(dates[-1])).days > 7:
            raise ValueError('FRED data incomplete')
        changes = []
        for a, b in zip(dates, dates[1:]):
            if not 0 <= lo[b] <= hi[b] <= 30 or hi[b] - lo[b] > 1:
                raise ValueError('target range')
            if (lo[a], hi[a]) != (lo[b], hi[b]):
                changes.append([b, lo[b], hi[b], round(100*(hi[b]-hi[a]))])
        if changes:
            return changes, dates[-1], 'FRED'
    except Exception:
        pass
    raw = get(FED_SITE + 'openmarket.htm', timeout=10, tries=2)
    changes = []
    for year, table in re.findall(r'<h4>(20\d\d)</h4>(.*?)</table>', raw, re.S):
        if int(year) < 2024:
            continue
        for row in re.findall(r'<tr[^>]*>(.*?)</tr>', table, re.S):
            cells = [_cell_text(v) for v in re.findall(r'<td[^>]*>(.*?)</td>', row, re.S)]
            if len(cells) != 4:
                continue
            month, day = cells[0].split()[:2]
            dt = date(int(year), MONTHS[month[:3]], int(day)).isoformat()
            low, high = map(float, re.split(r'[-–]', cells[3]))
            if dt <= date.today().isoformat() and 0 <= low <= high <= 30:
                changes.append([dt, low, high, int(cells[1])-int(cells[2])])
    if len(changes) < 2:
        raise ValueError('Fed target table unavailable')
    return sorted(changes), date.today().isoformat(), 'Federal Reserve'


def update_fed(prev):
    changes, asof, source = target_history()
    last = changes[-1]
    old = prev.get('fed') or {}
    if old.get('changes') and last[0] < old['changes'][-1][0]:
        raise ValueError('Fed data older than previous release')
    raw = get(FED_SITE + 'fomccalendars.htm', timeout=10, tries=2)
    released = sorted({datetime.strptime(s, '%Y%m%d').date().isoformat()
                       for s in re.findall(r'/pressreleases/monetary(20\d{6})a\.htm', raw)})
    if not released or released[-1] < old.get('decision', ''):
        raise ValueError('FOMC release list stale')
    next_dates = set()
    parts = re.split(r'(20\d\d) FOMC Meetings', raw)
    for year, section in zip(parts[1::2], parts[2::2]):
        for meeting in section.split('fomc-meeting__month')[1:]:
            if 'Monetary Policy Strategy Meeting' in meeting:
                continue
            m = re.search(r'<strong>([^<]+)</strong>.*?fomc-meeting__date[^>]*>([^<]+)', meeting, re.S)
            if m:
                month = MONTHS.get(m[1].strip().split('/')[-1][:3])
                days = re.findall(r'\d+', m[2])
                if month and days:
                    ds = date(int(year), month, int(days[-1])).isoformat()
                    if ds > released[-1]:
                        next_dates.add(ds)
    if released[-1] > asof or (next_dates and min(next_dates) < (date.today()-timedelta(days=3)).isoformat()):
        raise ValueError('FOMC meeting and rates not synchronized')
    # Changes take effect on the next day. Do not infer decisions from unchanged daily observations.
    decisions = []
    for ds in released[-8:]:
        until = (date.fromisoformat(ds)+timedelta(days=1)).isoformat()
        if until > asof:
            raise ValueError('FOMC target pending')
        ch = [q for q in changes if q[0] <= until]
        if ch:
            d, low, high, bp = ch[-1]
            decisions.append([ds, low, high, bp if ds <= d <= until else 0])
    if not decisions:
        raise ValueError('no FOMC decisions')
    return dict(asof=asof, source=source, decision=decisions[-1][0], decisions=decisions,
                next_dates=sorted(next_dates)[:8], changes=changes[-16:])

# --------------------------------------------------------------------------- main
def main() -> int:
    prev = load_prev()
    out = {"meta": {"generated_at": datetime.now(KST).isoformat(timespec="seconds"), "version": 3}}
    blocks = [("memory", update_memory), ("taiwan_pcb", update_taiwan), ("kr_exports", update_customs), ("capex", update_capex),
              ("fcf", lambda p: update_fcf(p, out.get("capex", {}))), ("fed", update_fed)]
    status = {}
    for key, fn in blocks:
        before = len(errors)
        try:
            out[key] = fn(prev)
            out[key]["updated_at"] = out["meta"]["generated_at"]
            status[key] = 'partial' if len(errors) > before else 'ok'
            if key in ('capex', 'fcf') and status[key] == 'ok' and any(c.get('source') == 'Yahoo Finance' for c in out[key]['companies']):
                status[key] = 'backup'
            if status[key] == 'partial':
                out[key]['updated_at'] = (prev.get(key) or {}).get('updated_at')
        except Exception as e:  # noqa: BLE001
            errors.append(f"{key}: {e}")
            status[key] = "stale" if prev.get(key) else "missing"
            if prev.get(key):
                out[key] = prev[key]
    # Item trade is independent of the press bulletin. Never log a URL containing the API key.
    old_hs = (prev.get('kr_exports') or {}).get('hs_monthly') or {}
    n = len(errors)
    try:
        hs = update_hs_monthly(old_hs)
        status['hs'] = 'disabled' if not hs.get('enabled') else ('partial' if len(errors) > n else 'ok')
    except Exception:
        errors.append('hs: 관세청 품목 통계 확인 필요')
        hs, status['hs'] = old_hs, 'stale'
    out.setdefault('kr_exports', {})['hs_monthly'] = hs
    out['meta']['status'] = status
    out["meta"]["errors"] = errors
    if os.getenv('GITHUB_ACTIONS'):
        if status['capex'] == 'backup':
            print('::warning title=Capex::SEC unavailable; checked against matching quarterly USD cash flows.')
        for k,v in status.items():
            if v in ('partial','stale','missing'):
                print(f'::error title=Leading indicators::{k}: {v}')
        if os.getenv('GITHUB_STEP_SUMMARY'):
            with open(os.environ['GITHUB_STEP_SUMMARY'], 'a', encoding='utf-8') as summary:
                print('### 선행지표 수집 결과', out['meta']['generated_at'], file=summary)
                for k,v in status.items():
                    print(f'- {k}: {v}', file=summary)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(json.dumps(out["meta"], ensure_ascii=False, indent=1))
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())

