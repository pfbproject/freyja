// Freyja — Home: what needs doing, at a glance.
// One tile per thing to act on (count, the most urgent lines, a click to go
// there), grouped Buying / Selling / Money / Stock, for the location picked
// (the person's home location by default). Tiles follow the permissions.

let dashLocReady = false;
let dashBusy = false;

async function fillDashLocations() {
  const sel = document.getElementById('dash-loc');
  await ensureOwnLocTree();
  const locs = ownLocTree.flatMap(c => c.locations.map(l => ({ ...l, cname: c.name })));
  sel.innerHTML = '<option value="">All my locations</option>' + locs.map(l =>
    `<option value="${l.id}">${esc(l.full)} — ${esc(l.name)}${ownLocTree.length > 1 ? ' (' + esc(l.cname) + ')' : ''}</option>`).join('');
  setHomeLoc('dash-loc');
  dashLocReady = true;
}

async function loadDashboard() {
  if (dashBusy) return;
  dashBusy = true;
  try {
    if (!dashLocReady) await fillDashLocations();
    const hour = new Date().getHours();
    const hello = hour < 12 ? 'Good morning' : hour < 18 ? 'Good afternoon' : 'Good evening';
    document.getElementById('dash-hello').textContent =
      `${hello}${ME && ME.name ? ', ' + ME.name : ''} — ${new Date().toLocaleDateString('en-IE', { weekday: 'long', day: 'numeric', month: 'long' })}`;
    const loc = document.getElementById('dash-loc').value;
    let d;
    try { d = await api(`/dashboard${loc ? '?loc_id=' + loc : ''}`); }
    catch (e) { document.getElementById('dash-body').innerHTML = `<div class="msg err">${esc(e.message)}</div>`; return; }
    renderDashboard(d);
  } finally {
    dashBusy = false;
  }
}

function renderDashboard(d) {
  document.getElementById('dash-kpis').innerHTML = d.kpis.map(k => `
    <div class="dash-kpi">
      <div class="k-label">${esc(k.label)}</div>
      <div class="k-value">${esc(k.cur ?? '')} ${Number(k.value).toLocaleString('en-IE', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}</div>
      ${k.pct !== undefined && k.pct !== null ? `<div class="k-sub">${k.pct}% of sales</div>` : '<div class="k-sub">delivered this month</div>'}
    </div>`).join('');
  const groups = [];
  d.tiles.forEach(t => {
    let g = groups.find(x => x.name === t.group);
    if (!g) groups.push(g = { name: t.group, tiles: [] });
    g.tiles.push(t);
  });
  window._dashTiles = d.tiles;
  const noCo = document.getElementById('no-company-msg');
  const allClear = d.tiles.length && d.tiles.every(t => !t.count) && !(noCo && noCo.style.display !== 'none');
  document.getElementById('dash-body').innerHTML = (allClear ? freyjaNap('<b>All clear.</b> Nothing waiting for you — Freyja is having a nap.') : '') + groups.map(g => `
    <div class="dash-group">
      <h2>${esc(g.name)}</h2>
      <div class="dash-grid">${g.tiles.map(dashTile).join('')}</div>
    </div>`).join('') || '<p class="empty-msg">Nothing to show with your permissions.</p>';
}

function dashTile(t) {
  const i = window._dashTiles.indexOf(t);
  const items = t.items.map((it, j) => `
    <li onclick="dashOpen(${i}, ${j})" title="${esc(it.label + ' — ' + it.sub)}">
      ${it.cst ? lightDot(it.cst) + ' ' : ''}<b>${esc(it.label)}</b><span class="${it.late ? 'late' : ''}">${esc(it.sub)}</span>
    </li>`).join('');
  return `<div class="dash-tile lv-${esc(t.level)}">
    <div class="t-head" onclick="dashGo(${i})">
      <span class="t-title">${esc(t.title)}</span><span class="t-count">${t.count}</span>
    </div>
    ${t.note ? `<div class="t-note">${esc(t.note)}</div>` : ''}
    ${t.count ? `<ul>${items}</ul>` : '<div class="t-empty">All clear.</div>'}
    ${t.count > t.items.length ? `<div class="t-more" onclick="dashGo(${i})">+ ${t.count - t.items.length} more →</div>` : ''}
  </div>`;
}

const DASH_SCREENS = {
  po: () => goToPurchaseOrders(),
  rcv: () => goToReceipts(),
  reorder: async () => { await goToStockReordering(); await runReorderCalculate(true); },
  inv: () => goToInvoices(),
  del: () => goToDeliveries(),
  quotes: () => goToQuotes(),
  cinv_todo: () => goToCustomerInvoices(null, 'todo'),
  receivables: async () => { await goToCustomerInvoices(); switchCinvTab('cus'); },
  mv: () => goToMovements(),
};

function dashGo(i) {
  const t = window._dashTiles[i];
  const f = DASH_SCREENS[t.go[1]];
  if (f) f();
}

async function dashOpen(i, j) {
  const [kind, ref] = window._dashTiles[i].items[j].open;
  switch (kind) {
    case 'po': return openPO(ref);
    case 'receipt': await goToReceipts(); return openReceipt(ref);
    case 'reorder': return DASH_SCREENS.reorder();
    case 'sinv': await goToInvoices(); return openInvoice(ref);
    case 'sale': await goToSalesOrders(); return openSale(ref);
    case 'cinv_todo': return goToCustomerInvoices(null, 'todo', ref);
    case 'receivables': return DASH_SCREENS.receivables();
    case 'part': await goToStockInquiry(); await selectPart(ref); return switchTab('stock');
    case 'delivery': await goToDeliveries(); return openDelivery(ref);
  }
}
