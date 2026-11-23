// Freyja — Purchase Orders screen
// PO list, manual POs, draft editing, send / hold / close short, print.

// ===================== PURCHASE ORDERS SCREEN =====================

let currentPO = null;
let ownLocTree = [];   // own companies with their stock locations

async function ensureOwnLocTree() {
  if (!ownLocTree.length) {
    try { ownLocTree = await api('/locations-tree'); } catch (e) { ownLocTree = []; }
  }
}

async function goToPurchaseOrders() {
  showScreen('screen-po');
  ownLocTree = [];   // refresh: locations may have changed in Parameters
  await Promise.all([ensureSupplierList(true), ensurePOStatLabels(), ensureOwnLocTree()]);
  const sel = document.getElementById('po-filter-stat');
  if (!sel.options.length) {
    sel.innerHTML = '<option value="OPEN">Open (draft, sent, partial)</option><option value="">All</option>' +
      Object.entries(poStatLabels).map(([c, n]) => `<option value="${c}">${esc(n)}</option>`).join('');
  }
  document.getElementById('po-new-own').innerHTML =
    ownLocTree.map(c => `<option value="${esc(c.code)}">${esc(c.code)} — ${esc(c.name)}</option>`).join('');
  showPOList();
}

function showPOList() {
  currentPO = null;
  document.getElementById('po-detail-view').style.display = 'none';
  document.getElementById('po-list-view').style.display = 'block';
  loadPOList();
}

async function loadPOList() {
  const stat = document.getElementById('po-filter-stat').value;
  const sup = document.getElementById('po-filter-sup').value.trim();
  const params = new URLSearchParams();
  if (stat === 'OPEN') params.set('open_only', 'true'); else if (stat) params.set('stat', stat);
  if (sup) params.set('supplier', sup);
  const ot = document.getElementById('po-filter-otyp').value;
  if (ot) params.set('otyp', ot);
  let rows = [];
  try { rows = await api(`/purchase-orders?${params}`); } catch (e) { setMsg('po-list-msg', esc(e.message), 'err'); }
  const tbody = document.getElementById('po-list-tbody');
  if (!rows.length) {
    tbody.innerHTML = '<tr><td colspan="10" class="empty-msg">No purchase order found.</td></tr>';
    return;
  }
  tbody.innerHTML = rows.map(h => `
    <tr onclick="openPO(${h.id})">
      <td><b>${esc(h.num ?? h.id)}</b>${poTypeBadge(h.otyp)}</td>
      <td>${esc(h.supplier)} — ${esc(h.supplier_name)}</td>
      <td>${esc(h.own_name)}</td>
      <td>${statBadge(h.stat)}</td>
      <td>${esc(h.dcrea)}</td>
      <td>${esc(utcLocal(h.dsent))}</td>
      <td class="num">${h.nlines}</td>
      <td class="num">${qtyFmt(h.qty_open)}</td>
      <td class="num">${esc(h.cur ?? '')} ${num(h.total, 2)}</td>
      <td class="nowrap">${h.fover ? '<span class="flag flag-over">overdue</span>' : ''}${h.flate ? '<span class="flag flag-late">late</span>' : ''}${h.nhold ? `<span class="flag flag-hold">${h.nhold} on hold</span>` : ''}${h.fmin ? '<span class="flag flag-min">below min</span>' : ''}${h.fovr ? '<span class="flag flag-min">min overridden</span>' : ''}</td>
    </tr>`).join('');
}

async function createManualPO() {
  const supplier = document.getElementById('po-new-sup').value.trim();
  const own = document.getElementById('po-new-own').value;
  const otyp = document.getElementById('po-new-otyp').value;
  if (!supplier) { setMsg('po-list-msg', 'Enter a supplier code.', 'err'); return; }
  try {
    const po = await api('/purchase-orders', 'POST', { supplier, own, otyp });
    document.getElementById('po-new-sup').value = '';
    setMsg('po-list-msg', '');
    showPODetail(po);
  } catch (e) {
    setMsg('po-list-msg', esc(e.message), 'err');
  }
}

async function reloadPODetail() {
  if (!currentPO) return;
  try { currentPO = await api(`/purchase-orders/${currentPO.id}`); renderPODetail(); } catch (e) { /* keep the screen */ }
}

async function openPO(id) {
  if (!document.getElementById('screen-po').classList.contains('active')) {
    showScreen('screen-po');
    await Promise.all([ensureSupplierList(), ensurePOStatLabels(), ensureOwnLocTree()]);
  }
  try {
    showPODetail(await api(`/purchase-orders/${id}`));
  } catch (e) {
    showPOList();
    setMsg('po-list-msg', esc(e.message), 'err');
  }
}

function ownLocations(ownCode) {
  const c = ownLocTree.find(x => x.code === ownCode);
  return c ? c.locations : [];
}

function showPODetail(po) {
  currentPO = po;
  document.getElementById('po-list-view').style.display = 'none';
  document.getElementById('po-detail-view').style.display = 'block';
  setMsg('po-msg', '');
  renderPODetail();
}

function renderPODetail() {
  const po = currentPO;
  const cur = esc(po.cur ?? '');
  const draft = po.stat === 'DRAFT';
  const open = ['SENT', 'PARTIAL'].includes(po.stat);
  const minFlag = po.fmin
    ? ` <span class="flag flag-min" title="Supplier minimum ${cur} ${num(po.minv, 2)}">below minimum ${cur} ${num(po.minv, 2)}</span>`
    : '';
  const ovrFlag = po.fovr ? ` <span class="flag flag-min">sent below minimum${po.note ? ': ' + esc(po.note) : ''}</span>` : '';
  document.getElementById('po-head').innerHTML =
    `<b style="font-size:20px;">${esc(po.num ?? ("PO " + po.id))}</b> · ${statBadge(po.stat)}${poTypeBadge(po.otyp)}` +
    `${po.supplier_active ? '' : ' <span class="flag flag-off">supplier inactive</span>'}<br>` +
    `Supplier <b>${esc(po.supplier)} — ${esc(po.supplier_name)}</b> · Company ${esc(po.own_name)}<br>` +
    `Created ${esc(po.dcrea)}${po.dsent ? ' · Sent ' + esc(utcLocal(po.dsent)) : ''} · Total <b>${cur} ${num(po.total, 2)}</b>` +
    (po.total_fees ? ` <span class="hint" style="margin:0;">(goods ${num(po.total_goods, 2)} + fees ${num(po.total_fees, 2)})</span>` : '') +
    `${minFlag}${ovrFlag}` +
    `<br><b>Department</b>${depHeadSelect('orh', po.id, po.dep_code, po.own_code, can('PO', 2) && po.stat !== 'CANCELLED', 'reloadPODetail')}`;

  const btns = [`<button class="act-btn" onclick="showPOList()">&#8592; List</button>`,
                (po.stat === 'DRAFT'
                  ? `<button class="act-btn" onclick="printDoc('/print/po/${po.id}')" title="Printed as a check copy: not valid for ordering">Print check copy</button>`
                  : `<button class="act-btn" onclick="printDoc('/print/po/${po.id}')">Print / PDF</button>`)];
  if (draft) btns.push(`<button class="act-btn primary" onclick="poAction('send')">Mark as sent</button>`);
  if (draft && can('PO', 2)) btns.push(po.otyp === 'E'
    ? `<button class="act-btn" onclick="setPOType('S')" title="Normal restocking">Make it a stock order</button>`
    : `<button class="act-btn" onclick="setPOType('E')" title="A customer is waiting: no minimum order value">Make it an emergency order</button>`);
  if (po.stat === 'SENT' && !po.has_receipt) btns.push(`<button class="act-btn" onclick="poAction('reopen')">Back to draft</button>`);
  if ((draft || po.stat === 'SENT') && !po.has_receipt) btns.push(`<button class="act-btn" onclick="if (armed(this)) poAction('cancel')">Cancel PO</button>`);
  document.getElementById('po-actions').innerHTML = btns.join('');

  const locs = ownLocations(po.own_code);
  if (!renderPODetail.prjLoaded) { renderPODetail.prjLoaded = true; loadOpenProjects().then(() => currentPO && renderPODetail()); }
  const prjOn = can('PO', 2) && po.stat !== 'CANCELLED';
  const pps = document.getElementById('pl-prj'), keepPrj = pps.value;
  pps.innerHTML = prjOptions(keepPrj, null);
  pps.value = keepPrj && [...pps.options].some(op => op.value === keepPrj) ? keepPrj : '';
  renderPODetail.prjCell = l => prjLineSelect(l.prj_num, null, `setPOLinePrj(${l.line}, this.value)`, prjOn)
    + (l.ltyp !== 'T' ? depLineSelect('orl', l.id, l.dep_code, po.own_code, prjOn && depsFor(po.own_code).length > 1, 'reloadPODetail') : '')
    + (l.rnt_num ? ` <a href="#" class="flag flag-price" onclick="goToRentals('${esc(l.rnt_num)}'); return false;" title="Equipment rental">${esc(l.rnt_num)}</a>` : '')
    + (l.rmo_num ? ` <span class="flag flag-over" title="Charged to this MO">${esc(l.rmo_num)}</span>` : '');
  const tbody = document.getElementById('po-lines-tbody');
  if (!po.lines.length) {
    tbody.innerHTML = '<tr><td colspan="13" class="empty-msg">No line yet — add one below.</td></tr>';
  } else {
    tbody.innerHTML = po.lines.map(l => {
      if (l.ltyp === 'F' || l.ltyp === 'T') return extraPOLine(l, draft, cur);
      const inp = (field, value, type, width) =>
        `<input class="cell-input edit${type === 'number' ? ' num' : ''}" type="${type}" style="width:${width};"
                value="${value ?? ''}" ${type === 'number' ? 'min="0" step="any"' : ''}
                onchange="editPOLine(${l.line}, '${field}', this.value)">`;
      const locCell = draft
        ? `<select class="cell-input edit" onchange="editPOLine(${l.line}, 'loc_id', this.value)">` +
          locs.map(x => `<option value="${x.id}" ${x.id === l.loc ? 'selected' : ''}>${esc(x.full)} — ${esc(x.name)}</option>`).join('') + '</select>'
        : `${esc(l.loc_full)} — ${esc(l.loc_name)}`;
      const flags = [
        l.fprice ? `<span class="flag flag-price" title="Supplier price ${cur} ${num(l.psu_price, 4)}">≠ supplier price</span>` : '',
        l.fshrt ? '<span class="flag flag-short">closed short</span>' : '',
      ].join('');
      const qtyFlag = l.fmult
        ? `<span class="flag flag-price" title="${esc(l.supplier_ref ? l.supplier_ref + ': ' : '')}minimum ${l.moq ?? '—'}, multiple of ${l.mult ?? '—'} — the supplier sells ${l.qty_fit}">not a sellable qty</span>`
        : '';
      const dateFlags = (l.fover ? '<span class="flag flag-over">overdue</span>' : '') + (l.flate ? '<span class="flag flag-late">late</span>' : '') +
        (l.fhold ? `<span class="flag flag-hold" title="${esc(l.hold ?? '')}">on hold</span>` : '');
      let action = '';
      if (draft) action = `<button class="act-btn small" onclick="if (armed(this)) deletePOLine(${l.line})">Delete</button>`;
      else if (open && l.qty_open > 0) {
        action = (l.fhold
          ? `<button class="act-btn small" title="Release: can be received again" onclick="editPOLine(${l.line}, 'fhold', 0)">Release</button>`
          : `<button class="act-btn small" title="Still expected but blocked: not receivable until released" onclick="holdPOLine(${l.line})">Hold</button>`) +
          ` <button class="act-btn small" title="Nothing more expected: release the open qty back to reorder" onclick="if (armed(this)) editPOLine(${l.line}, 'fshrt', 1)">Close short</button>`;
      }
      return `
      <tr>
        <td>${l.line}</td>
        <td>P</td>
        <td>${esc(l.sku)}</td>
        <td>${esc(l.name)}${pegFlag(l)}${renderPODetail.prjCell(l)}${l.fhold ? `<div style="font-size:12px; color:#5e35b1;">Hold: ${l.hold ? esc(l.hold) : '<i>no reason given</i>'}</div>` : ''}</td>
        <td>${locCell}</td>
        ${l.puni ? `
        <td class="num nowrap">${draft ? inp('pqty', l.pqty, 'number', '70px') : qtyFmt(l.pqty)} ${esc(l.puni)}${qtyFlag}
          <div class="hint" style="margin:0;">= ${qtyFmt(l.qty)} ${esc(l.uni ?? '')} (${esc(l.pack)})</div></td>
        <td class="num nowrap">${draft ? inp('pprc', l.pprc, 'number', '90px') : cur + num(l.pprc, 4)} / ${esc(l.puni)} ${flags}
          <div class="hint" style="margin:0;">${num(l.price, 4)} / ${esc(l.uni ?? 'unit')}</div></td>` : `
        <td class="num nowrap">${draft ? inp('qty', l.qty, 'number', '80px') : qtyFmt(l.qty)}${qtyFlag}</td>
        <td class="num nowrap">${draft ? inp('price', l.price, 'number', '100px') : cur + num(l.price, 4)} ${flags}</td>`}
        <td class="num">${cur} ${num(l.amt, 2)}</td>
        <td class="nowrap">${(draft || open) && !l.fshrt ? inp('dexp', l.dexp, 'date', '122px') : esc(l.dexp)}${dateFlags}</td>
        <td class="nowrap">${draft ? inp('dneed', l.dneed, 'date', '122px') : esc(l.dneed)}</td>
        <td class="num">${qtyFmt(l.qty_rcv)}${l.qty_transit ? `<div><span class="flag flag-late" title="Invoiced in advance, on its way — not arrived yet">${qtyFmt(l.qty_transit)} in transit</span></div>` : ''}</td>
        <td class="num">${qtyFmt(l.qty_open)}</td>
        <td>${action}</td>
      </tr>`;
    }).join('');
  }

  const canAdd = draft || open;
  document.getElementById('po-addline').style.display = canAdd ? 'flex' : 'none';
  document.getElementById('pl-loc').innerHTML =
    locs.map(x => `<option value="${x.id}">${esc(x.full)} — ${esc(x.name)}</option>`).join('');
  setHomeLoc('pl-loc');
  renderFiles('po-files', 'PUR', po.num, po.stat !== 'DRAFT' ? { kind: 'PO', id: po.id } : null);
}

function extraPOLine(l, draft, cur) {
  const F = l.ltyp === 'F';
  const inp = (field, value, type, width) =>
    `<input class="cell-input edit${type === 'number' ? ' num' : ''}" type="${type}" style="width:${width};"
            value="${esc(value ?? '')}" onchange="editPOLine(${l.line}, '${field}', this.value)">`;
  return `
      <tr>
        <td>${l.line}</td>
        <td>${esc(l.ltyp)}</td>
        <td>${F ? esc(l.fee ?? '') : ''}</td>
        <td${F ? '' : ' colspan="5"'}>${draft ? inp('txt', l.name, 'text', F ? '130px' : '100%') : (F ? esc(l.name) : `<i>${esc(l.name)}</i>`)}${F ? renderPODetail.prjCell(l) : ''}</td>
        ${F ? `<td></td>
        <td class="num">${draft ? inp('qty', l.qty, 'number', '70px') : qtyFmt(l.qty)}</td>
        <td class="num">${draft ? inp('price', l.price, 'number', '100px') : cur + ' ' + num(l.price, 2)}</td>
        <td class="num">${cur} ${num(l.amt, 2)}</td>` : ''}
        <td></td><td></td><td></td><td></td>
        <td>${draft ? `<button class="act-btn small" onclick="if (armed(this)) deletePOLine(${l.line})">Delete</button>` : ''}</td>
      </tr>`;
}

let poFeeTypes = [];
async function onPOLineType() {
  const t = document.getElementById('pl-type').value;
  document.querySelectorAll('#po-addline .small-input').forEach(el => {
    if (el.id === 'pl-type') return;
    el.style.display = el.classList.contains('pl-' + t) ? '' : 'none';
  });
  if (t === 'F') {
    if (!poFeeTypes.length) { try { poFeeTypes = await api('/codes/orl.fee'); } catch (e) { poFeeTypes = []; } }
    document.getElementById('pl-fee').innerHTML = poFeeTypes.map(f =>
      `<option value="${esc(f.code)}">${esc(f.code)} — ${esc(f.name)}</option>`).join('');
    if (!document.getElementById('pl-qty').value) document.getElementById('pl-qty').value = 1;
  }
  document.getElementById('pl-price').placeholder = t === 'F' ? 'Amount' : 'Price (blank = supplier price)';
  document.getElementById('pl-txt').placeholder = t === 'T' ? 'Text for the supplier' : 'Description (optional)';
}

async function editPOLine(line, field, value) {
  let v = value;
  if (['qty', 'price', 'pqty', 'pprc'].includes(field)) v = value === '' ? null : parseFloat(value);
  if (field === 'txt') v = value;
  if (field === 'loc_id' || field === 'fshrt') v = parseInt(value, 10);
  if (v === null) { setMsg('po-msg', 'Enter a value.', 'err'); renderPODetail(); return; }
  try {
    currentPO = await api(`/purchase-orders/${currentPO.id}/lines/${line}`, 'PATCH', { [field]: v });
    const done = { fshrt: `Line ${line} closed short — open qty released back to reorder.`,
                   fhold: `Line ${line} released — it can be received again.` };
    setMsg('po-msg', done[field] ?? 'Saved', 'ok');
  } catch (e) {
    setMsg('po-msg', esc(e.message), 'err');
  }
  renderPODetail();
}

// Hold: the reason is typed in the line's action cell (no browser prompt).
function holdPOLine(line) {
  const row = Array.from(document.querySelectorAll('#po-lines-tbody tr'))
    .find(tr => tr.firstElementChild && tr.firstElementChild.textContent.trim() === String(line));
  const cell = row.lastElementChild;
  cell.innerHTML = `<input class="cell-input edit" placeholder="Reason (optional)" style="width:150px;"
      onkeydown="if(event.key==='Enter') confirmHold(${line}, this.value); if(event.key==='Escape') renderPODetail();">
    <button class="act-btn small" onclick="confirmHold(${line}, this.previousElementSibling.value)">OK</button>
    <button class="act-btn small" onclick="renderPODetail()">✕</button>`;
  cell.querySelector('input').focus();
}

async function confirmHold(line, reason) {
  try {
    currentPO = await api(`/purchase-orders/${currentPO.id}/lines/${line}`, 'PATCH', { fhold: 1, hold: reason.trim() || null });
    setMsg('po-msg', `Line ${line} on hold — still counted as on order, not receivable until released.`, 'ok');
  } catch (e) {
    setMsg('po-msg', esc(e.message), 'err');
  }
  renderPODetail();
}

async function deletePOLine(line) {
  try {
    currentPO = await api(`/purchase-orders/${currentPO.id}/lines/${line}`, 'DELETE');
    setMsg('po-msg', `Line ${line} deleted.`, 'ok');
  } catch (e) {
    setMsg('po-msg', esc(e.message), 'err');
  }
  renderPODetail();
}

async function setPOLinePrj(line, prj) {
  try {
    currentPO = await api(`/purchase-orders/${currentPO.id}/lines/${line}`, 'PATCH', { prj });
    renderPODetail();
    setMsg('po-msg', prj ? `Line ${line} is now on ${esc(prj)}.` : `Line ${line} is off its project.`, 'ok');
  } catch (e) { setMsg('po-msg', esc(e.message), 'err'); renderPODetail(); }
}

function poImportList() {
  const po = currentPO;
  const loc_id = parseInt(document.getElementById('pl-loc').value, 10);
  openListImport({ target: 'PO', title: `Import a list into ${po.num ?? 'the draft PO'} — delivered to the location picked`,
    onAdd: async rows => {
      const r = await api(`/purchase-orders/${po.id}/lines/bulk`, 'POST', { loc_id, prj: document.getElementById('pl-prj').value || null,
        lines: rows.map(x => ({ sku: x.sku, qty: x.qty, price: x.price, dneed: x.dneed })) });
      currentPO = r.doc;
      renderPODetail();
      setMsg('po-msg', `${r.added} line(s) added from the list.`, 'ok');
      return listBulkResult(r);
    } });
}

async function addPOLine() {
  const t = document.getElementById('pl-type').value;
  if (t !== 'P') {
    const price = document.getElementById('pl-price').value.trim();
    const body = { ltyp: t, txt: document.getElementById('pl-txt').value.trim() || null,
                   prj: t === 'F' ? (document.getElementById('pl-prj').value || null) : null };
    if (t === 'F') {
      body.fee = document.getElementById('pl-fee').value;
      body.qty = parseFloat(document.getElementById('pl-qty').value) || 1;
      body.price = price === '' ? null : parseFloat(price);
    }
    try {
      currentPO = await api(`/purchase-orders/${currentPO.id}/lines`, 'POST', body);
      ['pl-qty', 'pl-price', 'pl-txt'].forEach(id => document.getElementById(id).value = '');
      setMsg('po-msg', t === 'F' ? 'Fee added.' : 'Text added.', 'ok');
      renderPODetail();
    } catch (e) { setMsg('po-msg', esc(e.message), 'err'); }
    return;
  }
  const sku = document.getElementById('pl-sku').value.trim();
  const loc_id = parseInt(document.getElementById('pl-loc').value, 10);
  const qty = parseFloat(document.getElementById('pl-qty').value);
  const price = document.getElementById('pl-price').value.trim();
  const dexp = document.getElementById('pl-dexp').value;
  if (!sku || !qty) { setMsg('po-msg', 'SKU and quantity are required.', 'err'); return; }
  try {
    currentPO = await api(`/purchase-orders/${currentPO.id}/lines`, 'POST',
      { sku, loc_id, qty, price: price === '' ? null : parseFloat(price), dexp: dexp || null,
        prj: document.getElementById('pl-prj').value || null });
    ['pl-sku', 'pl-qty', 'pl-price', 'pl-dexp'].forEach(id => document.getElementById(id).value = '');
    setMsg('po-msg', `${esc(sku)} added.`, 'ok');
    renderPODetail();
  } catch (e) {
    setMsg('po-msg', esc(e.message), 'err');
  }
}

// Sending below the supplier's minimum order value: refused, then allowed with a
// reason typed in the action bar (which is where a permission check will sit later).
function askOverride(msg) {
  document.getElementById('po-actions').innerHTML =
    `<input id="po-ovr-note" class="cell-input edit" style="width:280px;" placeholder="Reason for sending below the minimum"
            onkeydown="if(event.key==='Enter') poAction('send', true); if(event.key==='Escape') renderPODetail();">
     <button class="act-btn primary" onclick="poAction('send', true)">Send anyway</button>
     <button class="act-btn" onclick="renderPODetail()">Cancel</button>`;
  setMsg('po-msg', esc(msg), 'err');
  document.getElementById('po-ovr-note').focus();
}

async function poAction(action, override = false) {
  const noteEl = document.getElementById('po-ovr-note');
  const note = noteEl ? noteEl.value.trim() : null;
  try {
    currentPO = await api(`/purchase-orders/${currentPO.id}/action`, 'POST',
                          override ? { action, override: true, note } : { action });
    const done = { send: 'PO marked as sent — print it or save it as PDF for the supplier.',
                   cancel: 'PO cancelled.', reopen: 'PO back to draft.' };
    setMsg('po-msg', done[action], 'ok');
  } catch (e) {
    if (action === 'send' && e.message.includes('minimum order value')) { askOverride(e.message); return; }
    setMsg('po-msg', esc(e.message), 'err');
  }
  renderPODetail();
}
