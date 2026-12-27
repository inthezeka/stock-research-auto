#!/usr/bin/env node
/* 섹터 수급: 현재 주도 섹터 + 외국인·기관 섹터 수급 -> data/sector-lead.json, data/sector-flow.json
 * 종목 포지셔닝맵: 섹터별 편입 종목 전체의 수급·주가 위치 -> data/sector-stocks.json
 * 투자자별 수급: 종목별 최근 60거래일 외국인·기관·개인 순매수 수량(주) -> data/investor-flow/0..9.json
 *
 * Prices : TradingView scanner (KRX regular-session close). One request per run, appended to
 *          data/sector-flow/h-YYYY-MM.json. The close history was seeded from TradingView daily bars.
 * Flows  : Naver per-stock investor net-buy quantity x KRX close, in million KRW, for every stock in
 *          data/fundamentals.json. Sector totals still use only the 7 most traded stocks of each sector
 *          (config/sector_flow_sample.json); the other stocks start in 2026-05 and feed the stock map only.
 * Splits : TradingView's daily change implies the adjusted previous close. When it disagrees with the
 *          stored close, a factor is recorded in data/sector-flow/adj.json and applied to older closes.
 *          Naver never restates old share quantities, so data/investor-flow/ rescales them with the same factors
 *          (config/share_events.json covers the changes before adj.json started recording them).
 * Nothing is written unless prices and flows of the same session are both complete.
 */
import { readFile, writeFile, readdir } from 'node:fs/promises';

const DIR = 'data/sector-flow';
const P = [5, 20, 60, 120];
const CHART = 240;
const FLOW_DIR = 'data/investor-flow', FLOW_N = 60, ADJ_SINCE = '2026-12-24';
const UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36';
const sleep = ms => new Promise(r => setTimeout(r, ms));
const readJson = async (p, d) => { try { return JSON.parse(await readFile(p, 'utf8')); } catch (e) { if (d !== undefined && e.code === 'ENOENT') return d; throw e; } };
const mean = a => a.reduce((s, v) => s + v, 0) / a.length;
const median = a => { const s = a.slice().sort((x, y) => x - y), n = s.length; return n % 2 ? s[n >> 1] : (s[n / 2 - 1] + s[n / 2]) / 2; };
const r1 = v => Number.isFinite(v) ? +v.toFixed(1) : null;
const r2 = v => Number.isFinite(v) ? +v.toFixed(2) : null;

export function compute(store, adj, sample, fund) {
  const { days, px, fl } = store, T = days.length - 1;
  if (T < 145) throw new Error('need at least 146 sessions, have ' + days.length);
  const price = {};
  for (const c in px) {
    const a = adj[c] || [];
    price[c] = a.length ? px[c].map((v, i) => v == null ? null : a.reduce((s, [d, f]) => days[i] < d ? s * f : s, v)) : px[c];
  }
  const members = {};
  for (const [c, it] of Object.entries(fund.items)) if (price[c]) (members[it.primary_sector] ??= []).push(c);
  const ids = Object.keys(sample.sectors).filter(k => (members[k] || []).length >= 6);
  if (ids.length < 40) throw new Error('only ' + ids.length + ' sectors');
  const cum = k => { // cumulative [foreign, institution, turnover], index t+1 = through day t
    const o = [0, 1, 2].map(() => new Float64Array(T + 2));
    for (let t = 0; t <= T; t++) {
      const s = [0, 0, 0];
      for (const c of sample.sectors[k].codes) { const r = fl[c] && fl[c][t]; if (r) for (let q = 0; q < 3; q++) s[q] += r[q]; }
      for (let q = 0; q < 3; q++) o[q][t + 1] = o[q][t] + s[q];
    }
    return o;
  };
  const C = ids.map(cum), sum = (i, q, t, n) => C[i][q][t + 1] - C[i][q][t + 1 - n];
  const rat = (i, t, n) => { const v = sum(i, 2, t, n); return v > 0 ? 100 * sum(i, 0, t, n) / v : 0; };
  const ret = (i, t, n) => { const a = []; for (const c of members[ids[i]]) { const x = price[c][t], y = price[c][t - n]; if (x > 0 && y > 0) a.push((x / y - 1) * 100); } return a.length >= 3 ? median(a) : NaN; };
  const I = ids.map((_, i) => i), e8 = v => Math.round(v / 100);
  const rankBy = v => { const o = I.slice().sort((a, b) => (Number.isFinite(v[b]) ? v[b] : -1e9) - (Number.isFinite(v[a]) ? v[a] : -1e9)); return I.map(i => o.indexOf(i) + 1); };
  const rel = (t, n) => { const v = I.map(i => ret(i, t, n)), m = mean(v.filter(Number.isFinite)); return [v.map(x => x - m), v, m]; };
  const cur = {};
  for (const n of P) {
    const [d, v, m] = rel(T, n);
    cur[n] = {
      avg: r1(m),
      r: I.map(i => [r2(rat(i, T, n)), e8(sum(i, 0, T, n)), e8(sum(i, 1, T, n)), e8(sum(i, 2, T, n)), r1(d[i]), r1(v[i])]),
      tr: [5, 10, 15, 20].map(b => { const q = rel(T - b, n)[0]; return I.map(i => [r2(rat(i, T - b, n)), r1(q[i])]); }),
      rk0: rankBy(I.map(i => rat(i, T, n))), rk5: rankBy(I.map(i => rat(i, T - 5, n))),
    };
  }
  const L0 = Math.max(0, T - CHART), N = T - L0 + 1;
  const ser = I.map(i => {
    const lines = members[ids[i]].filter(c => price[c][L0] > 0 && price[c][T] > 0).map(c => { let l = 100; return Array.from({ length: N }, (_, k) => { const v = price[c][L0 + k]; if (v > 0) l = v / price[c][L0] * 100; return l; }); });
    return [Array.from({ length: N }, (_, k) => lines.length ? r1(median(lines.map(x => x[k]))) : null), Array.from({ length: N }, (_, k) => e8(C[i][0][L0 + k + 1] - C[i][0][L0 + 1]))];
  });
  const avgS = Array.from({ length: N }, (_, k) => r1(mean(ser.map(s => s[0][k]).filter(Number.isFinite))));
  // 현재 주도 섹터: 5거래일 수익률 중앙값 상위 5
  const now5 = I.map(i => ret(i, T, 5)), rkW = rankBy(I.map(i => ret(i, T - 5, 5))), all = (t, n) => I.reduce((s, i) => s + sum(i, 2, t, n), 0), a5 = all(T, 5), a20 = all(T - 5, 20);
  const lead = I.filter(i => Number.isFinite(now5[i])).sort((a, b) => now5[b] - now5[a]).slice(0, 5).map(i => {
    const up = members[ids[i]].map(c => [price[c][T], price[c][T - 5]]).filter(([x, y]) => x > 0 && y > 0), base = sum(i, 2, T - 5, 20) / a20;
    return [i, r1(now5[i]), r1(ret(i, T, 20)), up.filter(([x, y]) => x > y).length, up.length, base > 0 ? r1(sum(i, 2, T, 5) / a5 / base) : null, rkW[i]];
  });
  const label = k => (fund.sectors && fund.sectors[k] && fund.sectors[k].label) || sample.sectors[k].label;
  const full = {
    asof: days[T], from5: days[T - 4], K: ids, L: ids.map(label), S: ids.map(k => sample.sectors[k].short),
    st: ids.map(k => sample.sectors[k].codes.map(c => (fund.items[c] || {}).name || c)),
    cur, days: days.slice(L0), ser, avgS, lead, stocks: ids.reduce((s, k) => s + sample.sectors[k].codes.length, 0),
  };
  const small = {
    asof: days[T], from5: days[T - 4], sectors: ids.length,
    items: lead.map(([i, r5, r20, up, m, x, rk]) => ({ id: ids[i], name: full.S[i], label: full.L[i], r5, r20, up, members: m, turnover_x: x, rank_prev: rk, foreign: cur[5].r[i][1], inst: cur[5].r[i][2] })),
  };
  return { full, small };
}

// 종목 포지셔닝맵: per stock and period [순매수/거래대금 %, 외국인 억, 기관 억, 거래대금 억, 수익률 %] plus the same
// position 5, 10, 15 and 20 sessions ago. b = sector median return, taken from the same members as compute().
export function stockMap(store, adj, fund) {
  const { days, px, fl } = store, T = days.length - 1, B = [0, 5, 10, 15, 20];
  const items = {}, off = {}, by = {}, ret = {};
  for (const [c, it] of Object.entries(fund.items)) {
    for (const s of it.sectors && it.sectors.length ? it.sectors : [it.primary_sector]) (by[s] ??= []).push(c);
    const a = adj[c] || [], p = (px[c] || []).map((v, i) => v == null ? null : a.reduce((s, [d, f]) => days[i] < d ? s * f : s, v));
    ret[c] = (t, n, back = 0) => { // back: how many sessions an empty base day (halt) may look back
      let y = p[t - n];
      for (let k = 1; !(y > 0) && k <= back; k++) y = p[t - n - k];
      return p[t] > 0 && y > 0 ? (p[t] / y - 1) * 100 : NaN;
    };
    if (!(p[T] > 0) || !fl[c]) { off[c] = it.name; continue; }
    const cum = [0, 1, 2].map(q => { let s = 0; const o = [0]; for (let t = 0; t <= T; t++) { const r = fl[c][t]; o.push(s += r ? r[q] : 0); } return o; });
    const sum = (q, t, n) => cum[q][t + 1] - cum[q][t + 1 - n], rat = (t, n) => { const v = sum(2, t, n); return v > 0 ? r1(100 * sum(0, t, n) / v) : 0; };
    const e8 = v => Math.abs(v) >= 1000 ? Math.round(v / 100) : r1(v / 100);
    items[c] = [it.name, it.primary_sector, r1(it.score && it.score.total),
      P.map(n => { const v = r1(ret[c](T, n, 10)); return v == null ? null : [rat(T, n), e8(sum(0, T, n)), e8(sum(1, T, n)), e8(sum(2, T, n)), v]; }),
      P.map(n => B.slice(1).map(b => { const v = r1(ret[c](T - b, n, 10)); return v == null ? null : [rat(T - b, n), v]; }))];
  }
  const sectors = {};
  for (const [k, codes] of Object.entries(by)) {
    const main = codes.filter(c => fund.items[c].primary_sector === k && px[c]), base = main.length >= 6 ? main : codes;
    sectors[k] = { l: (fund.sectors && fund.sectors[k] && fund.sectors[k].label) || k, c: codes, b: P.map(n => B.map(b => { const v = base.map(c => ret[c](T - b, n)).filter(Number.isFinite); return v.length ? r1(median(v)) : null; })) };
  }
  return { asof: days[T], P, sectors, items, off };
}

// 투자자별 순매수 수량: ten files keyed by the fifth digit of the code. Each stock is a list of [외국인, 기관, 개인] shares that
// ends on days.at(-1); 0 = no trade that day (halt), null = not published. ev = share-count changes already applied.
export const flowKey = c => String(parseInt(c[4], 36) % 10);
export function investorShares(rows, days, adj, events, prev = {}) {
  const at = new Map(days.map((d, i) => [d, i])), files = {};
  for (let k = 0; k < 10; k++) files[k] = { days, items: {}, ev: {} };
  const old = {}; // stocks whose request failed keep the quantities of the previous file
  for (const k in prev) for (const [c, a] of Object.entries((prev[k] && prev[k].items) || {})) if (!rows[c]) old[c] = [prev[k], a];
  for (const c of [...Object.keys(rows), ...Object.keys(old)].sort()) {
    const out = files[flowKey(c)], a = new Array(days.length).fill(null);
    let ev;
    if (rows[c]) {
      ev = [...(events[c] || []), ...(adj[c] || []).filter(([d]) => d > ADJ_SINCE).map(([d, f]) => [d, +(1 / f).toFixed(4)])]
        .filter(([d, m]) => d > days[0] && d <= days.at(-1) && Math.abs(m - 1) > 0.05);
      for (const r of rows[c]) {
        const t = at.get(r.day);
        if (t == null) continue;
        const m = ev.reduce((s, [d, x]) => r.day < d ? s * x : s, 1);
        a[t] = r.miss ? null : r.v ? [r.f, r.i, r.p].map(v => Math.round(v * m)) : 0;
      }
    } else {
      const [p, b] = old[c], o = p.days.length - b.length;
      b.forEach((v, i) => { const t = at.get(p.days[o + i]); if (t != null) a[t] = v; });
      ev = ((p.ev && p.ev[c]) || []).filter(([d]) => d > days[0]);
    }
    const first = a.findIndex(v => v != null);
    if (first < 0) continue;
    out.items[c] = a.slice(first);
    if (ev.length) out.ev[c] = ev;
  }
  return files;
}

export function loadShards(shards) {
  const days = shards.flatMap(s => s.days), px = {}, fl = {}, total = days.length;
  let o = 0;
  for (const s of shards) {
    for (const [c, a] of Object.entries(s.px)) { px[c] ??= new Array(total).fill(null); a.forEach((v, i) => { px[c][o + i] = v; }); }
    for (const [c, a] of Object.entries(s.fl)) { fl[c] ??= new Array(total).fill(null); a.forEach((v, i) => { fl[c][o + i] = v; }); }
    o += s.days.length;
  }
  return { days, px, fl };
}

export function toShard(store, ym) {
  const ix = store.days.map((d, i) => [d, i]).filter(([d]) => d.startsWith(ym)).map(([, i]) => i);
  const pick = o => Object.fromEntries(Object.entries(o).map(([c, a]) => [c, ix.map(i => a[i] ?? null)]).filter(([, a]) => a.some(v => v != null)));
  return { days: ix.map(i => store.days[i]), px: pick(store.px), fl: pick(store.fl) };
}

export function addSession(store, adj, day, quotes, filled = []) {
  let t = store.days.indexOf(day);
  if (t < 0) { t = store.days.length; store.days.push(day); }
  if (t !== store.days.length - 1) throw new Error(day + ' is not the latest session');
  const splits = [];
  for (const [c, q] of Object.entries(quotes)) {
    const a = store.px[c] ??= new Array(t).fill(null);
    while (a.length < t) a.push(null);
    a[t] = q.day === day ? q.close : null;
    if (q.day !== day) continue;
    const keep = (adj[c] || []).filter(([d]) => d !== day);
    let p = t - 1;
    while (p >= 0 && a[p] == null) p--;
    if (p >= 0 && Number.isFinite(q.change)) {
      const f = q.close / (1 + q.change / 100) / a[p], tol = filled.includes(store.days[p]) ? 0.12 : 0.01;
      if (Math.abs(f - 1) > tol) { keep.push([day, +f.toFixed(6)]); splits.push(c + ':' + f.toFixed(3)); }
    }
    if (keep.length) adj[c] = keep; else delete adj[c];
  }
  for (const o of [store.px, store.fl]) for (const c in o) while (o[c].length <= t) o[c].push(null);
  return splits;
}

async function scan(codes) {
  const body = { columns: ['name', 'close', 'volume', 'change', 'time'], symbols: { tickers: codes.map(c => 'KRX:' + c) }, range: [0, codes.length + 50] };
  let err;
  for (let k = 0; k < 4; k++) {
    try {
      const r = await fetch('https://scanner.tradingview.com/korea/scan', { method: 'POST', headers: { 'Content-Type': 'text/plain', 'User-Agent': UA }, body: JSON.stringify(body) });
      if (!r.ok) throw new Error('TradingView HTTP ' + r.status);
      const o = {};
      for (const { d } of (await r.json()).data || []) if (d[1] > 0 && d[4]) o[d[0]] = { close: d[1], volume: d[2] || 0, change: d[3], day: new Date(d[4] * 1000).toISOString().slice(0, 10) };
      return o;
    } catch (e) { err = e; await sleep(3000 * (k + 1)); }
  }
  throw err;
}

const num = s => { const v = +String(s ?? '').replaceAll(',', '').replace('+', ''); return Number.isFinite(v) ? v : 0; };
const iso = d => d.slice(0, 4) + '-' + d.slice(4, 6) + '-' + d.slice(6, 8);
async function trend(code, size) {
  let err;
  for (let k = 0; k < 4; k++) {
    try {
      const r = await fetch('https://m.stock.naver.com/api/stock/' + code + '/trend?pageSize=' + size, { headers: { 'User-Agent': UA, Referer: 'https://m.stock.naver.com/' } });
      if (!r.ok) throw new Error('Naver HTTP ' + r.status);
      return (await r.json()).map(x => ({ day: iso(x.bizdate), f: num(x.foreignerPureBuyQuant), i: num(x.organPureBuyQuant), p: num(x.individualPureBuyQuant), close: num(x.closePrice), v: num(x.accumulatedTradingVolume), miss: [x.foreignerPureBuyQuant, x.organPureBuyQuant, x.individualPureBuyQuant].some(v => v == null || v === '' || v === '-') }));
    } catch (e) { err = e; await sleep(1200 * (k + 1)); }
  }
  throw err;
}

export async function main(now = new Date(), io = { readJson, writeFile, readdir, scan, trend }) {
  const kst = new Date(now.getTime() + 9 * 3600e3).toISOString(), today = kst.slice(0, 10), hm = kst.slice(11, 16);
  const sample = await io.readJson('config/sector_flow_sample.json'), fund = await io.readJson('data/fundamentals.json'), saved = await io.readJson(DIR + '/adj.json', {});
  const filledAll = (saved._filled || []).slice(-30), adj = Object.fromEntries(Object.entries(saved).filter(([k]) => k !== '_filled'));
  const files = (await io.readdir(DIR)).filter(f => /^h-\d{4}-\d{2}\.json$/.test(f)).sort().slice(-15);
  const store = loadShards(await Promise.all(files.map(f => io.readJson(DIR + '/' + f))));
  const had = store.days.at(-1), before = store.days.length - 1, known = Object.values(store.px).filter(a => a[before] != null).length;
  const quotes = await io.scan(Object.keys(fund.items).sort()), tally = {};
  for (const q of Object.values(quotes)) tally[q.day] = (tally[q.day] || 0) + 1;
  const [day, hits] = Object.entries(tally).sort((a, b) => b[1] - a[1])[0] || [];
  if (!day) throw new Error('no TradingView quotes');
  if (day === today && hm < '15:55') { console.log('Session still open, nothing written: ' + day + ' ' + hm); return null; }
  if (day < had) throw new Error('TradingView session ' + day + ' is older than stored ' + had);
  if (hits < known * 0.9) throw new Error('only ' + hits + ' of ' + known + ' closes for ' + day);

  // Sessions missed by earlier runs are filled from Naver closes and flagged in the output.
  const probe = (await io.trend('005930', 60)).map(r => r.day).reverse(), missed = probe.filter(d => d > had && d < day), touched = new Set([day.slice(0, 7), had.slice(0, 7)]);
  if (day > had && probe[0] > had) throw new Error('gap since ' + had + ' is longer than 60 sessions');
  if (missed.length) {
    const bars = {};
    for (const c of Object.keys(fund.items)) bars[c] = new Map(((await io.readJson('data/kr-ohlc/' + c + '.json', { rows: [] })).rows || []).map(r => [iso(String(r[0])), r[4]]));
    for (const d of missed) {
      store.days.push(d); touched.add(d.slice(0, 7)); filledAll.push(d);
      const t = store.days.length - 1;
      for (const c in bars) { const a = store.px[c] ??= []; while (a.length < t) a.push(null); a[t] = bars[c].get(d) ?? null; }
    }
    console.log('Filled missed sessions from Naver closes: ' + missed.join(', '));
  }
  const splits = addSession(store, adj, day, quotes, filledAll);

  const main7 = new Set(Object.values(sample.sectors).flatMap(s => s.codes)), codes = [...main7, ...Object.keys(fund.items).filter(c => !main7.has(c)).sort()];
  const fail = [], byCode = {}, last = store.days.length - 1, from = Math.max(0, last - 5 - missed.length);
  let at = 0, ok = 0, live = 0;
  await Promise.all(Array.from({ length: 6 }, async () => {
    while (at < codes.length) {
      const c = codes[at++];
      try {
        const rows = await io.trend(c, FLOW_N), a = store.fl[c] ??= [];
        byCode[c] = rows;
        while (a.length <= last) a.push(null);
        for (const r of rows) {
          const t = store.days.indexOf(r.day);
          if (t < from) continue;
          const p = (store.px[c] && store.px[c][t]) || r.close, vol = t === last && quotes[c] && quotes[c].day === day ? quotes[c].volume : r.v;
          a[t] = p ? [Math.round(r.f * p / 1e6), Math.round(r.i * p / 1e6), vol ? Math.round(vol * p / 1e6) : (a[t] || [0, 0, 0])[2]] : [0, 0, 0];
        }
        if (main7.has(c) && rows[0] && rows[0].day === day) { ok++; if (rows[0].f || rows[0].i) live++; }
      } catch (e) { fail.push(c + ' ' + e.message); }
      await sleep(80);
    }
  }));
  if (fail.length > codes.length * 0.03) throw new Error('flow requests failed: ' + fail.length + ' ' + fail.slice(0, 5).join('; '));
  if (ok < main7.size * 0.9 || live < main7.size * 0.8) { console.log('Investor flows for ' + day + ' are not published yet (' + ok + '/' + live + ' of ' + main7.size + '), nothing written'); return null; }

  const settled = day < today || hm >= '18:30', keep = probe.filter(d => d <= day).slice(-FLOW_N), prev = {};
  for (let k = 0; k < 10; k++) prev[k] = await io.readJson(FLOW_DIR + '/' + k + '.json', null);
  const shares = investorShares(byCode, keep, adj, (await io.readJson('config/share_events.json', {})).items || {}, prev);
  let wrote = 0;
  for (const k in shares) {
    const o = { asof: day, stage: settled ? 'settled' : 'preliminary', unit: 'shares', source: 'Naver investor trend', ...shares[k] };
    if (JSON.stringify(o) !== JSON.stringify(prev[k])) { await io.writeFile(FLOW_DIR + '/' + k + '.json', JSON.stringify(o) + '\n'); wrote++; }
  }
  console.log('Investor shares ' + keep[0] + '..' + keep.at(-1) + ' | stocks ' + Object.values(shares).reduce((s, f) => s + Object.keys(f.items).length, 0) + ' | files written ' + wrote);

  const { full, small } = compute(store, adj, sample, fund), stocks = stockMap(store, adj, fund);
  const stage = settled ? 'settled' : 'preliminary', filled = filledAll.filter(d => full.days.slice(-121).includes(d));
  const meta = { updated_at: kst.slice(0, 19) + '+09:00', stage, filled, source: 'TradingView KRX close · Naver investor net buying' }, out = o => JSON.stringify({ ...meta, ...o }) + '\n';
  const same = async (p, o) => { const prev = await io.readJson(p, null); return !!prev && out(o) === JSON.stringify({ ...prev, updated_at: meta.updated_at }) + '\n'; };
  if (await same('data/sector-flow.json', full) && await same('data/sector-stocks.json', stocks)) { console.log(day + ' ' + stage + ' unchanged, nothing written'); return { full, small, stocks }; }
  for (const ym of touched) await io.writeFile(DIR + '/h-' + ym + '.json', JSON.stringify(toShard(store, ym)) + '\n');
  await io.writeFile(DIR + '/adj.json', JSON.stringify(filledAll.length ? { ...adj, _filled: filledAll } : adj) + '\n');
  await io.writeFile('data/sector-flow.json', out(full));
  await io.writeFile('data/sector-lead.json', out(small));
  await io.writeFile('data/sector-stocks.json', out(stocks));
  console.log(day + ' ' + stage + ' | closes ' + hits + ' | flows ' + ok + '/' + main7.size + ' | stocks ' + Object.keys(stocks.items).length + '/' + codes.length + ' | failed ' + fail.length + ' | splits ' + (splits.join(' ') || '-') + ' | lead ' + small.items.map(x => x.name + ' ' + x.r5).join(', '));
  return { full, small, stocks };
}

if (process.argv[1] && process.argv[1].endsWith('update_sector_flow.mjs')) {
  main().catch(e => { console.log('::error::' + e.message); process.exit(1); });
}
