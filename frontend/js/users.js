// Freyja — signing in, my account, users, profiles and permissions.

// ═════════════════════════════ Themes ═════════════════════════════
// Each theme only overrides the CSS variables the whole app is built on.
const THEMES = {
  '': 'Freyja (default)',
  warm: 'Warm (classic)',
  blue: 'Blue',
  green: 'Green',
  grey: 'Grey',
  dark: 'Dark',
};

function applyTheme(name) {
  // '' = the default theme, Freyja; "warm" is the original look (no overrides)
  document.documentElement.setAttribute('data-theme', name || 'freyja');
}

// ═════════════════════════════ Signing in ═════════════════════════════

function signOutLocal() {
  ME = null;
  TOKEN = null;
  localStorage.removeItem('sm-token');
  applyTheme('');
  if (typeof freyjaStop === 'function') freyjaStop();
  document.getElementById('user-strip').style.display = 'none';
  showNav(false);
  showScreen('screen-login');
  document.getElementById('login-code').focus();
}

function adoptUser(u) {
  ME = u;
  if (u.token) {
    TOKEN = u.token;
    localStorage.setItem('sm-token', TOKEN);
  }
  MAX_RESULTS = u.nres || 100;
  applyTheme(u.thm);
  const strip = document.getElementById('user-strip');
  strip.style.display = 'flex';
  renderNav();
  showNav(true);
  const where = (u.locs && u.locs.length) ? `${u.locs.length} location(s)` : 'All locations';
  document.getElementById('user-strip-name').textContent =
    `${u.name || ''} ${u.surn || ''}`.trim() + (u.prf_name ? ` — ${u.prf_name}` : '');
  document.getElementById('user-strip-where').textContent = where;
  applyPermissionsToScreen();
  // Freyja the helper, once the person can work (not while a new password is owed)
  if (typeof freyjaStart === 'function' && !u.fchg) freyjaStart();
}

async function doLogin() {
  const code = document.getElementById('login-code').value.trim();
  const password = document.getElementById('login-password').value;
  if (!code || !password) { setMsg('login-msg', 'Enter your user code and password.', 'err'); return; }
  setMsg('login-msg', 'Signing in…');
  try {
    const u = await api('/auth/login', 'POST', { code, password });
    document.getElementById('login-password').value = '';
    setMsg('login-msg', '');
    adoptUser(u);
    // The app opens either way: a forced password change sits on top of it, so
    // closing the box leaves the person on the welcome screen, not signed out.
    showScreen('screen-welcome');
    if (typeof checkBackupWarning === 'function') checkBackupWarning();
    if (u.fchg) {
      openMyAccount();
      setMsg('acct-msg', 'Choose your own password before you start.', 'warn');
    }
  } catch (e) {
    setMsg('login-msg', esc(e.message), 'err');
  }
}

async function doLogout() {
  try { await api('/auth/logout', 'POST'); } catch (e) { /* signing out always works */ }
  signOutLocal();
}

// Reuse a session still stored in this browser, so a reload does not sign out.
async function resumeSession() {
  if (!TOKEN) return false;
  try {
    const u = await api('/auth/me');
    if (!u) return false;
    adoptUser(u);
    return true;
  } catch (e) {
    TOKEN = null;
    localStorage.removeItem('sm-token');
    return false;
  }
}

// ═════════════════════════════ What this person can see ═════════════════════════════

// Tiles and buttons the person has no permission for are hidden, so the screen
// only ever offers what will actually work.
const TILE_PERMS = [
  ['tile-parts', 'PAR'], ['tile-reorder', 'REO'], ['tile-po', 'PO'],
  ['tile-receipts', 'RCV'], ['tile-movements', 'MOV'], ['tile-invoices', 'INV'],
];

function applyPermissionsToScreen() {
  for (const [id, dom] of TILE_PERMS) {
    const el = document.getElementById(id);
    if (el) el.style.display = can(dom, 1) ? '' : 'none';
  }
  const params = document.getElementById('tile-params');
  if (params) params.style.display = (can('TRD', 1) || can('USR', 1) || can('SET', 1) || can('LOG', 1) || can('FIN', 1)) ? '' : 'none';
  const usersTab = document.getElementById('param-tab-btn-users');
  if (usersTab) usersTab.style.display = can('USR', 1) ? '' : 'none';
  const trdTab = document.getElementById('param-tab-btn-company');
  if (trdTab) trdTab.style.display = can('TRD', 1) ? '' : 'none';
  const codTab = document.getElementById('param-tab-btn-codes');
  if (codTab) codTab.style.display = can('SET', 1) ? '' : 'none';
  const impTab = document.getElementById('param-tab-btn-import');
  if (impTab) impTab.style.display = ['TRD', 'PAR', 'PSU', 'MOV', 'RES'].some(d => can(d, 2)) ? '' : 'none';
  const finTab = document.getElementById('param-tab-btn-fin');
  if (finTab) finTab.style.display = can('FIN', 1) ? '' : 'none';
  const admTab = document.getElementById('param-tab-btn-admin');
  if (admTab) admTab.style.display = can('LOG', 1) ? '' : 'none';
}

// ═════════════════════════════ My account ═════════════════════════════

function openMyAccount() {
  document.getElementById('acct-who').textContent =
    `${ME.name || ''} ${ME.surn || ''}`.trim() + ` (${ME.code})`;
  document.getElementById('acct-profile').textContent = ME.prf_name || 'No profile';
  document.getElementById('acct-nres').value = ME.nres || 100;
  const sel = document.getElementById('acct-theme');
  sel.innerHTML = Object.entries(THEMES).map(([v, n]) => `<option value="${v}">${esc(n)}</option>`).join('');
  sel.value = ME.thm || '';
  document.getElementById('acct-old').value = '';
  document.getElementById('acct-new').value = '';
  document.getElementById('acct-new2').value = '';
  setMsg('acct-msg', '');
  document.getElementById('my-account-modal').classList.add('active');
}

function closeMyAccount() { document.getElementById('my-account-modal').classList.remove('active'); }

// Live preview: the person sees the colours before saving.
function previewTheme() { applyTheme(document.getElementById('acct-theme').value); }

async function saveMyPrefs() {
  const thm = document.getElementById('acct-theme').value;
  const nres = parseInt(document.getElementById('acct-nres').value, 10);
  try {
    const u = await api('/auth/me', 'PATCH', { thm, nres });
    adoptUser(Object.assign(u, { token: TOKEN }));
    setMsg('acct-msg', 'Saved.', 'ok');
  } catch (e) { setMsg('acct-msg', esc(e.message), 'err'); }
}

async function saveMyPassword() {
  const oldp = document.getElementById('acct-old').value;
  const p1 = document.getElementById('acct-new').value;
  const p2 = document.getElementById('acct-new2').value;
  if (p1 !== p2) { setMsg('acct-msg', 'The two new passwords are not the same.', 'err'); return; }
  if (p1.length < 6) { setMsg('acct-msg', 'A password needs at least 6 characters.', 'err'); return; }
  try {
    await api('/auth/password', 'POST', { old: oldp, new: p1 });
    const wasForced = !!ME.fchg;
    ME.fchg = 0;
    // Until the password was changed the app answered nothing, so the welcome
    // screen came up greyed out. Let it look at the data again now.
    if (wasForced) await checkCompaniesSetup();
    if (wasForced && typeof freyjaStart === 'function') freyjaStart();
    document.getElementById('acct-old').value = '';
    document.getElementById('acct-new').value = '';
    document.getElementById('acct-new2').value = '';
    setMsg('acct-msg', 'Password changed.', 'ok');
  } catch (e) { setMsg('acct-msg', esc(e.message), 'err'); }
}

// ═════════════════════════════ Users tab ═════════════════════════════

let PRM_DOMAINS = [];      // [{code, name, des}]
let PRM_LEVELS = [];       // [{code, name, des}]
let USER_LIST = [];
let ALL_LOCS = [];
let EDIT_USER = null;      // the user currently open in the form

async function loadUsersTab() {
  if (!can('USR', 1)) return;
  if (!PRM_DOMAINS.length) {
    const d = await api('/permission-domains');
    PRM_DOMAINS = d.domains; PRM_LEVELS = d.levels;
  }
  if (!ALL_LOCS.length) {
    try { ALL_LOCS = await api('/locations'); } catch (e) { ALL_LOCS = []; }
  }
  await refreshUserList();
  newUser();
}

async function refreshUserList() {
  USER_LIST = await api('/users');
  const rows = USER_LIST.map(u => `
    <tr onclick="openUser('${esc(u.code)}')" ${u.fact ? '' : 'style="opacity:.55;"'}>
      <td>${u.fprf ? '<b>Profile</b>' : 'User'}</td>
      <td>${esc(u.code)}</td>
      <td>${esc(u.name)} ${esc(u.surn || '')}</td>
      <td>${esc(u.prf_name || '')}</td>
      <td>${esc(u.mail || '')}</td>
      <td>${u.fact ? 'Yes' : 'No'}</td>
      <td>${esc((u.dlog || '').slice(0, 16))}</td>
    </tr>`).join('');
  document.getElementById('user-tbody').innerHTML =
    rows || '<tr><td colspan="7" class="empty-msg">No users yet.</td></tr>';
}

function profileOptions(selected) {
  const opts = USER_LIST.filter(u => u.fprf)
    .map(p => `<option value="${esc(p.code)}" ${p.code === selected ? 'selected' : ''}>${esc(p.name)}</option>`).join('');
  return `<option value="">— none —</option>` + opts;
}

function newUser() {
  EDIT_USER = null;
  document.getElementById('usr-code').value = '';
  document.getElementById('usr-code').disabled = false;
  document.getElementById('usr-name').value = '';
  document.getElementById('usr-surn').value = '';
  document.getElementById('usr-mail').value = '';
  document.getElementById('usr-fprf').checked = false;
  document.getElementById('usr-fact').checked = true;
  document.getElementById('usr-pwd').value = '';
  document.getElementById('usr-prf').innerHTML = profileOptions('');
  document.getElementById('usr-save-btn').textContent = 'Create';
  document.getElementById('usr-del-btn').style.display = 'none';
  document.getElementById('usr-reset-btn').style.display = 'none';
  document.getElementById('usr-reset-row').style.display = 'none';
  document.getElementById('usr-pwd-row').style.display = '';
  renderPermissionGrid({});
  renderLocationPicker([]);
  setMsg('usr-msg', '');
  onProfileToggle();
}

async function openUser(code) {
  const u = await api(`/users/${enc(code)}`);
  EDIT_USER = u;
  document.getElementById('usr-code').value = u.code;
  document.getElementById('usr-code').disabled = !can('USR', 2);   // the code can be corrected
  document.getElementById('usr-name').value = u.name || '';
  document.getElementById('usr-surn').value = u.surn || '';
  document.getElementById('usr-mail').value = u.mail || '';
  document.getElementById('usr-fprf').checked = !!u.fprf;
  document.getElementById('usr-fact').checked = !!u.fact;
  document.getElementById('usr-prf').innerHTML = profileOptions(u.prf_code || '');
  document.getElementById('usr-save-btn').textContent = 'Save';
  document.getElementById('usr-del-btn').style.display = can('USR', 3) ? '' : 'none';
  document.getElementById('usr-reset-btn').style.display = (!u.fprf && can('USR', 3)) ? '' : 'none';
  document.getElementById('usr-reset-row').style.display = (!u.fprf && can('USR', 3)) ? '' : 'none';
  document.getElementById('usr-pwd-row').style.display = 'none';
  // Own levels only, so a blank cell keeps meaning "follow the profile".
  const own = await ownLevels(u.code);
  renderPermissionGrid(own, u);
  renderLocationPicker(u.locs || []);
  setMsg('usr-msg', '');
  onProfileToggle();
}

// The permission rows stored against this person alone (not their profile's).
async function ownLevels(code) {
  const u = USER_LIST.find(x => x.code === code);
  const full = await api(`/users/${enc(code)}`);
  // load_user merges the profile in, so ask the grid to show the difference:
  // a level equal to the profile's and not set personally shows as inherited.
  const prof = full.prf_code ? (await api(`/users/${enc(full.prf_code)}`)).perms : {};
  const out = {};
  for (const [dom, lvl] of Object.entries(full.perms || {})) {
    if (prof[dom] === undefined || prof[dom] !== lvl) out[dom] = lvl;
  }
  return out;
}

function renderPermissionGrid(own, user) {
  const isProfile = document.getElementById('usr-fprf').checked;
  const inherited = (user && user.perms) || {};
  const rows = PRM_DOMAINS.map(d => {
    const mine = own[d.code];
    const eff = inherited[d.code] ?? 0;
    const opts = PRM_LEVELS.map(l =>
      `<option value="${l.code}" ${String(mine) === String(l.code) ? 'selected' : ''}>${esc(l.name)}</option>`).join('');
    const blank = `<option value="" ${mine === undefined ? 'selected' : ''}>${isProfile ? '— none —' : '— follow profile —'}</option>`;
    return `<tr>
      <td title="${esc(d.des || '')}">${esc(d.name)}</td>
      <td><select class="prm-sel" data-dom="${esc(d.code)}">${blank}${opts}</select></td>
      <td class="hint" style="margin:0;">${isProfile ? '' : 'now: ' + esc(levelName(eff))}</td>
    </tr>`;
  }).join('');
  document.getElementById('prm-tbody').innerHTML = rows;
}

function levelName(lvl) {
  const l = PRM_LEVELS.find(x => String(x.code) === String(lvl));
  return l ? l.name : lvl;
}

function renderLocationPicker(selected) {
  const sel = new Set((selected || []).map(Number));
  const own = ALL_LOCS.filter(l => l.fown);
  document.getElementById('usr-locs').innerHTML = own.map(l => `
    <label style="display:inline-flex; align-items:center; gap:5px; margin-right:14px;">
      <input type="checkbox" class="usr-loc" value="${l.id}" ${sel.has(l.id) ? 'checked' : ''}>
      ${esc(l.full)} — ${esc(l.name)}
    </label>`).join('') || '<span class="hint" style="margin:0;">No own locations yet.</span>';
  loadDeps().then(() => {
    const cur = EDIT_USER ? EDIT_USER.dep_code : null;
    document.getElementById('usr-dep').innerHTML = depOptions(cur, EDIT_USER ? EDIT_USER.own : null);
  });
  const home = EDIT_USER ? EDIT_USER.dloc : null;
  document.getElementById('usr-dloc').innerHTML = '<option value="">— none —</option>' + own.map(l =>
    `<option value="${l.id}" ${Number(home) === l.id ? 'selected' : ''}>${esc(l.full)} — ${esc(l.name)}</option>`).join('');
}

function onProfileToggle() {
  const isProfile = document.getElementById('usr-fprf').checked;
  document.getElementById('usr-prf-row').style.display = isProfile ? 'none' : '';
  document.getElementById('usr-loc-row').style.display = isProfile ? 'none' : '';
  if (!EDIT_USER) document.getElementById('usr-pwd-row').style.display = isProfile ? 'none' : '';
  // Redraw so the blank option reads correctly for a profile.
  const own = {};
  document.querySelectorAll('.prm-sel').forEach(s => { if (s.value !== '') own[s.dataset.dom] = Number(s.value); });
  renderPermissionGrid(own, EDIT_USER);
}

function collectPerms() {
  const perms = {};
  document.querySelectorAll('.prm-sel').forEach(s => {
    if (s.value !== '') perms[s.dataset.dom] = Number(s.value);
  });
  return perms;
}

function collectLocs() {
  return Array.from(document.querySelectorAll('.usr-loc:checked')).map(c => Number(c.value));
}

async function saveUser() {
  const isProfile = document.getElementById('usr-fprf').checked;
  const body = {
    code: document.getElementById('usr-code').value.trim(),
    name: document.getElementById('usr-name').value.trim(),
    surn: document.getElementById('usr-surn').value.trim(),
    mail: document.getElementById('usr-mail').value.trim(),
    fprf: isProfile ? 1 : 0,
    fact: document.getElementById('usr-fact').checked ? 1 : 0,
    prf: isProfile ? '' : document.getElementById('usr-prf').value,
    locs: isProfile ? [] : collectLocs(),
    dloc: isProfile ? 0 : Number(document.getElementById('usr-dloc').value || 0),
    dep: isProfile ? '' : document.getElementById('usr-dep').value,
  };
  try {
    let code;
    if (EDIT_USER) {
      const saved = await api(`/users/${enc(EDIT_USER.code)}`, 'PATCH', body);
      code = saved.code;        // may be a new code: the account was renamed
    } else {
      body.password = document.getElementById('usr-pwd').value;
      const created = await api('/users', 'POST', body);
      code = created.code;
    }
    // The account is saved at this point. If the permissions are refused the
    // screen still has to follow the account, or a rename would leave the form
    // pointing at a code that no longer exists.
    let permError = null;
    if (can('USR', 3)) {
      try { await api(`/users/${enc(code)}/permissions`, 'PUT', { perms: collectPerms() }); }
      catch (e) { permError = e.message; }
    }
    await refreshUserList();
    await openUser(code);
    if (ME && ME.id === (EDIT_USER && EDIT_USER.id)) await resumeSession();  // my own rights may have changed
    setMsg('usr-msg', permError ? esc(permError) : 'Saved.', permError ? 'err' : 'ok');
  } catch (e) {
    setMsg('usr-msg', esc(e.message), 'err');
  }
}

async function deleteUser() {
  if (!EDIT_USER) return;
  try {
    await api(`/users/${enc(EDIT_USER.code)}`, 'DELETE');
    await refreshUserList();
    newUser();
    setMsg('usr-msg', 'Deleted.', 'ok');
  } catch (e) { setMsg('usr-msg', esc(e.message), 'err'); }
}

async function resetUserPassword() {
  if (!EDIT_USER) return;
  const p = document.getElementById('usr-newpwd').value;
  if (!p || p.length < 6) { setMsg('usr-msg', 'Type a new password of at least 6 characters.', 'err'); return; }
  try {
    await api(`/users/${enc(EDIT_USER.code)}/password`, 'POST', { password: p });
    document.getElementById('usr-newpwd').value = '';
    setMsg('usr-msg', `Password set. ${esc(EDIT_USER.code)} will be asked to choose their own at the next sign-in.`, 'ok');
  } catch (e) { setMsg('usr-msg', esc(e.message), 'err'); }
}

async function loadSessions() {
  try {
    const rows = await api('/sessions?limit=50');
    document.getElementById('ses-tbody').innerHTML = rows.map(s => `
      <tr>
        <td>${esc(s.code)}</td>
        <td>${esc(s.name)} ${esc(s.surn || '')}</td>
        <td>${esc((s.dcre || '').slice(0, 16))}</td>
        <td>${esc((s.dlast || '').slice(0, 16))}</td>
        <td>${esc(s.addr || '')}</td>
        <td>${s.live ? 'Signed in' : 'Ended'}</td>
      </tr>`).join('') || '<tr><td colspan="6" class="empty-msg">No sign-ins recorded yet.</td></tr>';
  } catch (e) { /* not allowed to see the log */ }
}

// ═════════════════════════════ Currencies (General tab) ═════════════════════════════

let CURRENCIES = [];

async function loadCurrencies() {
  try { CURRENCIES = await api('/currencies'); } catch (e) { CURRENCIES = []; }
  renderCurrencies();
}

function renderCurrencies() {
  const editable = can('SET', 2);
  document.getElementById('cur-tbody').innerHTML = CURRENCIES.map((c, i) => `
    <tr>
      <td><input class="cell-input cur-code" value="${esc(c.code)}" maxlength="3" placeholder="EUR"
                 style="text-transform:uppercase;"
                 ${c.code && !c.isNew ? 'readonly' : ''} ${editable ? '' : 'readonly'}></td>
      <td><input class="cell-input cur-name" value="${esc(c.name || '')}" ${editable ? '' : 'readonly'}></td>
      <td><input class="cell-input cur-sym" value="${esc(c.sym || '')}" maxlength="4" placeholder="€" ${editable ? '' : 'readonly'}></td>
      <td><input class="cell-input cur-rate" type="number" step="0.000001" min="0"
                 value="${c.fbase ? 1 : (c.rate ?? '')}" ${c.fbase || !editable ? 'readonly' : ''}></td>
      <td style="text-align:center;"><input type="radio" name="cur-base" class="cur-base"
             ${c.fbase ? 'checked' : ''} ${editable ? '' : 'disabled'} onchange="renderCurrenciesKeepValues(${i})"></td>
      <td>${c.ddat ? esc(utcLocal(c.ddat)) : 'never'}</td>
      <td>${editable ? `<button class="act-btn" onclick="removeCurrencyRow(${i})">Remove</button>` : ''}</td>
    </tr>`).join('');
}

// Keep what is typed before redrawing (ticking a new base makes its rate read-only).
function collectCurrencyRows() {
  const codes = document.querySelectorAll('.cur-code');
  const names = document.querySelectorAll('.cur-name');
  const syms = document.querySelectorAll('.cur-sym');
  const rates = document.querySelectorAll('.cur-rate');
  const bases = document.querySelectorAll('.cur-base');
  return Array.from(codes).map((c, i) => ({
    code: c.value.trim().toUpperCase(),
    name: names[i].value.trim(),
    sym: syms[i].value.trim(),
    rate: rates[i].value === '' ? null : Number(rates[i].value),
    fbase: bases[i].checked ? 1 : 0,
    ddat: CURRENCIES[i] ? CURRENCIES[i].ddat : null,
    isNew: CURRENCIES[i] ? CURRENCIES[i].isNew : true,
  }));
}

function renderCurrenciesKeepValues(baseIndex) {
  CURRENCIES = collectCurrencyRows().map((c, i) => Object.assign(c, { fbase: i === baseIndex ? 1 : 0 }));
  renderCurrencies();
}

function addCurrencyRow() {
  CURRENCIES = collectCurrencyRows();
  CURRENCIES.push({ code: '', name: '', sym: '', rate: 1, fbase: 0, ddat: null, isNew: true });
  renderCurrencies();
}

function removeCurrencyRow(i) {
  CURRENCIES = collectCurrencyRows();
  CURRENCIES.splice(i, 1);
  renderCurrencies();
}

async function saveCurrencies() {
  const rows = collectCurrencyRows();
  try {
    CURRENCIES = await api('/currencies', 'PUT', rows);
    renderCurrencies();
    RATE_CACHE = {};
    setMsg('cur-msg', 'Saved.', 'ok');
  } catch (e) { setMsg('cur-msg', esc(e.message), 'err'); }
}

// Used by the transfer and receipt screens to fill the rate field in.
let RATE_CACHE = {};
async function lookupRate(src, dst) {
  if (!src || !dst || src === dst) return 1;
  const key = `${src}>${dst}`;
  if (RATE_CACHE[key] !== undefined) return RATE_CACHE[key];
  try {
    const r = await api(`/exchange-rate?src=${enc(src)}&dst=${enc(dst)}`);
    RATE_CACHE[key] = r.rate;
    return r.rate;
  } catch (e) { return null; }
}
