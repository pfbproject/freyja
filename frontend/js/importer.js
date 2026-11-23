// Freyja — import from Excel (Parameters > Import).
// Pick what to import, download its template, choose the file, check it (the
// server writes nothing), look at new / updates / errors, then import the
// valid lines. The lines in error come back as an Excel file with an Error
// column, to correct and import again.

let IMP_KINDS = [];
let IMP_KIND = null;      // the kind picked
let IMP_FILE = null;      // {filename, content (base64)}
let IMP_CHECK = null;     // the last check
let IMP_FILTER = 'all';
let IMP_WARN = '';

async function loadImportTab() {
  try { IMP_KINDS = await api('/import/kinds'); } catch (e) { IMP_KINDS = []; }
  document.getElementById('imp-kinds').innerHTML = IMP_KINDS.map(k => `
    <div class="imp-kind ${k.allowed ? '' : 'off'} ${IMP_KIND && IMP_KIND.code === k.code ? 'active' : ''}"
         ${k.allowed ? `onclick="pickImportKind('${k.code}')"` : `title="Needs the ${k.dom} permission at level 2"`}>
      <b>${k.order}. ${esc(k.name)}</b><span>${esc(k.help)}</span></div>`).join('');
}

function pickImportKind(code) {
  IMP_KIND = IMP_KINDS.find(k => k.code === code);
  document.querySelectorAll('.imp-kind').forEach(el => el.classList.toggle('active',
    el.querySelector('b').textContent.endsWith(IMP_KIND.name)));
  document.getElementById('imp-panel').style.display = '';
  document.getElementById('imp-title').textContent = IMP_KIND.name;
  document.getElementById('imp-help').textContent = IMP_KIND.help;
  document.getElementById('imp-cols').innerHTML = IMP_KIND.cols.map(c => `<tr>
    <td><b>${esc(c.label)}</b></td><td>${c.required ? 'yes' : ''}</td><td class="hint" style="margin:0;">${esc(c.help || '')}</td></tr>`).join('');
  document.getElementById('imp-opt-par').style.display = code === 'PAR' ? '' : 'none';
  document.getElementById('imp-opt-stk').style.display = code === 'STK' ? '' : 'none';
  resetImportFile();
}

function resetImportFile() {
  IMP_FILE = null; IMP_CHECK = null;
  document.getElementById('imp-file').value = '';
  document.getElementById('imp-check-btn').disabled = true;
  document.getElementById('imp-result').style.display = 'none';
  setMsg('imp-msg', '');
}

async function downloadImportTemplate() {
  if (!IMP_KIND) return;
  await downloadFrom(`${API}/import/${IMP_KIND.code}/template`, { method: 'GET' }, 'imp-msg');
}

function onImportFile() {
  const f = document.getElementById('imp-file').files[0];
  IMP_CHECK = null;
  document.getElementById('imp-result').style.display = 'none';
  if (!f) { IMP_FILE = null; document.getElementById('imp-check-btn').disabled = true; return; }
  if (f.size > 30 * 1024 * 1024) { setMsg('imp-msg', 'File too big (30 MB max) — split it', 'err'); return; }
  const reader = new FileReader();
  reader.onload = () => {
    const s = reader.result;                         // data:...;base64,xxxx
    IMP_FILE = { filename: f.name, content: s.slice(s.indexOf(',') + 1) };
    document.getElementById('imp-check-btn').disabled = false;
    setMsg('imp-msg', `${esc(f.name)} ready — click Check the file.`, '');
  };
  reader.readAsDataURL(f);
}

function importBody() {
  const b = Object.assign({}, IMP_FILE);
  if (IMP_KIND.code === 'PAR') b.create_brands = document.getElementById('imp-create-brands').checked;
  if (IMP_KIND.code === 'STK') {
    b.ddoc = document.getElementById('imp-ddoc').value || null;
    b.note = document.getElementById('imp-note').value;
  }
  return b;
}

async function checkImport() {
  if (!IMP_FILE) return;
  const btn = document.getElementById('imp-check-btn');
  btn.disabled = true;
  setMsg('imp-msg', 'Checking every line…', '');
  try {
    IMP_CHECK = await api(`/import/${IMP_KIND.code}/check`, 'POST', importBody());
    setMsg('imp-msg', '');
    showImportCheck();
  } catch (e) { setMsg('imp-msg', esc(e.message), 'err'); }
  btn.disabled = false;
}

function showImportCheck() {
  const r = IMP_CHECK, c = r.counts, n = x => Number(x).toLocaleString('en-IE');
  const box = (cls, v, label) => v ? `<div class="${cls}"><b>${n(v)}</b>${label}</div>` : '';
  const todo = c.new + c.update + c.add;
  document.getElementById('imp-counts').innerHTML =
    `<div><b>${n(r.total)}</b>lines read</div>` + box('ok', c.new, 'new') + box('', c.update, 'to update') +
    box('ok', c.add, 'to add to stock') + box('', c.same, 'unchanged') + box('err', c.error, 'in error');
  const warn = [];
  if (r.unknown_columns.length) warn.push(`Columns not used: ${r.unknown_columns.map(esc).join(', ')}`);
  if (r.new_brands.length) warn.push(`Brands to create: ${r.new_brands.map(esc).join(', ')}`);
  IMP_WARN = warn.join(' · ');
  const run = document.getElementById('imp-run-btn');
  run.disabled = !todo;
  run.textContent = todo ? `Import ${n(todo)} line(s)` + (c.error ? ` — skip the ${n(c.error)} in error` : '') : 'Nothing to import';
  document.getElementById('imp-err-btn').style.display = c.error ? '' : 'none';
  document.getElementById('imp-result').style.display = '';
  setImportFilter(c.error ? 'error' : 'all');
}

function setImportFilter(f) {
  IMP_FILTER = f;
  document.querySelectorAll('.imp-flt').forEach(b => b.classList.toggle('primary', b.dataset.f === f));
  const r = IMP_CHECK;
  let lines = f === 'error' ? r.errors : r.lines.filter(l => f === 'all' || l.action === f);
  if (f === 'all') lines = r.errors.concat(r.lines).sort((a, b) => a.row - b.row);
  const label = { new: 'new', update: 'update', same: 'unchanged', add: 'add', error: 'error' };
  document.getElementById('imp-lines').innerHTML = lines.slice(0, 1000).map(l => `<tr>
    <td>${l.row}</td><td class="imp-act-${l.action}">${label[l.action]}</td><td>${esc(l.key ?? '')}</td>
    <td>${esc(l.detail || '')}</td></tr>`).join('') || '<tr><td colspan="4" class="empty-msg">No line.</td></tr>';
  const hidden = (f === 'error' ? r.more_errors : Math.max(0, r.total - r.lines.length - r.errors.length));
  document.getElementById('imp-more').innerHTML =
    (hidden ? `${Number(hidden).toLocaleString('en-IE')} more line(s) not listed here — they count all the same. ` : '') + IMP_WARN;
}

async function runImport() {
  if (!IMP_FILE || !IMP_CHECK) return;
  const btn = document.getElementById('imp-run-btn');
  btn.disabled = true;
  setMsg('imp-msg', 'Importing…', '');
  try {
    const r = await api(`/import/${IMP_KIND.code}/run`, 'POST', importBody());
    const n = x => Number(x).toLocaleString('en-IE');
    const parts = [];
    if (r.created) parts.push(`${n(r.created)} created`);
    if (r.updated) parts.push(`${n(r.updated)} updated`);
    if (r.added) parts.push(`${n(r.added)} line(s) added to stock on ${r.documents.map(esc).join(', ')}`);
    if (r.unchanged) parts.push(`${n(r.unchanged)} unchanged`);
    if (r.skipped) parts.push(`${n(r.skipped)} skipped (errors)`);
    if (r.new_brands.length) parts.push(`brands created: ${r.new_brands.map(esc).join(', ')}`);
    document.getElementById('imp-result').style.display = 'none';
    setMsg('imp-msg', 'Done — ' + (parts.join(' · ') || 'nothing to change') + '.', 'ok');
    IMP_CHECK = null;
    document.getElementById('imp-check-btn').disabled = false;
  } catch (e) { setMsg('imp-msg', esc(e.message), 'err'); btn.disabled = false; }
}

async function downloadImportErrors() {
  await downloadFrom(`${API}/import/${IMP_KIND.code}/errors`,
    { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(importBody()) }, 'imp-msg');
}

// A file the server sends back (template, errors): saved under its own name.
async function downloadFrom(url, opts, msgId) {
  try {
    const res = await fetch(url, opts);
    if (!res.ok) {
      let m = 'Download failed'; try { m = (await res.json()).detail || m; } catch (e) { /* */ }
      throw new Error(m);
    }
    const blob = await res.blob();
    const m = (res.headers.get('Content-Disposition') || '').match(/filename="([^"]+)"/);
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = m ? m[1] : 'file.xlsx';
    document.body.appendChild(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 2000);
  } catch (e) { setMsg(msgId, esc(e.message), 'err'); }
}
