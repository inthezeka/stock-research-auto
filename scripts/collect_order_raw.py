#!/usr/bin/env python3
"""Collect order-backlog tables (수주상황) from DART periodic reports. No API key: public pages only.

  index  : list every 분기·반기·사업보고서 filed in the window -> work/index.json
  fetch  : read "매출 및 수주상황" of each stock and keep the tables that mention a backlog -> work/raw-<shard>.json
"""
from __future__ import annotations

import html
import json
import os
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
WORK = Path(os.environ.get("ORDER_WORK", ROOT / "work"))
KST = timezone(timedelta(hours=9))
DART = "https://dart.fss.or.kr"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
PAUSE = float(os.environ.get("ORDER_PAUSE", "1.0"))
BUDGET = float(os.environ.get("ORDER_BUDGET", "16000"))
DEADLINE = time.time() + BUDGET
FAILS = [0]
KEY = re.compile(r"수\s*주\s*(총\s*액|잔|금\s*액|일\s*자|현\s*황|상\s*황)|계\s*약\s*잔|도\s*급\s*(금\s*)?액|잔\s*고|기\s*납\s*품|기\s*초.{0,200}기\s*말")


class Blocked(RuntimeError):
    pass


def get(url, data=None, timeout=30):
    if FAILS[0] >= 4:
        raise Blocked("DART unreachable")
    time.sleep(PAUSE)
    h = {"User-Agent": UA, "Accept": "text/html,*/*", "Referer": DART + "/dsab007/main.do"}
    body = None
    if data is not None:
        body = urlencode(data).encode()
        h["Content-Type"] = "application/x-www-form-urlencoded"
    err = None
    for k in range(3):
        try:
            with urlopen(Request(url, data=body, headers=h), timeout=timeout) as r:
                s = r.read().decode("utf-8", "replace")
            FAILS[0] = 0
            return s
        except Exception as e:  # noqa: BLE001
            err = e
            time.sleep(8 * (k + 1))
    FAILS[0] += 1
    raise RuntimeError(str(err)[:120])


def text(s):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", s or ""))).strip()


def list_reports(start, end):
    out, page, last = [], 1, 1
    while page <= last:
        s = get(DART + "/dsab007/detailSearch.ax", [
            ("currentPage", page), ("maxResults", 100), ("maxLinks", 10), ("sort", "date"), ("series", "desc"),
            ("textCrpCik", ""), ("textCrpNm", ""), ("startDate", start), ("endDate", end),
            ("publicType", "A001"), ("publicType", "A002"), ("publicType", "A003"), ("reportName", "")])
        m = re.search(r"\[(\d+)/(\d+)\]", s)
        last = int(m.group(2)) if m else 1
        for tr in re.findall(r"<tr>(.*?)</tr>", s, flags=re.S):
            td = re.findall(r"<td[^>]*>(.*?)</td>", tr, flags=re.S)
            if len(td) < 5:
                continue
            mk = re.search(r"tagCom_(kospi|kosdaq)", td[1])
            co = re.search(r"openCorpInfoNew\('(\d+)'.*?>(.*?)</a>", td[1], flags=re.S)
            rp = re.search(r'rcpNo=(\d+)"[^>]*>(.*?)</a>', td[2], flags=re.S)
            if not (mk and co and rp):
                continue
            t = text(rp.group(2))
            pm = re.search(r"\((\d{4})\.(\d{2})\)", t)
            if pm and re.search(r"(분기|반기|사업)보고서", t) and "첨부" not in t:
                out.append([co.group(1), text(co.group(2)), pm.group(1) + pm.group(2), rp.group(1), t, mk.group(1)])
        page += 1
    return out


def norm(s):
    return re.sub(r"[\s().㈜]|주식회사", "", s or "").upper()


def run_index():
    WORK.mkdir(parents=True, exist_ok=True)
    today = datetime.now(KST)
    start = datetime.strptime(os.environ.get("ORDER_FROM", "20251015"), "%Y%m%d").replace(tzinfo=KST)
    rows = []
    while start <= today:
        end = min(start + timedelta(days=30), today)
        got = list_reports(start.strftime("%Y%m%d"), end.strftime("%Y%m%d"))
        print(start.date(), end.date(), len(got), flush=True)
        rows += got
        start = end + timedelta(days=1)
    names = {norm(x["name"]): x["code"] for x in json.load(open(ROOT / "stock-universe.json", encoding="utf-8"))["items"]}
    corp, seen = {}, {}
    for cid, name, *_ in rows:
        seen[cid] = name
    for cid, name in seen.items():
        if norm(name) in names:
            corp[cid] = names[norm(name)]
    miss = [c for c in seen if c not in corp]
    print("corps", len(seen), "matched by name", len(corp), "to look up", len(miss), flush=True)
    for cid in miss:
        try:
            m = re.search(r"종목코드\s*([0-9A-Z]{6})", text(get(DART + "/dsae001/selectPopup.ax?selectKey=" + cid)))
        except Blocked:
            break
        except Exception:  # noqa: BLE001
            continue
        if m:
            corp[cid] = m.group(1)
    idx = {}
    for cid, name, per, rcp, title, mk in rows:
        code = corp.get(cid)
        if not code:
            continue
        cur = idx.setdefault(code, {"name": name, "corp": cid, "r": {}})
        old = cur["r"].get(per)
        if not old or rcp > old[0]:
            cur["r"][per] = [rcp, title]
    (WORK / "index.json").write_text(json.dumps(idx, ensure_ascii=False), encoding="utf-8")
    print("codes", len(idx), flush=True)


NODE = re.compile(r"\['text'\]\s*=\s*\"([^\"]*)\";.*?\['rcpNo'\]\s*=\s*\"(\d+)\";\s*\S+\['dcmNo'\]\s*=\s*\"(\d+)\";"
                  r"\s*\S+\['eleId'\]\s*=\s*\"(\d+)\";\s*\S+\['offset'\]\s*=\s*\"(\d+)\";\s*\S+\['length'\]\s*=\s*\"(\d+)\";"
                  r".*?\['dtd'\]\s*=\s*\"([^\"]+)\"", flags=re.S)


def grid(tbl):
    out = []
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", tbl, flags=re.S | re.I):
        row = []
        for tag, body in re.findall(r"<t[dhue]([^>]*)>(.*?)</t[dhue]>", tr, flags=re.S | re.I):
            rs = re.search(r"rowspan\s*=\s*['\"]?(\d+)", tag, flags=re.I)
            cs = re.search(r"colspan\s*=\s*['\"]?(\d+)", tag, flags=re.I)
            row.append([text(body)[:160], int(rs.group(1)) if rs else 1, int(cs.group(1)) if cs else 1])
        if row:
            out.append(row)
    return out


def section(rcp):
    page = get(DART + "/dsaf001/main.do?rcpNo=" + rcp)
    nodes = NODE.findall(page)
    pick = [n for n in nodes if re.search(r"매출\s*및\s*수주", n[0])]
    if not pick:
        return {"node": None, "n": len(nodes)}
    tabs, tail, size = [], "", 0
    for t, r, d, e, o, ln, dtd in pick[:2]:
        b = get(f"{DART}/report/viewer.do?rcpNo={r}&dcmNo={d}&eleId={e}&offset={o}&length={ln}&dtd={dtd}", timeout=60)
        size += len(b)
        prev = 0
        for m in re.finditer(r"<table.*?</table>", b, flags=re.S | re.I):
            if KEY.search(text(m.group(0))):
                # "pre": words since the previous table; "back": the last words before this one (often a unit-only table)
                tabs.append({"pre": text(b[max(prev, m.start() - 6000):m.start()])[-500:],
                             "back": text(b[max(0, m.start() - 1500):m.start()])[-160:],
                             "rows": grid(m.group(0))[:500]})
            prev = m.end()
        full = text(b)
        i = [x.start() for x in re.finditer(r"수\s*주", full)]
        tail = full[max(0, i[-1] - 250):i[-1] + 250] if i else ""
    return {"node": pick[0][0], "size": size, "tabs": tabs, "tail": tail}


def run_fetch(shard, n):
    idx = json.load(open(WORK / "index.json", encoding="utf-8"))
    uni = json.load(open(ROOT / "data" / "fundamentals.json", encoding="utf-8"))["items"]
    codes = sorted(c for c in idx if c in uni)
    if os.environ.get("ORDER_ALL"):
        codes += sorted(c for c in idx if c not in uni)
    codes = codes[shard::n]
    out_p = WORK / f"raw-{shard}.json"
    raw = json.load(open(out_p, encoding="utf-8")) if out_p.exists() else {}
    done = 0
    try:
        for c, k in [(c, k) for k in range(5) for c in codes]:
            pers = sorted(idx[c]["r"], reverse=True)[:5]
            if k >= len(pers):
                continue
            have = raw.setdefault(c, {})
            if pers[k] in have:
                continue
            # two newest reports without any backlog table: the company does not disclose it
            if k >= 2 and not any((have.get(p) or {}).get("tabs") for p in pers[:2]):
                continue
            if time.time() > DEADLINE:
                print("budget reached")
                break
            try:
                s = section(idx[c]["r"][pers[k]][0])
            except Blocked:
                raise
            except Exception as e:  # noqa: BLE001
                print("fail", c, pers[k], str(e)[:80], flush=True)
                continue
            s["rcp"], s["title"] = idx[c]["r"][pers[k]]
            have[pers[k]] = s
            done += 1
            if done % 50 == 0:
                print(k, c, done, int(DEADLINE - time.time()), flush=True)
                out_p.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
    except Blocked:
        print("blocked: stop", flush=True)
        if done < 20:
            sys.exit("DART does not answer this runner: re-run the job")
    out_p.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
    print("stocks", len(raw), "fetched", done, flush=True)


if __name__ == "__main__":
    if sys.argv[1] == "index":
        run_index()
    elif sys.argv[1] == "fetch":
        a, b = sys.argv[2].split("/")
        run_fetch(int(a), int(b))
