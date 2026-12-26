/* 종목 포지셔닝맵: 선택한 섹터의 편입 종목 전체를 외국인 순매수 강도(가로)와 섹터 중앙값 대비 주가(세로)에 놓는다.
 * Data: data/sector-stocks.json (scripts/update_sector_flow.mjs). Used by index.html (③ SCREENING) and sector-flow.html.
 * SectorStockMap.create(root, { seg, n, onOpen }).set({ sector, label, codes, n }) */
(() => {
'use strict';
const P = [5, 20, 60, 120], PASS = 65, NS = 'http://www.w3.org/2000/svg', FILE = 'data/sector-stocks.json';
const RAW = 'https://raw.githubusercontent.com/inthezeka/stock-research-auto/main/';
const CSS = `.ssm{--b:#cf293b;--s:#175fc6;--nv:#0b1f3a;--ln:#e1e7ef;--sf:#f3f7fc;--sb:#5b6b80;--tx:#18263a;color:var(--tx);font-size:14px;line-height:1.6;word-break:keep-all;font-variant-numeric:tabular-nums}
.ssm [hidden]{display:none!important}.ssm-h{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:6px 14px}.ssm-h h3{margin:0;font-size:19px;letter-spacing:-.4px;line-height:1.35;color:var(--tx)}.ssm small{font-size:12.5px;color:var(--sb);font-weight:500}
.ssm p{margin:6px 0;font-size:13px;color:var(--sb)}.ssm-seg{display:inline-flex;border:1px solid var(--ln);border-radius:9px;overflow:hidden;background:#fff;margin:6px 0 2px}.ssm-seg button{border:0;background:transparent;font:inherit;font-size:13.5px;font-weight:800;color:#4d5e74;padding:7px 16px;cursor:pointer}.ssm-seg button+button{border-left:1px solid var(--ln)}.ssm-seg button:hover{background:#eaf0f8}.ssm-seg button[aria-pressed=true]{background:var(--nv);color:#fff}
.ssm-key{display:flex;flex-wrap:wrap;gap:3px 16px;font-size:12.5px;color:var(--sb);margin:8px 0 6px}.ssm-key span{display:inline-flex;align-items:center;gap:6px}.ssm-key i{width:9px;height:9px;border-radius:50%;flex:none}.ssm-key i.r{width:11px;height:11px;border:2px solid var(--nv);background:#fff}
.ssm svg{display:block;width:100%}.ssm svg text{font-family:inherit}.ssm circle.d{cursor:pointer}.ssm-i{border-top:1px solid var(--ln);padding:11px 0 2px;font-size:13.5px;min-height:46px}.ssm-i b{font-size:14.5px}.ssm .u{color:var(--b)}.ssm .n{color:var(--s)}
.ssm-q{display:grid;grid-template-columns:1fr 1fr;gap:10px;margin-top:12px}.ssm-q>div{background:var(--sf);border-radius:11px;padding:11px 14px;min-width:0}.ssm-q h4{font-size:13.5px;margin:0 0 4px;color:var(--tx)}
.ssm-n{border:0;background:none;font:inherit;font-size:13.5px;padding:2px 5px;margin:1px 3px 1px -5px;color:var(--tx);border-radius:6px;cursor:pointer}.ssm-n:hover{background:#dfe9f7}.ssm-n.on{background:var(--nv);color:#fff}.ssm-n.l{color:#1769e0;font-weight:750;margin-left:3px}.ssm button:focus-visible{outline:2px solid #1769e0;outline-offset:1px}
@media(max-width:620px){.ssm-seg{display:flex}.ssm-seg button{flex:1;padding:9px 0}.ssm-q{gap:7px}.ssm-q>div{padding:10px}.ssm-n{font-size:12.5px;padding:4px 5px}}`;

const get = async u => { try { const r = await fetch(u + '?v=' + Math.floor(Date.now() / 6e4), { cache: 'no-store' }); return r.ok ? await r.json() : null; } catch (e) { return null; } };
let data;
const load = () => data ??= Promise.all([get('./' + FILE), get(RAW + FILE)]).then(a => {
  const d = a.filter(Boolean).sort((x, y) => String(y.updated_at || '').localeCompare(String(x.updated_at || '')))[0] || null;
  if (!d) data = undefined;
  return d;
});
const esc = s => String(s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' })[c]);
const sg = v => v > 0 ? '+' : v < 0 ? '−' : '', cl = v => v > 0 ? 'u' : v < 0 ? 'n' : '';
const pc = (v, k = 1, u = '%') => v == null ? '-' : sg(+v.toFixed(k)) + Math.abs(v).toFixed(k) + u;
const won = v => { const a = Math.abs(v); return sg(v) + (a >= 1e4 ? (a / 1e4).toFixed(1) + '조' : (a < 10 ? a.toFixed(1) : Math.round(a).toLocaleString('ko-KR')) + '억'); };
const el = (S, t, a, x) => { const e = document.createElementNS(NS, t); for (const k in a) e.setAttribute(k, a[k]); if (x != null) e.textContent = x; S.appendChild(e); return e; };

function create(root, opt = {}) {
  if (!document.getElementById('ssm-css')) { const s = document.createElement('style'); s.id = 'ssm-css'; s.textContent = CSS; document.head.appendChild(s); }
  root.classList.add('ssm');
  root.innerHTML = '<div class="ssm-h"><h3></h3><small data-e="meta"></small></div><p data-e="lead">오른쪽일수록 외국인이 많이 샀고, 위쪽일수록 같은 기간 주가가 섹터 중앙값보다 더 올랐습니다. 원을 누르면 최근 4주 이동 경로가 나옵니다.</p>' +
    (opt.seg ? '<div class="ssm-seg" role="group" aria-label="순매수 기간">' + P.map(p => '<button type="button" data-p="' + p + '">' + p + '일</button>').join('') + '</div>' : '') +
    '<div data-e="body" hidden><div class="ssm-key"><span><i style="background:var(--b)"></i>최근 5일 외국인 순매수</span><span><i style="background:var(--s)"></i>최근 5일 외국인 순매도</span><span><i class="r"></i>Fundamental ' + PASS + '점 이상</span><span>원 크기: 거래대금</span><span>괄호 안 숫자: 지도 범위를 벗어난 실제 값</span></div><svg role="img"></svg><div class="ssm-i" aria-live="polite"></div><div class="ssm-q"></div></div><p data-e="note" aria-live="polite"></p>';
  const $ = k => root.querySelector('[data-e=' + k + ']'), svg = root.querySelector('svg'), info = root.querySelector('.ssm-i'), quad = root.querySelector('.ssm-q');
  let D = null, st = { sector: null, n: opt.n || 120 }, L = [], sel = null, picked = false, open = new Set(), width = 0, seq = 0;

  // One entry per stock on the map: x, y, foreign, institution, turnover, return, 5-day flow, 4-week path.
  function build() {
    const k = P.indexOf(st.n), sec = D.sectors[st.sector], b = sec.b[k], codes = st.codes || sec.c, short = [], off = [], none = [];
    L = [];
    for (const c of codes) {
      const it = D.items[c];
      if (!it) { if (D.off[c]) off.push(D.off[c]); else none.push(c); continue; }
      const r = it[3][k];
      if (!r) { short.push(it[0]); continue; }
      L.push({ c, name: it[0], main: it[1], score: it[2], x: r[0], f: r[1], i: r[2], t: r[3], ret: r[4], y: r[4] - b[0], f5: it[3][0] ? it[3][0][1] : 0, flow: it[3].map(v => v && v[0]),
        path: it[4][k].map((v, q) => v && b[q + 1] != null ? [v[0], v[1] - b[q + 1]] : null).reverse() });
    }
    if (!L.some(s => s.c === sel)) { sel = null; picked = false; }
    if (!picked) { const own = L.filter(s => s.main === st.sector), a = own.length ? own : L; sel = a.length ? a.reduce((p, s) => s.f > p.f ? s : p).c : null; }
    const cut = a => a.length > 4 ? a.slice(0, 4).join(', ') + ' 외 ' + (a.length - 4) + '개' : a.join(', '), dot = D.asof.replaceAll('-', '.');
    root.querySelector('h3').textContent = (st.label || sec.l) + ' · 종목 포지셔닝맵';
    $('meta').textContent = '최근 ' + st.n + '거래일 · ' + L.length + '종목 · 섹터 중앙값 ' + pc(b[0]);
    $('note').textContent = [dot + (D.stage === 'settled' ? ' 확정' : ' 마감 잠정') + ' 기준. 현재 위치를 보여주는 지도이며 매수 신호가 아닙니다.',
      off.length ? '거래정지 등으로 당일 종가가 없어 제외: ' + cut(off) + '.' : '', short.length ? st.n + '거래일 자료가 없어 제외: ' + cut(short) + '.' : '', none.length ? '수급 자료가 없는 ' + none.length + '개 제외.' : ''].filter(Boolean).join(' ');
  }

  const flow = s => { const a = s.flow; if (a.some(v => v == null)) return '상장 초기'; const u = a.map(v => v > 0); return u.every(v => v) ? '꾸준히 매수' : u.every(v => !v) ? '꾸준히 매도' : u[0] && u[1] && !u[3] ? '매수로 전환 중' : !u[0] && !u[1] && u[3] ? '매도로 전환 중' : '기간별로 엇갈림'; };

  function draw() {
    svg.innerHTML = '';
    const W = width = svg.clientWidth;
    if (!W || !L.length) return;
    const sm = W < 560, H = sm ? 430 : 540, A = 8, Z = W - 8, tp = 26, B = H - 46, cur = L.find(s => s.c === sel);
    svg.setAttribute('viewBox', '0 0 ' + W + ' ' + H); svg.style.height = H + 'px'; svg.setAttribute('aria-label', root.querySelector('h3').textContent + ', 최근 ' + st.n + '거래일');
    // A few extreme stocks would flatten everyone else, so they sit on the edge with their real value in brackets.
    const dom = k => { const s = L.map(o => o[k]).sort((a, b) => a - b), z = s.length - 1, at = f => { const i = z * f, j = Math.floor(i); return s[j] + (i - j) * ((s[j + 1] ?? s[j]) - s[j]); }, iq = at(.75) - at(.25), ok = z > 4 ? s.filter(v => v >= at(.25) - 2 * iq && v <= at(.75) + 2 * iq) : s, a = Math.min(0, ok[0]), b = Math.max(0, ok.at(-1)), p = (b - a || 1) * .08; return [a - p, b + p]; };
    const dx = dom('x'), dy = dom('y'), cp = (v, q) => Math.max(q[0], Math.min(q[1], v)), mx = Math.max(...L.map(s => s.t), .1), mr = sm ? 22 : 32;
    const rad = s => Math.max(4, Math.min(mr, mr * Math.sqrt(s.t / mx) * 1.25)), X = v => A + 14 + (cp(v, dx) - dx[0]) / (dx[1] - dx[0]) * (Z - A - 28), Y = v => B - 12 - (cp(v, dy) - dy[0]) / (dy[1] - dy[0]) * (B - tp - 24);
    const T = (x, y, t, a = 'start', o = {}) => el(svg, 'text', { x, y, 'text-anchor': a, 'font-size': 11.5, fill: 'var(--sb)', ...o }, t);
    el(svg, 'rect', { x: X(0), y: tp, width: Z - X(0), height: B - tp, fill: '#fdf3f4' }); el(svg, 'rect', { x: A, y: tp, width: Z - A, height: B - tp, fill: 'none', stroke: 'var(--ln)' });
    el(svg, 'line', { x1: X(0), x2: X(0), y1: tp, y2: B, stroke: '#8b99ab' }); el(svg, 'line', { x1: A, x2: Z, y1: Y(0), y2: Y(0), stroke: '#8b99ab' });
    const q = { 'font-size': sm ? 12.5 : 13.5, 'font-weight': 800, fill: '#33445b' };
    T(A + 2, tp - 9, '파는데 오름', 'start', q); T(Z - 2, tp - 9, '사면서 오름', 'end', q); T(A + 2, B + 17, '팔면서 약함', 'start', q); T(Z - 2, B + 17, '사는데 덜 오름', 'end', q);
    const ticks = (a, b) => { const r = (b - a) / (sm ? 4 : 7), m = 10 ** Math.floor(Math.log10(r)), k = [1, 2, 5, 10].map(z => z * m).find(z => z >= r), o = []; for (let v = Math.ceil(a / k) * k; v <= b; v += k) o.push(+v.toFixed(6)); return [o, k]; };
    { const [a, k] = ticks(...dx); for (const v of a) { el(svg, 'line', { x1: X(v), x2: X(v), y1: B, y2: B + 4, stroke: '#8b99ab' }); if (X(v) > (sm ? 86 : 100) && X(v) < W - (sm ? 102 : 115)) T(X(v), B + 17, pc(v, k < 1 ? 1 : 0), 'middle'); } }
    const yt = []; { const [b, h] = ticks(...dy); for (const v of b) if (Math.abs(v) > 1e-9 && Y(v) > tp + 12 && Y(v) < B - 8) { T(A + 4, Y(v) + 4, pc(v, h < 1 ? 1 : 0, '%p'), 'start', { 'font-size': 10.5 }); yt.push([A, Y(v) - 6, A + 40, Y(v) + 6]); } }
    T(W / 2, H - 6, '외국인 ' + st.n + '일 순매수 ÷ 거래대금 (%)', 'middle');
    const big = L.slice().sort((a, b) => b.t - a.t);
    for (const s of big) {
      const k = s.f5 >= 0 ? 'var(--b)' : 'var(--s)', on = s === cur, ring = s.score >= PASS;
      const g = el(svg, 'circle', { class: 'd', cx: X(s.x), cy: Y(s.y), r: rad(s), fill: k, 'fill-opacity': on ? .5 : .2, stroke: ring ? 'var(--nv)' : k, 'stroke-width': on || ring ? 2.3 : 1.2 });
      el(g, 'title', {}, s.name + ' · 외국인 ' + pc(s.x) + ' · 주가 ' + pc(s.ret)); g.onclick = () => pick(s.c);
    }
    if (cur) {
      const pts = [...cur.path, [cur.x, cur.y]].filter(Boolean).map(p => [X(p[0]), Y(p[1])]), end = pts.at(-1);
      if (pts.length > 1) {
        el(svg, 'polyline', { points: pts.map(p => p.join(',')).join(' '), fill: 'none', stroke: 'var(--nv)', 'stroke-width': 1.6, 'stroke-dasharray': '4 3', 'pointer-events': 'none' });
        pts.slice(0, -1).forEach((p, k) => el(svg, 'circle', { cx: p[0], cy: p[1], r: k ? 2.4 : 3.6, fill: 'var(--nv)', 'pointer-events': 'none' }));
        if (cur.path[0] && Math.hypot(pts[0][0] - end[0], pts[0][1] - end[1]) > 30) { const r = pts[0][0] > W - 60; T(pts[0][0] + (r ? -7 : 7), pts[0][1] + 13, '4주 전', r ? 'end' : 'start', { 'pointer-events': 'none', fill: 'var(--nv)', stroke: '#fff', 'stroke-width': 3, 'paint-order': 'stroke' }); }
      }
    }
    // Names: selected first, then extremes and heavy traders, then everyone who still fits.
    const by = (k, d) => L.slice().sort((a, b) => d * (b[k] - a[k])).slice(0, 3), order = [...new Set([cur, ...big.slice(0, 4), ...by('x', 1), ...by('y', 1), ...by('x', -1), ...by('y', -1), ...big.filter(s => s.score >= PASS), ...big].filter(Boolean))];
    const used = yt.slice(), fs = sm ? 11 : 12.5, dots = L.map(s => [X(s.x), Y(s.y), rad(s), s]);
    const spots = r => [[r + 4, 4, 'start'], [-r - 4, 4, 'end'], [0, -r - 5, 'middle'], [0, r + 13, 'middle'], [r, -r, 'start'], [-r, r + 9, 'end'], [r, r + 9, 'start'], [-r, -r, 'end']];
    for (const s of order) {
      const ox = s.x < dx[0] || s.x > dx[1], oy = s.y < dy[0] || s.y > dy[1], t = s.name + (ox ? ' (' + pc(s.x, 0) + ')' : '') + (oy ? ' (' + pc(s.y, 0, '%p') + ')' : '');
      const w = [...t].reduce((a, ch) => a + (ch.charCodeAt(0) > 255 ? fs : fs * .62), 0), r = rad(s), x = X(s.x), y = Y(s.y);
      // First look for a spot clear of every circle, then accept covering an edge but never a centre.
      for (const [a, b, k, clear] of [...spots(r).map(p => [...p, true]), ...spots(r)]) {
        const x0 = x + a - (k === 'end' ? w : k === 'middle' ? w / 2 : 0), bx = [x0 - 1, y + b - fs, x0 + w + 1, y + b + 3];
        if (bx[0] < A + 1 || bx[2] > Z - 1 || bx[1] < tp || bx[3] > B || used.some(p => bx[0] < p[2] && bx[2] > p[0] && bx[1] < p[3] && bx[3] > p[1])) continue;
        const near = clear ? .85 : 0, hits = d => d[3] !== s && Math.hypot(d[0] - Math.max(bx[0], Math.min(bx[2], d[0])), d[1] - Math.max(bx[1], Math.min(bx[3], d[1]))) < Math.max(3, d[2] * near);
        if ((clear || s !== cur) && dots.some(hits)) continue;
        used.push(bx);
        T(x + a, y + b, t, k, { 'font-size': fs, fill: 'var(--tx)', 'font-weight': s === cur ? 850 : 600, 'pointer-events': 'none', stroke: '#fff', 'stroke-width': 3, 'stroke-opacity': .8, 'paint-order': 'stroke' });
        break;
      }
    }
  }

  function side() {
    const s = L.find(o => o.c === sel), other = s && s.main !== st.sector && D.sectors[s.main];
    info.innerHTML = s ? '<b>' + esc(s.name) + '</b> &nbsp;외국인 <span class="' + cl(s.f) + '">' + won(s.f) + '</span> (' + pc(s.x) + '), 기관 <span class="' + cl(s.i) + '">' + won(s.i) + '</span>, 주가 ' + pc(s.ret) + ' (섹터 대비 ' + pc(s.y, 1, '%p') + ') · ' + flow(s) + (s.score == null ? '' : ' · Fundamental ' + s.score.toFixed(1) + '점') + (other ? ' · 대표 업종 ' + esc(other.l) : '') + (opt.onOpen ? ' <button type="button" class="ssm-n l" data-open>종목 상세분석 ›</button>' : '') : '표시할 종목이 없습니다.';
    const Q = [['파는데 오름', o => o.x <= 0 && o.y > 0], ['사면서 오름', o => o.x > 0 && o.y > 0], ['팔면서 약함', o => o.x <= 0 && o.y <= 0], ['사는데 덜 오름', o => o.x > 0 && o.y <= 0]];
    quad.innerHTML = Q.map(([t, f], k) => { const a = L.filter(f).sort((p, q) => k % 2 ? q.x - p.x : p.x - q.x), m = open.has(k) || a.length <= 13 ? a.length : 12; return '<div><h4>' + t + ' <small>' + a.length + '개</small></h4>' + a.slice(0, m).map(o => '<button type="button" class="ssm-n' + (o.c === sel ? ' on' : '') + '" data-c="' + o.c + '">' + esc(o.name) + '</button>').join('') + (a.length > m ? '<button type="button" class="ssm-n l" data-q="' + k + '">외 ' + (a.length - m) + '개</button>' : '') + (a.length ? '' : '<small>해당 없음</small>') + '</div>'; }).join('');
    root.querySelectorAll('.ssm-seg button').forEach(b => b.setAttribute('aria-pressed', +b.dataset.p === st.n));
  }

  const render = () => { build(); $('body').hidden = false; side(); draw(); };
  function pick(c) { sel = c; picked = true; side(); draw(); }
  root.addEventListener('click', e => {
    const b = e.target.closest('button'); if (!b) return;
    if (b.dataset.p) { st.n = +b.dataset.p; if (D && D.sectors[st.sector]) render(); }
    else if (b.dataset.c) pick(b.dataset.c);
    else if (b.dataset.q) { open.add(+b.dataset.q); side(); }
    else if ('open' in b.dataset) opt.onOpen(sel);
  });
  new ResizeObserver(() => { if (!$('body').hidden && svg.clientWidth && svg.clientWidth !== width) draw(); }).observe(root);

  return {
    async set(next) {
      const id = ++seq;
      if (next.sector !== st.sector) { sel = null; picked = false; open.clear(); }
      st = { ...st, codes: null, label: null, ...next };
      root.querySelector('h3').textContent = (st.label || '섹터') + ' · 종목 포지셔닝맵';
      if (!D) $('note').textContent = '종목 수급을 불러오는 중입니다.';
      const d = D || await load();
      if (id !== seq) return;
      if (!d || !d.sectors[st.sector]) { $('body').hidden = true; $('meta').textContent = ''; $('note').textContent = d ? '이 섹터는 종목 수급 자료가 없습니다.' : '종목 수급을 불러오지 못했습니다. 잠시 후 새로고침해 주세요.'; return; }
      D = d; render();
    },
  };
}
window.SectorStockMap = { create };
})();
