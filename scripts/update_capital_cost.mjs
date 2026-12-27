#!/usr/bin/env node
/* WACC(가중평균자본비용)와 IRR(내재수익률) -> data/capital-cost.json
 * Display only: NOT used by the Fundamental score, any ranking or any signal.
 *
 * WACC  = Ke x E/(D+E) + Kd x (1-tax) x D/(D+E)
 *   Ke  = KR 10Y (data/macro-rates.json) + adjusted beta x market risk premium
 *         MRP 8% = midpoint of the KICPA 2026-06-05 guidance (7~9%); the range is stored as wl / wh.
 *         beta   = TradingView 5Y beta vs KOSPI, Blume 0.67b + 0.33, kept within 0.5~2.0. KOSPI is dominated by
 *                  two stocks, so raw betas of most others are far below 1.
 *   Kd  = TradingView effective interest rate on debt, never below KR 10Y nor above 10%.
 *   tax = 2026 marginal corporate rate incl. local tax by operating profit; 0 for loss makers (no tax shield).
 *   E, D = TradingView market cap plus non-controlling interests (enterprise value - market cap - net debt), total debt. Banks, insurers, brokers and lenders: Ke only (debt is raw material).
 *
 * IRR   = the discount rate that makes today's close equal to the dividends of the next 10 years plus the value of
 *         flat earnings afterwards. Years 1-2 use consensus EPS (no consensus: median of TTM, last year, 3-year mean),
 *         years 3-10 fade linearly to normal ROE = mean of (own 5-year average, sector median). This equity return is
 *         blended with the after-tax cost of debt at the WACC weights, so that IRR and WACC are comparable.
 *         il = the same with earnings 30% lower. Loss makers get no IRR.
 * v     = value per share when the same cash flows are discounted at Ke instead (the price at which the equity IRR = Ke).
 *         vl / vh = at the 9% / 7% market risk premium. nd = how many times the assumed earnings today's close needs.
 *         Used by scripts/update_fair_price.mjs.
 */
import { readFile, writeFile } from 'node:fs/promises';

const OUT = 'data/capital-cost.json';
const MRP = 8, MRP_LOW = 7, MRP_HIGH = 9, YEARS = 10, KD_MAX = 10, BETA = [0.5, 2];
const FIN_SECTORS = new Set(['finance', 'securities', 'insurance']);
const FIN_INDUSTRY = /bank|insurance|broker|finance\/rental|savings/i;
const UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36';
const COLS = ['close', 'market_cap_basic', 'beta_5_year', 'beta_3_year', 'beta_1_year', 'total_debt_fq', 'total_debt_fy', 'net_debt_fq', 'enterprise_value_current', 'effective_interest_rate_on_debt_fy', 'industry', 'time'];

const sleep = ms => new Promise(r => setTimeout(r, ms));
const readJson = async (p, d) => { try { return JSON.parse(await readFile(p, 'utf8')); } catch (e) { if (d !== undefined && e.code === 'ENOENT') return d; throw e; } };
const ok = Number.isFinite, clamp = (v, a, b) => Math.max(a, Math.min(b, v)), mean = a => a.reduce((s, v) => s + v, 0) / a.length;
const median = a => { const s = a.slice().sort((x, y) => x - y), n = s.length; return n % 2 ? s[n >> 1] : (s[n / 2 - 1] + s[n / 2]) / 2; };
const r2 = v => ok(v) ? +v.toFixed(2) : null;

export async function scan(codes) {
  const body = JSON.stringify({ columns: COLS, symbols: { tickers: codes.map(c => 'KRX:' + c) }, range: [0, codes.length + 50] });
  let err;
  for (let k = 0; k < 4; k++) {
    try {
      const r = await fetch('https://scanner.tradingview.com/korea/scan', { method: 'POST', headers: { 'Content-Type': 'text/plain', 'User-Agent': UA }, body });
      if (!r.ok) throw new Error('TradingView HTTP ' + r.status);
      return Object.fromEntries(((await r.json()).data || []).map(({ s, d }) => [s.slice(4), Object.fromEntries(COLS.map((c, i) => [c, d[i]]))]));
    } catch (e) { err = e; await sleep(3000 * (k + 1)); }
  }
  throw err;
}

// Value per share at rate r: dividends for YEARS years, then flat earnings of roe x book paid out in full.
export function value(r, { e1, e2, payout, book, roe }) {
  let B = book, v = 0;
  for (let t = 1; t <= YEARS; t++) {
    const s = Math.max(0, (t - 2) / (YEARS - 2)), e = t === 1 ? e1 : t === 2 ? e2 : (1 - s) * e2 + s * roe * B, d = Math.max(0, e) * payout;
    v += d / (1 + r) ** t;
    B += e - d;
  }
  return v + roe * B / r / (1 + r) ** YEARS;
}
export function irr(price, x) {
  let lo = 0.001, hi = 3;
  if (!(value(lo, x) > price) || value(hi, x) > price) return NaN;
  for (let i = 0; i < 80; i++) { const m = (lo + hi) / 2; if (value(m, x) > price) lo = m; else hi = m; }
  return (lo + hi) / 2;
}

const year = p => +String(p).slice(0, 4), isE = p => /E$/.test(p);
// Same 12-month-forward weights as the EPS card: the share of FY0 still ahead, the rest from FY1.
function weights(basis, y0, now) {
  const m = /(\d{4})E (\d+)%/.exec(basis || '');
  if (m) return [+m[1], +m[2] / 100];
  const end = Date.UTC(y0, 11, 31), ny = now.getUTCFullYear();
  return [y0, ny === y0 ? clamp((end - now) / (365 * 864e5), 0, 1) : ny < y0 ? 1 : 0];
}

// One shape for scored stocks (fundamentals + fin-summary) and detail-only stocks (data/detail/*.json).
export function inputs(it, fs, now) {
  const m = it.metrics || {}, A = it.annual || [], act = A.filter(a => /A$/.test(a.p)), est = new Map(A.filter(a => isE(a.p) && ok(a.eps)).map(a => [year(a.p), a.eps]));
  const roes = fs ? fs.rows.roe.filter((v, i) => !fs.est[i] && ok(v)).slice(-5) : act.map(a => a.roe).filter(ok).slice(-5);
  const pay = fs ? fs.rows.payout.filter((v, i) => !fs.est[i] && ok(v)).slice(-3) : ok(it.fin && it.fin.payout) ? [it.fin.payout] : [];
  const qb = it.quarter && it.quarter.rows && it.quarter.rows.bps ? it.quarter.rows.bps.filter(ok).at(-1) : null;
  let book = ok(m.bps) ? m.bps : ok(qb) ? qb : m.pbr > 0 && it.price > 0 ? it.price / m.pbr : null, e1 = null, e2 = null, src = 'A';
  if (est.size && (!fs || m.fwd_eps != null)) {
    const [y0, w] = weights(m.fwd_basis, Math.min(...est.keys()), now), g = y => est.get(y), a = g(y0), b = g(y0 + 1), c = g(y0 + 2);
    e1 = ok(m.fwd_eps) ? m.fwd_eps : ok(b) ? w * (a ?? b) + (1 - w) * b : a;
    e2 = ok(b) ? w * b + (1 - w) * (c ?? b) : e1;
    if (ok(e1) && ok(e2)) src = 'C';
    const bp = y => fs ? fs.rows.bps[fs.periods.indexOf(y)] : null, p0 = bp(y0 - 1), p1 = bp(y0), est0 = p0 > 0 && p1 > 0 ? w * p0 + (1 - w) * p1 : null; // book value today
    if (src === 'C' && est0 > book * 0.6 && est0 < book * 2) book = est0;
  }
  if (src === 'A') {
    const last = act.map(a => a.eps).filter(ok).slice(-3), ttm = m.ttm_eps ?? m.eps_ttm, a = [ttm, last.at(-1), last.length ? mean(last) : null].filter(ok).sort((x, y) => x - y);
    e1 = e2 = a.length ? a[(a.length - 1) >> 1] : null; // the lower middle value, so one-off gains do not count
  }
  const op = m.ttm_op ?? (it.quarter && it.quarter.rows && it.quarter.rows.op && it.quarter.rows.op.slice(-4).every(ok) ? it.quarter.rows.op.slice(-4).reduce((s, v) => s + v, 0) : act.at(-1) && act.at(-1).op);
  return { e1, e2, book, src, op, roes, payout: pay.length ? mean(pay.map(v => clamp(v, 0, 100))) / 100 : 0.2 };
}

export function compute(t, x, { rf, kdMid, normal, fin }) {
  const beta = [t.beta_5_year, t.beta_3_year, t.beta_1_year].find(ok), cap = t.market_cap_basic, D = fin ? 0 : t.total_debt_fq ?? t.total_debt_fy;
  const nci = !fin && ok(t.enterprise_value_current) && ok(t.net_debt_fq) ? Math.max(0, t.enterprise_value_current - cap - t.net_debt_fq) : 0, E = cap + nci;
  if (!ok(beta) || !(cap > 0) || !ok(D)) return null;
  const adj = clamp(0.67 * beta + 0.33, ...BETA), we = E / (E + D), rate = ok(t.effective_interest_rate_on_debt_fy) ? t.effective_interest_rate_on_debt_fy : kdMid;
  const tax = !(x.op > 0) ? 0 : x.op > 3000 ? 0.275 : x.op > 200 ? 0.242 : 0.22, kd = clamp(rate, rf, KD_MAX) * (1 - tax), mix = ke => we * ke + (1 - we) * kd;
  const o = { w: r2(mix(rf + adj * MRP)), wl: r2(mix(rf + adj * MRP_LOW)), wh: r2(mix(rf + adj * MRP_HIGH)), ke: r2(rf + adj * MRP), kd: r2(kd), we: r2(we * 100), b: r2(beta), ba: r2(adj), s: x.src, p: t.close };
  if (fin) o.fin = 1;
  if (!(x.e1 > 0) || !(x.e2 > 0)) o.why = x.e1 == null ? '이익 자료 없음' : x.src === 'C' ? '적자 추정' : '최근 이익 적자';
  else if (!(x.book > 0)) o.why = '자본잠식 또는 BPS 없음';
  else {
    const roe = clamp(((x.roes.length ? mean(x.roes) : normal) + normal) / 2, 1, 30) / 100, y = { ...x, roe }, eq = irr(t.close, y) * 100, low = irr(t.close, { ...y, e1: x.e1 * 0.7, e2: x.e2 * 0.7 }) * 100;
    const at = m => Math.round(value((rf + adj * m) / 100, y));
    o.v = at(MRP); o.vl = at(MRP_HIGH); o.vh = at(MRP_LOW);
    let a = 0.02, b = 50;
    for (let k = 0; k < 60; k++) { const q = Math.sqrt(a * b); if (value((rf + adj * MRP) / 100, { ...y, e1: y.e1 * q, e2: y.e2 * q, roe: y.roe * q }) < t.close) a = q; else b = q; }
    o.nd = r2(Math.sqrt(a * b));
    if (ok(eq)) { o.i = r2(mix(eq)); o.ie = r2(eq); o.il = ok(low) ? r2(mix(low)) : null; o.r = r2(roe * 100); } else o.why = '이익에 비해 주가가 높아 계산 범위 밖';
  }
  return o;
}

export async function main(now = new Date(), io = { readJson, writeFile, scan }) {
  const fund = await io.readJson('data/fundamentals.json'), fsum = await io.readJson('data/fin-summary.json'), macro = await io.readJson('data/macro-rates.json', {}), index = await io.readJson('data/detail-index.json', { items: {} }), prev = await io.readJson(OUT, null);
  const kr = macro.kr10y, rf = ok(kr && kr.value) && kr.value > 0 ? kr.value : prev && prev.meta.rf, rfDate = kr && ok(kr.value) ? kr.date : prev && prev.meta.rf_date;
  if (!(rf > 0 && rf < 15)) throw new Error('KR 10Y yield missing');
  const main = Object.keys(fund.items), extra = Object.keys(index.items || {}).filter(c => !fund.items[c]);
  const tv = await io.scan([...main, ...extra]), missing = main.filter(c => !tv[c]).length;
  if (missing > main.length * 0.1) throw new Error('TradingView returned no data for ' + missing + ' of ' + main.length);
  const kdMid = median(main.map(c => tv[c] && tv[c].effective_interest_rate_on_debt_fy).filter(ok)), items = {}, bySector = {}, all = [];
  const xs = Object.fromEntries(main.map(c => [c, inputs(fund.items[c], (fsum.items || {})[c], now)]));
  for (const c of main) { const h = xs[c].roes.filter(v => v > 0); (bySector[fund.items[c].primary_sector] ??= []).push(...h); all.push(...h); }
  const market = median(all), normalOf = k => { const a = bySector[k] || []; return a.length ? (a.length * median(a) + 50 * market) / (a.length + 50) : market; };
  for (const c of main) {
    const k = fund.items[c].primary_sector, o = tv[c] && compute(tv[c], xs[c], { rf, kdMid, normal: normalOf(k), fin: FIN_SECTORS.has(k) });
    if (o && !(Math.abs(o.p / fund.items[c].price - 1) > 0.1)) items[c] = o; // e.g. a capital reduction not yet in TradingView
  }
  for (const c of extra) {
    const d = tv[c] && await io.readJson('data/detail/' + c + '.json', null);
    if (!d || /스팩/.test(d.name || '')) continue;
    const o = compute(tv[c], inputs(d, null, now), { rf, kdMid, normal: market, fin: FIN_INDUSTRY.test(tv[c].industry || '') });
    if (o) items[c] = o;
  }
  const n = main.filter(c => items[c]).length, spread = main.filter(c => items[c] && items[c].s === 'C' && ok(items[c].i)).map(c => items[c].i - items[c].w), tally = {};
  if (n < main.length * 0.85) throw new Error('WACC for only ' + n + ' of ' + main.length);
  for (const c of main) if (tv[c] && tv[c].time) { const day = new Date(tv[c].time * 1000).toISOString().slice(0, 10); tally[day] = (tally[day] || 0) + 1; }
  const meta = {
    generated_at: new Date(now.getTime() + 9 * 3600e3).toISOString().slice(0, 19) + '+09:00', asof: Object.entries(tally).sort((a, b) => b[1] - a[1])[0][0], rf, rf_date: rfDate, mrp: MRP, mrp_range: [MRP_LOW, MRP_HIGH], kd_mid: r2(kdMid), roe_market: r2(market),
    n_wacc: Object.keys(items).length, n_irr: Object.values(items).filter(o => ok(o.i)).length, median_spread: r2(median(spread)),
    source: 'TradingView 종가·시가총액·5년 베타·총차입금·실효이자율 · 국고채 10년(data/macro-rates.json) · EPS·BPS·ROE·배당성향: WiseReport(FnGuide) · 시장위험프리미엄: 한국공인회계사회 가이던스(2026-06-05) 7~9%의 중간값', note: '표시 전용 · 점수·순위·신호에 쓰지 않음',
  };
  await io.writeFile(OUT, JSON.stringify({ meta, items }) + '\n');
  console.log(meta.asof + ' | rf ' + rf + ' | WACC ' + meta.n_wacc + ' | IRR ' + meta.n_irr + ' | median IRR-WACC (consensus) ' + meta.median_spread + '%p');
  return { meta, items };
}

if (process.argv[1] && process.argv[1].endsWith('update_capital_cost.mjs')) {
  main().catch(e => { console.log('::error::' + e.message); process.exit(1); });
}
