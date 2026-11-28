// Freyja — core
// API access, screen switching, shared helpers, setup gate. Loaded first.

const API = '/api';
let MAX_RESULTS = 100;   // overridden by the signed-in person's own setting

// The signed-in person: who they are, what they may do, where they work.
// Filled by signIn() in users.js; null while nobody is signed in.
let ME = null;
let TOKEN = localStorage.getItem('sm-token') || null;

function can(dom, lvl = 1) {
  return !!ME && Number((ME.perms || {})[dom] || 0) >= lvl;
}

// Every call to the API carries the session token, including the plain fetch()
// calls the older screens make. Done once here so no screen can forget it.
const _fetch = window.fetch.bind(window);
window.fetch = function (input, init) {
  const url = typeof input === 'string' ? input : (input && input.url) || '';
  if (!TOKEN || !url.startsWith(API)) return _fetch(input, init);
  const opts = Object.assign({}, init);
  const headers = new Headers((init && init.headers) || (typeof input !== 'string' && input.headers) || {});
  headers.set('X-Token', TOKEN);
  opts.headers = headers;
  return _fetch(input, opts);
};

function showScreen(id, tab) {
  document.querySelectorAll('.screen').forEach(s => s.classList.remove('active'));
  document.getElementById(id).classList.add('active');
  if (typeof markNavActive === 'function') markNavActive(id, tab);
  if (id === 'screen-welcome') {
    checkCompaniesSetup();
    if (typeof loadDashboard === 'function' && ME) loadDashboard();
  }
}

// ===================== SHARED HELPERS =====================

const enc = encodeURIComponent;
function esc(v) {
  return String(v ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}
function num(v, d = 2) { return v === null || v === undefined ? '—' : Number(v).toFixed(d); }
function qtyFmt(v) { return v === null || v === undefined ? '—' : Number(v).toLocaleString('en-IE', { maximumFractionDigits: 3 }); }
// One way to show a date everywhere: 27/11/2026 (and 27/11/2026 16:13 with a time).
const _p2 = n => String(n).padStart(2, '0');
function fmtDate(v) {
  if (!v) return '';
  if (typeof v === 'string') {
    const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(v);
    if (m) return `${m[3]}/${m[2]}/${m[1]}`;
    return v;
  }
  return isNaN(v) ? '' : `${_p2(v.getDate())}/${_p2(v.getMonth() + 1)}/${v.getFullYear()}`;
}
// A stamp the database wrote in UTC ('YYYY-MM-DD HH:MM:SS'), shown in local time.
// A plain date (older rows) is shown as a date.
function utcLocal(s) {
  if (!s) return '';
  if (/^\d{4}-\d{2}-\d{2}$/.test(s)) return fmtDate(s);
  const d = new Date(s.replace(' ', 'T') + 'Z');
  return isNaN(d) ? s : `${fmtDate(d)} ${_p2(d.getHours())}:${_p2(d.getMinutes())}`;
}
// An amount with its currency, the same way on every screen: EUR 1,198.33
function money(v, cur) {
  if (v === null || v === undefined || v === '') return '—';
  const n = Number(v).toLocaleString('en-IE', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  return cur ? `${cur} ${n}` : n;
}

function setMsg(id, text, kind = '') {
  const el = document.getElementById(id);
  el.className = 'msg' + (kind ? ' ' + kind : '');
  el.innerHTML = kind === 'err' && text ? `<span class="oops-face" title="Oops"></span>${text}` : text;
}
// Home location: every location picker opens on the person's own warehouse
// (Parameters > Users). They can still switch to any location they may use.
function homeLocId() { return ME && ME.dloc ? ME.dloc : null; }
function setHomeLoc(selectId) {
  const sel = document.getElementById(selectId);
  const h = homeLocId();
  if (sel && h && sel.querySelector(`option[value="${h}"]`)) sel.value = String(h);
}

// Customer traffic light: G green, O orange, R red.
const LIGHT = { G: ['#2e9e44', 'Green — no problem'], O: ['#f08a00', 'Orange — be careful'], R: ['#d32f2f', 'Red — blocked'] };
function lightDot(cst, title) {
  const [c, t] = LIGHT[cst || 'G'] || LIGHT.G;
  return `<span class="light-dot" style="background:${c};" title="${esc(title || t)}"></span>`;
}
// One line about a customer's credit: light, reason, what is owed / overdue.
function creditLine(cr, cur) {
  if (!cr) return '';
  const [, t] = LIGHT[cr.cst || 'G'] || LIGHT.G;
  return `${lightDot(cr.cst)} <b>${esc(t)}</b>${cr.cstr ? ' — ' + esc(cr.cstr) : ''}` +
    (cr.owed ? ` · owes <b>${esc(cur || '')} ${num(cr.owed)}</b>` : '') +
    (cr.overdue ? ` · <span style="color:#d32f2f;">overdue ${num(cr.overdue)}</span>` : '');
}

// Printable documents open in a new tab, which cannot carry the X-Token
// header — so the session goes in the query string (the server accepts it there).
function printDoc(path) {
  window.open(`${path}${path.includes('?') ? '&' : '?'}token=${encodeURIComponent(TOKEN || '')}`, '_blank');
}
function todayIso() { return new Date().toISOString().slice(0, 10); }

// fetch JSON; throws Error(detail) on HTTP errors so callers can show the message.
// Freyja the dog: asleep when there is nothing to do, upside down when something went wrong.
function freyjaNap(html) {
  return `<div class="freyja-state"><img src="/static/design/freyja-nap.jpg" alt="Freyja asleep"><span>${html}</span></div>`;
}
function freyjaOops(html) {
  return `<div class="freyja-state"><img src="/static/design/freyja-oops.jpg" alt="Freyja upside down"><span>${html}</span></div>`;
}
// The server cannot be reached: one banner at the bottom, gone as soon as it answers again.
function serverLost(lost) {
  let b = document.getElementById('server-lost');
  if (!lost) { if (b) b.remove(); return; }
  if (b) return;
  b = document.createElement('div');
  b.id = 'server-lost';
  b.innerHTML = freyjaOops('<b>Oops, something is upside down.</b><br>Freyja cannot reach its server. ' +
    'Check the computer it runs on is on, then try again.');
  document.body.appendChild(b);
}

async function api(path, method = 'GET', body = undefined) {
  const headers = {};
  if (body !== undefined) headers['Content-Type'] = 'application/json';
  if (TOKEN) headers['X-Token'] = TOKEN;
  let res;
  try {
    res = await fetch(`${API}${path}`, {
      method,
      headers,
      body: body !== undefined ? JSON.stringify(body) : undefined,
    });
  } catch (e) {
    serverLost(true);
    throw new Error('Freyja cannot reach its server — is it running?');
  }
  serverLost(false);
  let data = null;
  try { data = await res.json(); } catch (e) { /* empty */ }
  // 401 on the sign-in call itself just means the code or password is wrong.
  // Anywhere else it means the session ran out or was closed somewhere else.
  if (res.status === 401 && !path.startsWith('/auth/login')) {
    signOutLocal();
    throw new Error('Your session has ended — please sign in again');
  }
  if (!res.ok) throw new Error((data && data.detail) ? (typeof data.detail === 'string' ? data.detail : JSON.stringify(data.detail)) : `Error ${res.status}`);
  return data;
}

// Two-click delete / destructive buttons (no browser confirm dialogs).
function armed(btn) {
  if (btn.dataset.armed) return true;
  btn.dataset.armed = '1';
  const label = btn.textContent;
  btn.textContent = 'Sure?';
  setTimeout(() => { if (btn.isConnected) { delete btn.dataset.armed; btn.textContent = label; } }, 3000);
  return false;
}

let supplierList = [];   // third parties with role S
async function ensureSupplierList(force = false) {
  if (supplierList.length && !force) return;
  try { supplierList = await api('/third-parties?role=S'); } catch (e) { supplierList = []; }
  document.getElementById('supplier-list').innerHTML =
    supplierList.map(s => `<option value="${esc(s.code)}">${esc(s.name)}</option>`).join('');
}

let poStatLabels = {};
async function ensurePOStatLabels() {
  if (Object.keys(poStatLabels).length) return;
  try {
    const codes = await api('/codes/orh.stat.PO');
    poStatLabels = Object.fromEntries(codes.map(c => [c.code, c.name]));
  } catch (e) { poStatLabels = {}; }
}
function statBadge(stat) { return `<span class="stat-${stat}" style="font-weight:600;">${esc(poStatLabels[stat] ?? stat)}</span>`; }

// --- Gate the screens behind having ≥1 company set up ---

async function checkCompaniesSetup() {
  let companies = [];
  try { companies = await api('/third-parties?role=O'); } catch (e) { companies = []; }
  const tiles = document.querySelectorAll('.welcome-tiles .tile');
  const msg = document.getElementById('no-company-msg');
  if (companies.length === 0) {
    tiles.forEach(t => t.classList.add('disabled'));
    msg.style.display = 'block';
  } else {
    tiles.forEach(t => t.classList.remove('disabled'));
    msg.style.display = 'none';
  }
  return companies;
}

// ── Part type-ahead ─────────────────────────────────────────────────────────
// Any input with data-part suggests parts as you type (SKU, name, 2nd part number or brand; '*' works).
// ↑ ↓ to move, Enter or a click to take one, Esc to close. Taking one puts the SKU in the field and fires
// its 'change' (so the line fills in as if typed). data-part="made" lists made parts only;
// data-part-enter also presses Enter for the field (search boxes that act on Enter).
const PART_AC = { box: null, input: null, rows: [], on: -1, timer: null, seq: 0 };

function partAcClose() {
  if (PART_AC.box) PART_AC.box.style.display = 'none';
  PART_AC.input = null; PART_AC.rows = []; PART_AC.on = -1;
}

function partAcPick(i) {
  const inp = PART_AC.input, r = PART_AC.rows[i];
  if (!inp || !r) return;
  partAcClose();
  inp.value = r.sku;
  inp.dispatchEvent(new Event('change', { bubbles: true }));
  if (inp.hasAttribute('data-part-enter')) inp.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
}

function partAcRender(total) {
  const b = PART_AC.box, inp = PART_AC.input;
  if (!b || !inp) return;
  const r = inp.getBoundingClientRect();
  Object.assign(b.style, { display: '', left: `${r.left + window.scrollX}px`, top: `${r.bottom + window.scrollY + 2}px`,
                           minWidth: `${Math.max(r.width, 420)}px` });
  b.innerHTML = PART_AC.rows.map((p, i) => `<div class="part-ac-row${i === PART_AC.on ? ' on' : ''}" data-i="${i}">
      <b>${esc(p.sku)}</b> <span>${esc(p.name || '')}</span>
      <span class="part-ac-meta">${[p.brand, p.sku2, p.unit].filter(Boolean).map(esc).join(' · ')}</span></div>`).join('')
    + (PART_AC.rows.length ? (total > PART_AC.rows.length ? `<div class="part-ac-more">${total - PART_AC.rows.length} more — type more letters</div>` : '')
                           : '<div class="part-ac-more">No part found</div>');
}

async function partAcSearch(inp) {
  const text = inp.value.trim();
  if (text.replace(/\*/g, '').length < 2) { partAcClose(); return; }
  const seq = ++PART_AC.seq;
  let d;
  try { d = await api(`/parts/search?q=${enc(text)}&limit=12${inp.dataset.part === 'made' ? '&made=true' : ''}`); }
  catch (e) { return; }
  if (seq !== PART_AC.seq || document.activeElement !== inp) return;     // a newer search, or left the field
  if (!PART_AC.box) {
    PART_AC.box = document.createElement('div');
    PART_AC.box.className = 'part-ac';
    PART_AC.box.addEventListener('mousedown', ev => {                   // mousedown: keep the focus in the field
      ev.preventDefault();
      const row = ev.target.closest('.part-ac-row');
      if (row) partAcPick(Number(row.dataset.i));
    });
    document.body.appendChild(PART_AC.box);
  }
  PART_AC.input = inp; PART_AC.rows = d.results; PART_AC.on = d.results.length ? 0 : -1;
  partAcRender(d.total);
}

document.addEventListener('input', ev => {
  const inp = ev.target;
  if (!(inp instanceof HTMLInputElement) || !inp.hasAttribute('data-part')) return;
  clearTimeout(PART_AC.timer);
  PART_AC.timer = setTimeout(() => partAcSearch(inp), 180);
});

// capture: runs before the field's own onkeydown, so Enter takes the suggestion rather than the half-typed text
document.addEventListener('keydown', ev => {
  if (!PART_AC.input || ev.target !== PART_AC.input || !PART_AC.box || PART_AC.box.style.display === 'none') return;
  const n = PART_AC.rows.length;
  if (ev.key === 'ArrowDown' || ev.key === 'ArrowUp') {
    if (!n) return;
    ev.preventDefault();
    PART_AC.on = (PART_AC.on + (ev.key === 'ArrowDown' ? 1 : -1) + n) % n;
    partAcRender(0);
    PART_AC.box.querySelector('.part-ac-row.on')?.scrollIntoView({ block: 'nearest' });
  } else if ((ev.key === 'Enter' || ev.key === 'Tab') && PART_AC.on >= 0) {
    if (ev.key === 'Enter') { ev.preventDefault(); ev.stopPropagation(); }
    partAcPick(PART_AC.on);
  } else if (ev.key === 'Escape') {
    ev.stopPropagation(); partAcClose();
  }
}, true);

document.addEventListener('focusout', ev => { if (ev.target === PART_AC.input) setTimeout(partAcClose, 120); });
window.addEventListener('resize', partAcClose);
document.addEventListener('scroll', ev => { if (PART_AC.input && !PART_AC.box?.contains(ev.target)) partAcClose(); }, true);
