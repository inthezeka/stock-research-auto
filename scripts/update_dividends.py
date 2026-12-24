#!/usr/bin/env python3
"""Cash dividends per share for every listed KRX stock (Deep Dive dividend row, display only).

Main source: Yahoo Finance chart events. Each dividend carries its ex-date, so it can be placed in the
  calendar quarter in which it went ex. Amounts are adjusted for later splits / bonus issues.
Gap filler: Naver Stock finance/quarter "주당배당금". It has only the fiscal quarter, no ex-date, and it
  wrongly shrinks dividends decided after a bonus issue, so it is used only when Yahoo has no
  dividend near that quarter.

Not used by the Fundamental score.

Output: data/dividends.json {meta, items:{code:{t:"YYYY-MM-DD" checked, d:[[date, won, flag], ...]}}}
  flag 0 = as announced · 1 = adjusted for a later capital change · 2 = Naver only (date is "YYYY-MM" fiscal quarter)
  d == [] means the code was checked and no dividend was found in the last two years.
A failed code keeps its previous entry. Codes older than DIV_REFRESH_DAYS are refreshed, oldest first.
Offline: DIV_FIXTURE=<file.json> with {code:{"yahoo":{...},"naver":{...}}}.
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

ROOT = Path(__file__).resolve().parents[1]
UNIVERSE_PATH = ROOT / "stock-universe.json"
OUT_PATH = ROOT / "data" / "dividends.json"
KST = timezone(timedelta(hours=9))
FIXTURE = os.environ.get("DIV_FIXTURE")
TIME_BUDGET = float(os.environ.get("DIV_TIME_BUDGET", "240"))
REFRESH_DAYS = float(os.environ.get("DIV_REFRESH_DAYS", "5"))
MAX_PER_RUN = int(os.environ.get("DIV_MAX_PER_RUN", "600"))  # Yahoo blocks bursts of a few thousand calls
WORKERS = int(os.environ.get("DIV_WORKERS", "4"))
UA = {"User-Agent": "Mozilla/5.0 (compatible; StockResearch/1.0)"}
YAHOO = "https://query1.finance.yahoo.com/v8/finance/chart/{}.{}?range=2y&interval=1mo&events=div%2Csplit"
NAVER = "https://m.stock.naver.com/api/stock/{}/finance/quarter"


class Throttled(RuntimeError):
    """HTTP 429: stop this run and leave the remaining codes for the next one."""


def load_json(p, default=None):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except Exception:
        return default


def num(v):
    s = str(v if v is not None else "").replace(",", "").strip()
    try:
        return float(s)
    except ValueError:
        return None


def get_json(url):
    """Parsed JSON, or None on 404 (unknown symbol). Anything else raises."""
    import requests
    last = None
    for attempt in range(3):
        try:
            r = requests.get(url, headers=UA, timeout=12)
            if r.status_code == 404:
                return None
            if r.status_code == 429:
                raise Throttled(url)
            r.raise_for_status()
            return r.json()
        except Throttled:
            raise
        except Exception as exc:  # network hiccups are expected
            last = exc
            time.sleep(1.0 * (attempt + 1))
    raise RuntimeError(str(last)[:120])


def fetch(code, market):
    first, second = ("KQ", "KS") if market == "KOSDAQ" else ("KS", "KQ")
    yahoo = get_json(YAHOO.format(code, first)) or get_json(YAHOO.format(code, second))
    return yahoo, get_json(NAVER.format(code))


def parse_yahoo(j):
    """-> (dividends [(date, won)], split dates) or None when Yahoo does not know the symbol."""
    res = ((j or {}).get("chart") or {}).get("result") or []
    if not res:
        return None
    ev = res[0].get("events") or {}

    def day(x):
        return datetime.fromtimestamp(x["date"], KST).date().isoformat()

    div = sorted((day(x), float(x["amount"])) for x in (ev.get("dividends") or {}).values() if num(x.get("amount")))
    return div, sorted(day(x) for x in (ev.get("splits") or {}).values())


def parse_naver(j):
    """-> [(YYYYMM, won)] for reported quarters that paid a dividend."""
    info = (j or {}).get("financeInfo") or {}
    actual = [str(t.get("key")) for t in info.get("trTitleList") or [] if str(t.get("isConsensus")).upper() != "Y"]
    for r in info.get("rowList") or []:
        if str(r.get("title") or "").replace(" ", "") == "주당배당금":
            cells = r.get("columns") or {}
            vals = ((k, num((cells.get(k) or {}).get("value"))) for k in sorted(actual))
            return [(k, v) for k, v in vals if v and v > 0]
    return []


def month_index(s):
    y, m = re.match(r"(\d{4})-?(\d{2})", s).groups()
    return int(y) * 12 + int(m)


def pair_in_order(div, naver):
    """Match Naver quarters to Yahoo ex-dates by amount, keeping both in time order.

    Most matches win; on a tie, ex-dates closest to their own quarter win. -> {naver index: div index}
    A dividend goes ex between the start of its quarter and about five months after the quarter ends."""
    best = {(i, 0): (0, 0, ()) for i in range(len(naver) + 1)}
    best.update({(0, j): (0, 0, ()) for j in range(len(div) + 1)})
    for i, (key, won) in enumerate(naver, 1):
        for j, (day, amount) in enumerate(div, 1):
            top = max(best[i - 1, j], best[i, j - 1], key=lambda x: x[:2])
            gap = month_index(day) - month_index(key)
            if abs(amount - won) < 1 and -2 <= gap <= 5:
                n, cost, pairs = best[i - 1, j - 1]
                top = max(top, (n + 1, cost - max(0, gap), pairs + ((i - 1, j - 1),)), key=lambda x: x[:2])
            best[i, j] = top
    return dict(best[len(naver), len(div)][2])


def merge(yahoo, naver):
    div, splits = yahoo if yahoo else ([], [])
    out = []
    for d, a in div:
        adjusted = any(s > d for s in splits) or abs(a - round(a)) > 0.01
        out.append([d, round(a, 2) if adjusted else round(a), 1 if adjusted else 0])
    pairs = pair_in_order(div, naver)
    used = set(pairs.values())
    for k, (key, won) in enumerate(naver):
        if k in pairs:
            continue
        near = [i for i, x in enumerate(div) if -2 <= month_index(x[0]) - month_index(key) <= 5]
        other = next((i for i in near if i not in used), None)
        if other is not None:  # same dividend, different amount: Yahoo is right (see module note)
            used.add(other)
            continue
        # The same amount next to a known one is Naver repeating a single dividend, except for quarterly payers.
        if len(naver) >= 4 or not any(abs(div[i][1] - won) < 1 for i in near):
            out.append([f"{key[:4]}-{key[4:6]}", round(won, 2) if won % 1 else int(won), 2])
    return sorted(out, key=lambda x: x[0])


def main():
    universe = load_json(UNIVERSE_PATH, {}) or {}
    markets = {str(x.get("code") or "").zfill(6): str(x.get("market") or "") for x in universe.get("items") or []}
    if len(markets) < 1000:
        print("Universe unavailable; keeping dividends.json")
        return 0
    prev = load_json(OUT_PATH, {}) or {}
    items = {c: v for c, v in (prev.get("items") or {}).items() if c in markets}
    now = datetime.now(KST)
    today = now.date()

    def age(c):
        try:
            return (today - datetime.strptime(items[c]["t"], "%Y-%m-%d").date()).days
        except Exception:
            return 10 ** 6

    due = sorted((c for c in markets if FIXTURE or age(c) >= REFRESH_DAYS), key=lambda c: (-age(c), c))
    if not FIXTURE:
        due = due[:MAX_PER_RUN]
    fixture = load_json(FIXTURE, {}) if FIXTURE else {}
    deadline = time.time() + TIME_BUDGET
    ok, failed, deferred = 0, [], 0
    blocked = []

    def work(code):
        if blocked or time.time() > deadline:
            return code, None, "budget"
        try:
            if FIXTURE:
                if code not in fixture:
                    return code, None, "no fixture"
                yahoo, naver = fixture[code].get("yahoo"), fixture[code].get("naver")
            else:
                yahoo, naver = fetch(code, markets[code])
            y, n = parse_yahoo(yahoo), parse_naver(naver)
            if y is None and not (naver or {}).get("financeInfo"):
                return code, None, "no data"
            return code, merge(y, n), None
        except Throttled:
            blocked.append(code)
            return code, None, "budget"
        except Exception as exc:
            return code, None, str(exc)[:120]

    with ThreadPoolExecutor(max_workers=WORKERS) as ex:
        for code, rows, err in ex.map(work, due):
            if err == "budget":
                deferred += 1
            elif rows is None:
                failed.append(code)
            else:
                items[code] = {"t": today.isoformat(), "d": rows}
                ok += 1
    out = {
        "meta": {
            "generated_at": now.isoformat(timespec="seconds"),
            "source": "Yahoo Finance 배당락 기록 · 없는 건은 Naver Stock 분기 주당배당금",
            "unit": "원/주", "universe": len(markets), "cached": len(items),
            "refreshed": ok, "failed": failed[:50], "deferred": deferred, "throttled": bool(blocked),
        },
        "items": dict(sorted(items.items())),
    }
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(json.dumps(out["meta"], ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
