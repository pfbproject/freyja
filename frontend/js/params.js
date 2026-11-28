// Freyja — Parameters screen
// Third parties (roles, lead time, coefficient) and their locations.

let paramCompany = null;   // loaded/created third party + its locations, or null if the form is a fresh entry
let paramIsLocked = false; // true once ccode is either loaded from an existing company or just created

// Same tab pattern as the Parts screen, scoped to its own elements so it
// doesn't fight with switchTab() over the shared .tab-btn/.tab-content classes.
function switchParamTab(name) {
  document.getElementById('param-tab-btn-company').classList.toggle('active', name === 'company');
  document.getElementById('param-tab-btn-users').classList.toggle('active', name === 'users');
  document.getElementById('param-tab-btn-general').classList.toggle('active', name === 'general');
  document.getElementById('param-tab-company').classList.toggle('active', name === 'company');
  document.getElementById('param-tab-users').classList.toggle('active', name === 'users');
  document.getElementById('param-tab-general').classList.toggle('active', name === 'general');
  document.getElementById('param-tab-btn-codes').classList.toggle('active', name === 'codes');
  document.getElementById('param-tab-codes').classList.toggle('active', name === 'codes');
  document.getElementById('param-tab-btn-pricing').classList.toggle('active', name === 'pricing');
  document.getElementById('param-tab-pricing').classList.toggle('active', name === 'pricing');
  document.getElementById('param-tab-btn-import').classList.toggle('active', name === 'import');
  document.getElementById('param-tab-import').classList.toggle('active', name === 'import');
  if (name === 'import') loadImportTab();
  document.getElementById('param-tab-btn-admin').classList.toggle('active', name === 'admin');
  document.getElementById('param-tab-admin').classList.toggle('active', name === 'admin');
  if (name === 'admin') loadAdminTab();
  if (name === 'pricing') loadPriceRules();
  document.getElementById('param-tab-btn-ddmrp').classList.toggle('active', name === 'ddmrp');
  document.getElementById('param-tab-ddmrp').classList.toggle('active', name === 'ddmrp');
  if (name === 'ddmrp') loadDdmrpTab();
  if (name === 'users') { loadUsersTab(); loadSessions(); }
  if (name === 'codes') loadCodeDomains();
  if (name === 'general') { loadCurrencies(); loadSequences(); loadSettings(); loadBackupTab(); }
  document.getElementById('param-tab-btn-docs').classList.toggle('active', name === 'docs');
  document.getElementById('param-tab-docs').classList.toggle('active', name === 'docs');
  if (name === 'docs') loadDocTab();
  document.getElementById('param-tab-btn-mail').classList.toggle('active', name === 'mail');
  document.getElementById('param-tab-mail').classList.toggle('active', name === 'mail');
  if (name === 'mail') loadMailTab();
  document.getElementById('param-tab-btn-deps').classList.toggle('active', name === 'deps');
  document.getElementById('param-tab-deps').classList.toggle('active', name === 'deps');
  if (name === 'deps') loadDepsTab();
  document.getElementById('param-tab-btn-fin').classList.toggle('active', name === 'fin');
  document.getElementById('param-tab-fin').classList.toggle('active', name === 'fin');
  if (name === 'fin') loadFinanceTab();
  if (typeof markNavActive === 'function') markNavActive('screen-parameters', name);
}

// ===================== PARAMETERS (third parties + locations) =====================

// Role letters stored in trd.role (labels from the codebook, dom trd.role).
const ROLE_ORDER = 'OCSMTP';
let roleCodes = [];  // [{code, name}]
let locTypes = [];  // [{code, name}] from the codebook, dom loc.type

function openParameters() {
  showScreen('screen-parameters');
  resetParametersForm();
}

async function goToStockInquiry() {
  showScreen('screen-stock-inquiry');
  await ensureLocList();
  // Arriving with no part loaded: the form is ready to create one, brands and
  // units filled in, instead of a half-empty form.
  if (!currentSku) { switchTab('info'); await newPart(); setMsg('part-msg', ''); }
}

async function ensureLocTypes() {
  if (!locTypes.length) {
    try { locTypes = await (await fetch(`${API}/codes/loc.type`)).json(); } catch (e) { locTypes = []; }
  }
  if (!roleCodes.length) {
    try { roleCodes = await (await fetch(`${API}/codes/trd.role`)).json(); } catch (e) { roleCodes = []; }
  }
}

function locTypeOptions(selected) {
  return locTypes.map(t =>
    `<option value="${t.code}" ${t.code === selected ? 'selected' : ''}>${t.code} — ${t.name}</option>`).join('');
}

// Ticking boxes builds the one-field role code (e.g. Customer + Supplier = CS).
function renderRoles(role) {
  document.getElementById('param-roles').innerHTML = roleCodes.map(c => `
    <label style="display:flex; align-items:center; gap:4px;" title="${c.des ?? ''}">
      <input type="checkbox" class="role-box" data-role="${c.code}" ${role && role.includes(c.code) ? 'checked' : ''}
             onchange="onRoleChange(this)"> ${c.name} (${c.code})
    </label>`).join('') + `<span id="param-role-code" style="font-weight:600; margin-left:8px;">${role ? '= ' + role : ''}</span>`;
}

function readRoles() {
  const ticked = new Set(Array.from(document.querySelectorAll('.role-box:checked')).map(b => b.dataset.role));
  return ROLE_ORDER.split('').filter(ch => ticked.has(ch)).join('');
}

async function resetParametersForm() {
  switchParamTab('company');
  await ensureLocTypes();
  paramCompany = null;
  paramIsLocked = false;
  const plb = document.getElementById('trd-pl-btn'); if (plb) plb.style.display = 'none';
  const ccodeInput = document.getElementById('param-ccode');
  ccodeInput.value = '';
  ccodeInput.disabled = false;
  document.getElementById('param-cname').value = '';
  renderCustomerStatus(null);
  document.getElementById('param-mail').value = '';
  document.getElementById('param-tabs-later').style.display = '';
  document.getElementById('param-fact').checked = true;
  document.getElementById('param-del-btn').style.display = 'none';
  document.getElementById('bsu-block').style.display = 'none';
  document.getElementById('trdhist-block').style.display = 'none';
  document.getElementById('param-coef-hint').innerHTML = '';
  renderRoles('');
  document.getElementById('branch-existing-tbody').innerHTML = '';
  document.getElementById('branch-new-tbody').innerHTML = '';
  for (let i = 0; i < 4; i++) addBranchRow();
  document.getElementById('param-save-btn').textContent = 'Create Third Party';
  document.getElementById('trd-more').style.display = 'none';
  ccodeInput.disabled = false;
  ccodeInput.placeholder = 'look one up — or tick the roles to create one';
  paramCounter = null;
  applyRoleFields('');
  document.getElementById('param-status').textContent = '';
  document.getElementById('cname-save-status').classList.remove('show');
  trdDupesShow([]);
}

function renderNewBranchRow() {
  const code = document.getElementById('param-ccode').value.trim() || '—';
  return `<tr>
    <td class="branch-company-cell">${code}</td>
    <td><input type="text" class="cell-input branch-wcode" oninput="refreshFullCodes()"></td>
    <td class="branch-full-cell"></td>
    <td><input type="text" class="cell-input branch-wname"></td>
    <td><select class="cell-input branch-type">${locTypeOptions('WH')}</select></td>
    <td><input type="text" class="cell-input branch-cur" placeholder="EUR"></td>
  </tr>`;
}

function addBranchRow() {
  document.getElementById('branch-new-tbody').insertAdjacentHTML('beforeend', renderNewBranchRow());
}

// Keep the third-party code and full-code columns of the new-location grid
// in sync while typing.
function refreshFullCodes() {
  const code = document.getElementById('param-ccode').value.trim();
  document.querySelectorAll('#branch-new-tbody tr').forEach(tr => {
    tr.querySelector('.branch-company-cell').textContent = code || '—';
    const l = tr.querySelector('.branch-wcode').value.trim();
    tr.querySelector('.branch-full-cell').textContent = l ? code + l : '';
  });
}
document.getElementById('param-ccode').addEventListener('input', refreshFullCodes);

async function onCcodeBlur() {
  const code = document.getElementById('param-ccode').value.trim();
  if (!code || paramIsLocked) return;
  const res = await fetch(`${API}/third-parties/${encodeURIComponent(code)}`);
  if (res.ok) loadCompany(await res.json());
}

async function loadCompany(data) {
  paramCompany = data;
  paramIsLocked = true;
  trdDupesShow([]);
  document.getElementById('trdhist-block').style.display = can('LOG', 1) ? '' : 'none';
  if (document.getElementById('trdhist-body').style.display !== 'none')
    loadHistory('tpy', data.code, 'trdhist-tbody', 'trdhist-msg');
  // The brands grid only means anything for a supplier.
  loadBrandSuppliers(data.code, (data.role || '').includes('S'));

  const ccodeInput = document.getElementById('param-ccode');
  ccodeInput.value = data.code;
  ccodeInput.disabled = true;
  document.getElementById('param-cname').value = data.name;
  document.getElementById('param-mail').value = data.mail ?? '';
  document.getElementById('param-tabs-later').style.display = 'none';
  renderCustomerStatus(data);
  document.getElementById('param-fact').checked = !!data.fact;
  document.getElementById('param-del-btn').style.display = '';
  renderRoles(data.role);
  loadCoefficient(data.role.includes('S') ? data.code : null);

  const own = (data.role || '').includes('O');
  document.getElementById('branch-existing-tbody').innerHTML = data.locations.map(l => `
    <tr class="existing-branch-row">
      <td>${data.code}</td>
      <td>${l.code}</td>
      <td>${l.full}</td>
      <td><input type="text" class="cell-input" value="${l.name}" data-lcode="${l.code}" data-field="name"
                 onblur="onLocationEdit(this)" onkeydown="if(event.key==='Enter') this.blur()"></td>
      <td><select class="cell-input" data-lcode="${l.code}" data-field="type" onchange="onLocationEdit(this)">${locTypeOptions(l.type)}</select></td>
      <td><input type="text" class="cell-input" placeholder="EUR" value="${l.cur ?? ''}" data-lcode="${l.code}" data-field="cur"
                 onblur="onLocationEdit(this)" onkeydown="if(event.key==='Enter') this.blur()"></td>
      ${own ? `<td style="text-align:center;">${['WH', 'PL'].includes(l.type)
        ? `<input type="checkbox" ${l.fpick ? 'checked' : ''} ${can('TRD', 2) ? '' : 'disabled'}
             title="Confirmed orders shipped from here go through a picking list" onchange="onLocationPick(this, '${l.code}')">`
        : ''}</td>` : ''}
    </tr>
  `).join('');
  document.querySelectorAll('#branch-table .own-only').forEach(th => th.style.display = own ? '' : 'none');

  document.getElementById('branch-new-tbody').innerHTML = '';
  for (let i = 0; i < 3; i++) addBranchRow();

  document.getElementById('param-save-btn').textContent = 'Add Locations';
  renderTrdMore(data);
  applyRoleFields(data.role);
  document.getElementById('trd-pl-btn').style.display = (data.role || '').includes('C') && can('SAL', 1) ? '' : 'none';
  const n = data.locations.length;
  document.getElementById('param-status').textContent = data.mrg_code
    ? `${data.name} was merged into ${data.mrg_code} — it is kept only for its history.`
    : `Loaded ${data.name} (${n} location${n === 1 ? '' : 's'}).`;
}

// Once a third party is loaded, header fields save as soon as you leave them.
async function patchThirdParty(body) {
  const status = document.getElementById('cname-save-status');
  status.textContent = 'Saving...';
  status.classList.add('show');
  try {
    const res = await fetch(`${API}/third-parties/${encodeURIComponent(paramCompany.code)}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || 'Save failed');
    paramCompany = data;
    status.textContent = 'Saved';
    checkCompaniesSetup();
    return true;
  } catch (err) {
    status.textContent = err.message;
    return false;
  } finally {
    setTimeout(() => status.classList.remove('show'), 2500);
  }
}

let VREG_CODES = [];
async function ensureVatRegimes() {
  if (!VREG_CODES.length) { try { VREG_CODES = await api('/codes/trd.vreg'); } catch (e) { VREG_CODES = []; } }
}
function vregOptions(sel) {
  return VREG_CODES.map(c => `<option value="${esc(c.code)}" ${c.code === sel ? 'selected' : ''}>${esc(c.code)} — ${esc(c.name)}</option>`).join('');
}

// Traffic light: shown for customers, changed only with level 3 on sales.
function renderCustomerStatus(data) {
  const isCus = !!data && (data.role || '').includes('C');
  document.getElementById('param-cst-row').style.display = isCus ? 'flex' : 'none';
  document.getElementById('param-cst-hint').style.display = isCus ? '' : 'none';
  if (!isCus) return;
  const may = can('SAL', 3);
  document.getElementById('param-cst').value = data.cst || 'G';
  document.getElementById('param-cstr').value = data.cstr || '';
  ['param-cst', 'param-cstr', 'param-cst-btn'].forEach(id => document.getElementById(id).disabled = !may);
  document.getElementById('param-cst-hint').innerHTML = `${lightDot(data.cst)} ` +
    (data.cstd ? `Set on ${esc(data.cstd)} UTC.` : 'Never changed.') +
    (may ? '' : ' Only level 3 on sales can change it.') +
    ' Red blocks new orders, confirmations and deliveries; orange shows a warning.';
}

async function saveCustomerStatus() {
  if (!paramCompany) return;
  try {
    await api(`/third-parties/${enc(paramCompany.code)}/status`, 'PUT', {
      cst: document.getElementById('param-cst').value,
      reason: document.getElementById('param-cstr').value.trim() || null,
    });
    const fresh = await api(`/third-parties/${enc(paramCompany.code)}`);
    paramCompany = fresh;
    renderCustomerStatus(fresh);
    document.getElementById('param-status').textContent = 'Status saved.';
  } catch (e) { document.getElementById('param-status').textContent = e.message; }
}

async function onTrdFieldBlur(field) {
  if (!paramIsLocked || !paramCompany) return;
  const input = document.getElementById(field === 'name' ? 'param-cname' : `param-${field}`);
  const raw = input.value.trim();
  const current = paramCompany[field] ?? (field === 'vreg' ? 'DOM' : '');
  if (String(raw) === String(current)) return;
  if (field === 'name' && !raw) { input.value = paramCompany.name; return; }
  let body;
  if (raw === '') body = { clear: [field] };
  else if (field === 'lead') body = { lead: parseInt(raw, 10) };
  else if (field === 'coef' || field === 'minv' || field === 'disc') body = { [field]: parseFloat(raw) };
  else if (field === 'cmon' || field === 'pday') body = { [field]: parseInt(raw, 10) };
  else body = { [field]: raw };
  const ok = await patchThirdParty(body);
  if (!ok) input.value = current;
}

async function onActiveChange() {
  const box = document.getElementById('param-fact');
  if (!paramIsLocked || !paramCompany) return;   // new third party: created active
  const ok = await patchThirdParty({ fact: box.checked ? 1 : 0 });
  if (!ok) box.checked = !box.checked;
  else document.getElementById('param-status').textContent = box.checked
    ? `${paramCompany.name} is active again.`
    : `${paramCompany.name} is inactive: its history stays, but it is no longer offered on new documents.`;
}

// Delete is only possible while nothing references the third party; the backend
// says what is in the way and the answer is then to set it inactive.
async function deleteThirdParty() {
  if (!paramCompany) return;
  const name = paramCompany.name;
  try {
    await api(`/third-parties/${enc(paramCompany.code)}`, 'DELETE');
    await resetParametersForm();
    document.getElementById('param-status').textContent = `${name} deleted.`;
    checkCompaniesSetup();
  } catch (e) {
    document.getElementById('param-status').textContent = e.message;
  }
}

// ---------- roles first: they decide the code and the fields that show

let paramCounter = null;       // new third party: the counter its code will come from (null = typed)

// The fields that depend on a role live in the tabs (renderTrdMore shows the tabs of the roles).
function applyRoleFields(role) {
  if (paramIsLocked && paramCompany) renderTrdMore(paramCompany);
}

async function updateCodePreview(role) {
  const input = document.getElementById('param-ccode');
  if (!role) { paramCounter = null; input.disabled = false; input.placeholder = 'look one up — or tick the roles to create one'; return; }
  let d = { counter: null, code: null };
  try { d = await api(`/third-parties/next-code?role=${enc(role)}`); } catch (e) { /* typed code */ }
  paramCounter = d.counter;
  if (d.counter) {
    input.value = '';
    input.disabled = true;
    input.placeholder = `${d.code} — given when saved`;
  } else {
    input.disabled = false;
    input.placeholder = 'own company: type its code';
  }
  refreshFullCodes();
}

async function onRoleChange(box) {
  const role = readRoles();
  document.getElementById('param-role-code').textContent = role ? '= ' + role : '';
  applyRoleFields(role);
  if (!paramIsLocked || !paramCompany) { trdDupesSoon(); await updateCodePreview(role); return; }  // new: role is sent on Create
  const ok = await patchThirdParty({ role });
  if (!ok) { renderRoles(paramCompany.role); }
}

async function onLocationEdit(el) {
  if (!paramCompany) return;
  const lcode = el.dataset.lcode, field = el.dataset.field;
  const loc = paramCompany.locations.find(l => l.code === lcode);
  const value = el.value.trim();
  if (loc && (loc[field] ?? '') === value) return;
  if (field === 'name' && !value) { el.value = loc.name; return; }
  try {
    const res = await fetch(
      `${API}/third-parties/${encodeURIComponent(paramCompany.code)}/locations/${encodeURIComponent(lcode)}`,
      { method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ [field]: value }) }
    );
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail);
    paramCompany = data;
  } catch (err) {
    el.value = loc ? (loc[field] ?? '') : '';
    document.getElementById('param-status').textContent = err.message || 'Save failed';
  }
}

async function onLocationPick(el, lcode) {
  try {
    const res = await fetch(
      `${API}/third-parties/${encodeURIComponent(paramCompany.code)}/locations/${encodeURIComponent(lcode)}`,
      { method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ fpick: el.checked }) });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail);
    paramCompany = data;
    document.getElementById('param-status').textContent =
      `${lcode}: ${el.checked ? 'delivers through picking lists' : 'delivers directly'}.`;
  } catch (err) {
    el.checked = !el.checked;
    document.getElementById('param-status').textContent = err.message || 'Save failed';
  }
}

function gatherNewBranchRows() {
  const rows = [];
  document.querySelectorAll('#branch-new-tbody tr').forEach(tr => {
    const code = tr.querySelector('.branch-wcode').value.trim();
    const name = tr.querySelector('.branch-wname').value.trim();
    const type = tr.querySelector('.branch-type').value;
    const cur = tr.querySelector('.branch-cur').value.trim();
    if (code) rows.push({ code, name: name || code, type, cur: cur || null });
  });
  return rows;
}

async function saveParametersCompany() {
  const statusEl = document.getElementById('param-status');
  const code = document.getElementById('param-ccode').value.trim();
  const name = document.getElementById('param-cname').value.trim();

  if (!paramIsLocked) {
    const role = readRoles();
    if (!role) { statusEl.textContent = 'Tick the roles first.'; return; }
    if (!name || (!code && !paramCounter)) { statusEl.textContent = paramCounter ? 'Name is required.' : 'Code and Name are required.'; return; }
    const body = {
      code: paramCounter ? null : code, name, role,
      mail: document.getElementById('param-mail').value.trim() || null,
      locations: gatherNewBranchRows(),
      not_duplicate: trdNotDuplicate,
    };
    statusEl.textContent = 'Creating...';
    try {
      const res = await fetch(`${API}/third-parties`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
      });
      const data = await res.json();
      if (!res.ok && res.status === 409 && String(data.detail || '').startsWith('LOOKALIKE:')) {
        statusEl.innerHTML = esc(data.detail.slice(10).trim()) +
          ` <button class="act-btn small" onclick="trdNotDuplicate = true; saveParametersCompany()">It is another company — create it</button>`;
        trdDupesNow();
        return;
      }
      trdNotDuplicate = false;
      if (!res.ok) { statusEl.textContent = data.detail || 'Could not create third party.'; return; }
      loadCompany(data);
      statusEl.textContent = 'Third party created.';
      checkCompaniesSetup();
    } catch (err) {
      statusEl.textContent = 'Could not create third party.';
    }
  } else {
    const locations = gatherNewBranchRows();
    if (!locations.length) { statusEl.textContent = 'No new locations to add.'; return; }
    statusEl.textContent = 'Adding...';
    try {
      for (const l of locations) {
        const res = await fetch(`${API}/third-parties/${encodeURIComponent(paramCompany.code)}/locations`, {
          method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(l),
        });
        const data = await res.json();
        if (!res.ok) { statusEl.textContent = `${l.code}: ${data.detail || 'could not add'}`; return; }
        paramCompany = data;
      }
      loadCompany(paramCompany);
      statusEl.textContent = 'Locations added.';
      checkCompaniesSetup();
    } catch (err) {
      statusEl.textContent = 'Could not add locations.';
    }
  }
}

// --- Third party lookup modal (same pattern as the part lookup) ---

function openCompanyLookup() {
  document.getElementById('company-lookup-input').value = '';
  document.getElementById('company-lookup-results').innerHTML =
    '<p class="empty-msg">Type a search and press Enter, or click Validate.</p>';
  document.getElementById('company-lookup-modal').classList.add('active');
  setTimeout(() => document.getElementById('company-lookup-input').focus(), 50);
}

function closeCompanyLookup() {
  document.getElementById('company-lookup-modal').classList.remove('active');
}

document.getElementById('company-lookup-input').addEventListener('keydown', (e) => {
  if (e.key === 'Enter') runCompanyLookupSearch();
});

function roleSummary(t) {
  return t.role.split('').map(ch => roleCodes.find(c => c.code === ch)?.name ?? ch).join(', ');
}

async function runCompanyLookupSearch() {
  await ensureLocTypes();
  const q = document.getElementById('company-lookup-input').value.trim();
  const el = document.getElementById('company-lookup-results');
  if (!q) return;
  let rows;
  try {
    const res = await fetch(`${API}/third-parties/search?q=${encodeURIComponent(q)}`);
    rows = res.ok ? await res.json() : [];
  } catch (err) {
    el.innerHTML = '<p class="empty-msg">Search failed — is the server running?</p>';
    return;
  }
  if (!rows.length) {
    el.innerHTML = '<p class="empty-msg">No matching third parties.</p>';
    return;
  }
  el.innerHTML = '<table><thead><tr><th>Code</th><th>Name</th><th>Roles</th></tr></thead><tbody>' +
    rows.map(t => `<tr onclick='selectCompanyFromLookup(${JSON.stringify(t.code)})'>
      <td>${t.code}</td><td>${t.name}${t.fact ? '' : ' <span class="flag flag-off">inactive</span>'}</td><td>${roleSummary(t)}</td>
    </tr>`).join('') +
    '</tbody></table>';
}

async function selectCompanyFromLookup(code) {
  closeCompanyLookup();
  await ensureLocTypes();
  const res = await fetch(`${API}/third-parties/${encodeURIComponent(code)}`);
  if (!res.ok) return;
  loadCompany(await res.json());
}


// ── 5.1: the same company never twice ──
// While a new third party's name (or email) is typed, the ones that look like it are listed: same family of roles
// (customer / prospect · supplier / subcontractor / carrier) first, the others greyed with "add the role" — a company
// that is both supplier and subcontractor is ONE third party with two roles.
let trdDupesTimer = null, trdNotDuplicate = false;
const TRD_GROUP = { C: 'CP', P: 'CP', S: 'SMT', M: 'SMT', T: 'SMT', O: 'O' };
const TRD_ROLE_NAME = { O: 'Own company', C: 'Customer', S: 'Supplier', M: 'Subcontractor', T: 'Carrier', P: 'Prospect' };

function trdDupesSoon() {
  if (paramIsLocked) return;
  trdNotDuplicate = false;
  clearTimeout(trdDupesTimer);
  trdDupesTimer = setTimeout(trdDupesNow, 250);
}

async function trdDupesNow() {
  if (paramIsLocked) { trdDupesShow([]); return; }
  const name = document.getElementById('param-cname').value.trim(), mail = document.getElementById('param-mail').value.trim();
  if (name.length < 3 && !mail.includes('@')) { trdDupesShow([]); return; }
  try {
    trdDupesShow(await api(`/third-parties/lookalikes?name=${enc(name)}&mail=${enc(mail)}`));
  } catch (e) { trdDupesShow([]); }
}

function trdDupesShow(list) {
  const box = document.getElementById('trd-dupes');
  if (!box) return;
  if (!list.length) { box.style.display = 'none'; box.innerHTML = ''; return; }
  const ticked = readRoles();
  const fam = r => new Set([...(r || '')].map(c => TRD_GROUP[c] || c));
  const mine = fam(ticked);
  const same = t => !ticked || [...fam(t.role)].some(g => mine.has(g));
  const sorted = [...list.filter(same), ...list.filter(t => !same(t))];
  box.innerHTML = `<div class="dup-head"><b>Already in the software?</b> Click it to open it instead of creating it twice.
      <span class="dup-x" title="Close" onclick="trdDupesShow([])">×</span></div>` + sorted.map(t => {
    const missing = [...ticked].filter(c => !(t.role || '').includes(c));
    const label = missing.length ? `Open it and tick ${missing.map(c => TRD_ROLE_NAME[c]).join(' + ')}` : 'Open it';
    const go = can('TRD', missing.length ? 2 : 1) ? ` onclick="trdOpenDupe('${esc(t.code)}', '${missing.join('')}')" title="${label}"` : '';
    return `<div class="dup-row${same(t) ? '' : ' other'}${go ? ' go' : ''}"${go}>
      <span><b>${esc(t.code)}</b> — ${esc(t.name)}</span>
      <span>${[...(t.role || '')].map(c => TRD_ROLE_NAME[c] || c).join(', ')}${t.fact ? '' : ' · <i>inactive</i>'}</span>
      ${t.city ? `<span>${esc(t.city)}</span>` : ''}${t.vatn ? `<span>VAT ${esc(t.vatn)}</span>` : ''}
      <span class="dup-why">${t.why.map(esc).join(' · ')}</span>
      ${go ? `<span class="dup-go">${label} ›</span>` : ''}
    </div>`;
  }).join('');
  box.style.display = '';
}

async function trdOpenDupe(code, addRoles) {
  try {
    let t = await api(`/third-parties/${enc(code)}`);
    if (addRoles) {
      const role = ROLE_ORDER.split('').filter(c => (t.role || '').includes(c) || addRoles.includes(c)).join('');
      t = await api(`/third-parties/${enc(code)}`, 'PATCH', { role });
    }
    loadCompany(t);
    document.getElementById('param-status').textContent = addRoles
      ? `${t.code} — ${t.name}: ${[...addRoles].map(c => TRD_ROLE_NAME[c]).join(' + ')} ticked. Fill in what the new role needs in its tab.`
      : `${t.code} — ${t.name} opened.`;
  } catch (e) { document.getElementById('param-status').textContent = e.message; }
}


// ── 5.1: merge two third parties (the same company created twice) ──
let MRG = null;
function openMerge() {
  MRG = null;
  document.getElementById('mrg-src').value = paramCompany && !paramCompany.mrg_code ? paramCompany.code : '';
  document.getElementById('mrg-dst').value = '';
  document.getElementById('mrg-body').innerHTML = '';
  document.getElementById('mrg-go').style.display = 'none';
  setMsg('mrg-msg', can('TRD', 3) ? '' : 'Merging needs level 3 on third parties.', can('TRD', 3) ? '' : 'err');
  document.getElementById('merge-modal').classList.add('active');
  document.getElementById(paramCompany ? 'mrg-dst' : 'mrg-src').focus();
}

async function mergePreview() {
  const src = document.getElementById('mrg-src').value.trim(), dst = document.getElementById('mrg-dst').value.trim();
  document.getElementById('mrg-go').style.display = 'none';
  if (!src || !dst) { setMsg('mrg-msg', 'Type both codes: the one that goes, then the one kept.', 'err'); return; }
  try { MRG = await api(`/third-parties/merge/preview?src=${enc(src)}&dst=${enc(dst)}`); }
  catch (e) { document.getElementById('mrg-body').innerHTML = ''; setMsg('mrg-msg', esc(e.message), 'err'); return; }
  setMsg('mrg-msg', '');
  const roles = r => [...(r || '')].map(c => TRD_ROLE_NAME[c] || c).join(' + ');
  const v = x => x === null || x === undefined || x === '' ? '<i>empty</i>' : esc(String(x));
  document.getElementById('mrg-body').innerHTML = `
    <table class="stock-table" data-plain style="margin-bottom:8px;">
      <thead><tr><th></th><th>Goes: ${esc(MRG.src.code)}</th><th>Kept: ${esc(MRG.dst.code)}</th><th>After the merge</th></tr></thead>
      <tbody><tr><td>Name</td><td>${esc(MRG.src.name)}</td><td>${esc(MRG.dst.name)}</td><td><b>${esc(MRG.dst.code)}</b> — ${esc(MRG.dst.name)}</td></tr>
        <tr><td>Roles</td><td>${roles(MRG.src.role)}</td><td>${roles(MRG.dst.role)}</td><td><b>${roles(MRG.role)}</b></td></tr></tbody></table>
    ${MRG.fields.length ? `<b>Both have a value — which one to keep?</b>
      <table class="stock-table" data-plain style="margin:4px 0 8px;"><thead><tr><th>Field</th><th>${esc(MRG.src.code)}</th><th>${esc(MRG.dst.code)}</th></tr></thead>
      <tbody>${MRG.fields.map(f => `<tr><td>${esc(f.label)}</td>
        <td><label><input type="radio" name="mrg-${f.key}" value="src"> ${v(f.src)}</label></td>
        <td><label><input type="radio" name="mrg-${f.key}" value="dst" checked> ${v(f.dst)}</label></td></tr>`).join('')}</tbody></table>` : ''}
    ${MRG.fills.length ? `<div><b>Filled on ${esc(MRG.dst.code)}</b> (empty there): ${MRG.fills.map(f => `${esc(f.label)} = ${v(f.value)}`).join(' · ')}</div>` : ''}
    <div style="margin-top:6px;"><b>Moves to ${esc(MRG.dst.code)}:</b> ${MRG.moves.map(m => `${m.n} ${esc(m.what)}`).join(' · ') || 'nothing else'}</div>
    ${MRG.renamed.length ? `<div>Location code${MRG.renamed.length > 1 ? 's' : ''} already used on ${esc(MRG.dst.code)}, renamed: ${MRG.renamed.map(r =>
      `${esc(r.code)} → ${esc(r.to)}`).join(', ')}</div>` : ''}
    ${MRG.warnings.map(w => `<div style="color:#b00020;">⚠ ${esc(w)}</div>`).join('')}`;
  document.getElementById('mrg-go').style.display = can('TRD', 3) ? '' : 'none';
  document.getElementById('mrg-go').textContent = `Merge ${MRG.src.code} into ${MRG.dst.code}`;
}

async function mergeRun() {
  if (!MRG) return;
  const take = {};
  MRG.fields.forEach(f => { const r = document.querySelector(`input[name="mrg-${f.key}"]:checked`); if (r && r.value === 'src') take[f.key] = 'src'; });
  try {
    const r = await api('/third-parties/merge', 'POST', { src: MRG.src.code, dst: MRG.dst.code, take });
    document.getElementById('merge-modal').classList.remove('active');
    loadCompany(await api(`/third-parties/${enc(r.kept)}`));
    document.getElementById('param-status').textContent = `${r.merged} merged into ${r.kept} — roles ${r.role}.` +
      (r.warnings.length ? ' ' + r.warnings.join(' ') : '');
  } catch (e) { setMsg('mrg-msg', esc(e.message), 'err'); }
}
