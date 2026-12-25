#!/usr/bin/env python3
"""KOSPI 종가 신뢰 체크 -> data/close-trust.json

삼성전자·SK하이닉스 단일종목 2배(레버리지/인버스) ETF는 장 마감에 기계적으로 리밸런싱한다
(오르면 더 사고, 내리면 더 판다). 그 주문이 코스피 종가를 끌고 갔는지 4단계로 점검한다.

  1) 큰 날      : 삼성전자 또는 SK하이닉스 |당일 등락률| >= 4%
  2) 마지막 10분 : 코스피 종가 vs 15:19(동시호가 직전) |변화| >= 0.30%, 방향 = 두 종목 합산 방향
  3) 두 종목 몫  : 마지막 10분 지수 변화 중 두 종목(시총 비중 x 각자 마지막 10분 변화) 몫 >= 50%
  4) 시장 폭     : 지수 방향과 반대로 움직인 종목 수 >= 같은 방향 종목 수 x 0.7
  1~4 모두 해당 -> 종가 신뢰 "낮음" (종가 기준 신호는 다음 거래일 10:00에 재확인)
  1~3 해당, 4 확인 불가 -> "확인 필요"

다음 거래일 10:00 코스피가 마지막 10분 변화를 얼마나 되돌렸는지도 기록한다.
자료: 네이버증권 분봉(KRX 정규장), 시가총액 순위, 등락 종목 수, ETF 시가총액. 분봉은 약 5거래일만 제공되므로
매일 누적 저장한다. 참고 지표이며 매매 규칙이 아니다.
"""
from __future__ import annotations

import json
import math
import os
import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import urllib.request

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "close-trust.json"
KST = timezone(timedelta(hours=9))
NOW = datetime.now(KST)
if os.getenv("CT_NOW"):
    NOW = datetime.strptime(os.environ["CT_NOW"], "%Y%m%d%H%M").replace(tzinfo=KST)
OFFLINE = os.getenv("CT_OFFLINE_DIR")  # 테스트용: 미리 받아 둔 응답 폴더

RULE = {"big": 4.0, "last10": 0.30, "share": 0.50, "breadth": 0.70, "pre": "15:19", "next": "10:00"}
STOCKS = {"sec": ("005930", "삼성전자"), "hy": ("000660", "SK하이닉스")}
KEEP = 120
DEFAULT_W = {"sec": 0.235, "hy": 0.181}

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) stock-research-auto/1.0",
    "Accept": "application/json,text/plain,*/*",
    "Accept-Language": "ko-KR,ko;q=0.9",
    "Referer": "https://m.stock.naver.com/",
}


def offline_name(url: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "_", url)[:200] + ".bin"


def get(url: str, binary: bool = False):
    if OFFLINE:
        p = Path(OFFLINE) / offline_name(url)
        if not p.exists():
            raise RuntimeError("offline miss: " + url)
        b = p.read_bytes()
        return b if binary else b.decode("utf-8")
    last = None
    for i in range(3):
        try:
            req = urllib.request.Request(url, headers=HEADERS)
            with urllib.request.urlopen(req, timeout=20) as r:
                b = r.read()
            return b if binary else b.decode("utf-8")
        except Exception as e:  # noqa: BLE001
            last = type(e).__name__
        time.sleep(1.5 * (i + 1))
    raise RuntimeError(f"{url}: {last}")


def num(v):
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v) if math.isfinite(v) else None
    s = re.sub(r"[^0-9.\-]", "", str(v))
    try:
        return float(s) if s not in ("", "-", ".") else None
    except ValueError:
        return None


def r2(v, d=2):
    return None if v is None else round(v, d)


def sign(v):
    return 0 if not v else (1 if v > 0 else -1)


# ---------------------------------------------------------------- fetch
def kospi_days():
    start = (NOW - timedelta(days=24)).strftime("%Y%m%d")
    url = (f"https://api.stock.naver.com/chart/domestic/index/KOSPI/day?"
           f"startDateTime={start}0000&endDateTime={NOW:%Y%m%d}2359")
    rows = json.loads(get(url))
    out = []
    for r in rows:
        d, c = str(r.get("localDate", "")), num(r.get("closePrice"))
        if len(d) == 8 and c:
            out.append((d, c))
    out.sort()
    return out


_MIN = {}


def minutes(kind: str, code: str, d: str):
    key = (kind, code, d)
    if key in _MIN:
        return _MIN[key]
    url = (f"https://api.stock.naver.com/chart/domestic/{kind}/{code}/minute?"
           f"startDateTime={d}0900&endDateTime={d}1530")
    try:
        rows = json.loads(get(url))
    except Exception as e:  # noqa: BLE001
        print("minute fail", kind, code, d, e)
        rows = []
    out = []
    for r in rows or []:
        t = str(r.get("localDateTime", ""))
        p = num(r.get("currentPrice"))
        if not t.startswith(d) or p is None:
            continue
        out.append((t[8:12], p, num(r.get("accumulatedTradingVolume")) or 0.0))
    out.sort()
    _MIN[key] = out
    return out


def snap(bars):
    """정규장 분봉 -> 종가(15:30), 동시호가 직전(15:19까지 마지막), 10:00, 거래대금 근사."""
    if not bars:
        return None
    pre = at10 = None
    for t, p, _ in bars:
        if t < "1520":
            pre = p
        if t <= "1000":
            at10 = p
    close = bars[-1][1] if bars[-1][0] == "1530" else None
    value = sum(p * v for _, p, v in bars)
    tail = [(t, p) for t, p, _ in bars if t >= "1450"]
    return {"close": close, "pre": pre, "at10": at10, "value": value, "tail": tail}


def kospi_weights():
    """시총 순위 전 페이지 합산(보통주) -> 두 종목 코스피 내 비중."""
    total, caps, page, pages = 0.0, {}, 1, 40
    while page <= pages:
        j = json.loads(get(f"https://m.stock.naver.com/api/stocks/marketValue/KOSPI?page={page}&pageSize=100"))
        stocks = j.get("stocks") or []
        tc = num(j.get("totalCount"))
        if tc:
            pages = min(40, math.ceil(tc / 100))
        if not stocks:
            break
        for s in stocks:
            if s.get("stockEndType") != "stock":
                continue
            code = str(s.get("itemCode", ""))
            if not re.fullmatch(r"\d{5}0", code):  # 우선주·신형 코드 제외
                continue
            mv = num(s.get("marketValue"))  # 억원
            if mv:
                total += mv
                caps[code] = mv
        page += 1
    if total <= 0:
        raise RuntimeError("market value sum empty")
    w = {k: caps.get(code, 0.0) / total for k, (code, _) in STOCKS.items()}
    if not all(0.02 < v < 0.6 for v in w.values()):
        raise RuntimeError(f"weights out of range {w}")
    return {"sec": round(w["sec"], 4), "hy": round(w["hy"], 4),
            "total_jo": round(total / 1e4, 1), "asof": NOW.strftime("%Y-%m-%d"), "method": "naver_marketvalue"}


def breadth_today():
    j = json.loads(get("https://m.stock.naver.com/api/index/KOSPI/integration"))
    ud = j.get("upDownStockInfo") or {}
    biz = str((j.get("dealTrendInfo") or {}).get("bizdate") or "")
    up = (num(ud.get("riseCount")) or 0) + (num(ud.get("upperCount")) or 0)
    down = (num(ud.get("fallCount")) or 0) + (num(ud.get("lowerCount")) or 0)
    flat = num(ud.get("steadyCount")) or 0
    if up + down <= 0:
        return biz, None
    return biz, {"up": int(up), "down": int(down), "flat": int(flat)}


def etf_rebalance(r_by_key: dict):
    """단일종목 레버리지/인버스 ETF 리밸런싱 추정 (억원, +매수/−매도, 현물+선물 합계)."""
    b = get("https://finance.naver.com/api/sise/etfItemList.nhn?etfType=0&targetColumn=market_sum&sortOrder=desc",
            binary=True)
    txt = re.sub(r"[\x00-\x1f]", " ", b.decode("euc-kr", errors="replace"))
    items = json.loads(txt)["result"]["etfItemList"]
    out = {k: {"amount": 0.0, "aum": 0.0, "etfs": []} for k in STOCKS}
    for it in items:
        nm = str(it.get("itemname", ""))
        if "단일종목" not in nm:
            continue
        key = "sec" if "삼성전자" in nm else ("hy" if "하이닉스" in nm else None)
        if not key or r_by_key.get(key) is None:
            continue
        up = nm.upper()
        if "인버스" in nm:
            lev = -2.0 if "2X" in up else -1.0
        elif "레버리지" in nm or "2X" in up:
            lev = 2.0
        else:
            continue
        cap = num(it.get("marketSum"))  # 억원 (오늘 종가 기준)
        if not cap:
            continue
        r = r_by_key[key] / 100.0
        prev = cap / (1 + lev * r) if (1 + lev * r) > 0 else cap
        amt = lev * (lev - 1) * prev * r
        out[key]["amount"] += amt
        out[key]["aum"] += prev
        out[key]["etfs"].append({"code": str(it.get("itemcode")), "name": nm, "lev": lev,
                                 "aum": round(prev), "amount": round(amt, 1)})
    for k in out:
        out[k]["amount"] = round(out[k]["amount"], 1)
        out[k]["aum"] = round(out[k]["aum"])
        out[k]["etfs"].sort(key=lambda e: -abs(e["amount"]))
    return out


# ---------------------------------------------------------------- compute
def build_row(d, prev_d, k_prev_close, W):
    k = snap(minutes("index", "KOSPI", d))
    if not k or k["close"] is None or k["pre"] is None:
        return None
    row = {"date": f"{d[:4]}-{d[4:6]}-{d[6:]}"}
    kchg = (k["close"] / k_prev_close - 1) * 100
    k10 = (k["close"] / k["pre"] - 1) * 100
    row["kospi"] = {"prev": r2(k_prev_close), "pre": r2(k["pre"]), "close": r2(k["close"]),
                    "chg": r2(kchg, 3), "last10": r2(k10, 3)}
    st = {}
    for key, (code, name) in STOCKS.items():
        s = snap(minutes("item", code, d))
        sp = snap(minutes("item", code, prev_d)) if prev_d else None
        if not s or s["close"] is None or s["pre"] is None or not sp or sp["close"] is None:
            return None  # 전일 KRX 종가(분봉)가 없으면 계산하지 않음
        st[key] = {"code": code, "name": name, "prev": sp["close"], "pre": s["pre"], "close": s["close"],
                   "chg": r2((s["close"] / sp["close"] - 1) * 100, 3),
                   "last10": r2((s["close"] / s["pre"] - 1) * 100, 3),
                   "value_eok": round(s["value"] / 1e8)}
    row["sec"], row["hy"] = st["sec"], st["hy"]
    w = {"sec": W["sec"], "hy": W["hy"]}
    two_dir = sign(w["sec"] * st["sec"]["chg"] + w["hy"] * st["hy"]["chg"])
    contrib = w["sec"] * st["sec"]["last10"] + w["hy"] * st["hy"]["last10"]
    share = contrib / k10 if abs(k10) > 1e-9 else None
    row["contrib"] = r2(contrib, 3)
    row["share"] = r2(share, 3)
    big = max(abs(st["sec"]["chg"]), abs(st["hy"]["chg"])) >= RULE["big"]
    s2 = abs(k10) >= RULE["last10"] and sign(k10) == two_dir and two_dir != 0
    s3 = share is not None and sign(contrib) == sign(k10) and share >= RULE["share"]
    row["steps"] = {"big": big, "last10": s2, "share": s3, "breadth": None}
    # 장 마감 꼬리(14:50~15:30) 차트용
    ks = k["tail"]
    ss = dict(snap(minutes("item", "005930", d))["tail"])
    hs = dict(snap(minutes("item", "000660", d))["tail"])
    row["tail"] = [[t, p, ss.get(t), hs.get(t)] for t, p in ks]
    return row


def apply_breadth(row, b):
    row["breadth"] = b
    if not b:
        row["steps"]["breadth"] = None
        return
    k10 = row["kospi"]["last10"]
    direction = sign(k10) or sign(row["kospi"]["chg"])
    same, opp = (b["down"], b["up"]) if direction < 0 else (b["up"], b["down"])
    ratio = opp / same if same else None
    b["ratio"] = r2(ratio, 3)
    row["steps"]["breadth"] = bool(ratio is not None and ratio >= RULE["breadth"])


def judge(row):
    s = row["steps"]
    row["points"] = sum(1 for v in s.values() if v)
    if s["big"] and s["last10"] and s["share"]:
        row["verdict"] = "low" if s["breadth"] else ("check" if s["breadth"] is None else "normal")
    else:
        row["verdict"] = "normal"


def next_check(row, nd):
    """다음 거래일 10:00 코스피가 마지막 10분 변화를 얼마나 되돌렸나."""
    k = snap(minutes("index", "KOSPI", nd))
    if not k or k["at10"] is None:
        return None
    pre, close = row["kospi"]["pre"], row["kospi"]["close"]
    gap = pre - close
    frac = (k["at10"] - close) / gap if abs(gap) > 1e-9 else None
    if frac is None or abs(row["kospi"]["last10"]) < 0.10:
        label = "판단 생략(마감 10분 변화 작음)"
    elif frac >= 1:
        label = "완전 되돌림"
    elif frac >= 0.5:
        label = "절반 이상 되돌림"
    elif frac > 0:
        label = "일부 되돌림"
    else:
        label = "되돌림 없음(종가 방향 유지)"
    return {"date": f"{nd[:4]}-{nd[4:6]}-{nd[6:]}", "at10": r2(k["at10"]), "frac": r2(frac, 3), "label": label,
            "vs_close": r2((k["at10"] / close - 1) * 100, 3)}


def main():
    old = {}
    if OUT.exists():
        try:
            old = json.loads(OUT.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            old = {}
    old_rows = {r["date"]: r for r in old.get("rows") or [] if r.get("date")}

    try:
        W = kospi_weights()
    except Exception as e:  # noqa: BLE001
        print("weights fail:", e)
        W = old.get("weights") or dict(DEFAULT_W, total_jo=None, asof=None, method="default")
    print("weights", W)

    days = kospi_days()
    dates = [d for d, _ in days]
    closes = dict(days)
    today = NOW.strftime("%Y%m%d")
    after_close = NOW.strftime("%H%M") >= "1535"

    rows = dict(old_rows)
    for i, d in enumerate(dates[-7:]):
        gi = dates.index(d)
        if gi == 0:
            continue
        prev_d = dates[gi - 1]
        if d == today and not after_close:
            continue
        try:
            row = build_row(d, prev_d, closes[prev_d], W)
        except Exception as e:  # noqa: BLE001
            print("row fail", d, e)
            row = None
        if not row:
            continue
        o = old_rows.get(row["date"]) or {}
        row["breadth"] = o.get("breadth")
        row["rebal"] = o.get("rebal")
        row["next"] = o.get("next")
        apply_breadth(row, dict(row["breadth"]) if row.get("breadth") else None)
        rows[row["date"]] = row

    # 오늘 장 마감 후: 등락 종목 수·ETF 리밸런싱 추정
    td = f"{today[:4]}-{today[4:6]}-{today[6:]}"
    if td in rows and after_close:
        try:
            biz, b = breadth_today()
            if biz == today and b:
                apply_breadth(rows[td], b)
        except Exception as e:  # noqa: BLE001
            print("breadth fail", e)
        try:
            rb = etf_rebalance({"sec": rows[td]["sec"]["chg"], "hy": rows[td]["hy"]["chg"]})
            for k in rb:
                v = rows[td][k]["value_eok"]
                rb[k]["pct_of_value"] = r2(abs(rb[k]["amount"]) / v * 100, 2) if v else None
            rows[td]["rebal"] = rb
        except Exception as e:  # noqa: BLE001
            print("etf fail", e)

    # 다음 거래일 10:00 확인
    for r in rows.values():
        d = r["date"].replace("-", "")
        if d not in dates:
            continue
        gi = dates.index(d)
        if gi + 1 >= len(dates):
            continue
        nd = dates[gi + 1]
        if r.get("next") and r["next"].get("date", "").replace("-", "") == nd:
            continue
        if nd == today and NOW.strftime("%H%M") < "1001":
            continue
        try:
            nc = next_check(r, nd)
        except Exception as e:  # noqa: BLE001
            print("next fail", d, e)
            nc = None
        if nc:
            r["next"] = nc

    for r in rows.values():
        if "steps" in r:
            judge(r)
    ordered = sorted(rows.values(), key=lambda r: r["date"])[-KEEP:]
    for r in ordered[:-1]:
        r.pop("tail", None)  # 꼬리 분봉은 최신 행만 보관
    if not ordered:
        raise SystemExit("no rows")
    out = {
        "generated_at": NOW.isoformat(timespec="seconds"),
        "source": "네이버증권 분봉(KRX 정규장)·시가총액 순위·등락 종목 수·ETF 시가총액",
        "rule": RULE,
        "weights": W,
        "latest": ordered[-1],
        "rows": ordered,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    new_txt = json.dumps(out, ensure_ascii=False, separators=(",", ":"))
    if old and json.dumps({**old, "generated_at": ""}, ensure_ascii=False, separators=(",", ":")) == \
            json.dumps({**out, "generated_at": ""}, ensure_ascii=False, separators=(",", ":")):
        print("unchanged")
        return
    OUT.write_text(new_txt, encoding="utf-8")
    L = ordered[-1]
    print("latest", L["date"], L["verdict"], L["steps"], "rows", len(ordered))


if __name__ == "__main__":
    main()
