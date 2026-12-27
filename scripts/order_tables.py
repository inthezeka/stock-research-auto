"""Read the closing order backlog (수주잔고) from the 수주상황 tables of a DART report."""
import re

UNIT = [  # longest first
    (r"십억\s*원", "KRW", 10.0), (r"억\s*원", "KRW", 1.0), (r"백\s*만\s*원", "KRW", 1e-2), (r"천\s*원", "KRW", 1e-5),
    (r"백만\s*(USD|US\s*\$|불|달러|미불|\$)|(USD|US\s*\$|\$)\s*(백만|million|M\b)|million\s*(USD|\$)|M\s*(USD|\$)", "USD", 1e6),
    (r"천\s*(USD|US\s*\$|U\$|불|달러|미불|\$)|(USD|US\s*\$|U\$|\$)\s*(천|K\b|1,?000|thousand)|K\s*(USD|\$)|1,?000\s*(USD|US\s*\$|\$|달러)", "USD", 1e3),
    (r"천\s*(JPY|엔|￥|¥)", "JPY", 1e3), (r"백만\s*(JPY|엔)", "JPY", 1e6), (r"천\s*(EUR|유로)", "EUR", 1e3), (r"천\s*(CNY|RMB|위안)", "CNY", 1e3),
    (r"USD|US\s*\$|달러", "USD", 1.0),
    (r"(?<![가-힣])원(?![가-힣])", "KRW", 1e-8),
]


def nz(s):
    return re.sub(r"\s+", "", s or "")


def num(s):
    t = nz(s).replace(",", "").replace("원", "")
    neg = bool(re.match(r"^[(△▲\-－−]", t)) and t not in ("-", "－", "−")
    t = re.sub(r"[()△▲－−]", "", t).lstrip("-")
    t = re.sub(r"^(USD|US\$|\$|￦|₩|JPY|EUR)", "", t)
    if not re.fullmatch(r"\d+(\.\d+)?", t):
        return None
    v = float(t)
    return -v if neg else v


def matrix(rows):
    """Expand rowspan / colspan."""
    out, hold = [], {}
    for r in rows:
        line, c, it = [], 0, iter(r)
        cell = next(it, None)
        while cell is not None or c in hold:
            if c in hold and hold[c][1] > 0:
                # an amount that covers several rows counts once
                line.append("" if num(hold[c][0]) is not None else hold[c][0])
                hold[c][1] -= 1
                if hold[c][1] == 0:
                    del hold[c]
                c += 1
                continue
            if cell is None:
                break
            t, rs, cs = cell
            for k in range(max(1, cs)):
                line.append(t)
                if rs > 1:
                    hold[c] = [t, rs - 1]
                c += 1
            cell = next(it, None)
        out.append(line)
    w = max((len(x) for x in out), default=0)
    return [x + [""] * (w - len(x)) for x in out]


def unit_of(*texts):
    for t in texts:
        found = None
        for m in re.finditer(r"단\s*위\s*[:：]?\s*([^)\]】]{1,60})", t or ""):
            for pat, cur, k in UNIT:
                if re.search(pat, m.group(1), flags=re.I):
                    found = (cur, k)
                    break
        if found:
            return found
    return None


CLOSE = re.compile(r"차기이월|수주잔|계약잔|기말|잔고|잔액|잔량|미이행|이월수주")
OPEN = re.compile(r"기초|전기말|전기이월|전년말|이월잔|이월수주")
TOTAL = re.compile(r"수주총액|수주금액|수주액|도급|계약금액|계약액|총계약|총액|증감|신규계약|신규수주")
DONE = re.compile(r"기납품|납품액|완성공사|기성|매출|인도|진행|수익인식")
QTY = re.compile(r"수량|물량|척수|대수|㎡|톤|\(EA\)|비율|진행률|율$")
DATEY = re.compile(r"^\D{0,3}(19|20)?\d{2}\s*[.\-/년]\s*\d{1,2}")
SUM = re.compile(r"^(합계|총계|계|총합계|합산|전체|total|합\s*계.*|.*(합계|총계))$", re.I)
SUB = re.compile(r"소계|부문계|중계")


def read_flow(m, tab):
    """Rows are 기초 / 신규 / 수익 / 기말 계약잔액 and the first number column is the current period."""
    row = lambda rx: next((r for r in m if any(re.search(rx, nz(c)) for c in r[:3]) and any(num(c) is not None or nz(c) in ("-", "－") for c in r[1:])), None)
    end = row(r"기말.*(잔액|잔고|잔량)|^기말$")
    if not end:
        return None
    first = lambda r: next((num(c) if num(c) is not None else 0.0 for c in r[1:] if num(c) is not None or nz(c) in ("-", "－")), None) if r else None
    b, o = first(end), first(row(r"기초.*(잔액|잔고|잔량)|^기초$"))
    if b is None:
        return None
    return {"b": b, "t": None, "d": None, "o": o, "src": "flow", "n": 1, "head": [], "labs": [],
            "unit": unit_of(" ".join(c for r in m[:2] for c in dict.fromkeys(r)), tab.get("back"), tab.get("pre")), "pre": (tab.get("pre") or "")[-90:]}


def read_table(tab):
    m = matrix(tab["rows"])
    if len(m) < 2:
        return None
    if any(re.search(r"^기초.*(잔액|잔고|잔량)", nz(c)) for r in m[1:4] for c in r[:3]):
        return read_flow(m, tab)
    w = len(m[0])
    h = 0
    for i, r in enumerate(m[:6]):
        vals = [num(c) for c in r[1:]]
        if any(v is not None for v in vals) and not any(CLOSE.search(nz(c)) for c in r):
            break
        # a data row that only has dashes also ends the header
        if i and not any(re.search(r"수주|납기|금액|수량|잔|품목|구분|도급|계약|기납|완성|단위|일자|기초|기말|신규", nz(c)) for c in r):
            break
        h = i + 1
    if not h or h >= len(m):
        return None
    head = ["|".join(dict.fromkeys(nz(m[i][c]) for i in range(h))) for c in range(w)]
    amt = lambda s: not QTY.search(s.split("|")[-1])
    close = [c for c in range(w) if CLOSE.search(head[c]) and not (OPEN.search(head[c]) and not re.search(r"기말|수주잔고$|수주잔액$", head[c])) and amt(head[c]) and not DONE.search(head[c])]
    if not close:
        return None
    pref = [c for c in close if re.search(r"금액|잔", head[c].split("|")[-1])] or close
    c0 = pref[-1]
    tot = next((c for c in range(w) if c != c0 and TOTAL.search(head[c]) and amt(head[c]) and not CLOSE.search(head[c])), None)
    don = next((c for c in range(w) if c != c0 and DONE.search(head[c]) and amt(head[c]) and not CLOSE.search(head[c])), None)
    opn = next((c for c in range(w) if c != c0 and OPEN.search(head[c]) and amt(head[c])), None)
    first = min(x for x in (c0, tot, don, opn) if x is not None)
    rows, sums = [], []
    for r in m[h:]:
        lab = next((nz(x) for x in r[:max(1, first)] if nz(x)), "")
        labs = [nz(x) for x in r[:max(1, first)] if nz(x)]
        v = num(r[c0])
        dash = nz(r[c0]) in ("-", "－", "−", "")
        rec = {"lab": "/".join(dict.fromkeys(labs))[:80], "b": v, "dash": dash, "t": num(r[tot]) if tot is not None else None,
               "d": num(r[don]) if don is not None else None, "o": num(r[opn]) if opn is not None else None}
        grand = any(re.match(r"^(합계|총계|총합계|합산|전체)$", x) for x in labs)
        if any(SUB.search(x) for x in labs) and not grand:
            continue
        if any(SUM.match(x) for x in labs):
            rec["g"] = grand
            sums.append(rec)
        elif v is not None or rec["t"] is not None:
            rows.append(rec)
    pick = None
    if sums:
        good = [s for s in sums if s["b"] is not None]
        good = [s for s in good if s["g"]] or good
        if good:
            pick = max(good, key=lambda s: s["b"])  # the grand total is the largest of the total rows
            rest = sum(s["b"] for s in good if s is not pick)
            if not pick["g"] and rest > pick["b"] * 1.02:  # only segment totals
                pick = {k: sum(s[k] or 0 for s in good) if any(s[k] is not None for s in good) else None for k in ("b", "t", "d", "o")}
    src = "sum_row" if pick else "added"
    if not pick:
        good = [r for r in rows if r["b"] is not None]
        if not good:
            return {"blank": True, "head": head}
        if len(good) > 1 and all(re.fullmatch(r"KRW|USD|EUR|JPY|CNY|RMB|INR|TWD|GBP|VND", r["lab"].split("/")[-1]) for r in good):
            return {"blank": True, "head": head}  # one row per currency under a single unit: not addable
        if len(good) > 1 and all(None not in (r["t"], r["d"]) for r in good) and all(
                abs(p["b"] + q["t"] - q["d"] - q["b"]) <= 1 for p, q in zip(good, good[1:])):
            good = [good[-1]]  # a running balance: the last row is the closing one
        if len(good) > 1 and good[0]["d"] and all(r["d"] == good[0]["d"] and "기준" in r["lab"] for r in good):
            good = [good[0]]  # the same contracts on a committed and an expected basis
        top = max(good, key=lambda r: r["b"])
        if len(good) > 2 and top["b"] and abs(sum(r["b"] for r in good) - 2 * top["b"]) <= top["b"] * .005:
            good = [top]  # a total row without a label
        pick = {k: (sum(r[k] or 0 for r in good) if any(r[k] is not None for r in good) else None) for k in ("b", "t", "d", "o")}
    if not re.search(r"일자|납기|계약일|기한|종료", " ".join(head)) and len({x for r in rows + sums for x in re.findall(r"^(20\d\d)년?(?=/|$)", r["lab"])}) > 1:
        return None  # a history by year, not the closing balance
    unit = unit_of(" ".join(c for r in m[:h] for c in dict.fromkeys(r)), tab.get("back"), tab.get("pre"))
    if not unit and sum(nz(r[c0]).startswith(("$", "US$")) for r in m[h:]) * 2 > len(m) - h:
        unit = ("USD", 1.0)  # amounts written as $1,234
    return {"b": pick["b"], "t": pick["t"], "d": pick["d"], "o": pick["o"], "src": src, "n": len(rows), "head": head,
            "labs": [r["lab"] for r in rows[:6]], "unit": unit, "pre": (tab.get("pre") or "")[-90:]}


LIST = re.compile(r"진행률\s*적용|진행률을?\s*적용|주요\s*수주\s*(계약|현황|상황)|5\s*%\s*이상|투입법")


def read_section(sec):
    out = []
    for t in sec.get("tabs") or []:
        x = read_table(t)
        if x and re.search(r"전체\s*계약\s*수주\s*잔고", " ".join(c[0] for r in t["rows"][:2] for c in r)) and x.get("b") is not None:
            return [{**x, "list": False}]  # the company states the balance of all contracts
        if x:
            x["list"] = bool(LIST.search(((t.get("pre") or "") + (t.get("back") or ""))[-330:]))
            x["prior"] = bool(re.search(r"(전기말|전년말|전년도말|직전사업연도말)[^)]{0,30}(\(|$)", (t.get("back") or "")[-70:]))
            out.append(x)
    return [x for x in out if not x["prior"]] or out


SAID = re.compile(r"수주\s*잔[고액][^\d]{0,30}([\d,.]+)\s*(조|억|백\s*만|천)?\s*원")


def said(sec):
    """The balance given in a sentence only: "수주잔고는 7,264억원입니다"."""
    m = SAID.search(sec.get("tail") or "")
    v = num(m.group(1).strip(".,")) if m else None
    if not v:
        return None
    k = {"조": 1e4, "억": 1.0, "백만": 1e-2, "천": 1e-5}.get(nz(m.group(2)), 1e-8)
    return {"b": round(v * k, 2), "cur": "KRW", "t": None, "d": None, "o": None, "n": 0}


def analyze(sec):
    """One report -> {b: closing backlog, cur, t: 수주총액, d: 기납품액, n: tables used} in 억원 or million foreign units, or {x: reason}."""
    T = read_section(sec)
    use = [x for x in T if x.get("b") is not None and x.get("unit")]
    if not use and said(sec):
        return said(sec)
    if not use:
        return {"x": "blank" if any(x.get("blank") or x.get("b") is not None for x in T) else "none"}
    full = [x for x in use if not x["list"]]
    part = not full  # only large or percentage-of-completion contracts are listed
    use = full or use
    curs = {x["unit"][0] for x in use}
    if len(curs) > 1:
        return {"x": "mix"}
    cur = curs.pop()
    k0 = 1.0 if cur == "KRW" else 1e-6
    L = []
    for x in use:
        k = x["unit"][1] * k0
        y = {f: None if x[f] is None else round(x[f] * k, 4) for f in ("b", "t", "d", "o")}
        if any(abs(y["b"] - z["b"]) <= abs(y["b"]) * 1e-4 and (y["b"] or y["t"] == z["t"]) for z in L):
            continue  # the same table shown twice
        L.append(y)
    big = max(L, key=lambda y: y["b"])
    rest = sum(y["b"] for y in L) - big["b"]
    if len(L) > 1 and rest and abs(big["b"] - rest) <= big["b"] * .1:
        L = [big]  # summary and detail of the same contracts
    s = lambda f: round(sum(y[f] or 0 for y in L), 2) if any(y[f] is not None for y in L) else None
    return {"b": s("b"), "cur": cur, "t": s("t"), "d": s("d"), "o": s("o"), "n": len(L), **({"l": 1} if part else {})}
