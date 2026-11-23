// Freyja — projects (projects.py): a job followed in money.
// The project is put on lines (sales / quotation / PO lines, manufacturing orders).

let PRJ_OPEN = [];         // open projects, for the line selectors
let PRJ_CUR = null;        // the project open in the detail

async function loadOpenProjects(force) {
  if (PRJ_OPEN.length && !force) return PRJ_OPEN;
  try { PRJ_OPEN = (await api('/projects?stat=OPEN')).projects; } catch (e) { PRJ_OPEN = []; }
  return PRJ_OPEN;
}

// <option>s for a project selector: the open ones (the customer's first), plus the current one even if closed.
function prjOptions(cur, customerCode, blank = 'no project') {
  const list = PRJ_OPEN.filter(p => !p.trd_code || !customerCode || p.trd_code === customerCode);
  const has = !cur || list.some(p => p.num === cur);
  return `<option value="">${blank}</option>` + (has ? '' : `<option value="${esc(cur)}" selected>${esc(cur)}</option>`) +
    list.map(p => `<option value="${esc(p.num)}" ${p.num === cur ? 'selected' : ''}>${esc(p.num)} — ${esc(p.name)}</option>`).join('');
}

// A small selector inside a document line: changes the line's project at once.
function prjLineSelect(cur, customerCode, onchange, enabled) {
  if (!enabled) return cur ? ` <span class="flag flag-cheap" title="Project">${esc(cur)}</span>` : '';
  if (!PRJ_OPEN.length && !cur) return '';
  return ` <select class="prj-sel" title="Project of this line" onchange="${onchange}">${prjOptions(cur, customerCode, '— project —')}</select>`;
}

async function goToProjects(num) {
  showScreen('screen-prj');
  document.querySelectorAll('.prj-w').forEach(e => e.style.display = can('SAL', 2) ? '' : 'none');
  if (num) { await prjOpen(num); return; }
  prjBack();
  await prjList();
}

function prjBack() {
  PRJ_CUR = null;
  document.getElementById('prj-detail').style.display = 'none';
  document.getElementById('prj-listbox').style.display = '';
  setMsg('prj-msg', '');
}

function prjNewToggle(on) {
  document.getElementById('prj-new').style.display = on ? '' : 'none';
  if (on) document.getElementById('prj-n-name').focus();
}

const prjMoney = v => v === null || v === undefined ? '—' : num(v);

async function prjList() {
  const st = document.getElementById('prj-f-stat').value, q = document.getElementById('prj-f-q').value.trim();
  try {
    const r = await api(`/projects?stat=${enc(st)}${q ? '&q=' + enc(q) : ''}`);
    document.getElementById('prj-tbody').innerHTML = r.projects.map(p => {
      const t = p.totals;
      return `<tr style="cursor:pointer;" onclick="prjOpen('${esc(p.num)}')">
        <td><b>${esc(p.num)}</b></td><td>${esc(p.name)}</td><td>${esc(p.trd_code || '')}</td><td>${esc(p.stat)}</td>
        <td class="num">${prjMoney(t.budget)}</td><td class="num">${prjMoney(t.estimate)}</td><td class="num">${prjMoney(t.actual)}</td>
        <td class="num">${prjMoney(t.committed)}</td><td class="num">${prjMoney(t.forecast)}</td>
        <td class="num" style="color:${t.margin < 0 ? '#b00020' : 'inherit'};"><b>${prjMoney(t.margin)}</b>${t.margin_pct !== null ? ` <span class="hint" style="margin:0;">${t.margin_pct}%</span>` : ''}</td>
        <td class="num">${prjMoney(t.invoiced)}</td></tr>`;
    }).join('') || '<tr><td colspan="11" class="empty-msg">No project.</td></tr>';
  } catch (e) { setMsg('prj-msg', esc(e.message), 'err'); }
}

async function prjCreate() {
  const v = id => document.getElementById(id).value.trim();
  try {
    const p = await api('/projects', 'POST', { name: v('prj-n-name'), customer: v('prj-n-cus') || null,
      est: v('prj-n-est') === '' ? null : parseFloat(v('prj-n-est')), dstart: v('prj-n-start') || null,
      dend: v('prj-n-end') || null, note: v('prj-n-note') || null });
    ['prj-n-name', 'prj-n-cus', 'prj-n-est', 'prj-n-start', 'prj-n-end', 'prj-n-note'].forEach(id => document.getElementById(id).value = '');
    prjNewToggle(false);
    await loadOpenProjects(true);
    PRJ_CUR = p; renderPrj();
    setMsg('prj-msg', `${esc(p.num)} created — put it on the lines of its orders (the project selector on each line).`, 'ok');
  } catch (e) { setMsg('prj-msg', esc(e.message), 'err'); }
}

async function prjOpen(num) {
  try { PRJ_CUR = await api(`/projects/${enc(num)}`); renderPrj(); setMsg('prj-msg', ''); }
  catch (e) { setMsg('prj-msg', esc(e.message), 'err'); }
}

function renderPrj() {
  const p = PRJ_CUR, t = p.totals, cur = esc(p.cur || '');
  document.getElementById('prj-listbox').style.display = 'none';
  document.getElementById('prj-detail').style.display = '';
  document.getElementById('prj-title').innerHTML = `${esc(p.num)} — ${esc(p.name)} <span class="hint" style="margin:0;">${esc(p.stat)}` +
    (p.trd_code ? ` · ${esc(p.trd_code)} ${esc(p.trd_name || '')}` : '') + (p.cre_code ? ` · by ${esc(p.cre_code)}` : '') + '</span>';
  const w = can('SAL', 2);
  const set = (id, v) => { const e = document.getElementById(id); e.value = v ?? ''; e.disabled = !w; };
  set('prj-name', p.name); set('prj-cus', p.trd_code); set('prj-est', p.est); set('prj-start', p.dstart); set('prj-end', p.dend); set('prj-note', p.note);
  const acts = [`<button class="act-btn" onclick="printDoc('/print/project/${enc(p.num)}')">Print / PDF</button>`,
    `<button class="act-btn" onclick="prjExcel()">Excel</button>`];
  if (w && p.stat === 'OPEN') {
    acts.push(`<button class="act-btn" onclick="if (armed(this)) prjStat('CLOSED')">Close the project</button>`);
    acts.push(`<button class="act-btn" onclick="if (armed(this)) prjStat('CANCELLED')">Cancel</button>`);
  } else if (w) acts.push(`<button class="act-btn" onclick="prjStat('OPEN')">Reopen</button>`);
  document.getElementById('prj-actions').innerHTML = acts.join(' ');
  const kpi = (k, v, sub, cls = '') => `<div class="prj-kpi ${cls}"><div class="k">${k}</div><div class="v">${v}</div>${sub ? `<div class="s">${sub}</div>` : ''}</div>`;
  const pct = x => x === null || x === undefined ? '' : `${x}%`;
  document.getElementById('prj-kpis').innerHTML = [
    kpi('Budget', prjMoney(t.budget), t.pipeline ? `+ ${num(t.pipeline)} not won yet` : cur),
    kpi('Estimated cost', prjMoney(t.estimate), t.est_margin !== null ? `margin ${num(t.est_margin)} ${pct(t.est_margin_pct)}` : 'not set'),
    kpi('Actual', prjMoney(t.actual), t.spent_pct !== null ? `${t.spent_pct}% of the forecast` : ''),
    kpi('Committed', prjMoney(t.committed), 'ordered / planned, not used yet'),
    kpi('Forecast cost', prjMoney(t.forecast), t.drift !== null ? (t.drift > 0.005 ? `${num(t.drift)} over the estimate` : 'within the estimate') : '',
        t.drift > 0.005 ? 'bad' : ''),
    kpi('Forecast margin', prjMoney(t.margin), pct(t.margin_pct), t.margin < 0 ? 'bad' : 'good'),
    kpi('Invoiced', prjMoney(t.invoiced), `${num(t.to_invoice)} still to invoice`),
  ].join('');
  // budget split: actual · committed · margin left (or overrun)
  const base = Math.max(t.budget, t.forecast, 1);
  const seg = (cls, v, title) => v > 0 ? `<span class="${cls}" style="width:${(v / base * 100).toFixed(2)}%;" title="${title}: ${num(v)}"></span>` : '';
  const rest = t.forecast - t.actual;
  document.getElementById('prj-bar').innerHTML = seg('a', t.actual, 'Actual') + seg('c', rest, 'Still to come (forecast)') +
    (t.budget >= t.forecast ? seg('m', t.budget - t.forecast, 'Margin') : seg('o', t.forecast - t.budget, 'Over the budget'));
  document.getElementById('prj-rows').innerHTML = (p.rows || []).map(r => {
    const open = r.ref ? (r.ref.type === 'PO' ? `goToPurchaseOrders(); openPO(${r.ref.id})`
      : r.ref.type === 'MO' ? `goToMos(${r.ref.id})` : `goToSales('${r.ref.type}'); openSale(${r.ref.id})`) : '';
    const n = v => v ? num(v) : '';
    return `<tr><td>${esc(r.kind)}</td><td>${open ? `<a href="#" onclick="${open}; return false;">${esc(r.doc)}</a>` : esc(r.doc)}</td>
      <td>${r.line ?? ''}</td><td>${esc(r.what)}</td><td class="num">${n(r.budget)}</td><td class="num">${n(r.actual)}</td>
      <td class="num">${n(r.committed)}</td><td class="num">${n(r.pipeline)}</td><td class="num" style="opacity:.7;">${n(r.ordered)}</td><td class="num">${n(r.invoiced)}</td>
      <td><span class="hint" style="margin:0;">${esc(r.note || '')}</span></td></tr>`;
  }).join('') || '<tr><td colspan="11" class="empty-msg">Nothing on this project yet — choose it on order lines.</td></tr>';
}

async function prjSave() {
  const v = id => document.getElementById(id).value.trim();
  const body = { name: v('prj-name'), note: v('prj-note') || null, clear: [] };
  if (v('prj-cus')) body.customer = v('prj-cus'); else body.clear.push('customer');
  if (v('prj-est') === '') body.clear.push('est'); else body.est = parseFloat(v('prj-est'));
  if (v('prj-start')) body.dstart = v('prj-start'); else body.clear.push('dstart');
  if (v('prj-end')) body.dend = v('prj-end'); else body.clear.push('dend');
  if (!body.note) { delete body.note; body.clear.push('note'); }
  try {
    PRJ_CUR = await api(`/projects/${enc(PRJ_CUR.num)}`, 'PATCH', body);
    await loadOpenProjects(true);
    renderPrj(); setMsg('prj-msg', 'Saved.', 'ok');
  } catch (e) { setMsg('prj-msg', esc(e.message), 'err'); }
}

async function prjStat(stat) {
  try {
    PRJ_CUR = await api(`/projects/${enc(PRJ_CUR.num)}`, 'PATCH', { stat });
    await loadOpenProjects(true);
    renderPrj();
  } catch (e) { setMsg('prj-msg', esc(e.message), 'err'); }
}

async function prjExcel() {
  try {
    const res = await fetch(`${API}/projects/${enc(PRJ_CUR.num)}/xlsx`);
    if (!res.ok) { let m = 'Export failed'; try { m = (await res.json()).detail || m; } catch (e) { /* */ } throw new Error(m); }
    const blob = await res.blob();
    const m = (res.headers.get('Content-Disposition') || '').match(/filename="([^"]+)"/);
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = m ? m[1] : 'project.xlsx';
    document.body.appendChild(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 2000);
  } catch (e) { setMsg('prj-msg', esc(e.message), 'err'); }
}
