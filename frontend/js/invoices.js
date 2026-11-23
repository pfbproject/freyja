// Freyja — Invoices screen
// Supplier invoice (goods received), credit note (goods returned) and cost
// invoice (freight, customs...) whose amount is spread over receipt lines.

let invType = 'SI';
let invPending = [];     // SI / CN: receipt or return lines not yet invoiced
let invCand = [];        // CI: receipt lines the cost can be spread over
let invCostLines = [];   // CI: [{ctype, amt}]
let costTypes = [];      // cod dom inl.ctype
let invTol = { pct: 2, amt: 10 };
let invVatOk = false;      // the typed VAT differs from the calculation: confirmed by posting again
let invVatCalc = null, invVatTimer = null;   // three-way match tolerances (Parameters > General)

const INV_TYPE_HELP = {
  SI: 'Supplier invoice: what the supplier charges for goods already received. Tick the lines it covers — the quantity proposed is what is left to invoice; a part of it can be invoiced now and the rest later. Each line is checked against its receipt and PO (three-way match): a price off the PO or more than received blocks the invoice for payment until it is approved. Amounts are in the purchase order currency. Invoice before the goods (paid first, long transit)? Tick "Goods not here yet": the lines come from the open purchase orders, and the goods go In transit until their arrival is posted in Receipts.',
  CN: 'Credit note: what the supplier owes back for goods returned. Same idea, on the return lines.',
  CI: 'Cost invoice: freight, customs, insurance, fees — from anyone, with or without an order. Its amount is spread over the receipt lines it belongs to (by value by default, editable). Stock is not revalued; the gap between these real costs and the estimate is what refines the supplier coefficient.',
};

async function goToInvoices() {
  showScreen('screen-inv');
  await ensureSupplierList(true);
  if (!costTypes.length) {
    try { costTypes = await api('/codes/inl.ctype'); } catch (e) { costTypes = []; }
  }
  const locs = await (async () => { try { return await api('/locations'); } catch (e) { return []; } })();
  document.getElementById('inv-alloc-loc').innerHTML = '<option value="">Any location</option>' +
    locs.filter(l => l.fown).map(l => `<option value="${l.id}">${esc(l.full)} — ${esc(l.name)}</option>`).join('');
  if (!document.getElementById('inv-date').value) document.getElementById('inv-date').value = todayIso();
  setInvoiceType(invType);
  loadInvoiceList();
}

function setInvoiceType(t) {
  invType = t;
  document.querySelectorAll('.inv-type-btn').forEach(b => b.classList.toggle('primary', b.dataset.type === t));
  document.getElementById('inv-help').textContent = INV_TYPE_HELP[t];
  const cost = t === 'CI';
  document.getElementById('inv-goods-block').style.display = cost ? 'none' : 'block';
  document.getElementById('inv-cost-block').style.display = cost ? 'block' : 'none';
  document.getElementById('inv-trd-label').textContent = cost ? 'Invoiced by*' : 'Supplier*';
  document.getElementById('inv-adv-box').style.display = t === 'SI' ? 'flex' : 'none';
  if (t !== 'SI') document.getElementById('inv-adv').checked = false;
  onAdvanceToggle(true);
  document.getElementById('inv-save-btn').style.display = t === 'SI' && !invAdvance() ? '' : 'none';
  document.getElementById('inv-post-btn').textContent =
    { SI: 'Post supplier invoice', CN: 'Post credit note', CI: 'Post cost invoice' }[t];
  invPending = []; invCand = [];
  invCostLines = cost && !invCostLines.length ? [{ ctype: 'FR', amt: '' }] : invCostLines;
  renderPending(); renderCostLines(); renderCandidates();
  setMsg('inv-msg', '');
}

// ---------- SI / CN: lines waiting to be invoiced

function invAdvance() { return invType === 'SI' && document.getElementById('inv-adv').checked; }

function onAdvanceToggle(silent) {
  const adv = invAdvance();
  document.getElementById('inv-adv-fields').style.display = adv ? 'flex' : 'none';
  document.getElementById('inv-g-h1').textContent = adv ? 'Warehouse' : 'Receipt';
  document.getElementById('inv-g-h2').textContent = adv ? 'Expected' : 'Date';
  document.getElementById('inv-save-btn').style.display = invType === 'SI' && !adv ? '' : 'none';
  invPending = [];
  renderPending();
  if (!silent && document.getElementById('inv-trd').value.trim()) loadPendingLines();
}

async function loadPendingLines() {
  const supplier = document.getElementById('inv-trd').value.trim();
  if (!supplier) { setMsg('inv-msg', 'Enter the supplier code.', 'err'); return; }
  try {
    const d = invAdvance()
      ? await api(`/invoices/po-lines?supplier=${enc(supplier)}`)
      : await api(`/invoices/pending?supplier=${enc(supplier)}&type=${invType}`);
    invPending = invAdvance() ? d.lines.map(l => ({ ...l, qty: l.qty_open, doc_num: l.loc_name, ddoc: l.dexp })) : d.lines;
    if (invType === 'SI' && !invAdvance()) {
      // 5.3: subcontracting — the PO lines of subcontracted operations, invoiced without a receipt;
      // a price other than the PO's goes onto the manufacturing order
      let subs = [];
      try { subs = await api(`/invoices/subcontract-lines?supplier=${enc(supplier)}`); } catch (e) { subs = []; }
      invPending = invPending.concat(subs.map(l => ({ sub: true, orl: l.orl, doc_num: `${l.mo_num} op ${l.opr}`, line: '',
        ddoc: '', po_num: l.po_num, sku: 'subcontracting', name: l.txt, qty: l.left, price: l.price, cur: l.cur })));
    }
    if (d.tol) invTol = d.tol;
    const other = invPending.find(l => l.loc_cur && l.cur && l.loc_cur !== l.cur);
    document.getElementById('inv-adv-rate-label').textContent = other ? `Rate 1 ${other.cur} = ? ${other.loc_cur}` : 'Rate';
    setMsg('inv-msg', invPending.length ? '' :
      invAdvance() ? `No open purchase order line for ${esc(d.supplier_name)}.`
        : `Nothing waiting to be ${invType === 'SI' ? 'invoiced' : 'credited'} for ${esc(d.supplier_name)}.`,
      invPending.length ? '' : 'err');
  } catch (e) {
    invPending = [];
    setMsg('inv-msg', esc(e.message), 'err');
  }
  renderPending();
}

function renderPending() {
  const tbody = document.getElementById('inv-goods-tbody');
  if (!invPending.length) {
    tbody.innerHTML = `<tr><td colspan="10" class="empty-msg">Enter a supplier and load the lines waiting to be ${invType === 'SI' ? 'invoiced' : 'credited'}.</td></tr>`;
    updateInvoiceTotals();
    return;
  }
  tbody.innerHTML = invPending.map((l, i) => `
    <tr>
      <td><input type="checkbox" class="inv-pick" data-i="${i}" onchange="updateInvoiceTotals()"></td>
      <td>${invAdvance() || l.sub ? esc(l.doc_num) : esc(l.doc_num ?? l.doc) + '/' + l.line}</td>
      <td class="nowrap">${esc(l.ddoc)}</td>
      <td>${esc(l.po_num ?? l.po ?? '')}${invAdvance() ? '/' + l.line : ''}</td>
      <td>${esc(l.sku)}</td>
      <td>${esc(l.name)}</td>
      <td><input class="cell-input edit num inv-qty" data-i="${i}" type="number" min="0" step="any"
                 style="width:90px;" value="${l.qty}" oninput="updateInvoiceTotals()" title="In ${esc(l.uni ?? 'stock units')}">
          <div class="hint inv-pack" data-i="${i}" style="margin:0; white-space:nowrap;"></div>
          ${l.qty_inv ? `<div class="hint" style="margin:0; white-space:nowrap;">${qtyFmt(l.qty_inv)} of ${qtyFmt(l.qty_rcv)} already invoiced</div>` : ''}
          ${(l.drafts || []).length ? `<div class="hint" style="margin:0; white-space:nowrap;" title="Posting their invoice takes it off">expected on ${l.drafts.map(d => esc(d.num)).join(', ')}</div>` : ''}</td>
      <td><input class="cell-input edit num inv-price" data-i="${i}" type="number" min="0" step="any"
                 style="width:100px;" value="${l.price ?? ''}" oninput="updateInvoiceTotals()" title="Per ${esc(l.uni ?? 'stock unit')}">
          <div class="hint inv-ppack" data-i="${i}" style="margin:0; white-space:nowrap;"></div></td>
      <td class="num inv-amt" data-i="${i}">${esc(l.cur ?? '')} ${num(l.qty * (l.price ?? 0), 2)}</td>
      <td class="inv-chk" data-i="${i}"></td>
    </tr>`).join('');
  updateInvoiceTotals();
}

function pickedGoodsLines() {
  const out = [];
  document.querySelectorAll('.inv-pick:checked').forEach(box => {
    const i = box.dataset.i;
    const qty = parseFloat(document.querySelector(`.inv-qty[data-i="${i}"]`).value);
    const price = parseFloat(document.querySelector(`.inv-price[data-i="${i}"]`).value);
    out.push({ i: Number(i), mvl: invPending[i].mvl, orl: invPending[i].orl, qty, price: isNaN(price) ? 0 : price });
  });
  return out;
}

// ---------- CI: cost lines

function renderCostLines() {
  const tbody = document.getElementById('inv-cost-tbody');
  tbody.innerHTML = invCostLines.map((l, i) => `
    <tr>
      <td><select class="cell-input edit inv-ctype" data-i="${i}" onchange="onCostLineEdit(${i})">
        ${costTypes.map(c => `<option value="${c.code}" ${c.code === l.ctype ? 'selected' : ''}>${esc(c.name)}</option>`).join('')}
      </select></td>
      <td><input class="cell-input edit num inv-camt" data-i="${i}" type="number" min="0" step="0.01"
                 style="width:120px;" value="${l.amt}" oninput="onCostLineEdit(${i})"></td>
      <td>${invCostLines.length > 1 ? `<button class="act-btn small" onclick="removeCostLine(${i})">Remove</button>` : ''}</td>
    </tr>`).join('');
  updateInvoiceTotals();
}

function onCostLineEdit(i) {
  invCostLines[i] = {
    ctype: document.querySelector(`.inv-ctype[data-i="${i}"]`).value,
    amt: document.querySelector(`.inv-camt[data-i="${i}"]`).value,
  };
  updateInvoiceTotals();
}

function addCostLine() { invCostLines.push({ ctype: 'FR', amt: '' }); renderCostLines(); }
function removeCostLine(i) { invCostLines.splice(i, 1); renderCostLines(); }

// ---------- CI: what the cost is spread over

async function loadCandidates() {
  const params = new URLSearchParams();
  const sup = document.getElementById('inv-alloc-sup').value.trim();
  const loc = document.getElementById('inv-alloc-loc').value;
  const from = document.getElementById('inv-alloc-from').value;
  const to = document.getElementById('inv-alloc-to').value;
  if (sup) params.set('supplier', sup);
  if (loc) params.set('loc_id', loc);
  if (from) params.set('dfrom', from);
  if (to) params.set('dto', to);
  try { invCand = await api(`/invoices/allocation-candidates?${params}`); } catch (e) { invCand = []; }
  setMsg('inv-msg', invCand.length ? '' : 'No receipt line matches those filters.', invCand.length ? '' : 'err');
  renderCandidates();
}

function renderCandidates() {
  const tbody = document.getElementById('inv-alloc-tbody');
  if (!invCand.length) {
    tbody.innerHTML = '<tr><td colspan="9" class="empty-msg">Load the receipts this cost belongs to.</td></tr>';
    updateInvoiceTotals();
    return;
  }
  tbody.innerHTML = invCand.map((r, i) => `
    <tr>
      <td>${esc(r.doc_num ?? r.doc)}/${r.line}</td>
      <td class="nowrap">${esc(r.ddoc)}</td>
      <td>${esc(r.supplier)}</td>
      <td>${esc(r.sku)}</td>
      <td>${esc(r.name)}</td>
      <td class="num">${qtyFmt(r.qty)}</td>
      <td class="num">${esc(r.cur ?? '')} ${num(r.goods, 2)}</td>
      <td class="num">${r.allocated ? esc(r.cur ?? '') + num(r.allocated, 2) : ''}</td>
      <td><input class="cell-input edit num inv-alloc" data-i="${i}" type="number" min="0" step="0.01"
                 style="width:110px;" oninput="updateInvoiceTotals()"></td>
    </tr>`).join('');
  updateInvoiceTotals();
}

// Spread the invoice total over the loaded receipt lines, in proportion to their
// goods value, to the cent (the rounding difference goes on the biggest line).
function spreadProportionally() {
  const total = costTotal();
  if (!total) { setMsg('inv-msg', 'Enter the cost amounts first.', 'err'); return; }
  if (!invCand.length) { setMsg('inv-msg', 'Load the receipt lines first.', 'err'); return; }
  const weights = invCand.map(r => r.goods || 0);
  const sum = weights.reduce((a, b) => a + b, 0);
  const parts = weights.map(w => sum > 0 ? Math.round(total * w / sum * 100) / 100 : Math.round(total / weights.length * 100) / 100);
  const diff = Math.round((total - parts.reduce((a, b) => a + b, 0)) * 100) / 100;
  if (diff) {
    const big = weights.indexOf(Math.max(...weights));
    parts[big] = Math.round((parts[big] + diff) * 100) / 100;
  }
  document.querySelectorAll('.inv-alloc').forEach(inp => inp.value = parts[inp.dataset.i]);
  updateInvoiceTotals();
}

function costTotal() {
  return Math.round(invCostLines.reduce((a, l) => a + (parseFloat(l.amt) || 0), 0) * 100) / 100;
}

// ---------- totals: what the lines say vs what the invoice says

function updateInvoiceTotals() {
  const stated = parseFloat(document.getElementById('inv-amt').value);
  let total = 0, detail = '';
  if (invType === 'CI') {
    total = costTotal();
    const alloc = Array.from(document.querySelectorAll('.inv-alloc'))
      .reduce((a, i) => a + (parseFloat(i.value) || 0), 0);
    const left = Math.round((total - alloc) * 100) / 100;
    detail = `Costs ${num(total, 2)} · allocated ${num(alloc, 2)}` +
      (left ? ` · <b style="color:#b00020;">${num(left, 2)} still to allocate</b>` : ' · <b style="color:#1e6b1e;">fully allocated</b>');
  } else {
    const picked = pickedGoodsLines();
    // Bought by the box: say it in the supplier's words too — "4 BOX = 48 u", "195.00 / BOX".
    document.querySelectorAll('.inv-pack').forEach(el => {
      const l = invPending[el.dataset.i];
      const q = parseFloat(document.querySelector(`.inv-qty[data-i="${el.dataset.i}"]`).value);
      const p = parseFloat(document.querySelector(`.inv-price[data-i="${el.dataset.i}"]`).value);
      el.innerHTML = invPackQty(l, q);
      const pe = document.querySelector(`.inv-ppack[data-i="${el.dataset.i}"]`);
      if (pe) pe.textContent = l.puni && l.pfac && p >= 0 ? `= ${num(p * l.pfac, 2)} / ${l.puni}` : '';
    });
    picked.forEach(l => {
      total += l.qty * l.price;
      const cell = document.querySelector(`.inv-amt[data-i="${l.i}"]`);
      if (cell) cell.textContent = `${esc(invPending[l.i].cur ?? '')} ${num(l.qty * l.price, 2)}`;
    });
    total = Math.round(total * 100) / 100;
    detail = `${picked.length} line(s) · ${num(total, 2)}`;
    if (invType === 'SI') detail += matchPreview(picked);
  }
  if (!isNaN(stated)) {
    const gap = Math.round((stated - total) * 100) / 100;
    detail += gap
      ? ` · <b style="color:#b00020;">${num(Math.abs(gap), 2)} ${gap > 0 ? 'more' : 'less'} than the invoice</b>`
      : ' · <b style="color:#1e6b1e;">matches the invoice</b>';
  }
  detail += '<span id="inv-vat-calc"></span>';
  document.getElementById('inv-totals').innerHTML = detail;
  clearTimeout(invVatTimer);
  invVatTimer = setTimeout(invVatPreview, 300);
}

// ---------- VAT: what the supplier should charge, next to what they typed (5.1)

function invVatLines() {
  if (invType === 'CI') return invCostLines.filter(l => parseFloat(l.amt) > 0).map(l => ({ ctype: l.ctype, amt: parseFloat(l.amt) }));
  return pickedGoodsLines().map(l => invAdvance() || !l.mvl ? { orl: l.orl, qty: l.qty, price: l.price } : { mvl: l.mvl, qty: l.qty, price: l.price });
}

async function invVatPreview() {
  const el = document.getElementById('inv-vat-calc'), trd = document.getElementById('inv-trd').value.trim(), lines = invVatLines();
  if (!el) return;
  if (!trd || !lines.length) { el.innerHTML = ''; invVatCalc = null; return; }
  try { invVatCalc = await api('/invoices/vat-calc', 'POST', { type: invType, trd, lines }); }
  catch (e) { el.innerHTML = ''; return; }
  const typed = parseFloat(document.getElementById('inv-vat').value);
  const how = invVatCalc.lines.map(l => l.self ? `${l.rate}% reverse charge` : (l.none && l.rate ? `none — ${esc(invVatCalc.vreg)}` : `${l.rate}%`)).join(' + ');
  let txt = ` · VAT calculated <b>${num(invVatCalc.charged, 2)}</b> <span class="hint" style="margin:0;">(${esc(how || 'none')})</span>`;
  if (!isNaN(typed)) {
    const gap = Math.round((typed - invVatCalc.charged) * 100) / 100;
    txt += Math.abs(gap) > 0.05 ? ` · <b style="color:#b00020;">their VAT ${gap > 0 ? '+' : ''}${num(gap, 2)}</b>`
                                : ' · <b style="color:#1e6b1e;">VAT OK</b>';
  }
  el.innerHTML = txt;
}

// ---------- three-way match, live while typing (the server decides on posting)

function lineCheck(l, qty, price) {
  const out = { over: 0, pct: null, off: false, v: 0 };
  const rcv = l.qty_rcv ?? l.qty_open ?? l.qty;                 // in advance: the PO qty still open
  out.over = Math.round(((l.qty_inv || 0) + qty - rcv) * 1000) / 1000;
  if (l.price !== null && l.price !== undefined) {
    const fac = l.pfac || 1;
    const poPu = l.pprc ?? l.price * fac, invPu = price * fac;
    if (poPu) { out.pct = Math.round((invPu - poPu) / poPu * 10000) / 100; out.off = Math.abs(out.pct) > invTol.pct + 1e-9; }
    else out.off = invPu > 1e-9;
    out.v = Math.round((Math.round(qty * price * 100) / 100 - qty * l.price) * 100) / 100;
  }
  return out;
}

function matchPreview(picked) {
  document.querySelectorAll('.inv-chk').forEach(td => td.innerHTML = '');
  if (!picked.length) return '';
  let v = 0, bad = false;
  picked.forEach(p => {
    if (invPending[p.i].sub) {                       // 5.3: checked against the PO, the difference goes onto the MO
      const pl = invPending[p.i], td = document.querySelector(`.inv-chk[data-i="${p.i}"]`);
      const d = Math.round(((p.price || 0) - (pl.price || 0)) * (p.qty || 0) * 100) / 100;
      if (td) td.innerHTML = Math.abs(d) >= 0.005 ? `<span class="flag flag-price" title="Goes onto the manufacturing order">${d > 0 ? '+' : ''}${num(d, 2)} on the MO</span>`
        : '<span class="flag flag-cheap">OK</span>';
      return;
    }
    const c = lineCheck(invPending[p.i], p.qty || 0, p.price || 0);
    v += c.v;
    const flags = [];
    if (c.over > 1e-9) flags.push(`<span class="flag flag-over" title="More than received">+${qtyFmt(c.over)} over</span>`);
    if (c.pct !== null && Math.abs(c.pct) >= 0.005)
      flags.push(`<span class="flag ${c.off ? 'flag-over' : 'flag-price'}" title="Unit price vs PO">${c.pct > 0 ? '+' : ''}${c.pct}%</span>`);
    bad = bad || c.over > 1e-9 || c.off;
    const td = document.querySelector(`.inv-chk[data-i="${p.i}"]`);
    if (td) td.innerHTML = flags.join(' ') || '<span class="flag flag-cheap">OK</span>';
  });
  v = Math.round(v * 100) / 100;
  const over = Math.abs(v) > invTol.amt + 0.005;
  bad = bad || over;
  return ` · price variance <b>${v > 0 ? '+' : ''}${num(v, 2)}</b>` +
    (over ? ` (tolerance ${num(invTol.amt, 2)})` : '') +
    (bad ? ' · <b style="color:#b00020;">will be BLOCKED for payment</b>' : ' · <b style="color:#1e6b1e;">three-way match OK</b>');
}

// ---------- post

async function postInvoice(draft) {
  const body = {
    draft: !!draft,
    type: invType,
    trd: document.getElementById('inv-trd').value.trim(),
    ref: document.getElementById('inv-ref').value.trim(),
    ddoc: document.getElementById('inv-date').value || null,
    ddue: document.getElementById('inv-due').value || null,
    cur: document.getElementById('inv-cur').value.trim() || null,
    amt: document.getElementById('inv-amt').value === '' ? null : parseFloat(document.getElementById('inv-amt').value),
    rate: document.getElementById('inv-rate').value === '' ? null : parseFloat(document.getElementById('inv-rate').value),
    note: document.getElementById('inv-note').value.trim() || null,
    vat: document.getElementById('inv-vat').value === '' ? null : parseFloat(document.getElementById('inv-vat').value),
    vat_ok: invVatOk,
    lines: [],
    alloc: [],
  };
  if (!draft && body.vat === null) { setMsg('inv-msg', 'Enter the VAT shown on their invoice (0 if there is none).', 'err'); return; }
  if (invType === 'CI') {
    body.lines = invCostLines.filter(l => parseFloat(l.amt) > 0).map(l => ({ ctype: l.ctype, amt: parseFloat(l.amt) }));
    document.querySelectorAll('.inv-alloc').forEach(inp => {
      const amt = parseFloat(inp.value);
      if (amt > 0) body.alloc.push({ mvl: invCand[inp.dataset.i].mvl, amt });
    });
    if (!body.lines.length) { setMsg('inv-msg', 'Enter at least one cost amount.', 'err'); return; }
    if (!body.alloc.length) { setMsg('inv-msg', 'Spread the cost over the receipt lines it belongs to.', 'err'); return; }
  } else {
    if (invAdvance()) {
      body.advance = true;
      body.eta = document.getElementById('inv-eta').value || null;
      const r = document.getElementById('inv-adv-rate').value;
      body.rate = r === '' ? null : parseFloat(r);
      body.lines = pickedGoodsLines().map(l => ({ orl: l.orl, qty: l.qty, price: l.price }));
      if (!body.eta) { setMsg('inv-msg', 'Give the expected arrival date of the goods.', 'err'); return; }
    } else {
      body.lines = pickedGoodsLines().map(l => l.mvl ? { mvl: l.mvl, qty: l.qty, price: l.price }
                                                     : { orl: l.orl, qty: l.qty, price: l.price });
    }
    if (!body.lines.length) { setMsg('inv-msg', 'Tick the lines this document covers.', 'err'); return; }
  }
  try {
    const inv = await api('/invoices', 'POST', body);
    ['inv-ref', 'inv-amt', 'inv-vat', 'inv-note'].forEach(id => document.getElementById(id).value = '');
    invVatOk = false;
    // Refresh first, then the message: reloading the lines clears the message box.
    if (invType === 'CI') { invCostLines = [{ ctype: 'FR', amt: '' }]; renderCostLines(); await loadCandidates(); }
    else await loadPendingLines();
    await loadInvoiceList();
    showInvoiceDetail(inv);
    if (draft) {
      setMsg('inv-msg', `Invoice to receive ${esc(inv.num)} saved — ${inv.lines.length} line(s), ${esc(inv.cur ?? '')} ${num(inv.amt, 2)}. ` +
        `When their invoice arrives: open it, type their number, post.`, 'ok');
      return;
    }
    setMsg('inv-msg', `${esc(inv.type_name ?? inv.type)} ${esc(inv.ref)} recorded as ${esc(inv.num ?? inv.id)} — ` +
      `${inv.lines.length} line(s), ${esc(inv.cur ?? '')} ${num(inv.amt, 2)}.` +
      (body.advance ? ` The goods are <b>in transit</b> (${[...new Set(inv.lines.map(l => l.doc_num))].map(esc).join(', ')}) — post their arrival in Receipts when they land.` : ''), 'ok');
  } catch (e) {
    if (/differs from the calculated/.test(e.message)) {
      invVatOk = true;        // posting again keeps their VAT
      setMsg('inv-msg', esc(e.message) + ' <b>Click Post again to keep it.</b>', 'err');
      return;
    }
    setMsg('inv-msg', esc(e.message), 'err');
  }
}

// ---------- list and detail

async function loadInvoiceList() {
  const f = document.getElementById('inv-filter').value;
  const q = f.startsWith('MATCH:') ? `&type=SI&match=${f.slice(6)}&limit=200` : (f ? '&type=' + enc(f) : '');
  let rows = [];
  try { rows = await api(`/invoices?limit=25${q}`); } catch (e) { rows = []; }
  document.getElementById('inv-list-tbody').innerHTML = rows.length ? rows.map(i => `
    <tr onclick="openInvoice(${i.id})">
      <td><b>${esc(i.num ?? i.id)}</b></td><td>${esc(i.ref ?? '')}</td><td>${esc(i.type_name ?? i.type)}</td>
      <td class="nowrap">${esc(i.ddoc ?? '')}</td><td class="nowrap">${esc(i.ddue ?? '')}</td>
      <td>${esc(i.trd_code)} — ${esc(i.trd_name)}</td><td>${esc(i.own_name ?? '')}</td>
      <td class="num">${i.nlines}</td><td class="num">${esc(i.cur ?? '')} ${num(i.amt, 2)}</td>
      <td>${matchFlag(i.mst)}</td>
      <td>${paidCell(i, todayIso())}</td>
    </tr>`).join('') : '<tr><td colspan="11" class="empty-msg">No invoice recorded yet.</td></tr>';
}

function matchFlag(mst) {
  if (mst === 'M') return '<span class="flag flag-cheap">Matched</span>';
  if (mst === 'B') return '<span class="flag flag-over">Blocked</span>';
  if (mst === 'A') return '<span class="flag flag-hold">Approved</span>';
  if (mst === 'W') return '<span class="flag flag-late" title="Invoice to receive — waiting for the supplier\'s invoice">To receive</span>';
  return '';
}

async function openInvoice(id) {
  try { showInvoiceDetail(await api(`/invoices/${id}`)); } catch (e) { /* ignore */ }
}

function showInvoiceDetail(inv) {
  if (inv.mst === 'W') { showExpectedDetail(inv); return; }
  const cur = esc(inv.cur ?? '');
  const isCost = inv.type === 'CI';
  const byLine = {};
  (inv.alloc || []).forEach(a => (byLine[a.line] = byLine[a.line] || []).push(a));
  document.getElementById('inv-detail').innerHTML =
    `<b>${esc(inv.type_name ?? inv.type)} ${esc(inv.ref ?? '')}</b> · ${esc(inv.num ?? inv.id)} · ${esc(inv.ddoc ?? '')}` +
    `${inv.ddue ? ' · due ' + esc(inv.ddue) : ''} · ${esc(inv.trd_code)} — ${esc(inv.trd_name)}` +
    `${inv.own_name ? ' → ' + esc(inv.own_name) : ''} · <b>${cur} ${num(inv.amt, 2)}</b>` +
    (inv.vat !== null && inv.vat !== undefined ? ` + VAT ${num(inv.vat, 2)} = <b>${cur} ${num(inv.amt + inv.vat, 2)}</b>` +
      (inv.vatc !== null && Math.abs(inv.vat - inv.vatc) > 0.005 ? ` <span class="flag flag-price" title="VAT calculated ${num(inv.vatc, 2)} — kept as on their invoice">VAT ≠ ${num(inv.vatc, 2)}</span>` : '') : '') +
    `${inv.rate ? ` · rate ${inv.rate}` : ''}${inv.note ? ` · <i>${esc(inv.note)}</i>` : ''}
     <table class="stock-table" style="margin-top:6px;"><thead><tr><th>#</th>` +
    (isCost ? '<th>Cost type</th><th>Amount</th><th>Spread over</th>'
            : '<th>Receipt</th><th>PO</th><th>SKU</th><th>Name</th><th>Qty</th><th>Price</th><th>Amount</th>' +
              (inv.match ? '<th>Match</th>' : '')) +
    '</tr></thead><tbody>' +
    inv.lines.map(l => isCost
      ? `<tr><td>${l.line}</td><td>${esc(l.ctype_name ?? l.ctype ?? '')}</td><td class="num">${cur} ${num(l.amt, 2)}</td>
         <td style="font-size:12px;">${(byLine[l.line] || []).map(a =>
            `${esc(a.doc_num ?? a.doc)}/${a.doc_line} ${esc(a.sku)} <b>${esc(a.cur ?? '')} ${num(a.amt, 2)}</b>`).join(' · ')}</td></tr>`
      : `<tr><td>${l.line}</td><td>${esc(l.doc_num ?? l.doc ?? '')}/${l.doc_line ?? ''}</td><td>${esc(l.po_num ?? l.po ?? '')}</td>
         <td>${esc(l.sku ?? '')}</td><td>${esc(l.name ?? '')}</td>
         <td class="num">${qtyFmt(l.qty)} ${esc(l.uni ?? '')}${l.puni ? `<div class="hint" style="margin:0;">${invPackQty(l, l.qty)}</div>` : ''}</td>
         <td class="num">${cur} ${num(l.price, 4)}${l.puni ? `<div class="hint" style="margin:0;">= ${num(l.price * l.pfac, 2)} / ${esc(l.puni)}</div>` : ''}</td>
         <td class="num">${cur} ${num(l.amt, 2)}</td>${inv.match ? `<td>${detailCheck(l.match)}</td>` : ''}</tr>`).join('') +
    '</tbody></table>' + matchBanner(inv) +
    `<div class="totals-row" style="justify-content:flex-start; gap:8px; align-items:center; margin-top:8px;">` +
    (inv.mst === 'B' && !inv.fpay ? '<span class="hint" style="margin:0;">Blocked by the three-way match — it can be ticked paid once approved.</span>'
    : inv.fpay
      ? `<span class="flag" style="background:#d7ecd9; color:#1e5b23;">Paid ${esc(inv.dpay ?? '')}${inv.pref ? ' · ' + esc(inv.pref) : ''}</span>` +
        (can('INV', 2) ? ` <button class="act-btn small" onclick="setSupplierPaid(${inv.id}, false)">Undo</button>` : '')
      : (can('INV', 2) ? `<input id="sinv-pref" class="small-input" placeholder="payment ref (optional)" style="width:180px;">
           <input id="sinv-dpay" type="date" class="small-input" value="${todayIso()}">
           <button class="act-btn primary" onclick="setSupplierPaid(${inv.id}, true)">Tick as paid</button>` : '')) +
    `</div>` +
    `<div style="margin-top:8px;"><button class="act-btn" title="Remove this invoice: its lines go back to 'to invoice' and its cost split is released"
        onclick="if (armed(this)) deleteInvoice(${inv.id})">Delete invoice</button></div>`;
}

function detailCheck(m) {
  if (!m) return '';
  const f = [];
  if (m.qty_over) f.push(`<span class="flag flag-over" title="Received ${qtyFmt(m.rcv)}, invoiced before ${qtyFmt(m.before)}">+${qtyFmt(m.qty_over)} over received</span>`);
  if (m.pct !== null && Math.abs(m.pct) >= 0.005)
    f.push(`<span class="flag ${m.price_off ? 'flag-over' : 'flag-price'}" title="PO price ${num(m.po_price, 4)}">${m.pct > 0 ? '+' : ''}${m.pct}% vs PO</span>`);
  return f.join(' ') || '<span class="flag flag-cheap">OK</span>';
}

function matchBanner(inv) {
  const m = inv.match;
  if (!m) return inv.type === 'SI' ? '<div class="hint">Recorded before the three-way match existed.</div>' : '';
  let h = `<div style="margin-top:8px;">Three-way match: ${matchFlag(inv.mst)} · price variance vs PO <b>${esc(inv.cur ?? '')} ${num(inv.mvar ?? 0, 2)}</b>` +
    ` <span class="hint" style="margin:0;">(tolerances ${m.tol.pct}% · ${num(m.tol.amt, 2)})</span>`;
  if (inv.mst === 'B') h += `<div class="hint" style="margin:0; color:#b00020;">${m.reasons.map(esc).join(' · ')}</div>`;
  if (inv.mst === 'A') h += `<div class="hint" style="margin:0;">Approved by ${esc(inv.musr_code ?? '')} ${esc(utcLocal(inv.mdat))}: <i>${esc(inv.mrsn ?? '')}</i></div>`;
  h += '</div>';
  if (inv.mst === 'B' && can('INV', 3))
    h += `<div class="totals-row" style="justify-content:flex-start; gap:8px; align-items:center; margin-top:6px;">
      <input id="inv-apr-rsn" class="small-input" placeholder="why it is accepted as it is (required)" style="width:320px;">
      <button class="act-btn primary" onclick="approveInvoice(${inv.id})">Approve</button>
      <span class="hint" style="margin:0;">or delete it and enter the supplier's corrected invoice</span></div>`;
  return h;
}

async function approveInvoice(id) {
  try {
    const inv = await api(`/invoices/${id}/approve`, 'POST', { reason: document.getElementById('inv-apr-rsn').value });
    await loadInvoiceList();
    showInvoiceDetail(inv);
    setMsg('inv-msg', `${esc(inv.num)} approved — it can be paid, and its price is in the stock value.`, 'ok');
  } catch (e) { setMsg('inv-msg', esc(e.message), 'err'); }
}

async function setSupplierPaid(id, paid) {
  const body = { paid };
  if (paid) {
    body.pref = (document.getElementById('sinv-pref') || {}).value || null;
    body.dpay = (document.getElementById('sinv-dpay') || {}).value || null;
  }
  try {
    await api(`/invoices/${id}/paid`, 'POST', body);
    await loadInvoiceList();
    await openInvoice(id);
  } catch (e) { setMsg('inv-msg', esc(e.message), 'err'); }
}

async function deleteInvoice(id) {
  try {
    const r = await api(`/invoices/${id}`, 'DELETE');
    document.getElementById('inv-detail').innerHTML = '';
    await loadInvoiceList();
    if (invType === 'CI') await loadCandidates(); else if (invPending.length) await loadPendingLines();
    setMsg('inv-msg', `Invoice ${esc(r.ref ?? id)} deleted — its lines are waiting to be invoiced again.`, 'ok');
  } catch (e) {
    setMsg('inv-msg', esc(e.message), 'err');
  }
}

// ---------- suggested coefficient (Parameters screen)

async function loadCoefficient(code) {
  const box = document.getElementById('param-coef-hint');
  box.innerHTML = '';
  if (!code) return;
  let d;
  try { d = await api(`/suppliers/${enc(code)}/coefficient`); } catch (e) { return; }
  if (!d.suggested) {
    box.innerHTML = `<span class="hint">No cost invoice allocated to this supplier's receipts since ${esc(d.dfrom ?? 'the start')}.</span>`;
    return;
  }
  const same = d.current && Math.abs(d.current - d.suggested) < 0.005;
  box.innerHTML = `<span class="hint">From ${d.receipts_with_costs} receipt(s) with real costs since ${esc(d.dfrom ?? 'the start')}` +
    `${d.months ? ' (last ' + d.months + ' months)' : ''}: goods ${num(d.goods, 2)}, ` +
    `costs ${num(d.costs, 2)} ${esc(d.base_cur ?? '')} → <b>${d.suggested}</b>${same ? ' (matches the current one)' : ''}</span>` +
    (same ? '' : ` <button class="act-btn small" onclick="applyCoefficient(${d.suggested})">Use ${d.suggested}</button>`);
}

async function applyCoefficient(v) {
  const ok = await patchThirdParty({ coef: v });
  if (ok) renderTrdMore(paramCompany);
  if (ok) {
    document.getElementById('param-status').textContent = `Coefficient set to ${v} — it applies to the next receipts.`;
    loadCoefficient(paramCompany.code);
  }
}

// "4 BOX = 48 u" for a line bought by the box (flags a part box).
function invPackQty(l, q) {
  if (!l || !l.puni || !l.pfac || !(q > 0)) return '';
  const n = q / l.pfac;
  const whole = Math.abs(n - Math.round(n)) < 1e-9;
  return `${qtyFmt(n)} ${esc(l.puni)} = ${qtyFmt(q)} ${esc(l.uni ?? '')}` +
    (whole ? '' : ` <span class="flag flag-late">not whole ${esc(l.puni)}</span>`);
}


// ---------- invoice to receive (EI): correct it, print it, post it when theirs arrives

function showExpectedDetail(inv) {
  const cur = esc(inv.cur ?? '');
  const edit = can('INV', 2);
  const cell = (l, f, v, w) => edit
    ? `<input class="cell-input edit num" type="number" min="0" step="any" style="width:${w}px;" value="${v ?? ''}"
         onchange="patchExpected(${inv.id}, ${l.line}, '${f}', this.value)">` : num(v, f === 'price' ? 4 : 3);
  document.getElementById('inv-detail').innerHTML =
    `<b>Invoice to receive ${esc(inv.num)}</b> · ${esc(inv.ddoc ?? '')} · ${esc(inv.trd_code)} — ${esc(inv.trd_name)}` +
    `${inv.own_name ? ' → ' + esc(inv.own_name) : ''} · expected <b>${cur} ${num(inv.amt, 2)}</b> ${matchFlag('W')}` +
    `${inv.note ? ` · <i>${esc(inv.note)}</i>` : ''}
    <div class="hint" style="margin:2px 0 0;">What the supplier should bill, at PO prices. Correct it if they told you
      otherwise; it changes nothing in stock and cannot be paid. The three-way match is still against the PO when it is posted.</div>
    <table class="stock-table" style="margin-top:6px;"><thead><tr><th>#</th><th>Receipt</th><th>PO</th><th>SKU</th><th>Name</th>
      <th>Qty</th><th>Price</th><th>Amount</th><th>vs PO</th><th></th></tr></thead><tbody>` +
    inv.lines.map(l => `<tr><td>${l.line}</td><td>${esc(l.doc_num ?? '')}/${l.doc_line ?? ''}</td><td>${esc(l.po_num ?? '')}</td>
      <td>${esc(l.sku ?? '')}</td><td>${esc(l.name ?? '')}</td>
      <td class="num">${cell(l, 'qty', l.qty, 80)} ${esc(l.uni ?? '')}</td><td class="num">${cell(l, 'price', l.price, 100)}</td>
      <td class="num">${cur} ${num(l.amt, 2)}</td><td>${detailCheck(l.match)}</td>
      <td>${edit ? `<button class="act-btn small" title="Back to invoice" onclick="if (armed(this)) removeExpectedLine(${inv.id}, ${l.line})">Remove</button>` : ''}</td></tr>`).join('') +
    `</tbody></table>` +
    (edit ? `<div class="totals-row" style="justify-content:flex-start; gap:8px; align-items:center; margin-top:10px; flex-wrap:wrap;">
        <b>Their invoice arrived:</b>
        <input id="ei-ref" class="small-input" placeholder="their invoice no*" style="width:160px;">
        <input id="ei-ddoc" type="date" class="small-input" value="${todayIso()}" title="Invoice date">
        <input id="ei-ddue" type="date" class="small-input" title="Due date">
        <input id="ei-amt" type="number" step="any" class="small-input" placeholder="their total excl. VAT" style="width:150px;"
          oninput="eiGap(${inv.amt})">
        <input id="ei-vat" type="number" step="any" min="0" class="small-input" placeholder="their VAT*" style="width:110px;"
          oninput="eiVatOk = false">
        <span id="ei-gap" class="hint" style="margin:0;"></span>
        <button class="act-btn primary" onclick="postExpected(${inv.id})">Post as their invoice</button></div>` : '') +
    `<div class="totals-row" style="justify-content:flex-start; gap:8px; margin-top:8px;">
      <button class="act-btn" onclick="printDoc('/print/expected/${inv.id}')">Print / PDF</button>
      ${can('INV', 3) ? `<button class="act-btn" title="The receipt lines go back to invoice" onclick="if (armed(this)) deleteInvoice(${inv.id})">Delete</button>` : ''}
    </div>`;
}

function eiGap(expected) {
  const v = parseFloat(document.getElementById('ei-amt').value), el = document.getElementById('ei-gap');
  if (isNaN(v)) { el.innerHTML = ''; return; }
  const gap = Math.round((v - expected) * 100) / 100;
  el.innerHTML = gap ? `<b style="color:#b00020;">${num(Math.abs(gap), 2)} ${gap > 0 ? 'more' : 'less'} than expected — correct the lines to what they billed</b>`
                     : '<b style="color:#1e6b1e;">same as expected</b>';
}

async function patchExpected(id, line, field, value) {
  const body = {}; body[field] = value === '' ? null : parseFloat(value);
  try { showExpectedDetail(await api(`/invoices/${id}/lines/${line}`, 'PATCH', body)); loadInvoiceList(); setMsg('inv-msg', ''); }
  catch (e) { setMsg('inv-msg', esc(e.message), 'err'); openInvoice(id); }
}

async function removeExpectedLine(id, line) {
  try {
    const r = await api(`/invoices/${id}/lines/${line}`, 'DELETE');
    if (r.deleted) { document.getElementById('inv-detail').innerHTML = ''; setMsg('inv-msg', `${esc(r.num)} had no line left — removed.`, 'ok'); }
    else showExpectedDetail(r);
    loadInvoiceList();
  } catch (e) { setMsg('inv-msg', esc(e.message), 'err'); }
}

let eiVatOk = false;
async function postExpected(id) {
  const v = k => document.getElementById(k).value;
  if (v('ei-vat') === '') { setMsg('inv-msg', 'Enter the VAT shown on their invoice (0 if there is none).', 'err'); return; }
  try {
    const inv = await api(`/invoices/${id}/post`, 'POST', { ref: v('ei-ref'), ddoc: v('ei-ddoc') || null,
      ddue: v('ei-ddue') || null, amt: v('ei-amt') === '' ? null : parseFloat(v('ei-amt')),
      vat: parseFloat(v('ei-vat')), vat_ok: eiVatOk });
    eiVatOk = false;
    await loadInvoiceList();
    showInvoiceDetail(inv);
    setMsg('inv-msg', `Posted as ${esc(inv.num)} (their ${esc(inv.ref)}) — three-way match: ${esc(inv.match ? inv.match.name : '')}.`,
      inv.mst === 'B' ? 'err' : 'ok');
  } catch (e) {
    if (/differs from the calculated/.test(e.message)) {
      eiVatOk = true;
      setMsg('inv-msg', esc(e.message) + ' <b>Click Post again to keep it.</b>', 'err');
      return;
    }
    setMsg('inv-msg', esc(e.message), 'err');
  }
}
