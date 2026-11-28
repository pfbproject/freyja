// Freyja — the sell side: quotations, sales orders, deliveries.

let salesList = [];
let currentSale = null;
let customerList = [];
let delData = { lines: [] };
let delLoadedKey = null;      // customer + warehouse the grid was last built for

async function ensureCustomerList(force = false) {
  if (customerList.length && !force) return;
  try { customerList = await api('/third-parties?role=C'); } catch (e) { customerList = []; }
  document.getElementById('customer-list').innerHTML =
    customerList.map(c => `<option value="${esc(c.code)}">${esc(c.name)}</option>`).join('');
}

let salStatLabels = {};
async function ensureSalStatLabels(type) {
  if (salStatLabels[type]) return;
  try {
    const codes = await api(`/codes/orh.stat.${type}`);
    salStatLabels[type] = Object.fromEntries(codes.map(c => [c.code, c.name]));
  } catch (e) { salStatLabels[type] = {}; }
}

function salStat(type, stat) {
  const label = (salStatLabels[type] || {})[stat] ?? stat;
  return `<span class="stat-${stat}" style="font-weight:600;">${esc(label)}</span>`;
}

// ═════════════════════════════ Opening the screen ═════════════════════════════

async function goToSales(type) {
  showScreen('screen-sal', type || document.getElementById('sal-type').value);
  await ensureCustomerList();
  await ensureLocList();
  if (type) document.getElementById('sal-type').value = type;
  document.getElementById('sal-new-type').value = document.getElementById('sal-type').value;
  document.getElementById('sal-new-loc').innerHTML = LOC_LIST.filter(l => l.fown && ['WH', 'PL'].includes(l.type))
    .map(l => `<option value="${l.id}">${esc(l.full)} — ${esc(l.name)}</option>`).join('');
  setHomeLoc('sal-new-loc');
  showSaleList();
  await loadSalesList();
}

function goToQuotes() { return goToSales('QO'); }
function goToSalesOrders() { return goToSales('SO'); }

function showSaleList() {
  document.getElementById('sal-list-view').style.display = '';
  document.getElementById('sal-detail-view').style.display = 'none';
  currentSale = null;
}

async function loadSalesList() {
  const type = document.getElementById('sal-type').value;
  await ensureSalStatLabels(type);
  document.getElementById('sal-badge').innerHTML = type === 'QO' ? 'Quotations' : 'Sales orders';
  // Status filter follows the document type: a quote is never "partial".
  const sel = document.getElementById('sal-filter-stat');
  const keep = sel.value;
  sel.innerHTML = '<option value="">All</option>' +
    Object.entries(salStatLabels[type] || {}).map(([c, n]) => `<option value="${c}">${esc(n)}</option>`).join('');
  if (keep && sel.querySelector(`option[value="${keep}"]`)) sel.value = keep;

  const q = new URLSearchParams({ type });
  if (sel.value) q.set('stat', sel.value);
  const cus = document.getElementById('sal-filter-cus').value.trim();
  if (cus) q.set('customer', cus.toUpperCase());
  try { salesList = await api(`/sales?${q}`); } catch (e) { salesList = []; setMsg('sal-list-msg', esc(e.message), 'err'); }

  document.getElementById('sal-list-tbody').innerHTML = salesList.length ? salesList.map(o => `
    <tr onclick="openSale(${o.id})">
      <td><b>${esc(o.num ?? o.id)}</b></td>
      <td>${esc(o.trd_code ?? '')} — ${esc(o.trd_name ?? '')}</td>
      <td>${esc(o.cref ?? '')}</td>
      <td>${salStat(o.type, o.stat)}</td>
      <td>${esc(o.dcrea ?? '')}</td>
      <td>${esc(o.dval ?? '')}</td>
      <td class="num">${o.nlines}</td>
      <td class="num">${money(o.total, o.cur)}</td>
      <td>${esc(o.src_num ?? '')}</td>
    </tr>`).join('') : `<tr><td colspan="9" class="empty-msg">Nothing here yet.</td></tr>`;
}

async function createSale() {
  const type = document.getElementById('sal-new-type').value;
  const customer = document.getElementById('sal-new-cus').value.trim().toUpperCase();
  const loc_id = Number(document.getElementById('sal-new-loc').value);
  if (!customer) { setMsg('sal-list-msg', 'Type a customer code.', 'err'); return; }
  if (!loc_id) { setMsg('sal-list-msg', 'Pick the warehouse it ships from.', 'err'); return; }
  try {
    const made = await api('/sales', 'POST', {
      type, customer, loc_id,
      cref: document.getElementById('sal-new-ref').value.trim() || null,
    });
    document.getElementById('sal-new-cus').value = '';
    document.getElementById('sal-new-ref').value = '';
    document.getElementById('sal-type').value = type;
    await openSale(made.id);
  } catch (e) { setMsg('sal-list-msg', esc(e.message), 'err'); }
}

// ═════════════════════════════ One document ═════════════════════════════

async function openSale(id) {
  await ensureSaleCodes();
  try { currentSale = await api(`/sales/${id}`); }
  catch (e) { setMsg('sal-list-msg', esc(e.message), 'err'); return; }
  await ensureSalStatLabels(currentSale.type);
  document.getElementById('sal-list-view').style.display = 'none';
  document.getElementById('sal-detail-view').style.display = '';
  renderSale();
}

let feeTypes = [];
let vatRegimes = {};
async function ensureSaleCodes() {
  if (!feeTypes.length) { try { feeTypes = await api('/codes/orl.fee'); } catch (e) { feeTypes = []; } }
  if (!Object.keys(vatRegimes).length) {
    try { vatRegimes = Object.fromEntries((await api('/codes/trd.vreg')).map(c => [c.code, c.name])); } catch (e) { vatRegimes = {}; }
  }
  document.getElementById('sl-fee').innerHTML = feeTypes.map(f =>
    `<option value="${esc(f.code)}">${esc(f.code)} — ${esc(f.name)}</option>`).join('');
}

const LTYP_LABEL = { P: 'Part', F: 'Fee', D: 'Discount', T: 'Text' };

function saleEditable() {
  const o = currentSale;
  return !!o && can('SAL', 2) &&
    ((o.type === 'QO' && ['DRAFT', 'SENT'].includes(o.stat)) || (o.type === 'SO' && o.stat === 'DRAFT'));
}

function renderSale() {
  const o = currentSale;
  if (!renderSale.prjLoaded) { renderSale.prjLoaded = true; loadOpenProjects().then(() => currentSale && renderSale()); }
  const prjOn = can('SAL', 2) && !['CANCELLED', 'REJECTED', 'EXPIRED'].includes(o.stat);
  const isQuote = o.type === 'QO';
  // The badge follows what is open, not what the list was filtered on.
  document.getElementById('sal-badge').innerHTML = isQuote ? 'Quotation' : 'Sales order';
  document.getElementById('sal-head').innerHTML =
    `<b style="font-size:20px;">${esc(o.num ?? o.id)}</b> &nbsp; ${salStat(o.type, o.stat)}<br>` +
    `${esc(o.trd_code ?? '')} — ${esc(o.trd_name ?? '')}` +
    (o.cref ? ` &nbsp;·&nbsp; their ref <b>${esc(o.cref)}</b>` : '') + '<br>' +
    `<span class="hint" style="margin:0;">Created ${esc(o.dcrea ?? '')}` +
    (o.dval ? ` · valid to ${esc(o.dval)}` : '') +
    (o.src_num ? ` · from quotation ${esc(o.src_num)}` : '') +
    (o.loc_full ? ` · ships from ${esc(o.loc_full)}` : '') +
    ` · VAT ${esc(o.vreg_name ?? o.vreg ?? '')}` + (o.trd_vatn ? ` (${esc(o.trd_vatn)})` : '') +
    (o.cre_code ? ` · by ${esc(o.cre_code)}` : '') + '</span>' +
    `<div style="margin-top:4px;"><b>Department</b>${depHeadSelect('orh', o.id, o.dep_code, o.own, prjOn, 'reloadSale')}</div>` +
    (o.credit && (o.credit.cst !== 'G' || o.credit.overdue)
      ? `<div class="credit-banner ${esc(o.credit.cst)}">${creditLine(o.credit, o.cur)}` +
        (o.credit.cst === 'R' ? ' — orders cannot be confirmed or delivered.' : '') + '</div>' : '');

  const acts = [];
  const editable = saleEditable();
  if (can('SAL', 2)) {
    if (o.stat === 'DRAFT') acts.push(isQuote
      ? `<button class="act-btn primary" onclick="saleAction('send')">Send to customer</button>`
      : `<button class="act-btn primary" onclick="saleAction('confirm')">Confirm order</button>`);
    if (isQuote && ['DRAFT', 'SENT'].includes(o.stat)) {
      acts.push(`<button class="act-btn primary" onclick="saleAction('accept')">Accepted → create order</button>`);
      acts.push(`<button class="act-btn" onclick="saleLostAsk('reject')">Rejected</button>`);
      acts.push(`<button class="act-btn" title="No answer from the customer" onclick="saleLostAsk('expire')">Expired</button>`);
    }
    if (!isQuote && o.stat === 'CONFIRMED')
      acts.push(`<button class="act-btn" title="The customer changes the order: unlock it (only while nothing is picked, delivered or invoiced)"
        onclick="if (armed(this)) saleAction('unconfirm')">Back to draft</button>`);
    if (['DRAFT', 'SENT', 'CONFIRMED'].includes(o.stat))
      acts.push(`<button class="act-btn" onclick="if (armed(this)) saleAction('cancel')">Cancel</button>`);
    if (['CANCELLED', 'REJECTED', 'EXPIRED'].includes(o.stat))
      acts.push(`<button class="act-btn" onclick="saleAction('reopen')">Reopen</button>`);
  }
  if (saleToPickLocs().length && can('DEL', 2))
    acts.push(`<button class="act-btn primary" title="Makes the picking list (bins held for it), prints it — the lines go to Picking"
      onclick="printSalePicking(this)">Print picking list</button>`);
  acts.push(`<button class="act-btn" onclick="printDoc('/print/sale/${o.id}')">Print / PDF</button>`);
  acts.push(`<button class="act-btn" onclick="showSaleList(); loadSalesList();">← Back to list</button>`);
  document.getElementById('sal-actions').innerHTML = acts.join(' ');

  const live = o.type === 'SO' && ['CONFIRMED', 'PARTIAL', 'CLOSED'].includes(o.stat) && can('SAL', 2);
  const cell = (l, f, val, step) => (editable || (live && l.ltyp === 'P' && !l.qty_del && !l.qty_cx && !l.qty_inv && !l.fshrt))
    ? `<input type="number" class="cell-input" style="width:${f === 'qty' ? 70 : 90}px; text-align:right;" step="${step}"
         value="${val ?? ''}" onchange="patchSaleLine(${l.line}, '${f}', this.value)">`
    : (val === null || val === undefined ? '' : num(val));
  const kitOf = id => o.lines.find(k => k.id === id);
  document.getElementById('sal-lines-tbody').innerHTML = o.lines.length ? o.lines.map(l => {
    if (l.ltyp === 'K') return kitRow(l, editable);
    const P = l.ltyp === 'P', F = l.ltyp === 'F', D = l.ltyp === 'D';
    const kit = l.kit ? kitOf(l.kit) : null;
    // A line in a kit's flat rate: its price comes from the kit's price.
    const fixedPrice = !!kit && (l.kx === 'I' || (!l.kx && kit.kit_mode === 'FLAT'));
    let what;
    if (P) what = `<b>${esc(l.sku)}</b> ${esc(l.part_name ?? '')}`;
    else if (F) what = `${esc(l.fee ?? '')} — ${esc(l.txt ?? l.fee_name ?? '')}`;
    else what = `<i>${esc(l.txt ?? '')}</i>`;
    if (!kit && (P || F)) what += prjLineSelect(l.prj_num, o.trd_code, `setSaleLinePrj(${l.line}, this.value)`, prjOn);
    if (P || F) what += depLineSelect('orl', l.id, l.dep_code, o.own, prjOn && depsFor(o.own).length > 1, 'reloadSale');
    else if (kit && l.prj_num) what += ` <span class="flag flag-cheap" title="Project (follows its kit)">${esc(l.prj_num)}</span>`;
    if (kit) what = `<span class="kit-child">&#8627; ${what}</span>` + (l.kx === 'I'
      ? ` <span class="flag flag-cheap" title="Added to the kit, included in the flat rate: no charge, its cost counts in the job's margin">included</span>`
      : l.kx === 'C' ? ` <span class="flag flag-over" title="Added to the kit, charged on top">charged</span>` : '') +
      (l.kx && (editable || live) ? ` <button class="act-btn small" onclick="toggleKitExtra(${l.line}, '${l.kx === 'I' ? 'C' : 'I'}')">${l.kx === 'I' ? 'charge it' : 'include it'}</button>` : '');
    const cls = [l.fshrt ? 'cancelled' : '', l.below_cost ? 'below-cost' : ''].join(' ').trim();
    return `
    <tr${cls ? ` class="${cls}"` : ''}${l.below_cost ? ` title="Below cost: net ${num(l.net)} < ${num(l.floor)} (landed cost / average cost)"` : ''}>
      <td>${l.line}</td>
      <td>${esc(l.ltyp)}</td>
      <td>${what}</td>
      <td class="num" style="white-space:nowrap;">${P || F ? cell(l, 'qty', l.qty, 1) + (P ? ` ${esc(l.uni ?? '')}` : '') : ''}</td>
      <td class="num">${P || F ? (fixedPrice ? `<span class="hint" style="margin:0;" title="From the kit's flat rate">${num(l.price)}</span>` : cell(l, 'price', l.price, 0.01)) : ''}</td>
      <td class="num">${P || F ? (fixedPrice ? '' : cell(l, 'disc', l.disc, 0.5)) : (D && l.dpct ? num(l.dpct) + '%' : '')}</td>
      <td class="num">${l.net === null || l.net === undefined ? '' : num(l.net)}</td>
      <td class="num">${l.ltyp === 'T' ? '' : num(l.amount)}</td>
      <td class="num">${P || F ? (l.vrat ?? 0) + '%' : ''}</td>
      <td class="num">${P || (F && l.lab) ? (l.cost === null || l.cost === undefined ? '—' : num(l.cost)) : ''}</td>
      <td class="num">${P || (F && l.lab) ? (l.margin === null ? '—' : num(l.margin)) + (l.margin_pct !== null && l.margin_pct !== undefined ? ` <span class="hint" style="margin:0;">${l.margin_pct}%</span>` : '') : ''}</td>
      <td>${esc(l.dneed ?? '')}</td>
      <td class="num">${P ? qtyFmt(l.qty_del) : ''}</td>
      <td class="num">${P ? qtyFmt(l.qty_open) : ''}</td>
      <td class="nowrap">${P ? lineStatus(l) + madeStatus(l) + emgStatus(l) : ''}</td>
      <td>${lineButtons(l)}</td>
    </tr>`;
  }).join('') : `<tr><td colspan="16" class="empty-msg">No lines yet.</td></tr>`;

  // A live order takes new part lines (the right part after a wrong one came back).
  document.getElementById('sal-addline').style.display = editable || live ? '' : 'none';
  document.getElementById('sal-scan').style.display = editable || live ? '' : 'none';
  const ps = document.getElementById('sl-prj'), keepPrj = ps.value;
  ps.innerHTML = prjOptions(keepPrj, o.trd_code);
  ps.value = keepPrj && [...ps.options].some(op => op.value === keepPrj) ? keepPrj : '';
  const kitsHere = o.lines.filter(k => k.ltyp === 'K');
  const ks = document.getElementById('sl-kit');
  const keep = ks.value;
  ks.innerHTML = '<option value="">not in a kit</option>' + kitsHere.map(k =>
    `<option value="${k.line}">to kit line ${k.line} — ${esc(k.sku)}</option>`).join('');
  ks.value = kitsHere.some(k => String(k.line) === keep) ? keep : '';
  ks.dataset.has = kitsHere.length ? '1' : '';
  onSaleLineType();
  document.querySelectorAll('#sl-type option').forEach(op => op.disabled = live && !editable && !['P', 'S'].includes(op.value));
  if (live && !editable && !['P', 'S'].includes(document.getElementById('sl-type').value)) {
    document.getElementById('sl-type').value = 'P'; onSaleLineType();
  }
  renderSalePicking();
  renderSaleBilling();
  renderFiles('sal-files', 'SAL', o.num, o.stat !== 'DRAFT' ? { kind: o.type, id: o.id } : null);
  const cur = esc(o.cur ?? '');
  document.getElementById('sal-totals').innerHTML =
    `<span class="hint" style="margin:0;">cost ${qtyFmt(o.total_cost)} · margin <b>${qtyFmt(o.total_margin)}</b>` +
    (o.total_net ? ` (${(o.total_margin / o.total_net * 100).toFixed(1)}%)` : '') + `</span>` +
    `<span style="text-align:right;">Total excl. VAT <b>${cur} ${num(o.total_net)}</b><br>` +
    (o.vat_lines || []).map(v => `<span class="hint" style="margin:0;">VAT ${v.rate}% on ${num(v.base)}: ${num(v.vat)}</span>`).join('<br>') +
    (o.vat_lines && o.vat_lines.length ? '<br>' : '') +
    `<b style="font-size:17px;">Total incl. VAT ${cur} ${num(o.total_gross)}</b></span>`;
  setMsg('sal-msg', '');
}

// A kit: one line heading its components and labour; the money is on them.
async function setSaleLinePrj(line, prj) {
  try {
    currentSale = await api(`/sales/${currentSale.id}/lines/${line}`, 'PATCH', { prj });
    renderSale();
    setMsg('sal-msg', prj ? `Line ${line} is now on ${esc(prj)}.` : `Line ${line} is off its project.`, 'ok');
  } catch (e) { setMsg('sal-msg', esc(e.message), 'err'); renderSale(); }
}

function kitRow(l, editable) {
  const flat = l.kit_mode === 'FLAT';
  const mode = { K: 'prints as the kit', KC: 'prints the kit + its components', C: 'prints its components only' }[l.kprt || 'K'];
  const qty = editable ? `<input type="number" class="cell-input" style="width:70px; text-align:right;" step="1" value="${l.qty}"
      onchange="patchSaleLine(${l.line}, 'qty', this.value)" title="Every line of the kit follows">` : num(l.qty);
  const price = flat ? (editable ? `<input type="number" class="cell-input" style="width:90px; text-align:right;" step="0.01" value="${l.kflat}"
      onchange="patchSaleLine(${l.line}, 'price', this.value)" title="Flat rate per kit — spread over its lines">` : num(l.kflat)) : '';
  return `
    <tr class="kit-line">
      <td>${l.line}</td><td>K</td>
      <td><b>${esc(l.sku)}</b> ${esc(l.part_name ?? '')}${prjLineSelect(l.prj_num, currentSale.trd_code, `setSaleLinePrj(${l.line}, this.value)`, can('SAL', 2) && currentSale.stat !== 'CANCELLED')} <span class="flag flag-cheap" title="${flat ? 'Flat rate: the kit price spread over its lines' : 'Each line at its normal price'}">${flat ? 'flat rate' : 'sum of lines'}</span>
        <span class="hint" style="margin:0;">${esc(mode)}</span></td>
      <td class="num">${qty} ${esc(l.uni ?? '')}</td>
      <td class="num">${price}</td><td></td>
      <td></td>
      <td class="num" title="The whole job: the kit's lines and the extras added to it"><b>${num(l.kit_amount)}</b></td><td></td>
      <td class="num">${num(l.kit_cost)}</td>
      <td class="num"><b>${num(l.kit_margin)}</b>${l.kit_margin_pct !== null && l.kit_margin_pct !== undefined ? ` <span class="hint" style="margin:0;">${l.kit_margin_pct}%</span>` : ''}</td>
      <td>${esc(l.dneed ?? '')}</td><td></td><td></td><td></td>
      <td>${editable && can('SAL', 2) ? `<button class="act-btn" title="Removes the kit and all its lines" onclick="if (armed(this)) removeSaleLine(${l.line})">Remove kit</button>` : ''}</td>
    </tr>`;
}

async function toggleKitExtra(line, kx) {
  try {
    currentSale = await api(`/sales/${currentSale.id}/lines/${line}`, 'PATCH', { kx });
    renderSale();
  } catch (e) { setMsg('sal-msg', esc(e.message), 'err'); }
}

function saleImportList() {
  const o = currentSale;
  openListImport({ target: o.type, loc_id: o.loc, title: `Import a list into ${o.num ?? ''}`,
    onAdd: async rows => {
      const r = await api(`/sales/${o.id}/lines/bulk`, 'POST', { prj: document.getElementById('sl-prj').value || null,
        lines: rows.map(x => ({ sku: x.sku, qty: x.qty, price: x.price, dneed: x.dneed })) });
      currentSale = r.doc;
      renderSale();
      setMsg('sal-msg', `${r.added} line(s) added from the list.`, 'ok');
      return listBulkResult(r);
    } });
}

function lineButtons(l) {
  const o = currentSale;
  if (!can('SAL', 2)) return '';
  if (saleEditable()) return `<button class="act-btn" onclick="if (armed(this)) removeSaleLine(${l.line})">Remove</button>`;
  // Live order: you cannot edit what is owed, only stop owing it.
  if (o.type === 'SO' && l.ltyp === 'P' && ['CONFIRMED', 'PARTIAL'].includes(o.stat) && !l.fshrt && l.qty_open > 0)
    return `<button class="act-btn" onclick="closeShortAsk(${l.line})">Close short</button>` +
      (can('PO', 2) && !l.service ? ` <button class="act-btn" title="A customer is waiting: order it from the supplier in emergency, held for this line when it arrives"
        onclick="emergencyAsk(${l.line})">Emergency order</button>` : '');
  return '';
}

async function patchSaleLine(line, field, value) {
  const body = {};
  body[field] = value === '' ? (field === 'disc' ? 0 : null) : parseFloat(value);
  if (body[field] === null) return;
  try {
    currentSale = await api(`/sales/${currentSale.id}/lines/${line}`, 'PATCH', body);
    renderSale();
  } catch (e) { setMsg('sal-msg', esc(e.message), 'err'); renderSale(); setMsg('sal-msg', esc(e.message), 'err'); }
}

async function saleAction(action) {
  try {
    const r = await api(`/sales/${currentSale.id}/action`, 'POST', { action });
    if (r.order) {                         // a quote turned into an order
      await openSale(r.order.id);
      document.getElementById('sal-type').value = 'SO';
      setMsg('sal-msg', `Quotation accepted — sales order ${esc(r.order.num)} created.`, 'ok');
      return;
    }
    currentSale = r;
    renderSale();
    setMsg('sal-msg', 'Done.', 'ok');
  } catch (e) { setMsg('sal-msg', esc(e.message), 'err'); }
}

function onSaleLineType() {
  const t0 = document.getElementById('sl-type').value;
  const t = t0 === 'S' ? 'P' : t0;          // a service is a part of type S: same fields
  document.querySelectorAll('#sal-addline .small-input').forEach(el => {
    if (el.id === 'sl-type') return;
    el.style.display = el.classList.contains('sl-' + t) ? '' : 'none';
  });
  const price = document.getElementById('sl-price');
  price.placeholder = t === 'D' ? '% or amount' : t === 'F' ? 'Amount' : 'Unit price';
  document.getElementById('sl-sku').placeholder = t0 === 'S' ? 'Service number' : 'Part number';
  document.getElementById('sl-txt').placeholder = t === 'T' ? 'Text printed on the document' : 'Description (optional)';
  if (t === 'F') onFeeChange();
  if (t === 'F' && !document.getElementById('sl-qty').value) document.getElementById('sl-qty').value = 1;
  const ks = document.getElementById('sl-kit');
  const kitOk = ks.dataset.has && ['P', 'F'].includes(t);
  ks.style.display = kitOk ? '' : 'none';
  document.getElementById('sl-kx').style.display = kitOk && ks.value ? '' : 'none';
  ks.onchange = () => { document.getElementById('sl-kx').style.display = ks.value ? '' : 'none'; };
  document.getElementById('sl-avail').textContent = '';
}

function onFeeChange() {
  const f = feeTypes.find(x => x.code === document.getElementById('sl-fee').value);
  document.getElementById('sl-price').placeholder = f && f.num !== null && f.num !== undefined
    ? `${num(f.num)} (default)` : 'Amount';
}

async function addSaleLine() {
  const t0 = document.getElementById('sl-type').value;
  const t = t0 === 'S' ? 'P' : t0;          // a service is a part of type S
  const v = id => document.getElementById(id).value;
  const f = id => v(id) === '' ? null : parseFloat(v(id));
  const body = { ltyp: t };
  if (t === 'P') {
    body.sku = v('sl-sku').trim().toUpperCase();
    body.qty = f('sl-qty');
    if (!body.sku) { setMsg('sal-msg', 'Type a part number.', 'err'); return; }
    if (!body.qty || body.qty <= 0) { setMsg('sal-msg', 'Type a quantity.', 'err'); return; }
    body.price = f('sl-price'); body.disc = f('sl-disc'); body.dneed = v('sl-dneed') || null;
  } else if (t === 'F') {
    body.fee = v('sl-fee'); body.qty = f('sl-qty') || 1; body.price = f('sl-price'); body.disc = f('sl-disc');
    body.txt = v('sl-txt').trim() || null;
  } else if (t === 'D') {
    const x = f('sl-price');
    if (!x) { setMsg('sal-msg', 'Type the discount (% or amount).', 'err'); return; }
    if (v('sl-dmode') === 'pct') body.dpct = x; else body.price = x;
    body.txt = v('sl-txt').trim() || null;
  } else {
    body.txt = v('sl-txt').trim();
    if (!body.txt) { setMsg('sal-msg', 'Type the text.', 'err'); return; }
  }
  // A replaced part: keep what the customer asked, or take the current one.
  if (t === 'P' && !addSaleLine.keep) {
    const alt = await replacementChoice(body.sku);
    if (alt) {
      setMsg('sal-msg', `${esc(body.sku)} is replaced by <b>${esc(alt.current)}</b>${alt.current_name ? ' — ' + esc(alt.current_name) : ''}
        (${esc(alt.replaced_by.typ_name)}). <button class="act-btn small primary" onclick="saleLineSwitch('${esc(alt.current)}')">Add ${esc(alt.current)} instead</button>
        <button class="act-btn small" onclick="saleLineKeep()">Keep ${esc(body.sku)}</button>`, 'warn');
      return;
    }
  }
  addSaleLine.keep = false;
  if (['P', 'F'].includes(t) && v('sl-kit')) { body.kit = parseInt(v('sl-kit'), 10); body.kx = v('sl-kx'); }
  if (['P', 'F'].includes(t) && v('sl-prj')) body.prj = v('sl-prj');
  try {
    currentSale = await api(`/sales/${currentSale.id}/lines`, 'POST', body);
    setMsg('sal-msg', '');
    ['sl-sku', 'sl-qty', 'sl-price', 'sl-disc', 'sl-txt'].forEach(id => document.getElementById(id).value = '');
    document.getElementById('sl-price').dataset.proposed = '';
    document.getElementById('sl-avail').textContent = '';
    document.getElementById('sl-price').placeholder = t === 'P' ? 'Unit price' : document.getElementById('sl-price').placeholder;
    renderSale();
  } catch (e) { setMsg('sal-msg', esc(e.message), 'err'); }
}

// The proposed price sits in grey in the field: Tab (or Enter) on the empty field takes it — then it is a normal
// price, still editable (more margin, or a discount).
function slPriceKey(e) {
  const f = e.target;
  if ((e.key === 'Tab' || e.key === 'Enter') && f.value === '' && f.dataset.proposed) {
    f.value = f.dataset.proposed;
    if (e.key === 'Enter') e.preventDefault();
  }
}

async function removeSaleLine(line) {
  try {
    currentSale = await api(`/sales/${currentSale.id}/lines/${line}`, 'DELETE');
    renderSale();
  } catch (e) { setMsg('sal-msg', esc(e.message), 'err'); }
}

async function closeSaleLineShort(line) {
  try {
    currentSale = await api(`/sales/${currentSale.id}/lines/${line}`, 'PATCH', { fshrt: 1 });
    renderSale();
    setMsg('sal-msg', 'Line closed short — it is no longer owed to the customer.', 'ok');
  } catch (e) { setMsg('sal-msg', esc(e.message), 'err'); }
}

// What can actually be promised, shown while the line is being typed.
async function showLineAvailability() {
  const sku = document.getElementById('sl-sku').value.trim().toUpperCase();
  const box = document.getElementById('sl-avail');
  if (!sku || !currentSale) { box.textContent = ''; return; }
  try {
    const [rows, pr] = await Promise.all([
      api(`/parts/${enc(sku)}/availability${currentSale.loc ? '?loc_id=' + currentSale.loc : ''}`),
      currentSale.loc ? api(`/pricing/price?sku=${enc(sku)}&loc_id=${currentSale.loc}&customer=${enc(currentSale.trd_code ?? '')}` +
        `&qty=${parseFloat(document.getElementById('sl-qty').value) || 1}` + (currentSale.type === 'QO' ? '&quote=true' : '')).catch(() => null) : null,
    ]);
    const here = rows[0];
    let html = here ? `${esc(here.loc_full)}: on hand <b>${qtyFmt(here.onhand)}</b> · ` +
      `reserved ${qtyFmt(here.reserved)} · available <b>${qtyFmt(here.available)}</b>` +
      (here.transit ? ` · ${qtyFmt(here.transit)} in transit` : '') +
      (here.onorder ? ` · ${qtyFmt(here.onorder)} on order` : '') +
      (here.damaged || here.held ? ` · <span class="hint" style="margin:0;">${qtyFmt((here.damaged || 0) + (here.held || 0))} set apart (not for sale)</span>` : '') : '';
    if (pr) {
      // The proposed price shows in the field; typing a price overrides it.
      const pf = document.getElementById('sl-price');
      pf.placeholder = pr.price !== null ? `${num(pr.price)} (proposed)` : 'Unit price';
      pf.dataset.proposed = pr.price !== null ? pr.price : '';
      document.getElementById('sl-disc').placeholder = pr.disc ? `${pr.disc}% (customer)` : 'Disc. %';
      const c = pr.calc;
      html += `<br>Price ${pr.price !== null ? '<b>' + num(pr.price) + '</b> — ' + esc(pr.source ?? '') : '—'}` +
        (c ? ` <span class="hint" style="margin:0;" title="${esc(c.why || '')}">(${c.basis === 'WAP' ? 'average cost in stock' : 'cost for this quantity'}, margin ${c.margin}%) — Tab takes it</span>` : '') +
        (pr.floor !== null ? ` · cost floor ${num(pr.floor)}` : '') +
        (pr.breaks && pr.breaks.length ? ` · <span title="Quantity breaks">${pr.breaks.map(b => `${qtyFmt(b.qmin)}+: <b>${num(b.price)}</b>`).join(' · ')}</span>` : '') +
        (pr.notes && pr.notes.length ? ` · <i>${pr.notes.map(esc).join(' · ')}</i>` : '');
    }
    // 5.2: asking more than is available here -> the alternatives in stock
    const qty = parseFloat(document.getElementById('sl-qty').value) || 0;
    if (here && qty) html += await altOffersHtml(sku, currentSale.loc, qty, here.available);
    box.innerHTML = html;
  } catch (e) { box.textContent = ''; }
}

// ═════════════════════════════ Deliveries ═════════════════════════════

async function goToDeliveries() {
  showScreen('screen-del');
  await ensureCustomerList();
  await ensureLocList();
  document.getElementById('del-loc').innerHTML = LOC_LIST.filter(l => l.fown && ['WH', 'PL'].includes(l.type))
    .map(l => `<option value="${l.id}">${esc(l.full)} — ${esc(l.name)}</option>`).join('');
  setHomeLoc('del-loc');
  if (!document.getElementById('del-date').value) document.getElementById('del-date').value = todayIso();
  delLoadedKey = null;
  document.getElementById('del-tbody').innerHTML =
    '<tr><td colspan="12" class="empty-msg">Pick a customer and a warehouse.</td></tr>';
  loadDeliveryList();
}

const RRET_HINT = {
  EX: 'Exchange: the damaged part comes back as <b>Damaged</b> stock (never picked for a sale) and a new one goes out at once on the same order line — no money changes hands. To send it back: Receipts &amp; returns &gt; Return to supplier, from status Damaged; to scrap it: Stock movements &gt; Adjustment out, status Damaged.',
  WP: 'Wrong part: back in stock and no longer owed; a credit note is made if it was already invoiced. Then add the right part to the order.',
  RF: 'Refund: back in stock and no longer owed; a credit note is made if it was already invoiced.',
};
function onReturnReasonChange() {
  const r = document.getElementById('del-rret').value;
  const h = document.getElementById('del-rret-hint');
  h.innerHTML = RRET_HINT[r] || '';
  h.style.display = r ? '' : 'none';
}
function onDeliveryTypeChange() {
  const ret = document.getElementById('del-type').value === 'RC';
  document.getElementById('del-rret-field').style.display = ret ? '' : 'none';
  if (!ret) { document.getElementById('del-rret').value = ''; }
  onReturnReasonChange();
  loadDeliverable(true);
}

async function loadDeliverable(force = false) {
  const cus = document.getElementById('del-cus').value.trim().toUpperCase();
  const loc = document.getElementById('del-loc').value;
  if (!cus || !loc) return;
  // Leaving the customer field fires this again. Rebuilding the grid would
  // throw away quantities already typed, so nothing is reloaded unless the
  // customer or the warehouse actually changed.
  const key = `${cus}|${loc}|${document.getElementById('del-type').value}`;
  if (!force && key === delLoadedKey) return;
  delLoadedKey = key;
  const type = document.getElementById('del-type').value;
  try {
    delData = await api(`/deliveries/open-lines?customer=${enc(cus)}&loc_id=${loc}&type=${type}`);
  } catch (e) {
    delData = { lines: [] };
    setMsg('del-msg', esc(e.message), 'err');
  }
  renderDeliverable();
}

function renderDeliverable() {
  const rows = delData.lines || [];
  const cr = delData.credit;
  const banner = document.getElementById('del-credit');
  if (banner) {
    const show = cr && (cr.cst !== 'G' || cr.overdue);
    banner.className = 'credit-banner ' + (cr ? cr.cst : 'G');
    banner.style.display = show ? '' : 'none';
    banner.innerHTML = show ? creditLine(cr) + (cr.cst === 'R' ? ' — deliveries are blocked.' : ' — check before shipping.') : '';
  }
  const ret = document.getElementById('del-type').value === 'RC';
  const ths = document.getElementById('del-tbody').closest('table').tHead.rows[0].cells;
  ths[7].firstChild.textContent = ret ? 'Returnable' : 'Open';
  ths[10].firstChild.textContent = ret ? 'Return now' : 'Deliver now';
  const anyItv = !ret && rows.some(l => l.itv);
  document.getElementById('del-itv').style.display = anyItv ? '' : 'none';
  if (anyItv) {
    const keep = document.getElementById('del-lab').value;
    document.getElementById('del-lab').innerHTML = '<option value="">— no cost —</option>' +
      (delData.labs || []).map(b => `<option value="${esc(b.code)}">${esc(b.code)} — ${esc(b.name)}</option>`).join('');
    document.getElementById('del-lab').value = keep;
  }
  document.getElementById('del-tbody').innerHTML = rows.length ? rows.map((l, i) => l.itv ? `
    <tr data-i="${i}" class="itv-line">
      <td>${esc(l.num)}</td>
      <td>${l.line}</td>
      <td><b>${esc(l.sku)}</b> <span class="flag flag-cheap" title="Goes on the intervention report">service</span></td>
      <td>${esc(l.part_name ?? '')}</td>
      <td>${esc(l.dneed ?? '')}</td>
      <td class="num">${qtyFmt(l.qty)}</td>
      <td class="num">${qtyFmt(l.qty_del)}</td>
      <td class="num"><b>${qtyFmt(l.qty_open)}</b></td>
      <td class="num"></td><td></td>
      <td><input type="number" min="0" step="any" class="cell-input del-qty" style="width:90px;"></td>
      <td><input type="number" min="0" step="0.25" class="cell-input del-hrs" style="width:90px;" placeholder="hours"
                 title="Hours actually worked (empty = the quantity)"></td>
    </tr>` : `
    <tr data-i="${i}">
      <td>${esc(l.num)}</td>
      <td>${l.line}</td>
      <td><b>${esc(l.sku)}</b></td>
      <td>${esc(l.part_name ?? '')}</td>
      <td>${esc(l.dneed ?? '')}</td>
      <td class="num">${qtyFmt(l.qty)}</td>
      <td class="num">${qtyFmt(l.qty_del)}</td>
      <td class="num"><b>${qtyFmt(l.qty_open)}</b></td>
      <td class="num ${l.onhand < l.qty_open ? 'flag-short' : ''}">${qtyFmt(l.onhand)}</td>
      <td class="hint" style="margin:0;">${esc(l.bins ?? '')}</td>
      <td><input type="number" min="0" step="any" class="cell-input del-qty" style="width:90px;"></td>
      <td><input type="text" class="cell-input del-bin" style="width:90px;" placeholder="any">
        <input type="text" class="cell-input del-nums" style="width:120px; display:block; margin-top:3px; font-size:11px;" placeholder="lot / serial nos."
               title="Tracked parts only: the serial / lot numbers. Empty = ${ret ? 'required numbers are worked out' : 'the oldest first'}"></td>
    </tr>`).join('') : `<tr><td colspan="12" class="empty-msg">${ret ? 'Nothing delivered to this customer from here.' : 'Nothing open for this customer here.'}</td></tr>`;
  document.getElementById('del-note').placeholder = ret ? 'Comment (what is wrong with it…)' : 'delivery note, carrier, comment';
  document.getElementById('del-post-btn') && (document.getElementById('del-post-btn').textContent = ret ? 'Post return' : 'Post delivery');
  setMsg('del-msg', '');
}

function fillAllDeliverable() {
  // Two order lines can want the same part, so the stock has to be shared out
  // as we go — otherwise the grid proposes a delivery that cannot be posted.
  const left = {};
  document.querySelectorAll('#del-tbody tr').forEach(tr => {
    const i = Number(tr.dataset.i);
    const l = delData.lines[i];
    if (!l) return;
    if (left[l.sku] === undefined) left[l.sku] = l.onhand;
    // A return is limited by what was delivered, not by the shelf.
    const q = document.getElementById('del-type').value === 'RC' || l.itv ? l.qty_open : Math.min(l.qty_open, left[l.sku]);
    tr.querySelector('.del-qty').value = q > 0 ? q : '';
    if (q > 0) left[l.sku] = Math.round((left[l.sku] - q) * 1000) / 1000;
  });
}

async function postDelivery(pegOk) {
  const lines = [];
  document.querySelectorAll('#del-tbody tr').forEach(tr => {
    const i = Number(tr.dataset.i);
    const l = delData.lines[i];
    const q = parseFloat(tr.querySelector('.del-qty')?.value || '');
    if (l && q > 0 && l.itv) {
      const h = tr.querySelector('.del-hrs').value;
      lines.push({ orl: l.orl, qty: q, hrs: h === '' ? null : parseFloat(h) });
    } else if (l && q > 0) lines.push({ orl: l.orl, qty: q, bin: tr.querySelector('.del-bin').value.trim() || null,
                                 nums: tr.querySelector('.del-nums').value.trim() || null });
  });
  if (!lines.length) { setMsg('del-msg', 'Type a quantity on at least one line.', 'err'); return; }
  try {
    const d = await api('/deliveries', 'POST', {
      type: document.getElementById('del-type').value,
      rret: document.getElementById('del-rret').value || null,
      customer: document.getElementById('del-cus').value.trim().toUpperCase(),
      loc_id: Number(document.getElementById('del-loc').value),
      ddoc: document.getElementById('del-date').value || null,
      note: document.getElementById('del-note').value.trim() || null,
      tech: document.getElementById('del-tech').value.trim() || null,
      lab: document.getElementById('del-lab').value || null,
      work: document.getElementById('del-work').value.trim() || null,
      peg_ok: !!pegOk,
      lines,
    });
    ['del-note', 'del-tech', 'del-work'].forEach(id => document.getElementById(id).value = '');
    await loadDeliverable(true);
    await loadDeliveryList();
    showDelivery(d);
    let msg;
    if (d.type !== 'RC') {
      msg = `${d.fitv ? 'Intervention' : 'Delivery'} ${esc(d.num)} posted — ${qtyFmt(d.total)} sold, margin ${qtyFmt(d.total_margin)}.`;
      if (d.intervention) msg += ` Intervention <b>${esc(d.intervention.num)}</b> for the services — ` +
        `<button class="act-btn" onclick="printDoc('/print/move/${d.intervention.id}')">Print the intervention report</button>`;
      if (d.to_invoice > 0 && can('SAL', 2))
        msg += ` <button class="act-btn primary" onclick="invoiceOneDelivery(${d.id})">Invoice it now</button>`;
    }
    else {
      msg = `Customer return ${esc(d.num)} posted — ${esc(d.rret_name ?? '')}.`;
      if (d.replacement) msg += ` Replacement ${esc(d.replacement.num)} delivered from stock; the damaged part is in stock as Damaged.`;
      (d.credits || []).forEach(c => {
        msg += ` Credit note <b>${esc(c.num)}</b> (${num(c.total_gross)} incl. VAT) ` +
          `<button class="act-btn" onclick="printDoc('/print/invoice/${c.id}')">Print</button>`;
      });
      if (d.rret !== 'EX' && !(d.credits || []).length) msg += ' Not invoiced yet — nothing to credit, the invoice will simply be smaller.';
      if (d.rret === 'WP') (d.orders || []).forEach(o => {
        msg += ` <button class="act-btn primary" onclick="goToSalesOrders().then(() => openSale(${o.id}))">Add the right part to ${esc(o.num)}</button>`;
      });
    }
    setMsg('del-msg', msg, 'ok');
  } catch (e) {
    // 5.2: stock that came on another customer's emergency order is held for them
    if (e.message.startsWith('PEGGED:')) {
      setMsg('del-msg', esc(e.message.slice(7).trim()) +
        ` <button class="act-btn small" onclick="postDelivery(true)">Deliver anyway</button>`, 'warn');
      return;
    }
    setMsg('del-msg', esc(e.message), 'err');
  }
}

async function loadDeliveryList() {
  let rows = [];
  try { rows = await api('/deliveries?limit=20'); } catch (e) { rows = []; }
  document.getElementById('del-list-tbody').innerHTML = rows.length ? rows.map(d => `
    <tr onclick="openDelivery(${d.id})">
      <td><b>${esc(d.num ?? d.id)}</b></td>
      <td>${d.type === 'DC' ? (d.lnk_num ? 'Replacement (' + esc(d.lnk_num) + ')' : d.fitv ? 'Intervention' + (d.tech ? ' — ' + esc(d.tech) : '') : 'Delivery')
                          : 'Return — ' + esc(d.rret_name ?? 'no reason') + (d.lnk_num ? ' (' + esc(d.lnk_num) + ')' : '')}</td>
      <td>${esc(d.ddoc)}</td>
      <td>${esc(d.trd_name ?? '')}</td>
      <td>${esc(d.loc_full ?? '')}</td>
      <td class="num">${d.nlines}</td>
      <td>${d.inv_nums ? esc(d.inv_nums) + (d.to_invoice ? ' + <b style="color:#b26a00;">to invoice</b>' : '')
            : d.to_invoice ? '<b style="color:#b26a00;">to invoice</b>' : ''}</td>
    </tr>`).join('') : '<tr><td colspan="7" class="empty-msg">No delivery yet.</td></tr>';
}

async function invoiceOneDelivery(id) {
  const inv = await invoiceDeliveries([id], 'del-msg');
  if (inv) { await loadDeliveryList(); await openDelivery(id); }
}

async function openDelivery(id) {
  try { showDelivery(await api(`/deliveries/${id}`)); }
  catch (e) { setMsg('del-msg', esc(e.message), 'err'); }
}

function showDelivery(d) {
  const ret = d.type === 'RC';
  document.getElementById('del-detail').innerHTML = `
    <div class="field-row" style="justify-content:space-between; align-items:center;">
      <h3 style="margin-bottom:6px;">${ret ? 'Customer return' : d.fitv ? 'Intervention' : 'Delivery'} ${esc(d.num ?? d.id)} — ${esc(d.trd_name ?? '')} · ${esc(d.ddoc)}
        ${d.fitv && (d.tech || d.lab_code) ? `<span class="hint" style="margin:0;">· ${esc([d.tech, d.lab_code].filter(Boolean).join(' / '))}</span>` : ''}</h3>
      <span>
        <button class="act-btn" onclick="printDoc('/print/move/${d.id}')">${ret ? 'Print return' : d.fitv ? 'Print intervention report' : 'Print delivery note'}</button>
        ${ret ? '' : `<button class="act-btn" onclick="printDoc('/print/move/${d.id}?prices=1')">… with prices</button>`}
        ${!ret && d.to_invoice > 0 && can('SAL', 2) ? `<button class="act-btn primary" onclick="invoiceOneDelivery(${d.id})">Invoice ${num(d.to_invoice)}</button>` : ''}
      </span>
    </div>
    ${ret ? '' : `<div class="hint" style="margin:0 0 8px;">Invoicing:
      ${(d.invoices || []).map(i => `<span class="link" onclick="goToCustomerInvoices(${i.id})">${esc(i.num)}</span>`).join(', ')}
      ${d.lnk ? 'replacement for a damaged part — not invoiced'
        : d.to_invoice > 0 ? `${(d.invoices || []).length ? ' · ' : ''}<b>${num(d.to_invoice)}</b> excl. VAT to invoice
            — or with other deliveries of ${esc(d.trd_code ?? '')} in <span class="link" onclick="goToCustomerInvoices(null, 'todo', '${esc(d.trd_code ?? '')}')">To invoice</span>`
        : (d.invoices || []).length ? '' : 'nothing to invoice'}</div>`}
    <table class="stock-table">
      <thead><tr><th>#</th><th>Order</th><th>Part</th><th>Name</th><th>Qty</th><th>Bin</th>
                 <th>Unit cost</th><th>Unit price</th><th>Amount</th><th>Margin</th></tr></thead>
      <tbody>${d.lines.map(l => `
        <tr${l.fcan ? ' class="cancelled"' : ''}>
          <td>${l.line}</td><td>${esc(l.so_num ?? '')}${l.so_line ? ' / ' + l.so_line : ''}</td>
          <td><b>${esc(l.sku)}</b></td><td>${esc(l.part_name ?? '')}</td>
          <td class="num">${qtyFmt(l.qty)} ${esc(l.uni ?? '')}</td>
          <td>${d.fitv ? (l.hrs !== null && l.hrs !== undefined ? `${l.hrs} h` : '') : esc(l.bin ?? '')}</td>
          <td class="num"${l.dadj ? ` title="Left at ${num(l.val)}, corrected by ${num(l.dadj)} when the real landed costs arrived"` : ''}>${num(l.unit_cost ?? l.val)}${l.dadj ? ' <span class="hint" style="margin:0;">(real)</span>' : ''}</td><td class="num">${num(l.price)}</td>
          <td class="num">${num(l.amount)}</td><td class="num">${num(l.margin)}</td>
        </tr>`).join('')}</tbody>
    </table>
    <div class="totals-row">
      <span class="hint" style="margin:0;">${d.note ? esc(d.note) : ''}</span>
      <span>${ret ? `Back in stock at cost <b>${qtyFmt(d.total_cost)}</b>` +
        (d.lnk_num ? ` · replacement <b>${esc(d.lnk_num)}</b>` : '') + (d.rret_name ? ` · ${esc(d.rret_name)}` : '')
        : `<b>Sold ${qtyFmt(d.total)}</b> · cost ${qtyFmt(d.total_cost)} · margin <b>${qtyFmt(d.total_margin)}</b>`}</span>
    </div>`;
}


// ═════════════════════════════ Picking from the order ═════════════════════════════
// Warehouse using picking (Parameters > General > Picking): the desk prints the
// picking list from the order, the lines show Picking, the picker brings the
// parts to the counter, and the counter posts the delivery from here.

function lineStatus(l) {
  const o = currentSale;
  if (o.type !== 'SO' || ['DRAFT', 'CANCELLED'].includes(o.stat)) return '';
  const part = l.qty_del > 0;
  if (l.qty_open <= 1e-9) return l.fshrt && !part ? '<span class="hint" style="margin:0;">Closed short</span>'
    : `<span class="flag flag-cheap">Delivered</span>` + (l.fshrt ? ' <span class="hint" style="margin:0;">rest closed</span>' : '');
  if (l.qty_pick > 1e-9) {
    const all = l.qty_pick >= l.qty_open - 1e-9;
    return `<span class="flag flag-moved" title="On an open picking list">Picking${all ? '' : ` ${qtyFmt(l.qty_pick)}`}</span>` +
      (part ? ' <span class="hint" style="margin:0;">part delivered</span>' : '');
  }
  if (l.service) return part ? 'Part done · to do' : '<span title="A service: no picking, no stock — done through an intervention (Sales > Deliveries)">To do (intervention)</span>';
  const next = l.fpick ? 'To pick' : 'To deliver';
  return part ? `Part delivered · ${next.toLowerCase()}` : next;
}

// Made parts: the manufacturing orders of the line (make to order) and "Make"; on a quotation, the cost estimate.
function madeStatus(l) {
  const o = currentSale;
  if (!l.made || !can('MFG', 1)) return '';
  if (o.type === 'QO') return ` <span class="link" title="Bill of materials + routing for this quantity" onclick="saleEstimate('${esc(l.sku)}', ${l.qty})">estimate</span>`;
  if (o.type !== 'SO') return '';
  const mos = (l.mos || []).map(m => `<span class="link" onclick="goToMos(${m.id})" title="${esc((MO_STAT[m.stat] || [m.stat])[0])}, due ${esc(m.mdue || '')}">${esc(m.num)}</span>`);
  const make = ['CONFIRMED', 'PARTIAL'].includes(o.stat) && l.qty_open > 1e-9 && can('MFG', 2)
    ? ` <button class="act-btn small" onclick="moFromSoLine(${l.id})">Make</button>` : '';
  return (mos.length ? ' · ' + mos.join(', ') : '') + make;
}

async function saleEstimate(sku, qty) {
  try {
    const d = await api(`/boms/explode?sku=${enc(sku)}&qty=${qty || 1}`);
    setMsg('sal-msg', `${esc(sku)} × ${qtyFmt(d.qty || qty)} — materials ${num(d.material_cost)} + machine ${num(d.machine_cost)} + labour ${num(d.labour_cost)}` +
      ` = <b>${num(d.total_cost)}</b>, ${num(d.unit_cost, 4)} a unit` + (d.problems && d.problems.length ? ` · ${d.problems.map(esc).join('; ')}` : ''), 'ok');
  } catch (e) { setMsg('sal-msg', esc(e.message), 'err'); }
}

// Warehouses of the order where something is still to pick (not on a list yet).
function saleToPickLocs() {
  const o = currentSale;
  if (!o || o.type !== 'SO' || !['CONFIRMED', 'PARTIAL'].includes(o.stat)) return [];
  const locs = new Set();
  (o.lines || []).forEach(l => {
    if (l.ltyp === 'P' && l.fpick && !l.service && !l.fshrt && l.qty_open - (l.qty_pick || 0) > 1e-9) locs.add(l.loc);
  });
  return [...locs];
}

async function printSalePicking(btn) {
  if (btn) btn.disabled = true;
  const made = [], msgs = [];
  for (const loc of saleToPickLocs()) {
    try {
      const p = await api('/picking', 'POST', { so_id: currentSale.id, loc_id: loc });
      made.push(p);
      if (p.missing.length) msgs.push(`not in stock, stays to pick: ${p.missing.map(esc).join(', ')}`);
    } catch (e) { msgs.push(esc(e.message)); }
  }
  made.forEach(p => printDoc(`/print/picking/${p.id}`));
  await reloadSale();
  setMsg('sal-msg', (made.length ? `Picking list ${made.map(p => esc(p.num)).join(', ')} printed — lines in Picking.` : '') +
    (msgs.length ? ' ' + msgs.join(' · ') : ''), made.length ? 'ok' : 'err');
}

async function reloadSale() {
  try { currentSale = await api(`/sales/${currentSale.id}`); renderSale(); } catch (e) { /* keep the screen */ }
}

let SAL_PICK_OPEN = null;   // id of the list whose delivery is being entered

function renderSalePicking() {
  const o = currentSale, box = document.getElementById('sal-picking');
  const pks = (o && o.pickings) || [];
  if (!pks.length) { box.innerHTML = ''; SAL_PICK_OPEN = null; return; }
  const edit = can('DEL', 2);
  box.innerHTML = pks.map(p => {
    const head = `<div class="totals-row" style="justify-content:flex-start; gap:10px; align-items:center; margin-top:14px;">
      <b>Picking ${esc(p.num)}</b>
      <span class="hint" style="margin:0;">${esc(p.loc_full)} · ${p.lines.length} line(s) · ` +
      (p.dprt ? `printed ${esc(utcLocal(p.dprt))}` : '<span class="flag flag-late">not printed</span>') + `</span>
      <button class="act-btn small" onclick="printDoc('/print/picking/${p.id}'); setTimeout(reloadSale, 1500);">Reprint</button>` +
      (edit && p.stat === 'OPEN' ? `
      <button class="act-btn small primary" onclick="openSalePickDone(${p.id})">At the counter → deliver</button>
      <button class="act-btn small" title="The lines go back to To pick and the stock is free again"
        onclick="if (armed(this)) cancelSalePicking(${p.id})">Cancel picking</button>` : '') + `</div>`;
    if (SAL_PICK_OPEN !== p.id) return head;
    return head + `
      <table class="stock-table" data-plain style="margin-top:6px;">
        <thead><tr><th style="width:10%;">Bin</th><th style="width:16%;">Ref</th><th>Description</th>
          <th class="num" style="width:12%;">On the list</th><th style="width:14%;">Delivered now</th></tr></thead>
        <tbody>${p.lines.map(l => `<tr><td><b>${esc(l.bin ?? '—')}</b></td><td>${esc(l.sku)}</td><td>${esc(l.name)}</td>
          <td class="num">${qtyFmt(l.qty)} ${esc(l.uni ?? '')}</td>
          <td><input class="cell-input edit num sal-pick-q" data-line="${l.line}" type="number" min="0" max="${l.qty}"
               step="any" value="${l.qty}" style="width:90px;"></td></tr>`).join('')}</tbody>
      </table>
      <div class="hint">What the picker brought to the counter. Anything short stays on the order, to pick again.</div>
      <div class="totals-row" style="margin-top:6px;">
        <button class="act-btn" onclick="SAL_PICK_OPEN = null; renderSalePicking();">Cancel</button>
        <button class="act-btn primary" onclick="postSalePickDone(${p.id}, this)">Post the delivery</button>
      </div>`;
  }).join('');
}

function openSalePickDone(id) {
  SAL_PICK_OPEN = id;
  renderSalePicking();
  document.querySelector('.sal-pick-q')?.focus();
}

async function postSalePickDone(id, btn) {
  const lines = [...document.querySelectorAll('.sal-pick-q')].map(i => ({ line: parseInt(i.dataset.line, 10),
    qty: i.value === '' ? 0 : parseFloat(i.value) }));
  if (btn) btn.disabled = true;
  try {
    const r = await api(`/picking/${id}/done`, 'POST', { lines });
    SAL_PICK_OPEN = null;
    printDoc(`/print/move/${r.delivery.id}`);
    await reloadSale();
    setMsg('sal-msg', `Delivery ${esc(r.delivery.num)} posted` +
      (r.short.length ? ` — short, stays on the order: ${r.short.map(esc).join(', ')}` : '') + '.', 'ok');
  } catch (e) { if (btn) btn.disabled = false; setMsg('sal-msg', esc(e.message), 'err'); }
}

async function cancelSalePicking(id) {
  try {
    const p = await api(`/picking/${id}/cancel`, 'POST');
    SAL_PICK_OPEN = null;
    await reloadSale();
    setMsg('sal-msg', `${esc(p.num)} cancelled — its lines are to pick again.`, 'ok');
  } catch (e) { setMsg('sal-msg', esc(e.message), 'err'); }
}
