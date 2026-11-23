// Freyja — Receipts screen
// Receive open PO lines of a supplier at a location; recent receipts.

// ===================== RECEIPTS SCREEN =====================

let rcvData = null;      // { loc_cur, coef, lines, held }
let rcvType = 'RS';      // RS receipt · RT return to supplier

const RCV_TYPE_HELP = {
  RS: 'Receipt: goods arriving against open purchase order lines. Stock is valued at PO price × supplier coefficient (× exchange rate when the PO currency differs from the location\'s); the average cost of the part at this location is recalculated.',
  RT: 'Return to supplier: goods going back — pick the status they go back from (usable, damaged…, or in transit when they never arrived). Stock leaves at the same landed cost it came in at, and the purchase order line reopens — close it short if the supplier is not replacing the goods.',
};

function setReceiptType(t) {
  rcvType = t;
  document.querySelectorAll('.rcv-type-btn').forEach(b => b.classList.toggle('primary', b.dataset.type === t));
  document.getElementById('rcv-help').textContent = RCV_TYPE_HELP[t];
  document.getElementById('rcv-note-row').style.display = t === 'RT' ? 'flex' : 'none';
  document.getElementById('rcv-load-btn').textContent = t === 'RS' ? 'Load open lines' : 'Load received lines';
  document.getElementById('rcv-qty-head').textContent = t === 'RS' ? 'Receive now' : 'Return now';
  document.getElementById('rcv-fill-btn').textContent = t === 'RS' ? 'Fill all open quantities' : 'Fill all received quantities';
  document.getElementById('rcv-post-btn').textContent = t === 'RS' ? 'Post receipt' : 'Post return';
  rcvData = null;
  renderReceiptLines();
  setMsg('rcv-msg', '');
}

async function goToReceipts() {
  showScreen('screen-rcv');
  ownLocTree = [];
  await Promise.all([ensureSupplierList(true), ensureOwnLocTree()]);
  const sel = document.getElementById('rcv-loc');
  const prev = sel.value;
  sel.innerHTML = ownLocTree.flatMap(c => c.locations.map(l =>
    `<option value="${l.id}">${esc(l.full)} — ${esc(l.name)}${ownLocTree.length > 1 ? ' (' + esc(c.name) + ')' : ''}</option>`)).join('');
  if (prev) sel.value = prev; else setHomeLoc('rcv-loc');
  if (!document.getElementById('rcv-date').value) document.getElementById('rcv-date').value = todayIso();
  setReceiptType(rcvType);
  loadReceiptList();
}

async function loadReceiptLines() {
  const supplier = document.getElementById('rcv-sup').value.trim();
  const loc_id = document.getElementById('rcv-loc').value;
  if (!supplier || !loc_id) { setMsg('rcv-msg', 'Pick a supplier and a location.', 'err'); return; }
  try {
    rcvData = await api(`/receipts/open-lines?supplier=${enc(supplier)}&loc_id=${enc(loc_id)}&type=${rcvType}`);
  } catch (e) {
    rcvData = null;
    setMsg('rcv-msg', esc(e.message), 'err');
    renderReceiptLines();
    return;
  }
  const heldNote = rcvData.held && rcvData.held.length
    ? ` <span class="flag flag-hold">${rcvData.held.length} line(s) on hold</span> not shown: ` +
      rcvData.held.map(h => `<span class="link" onclick="openPO(${h.po})">${esc(h.po_num ?? h.po)}/${h.line} ${esc(h.sku)}</span>${h.hold ? ' (' + esc(h.hold) + ')' : ''}`).join(', ')
    : '';
  const nothing = rcvType === 'RS'
    ? 'No receivable PO line for this supplier at this location.'
    : 'Nothing received from this supplier at this location, so there is nothing to return.';
  // Goods of this supplier invoiced in advance and on their way here.
  let transitNote = '';
  if (rcvType === 'RS') {
    try {
      const all = await api(`/receipts?supplier=${enc(supplier)}&type=RS&limit=100`);
      const it = all.filter(r => r.transit_left > 0 && String(r.loc_full) === String((ownLocTree.flatMap(c => c.locations).find(l => String(l.id) === String(loc_id)) || {}).full));
      if (it.length) transitNote = ` <span class="flag flag-late">in transit</span> ` + it.map(r =>
        `<button class="act-btn small" onclick="openReceipt(${r.id})">${esc(r.num)} — ${qtyFmt(r.transit_left)}${r.deta ? ' · ETA ' + esc(r.deta) : ''}</button>`).join(' ') +
        ' — open it to post the arrival.';
    } catch (e) { /* ignore */ }
  }
  setMsg('rcv-msg', (rcvData.lines.length ? '' : nothing) + heldNote + transitNote, rcvData.lines.length || transitNote ? '' : 'err');
  // Exchange rate needed when the PO currency differs from the location's.
  const poCur = rcvData.lines.find(l => l.cur && rcvData.loc_cur && l.cur !== rcvData.loc_cur)?.cur;
  document.getElementById('rcv-rate-field').style.visibility = poCur ? 'visible' : 'hidden';
  document.getElementById('rcv-rate-label').textContent = poCur ? `Rate: 1 ${poCur} = ? ${rcvData.loc_cur}` : 'Rate';
  if (poCur) prefillReceiptRate(poCur, rcvData.loc_cur);
  renderReceiptLines();
}

function renderReceiptLines() {
  const tbody = document.getElementById('rcv-tbody');
  if (!rcvData || !rcvData.lines.length) {
    tbody.innerHTML = `<tr><td colspan="11" class="empty-msg">${rcvType === 'RS'
      ? 'Nothing to receive — pick a supplier and a location, then Load open lines.'
      : 'Nothing to return — pick a supplier and a location, then Load received lines.'}</td></tr>`;
    updateReceiptSummary();
    return;
  }
  tbody.innerHTML = rcvData.lines.map((l, i) => `
    <tr>
      <td><span class="link" onclick="openPO(${l.po})">${esc(l.po_num ?? l.po)}</span></td>
      <td>${l.line}</td>
      <td>${esc(l.sku)}</td>
      <td>${esc(l.name)}${typeof pegFlag === 'function' ? pegFlag(l) : ''}${l.puni ? `<div class="hint" style="margin:0;">bought by ${esc(l.puni)} of ${qtyFmt(l.pfac)} ${esc(l.uni ?? '')}</div>` : ''}</td>
      <td class="num">${qtyFmt(l.qty)}</td>
      <td class="num">${qtyFmt(l.qty_rcv)}</td>
      <td class="num">${qtyFmt(l.qty_open)}</td>
      <td class="num">${esc(l.cur ?? '')} ${num(l.price, 4)}</td>
      <td class="nowrap">${esc(l.dexp)}${l.fover ? '<span class="flag flag-over">overdue</span>' : ''}</td>
      <td><input class="cell-input edit num rcv-qty" data-i="${i}" type="number" min="0" max="${rcvMax(l)}" step="any"
                 style="width:90px;" oninput="updateReceiptSummary()" title="In ${esc(l.uni ?? 'stock units')}">
          <div class="hint rcv-pack" data-i="${i}" style="margin:0; white-space:nowrap;"></div></td>
      <td class="nowrap">${rcvType === 'RT' ? `<select class="cell-input edit rcv-sts" data-i="${i}" style="width:110px;" title="Status it goes back from">
            <option value="OK">Usable</option><option value="DM">Damaged</option><option value="QT">Quarantine</option>
            <option value="BL">Blocked</option><option value="IT">In transit</option></select> ` : ''}<input class="cell-input edit rcv-bin" data-i="${i}" style="width:90px;" value="${esc(l.bin ?? '')}">${l.trk ? `
          <input class="cell-input edit rcv-nums" data-i="${i}" style="width:150px; display:block; margin-top:3px;" placeholder="${l.trk === 'S' ? 'serials A1, A2…' : 'lot (L1 or L1:5; L2:5)'}"
                 title="${l.trk === 'S' ? 'One serial number per piece' : 'Lot number(s), with an expiry if any: L1@2027-01-31'}. Empty = ${rcvType === 'RS' ? 'the receipt number' : 'the oldest first'}">` : ''}</td>
    </tr>`).join('');
  updateReceiptSummary();
}

// How much a line can take: what is still open (receipt) or already received (return).
function rcvMax(l) { return rcvType === 'RS' ? l.qty_open : l.qty_rcv; }

function receiveAllOpen() {
  if (!rcvData) return;
  document.querySelectorAll('.rcv-qty').forEach(inp => inp.value = rcvMax(rcvData.lines[inp.dataset.i]));
  updateReceiptSummary();
}

// "= 2 BOX of 12" under the qty typed in stock units, so a wrong count of
// boxes shows before the receipt is posted.
function rcvPackText(l, q) {
  if (!l.puni || !l.pfac || !(q > 0)) return '';
  const n = q / l.pfac;
  const wholeBox = Math.abs(n - Math.round(n)) < 1e-9;
  return `= ${qtyFmt(n)} ${esc(l.puni)} of ${qtyFmt(l.pfac)} ${esc(l.uni ?? '')}` +
    (wholeBox ? '' : ` <span class="flag flag-late">not whole ${esc(l.puni)}</span>`);
}

function updateReceiptSummary() {
  let n = 0, qty = 0;
  document.querySelectorAll('.rcv-qty').forEach(inp => {
    const q = parseFloat(inp.value);
    if (q > 0) { n++; qty += q; }
    const hint = document.querySelector(`.rcv-pack[data-i="${inp.dataset.i}"]`);
    if (hint && rcvData) hint.innerHTML = rcvPackText(rcvData.lines[inp.dataset.i], q);
  });
  document.getElementById('rcv-summary').textContent =
    n ? `${n} line(s), ${qtyFmt(qty)} unit(s) to ${rcvType === 'RS' ? 'receive' : 'return'}` : '';
}

async function postReceipt() {
  if (!rcvData) { setMsg('rcv-msg', 'Load the open lines first.', 'err'); return; }
  const lines = [];
  let bad = null;
  document.querySelectorAll('.rcv-qty').forEach(inp => {
    const q = parseFloat(inp.value);
    if (!(q > 0)) return;
    const l = rcvData.lines[inp.dataset.i];
    if (q > rcvMax(l) + 1e-9) {
      bad = `${l.po_num ?? l.po}/${l.line} ${l.sku}: ${q} is more than the ${qtyFmt(rcvMax(l))} ` +
            (rcvType === 'RS' ? 'open' : 'received');
    }
    const bin = document.querySelector(`.rcv-bin[data-i="${inp.dataset.i}"]`).value.trim();
    const sts = document.querySelector(`.rcv-sts[data-i="${inp.dataset.i}"]`);
    const nums = document.querySelector(`.rcv-nums[data-i="${inp.dataset.i}"]`);
    lines.push({ orl: l.orl, qty: q, bin: bin || null, sts: sts ? sts.value : null, nums: nums && nums.value.trim() ? nums.value.trim() : null });
  });
  if (bad) { setMsg('rcv-msg', esc(bad), 'err'); return; }
  if (!lines.length) { setMsg('rcv-msg', 'Enter a quantity on at least one line.', 'err'); return; }
  const rateVal = document.getElementById('rcv-rate').value;
  try {
    const r = await api('/receipts', 'POST', {
      supplier: document.getElementById('rcv-sup').value.trim(),
      loc_id: parseInt(document.getElementById('rcv-loc').value, 10),
      type: rcvType,
      ddoc: document.getElementById('rcv-date').value || null,
      rate: rateVal === '' ? null : parseFloat(rateVal),
      note: document.getElementById('rcv-note').value.trim() || null,
      lines,
    });
    document.getElementById('rcv-note').value = '';
    await loadReceiptLines();
    setMsg('rcv-msg', `${esc(r.num ?? r.id)} posted — ${r.lines.length} line(s), ` +
      `stock value ${esc(r.cur ?? '')} ${num(r.total, 2)}. Stock and average cost updated.`, 'ok');
    loadReceiptList();
    showReceiptDetail(r);
  } catch (e) {
    setMsg('rcv-msg', esc(e.message), 'err');
  }
}

// The status is computed by the backend from the lines, never stored.
function rcvStatBadge(r) {
  const cls = { CANCELLED: 'flag-can', TO_INV: 'flag-price', PART_INV: 'flag-late', INVOICED: 'flag-cheap', EXPECTED: 'flag-moved' }[r.stat] || '';
  const name = r.type === 'RT' && r.stat === 'TO_INV' ? 'To credit' : r.stat_name;
  return `<span class="flag ${cls}">${esc(name)}</span>`;
}

async function loadReceiptList() {
  const type = document.getElementById('rcv-filter').value;
  let rows = [];
  try { rows = await api(`/receipts?limit=20${type ? '&type=' + enc(type) : ''}`); } catch (e) { rows = []; }
  const tbody = document.getElementById('rcv-list-tbody');
  tbody.innerHTML = rows.length ? rows.map(r => `
    <tr onclick="openReceipt(${r.id})">
      <td><b>${esc(r.num ?? r.id)}</b></td><td>${esc(r.ddoc)}</td>
      <td>${r.type === 'RS' ? 'Receipt' : 'Return'}</td>
      <td class="nowrap">${rcvStatBadge(r)}${r.ncancelled ? `<span class="flag flag-can">${r.ncancelled} line(s) cancelled</span>` : ''}${r.transit_left ? `<span class="flag flag-late" title="Invoiced in advance, not arrived yet">in transit ${qtyFmt(r.transit_left)}${r.deta ? ' · ETA ' + esc(r.deta) : ''}</span>` : ''}</td>
      <td>${esc(r.supplier)} — ${esc(r.supplier_name)}</td>
      <td>${esc(r.loc_full)} — ${esc(r.loc_name)}</td><td class="num">${r.nlines}</td>
      <td class="num">${esc(r.cur ?? '')} ${num(r.total, 2)}</td>
    </tr>`).join('') : '<tr><td colspan="8" class="empty-msg">Nothing yet.</td></tr>';
}

async function openReceipt(id) {
  try { showReceiptDetail(await api(`/receipts/${id}`)); } catch (e) { /* ignore */ }
}

let rcvCurrent = null;

const RCV_STS = { DM: 'damaged', QT: 'quarantine', BL: 'blocked', IT: 'in transit' };

function showReceiptDetail(r) {
  rcvCurrent = r;
  const cur = esc(r.cur ?? '');
  const isReturn = r.type === 'RT';
  const transit = !isReturn && r.transit_left > 0;
  document.getElementById('rcv-detail').innerHTML =
    `<b>${isReturn ? 'Return' : 'Receipt'} ${esc(r.num ?? r.id)}</b> · ${esc(r.ddoc)} · ${rcvStatBadge(r)} · ` +
    `${esc(r.supplier_name)} ${isReturn ? '←' : '→'} ${esc(r.loc_name)}${r.note ? ` · <i>${esc(r.note)}</i>` : ''}` +
    (transit ? ` · <span class="flag flag-late">in transit${r.deta ? ' — ETA ' + esc(r.deta) : ''}</span>` : '') +
    (r.arrivals && r.arrivals.length ? ` · arrived: ${r.arrivals.map(a => esc(a.num) + ' (' + esc(a.ddoc) + ')').join(', ')}` : '') +
    `<table class="stock-table" style="margin-top:6px;"><thead><tr><th>#</th><th>PO</th><th>SKU</th><th>Name</th>
     <th>Qty</th><th>Unit cost</th><th>Bin</th><th>Status</th><th>Invoice</th>` +
    (transit ? '<th>Still in transit</th><th>Arrived now</th><th>Into bin</th>' : '') + `<th></th></tr></thead><tbody>` +
    r.lines.map(l => `<tr class="${l.fcan ? 'cancelled' : ''}">
      <td>${l.line}</td><td>${esc(l.po_num ?? l.po ?? '')}${l.po_line ? '/' + l.po_line : ''}</td><td>${esc(l.sku)}</td><td>${esc(l.name)}</td>
      <td class="num">${qtyFmt(l.qty)}</td><td class="num">${cur} ${num(l.val, 4)}</td><td>${esc(l.bin ?? '')}</td>
      <td>${l.sts ? (l.sts === 'IT' && !l.transit_left ? 'arrived' : esc(RCV_STS[l.sts] ?? l.sts)) : ''}</td>
      <td>${esc(l.invoice ?? '')}${l.draft ? ` <span class="flag flag-moved" title="Invoice to receive">expected ${esc(l.draft)}</span>` : ''}${!l.fcan && (l.qty_inv || 0) + (l.qty_draft || 0) < l.qty - 1e-9
          ? ` <span class="flag flag-price">${isReturn ? 'to credit' : 'to invoice'}${l.qty_inv || l.qty_draft ? ' ' + qtyFmt(l.qty - (l.qty_inv || 0) - (l.qty_draft || 0)) : ''}</span>` : ''}</td>` +
      (transit ? `<td class="num">${l.transit_left ? qtyFmt(l.transit_left) : ''}</td>
        <td>${l.transit_left ? `<input class="cell-input edit num arr-qty" data-line="${l.line}" type="number" min="0" max="${l.transit_left}" step="any" style="width:80px;">` : ''}</td>
        <td>${l.transit_left ? `<input class="cell-input edit arr-bin" data-line="${l.line}" style="width:90px;">` : ''}</td>` : '') +
      `<td>${l.fcan
            ? '<span class="flag flag-can">cancelled</span>'
            : `<button class="act-btn small" title="Cancel this line: stock goes back, the PO line reopens"
                 onclick="if (armed(this)) cancelReceiptLine(${r.id}, ${l.line})">Cancel line</button>`}</td>
    </tr>`).join('') +
    '</tbody></table>' +
    ((r.drafts || []).length && can('INV', 1)
      ? `<div class="totals-row" style="justify-content:flex-start; gap:8px; align-items:center; margin-top:6px;">` +
        r.drafts.map(d => `<button class="act-btn primary" onclick="openExpected(${d.id})">Open invoice to receive ${esc(d.num)}</button>`).join(' ') +
        `<span class="hint" style="margin:0;">When their invoice arrives: open it, check it, type their number, post.</span></div>` : '') +
    (['TO_INV', 'PART_INV'].includes(r.stat) && can('INV', 2)
      ? `<div class="totals-row" style="justify-content:flex-start; gap:8px; align-items:center; margin-top:6px;">
          <button class="act-btn primary" onclick="invoiceReceipt(${r.id}, '${isReturn ? 'CN' : 'SI'}', '${esc(r.supplier)}')">
            ${isReturn ? 'Enter the credit note' : 'Enter the supplier invoice'}</button>
          <span class="hint" style="margin:0;">Opens Invoices with this ${isReturn ? 'return' : 'receipt'}'s lines ticked —
            type their invoice number and check the prices.</span></div>` : '') +
    (transit && can('RCV', 2) ? `<div class="totals-row" style="justify-content:flex-start; gap:8px; align-items:center;">
        <button class="act-btn" onclick="fillArrival()">Everything arrived</button>
        <input id="arr-date" type="date" class="small-input" value="${todayIso()}">
        <button class="act-btn primary" onclick="postArrival(${r.id})">Post arrival</button>
        <span class="hint" style="margin:0;">The goods go from In transit to usable stock, at the value they already carry.</span>
      </div>` : '');
}

function fillArrival() {
  document.querySelectorAll('.arr-qty').forEach(i => i.value = i.max);
}

async function postArrival(id) {
  const lines = [];
  document.querySelectorAll('.arr-qty').forEach(i => {
    const q = parseFloat(i.value);
    if (q > 0) lines.push({ line: Number(i.dataset.line), qty: q,
      bin: document.querySelector(`.arr-bin[data-line="${i.dataset.line}"]`).value.trim() || null });
  });
  if (!lines.length) { setMsg('rcv-msg', 'Type what arrived on at least one line.', 'err'); return; }
  try {
    const r = await api(`/receipts/${id}/arrive`, 'POST', { ddoc: document.getElementById('arr-date').value || null, lines });
    setMsg('rcv-msg', `Arrival ${esc(r.arrival)} posted — the goods are usable stock now.` +
      (r.transit_left ? ` ${qtyFmt(r.transit_left)} still in transit.` : ''), 'ok');
    showReceiptDetail(r);
    loadReceiptList();
  } catch (e) { setMsg('rcv-msg', esc(e.message), 'err'); }
}

async function cancelReceiptLine(id, line) {
  try {
    const r = await api(`/receipts/${id}/lines/${line}/cancel`, 'POST');
    setMsg('rcv-msg', `Line ${line} cancelled — stock and average cost put back, the PO line is open again.`, 'ok');
    showReceiptDetail(r);
    loadReceiptList();
    if (rcvData) loadReceiptLines();
  } catch (e) {
    setMsg('rcv-msg', esc(e.message), 'err');
  }
}

// Same as the transfer screen: the rate comes from the currency table, and
// stays editable because the rate on the day of the receipt is what counts.
async function prefillReceiptRate(src, dst) {
  const field = document.getElementById('rcv-rate');
  const r = await lookupRate(src, dst);
  if (r === null || r === undefined) return;
  if (!field.value || field.dataset.auto === '1') {
    field.value = r;
    field.dataset.auto = '1';
  }
}


// From a receipt "to invoice": straight to the Invoices screen, supplier set,
// the receipt's lines loaded and ticked (what is left of them).
async function invoiceReceipt(rcvId, type, supplier) {
  await goToInvoices();
  setInvoiceType(type);
  document.getElementById('inv-adv').checked = false;
  onAdvanceToggle(true);
  document.getElementById('inv-trd').value = supplier;
  await loadPendingLines();
  let n = 0;
  invPending.forEach((l, i) => {
    if (l.doc === rcvId) { const box = document.querySelector(`.inv-pick[data-i="${i}"]`); if (box) { box.checked = true; n++; } }
  });
  updateInvoiceTotals();
  document.getElementById('inv-ref').focus();
  setMsg('inv-msg', n ? `${n} line(s) of ${esc(rcvCurrent && rcvCurrent.num || '')} ticked — enter their invoice number, check qty and prices, post.`
                      : 'Nothing left to invoice on that receipt.', n ? 'ok' : 'err');
}


async function openExpected(id) {
  await goToInvoices();
  await openInvoice(id);
  document.getElementById('inv-detail').scrollIntoView({ behavior: 'smooth' });
}
