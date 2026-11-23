// Freyja — a list of parts pasted or uploaded into a quotation,
// a sales order, a purchase order or a bill of materials (lists.py).
// 1. paste / upload  2. check (nothing written)  3. add the ticked lines.

let LIST_CTX = null;     // { target, title, loc_id, onAdd(rows) -> Promise<bool|string> }
let LIST_ROWS = [];

function openListImport(ctx) {
  LIST_CTX = ctx;
  LIST_ROWS = [];
  document.getElementById('list-title').textContent = ctx.title || 'Import a list of parts';
  document.getElementById('list-text').value = '';
  document.getElementById('list-file').value = '';
  listBack();
  setMsg('list-msg', '');
  document.getElementById('list-modal').classList.add('active');
  document.getElementById('list-text').focus();
}

function closeListImport() {
  document.getElementById('list-modal').classList.remove('active');
  LIST_CTX = null;
}

function listBack() {
  document.getElementById('list-ask').style.display = 'none';
  document.getElementById('list-step1').style.display = '';
  document.getElementById('list-step2').style.display = 'none';
  document.getElementById('list-check-btn').style.display = '';
  document.getElementById('list-back-btn').style.display = 'none';
  document.getElementById('list-add-btn').style.display = 'none';
}

function _listFile() {
  const f = document.getElementById('list-file').files[0];
  if (!f) return Promise.resolve(null);
  return new Promise((ok, ko) => {
    const r = new FileReader();
    r.onload = () => ok({ filename: f.name, content: String(r.result).split(',')[1] || '' });
    r.onerror = ko;
    r.readAsDataURL(f);
  });
}

async function listCheck() {
  const text = document.getElementById('list-text').value;
  const file = await _listFile();
  if (!file && !text.trim()) { setMsg('list-msg', 'Paste a list or choose a file.', 'err'); return; }
  const body = { target: LIST_CTX.target, merge: document.getElementById('list-merge').checked,
                 loc_id: LIST_CTX.loc_id || null, ...(file || { text }) };
  try {
    const r = await api('/lists/check', 'POST', body);
    LIST_ROWS = r.lines.map(l => ({ ...l, use: l.status !== 'error' }));
    document.getElementById('list-ask').style.display = 'none';
    renderListRows(r.counts);
    document.getElementById('list-step1').style.display = 'none';
    document.getElementById('list-step2').style.display = '';
    document.getElementById('list-check-btn').style.display = 'none';
    document.getElementById('list-back-btn').style.display = '';
    document.getElementById('list-add-btn').style.display = '';
    setMsg('list-msg', '');
  } catch (e) { setMsg('list-msg', esc(e.message), 'err'); }
}

function renderListRows(counts) {
  const sale = ['QO', 'SO'].includes(LIST_CTX.target);
  if (counts) document.getElementById('list-counts').innerHTML =
    `<b>${LIST_ROWS.length}</b> line(s) · ${counts.ok} ok · ${counts.replaced} replaced · ` +
    `<span style="color:${counts.error ? '#b00' : 'inherit'}">${counts.error} not found / in error</span>` +
    (sale && counts.short ? ` · ${counts.short} short in the warehouse` : '') +
    ' — untick what you do not want, correct a quantity if needed.';
  document.getElementById('list-rows').innerHTML = LIST_ROWS.map((l, i) => {
    const err = l.status === 'error';
    const flag = err ? '<span class="flag flag-over">error</span>'
      : l.status === 'replaced' ? '<span class="flag flag-cheap">replaced</span>'
      : l.kit ? '<span class="flag flag-cheap">kit</span>' : '';
    return `<tr${err ? ' class="cancelled"' : ''} style="cursor:default;">
      <td><input type="checkbox" ${l.use ? 'checked' : ''} ${err ? 'disabled' : ''} onchange="LIST_ROWS[${i}].use = this.checked"></td>
      <td>${l.n}</td><td>${esc(l.input)}</td><td><b>${esc(l.sku || '')}</b></td><td>${esc(l.name || '')}</td>
      <td class="num" style="white-space:nowrap;">${err ? '' : `<input type="number" class="cell-input" style="width:70px;text-align:right;" min="0" step="any"
           value="${l.qty ?? ''}" onchange="LIST_ROWS[${i}].qty = parseFloat(this.value)"> ${esc(l.uni || '')}`}</td>
      <td class="num">${err ? '' : `<input type="number" class="cell-input" style="width:90px;text-align:right;" min="0" step="0.01"
           value="${l.price ?? ''}" placeholder="proposed" onchange="listSetPrice(${i}, this.value)">`}</td>
      <td>${err ? '' : `<button class="act-btn small" title="Swap the price and the need date of this line" onclick="listSwap(${i})">&#8644;</button>`}</td>
      <td>${err ? '' : `<input type="date" class="cell-input" value="${l.dneed || ''}" onchange="listSetDate(${i}, this.value)">`}</td>
      <td class="num">${sale && l.available !== undefined ? `<span style="color:${l.short ? '#b00' : 'inherit'}">${qtyFmt(l.available)}</span>` : ''}</td>
      <td>${flag} <span class="hint" style="margin:0;">${esc(l.msg || '')}</span></td></tr>`;
  }).join('') || '<tr><td colspan="11" class="empty-msg">Nothing read.</td></tr>';
}

// The same reading of the columns as the server: a number, a date day first.
function listNum(v) {
  let t = String(v ?? '').replace(/[\s\u00a0]/g, '');
  if (!t) return null;
  if (t.includes(',') && t.includes('.')) t = t.lastIndexOf(',') > t.lastIndexOf('.') ? t.replace(/\./g, '').replace(',', '.') : t.replace(/,/g, '');
  else t = t.replace(',', '.');
  const n = parseFloat(t.replace(/[^0-9.\-]/g, ''));
  return isNaN(n) ? null : n;
}
function listDate(v) {
  const t = String(v ?? '').trim();
  let m = t.match(/^(\d{4})-(\d{1,2})-(\d{1,2})/), y, mo, d;
  if (m) [y, mo, d] = [+m[1], +m[2], +m[3]];
  else if ((m = t.match(/^(\d{1,2})[\/.\-](\d{1,2})[\/.\-](\d{2}|\d{4})$/))) [d, mo, y] = [+m[1], +m[2], m[3].length === 2 ? 2000 + +m[3] : +m[3]];
  else return null;
  const dt = new Date(Date.UTC(y, mo - 1, d));
  if (dt.getUTCMonth() !== mo - 1 || dt.getUTCDate() !== d) return null;
  return dt.toISOString().slice(0, 10);
}

function _swapRow(l) {
  [l.price_raw, l.dneed_raw] = [l.dneed_raw ?? '', l.price_raw ?? ''];
  l.price = listNum(l.price_raw);
  l.dneed = listDate(l.dneed_raw);
}

// One line corrected: ask once whether the others are the same.
function listAsk(text, all) {
  const box = document.getElementById('list-ask');
  box.innerHTML = `${text} <button class="act-btn small primary" id="list-ask-yes">Yes, all the lines</button>
    <button class="act-btn small" id="list-ask-no">No, only this one</button>`;
  box.style.display = '';
  document.getElementById('list-ask-yes').onclick = () => { all(); box.style.display = 'none'; renderListRows(); };
  document.getElementById('list-ask-no').onclick = () => { box.style.display = 'none'; };
}

function listSwap(i) {
  _swapRow(LIST_ROWS[i]);
  renderListRows();
  const others = LIST_ROWS.filter((l, j) => j !== i && l.status !== 'error' && (l.price_raw || l.dneed_raw));
  if (others.length) listAsk(`Price and need date swapped on line ${LIST_ROWS[i].n}. Swap them on the other ${others.length} line(s) too?`,
    () => others.forEach(_swapRow));
}

function listSetPrice(i, v) {
  LIST_ROWS[i].price = v === '' ? null : parseFloat(v);
  const others = LIST_ROWS.filter((l, j) => j !== i && l.status !== 'error');
  if (others.length) listAsk(v === '' ? `Price emptied on line ${LIST_ROWS[i].n} (the proposed price will be used). Empty it on every line?`
    : `Price ${esc(v)} on line ${LIST_ROWS[i].n}. Same price on every line?`,
    () => others.forEach(l => { l.price = LIST_ROWS[i].price; }));
}

function listSetDate(i, v) {
  LIST_ROWS[i].dneed = v || null;
  const others = LIST_ROWS.filter((l, j) => j !== i && l.status !== 'error');
  if (others.length) listAsk(v ? `Need date ${esc(v)} on line ${LIST_ROWS[i].n}. Same date on every line?`
    : `Need date emptied on line ${LIST_ROWS[i].n}. Empty it on every line?`,
    () => others.forEach(l => { l.dneed = LIST_ROWS[i].dneed; }));
}

function listToggleAll(on) {
  LIST_ROWS.forEach(l => { if (l.status !== 'error') l.use = on; });
  renderListRows();
}

async function listAdd() {
  const rows = LIST_ROWS.filter(l => l.use && l.status !== 'error' && l.qty > 0);
  if (!rows.length) { setMsg('list-msg', 'No line ticked.', 'err'); return; }
  try {
    const r = await LIST_CTX.onAdd(rows);
    if (r === true) { closeListImport(); return; }
    if (typeof r === 'string') setMsg('list-msg', r, 'warn');
  } catch (e) { setMsg('list-msg', esc(e.message), 'err'); }
}

// The result of a bulk add: the lines refused stay ticked in the dialog.
function listBulkResult(r) {
  if (!r.errors.length) return true;
  const bad = new Set(r.errors.map(x => x.n - 1));
  const kept = LIST_ROWS.filter(l => l.use && l.status !== 'error' && l.qty > 0);
  LIST_ROWS = kept.filter((_, i) => bad.has(i));
  renderListRows();
  return `${r.added} line(s) added. Refused: ` + r.errors.map(x => `${esc(x.sku)} — ${esc(x.detail)}`).join(' · ');
}
