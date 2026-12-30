// Freyja — reports
// The list (standard + own + shared), the designer, the run dialog (what the
// report asks, totals yes/no, graph yes/no), the result with its graph, Excel
// and print. The server builds and runs the query; nothing here touches SQL.

let RPT_SOURCES = [];      // [{code, name, des, dom, params, allowed, cols:[{code,label,type}]}]
let RPT_LIST = [];         // saved reports
let RPT_BUILDS = '';       // what the configured parts are called here (Bike); empty: there are none
let RPT_EDIT = null;       // {id|null, name, des, fshr, def}
let RPT_RUN = null;        // {id|null, def|null, name} — what the run dialog runs
let RPT_LAST = null;       // {body, result, graph} — the result on screen

const RPT_NUM = new Set(['qty', 'amt', 'num', 'int']);
const RPT_OPS = [['=', '='], ['<>', 'is not'], ['<', '<'], ['<=', '≤'], ['>', '>'], ['>=', '≥'],
                 ['like', 'like'], ['in', 'in list'], ['empty', 'is empty'], ['notempty', 'is not empty']];
const RPT_AGGS = [['', '—'], ['sum', 'sum'], ['avg', 'average'], ['min', 'min'], ['max', 'max'], ['count', 'count']];

function rptSource(code) { return RPT_SOURCES.find(s => s.code === code); }
function rptCol(src, code) { const s = rptSource(src); return s ? s.cols.find(c => c.code === code) : null; }

async function goToReports() {
  showScreen('screen-rpt');
  rptShow('list');
  try {
    if (!RPT_SOURCES.length) RPT_SOURCES = await api('/reports/sources');
    RPT_LIST = await api('/reports');
    renderReportList();
    setMsg('rpt-msg', '');
    if (!RPT_BUILDS && can('SAL', 1) && (await api('/models')).length) {
      RPT_BUILDS = 'Configured parts';
      try { RPT_BUILDS = (await api('/settings'))['opt.name'] || RPT_BUILDS; } catch (e) { /* the plain name */ }
    }
  } catch (e) { setMsg('rpt-msg', esc(e.message), 'err'); }
  document.getElementById('rpt-new-btn').style.display = can('RPT', 2) ? '' : 'none';
}

function rptShow(view) {
  for (const v of ['list', 'edit', 'result'])
    document.getElementById(`rpt-${v}-view`).style.display = v === view ? '' : 'none';
}

function renderReportList() {
  const q = document.getElementById('rpt-find').value.trim().toLowerCase();
  const me = ME ? ME.id : null;
  const rows = RPT_LIST.filter(r => !q || r.name.toLowerCase().includes(q) || (r.des || '').toLowerCase().includes(q));
  document.getElementById('rpt-tbody').innerHTML = rows.map(r => {
    const kind = r.fstd ? '<span class="rpt-kind std">Standard</span>'
      : `<span class="rpt-kind">${r.fshr ? 'Shared' : 'Private'}</span>${r.cre_code ? ' <span class="hint">' + esc(r.cre_code) + '</span>' : ''}`;
    const mine = !r.fstd && (r.cre === me || can('RPT', 3));
    const btns = r.allowed
      ? `<button class="act-btn small primary" onclick="event.stopPropagation(); runSaved(${r.id})">Run</button>
         ${can('RPT', 2) ? `<button class="act-btn small" onclick="event.stopPropagation(); copyReport(${r.id})">Copy</button>` : ''}
         ${mine && can('RPT', 2) ? `<button class="act-btn small" onclick="event.stopPropagation(); editReport(${r.id})">Edit</button>
           <button class="act-btn small" onclick="event.stopPropagation(); if (armed(this)) deleteReport(${r.id})">Delete</button>` : ''}`
      : '<span class="hint">no access to this data</span>';
    return `<tr ${r.allowed ? `style="cursor:pointer;" onclick="runSaved(${r.id})"` : ''}>
      <td><b>${esc(r.name)}</b></td><td class="hint" style="margin:0;">${esc(r.des || '')}</td>
      <td>${esc(r.src_name)}</td><td>${kind}</td><td class="nowrap">${btns}</td></tr>`;
  }).join('') || '<tr><td colspan="5" class="empty-msg">No report matches.</td></tr>';
}

// ─────────────────────────── designer ───────────────────────────

function newReport() {
  const first = RPT_SOURCES.find(s => s.allowed);
  if (!first) { setMsg('rpt-msg', 'You have access to no data to report on', 'err'); return; }
  openReportEditor({ id: null, name: '', des: '', fshr: 1,
    def: { src: first.code, cols: [], filters: [], group: [], aggs: {}, sort: [], params: {} } });
}

function editReport(id) {
  const r = RPT_LIST.find(x => x.id === id);
  openReportEditor({ id: r.id, name: r.name, des: r.des || '', fshr: r.fshr, def: JSON.parse(JSON.stringify(r.def)) });
}

async function copyReport(id) {
  try {
    const c = await api(`/reports/${id}/copy`, 'POST');
    RPT_LIST = await api('/reports');
    renderReportList();
    editReport(c.id);
    setMsg('rpt-edit-msg', 'Copied — adapt it and save.', 'ok');
  } catch (e) { setMsg('rpt-msg', esc(e.message), 'err'); }
}

async function deleteReport(id) {
  try {
    await api(`/reports/${id}`, 'DELETE');
    RPT_LIST = await api('/reports');
    renderReportList();
    setMsg('rpt-msg', 'Report deleted.', 'ok');
  } catch (e) { setMsg('rpt-msg', esc(e.message), 'err'); }
}

function openReportEditor(r) {
  RPT_EDIT = r;
  document.getElementById('rpt-name').value = r.name;
  document.getElementById('rpt-des').value = r.des;
  document.getElementById('rpt-shr').checked = !!r.fshr;
  document.getElementById('rpt-src').innerHTML = RPT_SOURCES.filter(s => s.allowed)
    .map(s => `<option value="${s.code}" ${s.code === r.def.src ? 'selected' : ''}>${esc(s.name)}</option>`).join('');
  setMsg('rpt-edit-msg', '');
  renderReportEditor();
  rptShow('edit');
}

function onReportSourceChange() {
  const src = document.getElementById('rpt-src').value;
  if (RPT_EDIT.def.cols.length && !confirmSourceChange()) {
    document.getElementById('rpt-src').value = RPT_EDIT.def.src; return;
  }
  RPT_EDIT.def = { src, cols: [], filters: [], group: [], aggs: {}, sort: [], params: {} };
  renderReportEditor();
}
function confirmSourceChange() {
  // No browser dialogs: a second click on the select confirms (message shown first).
  if (RPT_EDIT._srcWarned) { RPT_EDIT._srcWarned = false; return true; }
  RPT_EDIT._srcWarned = true;
  setMsg('rpt-edit-msg', 'Changing the data empties the columns and filters — pick it again to confirm.', 'warn');
  return false;
}

function renderReportEditor() {
  const d = RPT_EDIT.def, src = rptSource(d.src);
  document.getElementById('rpt-src-des').textContent = src ? src.des : '';
  // source parameters (at a date)
  document.getElementById('rpt-params').innerHTML = (src.params || []).map(p => `
    <div class="field-row"><div class="field"><label>${esc(p.label)}</label>
      <input type="text" class="searchable" style="max-width:160px;" value="${esc(d.params[p.code] ?? p.default ?? '')}"
             oninput="RPT_EDIT.def.params['${p.code}'] = this.value"></div>
      <span class="hint">default value — asked every time the report is run</span></div>`).join('');
  // available
  document.getElementById('rpt-avail').innerHTML = src.cols.map(c =>
    `<div class="${d.cols.includes(c.code) ? 'used' : ''}" onclick="addReportCol('${c.code}')">
       <span>${esc(c.label)}</span><span class="rpt-type">${RPT_NUM.has(c.type) ? '123' : c.type === 'dat' || c.type === 'dtm' ? 'date' : 'abc'}</span></div>`).join('');
  // chosen
  document.getElementById('rpt-chosen').innerHTML = d.cols.map((code, i) => {
    const c = rptCol(d.src, code), grouped = d.group.includes(code);
    const aggs = RPT_AGGS.filter(([a]) => !a || RPT_NUM.has(c.type) || ['min', 'max', 'count'].includes(a));
    return `<tr><td>${esc(c.label)}</td>
      <td style="text-align:center;"><input type="checkbox" ${grouped ? 'checked' : ''} onchange="toggleReportGroup('${code}', this.checked)"></td>
      <td><select class="cell-input edit" ${grouped ? 'disabled' : ''} onchange="setReportAgg('${code}', this.value)">
        ${aggs.map(([a, l]) => `<option value="${a}" ${(d.aggs[code] || '') === a ? 'selected' : ''}>${l}</option>`).join('')}
      </select></td>
      <td class="nowrap"><button class="act-btn small" onclick="moveReportCol(${i}, -1)" ${i ? '' : 'disabled'}>↑</button>
        <button class="act-btn small" onclick="moveReportCol(${i}, 1)" ${i < d.cols.length - 1 ? '' : 'disabled'}>↓</button>
        <button class="act-btn small" onclick="removeReportCol(${i})">✕</button></td></tr>`;
  }).join('') || '<tr><td colspan="4" class="empty-msg">Click the columns you want on the left.</td></tr>';
  // filters
  const colOpts = sel => src.cols.map(c => `<option value="${c.code}" ${c.code === sel ? 'selected' : ''}>${esc(c.label)}</option>`).join('');
  document.getElementById('rpt-filters').innerHTML = d.filters.map((f, i) => `<tr>
      <td><select class="cell-input edit" onchange="RPT_EDIT.def.filters[${i}].col = this.value">${colOpts(f.col)}</select></td>
      <td><select class="cell-input edit" onchange="RPT_EDIT.def.filters[${i}].op = this.value; renderReportEditor()">
        ${RPT_OPS.map(([o, l]) => `<option value="${o}" ${o === f.op ? 'selected' : ''}>${l}</option>`).join('')}</select></td>
      <td>${['empty', 'notempty'].includes(f.op) ? '' : `<input class="cell-input edit" value="${esc(f.val ?? '')}"
             oninput="RPT_EDIT.def.filters[${i}].val = this.value">`}</td>
      <td style="text-align:center;">${['empty', 'notempty'].includes(f.op) ? '' : `<input type="checkbox" ${f.ask ? 'checked' : ''}
             onchange="RPT_EDIT.def.filters[${i}].ask = this.checked">`}</td>
      <td><input class="cell-input edit" value="${esc(f.label ?? '')}" placeholder="shown when asked"
             oninput="RPT_EDIT.def.filters[${i}].label = this.value"></td>
      <td><button class="act-btn small" onclick="RPT_EDIT.def.filters.splice(${i}, 1); renderReportEditor()">✕</button></td></tr>`).join('')
    || '<tr><td colspan="6" class="empty-msg">No filter: every row of the data.</td></tr>';
  // sort: two levels
  const s = d.sort.concat([{}, {}]).slice(0, 2);
  document.getElementById('rpt-sort').innerHTML = s.map((x, i) => `
    <div class="field"><label>${i ? 'then by' : 'Sort by'}</label>
      <select class="searchable" onchange="setReportSort(${i}, this.value, null)"><option value="">—</option>${colOpts(x.col)}</select>
      <select class="searchable" style="max-width:130px;" onchange="setReportSort(${i}, null, this.value)">
        <option value="asc" ${x.dir !== 'desc' ? 'selected' : ''}>A → Z, 1 → 9</option>
        <option value="desc" ${x.dir === 'desc' ? 'selected' : ''}>Z → A, 9 → 1</option></select></div>`).join('');
}

function addReportFilter() {
  const d = RPT_EDIT.def, src = rptSource(d.src);
  d.filters.push({ col: (d.cols[0] || src.cols[0].code), op: '=', val: '', ask: false, label: '' });
  renderReportEditor();
}

function addReportCol(code) {
  const d = RPT_EDIT.def;
  if (d.cols.includes(code)) return;
  d.cols.push(code);
  if (d.group.length) {
    const c = rptCol(d.src, code);
    d.aggs[code] = RPT_NUM.has(c.type) ? 'sum' : 'count';
  }
  renderReportEditor();
}
function removeReportCol(i) {
  const d = RPT_EDIT.def, code = d.cols[i];
  d.cols.splice(i, 1);
  d.group = d.group.filter(g => g !== code);
  delete d.aggs[code];
  renderReportEditor();
}
function moveReportCol(i, dir) {
  const c = RPT_EDIT.def.cols;
  [c[i], c[i + dir]] = [c[i + dir], c[i]];
  renderReportEditor();
}
function toggleReportGroup(code, on) {
  const d = RPT_EDIT.def;
  if (on) {
    if (!d.group.includes(code)) d.group.push(code);
    delete d.aggs[code];
    // every other column needs a total now: a sensible one by default
    for (const c of d.cols) if (!d.group.includes(c) && !d.aggs[c]) {
      const m = rptCol(d.src, c);
      d.aggs[c] = RPT_NUM.has(m.type) ? 'sum' : 'count';
    }
  } else {
    d.group = d.group.filter(g => g !== code);
    if (!d.group.length) d.aggs = {};
  }
  renderReportEditor();
}
function setReportAgg(code, a) {
  if (a) RPT_EDIT.def.aggs[code] = a; else delete RPT_EDIT.def.aggs[code];
}
function setReportSort(i, col, dir) {
  const s = RPT_EDIT.def.sort;
  while (s.length <= i) s.push({ col: '', dir: 'asc' });
  if (col !== null) s[i].col = col;
  if (dir !== null) s[i].dir = dir;
  RPT_EDIT.def.sort = s.filter(x => x.col);
}

function readReportEditor() {
  RPT_EDIT.name = document.getElementById('rpt-name').value.trim();
  RPT_EDIT.des = document.getElementById('rpt-des').value.trim();
  RPT_EDIT.fshr = document.getElementById('rpt-shr').checked ? 1 : 0;
  const d = RPT_EDIT.def;
  d.filters = d.filters.filter(f => f.col);
  return d;
}

async function saveReport() {
  const d = readReportEditor();
  if (!RPT_EDIT.name) { setMsg('rpt-edit-msg', 'Give the report a name', 'err'); return; }
  const body = { name: RPT_EDIT.name, des: RPT_EDIT.des, fshr: RPT_EDIT.fshr, definition: d };
  try {
    const r = RPT_EDIT.id ? await api(`/reports/${RPT_EDIT.id}`, 'PATCH', body) : await api('/reports', 'POST', body);
    RPT_EDIT.id = r.id;
    RPT_LIST = await api('/reports');
    renderReportList();
    setMsg('rpt-edit-msg', 'Saved.', 'ok');
  } catch (e) { setMsg('rpt-edit-msg', esc(e.message), 'err'); }
}

function closeReportEditor() { RPT_EDIT = null; rptShow('list'); renderReportList(); }

function previewReport() {
  const d = readReportEditor();
  openRunDialog({ id: null, def: JSON.parse(JSON.stringify(d)), name: RPT_EDIT.name || 'New report (not saved)' });
}

// ─────────────────────────── run ───────────────────────────

function runSaved(id) {
  const r = RPT_LIST.find(x => x.id === id);
  openRunDialog({ id: r.id, def: r.def, name: r.name });
}

function openRunDialog(run) {
  RPT_RUN = run;
  const d = run.def, src = rptSource(d.src);
  document.getElementById('rpt-run-title').textContent = run.name;
  const asks = [];
  for (const p of (src.params || []))
    asks.push(`<div class="rpt-ask"><label>${esc(p.label)}</label>
      <input type="text" data-param="${p.code}" value="${esc(run.params?.[p.code] ?? d.params?.[p.code] ?? p.default ?? '')}"></div>`);
  d.filters.forEach((f, i) => {
    if (!f.ask) return;
    const c = rptCol(d.src, f.col);
    const op = (RPT_OPS.find(o => o[0] === f.op) || [f.op, f.op])[1];
    asks.push(`<div class="rpt-ask"><label>${esc(f.label || (c.label + ' ' + op))}</label>
      <input type="text" data-answer="${i}" value="${esc(run.answers?.[i] ?? f.val ?? '')}"
             placeholder="${c.type === 'dat' || c.type === 'dtm' ? 'YYYY-MM-DD, today, today-30, som' : 'empty = all'}"></div>`);
  });
  if (src.cols.some(c => c.code === 'sku') && RPT_BUILDS)
    asks.push(`<div class="rpt-ask"><label><input type="checkbox" id="rpt-run-builds" ${run.builds ? 'checked' : ''}> ${esc(RPT_BUILDS)} only, no other part</label></div>`);
  document.getElementById('rpt-run-asks').innerHTML = asks.length
    ? '<div class="rpt-run-asks">' + asks.join('') + '</div>' : '<p class="hint">Nothing to ask — it runs as it is.</p>';
  // graph: along a text / date column, the value of a number column
  const cols = d.cols.map(code => ({ code, ...rptCol(d.src, code), agg: d.aggs[code] }));
  const xs = cols.filter(c => !RPT_NUM.has(c.type) || d.group.includes(c.code));
  const ys = cols.filter(c => (RPT_NUM.has(c.type) || c.agg === 'count') && !d.group.includes(c.code));
  document.getElementById('rpt-run-gx').innerHTML = xs.map(c => `<option value="${c.code}">${esc(c.label)}</option>`).join('');
  document.getElementById('rpt-run-gy').innerHTML = ys.map(c => `<option value="${c.code}">${esc(c.label)}</option>`).join('');
  const canGraph = xs.length && ys.length;
  const g = document.getElementById('rpt-run-graph');
  g.disabled = !canGraph;
  g.parentElement.title = canGraph ? '' : 'A graph needs a text or date column and a number column';
  if (!canGraph) g.checked = false;
  if (run.graph) { g.checked = true; document.getElementById('rpt-run-gtype').value = run.graph.type;
    document.getElementById('rpt-run-gx').value = run.graph.x; document.getElementById('rpt-run-gy').value = run.graph.y; }
  onRunGraphToggle();
  setMsg('rpt-run-msg', '');
  document.getElementById('rpt-run-modal').classList.add('active');
  const first = document.querySelector('#rpt-run-asks input');
  if (first) setTimeout(() => first.focus(), 50);
}

function onRunGraphToggle() {
  document.getElementById('rpt-run-graph-opts').style.display =
    document.getElementById('rpt-run-graph').checked ? '' : 'none';
}
function closeRunDialog() { document.getElementById('rpt-run-modal').classList.remove('active'); }

document.getElementById('rpt-run-modal').addEventListener('keydown', e => {
  if (e.key === 'Enter' && e.target.tagName === 'INPUT') runReportFromDialog();
  if (e.key === 'Escape') closeRunDialog();
});

async function runReportFromDialog() {
  const run = RPT_RUN;
  run.answers = {}; run.params = {};
  document.querySelectorAll('#rpt-run-asks [data-answer]').forEach(i => run.answers[i.dataset.answer] = i.value.trim());
  document.querySelectorAll('#rpt-run-asks [data-param]').forEach(i => run.params[i.dataset.param] = i.value.trim());
  run.totals = document.getElementById('rpt-run-totals').checked;
  run.graph = document.getElementById('rpt-run-graph').checked
    ? { type: document.getElementById('rpt-run-gtype').value, x: document.getElementById('rpt-run-gx').value,
        y: document.getElementById('rpt-run-gy').value } : null;
  run.builds = !!(document.getElementById('rpt-run-builds') || {}).checked;
  const body = { answers: run.answers, params: run.params, totals: run.totals, builds: run.builds };
  if (run.graph) body.graph = { x: run.graph.x, y: run.graph.y };
  if (run.id) body.id = run.id; else body.definition = run.def;
  const btn = document.getElementById('rpt-run-go');
  btn.disabled = true;
  try {
    const res = await api('/reports/run', 'POST', body);
    closeRunDialog();
    RPT_LAST = { body, result: res, run };
    showReportResult();
  } catch (e) { setMsg('rpt-run-msg', esc(e.message), 'err'); }
  btn.disabled = false;
}

function rptCell(v, type) {
  if (v === null || v === undefined || v === '') return '';
  if (type === 'amt') return Number(v).toLocaleString('en-IE', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  if (type === 'qty' || type === 'num') return qtyFmt(v);
  if (type === 'int') return Number(v).toLocaleString('en-IE', { maximumFractionDigits: 0 });
  if (type === 'dtm') return esc(utcLocal(v));
  return esc(v);
}

function showReportResult() {
  const { result: r, run } = RPT_LAST;
  document.getElementById('rpt-res-title').textContent = run.name;
  const asked = Object.entries(run.params || {}).concat(Object.entries(run.answers || {}))
    .filter(([, v]) => v).map(([, v]) => v).concat(run.builds ? [`${RPT_BUILDS} only`] : []);
  const n = x => Number(x).toLocaleString('en-IE');
  document.getElementById('rpt-res-sub').innerHTML = esc(`${n(r.count)} line(s)`) +
    (r.more ? ` — <b>the first ${n(r.shown)} are shown, Excel has all ${n(r.count)}</b>` : '') +
    (r.more && r.totals ? ' (totals and graph count every line)' : '') +
    esc(asked.length ? ' · ' + asked.join(' · ') : '');
  const num = c => RPT_NUM.has(c.type);
  const head = '<thead><tr>' + r.columns.map(c => `<th class="${num(c) ? 'n' : ''}">${esc(c.label)}</th>`).join('') + '</tr></thead>';
  const body = '<tbody>' + (r.rows.map(row => '<tr>' + row.map((v, i) =>
    `<td class="${num(r.columns[i]) ? 'n' : ''}">${rptCell(v, r.columns[i].type)}</td>`).join('') + '</tr>').join('')
    || `<tr><td colspan="${r.columns.length}" class="empty-msg">No line.</td></tr>`) + '</tbody>';
  const foot = r.totals ? '<tfoot><tr>' + r.totals.map((v, i) =>
    `<td class="${num(r.columns[i]) ? 'n' : ''}">${i === 0 && v === null ? 'Total' : rptCell(v, r.columns[i].type)}</td>`).join('') + '</tr></tfoot>' : '';
  document.getElementById('rpt-res-table').innerHTML = head + body + foot;
  document.getElementById('rpt-chart').innerHTML = run.graph ? reportChart(r, run.graph) : '';
  setMsg('rpt-res-msg', '');
  rptShow('result');
}

function reportBack() { rptShow(RPT_EDIT ? 'edit' : 'list'); }

// A plain SVG graph: bars or a line, one value along one column. Rows with the
// same label are added up (e.g. a month appearing for several suppliers).
function reportChart(r, g) {
  const xi = r.columns.findIndex(c => c.code === g.x), yi = r.columns.findIndex(c => c.code === g.y);
  if (xi < 0 || yi < 0) return '';
  // Worked out by the server on every line, not only those on screen.
  let pts = (r.graph || []).map(([k, v]) => [k === null ? '—' : String(k), Number(v) || 0]);
  const cut = pts.length > 60;
  if (cut) pts = pts.slice(0, 60);
  if (!pts.length) return '';
  const W = 1100, H = 380, L = 80, R = 20, T = 30, B = 90;
  const max = Math.max(0, ...pts.map(p => p[1])), min = Math.min(0, ...pts.map(p => p[1]));
  const span = (max - min) || 1;
  const y = v => T + (H - T - B) * (1 - (v - min) / span);
  const step = (W - L - R) / pts.length;
  const fmt = v => Math.abs(v) >= 1e9 ? (v / 1e9).toFixed(1) + 'B' : Math.abs(v) >= 1e6 ? (v / 1e6).toFixed(1) + 'M' : Math.abs(v) >= 1e3 ? (v / 1e3).toFixed(1) + 'k'
    : Number(v.toFixed(2)).toString();
  let s = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(r.columns[yi].label)} by ${esc(r.columns[xi].label)}">`;
  s += `<text x="${L}" y="18" font-size="13" fill="currentColor">${esc(r.columns[yi].label)} by ${esc(r.columns[xi].label)}${cut ? ' (first 60)' : ''}</text>`;
  for (let k = 0; k <= 4; k++) {                          // grid
    const v = min + span * k / 4, yy = y(v);
    s += `<line x1="${L}" x2="${W - R}" y1="${yy}" y2="${yy}" stroke="#ccc" stroke-width="1"/>`;
    s += `<text x="${L - 6}" y="${yy + 4}" font-size="11" text-anchor="end" fill="#777">${fmt(v)}</text>`;
  }
  const lbl = (k, i) => {
    const x = L + step * i + step / 2, t = k.length > 14 ? k.slice(0, 13) + '…' : k;
    return `<text x="${x}" y="${H - B + 14}" font-size="11" fill="#555" text-anchor="end"
      transform="rotate(-40 ${x} ${H - B + 14})"><title>${esc(k)}</title>${esc(t)}</text>`;
  };
  if (g.type === 'line') {
    const path = pts.map(([, v], i) => `${i ? 'L' : 'M'}${L + step * i + step / 2},${y(v)}`).join(' ');
    s += `<path d="${path}" fill="none" stroke="var(--orange)" stroke-width="2.5"/>`;
    pts.forEach(([k, v], i) => {
      s += `<circle cx="${L + step * i + step / 2}" cy="${y(v)}" r="3.5" fill="var(--orange)"><title>${esc(k)}: ${fmt(v)}</title></circle>`;
      s += lbl(k, i);
    });
  } else {
    const bw = Math.min(70, Math.max(2, step * 0.7));
    pts.forEach(([k, v], i) => {
      const x = L + step * i + (step - bw) / 2, y0 = y(0), yv = y(v);
      s += `<rect x="${x}" y="${Math.min(y0, yv)}" width="${bw}" height="${Math.max(1, Math.abs(y0 - yv))}"
        fill="var(--orange)" rx="2"><title>${esc(k)}: ${fmt(v)}</title></rect>`;
      s += lbl(k, i);
    });
  }
  s += `<line x1="${L}" x2="${W - R}" y1="${y(0)}" y2="${y(0)}" stroke="#555" stroke-width="1"/>`;
  return s + '</svg>';
}

async function exportReport() {
  if (!RPT_LAST) return;
  try {
    const res = await fetch(`${API}/reports/xlsx`, { method: 'POST',
      headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(RPT_LAST.body) });
    if (!res.ok) {
      let m = 'Export failed'; try { m = (await res.json()).detail || m; } catch (e) { /* */ }
      throw new Error(m);
    }
    const blob = await res.blob();
    const cd = res.headers.get('Content-Disposition') || '';
    const m = cd.match(/filename="([^"]+)"/);
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = m ? m[1] : 'report.xlsx';
    document.body.appendChild(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 2000);
  } catch (e) { setMsg('rpt-res-msg', esc(e.message), 'err'); }
}

function printReport() {
  if (!RPT_LAST) return;
  const w = window.open('', '_blank');
  if (!w) { setMsg('rpt-res-msg', 'The browser blocked the print window — allow pop-ups for this site', 'err'); return; }
  const title = esc(RPT_LAST.run.name);
  w.document.write(`<!doctype html><html><head><meta charset="utf-8"><title>${title}</title><style>
    body { font-family: Arial, sans-serif; font-size: 11px; margin: 16px; color: #000; }
    h2 { margin: 0 0 4px; font-size: 16px; } .sub { color: #555; margin-bottom: 10px; }
    table { border-collapse: collapse; width: 100%; } th, td { border: 1px solid #999; padding: 3px 5px; text-align: left; }
    th { background: #dde8f0; } .n { text-align: right; white-space: nowrap; } tfoot td { font-weight: bold; background: #eee; }
    svg { width: 100%; height: auto; margin-bottom: 10px; } :root { --orange: #c1560e; }
    </style></head><body><h2>${title}</h2><div class="sub">${esc(document.getElementById('rpt-res-sub').textContent)}
    · printed ${new Date().toLocaleString('en-IE')}</div>${document.getElementById('rpt-chart').innerHTML}
    <table>${document.getElementById('rpt-res-table').innerHTML}</table></body></html>`);
  w.document.close();
  w.focus();
  setTimeout(() => w.print(), 300);
}
