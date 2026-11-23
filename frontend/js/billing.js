// Freyja — customer invoices and credit notes.
// Made from the deliveries: one (Invoice button on the delivery) or several of
// a customer ticked in "To invoice". This screen lists them, shows one, prints
// it and can cancel an invoice with a credit note.

let cinvList = [];

async function goToCustomerInvoices(focusId, tab, customer) {
  showScreen('screen-cinv');
  await ensureCustomerList();
  if (tab === 'todo') {
    document.getElementById('todo-cus').value = customer || '';
    switchCinvTab('todo');
    return;
  }
  switchCinvTab('docs');
  await loadCustomerInvoices();
  if (focusId) await openCustomerInvoice(focusId);
}

// ── To invoice: the deliveries not invoiced yet ──

let todoList = [];

async function loadToInvoice() {
  const c = document.getElementById('todo-cus').value.trim().toUpperCase();
  try { todoList = await api(`/deliveries-to-invoice${c ? '?customer=' + encodeURIComponent(c) : ''}`); }
  catch (e) { todoList = []; setMsg('todo-msg', esc(e.message), 'err'); }
  document.getElementById('todo-tbody').innerHTML = todoList.length ? todoList.map(d => `
    <tr>
      <td><input type="checkbox" class="todo-chk" value="${d.id}" data-trd="${esc(d.trd_code)}" onchange="onTodoTick(this)"></td>
      <td><span class="link" onclick="goToDeliveries().then(() => openDelivery(${d.id}))"><b>${esc(d.num)}</b></span></td>
      <td>${esc(d.ddoc)}</td>
      <td>${lightDot(d.cst)} ${esc(d.trd_code)} — ${esc(d.trd_name)}</td>
      <td>${esc(d.orders.join(', '))}</td>
      <td class="num">${d.nlines}</td>
      <td class="num"><b>${num(d.amount)}</b></td>
      <td>${esc(d.cur ?? '')}</td>
      <td>${esc(d.vreg)}</td>
    </tr>`).join('') : '<tr><td colspan="9" class="empty-msg">Nothing to invoice — every delivery is invoiced.</td></tr>';
  onTodoTick();
}

function onTodoTick(chk) {
  // One invoice = one customer: ticking a delivery of another customer starts over.
  if (chk && chk.checked) document.querySelectorAll('.todo-chk:checked').forEach(c => {
    if (c !== chk && c.dataset.trd !== chk.dataset.trd) c.checked = false;
  });
  const ids = [...document.querySelectorAll('.todo-chk:checked')].map(c => Number(c.value));
  const sel = todoList.filter(d => ids.includes(d.id));
  const tot = sel.reduce((a, d) => a + d.amount, 0);
  document.getElementById('todo-sel').innerHTML = sel.length
    ? `${sel.length} deliver${sel.length > 1 ? 'ies' : 'y'} · <b>${esc(sel[0].cur ?? '')} ${num(tot)}</b> excl. VAT + fees not invoiced yet` : '';
  document.getElementById('todo-btn').disabled = !sel.length || !can('SAL', 2);
}

async function invoiceSelected() {
  const ids = [...document.querySelectorAll('.todo-chk:checked')].map(c => Number(c.value));
  if (!ids.length) return;
  await invoiceDeliveries(ids, 'todo-msg');
  await loadToInvoice();
}

async function invoiceDeliveries(ids, msgId) {
  try {
    const inv = await api('/deliveries/invoice', 'POST', { ids });
    setMsg(msgId, `Invoice <b>${esc(inv.num)}</b> created — ${esc(inv.cur ?? '')} ${num(inv.total_gross)} incl. VAT. ` +
      `<button class="act-btn" onclick="printDoc('/print/invoice/${inv.id}')">Print</button> ` +
      `<button class="act-btn" onclick="goToCustomerInvoices(${inv.id})">Open</button>`, 'ok');
    return inv;
  } catch (e) { setMsg(msgId, esc(e.message), 'err'); return null; }
}

async function loadCustomerInvoices() {
  const q = new URLSearchParams();
  const t = document.getElementById('cinv-type').value;
  const c = document.getElementById('cinv-cus').value.trim();
  if (t) q.set('type', t);
  if (c) q.set('customer', c.toUpperCase());
  const pd = document.getElementById('cinv-paid').value;
  if (pd) q.set('paid', pd);
  try { cinvList = await api(`/customer-invoices?${q}`); }
  catch (e) { cinvList = []; setMsg('cinv-msg', esc(e.message), 'err'); }
  const today = todayIso();
  document.getElementById('cinv-tbody').innerHTML = cinvList.length ? cinvList.map(i => `
    <tr onclick="openCustomerInvoice(${i.id})" style="cursor:pointer;">
      <td><b>${esc(i.num)}</b></td>
      <td>${i.type === 'CU' ? 'Invoice' : 'Credit note'}</td>
      <td>${esc(i.ddoc ?? '')}</td>
      <td>${esc(i.ddue ?? '')}</td>
      <td>${lightDot(i.cst)} ${esc(i.trd_code)} — ${esc(i.trd_name)}</td>
      <td>${esc(i.so_num ?? '')}</td>
      <td>${esc(i.dl_nums ?? '')}</td>
      <td class="num">${i.type === 'CC' ? '-' : ''}${num(i.amt)}</td>
      <td class="num">${i.type === 'CC' ? '-' : ''}${num(i.total_vat)}</td>
      <td class="num"><b>${i.type === 'CC' ? '-' : ''}${num(i.total_gross)}</b></td>
      <td>${esc(i.cur ?? '')}</td>
      <td>${paidCell(i, today)}</td>
    </tr>`).join('') : '<tr><td colspan="12" class="empty-msg">No customer invoice yet.</td></tr>';
}

async function openCustomerInvoice(id) {
  let d;
  try { d = await api(`/customer-invoices/${id}`); }
  catch (e) { setMsg('cinv-msg', esc(e.message), 'err'); return; }
  const cc = d.type === 'CC';
  const cur = esc(d.cur ?? '');
  const acts = [`<button class="act-btn" onclick="printDoc('/print/invoice/${d.id}')">Print / PDF</button>`];
  if (!cc && !d.credited_by && can('SAL', 3))
    acts.push(`<button class="act-btn" onclick="if (armed(this)) creditWholeInvoice(${d.id})">Credit this invoice</button>`);
  if (d.orh) acts.push(`<button class="act-btn" onclick="goToSalesOrders().then(() => openSale(${d.orh}))">Open ${esc(d.so_num)}</button>`);
  const multi = (d.dl_nums || '').includes(',') || (d.so_num || '').includes(',');
  const paidBox = d.fpay
    ? `<span class="flag" style="background:#d7ecd9; color:#1e5b23;">${cc ? 'Settled' : 'Paid'} ${esc(d.dpay ?? '')}${d.pref ? ' · ' + esc(d.pref) : ''}${d.pusr_code ? ' · by ' + esc(d.pusr_code) : ''}</span>` +
      (can('SAL', 2) ? ` <button class="act-btn small" onclick="setPaid(${d.id}, false)">Undo</button>` : '')
    : (can('SAL', 2) ? `<input id="cinv-pref" class="small-input" placeholder="payment ref (optional)" style="width:180px;">
         <input id="cinv-dpay" type="date" class="small-input" value="${todayIso()}">
         <button class="act-btn primary" onclick="setPaid(${d.id}, true)">Tick as ${cc ? 'settled' : 'paid'}</button>`
       : '<span class="hint" style="margin:0;">not paid</span>');
  document.getElementById('cinv-detail').innerHTML = `
    <div class="field-row" style="justify-content:space-between; align-items:center;">
      <h3 style="margin:0;">${cc ? 'Credit note' : 'Invoice'} ${esc(d.num)} — ${esc(d.trd_name)}</h3>
      <span>${acts.join(' ')}</span>
    </div>
    <div class="hint" style="margin:4px 0 8px;">
      ${esc(d.ddoc)}${d.ddue ? ' · due ' + esc(d.ddue) : ''}${d.so_num ? ' · order ' + esc(d.so_num) : ''}
      ${d.dl_nums ? ' · deliver' + (d.dl_nums.includes(',') ? 'ies ' : 'y ') + esc(d.dl_nums) : ''}
      ${d.ref ? ' · their ref ' + esc(d.ref) : ''}${d.src_num ? ' · cancels ' + esc(d.src_num) : ''}
      ${d.rmv_num ? ' · return ' + esc(d.rmv_num) : ''}${d.credited_by ? ' · <b>credited by ' + esc(d.credited_by) + '</b>' : ''}
    </div>
    <div class="totals-row" style="justify-content:flex-start; gap:8px; align-items:center; margin:0 0 8px;">${paidBox}</div>
    <table class="stock-table">
      <thead><tr><th>#</th><th>Type</th><th>Ref</th><th>Description</th><th>Qty</th><th>Price</th>
                 <th>Disc. %</th><th>VAT</th><th>Amount</th></tr></thead>
      <tbody>${d.lines.map(l => `
        <tr><td>${l.line}</td><td>${esc(l.ltyp ?? '')}</td><td>${esc(l.sku ?? '')}</td><td>${esc(l.txt ?? '')}${multi && (l.dl_num || l.so_num) ? ' <span class="hint" style="margin:0;">· ' + esc(l.dl_num || l.so_num) + '</span>' : ''}</td>
          <td class="num">${l.ltyp === 'D' ? '' : qtyFmt(l.qty) + ' ' + esc(l.uni ?? '')}</td>
          <td class="num">${l.ltyp === 'D' ? '' : num(l.price)}</td>
          <td class="num">${l.disc ? num(l.disc) : ''}</td>
          <td class="num">${l.ltyp === 'D' ? '' : (l.vrat ?? 0) + '%'}</td>
          <td class="num">${num(l.amount)}</td></tr>`).join('')}</tbody>
    </table>
    <div class="totals-row">
      <span></span>
      <span style="text-align:right;">Total excl. VAT <b>${cur} ${num(d.total_net)}</b><br>
        ${(d.vat_lines || []).map(v => `<span class="hint" style="margin:0;">VAT ${v.rate}% on ${num(v.base)}: ${num(v.vat)}</span>`).join('<br>')}
        <br><b style="font-size:17px;">${cc ? 'Credited' : 'Total'} incl. VAT ${cur} ${num(d.total_gross)}</b></span>
    </div>`;
  document.getElementById('cinv-detail').scrollIntoView({ behavior: 'smooth', block: 'start' });
}

async function creditWholeInvoice(id) {
  try {
    const cc = await api(`/customer-invoices/${id}/credit`, 'POST');
    await loadCustomerInvoices();
    await openCustomerInvoice(cc.id);
    setMsg('cinv-msg', `Credit note ${esc(cc.num)} created — the order lines can be invoiced again.`, 'ok');
  } catch (e) { setMsg('cinv-msg', esc(e.message), 'err'); }
}

// ── On the sales order: what is left to invoice / credit, and the documents made ──

async function renderSaleBilling() {
  // Invoices are made from the deliveries; the order only says where it stands
  // and leads there. Fees alone (a service order) are invoiced from here.
  const o = currentSale;
  const box = document.getElementById('sal-billing');
  if (!box) return;
  if (!o || o.type !== 'SO' || ['DRAFT', 'CANCELLED'].includes(o.stat)) { box.innerHTML = ''; return; }
  let b;
  try { b = await api(`/sales/${o.id}/billing`); } catch (e) { box.innerHTML = ''; return; }
  const cur = esc(o.cur ?? '');
  const parts = [];
  if (b.deliveries.length)
    parts.push(`delivered, not invoiced: <b>${cur} ${num(b.total_to_invoice)}</b> on ` +
      b.deliveries.map(d => `<span class="link" onclick="goToDeliveries().then(() => openDelivery(${d.id}))">${esc(d.num)}</span>`).join(', ') +
      ` <button class="act-btn" onclick="goToCustomerInvoices(null, 'todo', '${esc(o.trd_code ?? '')}')">Go to To invoice</button>`);
  if (can('SAL', 2) && b.fees_only)
    parts.push(`<button class="act-btn primary" onclick="invoiceSale()">Invoice the fees ${cur} ${num(b.total_to_invoice)}</button>`);
  if (can('SAL', 2) && b.to_credit.some(r => r.ltyp === 'P'))
    parts.push(`<button class="act-btn" onclick="creditSale()">Credit note ${cur} ${num(b.total_to_credit)}</button>`);
  box.innerHTML = `<div class="totals-row" style="justify-content:flex-start; gap:10px; align-items:center; flex-wrap:wrap;">
      <b>Invoicing:</b> ${parts.join(' ') || '<span class="hint" style="margin:0;">nothing to invoice right now</span>'}
      ${b.docs.length ? ' · ' + b.docs.map(d => `<span class="link" onclick="goToCustomerInvoices(${d.id})">${esc(d.num)}</span>`).join(' · ') : ''}
    </div>`;
}

async function invoiceSale() {
  try {
    const inv = await api(`/sales/${currentSale.id}/invoice`, 'POST');
    currentSale = await api(`/sales/${currentSale.id}`);
    renderSale();
    setMsg('sal-msg', `Invoice ${esc(inv.num)} created — ${esc(inv.cur ?? '')} ${num(inv.total_gross)} incl. VAT. ` +
      `<button class="act-btn" onclick="printDoc('/print/invoice/${inv.id}')">Print</button> ` +
      `<button class="act-btn" onclick="goToCustomerInvoices(${inv.id})">Open</button>`, 'ok');
  } catch (e) { setMsg('sal-msg', esc(e.message), 'err'); }
}

async function creditSale() {
  try {
    const cc = await api(`/sales/${currentSale.id}/credit`, 'POST');
    currentSale = await api(`/sales/${currentSale.id}`);
    renderSale();
    setMsg('sal-msg', `Credit note ${esc(cc.num)} created. ` +
      `<button class="act-btn" onclick="printDoc('/print/invoice/${cc.id}')">Print</button>`, 'ok');
  } catch (e) { setMsg('sal-msg', esc(e.message), 'err'); }
}


// ── Paid ──

function paidCell(i, today) {
  if (i.fpay) return `<span title="${esc((i.dpay ?? '') + (i.pref ? ' · ' + i.pref : ''))}" style="color:#1e6b1e; font-weight:600;">✓ ${esc(i.dpay ?? '')}</span>`;
  if (i.type === 'CU' && i.ddue && i.ddue < today) return '<span style="color:#d32f2f; font-weight:600;">overdue</span>';
  return '<span class="hint" style="margin:0;">no</span>';
}

async function setPaid(id, paid) {
  const body = { paid };
  if (paid) {
    body.pref = (document.getElementById('cinv-pref') || {}).value || null;
    body.dpay = (document.getElementById('cinv-dpay') || {}).value || null;
  }
  try {
    await api(`/invoices/${id}/paid`, 'POST', body);
    await loadCustomerInvoices();
    await openCustomerInvoice(id);
  } catch (e) { setMsg('cinv-msg', esc(e.message), 'err'); }
}

function exportInvoices(side) {
  printDoc(`/api/invoice-export?side=${side}`);
}

// ── Customers report ──

function switchCinvTab(t) {
  ['todo', 'docs', 'cus'].forEach(x => {
    document.getElementById(`cinv-tab-btn-${x}`).classList.toggle('active', t === x);
    document.getElementById(`cinv-tab-${x}`).style.display = t === x ? '' : 'none';
  });
  if (t === 'cus') loadReceivables();
  if (t === 'todo') loadToInvoice();
  if (t === 'docs') loadCustomerInvoices();
}

async function loadReceivables() {
  let d;
  try { d = await api(`/receivables${document.getElementById('rcv-all').checked ? '?all=true' : ''}`); }
  catch (e) { setMsg('cinv-msg', esc(e.message), 'err'); return; }
  const names = { G: 'Green', O: 'Orange', R: 'Red' };
  document.getElementById('rcv-cus-tbody').innerHTML = d.customers.length ? d.customers.map(c => `
    <tr onclick="openParameters(); switchParamTab('company'); document.getElementById('param-ccode').value='${esc(c.code)}'; onCcodeBlur();" style="cursor:pointer;">
      <td>${lightDot(c.cst)} ${names[c.cst]}</td>
      <td><b>${esc(c.code)}</b> — ${esc(c.name)}</td>
      <td>${esc(c.cstr ?? '')}</td>
      <td class="num">${c.n_open}</td>
      <td class="num"><b>${num(c.owed)}</b></td>
      <td class="num" style="${c.overdue ? 'color:#d32f2f; font-weight:600;' : ''}">${num(c.overdue)}</td>
      <td>${esc(c.oldest_due ?? '')}</td>
      <td>${esc(c.terms ?? (c.pday ?? 30) + ' days')}</td>
    </tr>`).join('') : '<tr><td colspan="8" class="empty-msg">Nobody owes anything and nobody is orange or red.</td></tr>';
  document.getElementById('rcv-cus-total').innerHTML =
    `<span></span><span>Total owed <b>${num(d.total_owed)}</b> · overdue <b style="color:#d32f2f;">${num(d.total_overdue)}</b></span>`;
}
