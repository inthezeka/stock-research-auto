#!/usr/bin/env node
/* Composite fair price -> data/fair-price.json
 * Display only: NOT used by the Fundamental score, any ranking or any signal.
 *
 * Geometric mean (equal weights, not tuned) of up to three estimates; at least two are required:
 *   v   = discounted dividends and earnings at the cost of equity   (data/capital-cost.json: EPS, ROE, payout, WACC inputs)
 *   per = sector median PER x TTM EPS (other members only, pulled to the market median by 5 pseudo companies);
 *         when TTM is a loss but the consensus is positive: sector median forward PER x forward EPS
 *   pbr = PBR explained by ROE, margin, growth, leverage, size and sector x BPS   (data/fair-multiple.json)
 * No composite when the largest is more than 5 times the smallest (one-off gains, share-count changes).
 * The stock's own past PER / PBR were tested too and dropped: mean rank correlation with the next year 0.09 / 0.02.
 *
 * BACKTEST: made once on 2026-12-27. Every 1 April 2022~2026, last reported annual results only (no consensus), next 12 months
 * (2026: to 12-24). ex = median price return minus the median of all stocks that year, %p. win = share above that median.
 */
import { readFile, writeFile } from 'node:fs/promises';

const OUT = 'data/fair-price.json', BUCKETS = [0.5, 0.8, 1.25, 2], AGREE = 2, SPREAD_MAX = 5;
const BACKTEST = {
  made: '2026-12-27', cohorts: ['2022-04', '2023-04', '2024-04', '2025-04', '2026-04'], n: 2887, ic: [0,0.06,0.2,-0.01,0.31],
  // by fair / price: below 0.5, 0.5~0.8, 0.8~1.25, 1.25~2, above 2.  [n, ex, win, per-year ex]
  agree: [[133,-1.8,48,[7.9,6.5,-14.9,15.9,-3.9]],[209,-0.1,50,[-1.7,-3.4,-1.5,-5.6,8.5]],[358,2.1,53,[1.4,7.4,2.4,5.6,-1.4]],[418,3.2,56,[-0.7,3,3.6,3,7.6]],[173,4,61,[4.3,-4.5,5.5,2.4,13.6]]],
  split: [[292,-11.3,40,[-0.8,-12.2,-9.1,1.6,-18.1]],[293,-6.5,42,[-2.6,-13.2,-6.4,0.7,-9.8]],[312,-0.5,48,[5.1,4.8,-3.3,-13.4,-0.4]],[350,0.7,51,[-0.8,2,4.9,-7.4,2.6]],[349,0.2,51,[-4.1,-2.2,5.2,4.2,7.5]]],
  reach: {"up":[33.7,36.1],"down":[46.7,39.5]}, // reached the fair price within a year, % vs the same move in any stock that year
  note: '현재 상장 종목만 대상(생존 편향) · 배당 제외 · 과거 컨센서스가 없어 최근 연간 실적으로 시험 · 베타는 현재 값',
};
const ok = Number.isFinite, readJson = async p => JSON.parse(await readFile(p, 'utf8'));
const median = a => { const s = a.slice().sort((x, y) => x - y), n = s.length; return n % 2 ? s[n >> 1] : (s[n / 2 - 1] + s[n / 2]) / 2; };
const r2 = v => +v.toFixed(2);

export function compose(fund, cap, fair) {
  const F = fund.items, codes = Object.keys(F), items = {}, stat = {};
  for (const k of ['per', 'fper']) {
    const by = {}, all = [];
    for (const c of codes) { const v = F[c].metrics[k]; if (ok(v) && v > 0) { (by[F[c].primary_sector] ??= []).push([c, v]); all.push(v); } }
    stat[k] = { by, all: median(all) };
  }
  const peer = (k, c) => { const a = (stat[k].by[F[c].primary_sector] || []).filter(x => x[0] !== c).map(x => x[1]); return a.length ? (a.length * median(a) + 5 * stat[k].all) / (a.length + 5) : stat[k].all; };
  for (const c of codes) {
    const m = F[c].metrics, q = cap.items[c], g = fair.items[c], price = F[c].price, o = {};
    if (!(price > 0)) continue;
    if (q && q.v > 0) { o.v = q.v; o.vl = q.vl; o.vh = q.vh; o.nd = q.nd; }
    if (m.ttm_eps > 0) { o.pm = r2(peer('per', c)); o.per = Math.round(o.pm * m.ttm_eps); }
    else if (m.fwd_eps > 0) { o.pm = r2(peer('fper', c)); o.per = Math.round(o.pm * m.fwd_eps); o.fwd = 1; }
    if (g && g.pbr && g.pbr.status === 'OK' && g.pbr.fair_price > 0) { o.pbr = g.pbr.fair_price; o.bm = g.pbr.fair; }
    const a = [o.v, o.per, o.pbr].filter(v => v > 0);
    if (a.length < 2) { o.why = a.length ? '이익이 적자라 계산할 수 있는 방법이 하나뿐입니다' : '계산할 수 있는 방법이 없습니다'; items[c] = o; continue; }
    if (Math.max(...a) / Math.min(...a) > SPREAD_MAX) { o.why = '방법별 값이 ' + (Math.max(...a) / Math.min(...a)).toFixed(0) + '배까지 벌어져 합치지 않았습니다'; items[c] = o; continue; }
    o.f = Math.round(Math.exp(a.reduce((s, v) => s + Math.log(v), 0) / a.length));
    o.lo = Math.min(...a); o.hi = Math.max(...a); o.n = a.length;
    o.ok = a.length === 3 && o.hi / o.lo <= AGREE ? 1 : 0;
    o.x = r2(o.f / price); o.p = price;
    o.z = BUCKETS.filter(b => o.f / price >= b).length;
    items[c] = o;
  }
  return items;
}

export async function main(now = new Date(), io = { readJson, writeFile }) {
  const fund = await io.readJson('data/fundamentals.json'), cap = await io.readJson('data/capital-cost.json'), fair = await io.readJson('data/fair-multiple.json');
  const items = compose(fund, cap, fair), a = Object.values(items).filter(o => o.f), n = Object.keys(fund.items).length;
  if (a.length < n * 0.5) throw new Error('fair price for only ' + a.length + ' of ' + n);
  const meta = { generated_at: new Date(now.getTime() + 9 * 3600e3).toISOString().slice(0, 19) + '+09:00', asof: fund.meta.as_of, n: a.length, n_agree: a.filter(o => o.ok).length, median_x: r2(median(a.map(o => o.x))), buckets: BUCKETS, agree: AGREE, backtest: BACKTEST, note: '표시 전용 · 점수·순위·신호에 쓰지 않음' };
  await io.writeFile(OUT, JSON.stringify({ meta, items }) + '\n');
  console.log(meta.asof + ' | fair price ' + meta.n + ' of ' + n + ' | three methods within ' + AGREE + 'x: ' + meta.n_agree + ' | median fair/price ' + meta.median_x);
  return { meta, items };
}

if (process.argv[1] && process.argv[1].endsWith('update_fair_price.mjs')) {
  main().catch(e => { console.log('::error::' + e.message); process.exit(1); });
}
