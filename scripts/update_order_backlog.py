#!/usr/bin/env python3
"""BB Ratio (수주액 / 매출액) of KR stocks for DEEP DIVE. Display only: not part of any score, rank or signal.

Korean reports state the closing order backlog, not the orders of the quarter, so
    orders of a quarter = sales + closing backlog - opening backlog
    BB Ratio            = orders / sales, for each quarter and for the last four quarters together
A backlog in a foreign currency is converted at one rate per quarter (its end), so the rate move is not counted as an order.

Sources: DART periodic reports "매출 및 수주상황" (public pages, no key), Naver quarterly sales, ECB rates (frankfurter.dev),
Murata flash reports (orders and revenue of capacitors, shown as a reference for MLCC makers that do not state a backlog).

Daily run: reads only reports filed since the last run. State: data/order-backlog-src.json. Page file: data/order-backlog.json.
A full re-read is done with collect_order_raw.py (index, fetch) followed by: update_order_backlog.py seed <raw.json> <index.json>
"""
from __future__ import annotations

import io
import json
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.request import Request, urlopen

sys.path.insert(0, str(Path(__file__).resolve().parent))
import collect_order_raw as dart  # noqa: E402
from order_tables import analyze  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
SRC, OUT = ROOT / "data" / "order-backlog-src.json", ROOT / "data" / "order-backlog.json"
KST = timezone(timedelta(hours=9))
KEEP = 6  # reports kept per stock
WHY = {
    "none": "정기보고서에 수주잔고 금액을 적지 않는 회사입니다",
    "blank": "보고서의 수주상황 표에 합산할 수 있는 금액이 없습니다",
    "mix": "수주잔고 표에 여러 통화가 섞여 있어 합산하지 않았습니다",
    "thin": "수주잔고가 매출 열흘치도 안 돼 주문 흐름을 볼 수 없습니다",
    "scope": "수주잔고 표와 연결 매출의 범위가 달라 비교할 수 없습니다",
    "jump": "보고서마다 수주잔고를 적는 기준이 달라 비교할 수 없습니다",
    "stale": "보고서의 수주총액이 갱신되지 않아 새 주문을 알 수 없습니다",
    "few": "비교할 수 있는 분기 보고서가 아직 부족합니다",
    "rev": "분기 매출을 확인하지 못했습니다",
}
MLCC = ["009150", "001820", "052710"]  # 삼성전기, 삼화콘덴서, 아모텍
MURATA = [["202506", 223995, 217330], ["202509", 241807, 237572], ["202512", 268055, 239114],
          ["202603", 329712, 242402], ["202606", 415505, 282508], ["202609", 447918, 323075]]  # capacitors, orders / revenue, million yen


def prev_q(p):
    y, m = int(p[:4]), int(p[4:])
    return f"{y - 1}12" if m == 3 else f"{y}{m - 3:02d}"


def judge(a, rev, fx):
    """a {period: analyze()}, rev {period: 억원}, fx {period: {cur: KRW}} -> item for the page, or {x: reason}."""
    if not a:
        return {"x": "none"}
    last = max(a)
    if "x" in a[last]:
        return {"x": a[last]["x"]}
    cur = a[last]["cur"]
    rate = lambda p: 1.0 if cur == "KRW" else (fx.get(p) or {}).get(cur, 0) / 100
    chain, p = [last], last  # reports in a row, newest first
    while len(chain) < 5:
        p = prev_q(p)
        y = a.get(p)
        if not y or "x" in y or y["cur"] != cur or not (rev.get(chain[-1]) or 0) > 0 or not rate(chain[-1]):
            break
        chain.append(p)
    n = len(chain) - 1
    if n < 2:
        return {"x": "rev" if not rev.get(last) else "few"}
    k = rate(last)
    qs = chain[:n][::-1]
    total = sum(rev[q] for q in qs)
    b = {q: a[q]["b"] for q in chain}
    year = total * 4 / n
    months = b[last] * k / year * 12
    for q in qs:
        hi, lo = max(b[q], b[prev_q(q)]), min(b[q], b[prev_q(q)])
        if hi > 3 * max(lo, 0) and (hi - lo) * k > year * .5:
            u, v = a[prev_q(q)], a[q]
            real = (b[q] == hi <= 5 * lo and q[4:] != "03" and None not in (u.get("d"), v.get("d")) and (u.get("t") or 0) <= (v.get("t") or 0)
                    and 0 <= (abs(v["d"]) - abs(u["d"])) * k <= 1.35 * rev[q])  # contract totals and deliveries moved on as usual
            if not real:
                return {"x": "jump"}  # the basis of the table changed between two reports
    if months < .3:
        return {"x": "thin"}
    tot = [a[q].get("t") for q in chain[:3]]
    if len(tot) == 3 and tot[0] and a[last].get("d") and all(t is not None and abs(t - tot[0]) <= tot[0] * 1e-4 for t in tot):
        return {"x": "stale"}  # contract totals never change although deliveries go on
    # deliveries in the table against reported sales, inside one fiscal year
    m = [q for q in qs if q[4:] != "03" and all(a[z].get("d") is not None for z in (q, prev_q(q)))]
    m = [q for q in m if q[:4] == last[:4]] or m
    flow = sum(abs(a[q]["d"]) - abs(a[prev_q(q)]["d"]) for q in m) * k / sum(rev[q] for q in m) if m else None
    if (flow is not None and flow > 1.35) or months > 110:
        return {"x": "scope"}  # the table covers companies whose sales are not consolidated
    it = {"v": round(1 + sum((b[q] - b[prev_q(q)]) * rate(q) for q in qs) / total, 2),
          "q": [[q, round(1 + (b[q] - b[prev_q(q)]) * rate(q) / rev[q], 2)] for q in qs],
          "b": round(b[last] * k), "m": round(months, 1), "p": last}
    if cur != "KRW":
        it["c"] = cur
    elif all((fx.get(z) or {}).get("USD") for z in chain):
        move = lambda q: b[prev_q(q)] * (fx[q]["USD"] / fx[prev_q(q)]["USD"] - 1)
        e, e1 = sum(move(q) for q in qs) / total, move(last) / rev[last]
        if abs(e) >= .15 or abs(e1) >= .3:
            it["f"] = [round(e, 2), round(e1, 2)]  # translation effect if every contract were in dollars
    if any(a[q].get("l") for q in chain) and not (flow is not None and .8 <= flow <= 1.25):
        it["l"] = 1  # only large or percentage-of-completion contracts are listed
    elif flow is not None and 0 <= flow < .5:
        it["s"] = round(flow, 2)  # part of sales the table covers
    return it


def http(url, timeout=30, binary=False):
    err = None
    for k in range(3):
        try:
            with urlopen(Request(url, headers={"User-Agent": dart.UA, "Accept": "*/*"}), timeout=timeout) as r:
                s = r.read()
            return s if binary else s.decode("utf-8", "replace")
        except Exception as e:  # noqa: BLE001
            err = e
            time.sleep(2 * (k + 1))
    raise RuntimeError(str(err)[:120])


def sales(code):
    d = json.loads(http(f"https://m.stock.naver.com/api/stock/{code}/finance/quarter"))["financeInfo"]
    real = [t["key"] for t in d["trTitleList"] if t["isConsensus"] == "N"]
    row = next(r for r in d["rowList"] if r["title"] == "매출액")["columns"]
    out = {}
    for p in real:
        v = str((row.get(p) or {}).get("value", "")).replace(",", "")
        if re.fullmatch(r"-?\d+(\.\d+)?", v):
            out[p] = float(v) if "." in v else int(v)
    return out


def refresh_sales(src):
    codes = [c for c, r in src["r"].items() if r and "x" not in r[max(r)][1]]

    def one(c):
        try:
            return c, sales(c)
        except Exception:  # noqa: BLE001
            return c, {}
    with ThreadPoolExecutor(6) as ex:
        got = [x for x in ex.map(one, codes) if x[1]]
    for c, v in got:
        old = {**src["rev"].get(c, {}), **v}
        src["rev"][c] = {p: old[p] for p in sorted(old)[-8:]}
    print("sales", len(got), "/", len(codes), flush=True)


def refresh_fx(src):
    need = {p for r in src["r"].values() for p in r} - set(src["fx"])
    for p in sorted(need):
        y, m = int(p[:4]), int(p[4:])
        end = (datetime(y + m // 12, m % 12 + 1, 1) - timedelta(days=1)).strftime("%Y-%m-%d")
        try:
            r = json.loads(http(f"https://api.frankfurter.dev/v1/{end}?base=KRW&symbols=USD,JPY,EUR,CNY"))["rates"]
            src["fx"][p] = {c: round(1 / v, 4) for c, v in r.items() if v}
        except Exception as e:  # noqa: BLE001
            print("fx", p, str(e)[:80], flush=True)


def murata_pdf(data):
    """-> (period, orders, revenue, months covered) of capacitors in a Murata flash report, million yen."""
    from pypdf import PdfReader
    mon = {"March": "03", "June": "06", "September": "09", "December": "12"}
    got = {}
    for page in PdfReader(io.BytesIO(data)).pages:
        t = page.extract_text() or ""
        kind = "o" if "Orders and Backlogs by Operating Segment" in t else "r" if "Revenue by Operating Segment" in t else None
        if not kind:
            continue
        for span, head in ((3, r"Three months ended"), (12, r"Year ended")):
            m = re.search(head + r"\s+\w+ \d+, \d{4}\s+" + head + r"\s+(\w+) \d+, (\d{4}).*?Capacitors\s+[\d,]+\s+[\d.]+\s+([\d,]+)", t, flags=re.S)
            if m and (kind, span) not in got:
                got[kind, span] = (m.group(2) + mon[m.group(1)], int(m.group(3).replace(",", "")))
    for span in (3, 12):
        o, r = got.get(("o", span)), got.get(("r", span))
        if o and r and o[0] == r[0]:
            return o[0], o[1], r[1], span
    return None


def add_murata(rows, x):
    if not x or any(r[0] == x[0] for r in rows):
        return
    p, o, r, span = x
    if span == 12:  # the annual report has no fourth quarter: take the first three away
        q, parts = p, []
        for _ in range(3):
            q = prev_q(q)
            parts.append(next((z for z in rows if z[0] == q), None))
        if None in parts:
            return
        o, r = o - sum(z[1] for z in parts), r - sum(z[2] for z in parts)
    if r > 0 and .2 < o / r < 4:
        rows.append([p, o, r])
        rows.sort()


def refresh_murata(src):
    rows = src.setdefault("murata", [list(r) for r in MURATA])
    due = (datetime.now(KST) - timedelta(days=112)).strftime("%Y%m")  # results come out about a month after the quarter
    if rows[-1][0] > due:
        return
    try:
        page = http("https://corporate.murata.com/en-global/ir/library/results")
        links = []
        for u in dict.fromkeys(re.findall(r'href="([^"]*\d\dq\d-e-fls[^"]*)"', page)):
            y, q = map(int, re.search(r"(\d\d)q(\d)-e-fls", u).groups())
            p = f"20{y + 1}03" if q == 4 else f"20{y}{q * 3 + 3:02d}"
            if p > rows[-1][0]:
                links.append((p, u.replace("&amp;", "&")))
        for p, u in sorted(links):
            add_murata(rows, murata_pdf(http(u if u.startswith("http") else "https://corporate.murata.com" + u, 60, True)))
        print("murata", rows[-1], flush=True)
    except Exception as e:  # noqa: BLE001
        print("murata", str(e)[:120], flush=True)


def new_reports(src, names):
    """Reports filed since the last run -> src["todo"]."""
    today = datetime.now(KST)
    start = max(datetime.strptime(src["checked"], "%Y-%m-%d").replace(tzinfo=KST) - timedelta(days=3), today - timedelta(days=60))
    todo = {(c, p): r for c, p, r in src.get("todo", [])}
    for cid, name, per, rcp, title, _ in dart.list_reports(start.strftime("%Y%m%d"), today.strftime("%Y%m%d")):
        code = src["corp"].get(cid) or names.get(dart.norm(name))
        if not code:
            m = re.search(r"종목코드\s*([0-9A-Z]{6})", dart.text(dart.get(dart.DART + "/dsae001/selectPopup.ax?selectKey=" + cid)))
            code = m.group(1) if m else ""
        src["corp"][cid] = code
        have = src["r"].get(code, {})
        if code and rcp > have.get(per, [""])[0] and rcp > todo.get((code, per), "") and (not have or per >= min(have)):
            todo[code, per] = rcp
    src["todo"] = [[c, p, r] for (c, p), r in sorted(todo.items(), key=lambda x: x[1])]
    src["checked"] = today.strftime("%Y-%m-%d")


def read_reports(src):
    left, blocked = [], False
    for c, p, rcp in src.get("todo", []):
        if blocked or time.time() > dart.DEADLINE:
            left.append([c, p, rcp])
            continue
        try:
            src["r"].setdefault(c, {})[p] = [rcp, analyze(dart.section(rcp))]
            src["r"][c] = {q: src["r"][c][q] for q in sorted(src["r"][c])[-KEEP:]}
        except dart.Blocked:
            blocked = True
            left.append([c, p, rcp])
        except Exception as e:  # noqa: BLE001
            print("fail", c, p, str(e)[:80], flush=True)
            left.append([c, p, rcp])
    print("reports read", len(src.get("todo", [])) - len(left), "left", len(left), flush=True)
    src["todo"] = left


def publish(src):
    uni = {x["code"] for x in json.loads((ROOT / "stock-universe.json").read_text(encoding="utf-8"))["items"]}
    items = {}
    for c in sorted(src["r"]):
        if c not in uni:
            continue
        r = src["r"][c]
        it = judge({p: v[1] for p, v in r.items()}, src["rev"].get(c, {}), src["fx"])
        if "x" not in it:
            it["r"] = r[it["p"]][0]
        items[c] = it
    good = sum("v" in x for x in items.values())
    old = json.loads(OUT.read_text(encoding="utf-8")) if OUT.exists() else None
    if old and good < .8 * sum("v" in x for x in old["items"].values()):
        sys.exit(f"only {good} ratios: keep the published file")
    rows = src.get("murata") or MURATA
    out = {"meta": {"asof": src["checked"], "n": good,
                    "def": "수주액 = 매출액 + 기말 수주잔고 - 기초 수주잔고, BB Ratio = 수주액 / 매출액 (최근 4분기 합계와 분기별). 참고 표시용이며 점수·신호에 쓰지 않음",
                    "source": "DART 정기보고서 수주상황, 네이버증권 분기 매출, ECB 환율, Murata Flash Report", "why": WHY},
           "peers": [{"name": "무라타 콘덴서", "codes": MLCC, "p": rows[-1][0], "q": [[p, round(o / r, 2)] for p, o, r in rows[-4:]]}],
           "items": items}
    if old and {**old, "meta": 0} == {**out, "meta": 0}:
        out["meta"]["asof"] = old["meta"]["asof"]  # nothing new: no commit just for the date
    dump = lambda d: json.dumps(d, ensure_ascii=False, separators=(",", ":"))
    OUT.write_text(dump(out), encoding="utf-8")
    SRC.write_text(dump(src), encoding="utf-8")
    print("items", len(items), "ratios", good, "bytes", OUT.stat().st_size, SRC.stat().st_size, flush=True)


def seed(raw_p, idx_p):
    raw, idx = (json.loads(Path(p).read_text(encoding="utf-8")) for p in (raw_p, idx_p))
    src = json.loads(SRC.read_text(encoding="utf-8")) if SRC.exists() else {"rev": {}, "fx": {}}
    src["corp"] = {v["corp"]: c for c, v in idx.items()}
    src["r"] = {c: {p: [s["rcp"], analyze(s)] for p, s in sorted(r.items())[-KEEP:]} for c, r in raw.items() if r}
    src["checked"], src["todo"] = datetime.now(KST).strftime("%Y-%m-%d"), []
    return src


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "seed":
        src = seed(*sys.argv[2:4])
    else:
        src = json.loads(SRC.read_text(encoding="utf-8"))
        if sys.argv[1:] == ["retry"] and not src.get("todo") and src["checked"] == datetime.now(KST).strftime("%Y-%m-%d"):
            print("nothing left to read")
            return
        names = {dart.norm(x["name"]): x["code"] for x in json.loads((ROOT / "stock-universe.json").read_text(encoding="utf-8"))["items"]}
        try:
            new_reports(src, names)
            read_reports(src)
        except (dart.Blocked, RuntimeError) as e:
            print("DART:", str(e)[:120], "- the next run starts from", src["checked"], flush=True)
    refresh_sales(src)
    refresh_fx(src)
    refresh_murata(src)
    publish(src)


if __name__ == "__main__":
    main()
