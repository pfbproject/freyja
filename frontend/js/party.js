// Freyja — the full third party (Parameters > Third parties,
// the tabs under the basics) and the Documents program (Parameters > Documents).
// The fields are not written here: the server describes them (partyspec.py),
// this file draws whatever it is given.

let TRD_SPEC = null;          // {tabs, trd, loc, ctc}
let trdSubTab = 'ID';
let ctcEditing = null;        // contact id being edited, 'new', or null

async function ensureTrdSpec(force) {
  if (!TRD_SPEC || force) {
    try { TRD_SPEC = await api('/third-party-fields'); } catch (e) { TRD_SPEC = null; }
  }
  return TRD_SPEC;
}

// ---------- one input for one field of the spec

function specInput(f, value, ctx) {
  const dis = can('TRD', 2) ? '' : ' disabled';
  const on = `data-key="${f.key}" data-ctx="${ctx}" onchange="specChanged(this)"`;
  const v = value ?? '';
  if (f.kind === 'code' || f.kind === 'cur' || f.kind === 'usr' || f.kind === 'trd') {
    const opts = (f.options || []).map(o =>
      `<option value="${esc(o.code)}"${String(o.code) === String(v) ? ' selected' : ''}>${esc(f.kind === 'code' ? o.code + ' — ' + o.name : o.name)}</option>`).join('');
    return `<select ${on}${dis}><option value="">—</option>${opts}</select>`;
  }
  if (f.kind === 'docs') {
    const have = String(v).split(',').filter(Boolean);
    return `<span class="spec-docs" ${on.replace('onchange', 'data-x')} style="display:flex; flex-wrap:wrap; gap:4px 12px;">` +
      (f.options || []).map(o => `<label style="min-width:0; font-size:13px;"><input type="checkbox" value="${esc(o.code)}"
         ${have.includes(o.code) ? 'checked' : ''}${dis} onchange="specChanged(this.closest('.spec-docs'))"> ${esc(o.name)}</label>`).join('') +
      '</span>';
  }
  if (f.kind === 'bool')
    return `<input type="checkbox" style="width:20px; height:20px; flex:none;" ${v ? 'checked' : ''} ${on}${dis}>`;
  if (f.kind === 'long')
    return `<textarea rows="2" style="flex:1; min-height:44px;" ${on}${dis}>${esc(v)}</textarea>`;
  const type = ['int', 'num', 'pct'].includes(f.kind) ? 'number' : f.kind === 'date' ? 'date' : 'text';
  return `<input type="${type}" value="${esc(v)}" ${type === 'number' ? 'step="any" min="0"' : ''} ${on}${dis}>`;
}

function specValue(el) {
  if (el.classList.contains('spec-docs'))
    return [...el.querySelectorAll('input:checked')].map(i => i.value).join(',');
  if (el.type === 'checkbox') return el.checked ? 1 : 0;
  return el.value.trim();
}

function specField(f, value, ctx) {
  return `<div class="field" style="min-width:46%;" title="${esc(f.help ?? '')}"><label>${esc(f.label)}</label>${specInput(f, value, ctx)}</div>`;
}

// ---------- the tabs under the basics

function renderTrdMore(data) {
  ensureTrdSpec().then(spec => {
    if (!spec) return;
    const role = data.role || '';
    const show = { SAL: /[CP]/.test(role), PUR: /[SMT]/.test(role), OWN: role.includes('O') };
    const tabs = spec.tabs.filter(t => show[t.code] !== false)
      .concat([{ code: 'CTC', name: `Contacts (${data.contacts.length})` }, { code: 'ADR', name: 'Addresses' },
               { code: 'DOC', name: 'Documents' }]);
    if (!tabs.some(t => t.code === trdSubTab)) trdSubTab = 'ID';
    document.getElementById('trd-subtabs').innerHTML = tabs.map(t =>
      `<div class="tab-btn${t.code === trdSubTab ? ' active' : ''}" onclick="trdSubTab='${t.code}'; renderTrdMore(paramCompany)">${esc(t.name)}</div>`).join('');
    document.getElementById('trd-more').style.display = '';
    const panel = document.getElementById('trd-subpanel');
    // the status block and the suggested coefficient are kept outside while the panel is redrawn
    const holder = document.getElementById('trd-holder');
    holder.append(document.getElementById('param-cst-box'), document.getElementById('param-coef-box'));
    if (trdSubTab === 'DOC') { panel.innerHTML = '<div id="trd-files"></div>'; renderFiles('trd-files', 'TRD', data.code); }
    else if (trdSubTab === 'CTC') panel.innerHTML = contactsHtml(data, spec);
    else if (trdSubTab === 'ADR') panel.innerHTML = addressesHtml(data, spec);
    else panel.innerHTML = '<div class="field-row" style="flex-wrap:wrap;">' +
      spec.trd.filter(f => f.tab === trdSubTab).map(f => specField(f, data[f.key], 'trd')).join('') + '</div>' +
      (trdSubTab === 'OWN' ? '<div class="hint">The logo and the texts of the printed documents are in Parameters &gt; Documents.</div>' : '') +
      (trdSubTab === 'PAY' ? '<div class="hint">Payment terms work out the due date of invoices (the list and its rules are in Parameters &gt; Codes &gt; Payment terms).</div>' : '');
    if (trdSubTab === 'PAY' && role.includes('C')) panel.append(document.getElementById('param-cst-box'));
    if (trdSubTab === 'PUR' && /[SM]/.test(role)) {
      panel.append(document.getElementById('param-coef-box'));
      loadCoefficient(data.code);
    }
  });
}

async function specChanged(el) {
  const key = el.dataset.key, ctx = el.dataset.ctx, v = specValue(el);
  const body = v === '' ? (key === 'vreg' ? { vreg: '' } : { clear: [key] }) : { [key]: v };
  const msg = document.getElementById('trd-more-msg');
  try {
    if (ctx === 'trd') {
      const before = paramCompany.vreg;
      paramCompany = await api(`/third-parties/${enc(paramCompany.code)}`, 'PATCH', body);
      if (key === 'ctry' && paramCompany.vreg !== before) {
        renderTrdMore(paramCompany);
        setMsg('trd-more-msg', `Saved — VAT regime set to ${esc(paramCompany.vreg)} from the country (change it if needed).`, 'ok');
        return;
      }
    } else if (ctx.startsWith('loc:')) {
      const b = v === '' ? { [key]: null } : { [key]: v };
      paramCompany = await api(`/third-parties/${enc(paramCompany.code)}/locations/${enc(ctx.slice(4))}`, 'PATCH', b);
      if (key === 'fdef') renderTrdMore(paramCompany);
    } else if (ctx.startsWith('ctc:')) {
      return;                       // contacts are saved with their Save button
    }
    setMsg('trd-more-msg', 'Saved.', 'ok');
    setTimeout(() => { if (msg.textContent === 'Saved.') setMsg('trd-more-msg', ''); }, 1500);
  } catch (e) {
    setMsg('trd-more-msg', esc(e.message), 'err');
    renderTrdMore(paramCompany);
  }
}

// ---------- addresses: on the locations

function addressesHtml(data, spec) {
  if (!data.locations.length) return '<div class="hint">No location yet — add one below (HO head office, BT bill-to, ST ship-to…).</div>';
  return data.locations.map(l => `<div style="border:1px solid var(--field-border); border-radius:6px; padding:8px 10px; margin-bottom:10px;">
      <b>${esc(l.full)}</b> — ${esc(l.name)} <span class="hint" style="margin:0;">(${esc(l.type)})</span>
      <div class="field-row" style="flex-wrap:wrap;">${spec.loc.map(f => specField(f, l[f.key], 'loc:' + l.code)).join('')}</div>
    </div>`).join('') +
    '<div class="hint">The head office (type HO) is printed as our address on documents, and as the address of a supplier; bill-to (BT) and ship-to (ST) on invoices and delivery notes. Add types in Parameters &gt; Codes &gt; Location types.</div>';
}

// ---------- contacts

function contactsHtml(data, spec) {
  const edit = can('TRD', 2);
  const role = code => (spec.ctc.find(f => f.key === 'role').options || []).find(o => o.code === code)?.name ?? code ?? '';
  let h = `<table class="stock-table" data-plain><thead><tr><th>Name</th><th>Role</th><th>Email</th><th>Phone</th>
      <th>Receives</th><th>Main</th><th></th></tr></thead><tbody>` +
    (data.contacts.map(c => `<tr class="${c.fact ? '' : 'cancelled'}">
      <td><b>${esc(c.name)}</b>${c.job ? `<div class="hint" style="margin:0;">${esc(c.job)}</div>` : ''}</td>
      <td>${esc(role(c.role))}</td><td>${esc(c.mail ?? '')}</td><td>${esc(c.phon ?? c.mobi ?? '')}</td>
      <td>${esc((c.docs ?? '').replace(/,/g, ', '))}</td><td>${c.fdef ? '★' : ''}</td>
      <td class="nowrap">${edit ? `<button class="act-btn small" onclick="ctcEditing=${c.id}; renderTrdMore(paramCompany)">Edit</button>` : ''}
        <button class="act-btn small" title="GDPR: everything held about this person" onclick="exportContact(${c.id})">Export</button>
        ${edit ? `<button class="act-btn small" title="GDPR erasure: the person's data is removed" onclick="if (armed(this)) deleteContact(${c.id})">Delete</button>` : ''}</td>
    </tr>`).join('') || '<tr><td colspan="7" class="empty-msg">No contact yet.</td></tr>') + '</tbody></table>';
  if (edit) h += `<div style="margin-top:8px;"><button class="act-btn" onclick="ctcEditing='new'; renderTrdMore(paramCompany)">+ New contact</button></div>`;
  if (ctcEditing !== null) {
    const c = ctcEditing === 'new' ? { fact: 1 } : data.contacts.find(x => x.id === ctcEditing) || {};
    h += `<div id="ctc-form" style="border:1px solid var(--field-border); border-radius:6px; padding:10px; margin-top:10px;">
      <b>${ctcEditing === 'new' ? 'New contact' : 'Contact ' + esc(c.name ?? '')}</b>
      <div class="field-row" style="flex-wrap:wrap;">${spec.ctc.map(f => specField(f, c[f.key], 'ctc:' + ctcEditing)).join('')}</div>
      <div class="totals-row"><button class="act-btn" onclick="ctcEditing=null; renderTrdMore(paramCompany)">Cancel</button>
        <button class="act-btn primary" onclick="saveContact()">Save the contact</button></div></div>`;
  }
  return h;
}

async function saveContact() {
  const body = {};
  document.querySelectorAll('#ctc-form [data-key]').forEach(el => {
    const v = specValue(el);
    if (v !== '' || ctcEditing !== 'new') body[el.dataset.key] = v === '' ? null : v;
  });
  try {
    paramCompany = ctcEditing === 'new'
      ? await api(`/third-parties/${enc(paramCompany.code)}/contacts`, 'POST', body)
      : await api(`/contacts/${ctcEditing}`, 'PATCH', body);
    ctcEditing = null;
    renderTrdMore(paramCompany);
    setMsg('trd-more-msg', 'Contact saved.', 'ok');
  } catch (e) { setMsg('trd-more-msg', esc(e.message), 'err'); }
}

async function deleteContact(id) {
  try {
    paramCompany = await api(`/contacts/${id}`, 'DELETE');
    ctcEditing = null;
    renderTrdMore(paramCompany);
    setMsg('trd-more-msg', 'Contact deleted — nothing about this person is kept.', 'ok');
  } catch (e) { setMsg('trd-more-msg', esc(e.message), 'err'); }
}

async function exportContact(id) {
  try {
    const d = await api(`/contacts/${id}/export`);
    const txt = Object.entries(d).map(([k, v]) => `${k}: ${v ?? ''}`).join('\n');
    const a = document.createElement('a');
    a.href = URL.createObjectURL(new Blob([txt], { type: 'text/plain' }));
    a.download = `contact-${id}-data.txt`;
    a.click();
  } catch (e) { setMsg('trd-more-msg', esc(e.message), 'err'); }
}

// ---------- Parameters > Documents

let DOC_DATA = null;

// ── Parameters > Email: subject and text of the email that goes with each document ──
const MAIL_DOCS = ['PO', 'QO', 'SO', 'DL', 'CU', 'CC'];
const MAIL_TAGS = [['%contact%', 'Name of the person receiving it'], ['%number%', 'Document number'],
  ['%document%', 'Document name (Invoice, Purchase order…)'], ['%company%', 'Your company'],
  ['%party%', 'The customer / supplier'], ['%date%', "Today's date"],
  ['%amount%', 'Total incl. VAT (purchase order: excl. VAT)'], ['%due%', 'Invoice due date / quotation valid until']];
let mailLast = null;

async function loadMailTab() {
  const own = document.getElementById('mail-own'), lang = document.getElementById('mail-lang');
  if (!own.options.length) {
    try {
      const d = await api('/doc-settings');
      own.innerHTML = '<option value="">All own companies</option>' + d.owns.map(o => `<option value="${esc(o.code)}">${esc(o.code)} — ${esc(o.name)}</option>`).join('');
      lang.innerHTML = '<option value="">All languages</option>' + d.langs.map(l => `<option value="${esc(l.code)}">${esc(l.code)} — ${esc(l.name)}</option>`).join('');
    } catch (e) { setMsg('mail-msg', esc(e.message), 'err'); return; }
    document.getElementById('mail-tags').innerHTML = MAIL_TAGS.map(([t, h]) =>
      `<button class="act-btn small" title="${esc(h)} — click to insert where the cursor is" onclick="insertMailTag('${t}')">${t}</button>`).join(' ');
  }
  loadMailSettings();
  smtpLoad();
}

// ─── Sending (SMTP) ───
function smtpPreset(host, port, sec) {
  document.getElementById('smtp-host').value = host;
  document.getElementById('smtp-port').value = port;
  document.getElementById('smtp-sec').value = sec;
}
async function smtpLoad() {
  try {
    const s = await api('/mail/settings');
    document.getElementById('smtp-host').value = s.host;
    document.getElementById('smtp-port').value = s.port;
    document.getElementById('smtp-sec').value = s.sec;
    document.getElementById('smtp-user').value = s.user;
    document.getElementById('smtp-pwd').value = '';
    document.getElementById('smtp-pwd').placeholder = s.has_pwd ? 'saved — type to change' : '';
    document.getElementById('smtp-from').value = s.from;
    document.getElementById('smtp-fname').value = s.fname;
    document.getElementById('smtp-bcc').checked = s.bcc;
    document.getElementById('smtp-state').innerHTML = s.ready ? '✓ Sending is set up' : 'Not set up: documents go out as drafts for your mail program';
    const edit = can('SET', 3);
    document.querySelectorAll('#param-tab-mail [id^="smtp-"]').forEach(el => { if ('disabled' in el) el.disabled = !edit; });
  } catch (e) { setMsg('smtp-msg', esc(e.message), 'err'); }
}
async function smtpSave() {
  const v = id => document.getElementById(id).value.trim();
  const pwd = document.getElementById('smtp-pwd').value;
  try {
    await api('/mail/settings', 'PUT', { host: v('smtp-host'), port: parseInt(v('smtp-port'), 10) || 587, sec: v('smtp-sec'),
      user: v('smtp-user'), password: pwd === '' ? null : pwd, sender: v('smtp-from'), fname: v('smtp-fname'),
      bcc: document.getElementById('smtp-bcc').checked });
    setMsg('smtp-msg', 'Saved.', 'ok');
    smtpLoad();
  } catch (e) { setMsg('smtp-msg', esc(e.message), 'err'); }
}
async function smtpTest() {
  const to = prompt('Send a test e-mail to:', document.getElementById('smtp-from').value || '');
  if (!to) return;
  setMsg('smtp-msg', 'Sending the test…');
  try { await api('/mail/test', 'POST', { to }); setMsg('smtp-msg', `Test sent to ${esc(to)} — check that mailbox.`, 'ok'); }
  catch (e) { setMsg('smtp-msg', esc(e.message), 'err'); }
}

async function loadMailSettings() {
  const own = document.getElementById('mail-own').value, lang = document.getElementById('mail-lang').value;
  let d;
  try { d = await api(`/doc-settings?own=${enc(own)}&lang=${enc(lang)}`); }
  catch (e) { setMsg('mail-msg', esc(e.message), 'err'); return; }
  const edit = can('SET', 2) ? '' : ' disabled';
  document.getElementById('mail-tbody').innerHTML = d.docs.filter(x => MAIL_DOCS.includes(x.dtyp)).map(x => `<tr data-dtyp="${x.dtyp}">
      <td><b>${esc(x.name)}</b><div class="hint" style="margin:0;">${esc(x.dtyp)}</div></td>
      <td><input class="cell-input mail-f" data-f="msub" placeholder="%document% %number% — %company%" onfocus="mailLast=this" value="${esc(x.msub ?? '')}"${edit}></td>
      <td><textarea class="cell-input mail-f" data-f="mbod" rows="5" onfocus="mailLast=this"
          placeholder="Hello %contact%,&#10;&#10;Please find attached %document% %number%.&#10;&#10;Kind regards,&#10;%company%"${edit}>${esc(x.mbod ?? '')}</textarea></td>
    </tr>`).join('');
  setMsg('mail-msg', '');
}

function insertMailTag(tag) {
  const el = mailLast && document.body.contains(mailLast) && !mailLast.disabled ? mailLast : null;
  if (!el) { setMsg('mail-msg', 'Click in a subject or a text first, then the tag.', 'err'); return; }
  const a = el.selectionStart ?? el.value.length, b = el.selectionEnd ?? a;
  el.value = el.value.slice(0, a) + tag + el.value.slice(b);
  el.focus(); el.selectionStart = el.selectionEnd = a + tag.length;
  setMsg('mail-msg', '');
}

async function saveMailSettings() {
  const rows = [...document.querySelectorAll('#mail-tbody tr')].map(tr => {
    const r = { dtyp: tr.dataset.dtyp };
    tr.querySelectorAll('.mail-f').forEach(el => r[el.dataset.f] = el.value);
    return r;
  });
  try {
    await api('/doc-settings', 'PUT', { own: document.getElementById('mail-own').value || null,
      lang: document.getElementById('mail-lang').value || null, rows });
    await loadMailSettings();
    setMsg('mail-msg', 'Saved — the next email drafts use it.', 'ok');
  } catch (e) { setMsg('mail-msg', esc(e.message), 'err'); }
}

async function loadDocTab() {
  const own = document.getElementById('doc-own'), lang = document.getElementById('doc-lang');
  if (!own.options.length) {
    try {
      const d = await api('/doc-settings');
      own.innerHTML = '<option value="">All own companies</option>' + d.owns.map(o => `<option value="${esc(o.code)}">${esc(o.code)} — ${esc(o.name)}</option>`).join('');
      lang.innerHTML = '<option value="">All languages</option>' + d.langs.map(l => `<option value="${esc(l.code)}">${esc(l.code)} — ${esc(l.name)}</option>`).join('');
    } catch (e) { setMsg('doc-msg', esc(e.message), 'err'); return; }
  }
  loadDocSettings();
}

async function loadDocSettings() {
  const own = document.getElementById('doc-own').value, lang = document.getElementById('doc-lang').value;
  try { DOC_DATA = await api(`/doc-settings?own=${enc(own)}&lang=${enc(lang)}`); }
  catch (e) { setMsg('doc-msg', esc(e.message), 'err'); return; }
  const edit = can('SET', 2) ? '' : ' disabled';
  document.getElementById('doc-tbody').innerHTML = DOC_DATA.docs.map(d => `<tr data-dtyp="${d.dtyp}">
      <td><b>${esc(d.name)}</b><div class="hint" style="margin:0;">${esc(d.dtyp)}</div></td>
      <td><input class="cell-input doc-f" data-f="titl" placeholder="${esc(d.std)}" value="${esc(d.titl ?? '')}"${edit}></td>
      <td><textarea class="cell-input doc-f" data-f="head" rows="2"${edit}>${esc(d.head ?? '')}</textarea></td>
      <td><textarea class="cell-input doc-f" data-f="term" rows="2"${edit}>${esc(d.term ?? '')}</textarea></td>
      <td><textarea class="cell-input doc-f" data-f="foot" rows="2"${edit}>${esc(d.foot ?? '')}</textarea></td>
    </tr>`).join('');
  const box = document.getElementById('doc-logo-box');
  box.style.display = own ? '' : 'none';
  const img = document.getElementById('doc-logo-img');
  img.style.display = DOC_DATA.logo ? '' : 'none';
  if (DOC_DATA.logo) img.src = DOC_DATA.logo;
  document.getElementById('doc-logo-del').style.display = DOC_DATA.logo ? '' : 'none';
  setMsg('doc-msg', '');
}

async function saveDocSettings() {
  const rows = [...document.querySelectorAll('#doc-tbody tr')].map(tr => {
    const r = { dtyp: tr.dataset.dtyp };
    tr.querySelectorAll('.doc-f').forEach(el => r[el.dataset.f] = el.value);
    return r;
  });
  try {
    await api('/doc-settings', 'PUT', { own: document.getElementById('doc-own').value || null,
      lang: document.getElementById('doc-lang').value || null, rows });
    await loadDocSettings();
    setMsg('doc-msg', 'Saved — the next printouts use it.', 'ok');
  } catch (e) { setMsg('doc-msg', esc(e.message), 'err'); }
}

function uploadLogo(input) {
  const file = input.files[0];
  if (!file) return;
  const r = new FileReader();
  r.onload = async () => {
    try {
      await api(`/third-parties/${enc(document.getElementById('doc-own').value)}/logo`, 'PUT', { data: r.result });
      input.value = '';
      await loadDocSettings();
      setMsg('doc-msg', 'Logo saved.', 'ok');
    } catch (e) { setMsg('doc-msg', esc(e.message), 'err'); }
  };
  r.readAsDataURL(file);
}

async function removeLogo() {
  try {
    await api(`/third-parties/${enc(document.getElementById('doc-own').value)}/logo`, 'DELETE');
    await loadDocSettings();
  } catch (e) { setMsg('doc-msg', esc(e.message), 'err'); }
}
