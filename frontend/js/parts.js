// Freyja — Parts screen
// Part lookup, stock by location, part info, suppliers, open POs, reorder rules.

let lookupField = 'sku'; // 'sku' or 'name'
let selectedRows = new Set();
let stockRows = [];
let lastClickedIndex = null;
let currentUnit = '';
let currentSku = null;
let lastSavedLevel = '';

function switchTab(name) {
  ['stock', 'info', 'sup', 'po', 'so', 'res', 'buf', 'lot', 'mov', 'rpl', 'opt', 'spc', 'alt', 'lost', 'doc', 'hist'].forEach(n => {
    document.getElementById('tab-btn-' + n).classList.toggle('active', n === name);
    document.getElementById('tab-' + n).classList.toggle('active', n === name);
  });
  if (name === 'hist') loadHistory('sku', currentSku, 'parthist-tbody', 'parthist-msg');
  if (name === 'doc') renderFiles('part-files', 'PAR', currentSku);
  if (name === 'info' && currentSku) showPartPicture(currentSku);
  if (name === 'buf') loadPartBuffer(currentSku);
  if (name === 'lot') loadPartLots(currentSku);
  if (name === 'alt') loadAlternatives(currentSku);
  if (name === 'opt') loadOptions(currentSku);
  if (name === 'spc') loadSpecs(currentSku);
  if (name === 'lost') loadPartLost(currentSku);
}

function openLookup(field, prefill) {
  lookupField = field;
  document.getElementById('lookup-title').textContent =
    field === 'sku' ? 'Find a part by Part Number' : 'Find a part by Part Name';
  document.getElementById('lookup-input').value = prefill ?? '';
  document.getElementById('lookup-results').innerHTML = '<p class="empty-msg">Type a search and press Enter, or click Validate.</p>';
  document.getElementById('lookup-modal').classList.add('active');
  setTimeout(() => document.getElementById('lookup-input').focus(), 50);
}

function closeLookup() {
  document.getElementById('lookup-modal').classList.remove('active');
}

document.getElementById('lookup-input').addEventListener('keydown', (e) => {
  if (e.key === 'Enter') runLookupSearch();
});

// Shared by both the Enter key and the Validate button, so the two trigger
// the exact same search — no risk of them drifting apart.
async function runLookupSearch() {
  const q = document.getElementById('lookup-input').value.trim();
  if (!q) return;
  const data = await fetchPartMatches(lookupField, q);
  renderLookupResults(data);
}

// Central place that calls the search API with the (currently hardcoded)
// results cap. '*' wildcards are passed through as-is; plain text is
// auto-wrapped into a contains-search by the backend.
const SEARCH_PARAM_BY_FIELD = { sku: 'sku', name: 'name', secsku: 'secsku', brand: 'brand' };

async function fetchPartMatches(field, query) {
  const param = `${SEARCH_PARAM_BY_FIELD[field]}=${encodeURIComponent(query)}`;
  const res = await fetch(`${API}/parts/search?${param}&limit=${MAX_RESULTS}`);
  if (!res.ok) return { total: 0, results: [] };
  return res.json();
}

// Enter in the Part Number / Part Name header field itself (no more "?"
// button): a single match loads straight into the screen, no matches or
// several matches open the picker.
const SEARCH_INPUT_BY_FIELD = { sku: 'hdr-sku', name: 'hdr-name', secsku: 'hdr-secsku', brand: 'hdr-brand' };

async function searchFromHeader(field) {
  const input = document.getElementById(SEARCH_INPUT_BY_FIELD[field]);
  const q = input.value.trim();
  if (!q) return;
  const data = await fetchPartMatches(field, q);
  if (data.total === 1) {
    await selectPart(data.results[0].sku);
  } else {
    openLookup(field, q);
    renderLookupResults(data);
  }
}

function renderLookupResults(data) {
  const el = document.getElementById('lookup-results');
  const { total, results } = data;
  if (!total) {
    el.innerHTML = '<p class="empty-msg">No matching parts.</p>';
    return;
  }
  let html = '';
  if (total > results.length) {
    html += `<div class="match-note">${total} matches — showing ${results.length} (refine your search).</div>`;
  }
  html += '<table><thead><tr><th>SKU</th><th>Name</th><th>Brand</th><th>2nd PN</th><th>Description</th></tr></thead><tbody>';
  for (const p of results) {
    html += `<tr onclick='selectPart(${JSON.stringify(p.sku)})'>
      <td>${esc(p.sku)}${p.replaced_by ? ` <span class="flag flag-late" title="Replaced by ${esc(p.replaced_by)}">→ ${esc(p.replaced_by)}</span>` : ''}</td><td>${p.name}</td><td>${p.brand ?? ''}</td><td>${p.sku2 ?? ''}</td><td>${p.description ?? ''}</td>
    </tr>`;
  }
  html += '</tbody></table>';
  el.innerHTML = html;
}

async function selectPart(sku) {
  closeLookup();
  const partRes = await fetch(`${API}/parts/${encodeURIComponent(sku)}`);
  if (!partRes.ok) return;
  const part = await partRes.json();

  document.getElementById('hdr-sku').value = part.sku;
  document.getElementById('hdr-name').value = part.name;
  document.getElementById('hdr-brand').value = part.brand ?? '';
  document.getElementById('info-des').value = part.description ?? '';
  await ensurePartCodes();
  document.getElementById('info-uni').innerHTML = unitOptions(part.unit ?? '');
  document.getElementById('info-vcls').innerHTML = vatOptions(part.vcls ?? 'STD');
  document.getElementById('info-afam').innerHTML = afamOptions(part.afam || '');
  setPartType(part.ptyp, part.dsrc);
  setKitFields(part);
  document.getElementById('info-trk').value = part.trk || '';
  document.getElementById('info-wmon').value = part.wmon ?? '';
  document.getElementById('tab-btn-lot').style.display = part.trk ? '' : 'none';
  document.getElementById('info-lprc').value = part.lprc ?? '';
  setPartMode(`Editing ${part.sku}`, 'edit');
  if (typeof loadPartBarcodes === 'function') loadPartBarcodes(part.sku);
  document.getElementById('info-2sk').value = part.sku2 ?? '';
  document.getElementById('info-lvl').value = part.level ?? '';
  document.getElementById('info-ctg').value = part.category ?? '';
  document.getElementById('info-sku').value = part.sku;
  document.getElementById('info-name').value = part.name ?? '';
  await ensureBrands();
  document.getElementById('info-brd').innerHTML = brandOptions(part.brand ?? '');
  document.getElementById('info-sku').readOnly = true;   // the key of an existing part is fixed
  document.getElementById('part-save-btn').textContent = 'Save';
  document.getElementById('part-del-btn').style.display = can('PAR', 3) ? '' : 'none';
  setMsg('part-msg', '');
  currentUnit = part.unit ?? '';
  currentSku = part.sku;
  loadReplacements(part.sku);
  showPartPicture(part.sku);
  if (document.getElementById('tab-alt').classList.contains('active')) loadAlternatives(part.sku);
  if (document.getElementById('tab-opt').classList.contains('active')) loadOptions(part.sku);
  if (document.getElementById('tab-spc').classList.contains('active')) loadSpecs(part.sku);
  if (document.getElementById('tab-lost').classList.contains('active')) loadPartLost(part.sku);
  if (document.getElementById('tab-hist').classList.contains('active'))
    loadHistory('sku', part.sku, 'parthist-tbody', 'parthist-msg');
  lastSavedLevel = part.level ?? '';
  showResolvedSupplier(part.sku);
  showProposedPrice(part.sku);

  const stockRes = await fetch(`${API}/stock/${encodeURIComponent(sku)}`);
  const rawStockRows = stockRes.ok ? await stockRes.json() : [];
  let avail = [];
  try { avail = await api(`/parts/${enc(part.sku)}/availability`); } catch (e) { avail = []; }
  stockRows = groupByWarehouse(rawStockRows, avail);
  selectedRows.clear();
  lastClickedIndex = null;
  sortState = { col: null, dir: 1 };
  renderStockTable();
  document.getElementById('sup-msg').textContent = '';
  loadPartSuppliers(part.sku);
  loadPartPOs(part.sku);
  loadPartSOs(part.sku);
  document.getElementById('res-msg').textContent = '';
  loadPartRules(part.sku);
  loadPartMovements(part.sku);
}

// Level is editable on Parts info — saved to the database as soon as you
// leave the field (blur) or press Enter, only if the value actually changed.
async function saveLevel() {
  const input = document.getElementById('info-lvl');
  const status = document.getElementById('lvl-save-status');
  const newValue = input.value.trim();
  if (newValue === lastSavedLevel || !currentSku) return;

  status.textContent = 'Saving...';
  status.classList.add('show');
  try {
    const res = await fetch(`${API}/parts/${encodeURIComponent(currentSku)}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ level: newValue }),
    });
    if (!res.ok) throw new Error('save failed');
    lastSavedLevel = newValue;
    status.textContent = 'Saved';
  } catch (err) {
    status.textContent = 'Save failed';
  }
  setTimeout(() => status.classList.remove('show'), 1500);
}

// Collapse multiple bins for the same owner/location into one row.
// Qty and total value are summed; unit value shown is the weighted average
// (tval / qty) so it stays consistent even if bins carry different costs.
// Individual bin/qty breakdown is kept for a hover tooltip.
// A warehouse row counts as dead stock once its most recent bin movement is
// older than this many days.
const DEAD_STOCK_DAYS = 180;

const STS_NAMES = { OK: 'usable', DM: 'damaged', QT: 'quarantine', BL: 'blocked', IT: 'in transit' };

function groupByWarehouse(rawRows, avail = []) {
  const groups = new Map();
  const orderByLoc = Object.fromEntries(avail.map(a => [a.loc_id, a.onorder || 0]));
  for (const r of rawRows) {
    const key = `${r.own_code}|${r.loc_id}`;
    if (!groups.has(key)) {
      // Stock sitting at someone else's location (consignment, supplier)
      // shows who holds it next to the location name.
      const wname = r.holder_code !== r.own_code ? `${r.loc_name} (at ${r.holder_name})` : r.loc_name;
      groups.set(key, {
        key, cname: r.own_name, wname, ownCode: r.own_code, locId: r.loc_id, locFull: r.loc_full,
        currency: r.currency ?? '', qty: 0, allQty: 0, apart: 0, apartBy: {}, transit: 0, tval: 0, bins: [],
        lastActivity: null, dti: null, dto: null, ageDays: null,
      });
    }
    const g = groups.get(key);
    const sts = r.sts || 'OK';
    g.allQty += r.qty;
    g.tval += r.tval;
    if (sts === 'OK') g.qty += r.qty;
    else if (sts === 'IT') g.transit += r.qty;
    else { g.apart += r.qty; g.apartBy[sts] = (g.apartBy[sts] || 0) + r.qty; }
    if (r.bin && r.qty) g.bins.push({ bin: r.bin, qty: r.qty });
    // Warehouse-level activity is the most recent (dti/dto-derived)
    // activity among its bins - one fresh bin is enough to say the
    // warehouse isn't dead stock.
    if (r.last_activity && (g.lastActivity === null || r.last_activity > g.lastActivity)) {
      g.lastActivity = r.last_activity;
      g.dti = r.dti;
      g.dto = r.dto;
      g.ageDays = r.age_days;
    }
  }
  // Warehouses with nothing on the shelf yet but something ordered.
  avail.forEach(a => {
    if (!a.onorder || [...groups.values()].some(g => g.locId === a.loc_id)) return;
    groups.set(`|${a.loc_id}`, { key: `|${a.loc_id}`, cname: '', wname: a.loc_name, ownCode: '', locId: a.loc_id,
      locFull: a.loc_full, currency: '', qty: 0, allQty: 0, apart: 0, apartBy: {}, transit: 0, tval: 0, bins: [],
      lastActivity: null, dti: null, dto: null, ageDays: null });
  });
  return Array.from(groups.values()).map(g => ({
    ...g,
    onorder: orderByLoc[g.locId] || 0,
    val: g.allQty ? g.tval / g.allQty : 0,
    binSort: g.bins.length > 1 ? `${g.bins.length} bins` : (g.bins[0]?.bin ?? ''),
    dead: g.ageDays !== null && g.ageDays >= DEAD_STOCK_DAYS,
  }));
}

// Selection is tracked by row key (company|warehouse), not array index, so
// re-sorting the table never scrambles which rows are selected.
let sortState = { col: null, dir: 1 };

function sortStockBy(col) {
  if (sortState.col === col) {
    sortState.dir *= -1;
  } else {
    sortState = { col, dir: 1 };
  }
  const numericCols = new Set(['qty', 'apart', 'transit', 'onorder', 'val', 'tval', 'ageDays']);
  const isNumeric = numericCols.has(col);
  stockRows.sort((a, b) => {
    const va = isNumeric ? a[col] : String(col === 'bin' ? a.binSort : a[col]).toLowerCase();
    const vb = isNumeric ? b[col] : String(col === 'bin' ? b.binSort : b[col]).toLowerCase();
    if (va < vb) return -1 * sortState.dir;
    if (va > vb) return 1 * sortState.dir;
    return 0;
  });
  renderStockTable();
}

function updateSortArrows() {
  document.querySelectorAll('#stock-table th.sortable').forEach(th => {
    const arrow = th.querySelector('.sort-arrow');
    if (th.dataset.col === sortState.col) {
      arrow.textContent = sortState.dir === 1 ? '▲' : '▼';
    } else {
      arrow.textContent = '';
    }
  });
}

function renderStockTable() {
  const tbody = document.getElementById('stock-tbody');
  updateSortArrows();
  if (!stockRows.length) {
    tbody.innerHTML = '<tr><td colspan="11" class="empty-msg">No stock found for this part.</td></tr>';
    updateTotals();
    return;
  }
  tbody.innerHTML = stockRows.map((r, i) => {
    const binTitle = r.bins.length > 1
      ? r.bins.map(b => `${b.bin}: ${b.qty}`).join('\n')
      : '';
    const cur = r.currency ?? '';
    const ageLabel = r.ageDays === null ? '—' : r.ageDays;
    const ageTitleParts = [];
    if (r.dti) ageTitleParts.push(`In: ${r.dti}`);
    if (r.dto) ageTitleParts.push(`Out: ${r.dto}`);
    const ageTitle = ageTitleParts.length ? ` title="${ageTitleParts.join(' / ')}"` : '';
    const rowClasses = [
      selectedRows.has(r.key) ? 'selected' : '',
      r.dead ? 'dead-stock' : '',
    ].filter(Boolean).join(' ');
    return `
    <tr data-idx="${i}" data-key="${r.key}" class="${rowClasses}" onclick="handleRowClick(event, ${i}, '${r.key}')">
      <td>${r.cname}</td>
      <td>${r.wname}</td>
      <td class="num"><b>${qtyFmt(r.qty)}</b></td>
      <td class="num"${r.apart ? ` title="${Object.entries(r.apartBy).map(([k, v]) => STS_NAMES[k] + ': ' + v).join('\n')}"` : ''}>${r.apart ? qtyFmt(r.apart) + ' <span class="hint" style="margin:0;">' + Object.keys(r.apartBy).map(k => STS_NAMES[k]).join(', ') + '</span>' : ''}</td>
      <td class="num">${r.transit ? qtyFmt(r.transit) : ''}</td>
      <td class="num">${r.onorder ? qtyFmt(r.onorder) : ''}</td>
      <td>${currentUnit}</td>
      <td${binTitle ? ` title="${binTitle}"` : ''}>${r.binSort}</td>
      <td class="num">${cur} ${r.val.toFixed(4)}</td>
      <td class="num">${cur} ${r.tval.toFixed(2)}</td>
      <td class="num"${ageTitle}>${ageLabel}</td>
    </tr>`;
  }).join('');
  updateTotals();
}

function handleRowClick(e, idx, key) {
  if (e.shiftKey && lastClickedIndex !== null) {
    const [lo, hi] = [lastClickedIndex, idx].sort((a, b) => a - b);
    for (let i = lo; i <= hi; i++) selectedRows.add(stockRows[i].key);
  } else if (e.ctrlKey || e.metaKey) {
    if (selectedRows.has(key)) selectedRows.delete(key); else selectedRows.add(key);
    lastClickedIndex = idx;
  } else {
    selectedRows.clear();
    selectedRows.add(key);
    lastClickedIndex = idx;
  }
  renderStockTable();
}

document.addEventListener('keydown', (e) => {
  const inquiryActive = document.getElementById('screen-stock-inquiry').classList.contains('active');
  if (inquiryActive && (e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'a') {
    // Only hijack Ctrl+A when not typing in a text field.
    if (document.activeElement.tagName !== 'INPUT') {
      e.preventDefault();
      stockRows.forEach(r => selectedRows.add(r.key));
      renderStockTable();
    }
  }
});

// Value totals are kept separate per currency — adding euros to pounds would
// silently produce a meaningless number, so each currency present in the
// selection gets its own subtotal instead of one blended figure.
function updateTotals() {
  let qty = 0;
  const byCurrency = new Map(); // currency symbol -> subtotal
  selectedRows.forEach(key => {
    const r = stockRows.find(row => row.key === key);
    if (!r) return;
    qty += r.qty;
    const cur = r.currency ?? '';
    byCurrency.set(cur, (byCurrency.get(cur) || 0) + r.tval);
  });

  document.getElementById('total-qty-btn').textContent = `Selected Total qty: ${qty}`;

  let valText;
  if (byCurrency.size === 0) {
    valText = '0.00';
  } else {
    valText = Array.from(byCurrency.entries())
      .map(([cur, sum]) => `${cur} ${sum.toFixed(2)}`)
      .join('  +  ');
  }
  document.getElementById('total-val-btn').textContent = `Selected Total Value: ${valText}`;
}

// ===================== PART SUPPLIERS (Parts screen tab) =====================

let partSuppliers = [];
let supGen = 0;        // bumped at every redraw: a box from an older drawing never saves its stale value
let unitList = [];     // units with their dimension (/api/units): standard ones convert on their own

async function ensureUnitList() {
  if (unitList.length) return;
  try { unitList = await api('/units'); } catch (e) { unitList = []; }
}
function unitOf(code) { return unitList.find(u => u.code.toLowerCase() === String(code || '').toLowerCase()); }
// Factor between two units when the software knows it (same dimension), else null (a pack).
function knownFactor(from, to) {
  if (!from || !to) return null;
  if (from.toLowerCase() === to.toLowerCase()) return 1;
  const a = unitOf(from), b = unitOf(to);
  return a && b && a.dim && a.dim === b.dim ? a.base / b.base : null;
}
function buyUnitOptions(sel, stockUnit) {
  return `<option value="">${esc(stockUnit || 'stock unit')}</option>` + unitList
    .filter(u => !stockUnit || u.code.toLowerCase() !== stockUnit.toLowerCase())
    .map(u => `<option value="${esc(u.code)}"${u.code === sel ? ' selected' : ''}>${esc(u.code)}</option>`).join('');
}
function supNewUnitChanged() {
  const u = document.getElementById('sup-new-puni').value;
  const stockUnit = currentUnit || '';
  document.getElementById('sup-new-pfac').style.display = u && knownFactor(u, stockUnit) === null ? '' : 'none';
}

async function loadPartSuppliers(sku) {
  await ensureSupplierList(true);
  await ensureUnitList();
  try { partSuppliers = await api(`/parts/${enc(sku)}/suppliers`); } catch (e) { partSuppliers = []; }
  renderPartSuppliers();
}

// ── Prices of the part (the price table): current and past, and a new dated supplier price ──
async function loadPartPrices(sku) {
  const body = document.getElementById('prch-tbody');
  if (!sku) { body.innerHTML = ''; return; }
  let rows = [];
  try { rows = await api(`/parts/${enc(sku)}/prices`); } catch (e) { rows = []; }
  if (sku !== currentSku) return;
  const d = s => fmtDate(s);
  body.innerHTML = rows.map(r => `<tr style="${r.current ? '' : 'opacity:.6;'}">
      <td>${r.side === 'P' ? 'Purchase' : 'Sales'}</td>
      <td>${r.trd_code ? esc(r.trd_code) + ' — ' + esc(r.trd_name || '') : (r.side === 'S' ? '<i>list price, every customer</i>' : '')}</td>
      <td class="num">${r.qmin ? qtyFmt(r.qmin) + '+' : ''}</td>
      <td class="num">${r.price != null ? num(r.price, 4) : (r.coef ? '× ' + r.coef : '')}</td><td>${esc(r.cur || '')}</td>
      <td>${r.dfrom ? d(r.dfrom) : '<i>always</i>'}</td><td>${r.dto ? d(r.dto) : ''}</td>
      <td>${r.current ? '<span class="flag flag-cheap">current</span>' : (r.dfrom && r.dfrom > todayIso() ? '<span class="flag flag-price">coming</span>' : '')}</td>
      <td>${r.side === 'S' && can('SAL', 3) ? `<button class="act-btn small" onclick="if (armed(this)) deleteSalesPrice(${r.id})">Remove</button>` : ''}</td></tr>`).join('')
    || '<tr><td colspan="9" class="empty-msg">No price yet.</td></tr>';
  document.querySelectorAll('.sp-row').forEach(x => x.style.display = can('SAL', 3) ? '' : 'none');
  document.getElementById('prch-sup').innerHTML = (partSuppliers || []).map(s =>
    `<option value="${esc(s.code)}">${esc(s.code)} — ${esc(s.name)}</option>`).join('');
  if (!document.getElementById('prch-from').value) document.getElementById('prch-from').value = todayIso();
}

// Sales prices (5.3): list or one customer's, with quantity breaks.
async function addSalesPrice() {
  const price = parseFloat(document.getElementById('sp-price').value);
  if (!currentSku || !(price >= 0)) { setMsg('prch-msg', 'Type a price.', 'err'); return; }
  const body = { price, customer: document.getElementById('sp-cus').value.trim() || null,
                 qmin: parseFloat(document.getElementById('sp-qmin').value) || null,
                 dfrom: document.getElementById('sp-from').value || null, dto: document.getElementById('sp-to').value || null };
  try {
    await api(`/parts/${enc(currentSku)}/sales-prices`, 'POST', body);
    ['sp-price', 'sp-qmin', 'sp-to'].forEach(id => document.getElementById(id).value = '');
    await loadPartPrices(currentSku);
    setMsg('prch-msg', `Sales price ${price}${body.qmin ? ' from ' + body.qmin : ''} ${body.customer ? 'for ' + esc(body.customer) : '(list)'} added.`, 'ok');
  } catch (e) { setMsg('prch-msg', esc(e.message), 'err'); }
}

async function deleteSalesPrice(id) {
  try { await api(`/sales-prices/${id}`, 'DELETE'); await loadPartPrices(currentSku); setMsg('prch-msg', 'Removed.', 'ok'); }
  catch (e) { setMsg('prch-msg', esc(e.message), 'err'); }
}

async function addDatedPrice() {
  const code = document.getElementById('prch-sup').value;
  const price = parseFloat(document.getElementById('prch-price').value);
  const dfrom = document.getElementById('prch-from').value || null;
  if (!code || !(price >= 0)) { setMsg('prch-msg', 'Pick a supplier and type a price.', 'err'); return; }
  try {
    partSuppliers = await api(`/parts/${enc(currentSku)}/suppliers/${enc(code)}`, 'PATCH', { price, dfrom });
    renderPartSuppliers();
    document.getElementById('prch-price').value = '';
    await loadPartPrices(currentSku);
    setMsg('prch-msg', dfrom && dfrom > todayIso() ? `Price ${price} from ${dfrom} — today's price is unchanged until then.` : 'Price set.', 'ok');
  } catch (e) { setMsg('prch-msg', esc(e.message), 'err'); }
}

function renderPartSuppliers() {
  const tbody = document.getElementById('sup-tbody');
  const newUnit = document.getElementById('sup-new-puni');
  if (newUnit) {
    const keep = newUnit.value;
    newUnit.innerHTML = buyUnitOptions('', currentUnit || '');
    newUnit.value = keep;
  }
  if (!partSuppliers.length) {
    tbody.innerHTML = '<tr><td colspan="14" class="empty-msg">No supplier yet — add one below.</td></tr>';
    if (currentSku) loadPartPrices(currentSku);
    return;
  }
  const many = partSuppliers.length > 1;
  supGen++;
  tbody.innerHTML = partSuppliers.map(s => `
    <tr>
      <td style="text-align:center;"><input type="radio" name="sup-default" ${s.fdef ? 'checked' : ''}
          title="Default supplier" onchange="patchPartSupplier('${esc(s.code)}', { fdef: 1 })"></td>
      <td>${esc(s.code)}</td>
      <td>${esc(s.name)}${s.fact === 0 ? ' <span class="flag flag-off">inactive</span>' : ''}</td>
      <td><input class="cell-input edit" value="${esc(s.ref)}" data-gen="${supGen}" onblur="editPartSupplier(this, '${esc(s.code)}', 'ref')"
                 onkeydown="if(event.key==='Enter') this.blur()"></td>
      <td><select class="cell-input edit" style="width:80px;" onchange="setPartSupplierUnit('${esc(s.code)}', this.value)">
            ${buyUnitOptions(s.puni, s.suni)}</select></td>
      <td>${s.puni && !s.fauto
          ? `<input class="cell-input edit num" type="number" step="any" min="0" style="width:70px;" value="${s.pfac}"
                   title="${esc(s.suni || '')} in one ${esc(s.puni)}" data-gen="${supGen}" onblur="editPartSupplier(this, '${esc(s.code)}', 'pfac')"
                   onkeydown="if(event.key==='Enter') this.blur()">`
          : `<span class="hint" title="${s.puni ? 'Worked out by the software' : 'Bought in the stock unit'}">${s.puni ? qtyFmt(s.pfac) : '1'}</span>`}</td>
      <td><input class="cell-input edit num" type="number" step="0.0001" min="0" style="width:100px;" value="${s.price ?? ''}"
                 title="${s.puni ? 'Per ' + esc(s.puni) + (s.price_su !== null ? ' = ' + num(s.price_su, 4) + ' per ' + esc(s.suni || 'unit') : '') : ''}"
                 data-gen="${supGen}" onblur="editPartSupplier(this, '${esc(s.code)}', 'price')" onkeydown="if(event.key==='Enter') this.blur()"></td>
      <td><input class="cell-input edit" style="width:44px;" value="${esc(s.cur)}"
                 data-gen="${supGen}" onblur="editPartSupplier(this, '${esc(s.code)}', 'cur')" onkeydown="if(event.key==='Enter') this.blur()"></td>
      <td><input class="cell-input edit num" type="number" min="0" style="width:70px;" value="${s.lead ?? ''}"
                 placeholder="${s.trd_lead ?? ''}" data-gen="${supGen}" onblur="editPartSupplier(this, '${esc(s.code)}', 'lead')"
                 onkeydown="if(event.key==='Enter') this.blur()"></td>
      <td><input class="cell-input edit num" type="number" min="0" step="any" style="width:80px;" value="${s.moq ?? ''}"
                 data-gen="${supGen}" onblur="editPartSupplier(this, '${esc(s.code)}', 'moq')" onkeydown="if(event.key==='Enter') this.blur()"></td>
      <td><input class="cell-input edit num" type="number" min="0" step="any" style="width:80px;" value="${s.mult ?? ''}"
                 data-gen="${supGen}" onblur="editPartSupplier(this, '${esc(s.code)}', 'mult')" onkeydown="if(event.key==='Enter') this.blur()"></td>
      <td class="num">${s.coef}</td>
      <td class="num nowrap">${s.landed === null ? '—' : esc(s.cur) + ' ' + num(s.landed, 4)} ${many && s.cheapest ? '<span class="flag flag-cheap">cheapest</span>' : ''}</td>
      <td><button class="act-btn small" onclick="if (armed(this)) deletePartSupplier('${esc(s.code)}')">Remove</button></td>
    </tr>`).join('');
  if (currentSku) loadPartPrices(currentSku);
}

async function patchPartSupplier(code, body) {
  const unitChange = 'puni' in body || (body.clear || []).includes('puni');
  try {
    partSuppliers = await api(`/parts/${enc(currentSku)}/suppliers/${enc(code)}`, 'PATCH', body);
    const s = partSuppliers.find(x => x.code === code);
    setMsg('sup-msg', unitChange
      ? `Saved — price, min qty and multiple converted to ${esc(s.puni || s.suni || 'the stock unit')} (same price per ${esc(s.suni || 'unit')}): check them against the supplier's price list.`
      : 'Saved', unitChange ? 'warn' : 'ok');
  } catch (e) {
    setMsg('sup-msg', esc(e.message), 'err');
  }
  renderPartSuppliers();
}

function editPartSupplier(input, code, field) {
  if (!input.isConnected || Number(input.dataset.gen) !== supGen) return;   // redrawn meanwhile
  const s = partSuppliers.find(x => x.code === code);
  const raw = input.value.trim();
  if (String(raw) === String(s[field] ?? '')) return;
  let body;
  if (raw === '') body = { clear: [field] };
  else if (field === 'price' || field === 'moq' || field === 'mult' || field === 'pfac') body = { [field]: parseFloat(raw) };
  else if (field === 'lead') body = { lead: parseInt(raw, 10) };
  else body = { [field]: raw };
  patchPartSupplier(code, body);
}

// A pack unit needs its size: ask for it on the spot (the line shows the factor box to fill).
function setPartSupplierUnit(code, unit) {
  const s = partSuppliers.find(x => x.code === code);
  if (!unit) { patchPartSupplier(code, { clear: ['puni'] }); return; }
  if (knownFactor(unit, s.suni) !== null) { patchPartSupplier(code, { puni: unit }); return; }
  const fac = s.puni === unit ? s.pfac : null;
  if (fac) { patchPartSupplier(code, { puni: unit, pfac: fac }); return; }
  // Show the factor box straight away; saving happens when it is filled.
  s.puni = unit; s.fauto = 0; s.pfac = '';
  renderPartSuppliers();
  setMsg('sup-msg', `How many ${esc(s.suni || 'units')} in one ${esc(unit)}? Type the factor on the line.`, 'warn');
  const inp = document.querySelector(`#sup-tbody input[title="${CSS.escape((s.suni || '') + ' in one ' + unit)}"]`);
  if (inp) {
    inp.focus();
    inp.onblur = () => {
      const v = parseFloat(inp.value);
      if (v > 0) patchPartSupplier(code, { puni: unit, pfac: v });
      else loadPartSuppliers(currentSku);
    };
  }
}

async function addPartSupplier() {
  if (!currentSku) { setMsg('sup-msg', 'Look up a part first.', 'err'); return; }
  const code = document.getElementById('sup-new-code').value.trim();
  const ref = document.getElementById('sup-new-ref').value.trim();
  const price = document.getElementById('sup-new-price').value.trim();
  const puni = document.getElementById('sup-new-puni').value;
  const pfac = document.getElementById('sup-new-pfac').value.trim();
  if (!code) { setMsg('sup-msg', 'Enter a supplier code (third party with the Supplier role).', 'err'); return; }
  try {
    partSuppliers = await api(`/parts/${enc(currentSku)}/suppliers`, 'POST',
      { supplier: code, ref: ref || null, price: price === '' ? null : parseFloat(price),
        puni: puni || null, pfac: pfac === '' ? null : parseFloat(pfac) });
    ['sup-new-code', 'sup-new-ref', 'sup-new-price', 'sup-new-pfac'].forEach(id => document.getElementById(id).value = '');
    document.getElementById('sup-new-puni').value = '';
    supNewUnitChanged();
    setMsg('sup-msg', `${esc(code)} added.`, 'ok');
    renderPartSuppliers();
  } catch (e) {
    setMsg('sup-msg', esc(e.message), 'err');
  }
}

async function deletePartSupplier(code) {
  try {
    partSuppliers = await api(`/parts/${enc(currentSku)}/suppliers/${enc(code)}`, 'DELETE');
    setMsg('sup-msg', `${esc(code)} removed.`, 'ok');
  } catch (e) {
    setMsg('sup-msg', esc(e.message), 'err');
  }
  renderPartSuppliers();
}

// ===================== OPEN PO LINES (Parts screen tab) =====================

async function loadPartPOs(sku) {
  await ensurePOStatLabels();
  let rows = [];
  try { rows = await api(`/parts/${enc(sku)}/po-lines`); } catch (e) { rows = []; }
  const tbody = document.getElementById('partpo-tbody');
  document.getElementById('tab-btn-po').textContent = rows.length ? `Open POs (${rows.length})` : 'Open POs';
  if (!rows.length) {
    tbody.innerHTML = '<tr><td colspan="10" class="empty-msg">No open or draft purchase order for this part.</td></tr>';
    return;
  }
  tbody.innerHTML = rows.map(r => `
    <tr onclick="openPO(${r.po})">
      <td>${esc(r.po_num ?? r.po)}/${r.line}</td>
      <td>${statBadge(r.stat)}</td>
      <td>${esc(r.supplier)} — ${esc(r.supplier_name)}</td>
      <td>${esc(r.loc_name)}</td>
      <td class="num">${qtyFmt(r.qty)}</td>
      <td class="num">${qtyFmt(r.qty_rcv)}${r.qty_transit ? ` <span class="flag flag-late">${qtyFmt(r.qty_transit)} in transit</span>` : ''}</td>
      <td class="num">${r.stat === 'DRAFT' ? `<span class="flag">${qtyFmt(r.qty_draft)} draft</span>` : qtyFmt(r.qty_open)}</td>
      <td class="num">${esc(r.cur)} ${num(r.price, 4)}</td>
      <td class="nowrap">${esc(r.dexp)}${r.fover ? '<span class="flag flag-over">overdue</span>' : ''}${r.flate ? '<span class="flag flag-late">late</span>' : ''}${r.fhold ? `<span class="flag flag-hold" title="${esc(r.hold ?? '')}">on hold</span>` : ''}</td>
      <td class="nowrap">${esc(r.dneed)}</td>
    </tr>`).join('');
}

// ===================== CUSTOMER ORDERS (Parts screen tab) =====================

async function loadPartSOs(sku) {
  let rows = [];
  try { rows = await api(`/parts/${enc(sku)}/so-lines`); } catch (e) { rows = []; }
  const tbody = document.getElementById('partso-tbody');
  document.getElementById('tab-btn-so').textContent = rows.length ? `Customer orders (${rows.length})` : 'Customer orders';
  const tot = document.getElementById('partso-total');
  if (!rows.length) {
    tbody.innerHTML = '<tr><td colspan="9" class="empty-msg">No customer order waiting for this part.</td></tr>';
    tot.innerHTML = '';
    return;
  }
  const today = todayIso();
  tbody.innerHTML = rows.map(r => `
    <tr onclick="goToSalesOrders().then(() => openSale(${r.so}))" style="cursor:pointer;">
      <td>${esc(r.num)}/${r.line}</td>
      <td>${esc(r.stat)}</td>
      <td>${lightDot(r.cst)} ${esc(r.customer)} — ${esc(r.customer_name)}</td>
      <td>${esc(r.loc_name)}</td>
      <td class="num">${qtyFmt(r.qty)}</td>
      <td class="num">${qtyFmt(r.qty_del)}</td>
      <td class="num"><b>${qtyFmt(r.qty_open)}</b></td>
      <td class="nowrap">${esc(r.dneed ?? '')}${r.dneed && r.dneed < today ? '<span class="flag flag-over">late</span>' : ''}</td>
      <td class="num">${qtyFmt(r.onhand)}</td>
    </tr>`).join('');
  // Per location: reserved against what is on the shelf.
  const by = {};
  rows.forEach(r => { const k = r.loc_name; by[k] = by[k] || { res: 0, oh: r.onhand }; by[k].res += r.qty_open; });
  tot.innerHTML = '<span></span><span>' + Object.entries(by).map(([k, v]) =>
    `${esc(k)}: reserved <b>${qtyFmt(v.res)}</b> · on hand ${qtyFmt(v.oh)} · available ` +
    `<b style="${v.oh - v.res < 0 ? 'color:#d32f2f;' : ''}">${qtyFmt(Math.round((v.oh - v.res) * 1000) / 1000)}</b>`).join('<br>') + '</span>';
}

// ===================== REORDER RULES (Parts screen tab) =====================

// What par1 / par2 mean per rule code (null = not used by that rule).
const RULE_PARS = {
  0: [null, null],
  11: ['Safety stock', null], 12: ['Safety stock', null],
  21: ['Safety stock', 'Reorder qty'], 22: ['Safety stock', 'Reorder qty'],
  31: ['MIN', 'MAX'], 32: ['MIN', 'MAX'],
  40: ['Interval (days)', 'Reorder qty'],
  60: ['Buffer profile no.', 'ADU (0 = calculated)', 'Lead time, days (0 = supplier)'],
  61: ['Buffer profile no.', 'ADU (0 = calculated)', 'Lead time, days (0 = supplier)'],
  62: ['Buffer profile no.', 'ADU (0 = calculated)', 'Lead time, days (0 = supplier)'],
};
let partRules = [];
let ruleCodes = [];   // [{code, name, des}] from cod res.res

async function loadPartRules(sku) {
  if (!ruleCodes.length) {
    try { ruleCodes = await api('/codes/res.res'); } catch (e) { ruleCodes = []; }
  }
  try { partRules = await api(`/parts/${enc(sku)}/rules`); } catch (e) { partRules = []; }
  renderPartRules();
}

function ruleParLabels(code) {
  if (code === '' || code === null || code === undefined) return [null, null, null];
  const l = RULE_PARS[code] ?? ['Parameter 1', 'Parameter 2'];   // stub codes (50+)
  return [l[0] ?? null, l[1] ?? null, l[2] ?? null];
}

function renderPartRules() {
  const tbody = document.getElementById('res-tbody');
  document.getElementById('tab-btn-res').textContent =
    `Reorder rules${partRules.some(r => r.res !== null) ? ' (' + partRules.filter(r => r.res !== null).length + ')' : ''}`;
  // Buffer tab: only for a part on DDMRP (rule 60) somewhere; redrawn when a rule changes.
  const onDdmrp = partRules.some(r => [60, 61, 62].includes(r.res));
  document.getElementById('tab-btn-buf').style.display = onDdmrp ? '' : 'none';
  if (document.getElementById('tab-buf').classList.contains('active')) {
    if (onDdmrp) loadPartBuffer(currentSku); else switchTab('res');
  }
  if (!partRules.length) {
    tbody.innerHTML = '<tr><td colspan="7" class="empty-msg">No own warehouse or plant set up.</td></tr>';
    return;
  }
  tbody.innerHTML = partRules.map((r, i) => {
    const opts = '<option value="">— no rule —</option>' + ruleCodes.map(c =>
      `<option value="${c.code}" ${String(r.res) === c.code ? 'selected' : ''}>${c.code} — ${esc(c.name)}</option>`).join('');
    return `
    <tr data-i="${i}">
      <td>${esc(r.own_name)}</td>
      <td>${esc(r.loc_full)} — ${esc(r.loc_name)}</td>
      <td><select class="cell-input edit res-code" onchange="onRuleEdit(${i})">${opts}</select>
          <div class="res-note" style="font-size:11px; color:#555; margin-top:2px;"></div></td>
      <td><span class="par-label res-l1"></span><input class="cell-input edit num res-p1" type="number" min="0" step="any" style="width:100px;" value="${r.res !== null ? r.par1 : ''}" oninput="onRuleEdit(${i}, true)"></td>
      <td><span class="par-label res-l2"></span><input class="cell-input edit num res-p2" type="number" min="0" step="any" style="width:100px;" value="${r.res !== null ? r.par2 : ''}" oninput="onRuleEdit(${i}, true)"></td>
      <td><span class="par-label res-l3"></span><input class="cell-input edit num res-p3" type="number" min="0" step="any" style="width:100px;" value="${r.res !== null ? r.par3 : ''}" oninput="onRuleEdit(${i}, true)"></td>
      <td class="nowrap">
        <button class="act-btn small res-save" onclick="saveRule(${i})" disabled>Save</button>
        ${r.res !== null ? `<button class="act-btn small" onclick="if (armed(this)) removeRule(${i})">Remove</button>` : ''}
      </td>
    </tr>`;
  }).join('');
  partRules.forEach((r, i) => onRuleEdit(i, false, true));
}

// Refresh parameter labels for the chosen rule; enable Save when something changed.
function onRuleEdit(i, fromInput = false, initial = false) {
  const tr = document.querySelector(`#res-tbody tr[data-i="${i}"]`);
  const code = tr.querySelector('.res-code').value;
  const [l1, l2, l3] = ruleParLabels(code === '' ? null : Number(code));
  const p1 = tr.querySelector('.res-p1'), p2 = tr.querySelector('.res-p2'), p3 = tr.querySelector('.res-p3');
  tr.querySelector('.res-l1').textContent = l1 ?? '';
  tr.querySelector('.res-l2').textContent = l2 ?? '';
  tr.querySelector('.res-l3').textContent = l3 ?? '';
  p1.disabled = !l1; p2.disabled = !l2; p3.disabled = !l3;
  p1.style.visibility = l1 ? 'visible' : 'hidden';
  p2.style.visibility = l2 ? 'visible' : 'hidden';
  p3.style.visibility = l3 ? 'visible' : 'hidden';
  const c = ruleCodes.find(x => x.code === code);
  const note = tr.querySelector('.res-note');
  if ([60, 61, 62].includes(Number(code))) {
    const pr = DDMRP_PROFILES.find(x => String(x.id) === String(p1.value));
    note.textContent = pr ? `Profile ${pr.id}: ${pr.name}${Number(code) !== 60 ? ` — service level ${pr.sl ?? 95} %` : ''}`
                          : 'Type the number of a profile (Parameters > DDMRP)';
    if (!DDMRP_PROFILES.length) ddmrpProfiles().then(() => onRuleEdit(i, false, true));
  } else note.textContent = c && Number(code) >= 50 ? 'Not calculated yet (stub)' : '';
  if (!initial) tr.querySelector('.res-save').disabled = false;
}

async function saveRule(i) {
  const tr = document.querySelector(`#res-tbody tr[data-i="${i}"]`);
  const r = partRules[i];
  const code = tr.querySelector('.res-code').value;
  if (code === '') {                       // "no rule" chosen = remove it
    if (r.res !== null) return removeRule(i);
    return;
  }
  const [l1, l2, l3] = ruleParLabels(Number(code));
  const v1 = tr.querySelector('.res-p1').value, v2 = tr.querySelector('.res-p2').value;
  const v3 = tr.querySelector('.res-p3').value === '' ? '0' : tr.querySelector('.res-p3').value;
  if ((l1 && v1 === '') || (l2 && v2 === '')) { setMsg('res-msg', `Fill ${[l1, l2].filter(Boolean).join(' and ')}.`, 'err'); return; }
  try {
    partRules = await api(`/parts/${enc(currentSku)}/rules/${r.loc_id}`, 'PUT',
      { res: Number(code), par1: l1 ? parseFloat(v1) : 0, par2: l2 ? parseFloat(v2) : 0, par3: l3 ? parseFloat(v3) : 0 });
    setMsg('res-msg', `Rule saved for ${esc(r.loc_name)}.`, 'ok');
    renderPartRules();
  } catch (e) {
    setMsg('res-msg', esc(e.message), 'err');
  }
}

async function removeRule(i) {
  const r = partRules[i];
  try {
    partRules = await api(`/parts/${enc(currentSku)}/rules/${r.loc_id}`, 'DELETE');
    setMsg('res-msg', `Rule removed for ${esc(r.loc_name)}.`, 'ok');
  } catch (e) {
    setMsg('res-msg', esc(e.message), 'err');
  }
  renderPartRules();
}

// ═════════════════════════════ The part record ═════════════════════════════
// Parts used to arrive only from the migration. This is the manual door:
// New clears the form, Save creates or updates, Delete only while the part
// has no history at all.

const PART_FIELDS = { sku: 'info-sku', name: 'info-name', des: 'info-des',
                      sku2: 'info-2sk', level: 'info-lvl', ctg: 'info-ctg', lprc: 'info-lprc', price: 'info-price' };

let UNIT_CODES = [];
let VAT_CLASSES = [];
let PART_TYPES = [];
async function ensurePartCodes() {
  if (!PART_TYPES.length) { try { PART_TYPES = await api('/codes/par.ptyp'); } catch (e) { PART_TYPES = []; } }
  if (!UNIT_CODES.length) { try { UNIT_CODES = await api('/codes/par.uni'); } catch (e) { UNIT_CODES = []; } }
  if (!VAT_CLASSES.length) { try { VAT_CLASSES = await api('/codes/vat.cls'); } catch (e) { VAT_CLASSES = []; } }
  if (!ACC_FAMS.length) { try { ACC_FAMS = await api('/codes/acc.fam'); } catch (e) { ACC_FAMS = []; } }
}
let ACC_FAMS = [];
function afamOptions(sel) {
  return '<option value="">— by part type —</option>' + ACC_FAMS.map(f =>
    `<option value="${esc(f.code)}" ${f.code === sel ? 'selected' : ''}>${esc(f.code)} — ${esc(f.name)}</option>`).join('');
}
function unitOptions(sel) {
  const has = UNIT_CODES.some(u => u.code.toLowerCase() === (sel || '').toLowerCase());
  return '<option value="">—</option>' + (sel && !has ? `<option value="${esc(sel)}" selected>${esc(sel)} (not in the list)</option>` : '') +
    UNIT_CODES.map(u => `<option value="${esc(u.code)}" ${u.code.toLowerCase() === (sel || '').toLowerCase() ? 'selected' : ''}>` +
      `${esc(u.code)} — ${esc(u.name)}${u.num === 0 ? ' (whole)' : ''}</option>`).join('');
}
function vatOptions(sel) {
  return VAT_CLASSES.map(v => `<option value="${esc(v.code)}" ${v.code === sel ? 'selected' : ''}>` +
    `${esc(v.code)} — ${esc(v.name)} ${v.num ?? 0}%</option>`).join('');
}
function ptypOptions(sel) {
  return PART_TYPES.map(t => `<option value="${esc(t.code)}" ${t.code === sel ? 'selected' : ''}>${esc(t.code)} — ${esc(t.name)}</option>`).join('');
}
function setPartType(ptyp, dsrc) {
  document.getElementById('info-ptyp').innerHTML = ptypOptions(ptyp || 'B');
  document.getElementById('info-dsrc').value = dsrc || 'B';
  onPartTypeChange();
}
function onPartTypeChange() {
  const t = document.getElementById('info-ptyp').value;
  document.getElementById('info-dsrc').style.display = t === 'BM' ? '' : 'none';
  document.getElementById('info-kit-row').style.display = t === 'K' ? '' : 'none';
  document.getElementById('info-kit-note').style.display = t === 'K' ? '' : 'none';
  document.getElementById('info-svc-note').style.display = t === 'S' ? '' : 'none';
}
function setKitFields(part) {
  document.getElementById('info-kprc').value = (part && part.kprc) || 'FLAT';
  document.getElementById('info-kprt').value = (part && part.kprt) || 'K';
  document.getElementById('info-kmake').checked = !!(part && part.kmake);
}
function setPartMode(text, kind) {
  const el = document.getElementById('part-mode');
  el.textContent = text;
  el.className = 'part-mode ' + kind;
}
async function showProposedPrice(sku) {
  const box = document.getElementById('info-price');
  box.value = '';
  const loc = (typeof homeLocId === 'function' && homeLocId()) || (LOC_LIST.find(l => l.fown && ['WH', 'PL'].includes(l.type)) || {}).id;
  if (!sku || !loc) return;
  try {
    const p = await api(`/pricing/price?sku=${enc(sku)}&loc_id=${loc}`);
    box.value = p.price !== null ? `${num(p.price)} — ${p.source}` : (p.notes || []).join(' · ');
  } catch (e) { box.value = ''; }
}

// Part picture (5.3): no field — the image filed in the part's Documents and
// named by its part number (P100.jpg). Thumbnail on Parts info only.
function partPictureUrl(sku) {
  return `${API}/parts/${enc(sku)}/picture?token=${encodeURIComponent(TOKEN || '')}&t=${Date.now()}`;
}
function showPartPicture(sku) {
  const box = document.getElementById('part-pic'), img = document.getElementById('part-pic-img');
  if (!box) return;
  const tab = document.getElementById('tab-info');
  const show = on => { box.style.display = on ? '' : 'none'; tab.classList.toggle('has-pic', on); };
  show(false);
  if (!sku || !can('PAR', 1)) { img.removeAttribute('src'); return; }
  img.onload = () => { if (currentSku === sku) show(true); };
  img.onerror = () => show(false);
  img.src = partPictureUrl(sku);
}
function openPartPicture() {
  if (currentSku) window.open(partPictureUrl(currentSku), '_blank');
}

async function newPart() {
  currentSku = null;
  if (typeof loadPartBarcodes === 'function') loadPartBarcodes(null);
  showPartPicture(null);
  loadReplacements(null);
  loadAlternatives(null);
  loadPartLost(null);
  lastSavedLevel = '';
  for (const id of Object.values(PART_FIELDS)) document.getElementById(id).value = '';
  await Promise.all([ensureBrands(), ensurePartCodes()]);
  document.getElementById('info-brd').innerHTML = brandOptions('');
  document.getElementById('info-uni').innerHTML = unitOptions('u');
  document.getElementById('info-vcls').innerHTML = vatOptions('STD');
  document.getElementById('info-afam').innerHTML = afamOptions('');
  setPartType('B', 'B');
  setKitFields(null);
  document.getElementById('info-trk').value = '';
  document.getElementById('info-wmon').value = '';
  setPartMode('New part — fill in and click Create part', 'new');
  document.getElementById('info-supplier').value = '';
  document.getElementById('info-sku').readOnly = false;
  document.getElementById('part-save-btn').textContent = 'Create part';
  document.getElementById('part-del-btn').style.display = 'none';
  switchTab('info');
  setMsg('part-msg', 'New part — fill in the part number and name, then Create.');
  document.getElementById('info-sku').focus();
}

function partFormBody() {
  const v = id => document.getElementById(id).value.trim();
  return {
    sku: v('info-sku').toUpperCase(),
    name: v('info-name'),
    des: v('info-des'),
    sku2: v('info-2sk'),
    level: v('info-lvl'),
    ctg: v('info-ctg'),
    brd: document.getElementById('info-brd').value,
    uni: document.getElementById('info-uni').value,
    vcls: document.getElementById('info-vcls').value,
    afam: document.getElementById('info-afam').value,
    ptyp: document.getElementById('info-ptyp').value,
    dsrc: document.getElementById('info-dsrc').value,
    trk: document.getElementById('info-trk').value,
    ...(document.getElementById('info-ptyp').value === 'K' ? {
      kprc: document.getElementById('info-kprc').value, kprt: document.getElementById('info-kprt').value,
      kmake: document.getElementById('info-kmake').checked ? 1 : 0 } : {}),
    ...(v('info-lprc') === '' ? {} : { lprc: parseFloat(v('info-lprc')) }),
    ...(v('info-wmon') === '' ? {} : { wmon: parseInt(v('info-wmon'), 10) }),
    clear: ['lprc', 'wmon'].filter(f => v('info-' + f) === ''),
  };
}

async function savePart() {
  const body = partFormBody();
  if (!body.sku) { setMsg('part-msg', 'A part number is required.', 'err'); return; }
  if (!body.name) { setMsg('part-msg', 'A part name is required.', 'err'); return; }
  try {
    if (currentSku) {
      await api(`/parts/${enc(currentSku)}`, 'PATCH', body);
      await selectPart(currentSku);
      setMsg('part-msg', 'Saved.', 'ok');
    } else {
      const created = await api('/parts', 'POST', body);
      document.getElementById('hdr-sku').value = created.sku;
      await selectPart(created.sku);
      setMsg('part-msg', `Part ${esc(created.sku)} created.`, 'ok');
    }
  } catch (e) { setMsg('part-msg', esc(e.message), 'err'); }
}

async function deletePart() {
  if (!currentSku) return;
  try {
    const gone = currentSku;
    await api(`/parts/${enc(currentSku)}`, 'DELETE');
    await newPart();
    setMsg('part-msg', `Part ${esc(gone)} deleted.`, 'ok');
  } catch (e) { setMsg('part-msg', esc(e.message), 'err'); }
}

// Who this part would actually be ordered from, and why — the part's own
// supplier, or the one inherited from its brand.
async function showResolvedSupplier(sku) {
  const box = document.getElementById('info-supplier');
  box.value = '';
  try {
    const r = await api(`/parts/${enc(sku)}/supplier`);
    if (r.source === 'part') box.value = `${r.code} — ${r.name}`;
    else if (r.source === 'brand') box.value = `${r.code} — ${r.name}  (from brand ${r.brd})`;
    else box.value = 'No supplier — set one on the part, or on its brand';
  } catch (e) { /* not allowed to see it */ }
}


// ── Lots / serial numbers of the part ──
async function loadPartLots(sku) {
  const box = document.getElementById('part-lots');
  if (!sku) { box.innerHTML = ''; return; }
  let d;
  try { d = await api(`/parts/${enc(sku)}/lots`); } catch (e) { box.innerHTML = `<div class="msg err">${esc(e.message)}</div>`; return; }
  const today = todayIso();
  box.innerHTML = `<table class="stock-table" data-plain><thead><tr><th>Location</th><th>${d.trk === 'S' ? 'Serial number' : 'Lot'}</th>
      <th class="num">Quantity</th><th>Expiry</th><th>First in</th><th></th></tr></thead><tbody>
    ${d.rows.map(r => `<tr><td>${esc(r.loc_full)}</td><td>${r.num ? '<b>' + esc(r.num) + '</b>' : '<i>no number (before tracking)</i>'}</td>
      <td class="num">${qtyFmt(r.qty)} ${esc(d.uni || '')}</td>
      <td>${r.dexp ? bomDay(r.dexp) + (r.dexp < today ? ' <span class="flag flag-over">expired</span>' : '') : ''}</td><td>${r.dfirst ? bomDay(r.dfirst) : ''}</td>
      <td>${r.num ? `<button class="act-btn small" onclick="goToTrace('${esc(d.sku)}', '${esc(r.num)}')">Trace</button>` : ''}</td></tr>`).join('')
      || '<tr><td colspan="6" class="empty-msg">Nothing in stock.</td></tr>'}</tbody></table>
    <div class="hint">Taken out oldest first (earliest expiry, then first in) unless the numbers are typed on the document.</div>`;
}
