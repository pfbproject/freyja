// Freyja — DDMRP: Parameters > DDMRP (ADU, profiles, demand adjustment
// factors, Recalculate now → validate), the Buffers screen (planning, execution alerts),
// and the buffer drawing every screen shares (card, mini bar, history chart).

let DDMRP_PROFILES = [];
let DDM_LOCS = [];

async function ddmrpProfiles() {
  if (!DDMRP_PROFILES.length) {
    try { DDMRP_PROFILES = (await api('/ddmrp/setup')).profiles; } catch (e) { DDMRP_PROFILES = []; }
  }
  return DDMRP_PROFILES;
}

const ddmDate = s => s ? new Date(s.slice(0, 10) + 'T00:00:00').toLocaleDateString('en-IE') : '';

// ══════════════ Parameters > DDMRP ══════════════
async function loadDdmrpTab() {
  let d;
  try { d = await api('/ddmrp/setup'); } catch (e) { setMsg('ddm-msg', esc(e.message), 'err'); return; }
  if (!DDM_LOCS.length) {
    try { DDM_LOCS = (await api('/locations')).filter(l => l.fown); } catch (e) { DDM_LOCS = []; }
  }
  DDMRP_PROFILES = d.profiles;
  const ok = can('SET', 2), edit = ok ? '' : ' disabled';
  const st = d.settings;
  document.getElementById('ddm-method').value = st.adu_method;
  document.getElementById('ddm-days').value = st.adu_days;
  document.getElementById('ddm-fwd').value = st.adu_fwd_days;
  document.getElementById('ddm-blend').value = st.adu_blend;
  document.getElementById('ddm-spike').value = st.spike_pct;
  document.getElementById('ddm-horizon').value = st.horizon;
  ['ddm-method', 'ddm-days', 'ddm-fwd', 'ddm-blend', 'ddm-spike', 'ddm-horizon'].forEach(id => document.getElementById(id).disabled = !ok);
  ddmMethodShown();
  document.getElementById('ddm-tbody').innerHTML = d.profiles.map(p => ddmrpRow(p, edit)).join('');
  document.getElementById('ddm-daf').innerHTML = d.daf.map(f => dafRow(f, edit)).join('') ||
    '<tr class="ddm-daf-none"><td colspan="7" class="empty-msg">No adjustment — ADU as calculated.</td></tr>';
  ['ddm-add', 'ddm-daf-add', 'ddm-save', 'ddm-recalc-btn'].forEach(id => document.getElementById(id).style.display = ok ? '' : 'none');
  ddmState(d);
  setMsg('ddm-msg', '');
  if (d.pending && document.getElementById('ddm-recalc').style.display !== 'none') openRecalc();
}

function ddmState(d) {
  document.getElementById('ddm-state').textContent =
    (d.last_validated ? `last validated ${utcLocal(d.last_validated)}` : 'never validated — the buffers are calculated live') +
    (d.pending ? ` · a recalculation of ${utcLocal(d.pending_run)} is waiting (${d.pending} line${d.pending > 1 ? 's' : ''})` : '');
  document.getElementById('ddm-open-btn').style.display = d.pending ? '' : 'none';
}

function ddmMethodShown() {
  const m = document.getElementById('ddm-method').value;
  document.querySelector('.ddm-fwd').style.display = m === 'PAST' ? 'none' : '';
  document.querySelector('.ddm-blend').style.display = m === 'BLEND' ? '' : 'none';
}

function ddmrpRow(p, edit) {
  return `<tr>
    <td><input class="cell-input num dp-id" type="number" min="1" step="1" style="width:70px;" value="${p.id ?? ''}"${edit}></td>
    <td><input class="cell-input dp-name" value="${esc(p.name ?? '')}"${edit}></td>
    <td><input class="cell-input num dp-ltf" type="number" min="1" max="100" step="any" style="width:90px;" value="${p.ltf ?? ''}"${edit}></td>
    <td><input class="cell-input num dp-vf" type="number" min="0" max="200" step="any" style="width:90px;" value="${p.vf ?? ''}"${edit}></td>
    <td><input class="cell-input num dp-occ" type="number" min="0" step="any" style="width:90px;" value="${p.occ ?? 0}"${edit}></td>
    <td><input class="cell-input num dp-sl" type="number" min="50" max="99.99" step="any" style="width:90px;" value="${p.sl ?? 95}"${edit}></td>
    <td class="num">${p.used ? p.used + ' rule(s)' : ''}</td>
    <td><button class="act-btn small" onclick="this.closest('tr').remove()"${edit}>Remove</button></td></tr>`;
}

function addDdmrpProfile() {
  const ids = [...document.querySelectorAll('.dp-id')].map(e => Number(e.value) || 0);
  document.getElementById('ddm-tbody').insertAdjacentHTML('beforeend',
    ddmrpRow({ id: Math.max(0, ...ids) + 1, name: '', ltf: 50, vf: 50, occ: 0, sl: 95 }, ''));
}

function dafRow(f, edit) {
  const locs = '<option value="">— every location —</option>' + DDM_LOCS.map(l =>
    `<option value="${l.id}" ${l.id === f.loc ? 'selected' : ''}>${esc(l.full)} — ${esc(l.name)}</option>`).join('');
  return `<tr class="ddm-daf-row">
    <td><input class="cell-input df-sku" placeholder="every part" value="${esc(f.sku ?? '')}"${edit}></td>
    <td><select class="cell-input df-loc"${edit}>${locs}</select></td>
    <td><input class="cell-input df-from" type="date" value="${f.dfrom ?? ''}"${edit}></td>
    <td><input class="cell-input df-to" type="date" value="${f.dto ?? ''}"${edit}></td>
    <td><input class="cell-input num df-fac" type="number" min="0" max="1000" step="any" style="width:80px;" value="${f.fac ?? 100}"${edit}></td>
    <td><input class="cell-input df-note" value="${esc(f.note ?? '')}"${edit}></td>
    <td><button class="act-btn small" onclick="this.closest('tr').remove()"${edit}>Remove</button></td></tr>`;
}

function addDafRow() {
  document.querySelector('#ddm-daf .ddm-daf-none')?.remove();
  document.getElementById('ddm-daf').insertAdjacentHTML('beforeend', dafRow({ fac: 100, dfrom: todayIso() }, ''));
}

async function saveDdmrpSetup() {
  const profiles = [...document.querySelectorAll('#ddm-tbody tr')].map(tr => ({
    id: Number(tr.querySelector('.dp-id').value), name: tr.querySelector('.dp-name').value,
    ltf: Number(tr.querySelector('.dp-ltf').value), vf: Number(tr.querySelector('.dp-vf').value),
    occ: Number(tr.querySelector('.dp-occ').value || 0), sl: Number(tr.querySelector('.dp-sl').value || 95) }));
  const daf = [...document.querySelectorAll('#ddm-daf .ddm-daf-row')].map(tr => ({
    sku: tr.querySelector('.df-sku').value.trim().toUpperCase() || null,
    loc: tr.querySelector('.df-loc').value ? Number(tr.querySelector('.df-loc').value) : null,
    dfrom: tr.querySelector('.df-from').value, dto: tr.querySelector('.df-to').value,
    fac: Number(tr.querySelector('.df-fac').value), note: tr.querySelector('.df-note').value || null }));
  const v = id => document.getElementById(id).value;
  try {
    await api('/ddmrp/setup', 'PUT', { adu_method: v('ddm-method'), adu_days: Number(v('ddm-days')),
      adu_fwd_days: Number(v('ddm-fwd') || 30), adu_blend: Number(v('ddm-blend') || 50),
      spike_pct: Number(v('ddm-spike')), horizon: Number(v('ddm-horizon') || 0), profiles, daf });
    DDMRP_PROFILES = [];
    await loadDdmrpTab();
    setMsg('ddm-msg', 'Saved. The zones in use do not change until a recalculation is validated.', 'ok');
  } catch (e) { setMsg('ddm-msg', esc(e.message), 'err'); }
}

// ── Recalculate now → the table to validate ──
let RECALC = { run: null, lines: [] };
let RECALC_TICK = new Set();

async function runRecalc() {
  setMsg('ddm-rc-msg', '');
  try { RECALC = await api('/ddmrp/recalc', 'POST', {}); }
  catch (e) { setMsg('ddm-msg', esc(e.message), 'err'); return; }
  // ticked to start with: what can be validated and actually changes (or was never validated)
  RECALC_TICK = new Set(RECALC.lines.filter(l => !l.problem && (!l.old || l.change !== 0)).map(l => l.id));
  showRecalc();
}

async function openRecalc() {
  try { RECALC = await api('/ddmrp/recalc'); } catch (e) { setMsg('ddm-msg', esc(e.message), 'err'); return; }
  RECALC_TICK = new Set([...RECALC_TICK].filter(id => RECALC.lines.some(l => l.id === id)));
  showRecalc();
}

function showRecalc() {
  const box = document.getElementById('ddm-recalc');
  box.style.display = RECALC.lines.length ? '' : 'none';
  document.getElementById('ddm-rc-run').textContent = RECALC.run ? `calculated ${utcLocal(RECALC.run)}` : '';
  renderRecalc();
  api('/ddmrp/setup').then(ddmState).catch(() => {});
  if (RECALC.lines.length) box.scrollIntoView({ behavior: 'smooth', block: 'start' });
}

function recalcShown() {
  const f = document.getElementById('ddm-rc-show').value;
  return RECALC.lines.filter(l => !f
    || (f === 'chg' && !l.problem && (!l.old || l.change !== 0))
    || (f === 'big' && !l.problem && l.change !== null && Math.abs(l.change) > 20)
    || (f === 'new' && !l.problem && !l.old)
    || (f === 'err' && l.problem));
}

function renderRecalc() {
  const rows = recalcShown();
  const n = v => v == null ? '—' : ddmN(v);
  const pair = (o, v) => o == null || Math.abs(o - v) < 0.005 ? `${n(v)}` : `<span class="ddm-old">${n(o)}</span> → <b>${n(v)}</b>`;
  const ruleTxt = { 60: '60', 61: '61 Poisson', 62: '62 Poisson, lots' };
  document.getElementById('ddm-rc-body').innerHTML = rows.map(l => {
    const head = `<td>${l.problem ? '' : `<input type="checkbox" ${RECALC_TICK.has(l.id) ? 'checked' : ''} onchange="tickRecalc(${l.id}, this.checked)">`}</td>
      <td><b>${esc(l.sku)}</b><div class="hint" style="margin:0;">${esc(l.name)}</div></td>
      <td>${esc(l.loc_full)} — ${esc(l.loc_name)}</td>
      <td>${ruleTxt[l.res] ?? l.res} · ${l.prof} ${esc(l.profile_name ?? '')}</td>`;
    if (l.problem) return `<tr>${head}<td colspan="6"><span class="flag flag-moved">Cannot be calculated</span> ${esc(l.problem)}</td></tr>`;
    const o = l.old || {};
    const tor = l.red, toy = l.red + l.yellow;
    const otor = l.old ? o.red : null, otoy = l.old ? o.red + o.yellow : null;
    const chg = !l.old ? '<span class="flag flag-price">new</span>'
      : l.change === 0 ? '<span class="hint" style="margin:0;">same</span>'
      : `<b style="color:${Math.abs(l.change) > 20 ? 'var(--orange)' : 'inherit'};">${l.change > 0 ? '+' : ''}${l.change} %</b>`;
    const why = [l.meth === 'MANUAL' ? 'typed' : l.meth === 'FWD' ? 'forward' : l.meth === 'BLEND' ? 'blended' : 'past',
                 l.daf !== 1 ? `× ${ddmN(l.daf * 100)} %` : ''].filter(Boolean).join(' ');
    return `<tr>${head}
      <td class="num">${pair(l.old ? o.adu : null, l.adu)}<div class="hint" style="margin:0;">${why}</div></td>
      <td class="num">${pair(l.old ? o.dlt : null, l.dlt)} d</td>
      <td class="num">${pair(otor, tor)}</td>
      <td class="num">${pair(otoy, toy)}</td>
      <td class="num">${pair(l.old ? o.tog : null, l.tog)}${bufferMini({ tor, toy, tog: l.tog, nfp: null }, 110)}</td>
      <td class="num">${chg}</td></tr>`;
  }).join('') || '<tr><td colspan="10" class="empty-msg">No line of this kind.</td></tr>';
  const nOk = RECALC.lines.filter(l => !l.problem).length;
  document.getElementById('ddm-rc-count').textContent =
    `${RECALC_TICK.size} ticked of ${nOk} that can be validated · ${RECALC.lines.length - nOk} cannot be calculated`;
  document.getElementById('ddm-rc-all').checked = rows.some(l => !l.problem) && rows.every(l => l.problem || RECALC_TICK.has(l.id));
}

function tickRecalc(id, on) { on ? RECALC_TICK.add(id) : RECALC_TICK.delete(id); renderRecalc(); }
function tickAllRecalc(on) { recalcShown().filter(l => !l.problem).forEach(l => on ? RECALC_TICK.add(l.id) : RECALC_TICK.delete(l.id)); renderRecalc(); }

async function validateRecalc() {
  if (!RECALC_TICK.size) { setMsg('ddm-rc-msg', 'Tick the lines to validate first.', 'err'); return; }
  try {
    const r = await api('/ddmrp/recalc/validate', 'POST', { ids: [...RECALC_TICK], run: RECALC.run });
    RECALC = r; RECALC_TICK.clear();
    showRecalc();
    setMsg(RECALC.lines.length ? 'ddm-rc-msg' : 'ddm-msg',
      `${r.validated} buffer(s) validated — their new zones are in use now.${RECALC.lines.length ? ' The lines left keep their current zones.' : ''}`, 'ok');
  } catch (e) { setMsg('ddm-rc-msg', esc(e.message), 'err'); }
}

async function discardRecalc(all) {
  if (!all && !RECALC_TICK.size) { setMsg('ddm-rc-msg', 'Tick the lines to drop first.', 'err'); return; }
  try {
    RECALC = await api('/ddmrp/recalc/discard', 'POST', { ids: all ? [] : [...RECALC_TICK], run: RECALC.run || '' });
    RECALC_TICK.clear();
    showRecalc();
    setMsg(RECALC.lines.length ? 'ddm-rc-msg' : 'ddm-msg', 'Dropped — those buffers keep their current zones.', 'ok');
  } catch (e) { setMsg('ddm-rc-msg', esc(e.message), 'err'); }
}

// ══════════════ Buffers screen ══════════════
function switchBufTab(name) {
  ['plan', 'exec'].forEach(n => {
    document.getElementById('buf-tab-btn-' + n).classList.toggle('active', n === name);
    document.getElementById('buf-tab-' + n).classList.toggle('active', n === name);
  });
  if (name === 'exec') loadAlerts();
}

async function goToBuffers() {
  showScreen('screen-buffers');
  switchBufTab('plan');
  const box = document.getElementById('buf-body');
  box.innerHTML = '<tr><td colspan="12" class="empty-msg">Loading…</td></tr>';
  let d;
  try { d = await api('/ddmrp/buffers'); }
  catch (e) { box.innerHTML = `<tr><td colspan="12"><div class="msg err">${esc(e.message)}</div></td></tr>`; return; }
  const m = { PAST: `deliveries less returns over the last ${d.settings.adu_days} days`,
              FWD: `open customer orders due within ${d.settings.adu_fwd_days} days`,
              BLEND: `past ${100 - d.settings.adu_blend} % / forward ${d.settings.adu_blend} %` }[d.settings.adu_method];
  document.getElementById('buf-hint').textContent =
    `ADU = ${m}. Net flow position = on hand + in transit + on order + draft − qualified demand. Lowest priority first.`;
  const n = v => v == null ? '' : ddmN(v);
  box.innerHTML = d.buffers.map(b => {
    const head = `<td><b>${esc(b.sku)}</b><div class="hint" style="margin:0;">${esc(b.name)}</div></td>
      <td>${esc(b.loc_full)} — ${esc(b.loc_name)}</td><td>${esc(b.profile_name ?? '')}${b.res !== 60 ? ` <span class="hint" style="margin:0;">(${b.res})</span>` : ''}</td>`;
    if (b.problem) return `<tr>${head}<td colspan="9"><span class="flag flag-moved">Cannot be calculated</span> ${esc(b.problem)}</td></tr>`;
    const z = ddmZone(b.nfp, b);
    return `<tr>${head}
      <td class="num">${n(b.adu)}${b.adu_manual ? ' <span class="hint" style="margin:0;">typed</span>' : ''}</td>
      <td class="num" title="${esc(b.dlt_how || '')}">${n(b.dlt)} d${b.dlt_manual ? ' <span class="hint" style="margin:0;">typed</span>' : ''}${b.dlt_how && b.dlt_how.startsWith('made') ? ' <span class="hint" style="margin:0;">made</span>' : ''}</td>
      <td>${bufferMini(b)}<div class="hint" style="margin:0;">${n(b.tor)} · ${n(b.toy)} · ${n(b.tog)} ${ddmStatusFlag(b)}</div></td>
      <td class="num">${n(b.stock)}</td>
      <td class="num">${n(b.qit + b.qto + b.qdraft)}</td>
      <td class="num">${n(b.qd)}</td>
      <td class="num"><b>${n(b.nfp)}</b></td>
      <td class="num nowrap">${ddmLight(z)} ${b.priority}%</td>
      <td class="num">${b.trigger ? '<b>' + n(b.order) + '</b>' : ''}</td></tr>`;
  }).join('') || '<tr><td colspan="12" class="empty-msg">No part has a DDMRP rule yet (Parts > Reorder rules > rule 60, 61 or 62).</td></tr>';
}

async function loadAlerts() {
  const box = document.getElementById('buf-alerts');
  box.innerHTML = '<tr><td colspan="9" class="empty-msg">Loading…</td></tr>';
  let d;
  try { d = await api('/ddmrp/alerts'); }
  catch (e) { box.innerHTML = `<tr><td colspan="9"><div class="msg err">${esc(e.message)}</div></td></tr>`; return; }
  box.innerHTML = d.alerts.map(b => {
    const a = b.alert;
    return `<tr>
      <td><b>${esc(b.sku)}</b><div class="hint" style="margin:0;">${esc(b.name)}</div></td>
      <td>${esc(b.loc_full)} — ${esc(b.loc_name)}</td>
      <td class="nowrap">${ddmLight(a.level === 'D' ? 'D' : 'R')}</td>
      <td class="nowrap">${a.days === 0 ? 'today' : `in ${a.days} day${a.days > 1 ? 's' : ''}`} <span class="hint" style="margin:0;">${ddmDate(a.date)}</span></td>
      <td class="num">${ddmN(b.stock)}</td>
      <td class="num"><b>${ddmN(a.projected)}</b></td>
      <td>${a.next ? `${ddmN(a.next_qty)} on ${ddmDate(a.next)}` : '<span class="hint" style="margin:0;">none expected</span>'}</td>
      <td class="num">${a.late ? `<span class="flag flag-over">${ddmN(a.late)} overdue</span>` : ''}</td>
      <td class="nowrap">${ddmLight(ddmZone(b.nfp, b))} ${b.priority}%</td></tr>`;
  }).join('') || '<tr><td colspan="9" class="empty-msg">No on-hand alert: every buffer stays above half its red zone over its lead time.</td></tr>';
}

// ══════════════ The buffer graphic — one drawing for every screen ══════════════
// Parts > Buffer, Stock reordering > Parts info and the Buffers screen all draw a
// buffer with these, from the same figures (GET /ddmrp/buffers or a reorder line).

const DDM_COLOUR = { D: '#7a0f0f', R: '#d32f2f', Y: '#f0b400', G: '#2e9e44', B: '#3b7dd8' };
const DDM_LABEL = { D: 'Stock-out', R: 'Red', Y: 'Yellow', G: 'Green', B: 'Over green' };

function ddmN(v) { return v === null || v === undefined ? '—' : (Math.round(v * 10) / 10).toLocaleString('en-IE'); }

// Where a quantity sits in the buffer: D below zero, R, Y, G, B above the top of green.
function ddmZone(v, b) {
  if (v < 0) return 'D';
  return v <= b.tor ? 'R' : v <= b.toy ? 'Y' : v <= b.tog ? 'G' : 'B';
}

// The traffic light: a coloured dot and its name.
function ddmLight(z, big = false) {
  const s = big ? 18 : 12;
  return `<span class="ddm-light" style="width:${s}px; height:${s}px; background:${DDM_COLOUR[z]};"></span>` +
         `<span style="color:${z === 'Y' ? '#9a7400' : DDM_COLOUR[z]}; font-weight:700;">${DDM_LABEL[z]}</span>`;
}

// Frozen zones are the normal case; say so only when they are not.
function ddmStatusFlag(b) {
  if (b.status === 'LIVE') return '<span class="flag flag-price" title="Never validated: calculated live until a recalculation is validated">not validated</span>';
  if (b.status === 'CHANGED') return '<span class="flag flag-over" title="The rule changed since the zones were validated: calculated live">rule changed</span>';
  return '';
}

// One line: red | yellow | green with the net flow position as a black tick. For tables.
function bufferMini(b, width = 160) {
  if (!b || b.problem || !b.tog) return '';
  const pct = v => Math.max(0, Math.min(100, v / b.tog * 100));
  const tick = b.nfp == null ? '' : `<div class="ddm-mini-tick" style="left:calc(${pct(b.nfp)}% - 2px);"></div>`;
  return `<div class="ddm-mini" style="width:${width}px;" title="${b.stock !== undefined ? 'Net flow ' + ddmN(b.nfp) + ' · ' : ''}red ${ddmN(b.tor)} · yellow ${ddmN(b.toy)} · green ${ddmN(b.tog)}">
      <div style="width:${pct(b.tor)}%; background:${DDM_COLOUR.R};"></div>
      <div style="width:${pct(b.toy) - pct(b.tor)}%; background:${DDM_COLOUR.Y};"></div>
      <div style="flex:1; background:${DDM_COLOUR.G};"></div>${tick}</div>`;
}

// The full buffer: a vertical bar with the zones, the net flow position and the
// stock on hand marked on it, the two traffic lights and the figures beside it.
function bufferCard(b, title = '', chartId = '') {
  const head = title ? `<div class="ddm-title">${title}</div>` : '';
  if (!b) return '';
  if (b.problem) return `<div class="ddm-card">${head}<div class="msg err" style="margin:0;">Cannot be calculated — ${esc(b.problem)}</div></div>`;
  const top = Math.max(b.tog, b.nfp, b.stock) * 1.08;
  const bottom = Math.min(0, b.nfp, b.stock);
  const span = top - bottom || 1;
  const y = v => (top - v) / span * 100;                    // % from the top of the bar
  const band = (from, to, c, label) => `<div class="ddm-band" style="top:${y(to)}%; height:${(to - from) / span * 100}%; background:${c};">
      <span>${label}</span></div>`;
  const mark = (v, cls, label) => `<div class="ddm-mark ${cls}" style="top:${y(v)}%;"><span>${label} ${ddmN(v)}</span></div>`;
  const zp = ddmZone(b.nfp, b), ze = ddmZone(b.stock, b);
  const typed = f => f ? ' <span class="hint" style="margin:0;">typed</span>' : '';
  const method = { PAST: 'past', FWD: 'forward', BLEND: 'blended', MANUAL: 'typed' }[b.adu_method] ?? '';
  const status = b.status === 'FROZEN' ? `Zones validated ${utcLocal(b.validated)}`
    : b.status === 'CHANGED' ? `<b>Rule changed since the zones were validated (${utcLocal(b.validated)})</b> — calculated live until revalidated`
    : b.status === 'LIVE' ? '<b>Not validated yet</b> — calculated live until a recalculation is validated (Parameters > DDMRP)' : '';
  const a = b.alert;
  const alert = a && a.level
    ? `<div class="ddm-alert">${ddmLight(a.level === 'D' ? 'D' : 'R')} on hand projected at <b>${ddmN(a.projected)}</b>
        ${a.days === 0 ? 'today' : `in ${a.days} day${a.days > 1 ? 's' : ''} (${ddmDate(a.date)})`}
        — ${a.next ? `next receipt ${ddmN(a.next_qty)} on ${ddmDate(a.next)}` : 'no receipt expected'}${a.late ? `, ${ddmN(a.late)} overdue on order` : ''}</div>`
    : a && a.late ? `<div class="ddm-alert">${ddmN(a.late)} on order is overdue</div>` : '';
  const rule = b.res === 61 ? ' · rule 61 Poisson' : b.res === 62 ? ' · rule 62 Poisson, lots' : '';
  return `<div class="ddm-card">${head}
    <div class="ddm-body">
      <div class="ddm-bar">
        ${bottom < 0 ? band(bottom, 0, DDM_COLOUR.D, '') : ''}
        ${band(0, b.tor, DDM_COLOUR.R, 'Red')}
        ${band(b.tor, b.toy, DDM_COLOUR.Y, 'Yellow')}
        ${band(b.toy, b.tog, DDM_COLOUR.G, 'Green')}
        ${b.tog < top ? `<div class="ddm-band ddm-empty" style="top:0; height:${y(b.tog)}%;"></div>` : ''}
        ${mark(b.nfp, 'ddm-nfp', 'Net flow')}
        ${mark(b.stock, 'ddm-oh', 'On hand')}
      </div>
      <div class="ddm-side">
        <div class="ddm-lights">
          <div><div class="ddm-cap">Planning (net flow)</div>${ddmLight(zp, true)} <b>${b.priority ?? '—'}%</b></div>
          <div><div class="ddm-cap">Execution (on hand)</div>${ddmLight(ze, true)}</div>
        </div>
        ${alert}
        <div class="ddm-order ${b.trigger ? 'go' : ''}">${b.trigger
          ? `Order <b>${ddmN(b.order)}</b> <span class="hint" style="margin:0;">— up to the top of green${b.lot ? ', in lots of ' + ddmN(b.lot) : ''}</span>`
          : 'Nothing to order — net flow above the top of yellow'}</div>
        <table class="ddm-fig">
          <tr><td>On hand</td><td>${ddmN(b.stock)}</td></tr>
          <tr><td>+ In transit</td><td>${ddmN(b.qit)}</td></tr>
          <tr><td>+ On order</td><td>${ddmN(b.qto)}</td></tr>
          <tr><td>+ Draft POs</td><td>${ddmN(b.qdraft)}</td></tr>
          <tr><td>− Qualified demand</td><td>${ddmN(b.qd)}</td></tr>
          <tr class="tot"><td>= Net flow position</td><td>${ddmN(b.nfp)}</td></tr>
        </table>
        <table class="ddm-fig">
          <tr><td><i style="background:${DDM_COLOUR.G}"></i>Top of green</td><td>${ddmN(b.tog)}</td></tr>
          <tr><td><i style="background:${DDM_COLOUR.Y}"></i>Top of yellow</td><td>${ddmN(b.toy)}</td></tr>
          <tr><td><i style="background:${DDM_COLOUR.R}"></i>Top of red</td><td>${ddmN(b.tor)}</td></tr>
        </table>
        <div class="hint" style="margin:4px 0 0;">ADU ${ddmN(b.adu)} ${method}${b.daf != null && b.daf !== 1 ? ` (× ${ddmN(b.daf * 100)} % adjustment)` : ''}
          · lead time ${ddmN(b.dlt)} d${typed(b.dlt_manual)}${b.dlt_how && b.dlt_how.startsWith('made') ? ` <span class="hint" style="margin:0;">(${esc(b.dlt_how)})</span>` : ''}${b.moq ? ' · MOQ ' + ddmN(b.moq) : ''}
          ${b.profile_name ? ' · profile ' + b.profile + ': ' + esc(b.profile_name) : ''}${rule}</div>
        ${status ? `<div class="hint ddm-status" style="margin:0;">${status}</div>` : ''}
      </div>
    </div>
    ${chartId ? `<div class="ddm-hist" id="${chartId}"><span class="hint" style="margin:0;">Loading the history…</span></div>` : ''}
  </div>`;
}

// ── History: stock on hand at the end of each day against the zones in force that day ──
function bufferHistoryChart(h, b) {
  const s = h.series;
  if (!s.length) return '';
  const W = 640, H = 190, L = 44, R = 8, T = 10, B = 24;
  const zoneOn = d => {
    const z = h.zones.find(z => z.dfrom.slice(0, 10) <= d && (!z.dto || z.dto.slice(0, 10) > d));
    return z ? { tor: z.red, toy: z.red + z.yellow, tog: z.red + z.yellow + z.green, frozen: true }
             : (h.zones.length ? null : { tor: b.tor, toy: b.toy, tog: b.tog, frozen: false });
  };
  const zs = s.map(p => zoneOn(p.d));
  const max = Math.max(1, ...s.map(p => p.q), ...zs.filter(Boolean).map(z => z.tog)) * 1.08;
  const min = Math.min(0, ...s.map(p => p.q));
  const x = i => L + i / (s.length - 1) * (W - L - R);
  const yv = v => T + (max - v) / (max - min) * (H - T - B);
  const w = (W - L - R) / (s.length - 1);
  // one rectangle per run of days with the same zones (no stripes)
  let bands = '';
  for (let i = 0; i < zs.length;) {
    const z = zs[i];
    let j = i;
    while (j + 1 < zs.length && zs[j + 1] && z && zs[j + 1].tor === z.tor && zs[j + 1].toy === z.toy && zs[j + 1].tog === z.tog) j++;
    if (z) {
      const op = z.frozen ? 0.55 : 0.25;
      const x0 = Math.max(L, x(i) - w / 2), x1 = Math.min(W - R, x(j) + w / 2), ww = x1 - x0;
      bands += `<rect x="${x0}" width="${ww}" y="${yv(z.tor)}" height="${yv(0) - yv(z.tor)}" fill="${DDM_COLOUR.R}" opacity="${op}"/>` +
               `<rect x="${x0}" width="${ww}" y="${yv(z.toy)}" height="${yv(z.tor) - yv(z.toy)}" fill="${DDM_COLOUR.Y}" opacity="${op}"/>` +
               `<rect x="${x0}" width="${ww}" y="${yv(z.tog)}" height="${yv(z.toy) - yv(z.tog)}" fill="${DDM_COLOUR.G}" opacity="${op}"/>`;
    }
    i = j + 1;
  }
  const line = s.map((p, i) => `${i ? 'L' : 'M'}${x(i).toFixed(1)},${yv(p.q).toFixed(1)}`).join('');
  const ticks = [0, max / 2, max].map(v => `<text x="${L - 6}" y="${yv(v) + 4}" text-anchor="end">${ddmN(v)}</text>
      <line x1="${L}" x2="${W - R}" y1="${yv(v)}" y2="${yv(v)}" class="ddm-grid-l"/>`).join('');
  const months = [];
  s.forEach((p, i) => { if (p.d.slice(8) === '01') months.push(`<text x="${x(i)}" y="${H - 6}" text-anchor="middle">${
    new Date(p.d + 'T00:00:00').toLocaleDateString('en-IE', { month: 'short' })}</text>`); });
  // days in red or below: how often the buffer was too tight
  let red = 0, over = 0, n = 0;
  s.forEach((p, i) => { const z = zs[i]; if (!z) return; n++; if (p.q <= z.tor) red++; if (p.q > z.tog) over++; });
  const verdict = n ? `${Math.round(red / n * 100)} % of the days in red or below · ${Math.round(over / n * 100)} % above green` : '';
  return `<div class="ddm-cap" style="margin:10px 0 2px;">On hand, last ${s.length - 1} days, against the zones
      ${h.zones.length ? 'validated at the time' : '(never validated: today\'s zones, faded)'}</div>
    <svg viewBox="0 0 ${W} ${H}" class="ddm-chart" role="img" aria-label="Stock on hand over time against the buffer zones">
      ${bands}${ticks}
      <path d="${line}" fill="none" class="ddm-line" stroke-width="2"/>
      ${months.join('')}
    </svg>
    <div class="hint" style="margin:0;">${verdict}</div>`;
}

async function loadBufferHistory(b, id) {
  let h;
  try { h = await api(`/ddmrp/history?sku=${enc(b.sku)}&loc=${b.loc}&days=180`); }
  catch (e) { const el = document.getElementById(id); if (el) el.innerHTML = `<div class="msg err">${esc(e.message)}</div>`; return; }
  const el = document.getElementById(id);
  if (el) el.innerHTML = bufferHistoryChart(h, b);
}

// ── Parts > Buffer: one buffer per location of the part on DDMRP ──
async function loadPartBuffer(sku) {
  const box = document.getElementById('part-buf');
  if (!sku) { box.innerHTML = '<p class="empty-msg">Look up a part first.</p>'; return; }
  box.innerHTML = '<p class="empty-msg">Loading…</p>';
  let d;
  try { d = await api(`/ddmrp/buffers?sku=${enc(sku)}`); }
  catch (e) { box.innerHTML = `<div class="msg err">${esc(e.message)}</div>`; return; }
  if (sku !== currentSku) return;                       // another part was picked meanwhile
  d.buffers.sort((a, b) => a.loc_full.localeCompare(b.loc_full));
  box.innerHTML = d.buffers.length
    ? `<div class="ddm-grid">${d.buffers.map((b, i) => bufferCard(b, `${esc(b.loc_full)} — ${esc(b.loc_name)}`,
        b.problem ? '' : `ddm-hist-${i}`)).join('')}</div>`
    : '<p class="empty-msg">This part has no DDMRP rule (Reorder rules > rule 60, 61 or 62).</p>';
  d.buffers.forEach((b, i) => { if (!b.problem) loadBufferHistory(b, `ddm-hist-${i}`); });
}
