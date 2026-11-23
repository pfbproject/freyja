// Freyja — lost sales (lostsales.py).
// Typed at the counter / on the phone (Parts > Lost sales, Sales > Lost sales),
// or recorded when a quotation is lost or an order line is closed short with
// a reason. "What to stock" lists what is lost again and again and not stocked.

let LOST_RSN = [];

async function ensureLostReasons() {
  if (LOST_RSN.length) return LOST_RSN;
  try { LOST_RSN = (await api('/codes/lsl.rsn')).filter(c => c.fact !== 0); } catch (e) { LOST_RSN = []; }
  return LOST_RSN;
}

function lostRsnOptions(blank) {
  return (blank ? `<option value="">${esc(blank)}</option>` : '') + LOST_RSN.map(c =>
    `<option value="${esc(c.code)}">${esc(c.name)}${Number(c.num) === 1 ? '' : ' (not demand)'}</option>`).join('');
}

async function ownWarehouseOptions(selectId, blank) {
  await ensureOwnLocTree();
  const sel = document.getElementById(selectId);
  sel.innerHTML = (blank ? `<option value="">${esc(blank)}</option>` : '') + ownLocTree.map(c =>
    c.locations.map(l => `<option value="${l.id}">${esc(l.full)} — ${esc(l.name)}</option>`).join('')).join('');
  if (!blank) setHomeLoc(selectId);
}

const LOST_SRC = { M: 'typed', Q: 'quotation', S: 'order short' };

function lostRow(l, withPart, delOk) {
  return `<tr>
    <td class="nowrap">${esc(l.dlost)}</td>
    ${withPart ? `<td>${l.sku ? `<a onclick="goToStockInquiry().then(() => selectPart(${esc(JSON.stringify(l.sku))}))"><b>${esc(l.sku)}</b></a>`
                              : `<i title="Not one of our parts — as asked for">${esc(l.ask)}</i>`}</td>
                 <td>${esc(l.part_name || '')}</td>` : ''}
    <td>${esc(l.loc_full)}</td>
    <td class="num">${qtyFmt(l.qty)} ${esc(l.uni || '')}</td>
    <td>${esc(l.customer || '')}${l.customer_name ? ` <span class="hint" style="margin:0;">${esc(l.customer_name)}</span>` : ''}</td>
    <td>${esc(l.rsn_name || l.rsn)}${l.fdem ? '' : ' <span class="flag flag-short" title="Not counted as demand">not demand</span>'}</td>
    <td class="nowrap">${esc(LOST_SRC[l.src] || l.src)}${l.doc_num ? ' ' + esc(l.doc_num) : ''}</td>
    <td class="num">${l.price !== null ? `${esc(l.cur || '')} ${num(l.value)}` : '—'}</td>
    ${withPart ? `<td>${esc(l.note || '')}</td>` : ''}
    <td>${esc(l.cre_code || '')}</td>
    <td>${delOk ? `<button class="act-btn small" title="Typed by mistake" onclick="if (armed(this)) lostDelete(${l.id})">Delete</button>` : ''}</td></tr>`;
}

// ─────────── Parts > Lost sales ───────────

async function loadPartLost(sku) {
  const tb = document.getElementById('lost-part-tbody');
  document.getElementById('lost-part-form').style.display = sku && can('SAL', 2) ? '' : 'none';
  setMsg('lost-part-msg', '');
  if (!sku) {
    tb.innerHTML = '<tr><td colspan="9" class="empty-msg">Look up a part first.</td></tr>';
    document.getElementById('lost-part-sum').innerHTML = '';
    return;
  }
  if (!can('PAR', 1)) return;
  await ensureLostReasons();
  if (document.getElementById('lpf-loc').options.length === 0) await ownWarehouseOptions('lpf-loc');
  const rs = document.getElementById('lpf-rsn');
  if (!rs.options.length) rs.innerHTML = lostRsnOptions();
  if (typeof ensureCustomerList === 'function') ensureCustomerList();
  let r;
  try { r = await api(`/parts/${enc(sku)}/lost-sales`); } catch (e) { setMsg('lost-part-msg', esc(e.message), 'err'); return; }
  document.getElementById('lost-part-sum').innerHTML = r.per_loc.length
    ? 'Last 12 months: ' + r.per_loc.map(p => `<b>${esc(p.loc_full)}</b> lost ${p.times} time(s), ${qtyFmt(p.qty)} asked` +
        (p.qdem !== p.qty ? ` (${qtyFmt(p.qdem)} real demand)` : '') +
        (p.stocked ? '' : ' — <span class="flag flag-late">not stocked there</span>')).join(' · ')
    : 'No lost sale over the last 12 months.';
  const del = can('SAL', 3);
  tb.innerHTML = r.lines.map(l => lostRow(l, false, del)).join('')
    || '<tr><td colspan="9" class="empty-msg">Nothing lost.</td></tr>';
}

async function lostFromPart() {
  if (!currentSku) return;
  const v = id => document.getElementById(id).value;
  try {
    await api('/lost-sales', 'POST', { sku: currentSku, qty: parseFloat(v('lpf-qty')) || 0, loc_id: Number(v('lpf-loc')),
      customer: v('lpf-cus').trim() || null, rsn: v('lpf-rsn'), note: v('lpf-note').trim() || null });
    ['lpf-cus', 'lpf-note'].forEach(id => document.getElementById(id).value = '');
    document.getElementById('lpf-qty').value = 1;
    await loadPartLost(currentSku);
    setMsg('lost-part-msg', 'Lost sale recorded.', 'ok');
  } catch (e) { setMsg('lost-part-msg', esc(e.message), 'err'); }
}

// ─────────── Sales > Lost sales ───────────

async function goToLostSales() {
  showScreen('screen-lost');
  await Promise.all([ensureLostReasons(), ensureCustomerList()]);
  document.querySelectorAll('.lost-w').forEach(e => e.style.display = can('SAL', 2) ? '' : 'none');
  if (!document.getElementById('ln-loc').options.length) {
    await ownWarehouseOptions('ln-loc');
    await ownWarehouseOptions('lf-loc', 'All warehouses');
    await ownWarehouseOptions('ls-loc', 'All warehouses');
    document.getElementById('ln-rsn').innerHTML = lostRsnOptions();
    document.getElementById('lf-rsn').innerHTML = lostRsnOptions('Any reason');
    const d = new Date(); d.setDate(d.getDate() - 90);
    document.getElementById('lf-dfrom').value = d.toISOString().slice(0, 10);
  }
  lostTab('list');
}

function lostTab(t) {
  ['list', 'sum'].forEach(n => {
    document.getElementById('lost-tab-btn-' + n).classList.toggle('active', n === t);
    document.getElementById('lost-tab-' + n).style.display = n === t ? '' : 'none';
  });
  setMsg('lost-msg', '');
  if (t === 'list') lostList(); else lostSummary();
}

async function lostList() {
  const v = id => document.getElementById(id).value.trim();
  const p = new URLSearchParams();
  [['dfrom', 'lf-dfrom'], ['dto', 'lf-dto'], ['loc_id', 'lf-loc'], ['sku', 'lf-sku'], ['customer', 'lf-cus'],
   ['rsn', 'lf-rsn'], ['src', 'lf-src']].forEach(([k, id]) => { if (v(id)) p.set(k, v(id)); });
  try {
    const r = await api(`/lost-sales?${p}`);
    const del = can('SAL', 3);
    document.getElementById('lost-tbody').innerHTML = r.lines.map(l => lostRow(l, true, del)).join('')
      || '<tr><td colspan="12" class="empty-msg">No lost sale.</td></tr>';
    document.getElementById('lost-total').innerHTML = r.count
      ? `${r.count} line(s) · ${qtyFmt(r.qty)} units · value ${num(r.value)}` : '';
  } catch (e) { setMsg('lost-msg', esc(e.message), 'err'); }
}

async function lostCreate() {
  const v = id => document.getElementById(id).value.trim();
  if (!v('ln-sku')) { setMsg('lost-msg', 'Type the part number, or what the customer asked for.', 'err'); return; }
  try {
    const r = await api('/lost-sales', 'POST', { sku: v('ln-sku'), qty: parseFloat(v('ln-qty')) || 0, loc_id: Number(v('ln-loc')),
      customer: v('ln-cus') || null, rsn: v('ln-rsn'), note: v('ln-note') || null });
    ['ln-sku', 'ln-cus', 'ln-note'].forEach(id => document.getElementById(id).value = '');
    document.getElementById('ln-qty').value = 1;
    await lostList();
    setMsg('lost-msg', r.sku ? `Lost sale of ${esc(r.sku)} recorded.`
      : `Recorded as asked for — <b>${esc(r.ask)}</b> is not one of our parts.`, 'ok');
  } catch (e) { setMsg('lost-msg', esc(e.message), 'err'); }
}

async function lostDelete(id) {
  try {
    await api(`/lost-sales/${id}`, 'DELETE');
    if (document.getElementById('screen-lost').classList.contains('active')) await lostList();
    else await loadPartLost(currentSku);
  } catch (e) { setMsg('lost-msg', esc(e.message), 'err'); }
}

async function lostSummary() {
  const v = id => document.getElementById(id).value.trim();
  const p = new URLSearchParams({ days: v('ls-days') || '365', min_times: v('ls-min') || '3' });
  if (v('ls-loc')) p.set('loc_id', v('ls-loc'));
  try {
    const r = await api(`/lost-sales/summary?${p}`);
    const only = document.getElementById('ls-only').checked;
    const lines = only ? r.lines.filter(l => l.suggest) : r.lines;
    document.getElementById('lost-sum-tbody').innerHTML = lines.map(l => `<tr>
        <td>${l.known ? `<a onclick="goToStockInquiry().then(() => selectPart(${esc(JSON.stringify(l.sku))}))"><b>${esc(l.what)}</b></a>`
                      : `<i>${esc(l.what)}</i> <span class="flag flag-short" title="Not one of our parts">new</span>`}</td>
        <td>${esc(l.part_name || '')}</td><td>${esc(l.loc_full)}</td>
        <td class="num"><b>${l.times}</b></td><td class="num">${qtyFmt(l.qty)}</td><td class="num">${qtyFmt(l.qdem)}</td>
        <td class="num">${l.customers}</td><td class="num">${num(l.value)}</td><td>${esc(l.reasons || '')}</td>
        <td class="nowrap">${esc(l.dlast)}</td>
        <td>${l.stocked ? 'yes' + (l.rule ? ` (rule ${l.rule})` : '') : 'no'}</td>
        <td>${l.suggest ? '<span class="flag flag-cheap">stock it?</span>' : ''}</td></tr>`).join('')
      || '<tr><td colspan="12" class="empty-msg">Nothing lost over the period.</td></tr>';
    setMsg('lost-msg', r.to_stock ? `${r.to_stock} part(s) lost ${r.min_times} times or more and not stocked where they were asked for.` : '');
  } catch (e) { setMsg('lost-msg', esc(e.message), 'err'); }
}

// ─────────── Sales: a quotation lost, a line closed short — why? ───────────

async function saleLostAsk(action) {
  await ensureLostReasons();
  const what = action === 'reject' ? 'Rejected' : 'Expired';
  const def = action === 'expire' ? 'QX' : '';
  setMsg('sal-msg', `${what} — why was it lost? <select id="sal-lost-rsn" class="small-input">` +
    lostRsnOptions('not a lost sale (record nothing)') + `</select>
    <input id="sal-lost-note" class="small-input" placeholder="note (optional)" style="width:200px;">
    <button class="act-btn small primary" onclick="saleLostGo('${action}')">${what}</button>
    <button class="act-btn small" onclick="setMsg('sal-msg', '')">Cancel</button>`, 'warn');
  if (def && LOST_RSN.some(c => c.code === def)) document.getElementById('sal-lost-rsn').value = def;
}

async function saleLostGo(action) {
  const rsn = document.getElementById('sal-lost-rsn').value;
  const note = document.getElementById('sal-lost-note').value.trim() || null;
  try {
    currentSale = await api(`/sales/${currentSale.id}/action`, 'POST', { action, lost_rsn: rsn || null, lost_note: note });
    renderSale();
    setMsg('sal-msg', rsn ? 'Done — its lines are in the lost sales.' : 'Done.', 'ok');
  } catch (e) { setMsg('sal-msg', esc(e.message), 'err'); }
}

async function closeShortAsk(line) {
  await ensureLostReasons();
  const l = currentSale.lines.find(x => x.line === line);
  setMsg('sal-msg', `Close line ${line} (${esc(l ? l.sku : '')}, ${qtyFmt(l ? l.qty_open : 0)} still owed) — lost because
    <select id="sal-short-rsn" class="small-input">${lostRsnOptions('not a lost sale (record nothing)')}</select>
    <button class="act-btn small primary" onclick="closeShortGo(${line})">Close short</button>
    <button class="act-btn small" onclick="setMsg('sal-msg', '')">Cancel</button>`, 'warn');
}

async function closeShortGo(line) {
  const rsn = document.getElementById('sal-short-rsn').value;
  try {
    currentSale = await api(`/sales/${currentSale.id}/lines/${line}`, 'PATCH', { fshrt: 1, lost_rsn: rsn || null });
    renderSale();
    setMsg('sal-msg', 'Line closed short — it is no longer owed to the customer.' + (rsn ? ' Recorded as a lost sale.' : ''), 'ok');
  } catch (e) { setMsg('sal-msg', esc(e.message), 'err'); }
}
