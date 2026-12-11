#!/usr/bin/env python3
"""Offline checks for scripts/update_us_fundamentals.py (no network)."""
from __future__ import annotations

import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import update_us_fundamentals as uf  # noqa: E402


def raw(**kw):
    base = {
        "name": "Test Co", "y_price": 100.0, "mcap": 100e9,
        "y0": {"end": "2026-12-31", "eps": 5.0, "eps_ya": 4.0, "n": 20, "rev": 50e9, "rev_ya": 45e9, "rev_g": 11.1,
               "eps_30d": 4.9, "eps_90d": 4.7, "up30": 6, "down30": 1},
        "y1": {"end": "2027-12-31", "eps": 6.0, "eps_ya": 5.0, "n": 20, "rev": 56e9, "rev_ya": 50e9, "rev_g": 12.0,
               "eps_30d": 5.9, "eps_90d": 5.6, "up30": 5, "down30": 1},
        "target": 125.0, "n_target": 20, "roe": 22.0, "opm": 25.0, "npm": 18.0, "quick": 1.4,
        "debt": 10e9, "cash": 5e9, "ebitda": 15e9, "rev_ttm": 48e9, "eg_q": 18.0, "rg_q": 10.0,
        "eps_ttm": 4.6, "bv": 30.0, "pb": 3.3, "div_rate": 1.0, "div_yield": 1.0, "has_summary": True,
        "mrq": "2026-09-30", "fy_end": "2025-12-31", "surprises": [3.0, 4.0, 2.0, 5.0], "q_ni": [3e9, 2.8e9, 2.6e9, 2.5e9],
        "annual": [{"end": f"{y}-12-31", "rev": r, "op": r * .22, "ni": r * .16, "eq": 25e9}
                   for y, r in ((2022, 35e9), (2023, 38e9), (2024, 41e9), (2025, 45e9))],
    }
    base.update(kw)
    return base


def test_models():
    for k, v in uf.MODELS.items():
        assert sum(w for _, _, w in v["items"]) == 100, k
        for _, key, _ in v["items"]:
            assert key in uf.BANDS and key in uf.LABELS, key
    assert sum(w for _, _, w in uf.SECTOR_WEIGHTS) == 100


def test_metrics_and_score():
    m = uf.compute_metrics(raw(), 100.0, date(2026, 12, 11))
    assert 0.0 <= m["ntm_w"] <= 0.06, m["ntm_w"]
    assert abs(m["eps_growth_fwd"] - 25.0) < 1e-6
    assert abs(m["eps_growth_fwd2"] - 20.0) < 1e-6
    assert m["fper"] and 16 < m["fper"] < 17.5
    assert m["revision_3m"] > m["revision_1m"] > 0
    assert abs(m["upside"] - 25.0) < 1e-6
    assert abs(m["div_yield"] - 1.0) < 1e-6
    assert 0 < m["debt_ebitda"] < 1
    assert m["consistency"] == 1.0
    sc = uf.score_item(m, "default", {}, {})
    assert 0 <= sc["total"] <= 100 and sc["status"] == "OK" and sc["coverage"] == 1.0
    assert sum(g[1] for g in sc["groups"].values()) == 100


def test_missing_is_neutral():
    r = raw(y0={"end": None}, y1={"end": None}, target=None, n_target=None)
    m = uf.compute_metrics(r, 100.0, date(2026, 12, 11))
    sc = uf.score_item(m, "default", {}, {})
    est = [d for d in sc["detail"] if d[0] == "estimates"]
    assert all(d[4] == 0 and abs(d[3] - d[2] * 0.5) < 0.01 for d in est), est
    assert any(d[1] == "fper" and "TTM PER" in d[5] for d in sc["detail"])  # TTM fallback


def test_revision_proxy_and_negative_eps():
    r = raw()
    r["y0"] = {**r["y0"], "eps_90d": None}
    r["y1"] = {**r["y1"], "eps_90d": None}
    m = uf.compute_metrics(r, 100.0, date(2026, 12, 11))
    v, note = uf.metric_value_for_score("revision_3m", m)
    assert note == "1m_proxy" and v == m["revision_1m"]
    loss = raw(y0={**raw()["y0"], "eps": -2.0, "eps_ya": -3.0}, y1={**raw()["y1"], "eps": -1.0})
    m2 = uf.compute_metrics(loss, 100.0, date(2026, 12, 11))
    assert m2["fwd_eps_negative"] and uf.metric_value_for_score("fper", m2)[0] == "NEG"
    assert m2["revision_3m"] is not None


def test_adr_currency():
    # Estimates in CNY per ADS, quote in USD (PDD-like): convert with FX, or drop level metrics.
    cny = raw(fin_ccy="CNY", px_ccy="USD",
              y0={**raw()["y0"], "eps": 70.0, "eps_ya": 60.0, "eps_30d": 69.0, "eps_90d": 68.0},
              y1={**raw()["y1"], "eps": 80.0, "eps_30d": 79.0, "eps_90d": 77.0})
    m = uf.compute_metrics({**cny, "fx": 0.14}, 100.0, date(2026, 12, 11))
    assert 8 < m["fper"] < 10, m["fper"]  # 100 / (~79.5 CNY * 0.14)
    assert abs(m["eps_growth_fwd"] - (70 / 60 - 1) * 100) < 1e-6
    m2 = uf.compute_metrics(cny, 100.0, date(2026, 12, 11))  # no FX rate
    assert m2["fper"] is None and m2["peg"] is None and m2["revision_3m"] is not None


def test_cyclical_peak_cap():
    ann = [{"end": f"{y}-12-31", "rev": 40e9, "op": 40e9 * x, "ni": 40e9 * x * .8, "eq": 30e9}
           for y, x in ((2022, .2), (2023, .05), (2024, .1), (2025, .25))]
    r = raw(opm=70.0, roe=60.0, annual=ann, mrq="2026-09-30")
    m = uf.compute_metrics(r, 100.0, date(2026, 12, 11))
    assert m["peak_margin"], m["opm_hist_max"]
    sc = uf.score_item(m, "cyclical", {}, {})
    prof = {d[1]: d for d in sc["detail"] if d[0] == "profitability"}
    # estimates still rising (revision 3M > 0, FY+2 growth > 0) -> relaxed 75% cap
    assert m["revision_3m"] > 0 and m["eps_growth_fwd2"] > 0
    assert all(prof[k][3] <= prof[k][2] * uf.PEAK_CAP_RISING + 1e-9 for k in prof)
    assert sc.get("flags") == ["peak_margin"] and sc["peak_cap"] == uf.PEAK_CAP_RISING
    # estimates falling -> 50% cap
    r2 = raw(opm=70.0, roe=60.0, annual=ann, mrq="2026-09-30",
             y0={**raw()["y0"], "eps_90d": 5.6, "eps_30d": 5.3}, y1={**raw()["y1"], "eps": 4.5, "eps_90d": 6.6, "eps_30d": 6.2})
    m2 = uf.compute_metrics(r2, 100.0, date(2026, 12, 11))
    sc2 = uf.score_item(m2, "cyclical", {}, {})
    prof2 = {d[1]: d for d in sc2["detail"] if d[0] == "profitability"}
    assert sc2["peak_cap"] == uf.PEAK_CAP
    assert all(prof2[k][3] <= prof2[k][2] * uf.PEAK_CAP + 1e-9 for k in prof2)


def test_v32_cashflow_band_and_penalties():
    ann = []
    for y, r, px in ((2021, 30e9, 50.0), (2022, 35e9, 60.0), (2023, 38e9, 70.0), (2024, 41e9, 80.0), (2025, 45e9, 90.0)):
        ann.append({"end": f"{y}-12-31", "rev": r, "op": r * .22, "ni": r * .16, "eq": 25e9,
                    "ocf": r * .2, "capex": -r * .05, "fcf": r * .15, "buyback": -2e9, "div": -1e9,
                    "shares": 1e9, "debt": 10e9, "cash": 4e9, "int_exp": 0.5e9, "ebit": r * .22, "px": px})
    m = uf.compute_metrics(raw(annual=ann, next_earnings="2026-12-20",
                               surprise_hist=[["2026-09-30", 1.2, 1.1, 9.1]]), 100.0, date(2026, 12, 11))
    assert len(m["cf_hist"]) == 4 and m["fcf_3y"] > 0 and not m["fcf_neg_3y"]
    assert abs(m["ocf_ni"] - 1.25) < 1e-6 and not m["ocf_ni_weak"]
    assert m["per_band"] and m["per_band"][0] <= m["per_band"][1] <= m["per_band"][2]
    assert m["days_to_earnings"] == 9 and m["share_chg_3y"] == 0.0
    assert abs(m["int_cover"] - 45e9 * .22 / 0.5e9) < 1e-6
    sc = uf.score_item(m, "default", {}, {})
    assert sc["penalty"] == 0
    weak = [{**a, "ocf": a["ni"] * .3, "fcf": -1e9, "shares": 1e9 * (1.06 ** i)} for i, a in enumerate(ann)]
    m2 = uf.compute_metrics(raw(annual=weak), 100.0, date(2026, 12, 11))
    assert m2["ocf_ni_weak"] and m2["fcf_neg_3y"] and m2["share_chg_3y"] > 10
    sc2 = uf.score_item(m2, "default", {}, {})
    q = [p for p in sc2["penalties"] if "이익의 질" in p[1] or "희석" in p[1]]
    assert q and sum(p[0] for p in q) == uf.QUALITY_PENALTY_MAX
    assert uf.score_item(m2, "financial", {}, {})["penalty"] <= 2  # financials: dilution only


def test_target_signal_and_thin_coverage():
    m = uf.compute_metrics(raw(target=180.0), 100.0, date(2026, 12, 11))  # +80% upside saturates at 30%
    v, _ = uf.metric_value_for_score("target_signal", m)
    assert v == ("SCORE", 1.0)
    m["target_chg_1m"] = -10.0  # targets being cut
    v2, _ = uf.metric_value_for_score("target_signal", m)
    assert abs(v2[1] - 0.4) < 1e-9
    thin = raw(n_target=2, y0={**raw()["y0"], "n": 2}, y1={**raw()["y1"], "n": 2})
    mt = uf.compute_metrics(thin, 100.0, date(2026, 12, 11))
    assert mt["thin_coverage"]
    sc_t = uf.score_item(mt, "default", {}, {})
    sc_n = uf.score_item(uf.compute_metrics(raw(), 100.0, date(2026, 12, 11)), "default", {}, {})
    d_t = {d[1]: d for d in sc_t["detail"]}
    d_n = {d[1]: d for d in sc_n["detail"]}
    assert d_t["revision_3m"][3] < d_n["revision_3m"][3] and "3명 미만" in d_t["revision_3m"][5]
    assert "thin_coverage" in sc_t["flags"]


def test_history_lookup():
    rows = {"2026-11-10": {"A": [70, 5, 100.0]}, "2026-11-13": {"A": [71, 4, 102.0]}, "2026-12-09": {"A": [72, 3, 110.0]}}
    d, snap = uf.history_lookup(rows, "2026-12-10", 25, 40)
    assert d in ("2026-11-10", "2026-11-13") and snap["A"][2] in (100.0, 102.0)
    assert uf.previous_snapshot(rows, "2026-12-10")[0] == "2026-12-09"
    assert uf.history_lookup(rows, "2026-11-15", 25, 40) == (None, None)


def test_sector_semi_cap():
    items = {}
    sectors = [{"key": f"US{i:02d}", "label": f"S{i}"} for i in range(1, 45)]
    for i in range(1, 45):
        for j in range(6):
            t = f"T{i}_{j}"
            good = i <= 6  # the whole semiconductor chain looks best
            r = raw(y0={**raw()["y0"], "eps": 8.0 if good else 4.2, "eps_90d": 7.0 if good else 4.3},
                    y1={**raw()["y1"], "eps": 11.0 if good else 4.4})
            m = uf.compute_metrics(r, 100.0, date(2026, 12, 11))
            sc = uf.score_item(m, "default", {}, {})
            items[t] = {"ticker": t, "name": t, "sector_key": f"US{i:02d}", "metrics": m, "score": sc}
    sr = uf.build_sector_rank(items, sectors, {}, "2026-12-10")
    assert len(sr["top10"]) == 10
    assert sum(1 for k in sr["top10"] if k in uf.SEMI_CHAIN) == uf.SEMI_CAP
    assert any(r["capped"] for r in sr["rows"])


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
    print("US fundamental v3 offline checks passed")
