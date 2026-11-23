// Freyja — Stock Movements screen + Parts > Movements tab
// Adjustments in / out (reason required) and transfers between locations / bins.
// Every stock change goes through a movement document, so stock can be audited.

let mvType = 'AI';
let mvLocations = [];      // all locations (own first), from /api/locations
let mvOwnCompanies = [];   // own companies, for the owner picker
let mvLineInfo = {};       // row index -> { name, bins:[{bin, qty}], avg, cur }

const MV_TYPE_HELP = {
  AI: 'Adjustment in: stock found or counted over. Valued at the current average cost of the part at this location (enter a unit cost if it has none yet). A reason is required.',
  AO: 'Adjustment out: stock damaged, lost or counted short. Leaves at the current average cost. A bin cannot go below zero. A reason is required.',
  TR: 'Transfer: moves stock to another location and / or bin, same owner — or changes its status (usable, damaged, quarantine, blocked) where it is: same location, pick the new status. The destination average cost is recalculated; an exchange rate is asked when the currencies differ.',
};

// Stock statuses a person can pick (In transit only comes from a supplier
// invoice in advance; it can be written off with an adjustment out).
const MV_STS = [['OK', 'Usable'], ['DM', 'Damaged'], ['QT', 'Quarantine'], ['BL', 'Blocked']];
const MV_STS_NAME = { OK: 'Usable', DM: 'Damaged', QT: 'Quarantine', BL: 'Blocked', IT: 'In transit' };
function mvStsOptions(withTransit) {
  return MV_STS.concat(withTransit ? [['IT', 'In transit']] : [])
    .map(([c, n]) => `<option value="${c}">${n}</option>`).join('');
}

async function goToMovements() {
  showScreen('screen-mv');
  try { mvLocations = await api('/locations'); } catch (e) { mvLocations = []; }
  try { mvOwnCompanies = await api('/third-parties?role=O'); } catch (e) { mvOwnCompanies = []; }
  const opts = mvLocations.map(l =>
    `<option value="${l.id}">${esc(l.full)} — ${esc(l.name)}${l.fown ? '' : ' (' + esc(l.trd_name) + ')'}</option>`).join('');
  const locSel = document.getElementById('mv-loc');
  const destSel = document.getElementById('mv-dest');
  const prevLoc = locSel.value, prevDest = destSel.value;
  locSel.innerHTML = opts;
  destSel.innerHTML = opts;
  if (prevLoc) locSel.value = prevLoc; else setHomeLoc('mv-loc');
  if (prevDest) destSel.value = prevDest;
  document.getElementById('mv-own').innerHTML =
    mvOwnCompanies.map(t => `<option value="${esc(t.code)}">${esc(t.code)} — ${esc(t.name)}</option>`).join('');
  if (!document.getElementById('mv-date').value) document.getElementById('mv-date').value = todayIso();
  if (!document.querySelectorAll('#mv-tbody tr').length) resetMoveLines();
  setMoveType(mvType);
  loadMoveList();
}

function setMoveType(t) {
  mvType = t;
  document.querySelectorAll('.mv-type-btn').forEach(b => b.classList.toggle('primary', b.dataset.type === t));
  document.getElementById('mv-help').textContent = MV_TYPE_HELP[t];
  document.getElementById('mv-dest-field').style.display = t === 'TR' ? 'flex' : 'none';
  document.getElementById('mv-note-label').textContent = t === 'TR' ? 'Comment' : 'Reason*';
  document.querySelectorAll('.mv-col-bin2').forEach(el => el.style.display = t === 'TR' ? '' : 'none');
  document.querySelectorAll('.mv-col-cost').forEach(el => el.style.display = t === 'AI' ? '' : 'none');
  document.getElementById('mv-bin-head').textContent = t === 'AI' ? 'Into bin' : 'From bin';
  document.getElementById('mv-sts-head').textContent = t === 'AI' ? 'Into status' : 'From status';
  // In transit can only be written off (adjustment out).
  document.querySelectorAll('.mv-sts').forEach(sel => {
    const v = sel.value;
    sel.innerHTML = mvStsOptions(t === 'AO');
    sel.value = [...sel.options].some(o => o.value === v) ? v : 'OK';
  });
  onMoveLocChange();
}

function mvLoc(id) { return mvLocations.find(l => String(l.id) === String(id)); }

// Owner picker only when the location is not an own company's (e.g. consignment);
// rate only for a transfer between currencies.
function onMoveLocChange() {
  const loc = mvLoc(document.getElementById('mv-loc').value);
  document.getElementById('mv-own-field').style.display = loc && !loc.fown ? 'flex' : 'none';
  const dest = mvLoc(document.getElementById('mv-dest').value);
  const needRate = mvType === 'TR' && loc && dest && loc.cur && dest.cur && loc.cur !== dest.cur;
  document.getElementById('mv-rate-field').style.visibility = needRate ? 'visible' : 'hidden';
  document.getElementById('mv-rate-label').textContent = needRate ? `Rate: 1 ${loc.cur} = ? ${dest.cur}` : 'Rate';
  if (needRate) prefillMoveRate(loc.cur, dest.cur);
  // Bin suggestions depend on the location: refresh every line already filled.
  document.querySelectorAll('#mv-tbody tr').forEach(tr => {
    if (tr.querySelector('.mv-sku').value.trim()) onMoveSku(Number(tr.dataset.i));
  });
}

function moveLineRow(i) {
  return `<tr data-i="${i}">
    <td><input class="cell-input edit mv-sku" data-part autocomplete="off" style="width:120px;" placeholder="SKU" onchange="onMoveSku(${i})"></td>
    <td class="mv-name"></td>
    <td><select class="cell-input edit mv-sts" style="width:110px;" onchange="onMoveSku(${i})">${mvStsOptions(mvType === 'AO')}</select></td>
    <td><input class="cell-input edit mv-bin" style="width:100px;" list="mv-bins-${i}"><datalist id="mv-bins-${i}"></datalist></td>
    <td class="mv-col-bin2"><select class="cell-input edit mv-sts2" style="width:110px;"><option value="">same</option>${mvStsOptions(false)}</select></td>
    <td class="mv-col-bin2"><input class="cell-input edit mv-bin2" style="width:100px;" placeholder="(no bin)"></td>
    <td><input class="cell-input edit num mv-qty" type="number" min="0" step="any" style="width:90px;">
      <input class="cell-input edit mv-nums" style="width:120px; display:block; margin-top:3px; font-size:11px;"
             placeholder="lot / serial nos." title="Tracked parts only: serials A1, A2 · lots L1:30; L2:20 · expiry L1@2027-01-31. Empty = worked out (in: the document number, out: the oldest first)"></td>
    <td class="mv-col-cost"><input class="cell-input edit num mv-cost" type="number" min="0" step="any" style="width:100px;"></td>
    <td class="mv-info" style="font-size:12px;"></td>
  </tr>`;
}

function resetMoveLines() {
  mvLineInfo = {};
  document.getElementById('mv-tbody').innerHTML = [0, 1, 2].map(moveLineRow).join('');
  setMoveType(mvType);
}

function addMoveLine() {
  const n = document.querySelectorAll('#mv-tbody tr').length;
  document.getElementById('mv-tbody').insertAdjacentHTML('beforeend', moveLineRow(n));
  setMoveType(mvType);
}

// On SKU entry: part name, bins at the source location with their qty, average cost.
async function onMoveSku(i) {
  const tr = document.querySelector(`#mv-tbody tr[data-i="${i}"]`);
  const sku = tr.querySelector('.mv-sku').value.trim();
  const info = tr.querySelector('.mv-info');
  tr.querySelector('.mv-name').textContent = '';
  info.textContent = '';
  if (!sku) return;
  let part;
  try { part = await api(`/parts/${enc(sku)}`); } catch (e) { info.innerHTML = `<span class="flag flag-over">unknown part</span>`; return; }
  tr.querySelector('.mv-sku').value = part.sku;
  tr.querySelector('.mv-name').textContent = part.name;
  const locId = document.getElementById('mv-loc').value;
  const sts = tr.querySelector('.mv-sts').value || 'OK';
  let all = [];
  try { all = (await api(`/stock/${enc(part.sku)}`)).filter(r => String(r.loc_id) === String(locId)); } catch (e) { all = []; }
  // Bins offered: the ones holding stock in the status picked; the average
  // cost covers everything at the location (one value pool).
  const rows = all.filter(r => (r.sts || 'OK') === sts);
  const qty = all.reduce((a, r) => a + r.qty, 0);
  const val = all.reduce((a, r) => a + r.qty * r.val, 0);
  const avg = qty > 0 ? val / qty : (all[0]?.val ?? null);
  const cur = all[0]?.currency ?? mvLoc(locId)?.cur ?? '';
  mvLineInfo[i] = { bins: rows, avg, cur };
  document.getElementById(`mv-bins-${i}`).innerHTML = rows.filter(r => r.bin)
    .map(r => `<option value="${esc(r.bin)}">${qtyFmt(r.qty)} in stock</option>`).join('');
  const binInput = tr.querySelector('.mv-bin');
  if (!binInput.value && rows.length) {
    const best = rows.filter(r => r.bin).sort((a, b) => b.qty - a.qty)[0];
    if (best) binInput.value = best.bin;
  }
  const costInput = tr.querySelector('.mv-cost');
  costInput.placeholder = avg === null ? 'unit cost?' : `${num(avg, 4)} (avg)`;
  const stsName = { OK: '', DM: ' damaged', QT: ' quarantine', BL: ' blocked', IT: ' in transit' };
  info.innerHTML = all.filter(r => r.qty).length
    ? all.filter(r => r.qty).map(r => `${esc(r.bin ?? '(no bin)')}${stsName[r.sts || 'OK']}: ${qtyFmt(r.qty)}`).join(' · ') + (avg !== null ? ` · avg ${esc(cur)} ${num(avg, 2)}` : '')
    : '<i>no stock here yet</i>';
}

async function postMovement() {
  const lines = [];
  document.querySelectorAll('#mv-tbody tr').forEach(tr => {
    const sku = tr.querySelector('.mv-sku').value.trim();
    if (!sku) return;
    const cost = tr.querySelector('.mv-cost').value;
    lines.push({
      sku,
      qty: parseFloat(tr.querySelector('.mv-qty').value) || 0,
      bin: tr.querySelector('.mv-bin').value.trim() || null,
      bin2: mvType === 'TR' ? (tr.querySelector('.mv-bin2').value.trim() || null) : null,
      val: mvType === 'AI' && cost !== '' ? parseFloat(cost) : null,
      sts: tr.querySelector('.mv-sts').value || 'OK',
      sts2: mvType === 'TR' ? (tr.querySelector('.mv-sts2').value || null) : null,
      nums: tr.querySelector('.mv-nums').value.trim() || null,
    });
  });
  if (!lines.length) { setMsg('mv-msg', 'Enter at least one line.', 'err'); return; }
  const loc = mvLoc(document.getElementById('mv-loc').value);
  const rate = document.getElementById('mv-rate').value;
  const body = {
    type: mvType,
    loc_id: loc.id,
    dest_id: mvType === 'TR' ? parseInt(document.getElementById('mv-dest').value, 10) : null,
    own: loc.fown ? null : document.getElementById('mv-own').value,
    ddoc: document.getElementById('mv-date').value || null,
    note: document.getElementById('mv-note').value.trim() || null,
    rate: rate === '' ? null : parseFloat(rate),
    lines,
  };
  try {
    const m = await api('/movements', 'POST', body);
    setMsg('mv-msg', `${esc(m.type_name)} ${esc(m.num ?? m.id)} posted — ${m.lines.length} line(s). Stock updated.`, 'ok');
    document.getElementById('mv-note').value = '';
    resetMoveLines();
    loadMoveList();
    showMoveDetail(m);
  } catch (e) {
    setMsg('mv-msg', esc(e.message), 'err');
  }
}

async function loadMoveList() {
  const type = document.getElementById('mv-filter').value;
  let rows = [];
  try { rows = await api(`/movements?limit=30${type ? '&type=' + enc(type) : ''}`); } catch (e) { rows = []; }
  document.getElementById('mv-list-tbody').innerHTML = rows.length ? rows.map(m => `
    <tr onclick="openMove(${m.id})">
      <td><b>${esc(m.num ?? m.id)}</b></td><td>${esc(m.ddoc)}</td><td>${esc(m.type_name ?? m.type)}</td>
      <td>${esc(m.loc_full)} — ${esc(m.loc_name)}${m.dest_full ? ' → ' + esc(m.dest_full) : ''}</td>
      <td>${esc(m.type === 'RS' ? m.trd_name : (m.note ?? ''))}</td>
      <td class="num">${m.nlines}</td><td class="num">${esc(m.cur ?? '')} ${num(m.total, 2)}</td>
    </tr>`).join('') : '<tr><td colspan="7" class="empty-msg">No movement yet.</td></tr>';
}

async function openMove(id) {
  try { showMoveDetail(await api(`/movements/${id}`)); } catch (e) { /* ignore */ }
}

function showMoveDetail(m) {
  const cur = esc(m.cur ?? '');
  document.getElementById('mv-detail').innerHTML =
    `<b>${esc(m.type_name ?? m.type)} ${esc(m.num ?? m.id)}</b> · ${esc(m.ddoc)} · ${esc(m.loc_full)} — ${esc(m.loc_name)}` +
    (m.dest_full ? ` → ${esc(m.dest_full)} — ${esc(m.dest_name)}` : '') + (m.note ? ` · <i>${esc(m.note)}</i>` : '') +
    `<table class="stock-table" style="margin-top:6px;"><thead><tr><th>#</th><th>SKU</th><th>Name</th><th>Status</th><th>Bin</th>` +
    (m.type === 'TR' ? '<th>To status</th><th>To bin</th>' : '') + `<th>Qty</th><th>Unit cost</th></tr></thead><tbody>` +
    m.lines.map(l => `<tr><td>${l.line}</td><td>${esc(l.sku)}</td><td>${esc(l.name)}${l.nums ? `<div class="hint" style="margin:0;">${esc(l.nums)}</div>` : ''}</td>` +
      `<td>${esc(MV_STS_NAME[l.sts || 'OK'])}</td><td>${esc(l.bin ?? '')}</td>` +
      (m.type === 'TR' ? `<td>${l.sts2 ? esc(MV_STS_NAME[l.sts2]) : ''}</td><td>${esc(l.bin2 ?? '')}</td>` : '') +
      `<td class="num">${qtyFmt(l.qty)}</td><td class="num">${cur} ${num(l.val, 4)}</td></tr>`).join('') +
    '</tbody></table>';
}

// ===================== PARTS > MOVEMENTS TAB =====================

async function loadPartMovements(sku) {
  let rows = [];
  try { rows = await api(`/parts/${enc(sku)}/movements`); } catch (e) { rows = []; }
  const tbody = document.getElementById('partmv-tbody');
  if (!rows.length) {
    tbody.innerHTML = '<tr><td colspan="8" class="empty-msg">No movement recorded for this part yet.</td></tr>';
    return;
  }
  const typeName = { RS: 'Receipt', AI: 'Adjustment in', AO: 'Adjustment out', TR: 'Transfer', DC: 'Delivery', RC: 'Customer return', RT: 'Return to supplier' };
  tbody.innerHTML = rows.map(r => {
    let ref = '';
    if (r.type === 'RS') ref = `${esc(r.trd_name)}${r.po ? ` · <span class="link" onclick="openPO(${r.po})">PO ${r.po}</span>` : ''}`;
    else if (r.type === 'TR') ref = r.qty < 0 ? `→ ${esc(r.other_loc)}` : `← ${esc(r.other_loc)}`;
    if (r.note) ref += (ref ? ' · ' : '') + `<i>${esc(r.note)}</i>`;
    return `<tr>
      <td class="nowrap">${esc(r.ddoc)}</td>
      <td>${esc(typeName[r.type] ?? r.type)}</td>
      <td>${esc(r.num ?? r.doc)}</td>
      <td>${esc(r.loc_full)} — ${esc(r.loc_name)}</td>
      <td>${esc(r.bin ?? '')}</td>
      <td class="num" style="font-weight:600; color:${r.qty < 0 ? '#b00020' : '#1e6b1e'};">${r.qty > 0 ? '+' : ''}${qtyFmt(r.qty)}</td>
      <td class="num">${esc(r.cur ?? '')} ${num(r.val, 4)}</td>
      <td>${ref}</td>
    </tr>`;
  }).join('');
}

// Fill the transfer rate from the currency table, so the usual case needs no
// typing. It stays editable: a one-off transfer can carry its own rate.
async function prefillMoveRate(src, dst) {
  const field = document.getElementById('mv-rate');
  const hint = document.getElementById('mv-rate-hint');
  const r = await lookupRate(src, dst);
  if (r === null || r === undefined) {
    if (hint) hint.textContent = `No rate set for ${src} → ${dst} — type it, or set it in Parameters > General.`;
    return;
  }
  if (hint) hint.textContent = `From the currency table. Change it for this transfer if needed.`;
  if (!field.value || field.dataset.auto === '1') {
    field.value = r;
    field.dataset.auto = '1';
  }
}
