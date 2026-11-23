// Freyja — Stock counts screen
// Legal inventory (whole locations, or rolling by ABC / last counted) and quick
// counts (a bin, a few parts). Create -> print the sheets and / or type the
// counts -> recount what is over the tolerance -> a reason per variance -> post.
// No freeze: a line whose part moved after its cut-off is flagged.

const CNT_STS = [['OK', 'Usable'], ['DM', 'Damaged'], ['QT', 'Quarantine'], ['BL', 'Blocked']];
const CNT_STS_NAME = { OK: '', DM: 'Damaged', QT: 'Quarantine', BL: 'Blocked' };
const CNT_HELP = {
  L: 'Legal inventory: every stock row of the locations picked, no part filter. For a rolling count over the year, ' +
     'narrow it with ABC levels and / or "not counted for N days" — the Coverage button shows how much has been counted.',
  Q: 'Quick count: check one or a few bins, or a few parts, wherever they are in the locations picked.',
};

let cntNewType = 'L';
let cntSettings = {};
let cntLocations = [];
let cntReasons = [];
let CNT = null;            // the count on show

// Times are stored in UTC ('YYYY-MM-DD HH:MM:SS'); show them in local time.
function cntPostLevel() { return parseInt(cntSettings['cnt.post'] ?? '3', 10); }

async function goToCounts() {
  showScreen('screen-cnt');
  document.querySelectorAll('.cnt-new').forEach(b => b.style.display = can('CNT', 2) ? '' : 'none');
  try { cntSettings = await api('/settings'); } catch (e) { cntSettings = {}; }
  try { cntLocations = await api('/counts/locations'); } catch (e) { cntLocations = []; }
  try { cntReasons = await api('/codes/cnl.rsn'); } catch (e) { cntReasons = []; }
  loadCountList();
}

// ═════════════════════════════ List ═════════════════════════════

async function loadCountList() {
  const stat = document.getElementById('cnt-filter').value;
  let rows = [];
  try { rows = await api(`/counts${stat ? '?stat=' + enc(stat) : ''}`); } catch (e) { rows = []; }
  document.getElementById('cnt-list-tbody').innerHTML = rows.length ? rows.map(c => `
    <tr onclick="openCount(${c.id})" style="cursor:pointer;">
      <td><b>${esc(c.num)}</b></td><td>${esc(c.type_name ?? c.type)}</td><td>${esc(c.stat)}</td>
      <td>${esc(c.locs ?? '')}</td><td>${esc(c.flt ?? (c.type === 'L' ? 'everything' : ''))}</td>
      <td>${esc(utcLocal(c.dcut))}</td><td class="num">${c.nsheets}</td>
      <td class="num">${c.ndone} / ${c.nlines}</td><td class="num">${c.vnet === null ? '—' : num(c.vnet, 2)}</td>
    </tr>`).join('') : '<tr><td colspan="9" class="empty-msg">No count here.</td></tr>';
}

// ═════════════════════════════ New count ═════════════════════════════

function openNewCount(type) {
  cntNewType = type;
  document.getElementById('cnt-new').style.display = 'block';
  document.getElementById('cnt-new-title').textContent = type === 'L' ? 'New legal inventory' : 'New quick count';
  document.getElementById('cnt-new-help').textContent = CNT_HELP[type];
  document.querySelectorAll('.cnt-only-L').forEach(el => el.style.display = type === 'L' ? '' : 'none');
  document.querySelectorAll('.cnt-only-Q').forEach(el => el.style.display = type === 'Q' ? '' : 'none');
  // Our own locations holding stock first; stock at customers / suppliers and
  // empty locations behind "+ Other locations".
  const home = homeLocId();
  const locBox = l => `<label class="${l.nrows ? '' : 'cnt-loc-empty'}"><input type="checkbox" value="${l.id}"` +
    `${type === 'Q' && l.id === home ? ' checked' : ''}> ${esc(l.full)} — ${esc(l.name)}` +
    `${l.fown ? '' : ' (' + esc(l.trd_name) + ')'} <span class="hint">${l.nrows ? qtyFmt(l.nparts) + ' parts' : 'no stock'}</span></label>`;
  const main = cntLocations.filter(l => l.fown && l.nrows);
  const more = cntLocations.filter(l => !(l.fown && l.nrows));
  document.getElementById('cnt-new-locs').innerHTML = main.map(locBox).join('') || '<i class="hint">No own location holds stock.</i>';
  document.getElementById('cnt-new-locs-more').innerHTML = more.map(locBox).join('');
  document.getElementById('cnt-new-locs-more').style.display = 'none';
  const btn = document.getElementById('cnt-new-locs-btn');
  btn.style.display = more.length ? '' : 'none';
  btn.dataset.n = more.length;
  btn.textContent = `+ Other locations (${more.length}) — consignment, stock at suppliers, empty`;
  const sts = (cntSettings['cnt.sts'] ?? 'OK,DM,QT,BL').split(',');
  document.getElementById('cnt-new-sts').innerHTML = CNT_STS.map(([c, n]) =>
    `<label><input type="checkbox" value="${c}"${sts.includes(c) ? ' checked' : ''}> ${n}</label>`).join('');
  document.getElementById('cnt-new-split').value = type === 'L' ? 'N' : 'LOC';
  document.getElementById('cnt-new-nlines').value = cntSettings['cnt.lines'] ?? 40;
  document.getElementById('cnt-new-nlines').style.visibility = type === 'L' ? 'visible' : 'hidden';
  document.getElementById('cnt-new-sort').value = cntSettings['cnt.sort'] ?? 'BIN';
  document.getElementById('cnt-new-zero').checked = (cntSettings[`cnt.zero.${type}`] ?? (type === 'Q' ? '1' : '0')) === '1';
  document.getElementById('cnt-new-book').checked = (cntSettings[`cnt.book.${type}`] ?? (type === 'Q' ? '1' : '0')) === '1';
  document.getElementById('cnt-new-tolp').value = cntSettings['cnt.tolp'] ?? '';
  document.getElementById('cnt-new-tolv').value = cntSettings['cnt.tolv'] ?? '';
  ['cnt-new-levels', 'cnt-new-days', 'cnt-new-bins', 'cnt-new-skus', 'cnt-new-note'].forEach(id => document.getElementById(id).value = '');
  setMsg('cnt-new-msg', '');
}

function cntPickedLocs() {
  return [...document.querySelectorAll('#cnt-new-locs input:checked, #cnt-new-locs-more input:checked')]
    .map(i => parseInt(i.value, 10));
}

function toggleOtherLocs() {
  const box = document.getElementById('cnt-new-locs-more');
  const btn = document.getElementById('cnt-new-locs-btn');
  const show = box.style.display === 'none';
  box.style.display = show ? 'flex' : 'none';
  btn.textContent = show ? '− Hide the other locations'
    : `+ Other locations (${btn.dataset.n}) — consignment, stock at suppliers, empty`;
}

// ═════════════════════════════ Picker: parts / bins for a quick count ═════════════════════════════

let cntPick = { kind: 'part', rows: [], picked: new Set(), anchor: null, shown: [] };

async function openCountPicker(kind) {
  const locs = cntPickedLocs();
  if (!locs.length) { setMsg('cnt-new-msg', 'Tick the location(s) first — the list shows what they hold.', 'err'); return; }
  const sts = [...document.querySelectorAll('#cnt-new-sts input:checked')].map(i => i.value).join(',');
  const field = document.getElementById(kind === 'bin' ? 'cnt-new-bins' : 'cnt-new-skus');
  cntPick = { kind, rows: [], picked: new Set(splitList(field.value).map(v => v.toUpperCase())), anchor: null, shown: [] };
  document.getElementById('cnt-pick-title').textContent = kind === 'bin' ? 'Pick bins' : 'Pick parts';
  document.getElementById('cnt-pick-head').innerHTML = kind === 'bin'
    ? '<tr><th style="width:30px;"></th><th>Bin</th><th>Location</th><th>Parts</th><th>Qty</th></tr>'
    : '<tr><th style="width:30px;"></th><th>Part</th><th>Description</th><th>Brand</th><th>ABC</th><th>Bins</th><th>Qty</th><th>Last counted</th></tr>';
  document.getElementById('cnt-pick-find').value = '';
  document.getElementById('cnt-pick-tbody').innerHTML = '<tr><td colspan="8" class="empty-msg">Loading…</td></tr>';
  document.getElementById('cnt-pick-modal').classList.add('active');
  try { cntPick.rows = await api(`/counts/candidates?kind=${kind}&loc_ids=${locs.join(',')}&sts=${enc(sts)}`); }
  catch (e) { cntPick.rows = []; }
  // Bins can repeat across locations: one line per bin in the list.
  if (kind === 'bin') {
    const byBin = {};
    for (const r of cntPick.rows) {
      const b = byBin[r.bin] || (byBin[r.bin] = { key: r.bin, bin: r.bin, locs: [], nparts: 0, qty: 0 });
      b.locs.push(r.loc_full); b.nparts += r.nparts; b.qty += r.qty;
    }
    cntPick.rows = Object.values(byBin).filter(b => b.bin);
  } else cntPick.rows.forEach(r => r.key = r.sku);
  renderCountPicker();
  document.getElementById('cnt-pick-find').focus();
}

function renderCountPicker() {
  const f = document.getElementById('cnt-pick-find').value.trim().toLowerCase();
  const txt = r => cntPick.kind === 'bin' ? `${r.bin} ${r.locs.join(' ')}` : `${r.sku} ${r.name ?? ''} ${r.brd ?? ''} ${r.bins ?? ''}`;
  cntPick.shown = cntPick.rows.filter(r => !f || txt(r).toLowerCase().includes(f));
  const body = document.getElementById('cnt-pick-tbody');
  const MAX = 1500;
  body.innerHTML = cntPick.shown.length ? cntPick.shown.slice(0, MAX).map((r, i) => {
    const on = cntPick.picked.has(r.key.toUpperCase());
    const cells = cntPick.kind === 'bin'
      ? `<td><b>${esc(r.bin)}</b></td><td>${esc(r.locs.join(', '))}</td><td class="num">${r.nparts}</td><td class="num">${qtyFmt(r.qty)}</td>`
      : `<td><b>${esc(r.sku)}</b></td><td>${esc(r.name ?? '')}</td><td>${esc(r.brd ?? '')}</td><td>${esc(r.lvl ?? '')}</td>
         <td>${esc((r.bins ?? '').split(',').slice(0, 4).join(', '))}${(r.bins ?? '').split(',').length > 4 ? '…' : ''}</td>
         <td class="num">${qtyFmt(r.qty)} ${esc(r.uni ?? '')}</td><td>${r.dcnt ? esc(utcLocal(r.dcnt)) : 'never'}</td>`;
    return `<tr data-i="${i}" class="${on ? 'picked' : ''}" onclick="pickRow(event, ${i})">
      <td><input type="checkbox"${on ? ' checked' : ''} onclick="event.stopPropagation(); pickToggle(${i})"></td>${cells}</tr>`;
  }).join('') + (cntPick.shown.length > MAX ? `<tr><td colspan="8" class="empty-msg">${cntPick.shown.length - MAX} more — type to narrow the list</td></tr>` : '')
    : '<tr><td colspan="8" class="empty-msg">Nothing with stock matches.</td></tr>';
  document.getElementById('cnt-pick-count').textContent =
    `${cntPick.picked.size} picked · ${cntPick.shown.length} of ${cntPick.rows.length} shown`;
}

function pickSet(i, on) {
  const k = cntPick.shown[i].key.toUpperCase();
  if (on) cntPick.picked.add(k); else cntPick.picked.delete(k);
}

// Windows-style: click = only this one · Ctrl+click = add / remove · Shift+click = range.
function pickRow(ev, i) {
  if (ev.shiftKey && cntPick.anchor !== null) {
    if (!ev.ctrlKey && !ev.metaKey) cntPick.picked.clear();
    const [a, b] = [Math.min(cntPick.anchor, i), Math.max(cntPick.anchor, i)];
    for (let j = a; j <= b; j++) pickSet(j, true);
  } else if (ev.ctrlKey || ev.metaKey) {
    pickSet(i, !cntPick.picked.has(cntPick.shown[i].key.toUpperCase()));
    cntPick.anchor = i;
  } else {
    cntPick.picked.clear();
    pickSet(i, true);
    cntPick.anchor = i;
  }
  renderCountPicker();
}

function pickToggle(i) {
  pickSet(i, !cntPick.picked.has(cntPick.shown[i].key.toUpperCase()));
  cntPick.anchor = i;
  renderCountPicker();
}

function pickAllShown(on) {
  if (on) cntPick.shown.forEach((_, i) => pickSet(i, true)); else cntPick.picked.clear();
  renderCountPicker();
}

function closeCountPicker() { document.getElementById('cnt-pick-modal').classList.remove('active'); }

function applyCountPicker() {
  // Keep the list's own spelling and order.
  const keys = cntPick.rows.map(r => r.key).filter(k => cntPick.picked.has(k.toUpperCase()));
  const extra = [...cntPick.picked].filter(k => !cntPick.rows.some(r => r.key.toUpperCase() === k));
  document.getElementById(cntPick.kind === 'bin' ? 'cnt-new-bins' : 'cnt-new-skus').value = keys.concat(extra).join(', ');
  closeCountPicker();
}

function splitList(v) { return v.split(/[,;\s]+/).map(x => x.trim()).filter(Boolean); }
function numOrNull(v) { return v === '' || v === null ? null : parseFloat(v); }

async function createCount() {
  const body = {
    type: cntNewType,
    loc_ids: cntPickedLocs(),
    sts: [...document.querySelectorAll('#cnt-new-sts input:checked')].map(i => i.value),
    split: document.getElementById('cnt-new-split').value,
    nlines: parseInt(document.getElementById('cnt-new-nlines').value, 10) || null,
    sort: document.getElementById('cnt-new-sort').value,
    fbook: document.getElementById('cnt-new-book').checked,
    fzero: document.getElementById('cnt-new-zero').checked,
    tolp: numOrNull(document.getElementById('cnt-new-tolp').value),
    tolv: numOrNull(document.getElementById('cnt-new-tolv').value),
    note: document.getElementById('cnt-new-note').value.trim() || null,
  };
  if (cntNewType === 'L') {
    body.levels = splitList(document.getElementById('cnt-new-levels').value);
    body.days = parseInt(document.getElementById('cnt-new-days').value, 10) || null;
  } else {
    body.bins = splitList(document.getElementById('cnt-new-bins').value);
    body.skus = splitList(document.getElementById('cnt-new-skus').value);
  }
  setMsg('cnt-new-msg', 'Taking the book quantities…');
  try {
    const c = await api('/counts', 'POST', body);
    document.getElementById('cnt-new').style.display = 'none';
    document.getElementById('cnt-filter').value = 'OPEN';
    loadCountList();
    showCount(c);
    setMsg('cnt-msg', `${esc(c.num)} created — ${c.totals.lines} lines on ${c.sheets.length} sheet(s). ` +
      'Book quantities taken now (the cut-off). Print the sheets or type the counts.', 'ok');
  } catch (e) { setMsg('cnt-new-msg', esc(e.message), 'err'); }
}

// ═════════════════════════════ Coverage ═════════════════════════════

async function toggleCoverage() {
  const el = document.getElementById('cnt-cov');
  if (el.style.display === 'block') { el.style.display = 'none'; return; }
  el.style.display = 'block';
  el.innerHTML = 'Loading…';
  try {
    const c = await api('/counts/coverage');
    el.innerHTML = `<h3 style="margin-top:0;">Counted since ${esc(c.since)} (last 12 months)</h3>
      <table class="stock-table"><thead><tr><th>Location</th><th>ABC</th><th>Stock rows</th><th>Counted</th>
        <th>% rows</th><th>% value</th><th>Oldest count</th></tr></thead><tbody>` +
      c.rows.map(r => `<tr><td>${esc(r.loc_full)} — ${esc(r.loc_name)}</td><td>${esc(r.lvl)}</td>
        <td class="num">${r.nrows}</td><td class="num">${r.ncounted}</td>
        <td class="num">${r.nrows ? num(100 * r.ncounted / r.nrows, 0) : '—'}%</td>
        <td class="num">${r.value ? num(100 * r.vcounted / r.value, 0) : '—'}%</td>
        <td>${esc(r.oldest ?? 'never')}</td></tr>`).join('') + '</tbody></table>' +
      '<div class="hint">A rolling legal inventory has to reach 100% of the rows over the year.</div>';
  } catch (e) { el.innerHTML = `<div class="msg err">${esc(e.message)}</div>`; }
}

// ═════════════════════════════ One count ═════════════════════════════

async function openCount(id) {
  try { showCount(await api(`/counts/${id}`)); setMsg('cnt-msg', ''); }
  catch (e) { setMsg('cnt-msg', esc(e.message), 'err'); }
}

function showCount(c) {
  CNT = c;
  document.getElementById('cnt-detail').style.display = 'block';
  const open = c.stat === 'OPEN';
  document.getElementById('cnt-title').innerHTML =
    `${esc(c.type_name ?? c.type)} ${esc(c.num)} <span class="flag ${open ? 'flag-late' : c.stat === 'POSTED' ? 'flag-cheap' : 'flag-can'}">${esc(c.stat_name ?? c.stat)}</span>`;
  document.getElementById('cnt-info').innerHTML =
    `Cut-off ${esc(utcLocal(c.dcut))} by ${esc(c.cre_code ?? '')} · statuses ${esc(c.sts)} · ` +
    `${c.flt ? esc(c.flt) + ' · ' : ''}sheets ${c.fbook ? 'with the book qty' : 'blind'}, ${c.sort === 'BIN' ? 'by bin' : 'by part number'} · ` +
    `recount over ${c.tolp ?? '—'}% or ${c.tolv ?? '—'} in value` +
    (c.dpost ? ` · ${esc(c.stat.toLowerCase())} ${esc(utcLocal(c.dpost))} by ${esc(c.post_code ?? '')}` : '') +
    (c.note ? ` · <i>${esc(c.note)}</i>` : '');
  const acts = [];
  if (open && can('CNT', 2)) acts.push(`<button class="act-btn" onclick="countAction('refresh-moved')" title="Lines whose part moved after the cut-off: take their book qty again, now — only when they were counted after those movements">Refresh moved lines</button>`);
  if (open && can('CNT', 9)) acts.push(`<button class="act-btn" onclick="countAction('fill', this)" title="Testing only: every line not counted yet gets its book qty">Fill all lines (test)</button>`);
  if (open && can('CNT', cntPostLevel())) {
    acts.push(`<button class="act-btn" onclick="countAction('cancel', this)">Cancel count</button>`);
    acts.push(`<button class="act-btn primary" onclick="countAction('post', this)">Post the count</button>`);
  }
  document.getElementById('cnt-actions').innerHTML = acts.join('');
  const sel = document.getElementById('cnt-sheet');
  const prev = sel.value;
  sel.innerHTML = (c.sheets.length > 1 ? '<option value="">All sheets</option>' : '') + c.sheets.map(s =>
    `<option value="${s.sht}">Sheet ${s.sht} — ${esc(s.loc_full)}${s.bfrom || s.bto ? ' · bins ' + esc(s.bfrom || '-') + ' to ' + esc(s.bto || '-') : ''} (${s.ndone}/${s.nlines})</option>`).join('');
  if ([...sel.options].some(o => o.value === prev)) sel.value = prev;
  else if (c.sheets.length) sel.value = String(c.sheets[0].sht);
  renderCountProgress();
  renderCountLines();
}

function renderCountProgress() {
  const c = CNT, t = recomputeTotals();
  // Keep the "done / lines" of each sheet in the picker in step with the typing.
  for (const opt of document.getElementById('cnt-sheet').options) {
    if (!opt.value) continue;
    const ls = c.lines.filter(l => String(l.sht) === opt.value);
    opt.textContent = opt.textContent.replace(/\(\d+\/\d+\)$/, `(${ls.filter(l => l.cqty !== null).length}/${ls.length})`);
  }
  const pct = t.lines ? Math.round(100 * t.done / t.lines) : 0;
  document.getElementById('cnt-progress').innerHTML =
    `<div class="cnt-bar"><div style="width:${pct}%;"></div></div>
     <div style="font-size:13px; margin-top:4px;"><b>${t.done}</b> of ${t.lines} lines counted (${pct}%) ·
     <span style="color:#1e6b1e;">over ${num(t.var_plus, 2)}</span> ·
     <span style="color:#b00020;">short ${num(t.var_minus, 2)}</span> · net <b>${num(t.var_plus + t.var_minus, 2)}</b>` +
    (t.recount ? ` · <span class="flag flag-rc">${t.recount} to recount</span>` : '') +
    (t.noreason ? ` · <span class="flag flag-late">${t.noreason} without a reason</span>` : '') +
    (c.stat === 'OPEN' && t.moved ? ` · <span class="flag flag-moved">${t.moved} moved since the cut-off</span>` : '') + '</div>';
}

// Totals from the lines on hand, so one typed count updates them at once.
function recomputeTotals() {
  const t = { lines: 0, done: 0, recount: 0, noreason: 0, moved: 0, var_plus: 0, var_minus: 0 };
  for (const l of CNT.lines) {
    t.lines++;
    if (l.cqty !== null && l.cqty !== undefined) {
      t.done++;
      if (l.var > 0) t.var_plus += l.vval; else if (l.var < 0) t.var_minus += l.vval;
      if (l.var && !l.rsn) t.noreason++;
    }
    if (l.frecount) t.recount++;
    if (l.moved && l.moved.length) t.moved++;
  }
  return t;
}

function lineFlags(l) {
  const f = [];
  if (l.moved && l.moved.length) {
    const tip = 'Movement after the count was created / printed:\n' + l.moved.map(m =>
      `${utcLocal(m.dcre)}  ${m.num}  ${m.qty > 0 ? '+' : ''}${m.qty}`).join('\n') +
      '\nCounted after it? Use ↻ to take the book qty again now.';
    f.push(`<span class="flag flag-moved" title="${esc(tip)}">moved</span>`);
  }
  if (l.open_po) f.push(`<span class="flag flag-po" title="${esc(`Open purchase order: ${qtyFmt(l.open_po.qty)} still expected (${l.open_po.pos}). Goods on the shelf but not received in the system? Book the receipt rather than an adjustment.`)}">open PO</span>`);
  if (l.frecount) f.push('<span class="flag flag-rc" title="Over the tolerance: count it again">recount</span>');
  if (l.fwb) f.push('<span class="flag flag-wb" title="Short in one bin and over in another: probably a wrong bin — reason Wrong bin posts a transfer">wrong bin?</span>');
  if (l.fadd) f.push('<span class="flag flag-found" title="Found during the count, added to the sheet">found</span>');
  return f.join(' ');
}

function countRow(l) {
  const open = CNT.stat === 'OPEN' && can('CNT', 2);
  const inp = (field, v, extra = '') => open
    ? `<input class="cell-input edit num cnt-q" data-id="${l.id}" data-f="${field}" type="number" min="0" step="any"
         style="width:80px;" value="${v ?? ''}" onchange="saveCountQty(this)" onkeydown="countKey(event, this)" ${extra}>`
    : qtyFmt(v);
  const needRecount = l.frecount || l.cqt2 !== null;
  const rsn = open && l.var
    ? `<select class="cell-input edit" style="width:150px;" onchange="saveCountField(${l.id}, 'rsn', this.value)">
         <option value=""></option>${cntReasons.filter(r => r.fact !== 0).map(r =>
           `<option value="${esc(r.code)}"${r.code === l.rsn ? ' selected' : ''}>${esc(r.name)}</option>`).join('')}</select>`
    : esc(l.rsn_name ?? '');
  const cost = open && l.var > 0 && l.val === null
    ? `<input class="cell-input edit num" type="number" min="0" step="any" style="width:80px;" placeholder="unit cost"
         value="${l.val ?? ''}" onchange="saveCountField(${l.id}, 'val', this.value)">` : '';
  const cls = l.var > 0 ? 'cnt-var-plus' : l.var < 0 ? 'cnt-var-minus' : '';
  return `<tr data-id="${l.id}" class="${cls}">
    <td>${l.sht}</td><td>${l.line}</td><td><b>${esc(l.bin ?? '')}</b></td><td><b>${esc(l.sku)}</b></td>
    <td>${esc(l.name)}</td><td>${esc(CNT_STS_NAME[l.sts] ?? l.sts)}</td><td>${esc(l.uni ?? '')}</td>
    <td class="num">${qtyFmt(l.bqty)}</td>
    <td>${inp('cqt1', l.cqt1)}</td>
    <td>${needRecount ? inp('cqt2', l.cqt2) : ''}</td>
    <td class="num cnt-var">${l.var === null ? '' : (l.var > 0 ? '+' : '') + qtyFmt(l.var)}</td>
    <td class="num">${l.vval === null ? '' : num(l.vval, 2)}${cost}</td>
    <td>${rsn}</td><td>${lineFlags(l)}${l.mv_num ? ` <span class="hint">${esc(l.mv_num)}</span>` : ''}</td>
    <td style="white-space:nowrap;">${open && l.moved && l.moved.length ? `<button class="act-btn small" title="Take the book qty again, now" onclick="refreshCountLine(${l.id})">↻</button>` : ''}` +
    `${open && l.fadd ? `<button class="act-btn small" onclick="removeFound(${l.id}, this)">✕</button>` : ''}</td>
  </tr>`;
}

function visibleLines() {
  const sheet = document.getElementById('cnt-sheet').value;
  const show = document.getElementById('cnt-show').value;
  const find = document.getElementById('cnt-find').value.trim().toLowerCase();
  return CNT.lines.filter(l =>
    (!sheet || String(l.sht) === sheet) &&
    (!find || l.sku.toLowerCase().includes(find) || (l.bin ?? '').toLowerCase().includes(find) || (l.name ?? '').toLowerCase().includes(find)) &&
    (!show || (show === 'todo' && l.cqty === null) || (show === 'var' && l.var) ||
     (show === 'recount' && l.frecount) ||
     (show === 'flag' && (l.frecount || l.fwb || (l.moved && l.moved.length) || l.open_po || l.fadd))));
}

function renderCountLines() {
  if (!CNT) return;
  const sheet = document.getElementById('cnt-sheet').value;
  const sh = CNT.sheets.find(s => String(s.sht) === sheet);
  const team = document.getElementById('cnt-team');
  team.style.display = sh ? '' : 'none';
  team.value = sh ? (sh.team ?? '') : '';
  team.disabled = CNT.stat !== 'OPEN';
  const rows = visibleLines();
  document.getElementById('cnt-tbody').innerHTML = rows.length ? rows.map(countRow).join('')
    : '<tr><td colspan="15" class="empty-msg">No line to show.</td></tr>';
  // Found part: only on one sheet at a time, it belongs to that sheet.
  const found = document.getElementById('cnt-found');
  if (CNT.stat === 'OPEN' && can('CNT', 2) && sh) {
    const sts = CNT.sts.split(',');
    found.innerHTML = `<table class="stock-table" data-plain style="margin-top:4px;"><tbody><tr>
      <td style="white-space:nowrap;"><b>Found part on sheet ${sh.sht}</b></td>
      <td><input id="cnt-f-sku" data-part autocomplete="off" class="cell-input edit" style="width:120px;" placeholder="part number"></td>
      <td><input id="cnt-f-bin" class="cell-input edit" style="width:90px;" placeholder="bin"></td>
      <td><select id="cnt-f-sts" class="cell-input edit" style="width:110px;">${CNT_STS.filter(([c]) => sts.includes(c)).map(([c, n]) => `<option value="${c}">${n}</option>`).join('')}</select></td>
      <td><input id="cnt-f-qty" class="cell-input edit num" type="number" min="0" step="any" style="width:80px;" placeholder="qty"></td>
      <td><input id="cnt-f-val" class="cell-input edit num" type="number" min="0" step="any" style="width:110px;" placeholder="unit cost if new"
             title="Only used when the part has no cost at this location yet"></td>
      <td><button class="act-btn" onclick="addFound(${sh.sht})">+ Add to the sheet</button></td></tr></tbody></table>`;
  } else found.innerHTML = '';
}

// Enter in a count box jumps to the next one, like on paper.
function countKey(ev, el) {
  if (ev.key !== 'Enter') return;
  ev.preventDefault();
  const all = [...document.querySelectorAll('#cnt-tbody input.cnt-q')];
  const i = all.indexOf(el);
  el.blur();
  if (all[i + 1]) { all[i + 1].focus(); all[i + 1].select(); }
}

function replaceLine(l) {
  // A change on one line can change the flags of the other lines of the same part.
  const i = CNT.lines.findIndex(x => x.id === l.id);
  if (i >= 0) CNT.lines[i] = l; else CNT.lines.push(l);
  const tr = document.querySelector(`#cnt-tbody tr[data-id="${l.id}"]`);
  if (tr) {
    const focused = document.activeElement;
    const keep = focused && tr.contains(focused) ? null : focused;
    tr.outerHTML = countRow(l);
    if (keep && keep.isConnected) keep.focus();
  }
  renderCountProgress();
}

async function refreshPart(sku) {
  // Other lines of the same part (wrong bin flags) — reload just those.
  const others = CNT.lines.filter(x => x.sku === sku);
  if (others.length < 2) return;
  try {
    const full = await api(`/counts/${CNT.id}`);
    for (const l of full.lines.filter(x => x.sku === sku)) replaceLine(l);
  } catch (e) { /* the next reload catches up */ }
}

async function saveCountQty(el) {
  const id = parseInt(el.dataset.id, 10), f = el.dataset.f;
  const body = el.value === '' ? { clear: [f] } : { [f]: parseFloat(el.value) };
  try {
    const l = await api(`/counts/${CNT.id}/lines/${id}`, 'PATCH', body);
    replaceLine(l);
    setMsg('cnt-msg', '');
    refreshPart(l.sku);
  } catch (e) { setMsg('cnt-msg', esc(e.message), 'err'); el.focus(); }
}

async function saveCountField(id, field, value) {
  const body = value === '' ? (field === 'rsn' ? { clear: ['rsn'] } : {}) : { [field]: field === 'val' ? parseFloat(value) : value };
  try { replaceLine(await api(`/counts/${CNT.id}/lines/${id}`, 'PATCH', body)); setMsg('cnt-msg', ''); }
  catch (e) { setMsg('cnt-msg', esc(e.message), 'err'); }
}

async function refreshCountLine(id) {
  try { replaceLine(await api(`/counts/${CNT.id}/lines/${id}/refresh`, 'POST')); setMsg('cnt-msg', 'Book qty taken again, now.', 'ok'); }
  catch (e) { setMsg('cnt-msg', esc(e.message), 'err'); }
}

async function saveSheetTeam() {
  const sht = document.getElementById('cnt-sheet').value;
  if (!sht) return;
  const team = document.getElementById('cnt-team').value;
  try {
    await api(`/counts/${CNT.id}/sheets/${sht}`, 'PATCH', { team });
    const s = CNT.sheets.find(x => String(x.sht) === sht);
    if (s) s.team = team;
  } catch (e) { setMsg('cnt-msg', esc(e.message), 'err'); }
}

async function addFound(sht) {
  const g = id => document.getElementById(id).value.trim();
  const body = { sku: g('cnt-f-sku'), bin: g('cnt-f-bin') || null, sts: g('cnt-f-sts') || 'OK',
                 qty: parseFloat(g('cnt-f-qty')), val: numOrNull(g('cnt-f-val')) };
  if (!body.sku || isNaN(body.qty)) { setMsg('cnt-msg', 'Part number and qty, please.', 'err'); return; }
  try {
    const l = await api(`/counts/${CNT.id}/sheets/${sht}/lines`, 'POST', body);
    CNT.lines.push(l);
    renderCountLines();
    renderCountProgress();
    setMsg('cnt-msg', `${esc(l.sku)} added to sheet ${sht}, line ${l.line}.`, 'ok');
  } catch (e) { setMsg('cnt-msg', esc(e.message), 'err'); }
}

async function removeFound(id, btn) {
  if (!armed(btn)) return;
  try {
    await api(`/counts/${CNT.id}/lines/${id}`, 'DELETE');
    CNT.lines = CNT.lines.filter(l => l.id !== id);
    renderCountLines();
    renderCountProgress();
  } catch (e) { setMsg('cnt-msg', esc(e.message), 'err'); }
}

async function countAction(action, btn) {
  if (btn && ['post', 'cancel', 'fill'].includes(action) && !armed(btn)) return;
  setMsg('cnt-msg', action === 'post' ? 'Posting…' : 'Working…');
  try {
    const c = await api(`/counts/${CNT.id}/action`, 'POST', { action });
    showCount(c);
    loadCountList();
    const done = {
      post: `Posted — the variances are now stock movements (see Stock movements, note "Stock count ${esc(c.num)}").`,
      cancel: 'Cancelled — no effect on stock.',
      fill: 'Every line not counted yet now holds its book qty.',
      'refresh-moved': 'Book qty taken again, now, on the lines that had moved.',
    };
    setMsg('cnt-msg', done[action], 'ok');
  } catch (e) { setMsg('cnt-msg', esc(e.message), 'err'); }
}

function printCount(recount) {
  const sheet = document.getElementById('cnt-sheet').value;
  const book = document.getElementById('cnt-print-book').value;
  const sort = document.getElementById('cnt-print-sort').value;
  const q = [sheet ? 'sheet=' + sheet : '', recount ? 'recount=1' : '', book ? 'book=' + book : '', sort ? 'sort=' + sort : '']
    .filter(Boolean).join('&');
  printDoc(`/print/count/${CNT.id}${q ? '?' + q : ''}`);
  // First print of a sheet is recorded; show it.
  if (!recount) setTimeout(() => openCount(CNT.id), 800);
}
