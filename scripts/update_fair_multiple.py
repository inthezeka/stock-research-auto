#!/usr/bin/env python3
"""Company fair-multiple model (research view; not used in Fundamental scores).

ln(Forward PER) and ln(PBR) = sector effect + growth + profitability + leverage + size.
Ridge regression on the current KRX cross-section, sector effects shrunk to
the market mean, penalty chosen by 5-fold cross-validation. Pure Python so the
workflow needs no extra dependency.

Inputs : data/fundamentals.json, data/fin-summary.json
Output : data/fair-multiple.json
"""
from __future__ import annotations

import json
import math
import random
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FUND = ROOT / "data" / "fundamentals.json"
FIN = ROOT / "data" / "fin-summary.json"
OUT = ROOT / "data" / "fair-multiple.json"
KST = timezone(timedelta(hours=9))

MODEL_VERSION = "fair-multiple-v1-20261213"
Z_CAP = 2.5          # no extrapolation beyond 2.5 standard deviations
GAP_FLAG = 60.0      # |price / fair - 1| beyond this is shown as low confidence
DISAGREE_FLAG = 2.0  # PER- and PBR-based fair prices differing by more than 2x
TARGETS = {
    # key: (label, metric, fit range, log clip, value-per-share metric)
    "fper": ("Forward PER", "fper", (2.0, 150.0), (4.0, 80.0), "fwd_eps"),
    "pbr": ("PBR", "pbr", (0.05, 30.0), (0.2, 15.0), "bps"),
}
# Research check run on 2026-12-13 (scripts/update_fair_multiple.py, PBR model,
# year-end Y fit -> Y+1). Quintile = out-of-fold gap, Q1 most below fair value.
BACKTEST = {
    "note": "연말 PBR 모델의 다음 해 성과(현재 582개 종목 기준, 생존편향·연간실적 공시 시차 존재)",
    "years": [
        {"year": 2022, "oot_r2": 0.471, "q1_median": 12.6, "q5_median": 11.3},
        {"year": 2023, "oot_r2": 0.458, "q1_median": -11.6, "q5_median": -26.5},
        {"year": 2024, "oot_r2": 0.461, "q1_median": 25.8, "q5_median": 26.3},
        {"year": 2025, "oot_r2": None, "q1_median": -6.7, "q5_median": -17.6},
    ],
}
NUMERIC = [
    ("sales_growth", "매출 성장률"),
    ("op_growth", "영업이익 증가율"),
    ("opm", "영업이익률"),
    ("roe", "ROE"),
    ("debt", "부채비율"),
    ("size", "시가총액 규모"),
    ("consensus", "컨센서스 보유"),
    ("loss", "적자 기업"),
]


def num(v):
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def clip(x, lo, hi):
    return max(lo, min(hi, x))


def growth(new, old):
    """Growth in % with a sign-safe denominator (turnarounds capped)."""
    new, old = num(new), num(old)
    if new is None or old is None or old == 0:
        return None
    return (new - old) / abs(old) * 100.0


def raw_features(metrics, rows, idx_now, sector, marketcap, use_consensus=True):
    """Return raw (untransformed) driver values; None when unknown."""
    def at(key, i):
        arr = (rows or {}).get(key) or []
        return num(arr[i]) if 0 <= i < len(arr) else None

    m = metrics or {}
    has_cons = bool(use_consensus and m.get("has_consensus") and num(m.get("sales_growth_fwd")) is not None)
    sg = num(m.get("sales_growth_fwd")) if has_cons else None
    og = num(m.get("op_growth_fwd")) if has_cons else None
    if sg is None:
        sg = growth(at("rev", idx_now), at("rev", idx_now - 1))
    if og is None:
        og = growth(at("op", idx_now), at("op", idx_now - 1))
    opm = num(m.get("opm_ttm")) if m else None
    if opm is None:
        opm = at("opm", idx_now)
    roe = num(m.get("roe")) if m else None
    if roe is None:
        roe = at("roe", idx_now)
    debt = num(m.get("debt_ratio")) if m else None
    if debt is None:
        debt = at("debt_ratio", idx_now)
    return {
        "sales_growth": sg, "op_growth": og, "opm": opm, "roe": roe, "debt": debt,
        "marketcap": num(marketcap), "consensus": 1.0 if has_cons else 0.0, "sector": sector,
    }


def transform(r):
    """Bounded, roughly linear-in-log-PER transforms. Missing -> None."""
    out = {}
    sg, og = r.get("sales_growth"), r.get("op_growth")
    out["sales_growth"] = None if sg is None else clip(sg, -40, 80)
    out["op_growth"] = None if og is None else math.asinh(clip(og, -100, 300) / 50.0)
    # Losses are a separate regime: floor profitability at 0 and flag them.
    out["opm"] = None if r.get("opm") is None else clip(r["opm"], 0, 45)
    out["roe"] = None if r.get("roe") is None else clip(r["roe"], 0, 45)
    out["loss"] = None if r.get("roe") is None else (1.0 if r["roe"] < 0 else 0.0)
    out["debt"] = None if r.get("debt") is None else math.log1p(clip(r["debt"], 0, 800) / 100.0)
    mc = r.get("marketcap")
    out["size"] = None if not mc or mc <= 0 else math.log10(mc)
    out["consensus"] = r.get("consensus", 0.0)
    return out


def solve(a, b):
    n = len(b)
    m = [row[:] + [b[i]] for i, row in enumerate(a)]
    for c in range(n):
        p = max(range(c, n), key=lambda r: abs(m[r][c]))
        m[c], m[p] = m[p], m[c]
        piv = m[c][c]
        if abs(piv) < 1e-12:
            raise ValueError("singular system")
        for r in range(n):
            if r != c and m[r][c]:
                f = m[r][c] / piv
                for k in range(c, n + 1):
                    m[r][k] -= f * m[c][k]
    return [m[i][n] / m[i][i] for i in range(n)]


class Model:
    def __init__(self, lam_num=1.0, lam_sec=4.0):
        self.lam_num, self.lam_sec = lam_num, lam_sec

    def _design(self, f, sector):
        z = []
        for k, _ in NUMERIC:
            v = f.get(k)
            v = self.mean[k] if v is None else v
            z.append(clip((v - self.mean[k]) / self.sd[k], -Z_CAP, Z_CAP))
        return [1.0] + z + [1.0 if sector == s else 0.0 for s in self.sectors]

    def fit(self, rows):
        """rows: list of (features, sector, y)."""
        self.mean, self.sd = {}, {}
        for k, _ in NUMERIC:
            vals = [f[k] for f, _, _ in rows if f.get(k) is not None]
            if not vals:
                self.mean[k], self.sd[k] = 0.0, 1.0
                continue
            mu = sum(vals) / len(vals)
            sd = math.sqrt(sum((v - mu) ** 2 for v in vals) / max(1, len(vals) - 1)) or 1.0
            self.mean[k], self.sd[k] = mu, sd
        self.sectors = sorted({s for _, s, _ in rows if s})
        X = [self._design(f, s) for f, s, _ in rows]
        y = [t for _, _, t in rows]
        p = len(X[0])
        A = [[0.0] * p for _ in range(p)]
        b = [0.0] * p
        for xi, yi in zip(X, y):
            for i in range(p):
                if xi[i]:
                    b[i] += xi[i] * yi
                    for j in range(p):
                        if xi[j]:
                            A[i][j] += xi[i] * xi[j]
        for i in range(1, p):
            A[i][i] += self.lam_num if i <= len(NUMERIC) else self.lam_sec
        self.beta = solve(A, b)
        res = [yi - self.predict(f, s) for (f, s, _), yi in zip(rows, y)]
        self.sigma = math.sqrt(sum(r * r for r in res) / max(1, len(res) - 1))
        return self

    def predict(self, f, sector):
        x = self._design(f, sector)
        return sum(a * b for a, b in zip(x, self.beta))

    def extreme(self, f):
        return [label for k, label in NUMERIC if f.get(k) is not None and k not in ("consensus", "loss")
                and abs((f[k] - self.mean[k]) / self.sd[k]) > Z_CAP]

    def sector_effect(self, sector):
        if sector in self.sectors:
            return self.beta[1 + len(NUMERIC) + self.sectors.index(sector)]
        return 0.0

    def contributions(self, f):
        out = []
        for i, (k, label) in enumerate(NUMERIC):
            v = f.get(k)
            if v is None:
                continue
            out.append((k, label, self.beta[1 + i] * clip((v - self.mean[k]) / self.sd[k], -Z_CAP, Z_CAP)))
        return out


def cv_score(rows, lam_num, lam_sec, folds=5, seed=7):
    idx = list(range(len(rows)))
    random.Random(seed).shuffle(idx)
    err, base, tot, pred = [], [], [], [None] * len(rows)
    for k in range(folds):
        test = set(idx[k::folds])
        train = [rows[i] for i in idx if i not in test]
        mdl = Model(lam_num, lam_sec).fit(train)
        med = {}
        for f, s, y in train:
            med.setdefault(s, []).append(y)
        allv = sorted(y for _, _, y in train)
        gmed = allv[len(allv) // 2]
        for i in test:
            f, s, y = rows[i]
            p = mdl.predict(f, s)
            pred[i] = p
            sv = sorted(med.get(s, []))
            bm = sv[len(sv) // 2] if len(sv) >= 3 else gmed
            err.append(y - p)
            base.append(y - bm)
            tot.append(y)
    mu = sum(tot) / len(tot)
    sst = sum((t - mu) ** 2 for t in tot)
    return {
        "r2": 1 - sum(e * e for e in err) / sst,
        "r2_sector_median": 1 - sum(e * e for e in base) / sst,
        "mae_log": sum(abs(e) for e in err) / len(err),
        "mae_log_sector_median": sum(abs(e) for e in base) / len(base),
        "within_30pct": sum(abs(e) <= math.log(1.3) for e in err) / len(err),
        "pred": pred,
    }


def choose(rows):
    best = None
    for ln in (0.3, 1.0, 3.0, 10.0, 30.0):
        for ls in (1.0, 3.0, 10.0, 30.0):
            sc = cv_score(rows, ln, ls)
            if best is None or sc["mae_log"] < best[2]["mae_log"]:
                best = (ln, ls, sc)
    return best


def build_rows(items, fin_items):
    data = []
    for code, it in items.items():
        m = it.get("metrics") or {}
        fin = (fin_items.get(code) or {})
        periods, est = fin.get("periods") or [], fin.get("est") or []
        idx_now = max([i for i, e in enumerate(est) if e is False] or [-1])
        r = raw_features(m, fin.get("rows"), idx_now, it.get("primary_sector"), it.get("marketcap") or m.get("marketcap"))
        f = transform(r)
        per = num(m.get("per"))
        data.append((code, it, m, r, f, per))
    return data


def round2(x, nd=2):
    return None if x is None else round(x, nd)


def fit_target(key, data):
    label, metric, rng, clp, _ = TARGETS[key]
    rows, codes = [], []
    for code, it, m, r, f, per in data:
        t = num(m.get(metric))
        if key == "fper" and not m.get("has_consensus"):
            t = None
        known = sum(f.get(k) is not None for k, _ in NUMERIC[:5])
        if t and rng[0] <= t <= rng[1] and known >= 4 and f.get("size") is not None:
            rows.append((f, it.get("primary_sector"), math.log(clip(t, *clp))))
            codes.append(code)
    if len(rows) < 150:
        raise SystemExit(f"fair multiple {key}: too few fitted companies ({len(rows)})")
    lam_num, lam_sec, cv = choose(rows)
    model = Model(lam_num, lam_sec).fit(rows)
    sigma = math.sqrt(sum((y - p) ** 2 for (_, _, y), p in zip(rows, cv["pred"])) / len(rows))
    return {"model": model, "sigma": sigma, "cv": cv, "n": len(rows), "penalty": (lam_num, lam_sec),
            "oos": dict(zip(codes, cv["pred"]))}


def value_one(key, fit, it, m, f):
    label, metric, rng, clp, per_share = TARGETS[key]
    model, s = fit["model"], fit["sigma"]
    sector = it.get("primary_sector")
    lp = model.predict(f, sector)
    actual = num(m.get(metric))
    base = num(m.get(per_share))
    if key == "fper" and not m.get("has_consensus"):
        return None
    out = {"multiple": round2(actual), "fair": round2(math.exp(lp)), "fair_low": round2(math.exp(lp - s)),
           "fair_high": round2(math.exp(lp + s)), "oos_fair": round2(math.exp(fit["oos"][it["code"]])) if it["code"] in fit["oos"] else None,
           "basis": round2(base), "fair_price": None, "fair_price_low": None, "fair_price_high": None, "status": "OK", "reason": None}
    if base is None or base <= 0:
        out.update(status="NEGATIVE", reason=("예상 EPS 적자" if key == "fper" else "자본잠식"))
    else:
        out.update(fair_price=round(math.exp(lp) * base), fair_price_low=round(math.exp(lp - s) * base),
                   fair_price_high=round(math.exp(lp + s) * base))
        if actual is not None and not (rng[0] <= actual <= rng[1]):
            out.update(status="OUTLIER", reason="현재 배수가 극단값 · 참고용")
    contrib = [(lab, c) for _, lab, c in model.contributions(f)] + [("업종", model.sector_effect(sector))]
    contrib.sort(key=lambda t: -abs(t[1]))
    out["drivers"] = [{"label": lab, "effect_pct": round((math.exp(c) - 1) * 100, 1)} for lab, c in contrib[:4]]
    return out


def main():
    fund = json.loads(FUND.read_text(encoding="utf-8"))
    fin = json.loads(FIN.read_text(encoding="utf-8")).get("items") or {}
    items = fund.get("items") or {}
    data = build_rows(items, fin)
    fits = {k: fit_target(k, data) for k in TARGETS}
    sector_labels = {k: (v or {}).get("label", k) for k, v in (fund.get("sectors") or {}).items()}

    out_items = {}
    for code, it, m, r, f, per in data:
        known = sum(f.get(k) is not None for k, _ in NUMERIC[:5])
        rec = {"name": it.get("name"), "market": it.get("market"), "sector": it.get("primary_sector"),
               "price": num(it.get("price")), "price_date": it.get("price_date"),
               "inputs": {"sales_growth": round2(r["sales_growth"], 1), "op_growth": round2(r["op_growth"], 1),
                          "opm": round2(r["opm"], 1), "roe": round2(r["roe"], 1), "debt": round2(r["debt"], 1),
                          "marketcap": r["marketcap"], "consensus": bool(r["consensus"])}}
        if known < 3 or f.get("size") is None:
            rec.update(status="INSUFFICIENT", reason="재무 독립변수 부족")
            out_items[code] = rec
            continue
        vals = {k: value_one(k, fits[k], it, m, f) for k in TARGETS}
        rec.update({k: v for k, v in vals.items() if v})
        # Combined fair price: inverse-variance weights on log value.
        num_w, den = 0.0, 0.0
        for k, v in vals.items():
            if v and v["status"] == "OK" and v["fair_price"]:
                w = 1 / fits[k]["sigma"] ** 2
                num_w += w * math.log(v["fair_price"])
                den += w
        price = rec["price"]
        if den:
            fair = math.exp(num_w / den)
            gap = round((price / fair - 1) * 100, 1) if price else None
            flags = []
            ext = sorted({lab for k in TARGETS for lab in fits[k]["model"].extreme(f)})
            if ext:
                flags.append("입력값이 학습 범위 밖(" + "·".join(ext) + ")")
            fp = [v["fair_price"] for v in vals.values() if v and v["status"] == "OK" and v["fair_price"]]
            if len(fp) == 2 and max(fp) / min(fp) > DISAGREE_FLAG:
                flags.append("PER·PBR 모델 적정가 차이 2배 초과")
            if gap is not None and abs(gap) > GAP_FLAG:
                flags.append("적정가와 괴리 60% 초과 · 시장이 반영한 다른 요인(경기 고점·일회성 이익·지배구조 등) 확인 필요")
            rec.update(status="OK", fair_price=round(fair), gap_pct=gap,
                       confidence="LOW" if flags else "NORMAL", flags=flags)
        else:
            rec.update(status="NO_VALUE", reason="적자 또는 극단 배수로 적정주가 미산출", fair_price=None, gap_pct=None)
        out_items[code] = rec

    models = {}
    for k, fit in fits.items():
        mdl = fit["model"]
        models[k] = {
            "label": TARGETS[k][0], "fitted": fit["n"],
            "penalty": {"numeric": fit["penalty"][0], "sector": fit["penalty"][1]},
            "validation": {kk: round(v, 4) for kk, v in fit["cv"].items() if kk != "pred"} | {"cv_sigma_log": round(fit["sigma"], 4)},
            "coefficients": [{"key": kk, "label": lab, "per_1sd_pct": round((math.exp(mdl.beta[1 + i]) - 1) * 100, 1),
                              "sd": round(mdl.sd[kk], 3)} for i, (kk, lab) in enumerate(NUMERIC)],
            "sectors": sorted(({"key": s, "label": sector_labels.get(s, s),
                                "base": round(math.exp(mdl.beta[0] + mdl.sector_effect(s)), 2)} for s in mdl.sectors),
                              key=lambda d: -d["base"]),
        }
    payload = {
        "model_version": MODEL_VERSION,
        "generated_at": datetime.now(KST).isoformat(timespec="seconds"),
        "as_of": (fund.get("meta") or {}).get("as_of"),
        "method": ("ln(적정 배수) = 업종 효과 + 매출 성장률 + 영업이익 증가율 + 영업이익률 + ROE + 부채비율 + 시가총액 규모 "
                   "(+ 컨센서스 보유 여부). Ridge 회귀로 업종 효과를 시장 평균 쪽으로 축소하고 벌점은 5-fold 교차검증으로 선택. "
                   "Forward PER 모델은 컨센서스 종목, PBR 모델은 전 종목에 적용. 성장률은 컨센서스(차기 연도)가 있으면 사용하고 없으면 최근 연간 실적 증가율. "
                   "적정주가 = 적정 Forward PER × 12M Fwd EPS, 적정 PBR × BPS. 종합 적정주가는 두 값을 교차검증 오차의 역분산으로 가중한 기하평균. "
                   "범위는 교차검증 오차 ±1σ(약 68%)."),
        "universe": len(items),
        "models": models,
        "backtest": BACKTEST,
        "sector_labels": sector_labels,
        "items": out_items,
    }
    tmp = OUT.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    json.loads(tmp.read_text(encoding="utf-8"))
    tmp.replace(OUT)
    print(json.dumps({"status": "ok", "models": {k: {"n": v["fitted"], **v["validation"]} for k, v in models.items()},
                      "valued": sum(1 for x in out_items.values() if x.get("status") == "OK")}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
