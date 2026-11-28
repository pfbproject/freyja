// Freyja — the Documents block: what is filed on a third party,
// a part, a purchase order or a sales document. Files added by people, PDFs the
// software issued (order, delivery note, invoice…), open / add / delete by the
// permissions of the area. The legal archive copies are not shown here and
// cannot be deleted.

const FILE_DOM = { TRD: 'TRD', PAR: 'PAR', PUR: 'PO', SAL: 'SAL' };

function fileSize(n) {
  if (n == null) return '';
  return n < 1024 ? `${n} B` : n < 1048576 ? `${(n / 1024).toFixed(0)} KB` : `${(n / 1048576).toFixed(1)} MB`;
}

async function renderFiles(elId, area, key, pdf) {
  const el = document.getElementById(elId);
  if (!el) return;
  if (!key || !can(FILE_DOM[area], 1)) { el.innerHTML = ''; return; }
  let rows = [];
  try { rows = await api(`/files/${area}/${enc(key)}`); }
  catch (e) { el.innerHTML = `<div class="msg err">${esc(e.message)}</div>`; return; }
  const add = can(FILE_DOM[area], 2), del = can(FILE_DOM[area], 3);
  el.dataset.area = area; el.dataset.key = key;
  el.innerHTML = `<div class="totals-row" style="justify-content:flex-start; gap:10px; align-items:center; margin-bottom:6px;">
      <b>Documents</b> <span class="hint" style="margin:0;">${rows.length} file(s)</span>
      ${add ? `<label class="act-btn small" style="cursor:pointer;">+ Add files
          <input type="file" multiple style="display:none;" onchange="uploadFiles('${elId}', this)"></label>` : ''}
      ${pdf ? `<button class="act-btn small" title="Make the PDF of this document now and file it here"
          onclick="storePdf('${elId}', '${pdf.kind}', ${pdf.id}, this)">Store the PDF now</button>` : ''}
    </div>
    <table class="stock-table" data-plain><thead><tr><th>File</th><th style="width:12%;">Kind</th><th style="width:9%;">Size</th>
      <th style="width:16%;">Added</th><th style="width:22%;">Note</th><th style="width:12%;"></th></tr></thead><tbody>` +
    (rows.map(f => `<tr>
      <td><a href="#" onclick="openFile(${f.id}); return false;"><b>${esc(f.name)}</b></a></td>
      <td>${f.kind === 'DOC' ? `<span class="flag flag-moved" title="Issued by the software">${esc(f.dtyp ?? 'issued')}</span>` : 'added'}</td>
      <td class="num">${fileSize(f.size)}</td>
      <td class="nowrap">${esc(utcLocal(f.dcre))}${f.usr_code ? ' · ' + esc(f.usr_code) : ''}</td>
      <td>${esc(f.note ?? '')}</td>
      <td class="nowrap"><button class="act-btn small" onclick="openFile(${f.id}, 1)">Download</button>
        ${f.kind === 'DOC' && f.dtyp !== 'EI' ? `<button class="act-btn small" title="E-mail this PDF" onclick="emailFile(${f.id})">Email</button>` : ''}
        ${del ? `<button class="act-btn small" onclick="if (armed(this)) deleteFile('${elId}', ${f.id})">Delete</button>` : ''}</td>
    </tr>`).join('') || '<tr><td colspan="6" class="empty-msg">Nothing filed yet.</td></tr>') +
    `</tbody></table><div class="msg" id="${elId}-msg"></div>`;
  el._pdf = pdf;
}

// E-mail a document: Freyja sends it (Parameters > Email > Sending), or hands over a
// draft for the mail program when sending is not set up.
let SEND_ID = null;
async function emailFile(id) {
  SEND_ID = id;
  let m;
  try { m = await api(`/mail/doc/${id}`); } catch (e) { alert(e.message); return; }
  document.getElementById('send-title').textContent = `E-mail ${m.num || ''}`;
  document.getElementById('send-to').value = m.to || '';
  document.getElementById('send-cc').value = '';
  document.getElementById('send-subj').value = m.subject || '';
  document.getElementById('send-body').value = m.body || '';
  document.getElementById('send-att').innerHTML = `📎 ${esc(m.file)}` +
    (m.ready ? ` · from <b>${esc(m.sender)}</b>${m.bcc ? ' (a copy comes back to it)' : ''}` : '') +
    (m.last ? `<br>Last sent ${esc(utcLocal(m.last.dsnt))} to ${esc(m.last.rcpt)}${m.last.err ? ' — <b>failed</b>' : ''}` : '');
  const btn = document.getElementById('send-btn');
  btn.disabled = !m.ready;
  btn.title = m.ready ? '' : 'Set up sending first: Parameters > Email > Sending';
  setMsg('send-msg', m.ready ? '' : 'Sending is not set up yet (Parameters &gt; Email &gt; Sending) — you can still take the draft for your mail program.', m.ready ? '' : 'warn');
  document.getElementById('send-modal').classList.add('active');
  document.getElementById(m.to ? 'send-subj' : 'send-to').focus();
}
function closeSend() { document.getElementById('send-modal').classList.remove('active'); }
function sendDraftInstead() {
  window.open(`${API}/files/${SEND_ID}/eml?token=${encodeURIComponent(TOKEN || '')}`, '_blank');
}
async function sendNow() {
  const v = id => document.getElementById(id).value;
  const btn = document.getElementById('send-btn');
  btn.disabled = true;
  setMsg('send-msg', 'Sending…');
  try {
    const r = await api(`/mail/doc/${SEND_ID}/send`, 'POST', { to: v('send-to'), cc: v('send-cc'), subject: v('send-subj'), body: v('send-body') });
    setMsg('send-msg', `Sent to ${esc(r.to.join(', '))}. 🐾`, 'ok');
    setTimeout(closeSend, 1500);
  } catch (e) { setMsg('send-msg', esc(e.message), 'err'); }
  btn.disabled = false;
}

function openFile(id, download) {
  window.open(`${API}/files/${id}/open?token=${encodeURIComponent(TOKEN || '')}${download ? '&download=1' : ''}`, '_blank');
}

async function uploadFiles(elId, input) {
  const el = document.getElementById(elId);
  const files = [...input.files];
  for (const f of files) {
    const data = await new Promise((ok, ko) => { const r = new FileReader(); r.onload = () => ok(r.result); r.onerror = ko; r.readAsDataURL(f); });
    try { await api(`/files/${el.dataset.area}/${enc(el.dataset.key)}`, 'POST', { filename: f.name, content: data }); }
    catch (e) { setMsg(`${elId}-msg`, `${esc(f.name)}: ${esc(e.message)}`, 'err'); return; }
  }
  await renderFiles(elId, el.dataset.area, el.dataset.key, el._pdf);
  setMsg(`${elId}-msg`, `${files.length} file(s) added.`, 'ok');
}

async function deleteFile(elId, id) {
  const el = document.getElementById(elId);
  try { await api(`/files/${id}`, 'DELETE'); await renderFiles(elId, el.dataset.area, el.dataset.key, el._pdf); }
  catch (e) { setMsg(`${elId}-msg`, esc(e.message), 'err'); }
}

async function storePdf(elId, kind, id, btn) {
  const el = document.getElementById(elId);
  btn.disabled = true;
  try {
    const r = await api('/files/pdf', 'POST', { kind, id });
    await renderFiles(elId, el.dataset.area, el.dataset.key, el._pdf);
    setMsg(`${elId}-msg`, `${esc(r.stored)} filed.`, 'ok');
  } catch (e) { btn.disabled = false; setMsg(`${elId}-msg`, esc(e.message), 'err'); }
}
