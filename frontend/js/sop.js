// Freyja — S&OP (Manufacturing > S&OP) and the chart helper the planning screens share.
// Monthly review per product family (part category): history, orders, demand plan, supply plan, projected
// inventory, financials, rough-cut capacity; scenarios side by side; the decision log.

// ── one chart helper: bars and lines over the same labels, ONE axis (no dual scale) ──
// series: [{ name, kind: 'bar'|'line', color, values: [num|null], dash, stack }]
function planChart(labels, series, opts = {}) {
  const W = opts.width || Math.max(560, labels.length * 52), H = opts.height || 230, L = 46, R = 10, T = 12, B = 26;
  const vals = series.flatMap(s => s.values.filter(v => v != null));
  const stacks = {};
  series.filter(s => s.kind === 'bar' && s.stack).forEach(s => s.values.forEach((v, i) => { stacks[s.stack + i] = (stacks[s.stack + i] || 0) + (v || 0); }));
  const max = Math.max(1, ...vals, ...Object.values(stacks), ...(opts.cap || [])), min = Math.min(0, ...vals);
  const top = max * 1.1, bot = min < 0 ? min * 1.1 : 0;
  const n = labels.length, cw = (W - L - R) / n;
  const y = v => T + (top - v) / (top - bot) * (H - T - B);
  const x = i => L + i * cw + cw / 2;
  const fmt = v => Math.abs(v) >= 1000 ? (v / 1000).toFixed(v >= 10000 ? 0 : 1) + 'k' : (Math.round(v * 10) / 10).toString();
  let g = '';
  // recessive grid: 4 lines
  for (let k = 0; k <= 4; k++) {
    const v = bot + (top - bot) * k / 4;
    g += `<line x1="${L}" x2="${W - R}" y1="${y(v)}" y2="${y(v)}" stroke="#d9d6d0" stroke-width="1"/>` +
         `<text x="${L - 6}" y="${y(v) + 4}" font-size="10" text-anchor="end" fill="#52514e">${fmt(v)}</text>`;
  }
  if (bot < 0) g += `<line x1="${L}" x2="${W - R}" y1="${y(0)}" y2="${y(0)}" stroke="#888" stroke-width="1"/>`;
  if (opts.mark != null) g += `<rect x="${L + opts.mark * cw}" y="${T}" width="${cw}" height="${H - T - B}" fill="#000" opacity="0.05"/>`;
  const bars = series.filter(s => s.kind === 'bar');
  const groups = [...new Set(bars.map(s => s.stack || s.name))];
  const bw = Math.min(26, (cw - 6) / Math.max(1, groups.length));
  const base = {};
  bars.forEach(s => {
    const gi = groups.indexOf(s.stack || s.name);
    s.values.forEach((v, i) => {
      if (!v) return;
      const k = (s.stack || s.name) + i, b0 = base[k] || 0;
      const x0 = x(i) - groups.length * bw / 2 + gi * bw + 1;
      const y1 = y(b0 + v), y0 = y(b0);
      g += `<rect x="${x0}" y="${Math.min(y0, y1)}" width="${bw - 2}" height="${Math.max(1, Math.abs(y0 - y1) - (b0 ? 2 : 0))}" rx="3" fill="${s.color}">
              <title>${esc(s.name)} — ${esc(labels[i])}: ${qtyFmt(Math.round(v * 100) / 100)}</title></rect>`;
      base[k] = b0 + v;
    });
  });
  series.filter(s => s.kind === 'line').forEach(s => {
    let d = '', pen = false;
    s.values.forEach((v, i) => { if (v == null) { pen = false; return; } d += `${pen ? 'L' : 'M'}${x(i)},${y(v)}`; pen = true; });
    g += `<path d="${d}" fill="none" stroke="${s.color}" stroke-width="2"${s.dash ? ' stroke-dasharray="5 4"' : ''}/>`;
    s.values.forEach((v, i) => {
      if (v == null) return;
      g += `<circle cx="${x(i)}" cy="${y(v)}" r="4" fill="${s.color}" stroke="#fcfcfb" stroke-width="2"><title>${esc(s.name)} — ${esc(labels[i])}: ${qtyFmt(Math.round(v * 100) / 100)}</title></circle>`;
    });
  });
  if (opts.cap) {      // capacity: a step line per period, in ink (not a series colour)
    opts.cap.forEach((v, i) => { g += `<line x1="${L + i * cw + 2}" x2="${L + (i + 1) * cw - 2}" y1="${y(v)}" y2="${y(v)}" stroke="#0b0b0b" stroke-width="2"><title>Hours available — ${esc(labels[i])}: ${qtyFmt(v)}</title></line>`; });
  }
  labels.forEach((l, i) => { if (n <= 26 || i % 2 === 0) g += `<text x="${x(i)}" y="${H - 8}" font-size="10" text-anchor="middle" fill="#52514e">${esc(l)}</text>`; });
  const legend = series.map(s => `<span style="display:inline-flex; align-items:center; gap:5px; margin-right:14px;">
      ${s.kind === 'bar' ? `<span style="width:12px; height:12px; border-radius:3px; background:${s.color};"></span>`
                         : `<span style="width:18px; height:0; border-top:2px ${s.dash ? 'dashed' : 'solid'} ${s.color};"></span>`}${esc(s.name)}</span>`).join('')
    + (opts.cap ? '<span style="display:inline-flex; align-items:center; gap:5px;"><span style="width:18px; border-top:2px solid #0b0b0b;"></span>Hours available</span>' : '');
  return `<div style="background:#fcfcfb; border-radius:6px; padding:8px; overflow-x:auto;">
    <svg viewBox="0 0 ${W} ${H}" style="width:100%; min-width:${Math.min(W, 520)}px; height:auto; display:block;" role="img" aria-label="${esc(opts.title || 'chart')}">${g}</svg>
    <div style="font-size:12px; color:#52514e; margin-top:4px;">${legend}</div></div>`;
}

const SOP_C = { hist: '#8a8f98', orders: '#1f6fb2', dem: '#e07b00', sup: '#2a9d8f', inv: '#7b4fa0' };
let SOP = { scn: null, scns: [], fam: null, fams: [], data: null, tab: 'review' };
const sopMon = ym => { const [y, m] = ym.split('-'); return ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'][+m - 1] + ' ' + y.slice(2); };

async function goToSop() {
  showScreen('screen-sop');
  const sel = document.getElementById('sop-loc');
  if (!sel.options.length) {
    try { if (!MO_LOCS.length) MO_LOCS = (await api('/locations')).filter(l => l.fown && ['WH', 'PL'].includes(l.type)); } catch (e) { /* all */ }
    sel.innerHTML = '<option value="">Every location</option>' + MO_LOCS.map(l => `<option value="${l.id}">${esc(l.full)} — ${esc(l.name)}</option>`).join('');
  }
  await sopScenarios();
  await sopFamilies();
}

async function sopScenarios(keep) {
  try { SOP.scns = await api('/sop/scenarios'); } catch (e) { setMsg('sop-msg', esc(e.message), 'err'); return; }
  if (!keep || !SOP.scns.some(s => s.id === SOP.scn)) SOP.scn = (SOP.scns.find(s => s.fbase) || SOP.scns[0] || {}).id;
  document.getElementById('sop-scn').innerHTML = SOP.scns.map(s =>
    `<option value="${s.id}" ${s.id === SOP.scn ? 'selected' : ''}>${esc(s.name)}${s.fbase ? ' ★ official' : ''}</option>`).join('');
  const s = SOP.scns.find(x => x.id === SOP.scn) || {};
  document.getElementById('sop-scn-note').textContent = s.note || '';
  document.getElementById('sop-official').style.display = !s.fbase && can('SOP', 3) ? '' : 'none';
  document.getElementById('sop-del-scn').style.display = !s.fbase && can('SOP', 2) ? '' : 'none';
  document.querySelectorAll('.sop-w').forEach(e => e.style.display = can('SOP', 2) ? '' : 'none');
}

function sopPickScn(v) { SOP.scn = Number(v); sopScenarios(true); sopTab(SOP.tab); }

async function sopFamilies() {
  const loc = document.getElementById('sop-loc').value;
  try { SOP.fams = await api('/sop/families' + (loc ? '?loc_id=' + loc : '')); } catch (e) { setMsg('sop-msg', esc(e.message), 'err'); return; }
  if (!SOP.fams.some(f => f.fam === SOP.fam)) SOP.fam = SOP.fams.length ? SOP.fams[0].fam : null;
  renderSopFams();
  sopTab(SOP.tab);
}

function renderSopFams() {
  document.getElementById('sop-fams').innerHTML = SOP.fams.map((f, i) => `<tr style="cursor:pointer;${f.fam === SOP.fam ? ' outline:2px solid var(--orange);' : ''}"
      onclick="sopPickFam(${i})">
      <td><b>${f.fam ? esc(f.fam) : '<i>no family</i>'}</b></td><td class="num">${f.nparts}</td><td class="num">${f.nmade || ''}</td>
      <td class="num">${qtyFmt(f.sold12)}</td><td class="num">${f.orders ? qtyFmt(f.orders) : ''}</td><td class="num">${qtyFmt(f.stock)}</td>
      <td>${f.nplan ? '<span class="flag flag-cheap">planned</span>' : ''}</td></tr>`).join('')
    || '<tr><td colspan="7" class="empty-msg">No family yet — give your parts a category (Parts info) to group them.</td></tr>';
}

function sopPickFam(i) { SOP.fam = SOP.fams[i].fam; renderSopFams(); sopTab('review'); }

function sopTab(name) {
  SOP.tab = name;
  ['review', 'rccp', 'compare', 'decisions'].forEach(n => {
    document.getElementById('sop-tab-btn-' + n).classList.toggle('active', n === name);
    document.getElementById('sop-tab-' + n).classList.toggle('active', n === name);
  });
  document.getElementById('sop-fam-box').style.display = name === 'review' ? '' : 'none';
  ({ review: sopReview, rccp: sopRccp, compare: sopCompareSetup, decisions: sopDecisions })[name]();
}

// ── Review of one family ──
async function sopReview() {
  if (SOP.fam == null) { document.getElementById('sop-review').innerHTML = ''; return; }
  const loc = document.getElementById('sop-loc').value;
  const q = new URLSearchParams({ fam: SOP.fam, sops: SOP.scn });
  if (loc) q.set('loc_id', loc);
  try { SOP.data = await api('/sop/review?' + q); } catch (e) { setMsg('sop-msg', esc(e.message), 'err'); return; }
  renderSopReview();
}

function renderSopReview() {
  const d = SOP.data, rows = d.rows, edit = can('SOP', 2);
  const labels = rows.map(r => sopMon(r.ym)), cur = esc(d.cur || ''), ci = rows.findIndex(r => r.current);
  const chart = planChart(labels, [
    { name: 'Sold (history)', kind: 'bar', color: SOP_C.hist, values: rows.map(r => r.past || r.current ? r.sales_q : null) },
    { name: 'Customer orders', kind: 'bar', color: SOP_C.orders, values: rows.map(r => r.past ? null : r.orders_q) },
    { name: 'Demand used', kind: 'line', color: SOP_C.dem, values: rows.map(r => r.past ? null : r.dem_used) },
    { name: 'Supply used', kind: 'line', color: SOP_C.sup, values: rows.map(r => r.past ? null : r.sup_used), dash: true },
    { name: 'Projected inventory', kind: 'line', color: SOP_C.inv, values: rows.map(r => r.past ? null : r.inv_q) },
  ], { mark: ci, title: 'Family plan, units' });
  const n = v => v ? qtyFmt(Math.round(v * 100) / 100) : '';
  const m = v => v == null ? '' : num(v, 0);
  const th = rows.map(r => `<th class="num" style="${r.current ? 'background:#ffe9c7;' : ''}">${sopMon(r.ym)}</th>`).join('');
  const line = (label, f, cls = '') => `<tr class="${cls}"><td class="nowrap"><b>${label}</b></td>${rows.map(r => `<td class="num">${f(r)}</td>`).join('')}</tr>`;
  const inp = (key) => r => r.past ? '' : `<input class="cell-input edit num sop-in" data-ym="${r.ym}" data-k="${key}" type="number" min="0" step="any"
        style="width:68px;" value="${r[key] ?? ''}" ${edit ? '' : 'disabled'}>`;
  document.getElementById('sop-review').innerHTML = `
    <div style="display:flex; gap:18px; flex-wrap:wrap; margin:4px 0 10px;">
      <span><b>${d.fam ? esc(d.fam) : 'No family'}</b> — ${d.parts} part(s), ${d.made} made</span>
      <span>Stock <b>${qtyFmt(d.stock_q)}</b> (${num(d.stock_v, 0)} ${cur})</span>
      <span>Sold last 12 months <b>${qtyFmt(d.sales_12)}</b></span>
      <span>Avg price <b>${d.price == null ? '—' : num(d.price)}</b> · avg cost <b>${d.unit_cost == null ? '—' : num(d.unit_cost)}</b> ${cur}</span></div>
    ${chart}
    <div style="overflow-x:auto; margin-top:10px;"><table class="stock-table" data-plain style="min-width:1200px;">
      <thead><tr><th>Units</th>${th}</tr></thead><tbody>
      ${line('Sold', r => r.past || r.current ? n(r.sales_q) : '')}
      ${line('Made', r => r.past || r.current ? n(r.made_q) : '')}
      ${line('Bought', r => r.past || r.current ? n(r.bought_q) : '')}
      ${line('Customer orders', r => r.past ? '' : n(r.orders_q))}
      ${line('Open supply (POs, MOs)', r => r.past ? '' : n(r.open_sup))}
      ${line('Demand plan', inp('dem'))}
      ${line('Supply plan', inp('sup'))}
      ${line('Demand used', r => r.past ? '' : n(r.dem_used))}
      ${line('Supply used', r => r.past ? '' : n(r.sup_used))}
      ${line('Projected inventory', r => r.past ? '' : `<span style="${r.inv_q < 0 ? 'color:#c62828; font-weight:700;' : ''}">${qtyFmt(r.inv_q)}</span>`)}
      <tr><td colspan="${rows.length + 1}" style="background:#f3efe9;"><b>${cur}</b></td></tr>
      ${line('Revenue', r => r.past ? (r.sales_q ? m(r.sales_v) : '') : m(r.rev))}
      ${line('Margin', r => r.past ? (r.sales_v ? m(r.sales_v - r.cogs) : '') : m(r.margin))}
      ${line('Inventory value', r => r.past ? '' : m(r.inv_v))}
      </tbody></table></div>
    ${edit ? `<div class="field-row" style="align-items:center; gap:8px; margin-top:8px; flex-wrap:wrap;">
      <span>Start the demand plan from</span>
      <button class="act-btn small" onclick="sopFill('dem', 'avg3')">last 3 months average</button>
      <button class="act-btn small" onclick="sopFill('dem', 'ly')">same month last year</button>
      <button class="act-btn small" onclick="sopFill('dem', 'orders')">the orders</button>
      <span style="margin-left:10px;">Supply plan</span>
      <button class="act-btn small" onclick="sopFill('sup', 'chase')">= demand (chase)</button>
      <button class="act-btn small" onclick="sopFill('sup', 'level')">level (same every month)</button>
      <button class="act-btn primary" style="margin-left:auto;" onclick="sopSave()">Save the plan</button></div>` : ''}
    <div class="hint">Demand used = the demand plan, never less than the customer orders already booked (empty plan = the orders).
      Supply used = the supply plan (empty = the purchase and manufacturing orders already open). The current month counts what was
      already sold and made. Revenue at the average selling price of the last 12 months, cost and inventory at today's average cost.</div>
    <h4 style="margin:14px 0 4px;">Rough-cut capacity of this family</h4>
    ${d.rccp.length ? `<table class="stock-table" data-plain><thead><tr><th>Resource</th><th class="num">h / unit</th>
        ${rows.filter(r => !r.past).map(r => `<th class="num">${sopMon(r.ym)}</th>`).join('')}</tr></thead><tbody>
      ${d.rccp.map(t => `<tr><td><b>${esc(t.code)}</b> <span class="hint" style="margin:0;">${t.kind === 'ccn' ? 'cost centre' : 'labour'}</span></td>
        <td class="num">${qtyFmt(t.hpu)}</td>${t.load.map((l, i) => `<td class="num" style="background:${capColour(l, t.cap[i])};"
          title="this family ${qtyFmt(l)} h of ${qtyFmt(t.cap[i])} h available (other families: Rough-cut capacity tab)">${l ? qtyFmt(Math.round(l)) : ''}</td>`).join('')}</tr>`).join('')}
      </tbody></table>` : '<div class="hint">No made part with a routing in this family — nothing to load.</div>'}`;
}

function sopFill(what, how) {
  const rows = SOP.data.rows, past = rows.filter(r => r.past), fut = rows.filter(r => !r.past);
  const set = (ym, v) => { const i = document.querySelector(`.sop-in[data-ym="${ym}"][data-k="${what}"]`); if (i) i.value = v == null ? '' : Math.round(v * 100) / 100; };
  if (what === 'dem') {
    const last3 = past.slice(-3), avg = last3.length ? last3.reduce((a, r) => a + r.sales_q, 0) / last3.length : 0;
    fut.forEach(r => {
      const ly = rows.find(x => x.ym === (+r.ym.slice(0, 4) - 1) + r.ym.slice(4));
      set(r.ym, how === 'avg3' ? avg : how === 'ly' ? (ly ? ly.sales_q : 0) : r.orders_q);
    });
  } else {
    const dem = fut.map(r => { const i = document.querySelector(`.sop-in[data-ym="${r.ym}"][data-k="dem"]`); return i && i.value !== '' ? +i.value : r.dem_used; });
    const lvl = dem.reduce((a, b) => a + b, 0) / (dem.length || 1);
    fut.forEach((r, k) => set(r.ym, how === 'chase' ? dem[k] : lvl));
  }
  setMsg('sop-msg', 'Filled — adjust it, then Save the plan.', 'ok');
}

async function sopSave() {
  const byYm = {};
  document.querySelectorAll('.sop-in').forEach(i => {
    const r = byYm[i.dataset.ym] = byYm[i.dataset.ym] || { ym: i.dataset.ym };
    r[i.dataset.k] = i.value === '' ? null : parseFloat(i.value);
  });
  SOP.data.rows.forEach(r => { if (byYm[r.ym]) byYm[r.ym].note = r.note; });
  try { await api('/sop/plan', 'PUT', { sops: SOP.scn, fam: SOP.fam, rows: Object.values(byYm) });
        await sopReview(); setMsg('sop-msg', 'Plan saved.', 'ok'); }
  catch (e) { setMsg('sop-msg', esc(e.message), 'err'); }
}

// ── Rough-cut capacity, every family ──
async function sopRccp() {
  const loc = document.getElementById('sop-loc').value;
  let d;
  try { d = await api(`/sop/rccp?sops=${SOP.scn}${loc ? '&loc_id=' + loc : ''}`); } catch (e) { setMsg('sop-msg', esc(e.message), 'err'); return; }
  const labels = d.months.map(sopMon);
  const rows = d.rows.filter(t => t.load.some(x => x) || t.over.length);
  document.getElementById('sop-rccp').innerHTML = (rows.length ? rows : d.rows.slice(0, 0)).map(t => `
    <div style="margin-bottom:16px;">
      <h4 style="margin:0 0 4px;">${esc(t.code)} — ${esc(t.name)} <span class="hint" style="margin:0;">${t.kind === 'ccn' ? 'cost centre' : 'labour type'}</span>
        ${t.over.length ? `<span class="flag flag-over">over in ${t.over.length} month(s)</span>` : ''}</h4>
      ${planChart(labels, [{ name: 'Load from the supply plan', kind: 'bar', color: SOP_C.orders, values: t.load }], { cap: t.cap, height: 190, title: t.code })}
      <table class="stock-table" data-plain style="margin-top:4px;"><thead><tr><th>Family</th><th class="num">h / unit</th>${labels.map(l => `<th class="num">${l}</th>`).join('')}</tr></thead><tbody>
        ${t.fams.map(f => `<tr><td>${f.fam ? esc(f.fam) : '<i>no family</i>'}</td><td class="num">${qtyFmt(f.hpu)}</td>${f.load.map(x => `<td class="num">${x ? qtyFmt(Math.round(x)) : ''}</td>`).join('')}</tr>`).join('')}
        <tr style="font-weight:700;"><td>Load / available</td><td></td>${t.load.map((l, i) => `<td class="num" style="background:${capColour(l, t.cap[i])};">${t.pct[i] == null ? '' : (t.pct[i] === 999 ? '∞' : t.pct[i] + '%')}</td>`).join('')}</tr>
      </tbody></table></div>`).join('')
    || '<div class="hint">No load: no supply plan (or open order) on a family with made parts and routings.</div>';
}

// ── Scenarios side by side ──
function sopCompareSetup() {
  document.getElementById('sop-cmp-pick').innerHTML = SOP.scns.map(s => `<label style="margin-right:14px;"><input type="checkbox" class="sop-cmp"
      value="${s.id}" ${s.fbase || s.id === SOP.scn ? 'checked' : ''}> ${esc(s.name)}${s.fbase ? ' ★' : ''}</label>`).join('');
  sopCompare();
}

async function sopCompare() {
  const ids = [...document.querySelectorAll('.sop-cmp:checked')].map(i => i.value).slice(0, 4);
  if (!ids.length) { document.getElementById('sop-cmp').innerHTML = ''; return; }
  const loc = document.getElementById('sop-loc').value;
  let d;
  try { d = await api(`/sop/compare?ids=${ids.join(',')}${loc ? '&loc_id=' + loc : ''}`); } catch (e) { setMsg('sop-msg', esc(e.message), 'err'); return; }
  const labels = d.months.map(sopMon), cols = [SOP_C.orders, SOP_C.dem, SOP_C.sup, SOP_C.inv];
  const chart = (key, title) => `<h4 style="margin:12px 0 4px;">${title}</h4>` +
    planChart(labels, d.scenarios.map((s, i) => ({ name: s.name, kind: 'line', color: cols[i], values: s.totals[key] || [] })), { height: 180, title });
  const sum = a => (a || []).reduce((x, y) => x + y, 0);
  document.getElementById('sop-cmp').innerHTML = `
    <table class="stock-table" data-plain><thead><tr><th>Scenario</th><th class="num">Demand (units)</th><th class="num">Supply (units)</th>
      <th class="num">Revenue ${esc(d.cur || '')}</th><th class="num">Margin</th><th class="num">Inventory value at the end</th><th>Capacity overloads</th></tr></thead><tbody>
      ${d.scenarios.map(s => `<tr><td><b>${esc(s.name)}</b>${s.fbase ? ' ★' : ''}</td><td class="num">${qtyFmt(Math.round(sum(s.totals.dem)))}</td>
        <td class="num">${qtyFmt(Math.round(sum(s.totals.sup)))}</td><td class="num">${num(sum(s.totals.rev), 0)}</td><td class="num">${num(sum(s.totals.margin), 0)}</td>
        <td class="num">${num((s.totals.inv_v || []).slice(-1)[0] || 0, 0)}</td>
        <td>${s.overloads.map(o => `<span class="flag flag-over">${esc(o.code)} ${o.months.map(sopMon).join(', ')}</span>`).join(' ') || 'none'}</td></tr>`).join('')}
    </tbody></table>
    ${chart('rev', 'Revenue per month')}${chart('inv_v', 'Inventory value at the end of each month')}`;
}

async function sopNewScenario() {
  const name = document.getElementById('sop-new-name').value.trim();
  if (!name) { setMsg('sop-msg', 'Name the new scenario.', 'err'); return; }
  try { const s = await api('/sop/scenarios', 'POST', { name, copy_from: SOP.scn }); SOP.scn = s.id;
        document.getElementById('sop-new-name').value = ''; await sopScenarios(true); sopTab(SOP.tab);
        setMsg('sop-msg', `${esc(s.name)} created as a copy — change its plans, then compare.`, 'ok'); }
  catch (e) { setMsg('sop-msg', esc(e.message), 'err'); }
}

async function sopMakeOfficial() {
  try { await api(`/sop/scenarios/${SOP.scn}`, 'PATCH', { fbase: true }); await sopScenarios(true); setMsg('sop-msg', 'This scenario is now the official plan.', 'ok'); }
  catch (e) { setMsg('sop-msg', esc(e.message), 'err'); }
}

async function sopDeleteScenario() {
  try { await api(`/sop/scenarios/${SOP.scn}`, 'DELETE'); SOP.scn = null; await sopScenarios(); sopTab(SOP.tab); setMsg('sop-msg', 'Scenario deleted.', 'ok'); }
  catch (e) { setMsg('sop-msg', esc(e.message), 'err'); }
}

// ── Decision log ──
async function sopDecisions() {
  const st = document.getElementById('sop-dec-stat').value;
  let rows;
  try { rows = await api('/sop/decisions?stat=' + st); } catch (e) { setMsg('sop-msg', esc(e.message), 'err'); return; }
  const edit = can('SOP', 2);
  document.getElementById('sop-dec-fam').innerHTML = '<option value="__ALL__">Every family</option>' +
    SOP.fams.map(f => `<option value="${esc(f.fam)}" ${f.fam === SOP.fam ? 'selected' : ''}>${f.fam ? esc(f.fam) : 'no family'}</option>`).join('');
  document.getElementById('sop-dec-body').innerHTML = rows.map(d => `<tr${d.stat !== 'OPEN' ? ' style="opacity:.6;"' : ''}>
      <td>${sopMon(d.ym)}</td><td>${d.fam == null ? '<i>all</i>' : (d.fam ? esc(d.fam) : '<i>no family</i>')}</td><td>${esc(d.txt)}</td>
      <td>${esc(d.owner || '')}</td><td>${d.due ? bomDay(d.due) : ''}${d.stat === 'OPEN' && d.due && d.due < todayIso() ? ' <span class="flag flag-late">overdue</span>' : ''}</td>
      <td>${esc(d.scn_name || '')}</td><td>${esc(d.cre_code || '')}</td>
      <td>${edit ? `<select class="cell-input" onchange="sopDecStat(${d.id}, this.value)">${['OPEN', 'DONE', 'DROPPED'].map(s =>
          `<option value="${s}" ${s === d.stat ? 'selected' : ''}>${{ OPEN: 'Open', DONE: 'Done', DROPPED: 'Dropped' }[s]}</option>`).join('')}</select>` : d.stat}</td></tr>`).join('')
    || '<tr><td colspan="8" class="empty-msg">No decision.</td></tr>';
}

async function sopAddDecision() {
  const v = id => document.getElementById(id).value;
  const fam = v('sop-dec-fam');
  try { await api('/sop/decisions', 'POST', { txt: v('sop-dec-txt'), owner: v('sop-dec-owner'), due: v('sop-dec-due') || null,
                                                fam: fam === '__ALL__' ? null : fam, sops: SOP.scn });
        ['sop-dec-txt', 'sop-dec-owner', 'sop-dec-due'].forEach(id => document.getElementById(id).value = '');
        sopDecisions(); setMsg('sop-msg', 'Decision logged.', 'ok'); }
  catch (e) { setMsg('sop-msg', esc(e.message), 'err'); }
}

async function sopDecStat(id, stat) {
  try { await api(`/sop/decisions/${id}`, 'PATCH', { stat }); sopDecisions(); } catch (e) { setMsg('sop-msg', esc(e.message), 'err'); }
}
