#!/usr/bin/env python3
"""Project QA for the Fundamental-only domestic dashboard.

Hard errors (exit 1) are limited to things that would break the published page:
invalid JSON, missing Fundamental data file, broken HTML structure, JS syntax errors,
or leftover MY Trading UI. Data freshness / coverage problems are WARNINGS so that one
delayed quote can no longer stop the whole daily update and Pages deployment.
"""
import json
import re
import subprocess
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
KST = timezone(timedelta(hours=9))
errors, warnings = [], []


def fail(msg):
    errors.append(msg)


def warn(msg):
    warnings.append(msg)


def load_json(rel, required=True):
    p = ROOT / rel
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except FileNotFoundError:
        (fail if required else warn)(f"{rel} missing")
    except Exception as e:  # noqa: BLE001
        fail(f"{rel} invalid JSON: {e}")
    return None


data = load_json("data/market-data.json") or {}
cfg = load_json("config/watchlist.json") or {}
sector_cfg = load_json("config/fundamental_themes.json") or {}
fund = load_json("data/fundamentals.json") or {}
universe = load_json("stock-universe.json", required=False) or {}
sector_closes = load_json("data/sector-closes.json", required=False) or {}

# ---- Sector taxonomy -------------------------------------------------------
sectors = sector_cfg.get("sectors") or []
expected = sector_cfg.get('sector_count')
keys = {s['key'] for s in sectors}
if not sectors or len(sectors) != expected or len(keys) != expected:
    fail(f'Sector taxonomy count={len(sectors)}; expected {expected} unique keys')
configured = {s['key']: set(s.get('codes') or []) for s in sectors}
for code, key in (sector_cfg.get('primary_overrides') or {}).items():
    if code not in configured.get(key, set()):
        fail(f'Primary override outside sector: {code} / {key}')
for s in sectors:
    if not s.get("key") or not s.get("label"):
        fail("Sector taxonomy missing key/label")
    if not s.get('codes') or len(set(s['codes'])) != len(s['codes']):
        fail(f"{s['key']} empty or duplicate membership")

# ---- Fundamentals (server-side scoring) ------------------------------------
fmeta = fund.get("meta") or {}
items = fund.get("items") or {}
universe_n = int(fmeta.get("universe") or 0)
scored_n = sum(1 for x in items.values() if (x.get("score") or {}).get("total") is not None)
if not items:
    fail("data/fundamentals.json has no items")
else:
    if universe_n and scored_n / universe_n < 0.5:
        fail(f"Fundamental scoring collapsed: scored {scored_n}/{universe_n}")
    elif universe_n and scored_n / universe_n < 0.9:
        warn(f"Fundamental scored coverage low: {scored_n}/{universe_n}")
    sec_out = fund.get("sectors") or {}
    if set(sec_out) != keys or {r['key'] for r in fund['sector_rank']['rows']} != keys:
        fail('Sector definitions and computed rankings differ')
    for key, members in configured.items():
        if sec_out.get(key, {}).get('count') != len(members):
            fail(f'Wrong sector member count: {key}')
    for c, item in items.items():
        if set(item.get('sectors') or []) != {k for k, codes in configured.items() if c in codes}:
            fail(f'Incorrect membership for {c}')
        if item.get('primary_sector') not in (item.get('sectors') or []):
            fail(f'Invalid primary sector for {c}')
    try:
        gen = datetime.fromisoformat(str(fmeta.get("generated_at")))
        age = datetime.now(KST) - gen
        if age > timedelta(days=4):
            warn(f"fundamentals.json is {age.days} days old (generated_at={fmeta.get('generated_at')})")
    except Exception:  # noqa: BLE001
        warn("fundamentals.json generated_at missing/invalid")
    bad = [c for c, x in items.items() if x.get("score") and not (0 <= float(x["score"].get("total", -1)) <= 100)]
    if bad:
        fail("Fundamental score out of range: " + ", ".join(bad[:10]))
    no_price = [c for c, x in items.items() if not x.get("price")]
    if no_price:
        warn(f"{len(no_price)} universe stocks without KRX close (e.g. {', '.join(no_price[:5])})")
    stale = fmeta.get("stale") or []
    failed = fmeta.get("failed") or []
    if stale:
        warn(f"{len(stale)} stocks reused previous fundamentals (collection failed today)")
    if failed:
        warn(f"{len(failed)} stocks without any fundamentals")

# ---- Market data / prices (warnings only) ----------------------------------
meta = data.get("meta") or {}
market_day = str(meta.get("market_date") or "")
if not market_day:
    warn("market-data.json market_date missing")
if universe and universe.get("as_of") and market_day and universe.get("as_of") != market_day:
    warn(f"stock-universe as_of {universe.get('as_of')} != market_date {market_day}")
if sector_closes:
    quotes = sector_closes.get("items") or {}
    sector_codes = {str(c).zfill(6) for s in sectors for c in (s.get("codes") or [])}
    if sector_codes:
        cov = len(set(quotes) & sector_codes) / len(sector_codes)
        if cov < 0.95:
            warn(f"sector daily close coverage {cov:.0%}")
    as_of = sector_closes.get("as_of")
    stale_q = [c for c, r in quotes.items() if r.get("date") != as_of]
    if stale_q:
        warn(f"{len(stale_q)} sector closes not dated {as_of}")
cov = meta.get("coverage") or {}
if cov and float(cov.get("stock_fresh_ratio", 1) or 0) < 1.0:
    warn(f"watchlist live coverage {cov.get('stocks_fresh')}/{cov.get('stocks_total')}")
sentiment = (data.get("sentiment") or {})
try:
    if not (0 <= float(sentiment.get("blended_score")) <= 100):
        warn("blended sentiment score invalid")
except Exception:  # noqa: BLE001
    warn("blended sentiment score missing")
if len(cfg.get("stocks") or []) < 54:
    warn("watchlist stocks fewer than 54")

# ---- index.html structure --------------------------------------------------
html = (ROOT / "index.html").read_text(encoding="utf-8")
required_ui = [
    '>펀더멘털 종목 선정</h2>',
    '>섹터와 지수 선택</h3>',
    'id="fundThemeTop10Title">펀더멘털 추천 TOP 20</h3>',
    'data-fund-mode="score"',
    'id="fundThemeList"',
    'id="fundamentalScanBtn"',
    'id="fundTop10Body"',
    'id="fundamentalScoreDetail"',
    'id="annualConsensusBody"',
    'data-fund-market="KOSDAQ"',
    'id="stockSearchInput"',
    "FUNDAMENTALS_URL='data/fundamentals.json'",
    "function srLoadFundamentals(",
    "function buildSearchProfile(",
    "function runFundamentalPipeline(",
    "function srRenderFundTop20Rows(",
]
for token in required_ui:
    if token not in html:
        fail(f"Fundamental UI missing: {token}")
for legacy in ("MY Trading TOP 10", 'id="ictScanBtn"', 'id="tradingPanel"', "runIctTradingScan", "data-screening-mode"):
    if legacy in html:
        fail(f"MY Trading remnant in index.html: {legacy}")
if html.count('id="stockInvestorFlow"') > 1:
    fail("duplicate investor flow panel")

m = re.search(r"const EMBEDDED_FALLBACK_DATA=(.*?);\n", html, re.S)
if not m:
    fail("embedded fallback missing")
else:
    try:
        if json.loads(m.group(1)) != data:
            warn("embedded fallback differs from market-data.json (run embed_fallback.py)")
    except Exception as e:  # noqa: BLE001
        fail("embedded fallback invalid: " + str(e))

# ---- JavaScript syntax ------------------------------------------------------
def node_check(code, label):
    try:
        with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8", delete=False) as f:
            f.write(code)
            tmp = f.name
        r = subprocess.run(["node", "--check", tmp], capture_output=True, text=True)
        if r.returncode != 0:
            fail(f"{label} JavaScript syntax: " + (r.stderr.strip()[:500] or "failed"))
    except FileNotFoundError:
        warn("node unavailable; JS syntax check skipped")


scripts = re.findall(r"<script(?:\s[^>]*)?>(.*?)</script>", html, re.S | re.I)
for i, code in enumerate(scripts):
    if code.strip():
        node_check(code, f"index.html script #{i + 1}")
flow_js = ROOT / "scripts/investor-flow-ui.js"
if flow_js.exists():
    node_check(flow_js.read_text(encoding="utf-8"), "investor-flow-ui.js")

# ---- Report -----------------------------------------------------------------
report = [
    "# QA REPORT",
    "",
    f"- passed: **{not errors}**",
    f"- errors: **{len(errors)}**",
    f"- warnings: **{len(warnings)}**",
    f"- market date: **{market_day or '—'}**",
    f"- Fundamental universe: **{universe_n}** · scored **{scored_n}**",
    f"- Consensus coverage: **{fmeta.get('consensus_coverage', '—')}** · Revision coverage **{fmeta.get('revision_coverage', '—')}**",
    f"- Fundamental generated_at: **{fmeta.get('generated_at', '—')}**",
    f"- Sectors: **{len(sectors)}**",
]
if errors:
    report += ["", "## Errors"] + [f"- {x}" for x in errors]
if warnings:
    report += ["", "## Warnings"] + [f"- {x}" for x in warnings]
(ROOT / "QA_REPORT.md").write_text("\n".join(report) + "\n", encoding="utf-8")
print("\n".join(report))
if errors:
    raise SystemExit(1)
