// Freyja — Stock Reordering screen
// Location / ABC scope, rule evaluation display, draft POs from ticked lines.

// ===================== STOCK REORDERING =====================

let reorderRows = [];
let reorderSelectedKey = null;   // one row selected at a time (drives Parts info)
let abcAllLevels = [];
let abcSelectedLevels = new Set(); // empty set = no filter (include every level)
let abcPendingLevels = new Set();  // working copy while the modal is open
let warehouseTree = [];            // [{code, name, locations:[{id, code, full, name}]}] - own companies only
let warehouseSelection = new Set(); // location ids (as strings) currently applied
let warehousePending = new Set();   // working copy while the modal is open
let ruleLabels = {};               // res.res code -> label, from the codebook (cod)

async function goToStockReordering() {
  showScreen('screen-stock-reordering');
  switchReorderTab('list');
  reorderRows = [];
  reorderSelectedKey = null;
  renderReorderTable();

  await checkCompaniesSetup();
  warehouseTree = await (await fetch(`${API}/locations-tree`)).json();
  const codes = await (await fetch(`${API}/codes/res.res`)).json();
  ruleLabels = Object.fromEntries(codes.map(c => [c.code, c.name]));
  // Default: the person's home location; without one, every location.
  warehouseSelection = new Set();
  const home = homeLocId();
  const all = warehouseTree.flatMap(c => c.locations.map(l => String(l.id)));
  if (home && all.includes(String(home))) warehouseSelection.add(String(home));
  else all.forEach(id => warehouseSelection.add(id));
  updateScopeSummary();
}

function totalBranchCount() {
  return warehouseTree.reduce((n, c) => n + c.locations.length, 0);
}

function updateScopeSummary() {
  const el = document.getElementById('reorder-scope-summary');
  const total = totalBranchCount();
  if (warehouseSelection.size === 0) {
    el.value = 'Nothing selected';
  } else if (warehouseSelection.size === total) {
    el.value = 'All companies / locations';
  } else if (warehouseTree.length === 1) {
    el.value = `${warehouseSelection.size} of ${total} locations`;
  } else {
    const companiesTouched = warehouseTree.filter(c => c.locations.some(l => warehouseSelection.has(String(l.id)))).length;
    el.value = `${warehouseSelection.size} location(s) across ${companiesTouched} compan${companiesTouched === 1 ? 'y' : 'ies'}`;
  }
}

function openWarehousePicker() {
  warehousePending = new Set(warehouseSelection);
  renderWarehouseTree();
  document.getElementById('warehouse-picker-modal').classList.add('active');
}

function renderWarehouseTree() {
  const el = document.getElementById('warehouse-picker-tree');
  if (!warehouseTree.length) {
    el.innerHTML = '<p class="empty-msg">No own company with a warehouse or plant set up yet.</p>';
    return;
  }
  el.innerHTML = warehouseTree.map(c => {
    const ids = c.locations.map(l => String(l.id));
    const checkedCount = ids.filter(t => warehousePending.has(t)).length;
    return `
    <div style="margin-bottom: 10px;">
      <label style="display:flex; align-items:center; gap:8px; font-weight:600; color:#c1560e;">
        <input type="checkbox" data-trd="${c.code}"
               ${checkedCount === ids.length ? 'checked' : ''}
               onchange="toggleCompanyPending('${c.code}', this.checked)">
        ${c.name}
      </label>
      ${c.locations.map(l => `
        <label style="display:flex; align-items:center; gap:8px; margin-left:28px; margin-top:4px;">
          <input type="checkbox" ${warehousePending.has(String(l.id)) ? 'checked' : ''}
                 onchange="toggleBranchPending('${l.id}', this.checked)">
          ${l.full} — ${l.name}
        </label>`).join('')}
    </div>`;
  }).join('');
  // Set indeterminate state (can't be done via HTML attribute).
  warehouseTree.forEach(c => {
    const ids = c.locations.map(l => String(l.id));
    const checkedCount = ids.filter(t => warehousePending.has(t)).length;
    const input = el.querySelector(`input[data-trd="${c.code}"]`);
    if (input) input.indeterminate = checkedCount > 0 && checkedCount < ids.length;
  });
}

function toggleCompanyPending(trdCode, checked) {
  const company = warehouseTree.find(c => c.code === trdCode);
  company.locations.forEach(l => {
    if (checked) warehousePending.add(String(l.id)); else warehousePending.delete(String(l.id));
  });
  renderWarehouseTree();
}

function toggleBranchPending(locId, checked) {
  if (checked) warehousePending.add(String(locId)); else warehousePending.delete(String(locId));
  renderWarehouseTree();
}

function applyWarehouseSelection() {
  warehouseSelection = new Set(warehousePending);
  updateScopeSummary();
  document.getElementById('warehouse-picker-modal').classList.remove('active');
}

function cancelWarehouseSelection() {
  document.getElementById('warehouse-picker-modal').classList.remove('active');
}

function switchReorderTab(name) {
  document.getElementById('reorder-tab-btn-list').classList.toggle('active', name === 'list');
  document.getElementById('reorder-tab-btn-info').classList.toggle('active', name === 'info');
  document.getElementById('reorder-tab-list').classList.toggle('active', name === 'list');
  document.getElementById('reorder-tab-info').classList.toggle('active', name === 'info');
}

async function onAbcToggle() {
  const checkbox = document.getElementById('reorder-abc-toggle');
  if (!checkbox.checked) {
    abcSelectedLevels.clear();
    document.getElementById('reorder-abc-summary').textContent = '';
    return;
  }
  if (!abcAllLevels.length) {
    abcAllLevels = await (await fetch(`${API}/abc-levels`)).json();
  }
  abcPendingLevels = new Set(abcSelectedLevels);
  document.getElementById('abc-checkboxes').innerHTML = abcAllLevels.map(lv => `
    <label style="display:block; margin-bottom:6px;">
      <input type="checkbox" value="${lv}" ${abcPendingLevels.has(lv) ? 'checked' : ''}
             onchange="toggleAbcLevel('${lv}', this.checked)"> ${lv}
    </label>`).join('') || '<p class="empty-msg">No levels set on any part yet.</p>';
  document.getElementById('abc-modal').classList.add('active');
}

function toggleAbcLevel(lv, checked) {
  if (checked) abcPendingLevels.add(lv); else abcPendingLevels.delete(lv);
}

function applyAbcSelection() {
  abcSelectedLevels = new Set(abcPendingLevels);
  document.getElementById('abc-modal').classList.remove('active');
  document.getElementById('reorder-abc-toggle').checked = abcSelectedLevels.size > 0;
  document.getElementById('reorder-abc-summary').textContent =
    abcSelectedLevels.size ? `(${Array.from(abcSelectedLevels).join(', ')})` : '';
}

function cancelAbcSelection() {
  document.getElementById('abc-modal').classList.remove('active');
  document.getElementById('reorder-abc-toggle').checked = abcSelectedLevels.size > 0;
}

async function runReorderCalculate(silent = false) {
  if (warehouseSelection.size === 0) {
    reorderRows = [];
    renderReorderTable();
    document.getElementById('no-reorder-modal').classList.add('active');
    return;
  }
  const total = totalBranchCount();
  const scope = warehouseSelection.size === total ? 'ALL' : Array.from(warehouseSelection).join(',');
  const params = new URLSearchParams({ scope });
  if (abcSelectedLevels.size) params.set('levels', Array.from(abcSelectedLevels).join(','));

  const res = await fetch(`${API}/reorder?${params}`);
  reorderRows = res.ok ? await res.json() : [];
  reorderRows.forEach(r => {
    r.key = `${r.sku}|${r.loc_id}`;
    // qty_raw is the rule's own proposal; the packaging of whichever supplier is
    // chosen is applied on top of it, and again when the supplier is switched.
    r.qty_base = r.qty_raw != null ? r.qty_raw : r.qty_proposed;
    applyRounding(r);
  });
  reorderSelectedKey = null;
  reorderChecked.clear();
  document.getElementById('reorder-check-all').checked = false;
  if (!silent) setMsg('reorder-msg', '');
  renderReorderTable();

  if (reorderRows.length === 0 && !silent) {
    document.getElementById('no-reorder-modal').classList.add('active');
  }
}

function closeNoReorderModal() {
  document.getElementById('no-reorder-modal').classList.remove('active');
}

function renderReorderTable() {
  const tbody = document.getElementById('reorder-tbody');
  if (!reorderRows.length) {
    tbody.innerHTML = '<tr><td colspan="13" class="empty-msg">Nothing needs reordering right now.</td></tr>';
    updateReorderTotals();
    return;
  }
  const src = (document.getElementById('reorder-source') || {}).value || '';
  const rows = reorderRows.filter(r => !src || (src === 'MAKE' ? r.supplier === 'MAKE' : src === 'BUY' ? r.supplier !== 'MAKE' : r.source === src));
  // DDMRP lines: lowest priority (net flow / top of green) first, the rest after in the order calculated.
  if (((document.getElementById('reorder-sort') || {}).value || 'PRIO') === 'PRIO') {
    const p = r => r.buffer && r.buffer.priority != null ? r.buffer.priority : Infinity;
    rows.sort((a, b) => p(a) - p(b));
  }
  if (!rows.length) {
    tbody.innerHTML = '<tr><td colspan="13" class="empty-msg">No line of this kind.</td></tr>';
    updateReorderTotals();
    return;
  }
  tbody.innerHTML = rows.map(r => {
    const cur = r.currency ?? '';
    const proposed = r.qty_proposed === null ? '—' : r.qty_proposed;
    const after = r.qty_after_order === null ? '—' : r.qty_after_order;
    const totalVal = r.total_value === null ? '—' : `${cur} ${r.total_value.toFixed(2)}`;
    const roundFlag = r.round_note
      ? `<span class="flag flag-cheap" title="Rounded up from ${r.qty_base}">${esc(r.round_note)}</span>`
      : '';
    const qtyCell = r.qty_editable
      ? `<td onclick="event.stopPropagation()" class="nowrap"><input type="number" min="0" step="any" class="cell-input edit num"
            style="width:80px;" placeholder="qty?" value="${r.qty_proposed ?? ''}"
            onchange="setManualQty('${r.key}', this.value)">${roundFlag}</td>`
      : `<td class="num nowrap">${proposed}${roundFlag}</td>`;
    const onOrder = `${r.qto || ''}${r.qdraft ? ` <span class="flag" title="On draft POs / planned manufacturing orders">+${r.qdraft} draft</span>` : ''}` +
      (r.mo ? ` <span class="hint" style="margin:0;" title="Manufacturing orders ${esc(r.mo.nums.join(', '))}">incl. MO</span>` : '');
    return `
    <tr data-key="${r.key}" class="${reorderSelectedKey === r.key ? 'selected' : ''}" onclick="selectReorderRow('${r.key}')">
      <td onclick="event.stopPropagation()"><input type="checkbox" ${reorderChecked.has(r.key) ? 'checked' : ''}
          onchange="toggleReorderLine('${r.key}', this.checked)"></td>
      <td>${r.sku}${r.buffer ? bufferMini(r.buffer, 90) : ''}${r.source === 'SO' ? (r.mo_nums && r.mo_nums.length && r.mo_nums.length === r.so_nums.length
          ? ' <span class="flag flag-price" title="No rule: components of manufacturing orders, not covered">production</span>'
          : ' <span class="flag flag-price" title="No rule: ordered by customers, not covered">customer order</span>') : ''}</td>
      <td>${esc(r.name)}</td>
      <td>${esc(r.own_name)}</td>
      <td>${esc(r.loc_name)}</td>
      <td onclick="event.stopPropagation()">${supplierCell(r)}</td>
      <td class="num">${r.stock}</td>
      <td class="num"${r.next_expected ? ` title="Next expected ${r.next_expected}"` : ''}>${onOrder}</td>
      <td class="num"${r.qres ? ` title="${esc(r.so_nums.join(', '))}${r.dneed ? ' — first needed ' + r.dneed : ''}"` : ''}>${r.qres ? '−' + r.qres : ''}</td>
      ${qtyCell}
      <td class="num">${after}</td>
      <td class="num">${cur} ${r.val.toFixed(4)}</td>
      <td class="num">${totalVal}</td>
    </tr>`;
  }).join('');
  updateReorderTotals();
}

function selectReorderRow(key) {
  reorderSelectedKey = key;
  renderReorderTable();
  const r = reorderRows.find(row => row.key === key);
  if (!r) return;
  document.getElementById('reorder-info-des').value = r.name ?? '';
  document.getElementById('reorder-info-restype').value = r.source === 'SO'
    ? 'No rule — customer orders not covered by stock and purchase orders'
    : `${r.res_code} — ${ruleLabels[String(r.res_code)] ?? 'unknown code'}`;
  document.getElementById('reorder-info-brand').value = r.brand ?? '';
  document.getElementById('reorder-info-lvl').value = r.level ?? '';
  document.getElementById('reorder-info-cname').value = r.own_name ?? '';
  document.getElementById('reorder-info-wname').value = `${r.loc_full} — ${r.loc_name}`;
  document.getElementById('reorder-info-stock').value = r.stock;
  document.getElementById('reorder-info-qto').value =
    `${r.qto || 0}${r.next_expected ? ' (next expected ' + r.next_expected + ')' : ''}${r.qdraft ? ` + ${r.qdraft} on draft POs` : ''}` +
    (r.qres ? ` · customer orders ${r.qres} (${r.so_nums.join(', ')})` : '');
  document.getElementById('reorder-info-proposed').value =
    (r.qty_proposed ?? '—') + (r.round_note ? ` (rounded up from ${r.qty_base}: ${r.round_note})` : '');
  // DDMRP: the buffer drawn, the sentence folded under it; other rules: the sentence, wrapped.
  document.getElementById('reorder-info-buffer').innerHTML = r.buffer ? bufferCard(r.buffer) : '';
  document.getElementById('reorder-info-reason').textContent = r.reason ?? '';
  document.getElementById('reorder-info-calc').open = !r.buffer;
}

// Every currency present gets its own subtotal, same reasoning as the Parts screen.
function updateReorderTotals() {
  let qty = 0;
  const byCurrency = new Map();
  reorderRows.forEach(r => {
    if (r.qty_proposed === null) return;
    qty += r.qty_proposed;
    const cur = r.currency ?? '';
    byCurrency.set(cur, (byCurrency.get(cur) || 0) + (r.total_value ?? 0));
  });
  document.getElementById('reorder-total-qty-btn').textContent = `Total qty to order: ${qty}`;
  const valText = byCurrency.size
    ? Array.from(byCurrency.entries()).map(([cur, sum]) => `${cur} ${sum.toFixed(2)}`).join('  +  ')
    : '0.00';
  document.getElementById('reorder-total-val-btn').textContent = `Total Order Value: ${valText}`;
}

// ===================== REORDER -> PO =====================

let reorderChecked = new Set();

function supplierCell(r) {
  const makeTag = r.make_ok ? '<span class="flag flag-cheap" title="Made here: a planned manufacturing order">make</span>'
    : '<span class="flag flag-over" title="Made part with no released bill of materials — Manufacturing > Bills of materials">make — no BOM</span>';
  if (r.make && !(r.suppliers || []).length) return makeTag;
  if (!r.suppliers || !r.suppliers.length) {
    return '<span class="flag flag-over" title="Add a supplier in Parts > Suppliers">no supplier</span>';
  }
  const opts = r.suppliers.map(s =>
    `<option value="${esc(s.code)}" ${s.code === r.supplier ? 'selected' : ''}>${esc(s.code)}${s.fdef ? ' ★' : ''} — ${s.landed === null ? 'no price' : esc(s.cur) + ' ' + num(s.landed, 2)}</option>`).join('');
  // Flag when another supplier has a lower landed cost (same currency).
  const chosen = r.suppliers.find(s => s.code === r.supplier);
  const cheaper = chosen && chosen.landed !== null
    ? r.suppliers.filter(s => s.code !== chosen.code && s.landed !== null && s.cur === chosen.cur && s.landed < chosen.landed)
        .sort((a, b) => a.landed - b.landed)[0]
    : null;
  const makeOpt = r.make ? `<option value="MAKE" ${r.supplier === 'MAKE' ? 'selected' : ''}>Make here${r.make_ok ? '' : ' (no BOM)'}</option>` : '';
  return `<select class="cell-input edit" onchange="setReorderSupplier('${r.key}', this.value)">${makeOpt}${opts}</select>` +
    (cheaper ? `<div style="margin-top:3px;"><span class="flag flag-price" style="margin-left:0;" title="${esc(cheaper.code)} landed ${esc(cheaper.cur)} ${num(cheaper.landed, 2)}">cheaper: ${esc(cheaper.code)} ${esc(cheaper.cur)} ${num(cheaper.landed, 2)}</span></div>` : '');
}

// Same rounding as the backend: at least the minimum order quantity, then a
// whole number of order multiples.
function roundOrderQty(qty, sup) {
  if (!sup) return { qty, why: null };
  let q = Math.round(qty * 1000) / 1000;
  const why = [];
  if (sup.moq && q < sup.moq) { q = sup.moq; why.push(`minimum ${sup.moq}`); }
  if (sup.mult && sup.mult > 0) {
    const rounded = Math.round(Math.ceil(Number((q / sup.mult).toFixed(6))) * sup.mult * 1000) / 1000;
    if (rounded !== q) { q = rounded; why.push(`multiple of ${sup.mult}`); }
  }
  return { qty: q, why: why.length ? why.join(' and ') : null };
}

// Re-apply the rounding of the chosen supplier to the proposal.
function applyRounding(r) {
  const sup = (r.suppliers || []).find(s => s.code === r.supplier);
  const base = r.qty_base != null ? r.qty_base : r.qty_proposed;
  if (base != null && r.supplier === 'MAKE') {          // made: no supplier packaging
    r.qty_proposed = base; r.round_note = null;
    r.qty_after_order = r.stock + (r.qto || 0) + (r.qdraft || 0) - (r.qres || 0) + base;
    r.total_value = base * r.val;
    return;
  }
  if (base == null || !sup) { r.round_note = null; return; }
  r.qty_base = base;
  const { qty, why } = roundOrderQty(base, sup);
  r.qty_proposed = qty;
  r.round_note = why;
  r.qty_after_order = r.stock + (r.qto || 0) + (r.qdraft || 0) - (r.qres || 0) + qty;
  r.total_value = qty * r.val;
}

function setReorderSupplier(key, code) {
  const r = reorderRows.find(x => x.key === key);
  r.supplier = code;
  applyRounding(r);
  renderReorderTable();
}

function setManualQty(key, value) {
  const r = reorderRows.find(x => x.key === key);
  const q = parseFloat(value);
  if (isNaN(q) || q <= 0) {
    r.qty_base = null; r.qty_proposed = null; r.round_note = null;
    r.qty_after_order = null; r.total_value = null;
  } else {
    r.qty_base = Math.round(q * 1000) / 1000;
    applyRounding(r);
    reorderChecked.add(key);
  }
  renderReorderTable();
}

function toggleReorderLine(key, checked) {
  if (checked) reorderChecked.add(key); else reorderChecked.delete(key);
}

function toggleAllReorder(checked) {
  const src = (document.getElementById('reorder-source') || {}).value || '';
  reorderChecked = checked ? new Set(reorderRows.filter(r => !src || (src === 'MAKE' ? r.supplier === 'MAKE' : src === 'BUY' ? r.supplier !== 'MAKE' : r.source === src)).map(r => r.key)) : new Set();
  renderReorderTable();
}

async function createPOsFromReorder() {
  const all = reorderRows.filter(r => reorderChecked.has(r.key));
  if (!all.length) { setMsg('reorder-msg', 'Tick the lines to order first.', 'err'); return; }
  const lines = all.filter(r => r.supplier !== 'MAKE'), make = all.filter(r => r.supplier === 'MAKE');
  const problems = [];
  make.forEach(r => {
    if (!r.qty_proposed || r.qty_proposed <= 0) problems.push(`${r.sku} @ ${r.loc_name}: no quantity`);
    else if (!r.make_ok) problems.push(`${r.sku}: no released bill of materials`);
  });
  lines.forEach(r => {
    if (!r.supplier) problems.push(`${r.sku} @ ${r.loc_name}: no supplier`);
    else if (!r.qty_proposed || r.qty_proposed <= 0) problems.push(`${r.sku} @ ${r.loc_name}: no quantity`);
  });
  if (problems.length) { setMsg('reorder-msg', 'Cannot create: ' + problems.map(esc).join(' · '), 'err'); return; }
  let made = null;
  if (make.length) {
    try {
      made = await api('/mo/from-reorder', 'POST', { lines: make.map(r => ({ sku: r.sku, loc_id: r.loc_id, qty: r.qty_proposed,
                                                                            due: r.dneed || null })) });
    } catch (e) { setMsg('reorder-msg', esc(e.message), 'err'); return; }
    if (!lines.length) {
      await runReorderCalculate(true);
      return showMadeMos(made);
    }
  }
  try {
    const res = await api('/purchase-orders/from-reorder', 'POST', {
      lines: lines.map(r => ({ sku: r.sku, loc_id: r.loc_id, qty: r.qty_proposed, supplier: r.supplier,
                               dneed: r.source === 'SO' ? r.dneed : null })),
    });
    await runReorderCalculate(true);
    // Straight to the order just made: one button per PO, big enough to see.
    const docs = res.docs || res.created.map(id => ({ id, num: 'PO ' + id }));
    setMsg('reorder-msg', `<b>Draft PO${docs.length > 1 ? 's' : ''} created.</b> Open to review and send: ` +
      docs.map(d => `<button class="act-btn primary" style="margin:4px 6px 0 0;" onclick="openPO(${d.id})">` +
        `Open ${esc(d.num)}${d.supplier_name ? ' — ' + esc(d.supplier_name) : ''}</button>`).join('') +
      (made ? madeMosHtml(made) : ''), 'ok');
    document.getElementById('reorder-msg').scrollIntoView({ behavior: 'smooth', block: 'center' });
  } catch (e) {
    setMsg('reorder-msg', esc(e.message), 'err');
  }
}


// Planned manufacturing orders made from the make lines.
function madeMosHtml(made) {
  return `<div style="margin-top:6px;"><b>Planned manufacturing order${made.created.length > 1 ? 's' : ''}:</b> ` +
    made.created.map(m => `<button class="act-btn" style="margin:4px 6px 0 0;" onclick="goToMos(${m.id})">${esc(m.num)} — ${esc(m.sku)} × ${qtyFmt(m.qty)}</button>`).join('') +
    (made.errors.length ? `<div class="msg err" style="display:block;">${made.errors.map(esc).join(' · ')}</div>` : '') + '</div>';
}

function showMadeMos(made) {
  setMsg('reorder-msg', madeMosHtml(made) + '<div class="hint" style="margin:0;">Check the dates, then release them (Manufacturing > Manufacturing orders) — Capacity planning shows the load.</div>', 'ok');
  document.getElementById('reorder-msg').scrollIntoView({ behavior: 'smooth', block: 'center' });
}
