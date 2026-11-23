// Freyja — manufacturer price files (pricefile.py).
// Purchase > Price files: pick the supplier, drop their file, map the columns
// once (kept for next time), check, then import. Big moves are held for a look.

const PF = { file: null, fields: [], head: null, check: null, filter: 'all' };

async function goToPriceFiles() {
  showScreen('screen-pfile');
  await ensureSupplierList();
  if (!PF.fields.length) {
    try { PF.fields = await api('/price-files/fields'); } catch (e) { PF.fields = []; }
  }
  if (!document.getElementById('pf-dfrom').value) document.getElementById('pf-dfrom').value = todayIso();
}

function pfReset(keepFile) {
  PF.check = null;
  document.getElementById('pf-result').style.display = 'none';
  if (!keepFile) { PF.head = null; document.getElementById('pf-map-box').style.display = 'none'; }
}

async function pfSupplier() {
  const sup = document.getElementById('pf-sup').value.trim();
  pfReset(true);
  document.getElementById('pf-layout-note').innerHTML = '';
  if (!sup) return;
  try {
    const r = await api(`/price-files/layout/${enc(sup)}`);
    const l = r.layout;
    document.getElementById('pf-layout-note').innerHTML = l
      ? `Layout of <b>${esc(r.name)}</b> saved${l.upd ? ' (last used ' + esc(utcLocal(l.upd)) + ')' : ''} — their columns are matched by name.`
      : `First file from <b>${esc(r.name)}</b>: map the columns below, the layout is kept for the next one.`;
    if (l) {
      document.getElementById('pf-hrow').value = l.hrow || 1;
      document.getElementById('pf-tolp').value = l.tolp ?? 20;
      document.getElementById('pf-cur').value = l.cur || '';
      document.getElementById('pf-fnew').checked = !!l.fnew;
    }
    if (PF.file) await pfHeaders();
  } catch (e) { setMsg('pf-msg', esc(e.message), 'err'); }
}

function pfFile() {
  const f = document.getElementById('pf-file').files[0];
  pfReset();
  PF.file = null;
  if (!f) return;
  if (f.size > 40 * 1024 * 1024) { setMsg('pf-msg', 'File too big (40 MB max) — split it', 'err'); return; }
  const reader = new FileReader();
  reader.onload = () => {
    const s = reader.result;
    PF.file = { filename: f.name, content: s.slice(s.indexOf(',') + 1) };
    setMsg('pf-msg', '');
    pfHeaders();
  };
  reader.readAsDataURL(f);
}

async function pfHeaders() {
  const sup = document.getElementById('pf-sup').value.trim();
  if (!PF.file) return;
  if (!sup) { setMsg('pf-msg', 'Pick the supplier first.', 'err'); return; }
  pfReset(true);
  try {
    PF.head = await api('/price-files/headers', 'POST', Object.assign({ supplier: sup,
      hrow: parseInt(document.getElementById('pf-hrow').value, 10) || 1 }, PF.file));
  } catch (e) { setMsg('pf-msg', esc(e.message), 'err'); return; }
  const h = PF.head;
  document.getElementById('pf-map').innerHTML = PF.fields.map(f => `
    <div class="field" style="max-width:210px;"><label title="${esc(f.help || '')}">${esc(f.label)}${f.required ? ' *' : ''}</label>
      <select class="searchable pf-col" data-f="${esc(f.code)}">
        <option value="">${f.required ? '— pick a column —' : '(not in the file)'}</option>
        ${h.columns.map(c => `<option value="${esc(c)}" ${h.map[f.code] === c ? 'selected' : ''}>${esc(c)}</option>`).join('')}
      </select></div>`).join('');
  document.getElementById('pf-sample').innerHTML = `<table class="stock-table" data-plain style="font-size:12px;">
    <thead><tr>${h.header.map(c => `<th>${esc(c ?? '')}</th>`).join('')}</tr></thead>
    <tbody>${h.sample.map(r => `<tr>${h.header.map((_, i) => `<td>${esc(r[i] ?? '')}</td>`).join('')}</tr>`).join('')}</tbody></table>
    <div class="hint" style="margin:2px 0 0;">${Number(h.lines).toLocaleString('en-IE')} line(s) under the headers — the first 5 above.</div>`;
  document.getElementById('pf-map-box').style.display = '';
  setMsg('pf-msg', h.saved ? 'Columns matched from the saved layout — check them, then Check the file.' : '');
}

function pfBody(extra) {
  const map = {};
  document.querySelectorAll('.pf-col').forEach(s => { if (s.value) map[s.dataset.f] = s.value; });
  const v = id => document.getElementById(id).value.trim();
  return Object.assign({
    supplier: v('pf-sup'), hrow: parseInt(v('pf-hrow'), 10) || 1, map,
    cur: v('pf-cur') || null, dfrom: v('pf-dfrom') || null,
    tolp: v('pf-tolp') === '' ? null : parseFloat(v('pf-tolp')),
    fnew: document.getElementById('pf-fnew').checked,
  }, PF.file, extra || {});
}

async function pfCheck() {
  if (!PF.file) return;
  setMsg('pf-msg', 'Checking every line…', '');
  try { PF.check = await api('/price-files/check', 'POST', pfBody()); }
  catch (e) { setMsg('pf-msg', esc(e.message), 'err'); return; }
  setMsg('pf-msg', '');
  const c = PF.check.counts, n = x => Number(x).toLocaleString('en-IE');
  const box = (cls, v, label) => v ? `<div class="${cls}"><b>${n(v)}</b>${label}</div>` : '';
  document.getElementById('pf-counts').innerHTML = `<div><b>${n(PF.check.total)}</b>lines read</div>` +
    box('ok', c.new, 'first price') + box('', c.up, 'up') + box('', c.down, 'down') + box('', c.update, 'other change') +
    box('ok', c.create, 'new parts') + box('', c.same, 'unchanged') + box('err', c.held, `held (± ${PF.check.settings.tolp}%)`) +
    box('err', c.error, 'in error');
  const f = [['all', 'All'], ['held', 'Held'], ['chg', 'Changes'], ['create', 'New parts'], ['error', 'Errors']];
  document.getElementById('pf-flt').innerHTML = f.map(([k, l]) =>
    `<button class="act-btn small pf-flt" data-f="${k}" onclick="pfFilter('${k}')">${l}</button>`).join(' ');
  document.getElementById('pf-accept').checked = false;
  document.getElementById('pf-err-btn').style.display = c.error || c.held ? '' : 'none';
  document.getElementById('pf-result').style.display = '';
  pfRunLabel();
  pfFilter(c.held ? 'held' : c.error ? 'error' : 'all');
}

function pfRunLabel() {
  if (!PF.check) return;
  const c = PF.check.counts;
  const todo = c.new + c.up + c.down + c.update + c.create + (document.getElementById('pf-accept').checked ? c.held : 0);
  const b = document.getElementById('pf-run-btn');
  b.disabled = !todo;
  b.textContent = todo ? `Import ${Number(todo).toLocaleString('en-IE')} price(s)` : 'Nothing to import';
}

const PF_ACT = { new: 'first price', up: 'up', down: 'down', update: 'change', same: 'unchanged', held: 'HELD',
                 create: 'new part', error: 'error' };

function pfFilter(f) {
  PF.filter = f;
  document.querySelectorAll('.pf-flt').forEach(b => b.classList.toggle('primary', b.dataset.f === f));
  const r = PF.check;
  let lines = f === 'error' ? r.errors : r.lines.filter(l =>
    f === 'all' || l.action === f || (f === 'chg' && ['up', 'down', 'update'].includes(l.action)));
  if (f === 'all') lines = r.errors.concat(r.lines).sort((a, b) => a.row - b.row);
  document.getElementById('pf-lines').innerHTML = lines.slice(0, 1000).map(l => `<tr>
      <td>${l.row}</td><td>${esc(l.their)}</td><td>${l.sku ? `<b>${esc(l.sku)}</b>` : ''}</td>
      <td class="imp-act-${l.action === 'held' || l.action === 'error' ? 'error' : l.action === 'create' || l.action === 'new' ? 'new' : 'update'}">${PF_ACT[l.action] || l.action}</td>
      <td class="num">${l.old !== null && l.old !== undefined ? num(l.old, 4) : ''}</td>
      <td class="num">${l.new !== null && l.new !== undefined ? num(l.new, 4) : ''}</td>
      <td class="num">${l.pct !== null && l.pct !== undefined ? (l.pct > 0 ? '+' : '') + l.pct + '%' : ''}</td>
      <td>${esc(l.cur || '')}</td>
      <td>${esc(l.detail || '')}${l.note ? ` <span class="hint" style="margin:0;">${esc(l.note)}</span>` : ''}</td></tr>`).join('')
    || '<tr><td colspan="9" class="empty-msg">No line.</td></tr>';
}

async function pfRun() {
  if (!PF.check) return;
  const btn = document.getElementById('pf-run-btn');
  btn.disabled = true;
  setMsg('pf-msg', 'Importing…', '');
  try {
    const r = await api('/price-files/run', 'POST', pfBody({ accept_held: document.getElementById('pf-accept').checked,
      list_prices: document.getElementById('pf-list').checked }));
    const parts = [`${Number(r.written).toLocaleString('en-IE')} price(s) written from ${esc(r.dfrom)}`];
    if (r.created) parts.push(`${r.created} part(s) created`);
    if (r.replacements) parts.push(`${r.replacements} replacement(s) linked`);
    if (r.held_left) parts.push(`${r.held_left} held line(s) left out`);
    if (r.errors) parts.push(`${r.errors} line(s) in error skipped`);
    (r.links_skipped || []).forEach(x => parts.push(`not linked: ${esc(x)}`));
    document.getElementById('pf-result').style.display = 'none';
    PF.check = null;
    setMsg('pf-msg', 'Done — ' + parts.join(' · ') + '. The layout is saved for this supplier.', 'ok');
  } catch (e) { setMsg('pf-msg', esc(e.message), 'err'); btn.disabled = false; }
}

async function pfErrors() {
  await downloadFrom(`${API}/price-files/errors`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(pfBody({ accept_held: document.getElementById('pf-accept').checked })) }, 'pf-msg');
}
