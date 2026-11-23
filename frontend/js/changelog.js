// Freyja — change log
// Parameters > Admin (the log and how long it is kept) and the History tabs of
// a part and of a third party. The log is written by the server; this only reads it.

const LOG_PAGE = 200;
let logOffset = 0;

function logRowsHtml(rows, withSku = true) {
  return rows.map(r => {
    const fld = r.act === 'C' ? '<i>created</i>' : r.act === 'D' ? '<i>removed</i>' : esc(r.fld);
    const lab = r.act === 'U' ? esc(r.lab ?? r.fld) : '';
    return `<tr>
      <td class="nowrap">${esc(utcLocal(r.dcre))}</td>
      <td>${esc(r.usr ?? '—')}</td>
      <td title="${esc(r.tbl_name ?? '')}">${esc(r.tbl)} – ${esc(r.tbl_name ?? '')}</td>
      <td>${esc(r.rec)}</td>
      <td>${fld}</td>
      <td>${lab}</td>
      <td class="log-val">${r.old == null ? '<span class="hint">—</span>' : esc(r.old)}</td>
      <td class="log-val">${r.new == null ? '<span class="hint">—</span>' : esc(r.new)}</td>
    </tr>`;
  }).join('');
}

async function loadAdminTab() {
  // Tables that have lines, for the filter
  try {
    const t = await api('/log/tables');
    const sel = document.getElementById('log-tbl');
    const keep = sel.value;
    sel.innerHTML = '<option value="">All</option>' +
      t.map(x => `<option value="${esc(x.code)}">${esc(x.code)} – ${esc(x.name)}</option>`).join('');
    sel.value = keep;
  } catch (e) { /* no access */ }
  loadLogSettings();
  searchLog();
}

async function searchLog(more = false) {
  if (!more) logOffset = 0;
  const q = new URLSearchParams();
  for (const [k, id] of [['dfrom', 'log-dfrom'], ['dto', 'log-dto'], ['usr', 'log-usr'], ['tbl', 'log-tbl'],
                         ['rec', 'log-rec'], ['fld', 'log-fld']]) {
    const v = document.getElementById(id).value.trim();
    if (v) q.set(k, v);
  }
  q.set('limit', LOG_PAGE);
  q.set('offset', logOffset);
  const body = document.getElementById('log-tbody');
  try {
    const r = await api('/log?' + q.toString());
    const html = logRowsHtml(r.lines);
    if (more) body.insertAdjacentHTML('beforeend', html);
    else body.innerHTML = html || '<tr><td colspan="8" class="empty-msg">Nothing in the log for this search.</td></tr>';
    logOffset += r.lines.length;
    document.getElementById('log-more').style.display = r.more ? '' : 'none';
    setMsg('log-msg', '');
  } catch (e) {
    body.innerHTML = '';
    setMsg('log-msg', esc(e.message), 'err');
  }
}

async function loadLogSettings() {
  try {
    const s = await api('/log/settings');
    showLogSettings(s);
  } catch (e) { /* no access */ }
}

function showLogSettings(s) {
  const inp = document.getElementById('log-days');
  inp.value = s.days ?? '';
  const edit = can('LOG', 3);
  inp.readOnly = !edit;
  document.getElementById('log-days-save').style.display = edit ? '' : 'none';
  const info = document.getElementById('log-days-info');
  info.innerHTML = `Empty = keep everything forever. Lines older than this are removed when you save and every time
    the software starts. Changing it needs the Change log permission at level 3.<br>
    The log holds <b>${Number(s.lines).toLocaleString('en-IE')}</b> line(s)` +
    (s.oldest ? `, the oldest from ${esc(utcLocal(s.oldest))}.` : '.');
}

async function saveLogDays() {
  const v = document.getElementById('log-days').value.trim();
  const days = v === '' ? null : parseInt(v, 10);
  if (v !== '' && (!Number.isInteger(days) || days < 1)) {
    setMsg('log-msg', 'Type a number of days (1 or more), or leave it empty to keep the log forever', 'err');
    return;
  }
  try {
    const s = await api('/log/settings', 'PUT', { days });
    showLogSettings(s);
    setMsg('log-msg', (days ? `The log is kept ${days} days` : 'The log is kept forever') +
      (s.removed ? ` — ${s.removed} older line(s) removed.` : '.'), 'ok');
    searchLog();
  } catch (e) {
    setMsg('log-msg', esc(e.message), 'err');
  }
}

// History tab of a part (sku) or of a third party (tpy): everything that
// concerns it, from every table — its own record, supplier lines, order lines...
async function loadHistory(kind, value, tbodyId, msgId) {
  const body = document.getElementById(tbodyId);
  if (!value) { body.innerHTML = ''; return; }
  if (!can('LOG', 1)) {
    body.innerHTML = '<tr><td colspan="8" class="empty-msg">The history needs the Change log permission.</td></tr>';
    return;
  }
  try {
    const r = await api(`/log?${kind}=${enc(value)}&limit=500`);
    body.innerHTML = logRowsHtml(r.lines) ||
      '<tr><td colspan="8" class="empty-msg">No change recorded yet.</td></tr>';
    if (msgId) setMsg(msgId, r.more ? 'Showing the last 500 changes — Parameters > Admin shows them all.' : '');
  } catch (e) {
    body.innerHTML = '';
    if (msgId) setMsg(msgId, esc(e.message), 'err');
  }
}

function toggleTrdHistory() {
  const body = document.getElementById('trdhist-body');
  const open = body.style.display === 'none';
  body.style.display = open ? '' : 'none';
  document.getElementById('trdhist-btn').textContent = open ? 'Hide' : 'Show';
  if (open && paramCompany) loadHistory('tpy', paramCompany.code, 'trdhist-tbody', 'trdhist-msg');
}
