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
    assert all(prof[k][3] <= prof[k][2] * uf.PEAK_CAP + 1e-9 for k in prof)
    assert sc.get("flags") == ["peak_margin"]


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
