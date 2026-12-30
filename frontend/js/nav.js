// Freyja — the module tree down the left.
//
// One entry per program, grouped the way the work is grouped rather than the
// way the screens were built: reordering sits under Purchase because running
// it produces purchase suggestions, and invoices appear under both Purchase
// and Sales because it is one program with the type preset.
//
// Every entry names the permission it needs, so the tree only ever offers what
// the person can actually open — a warehouse user simply has no Sales branch.

const NAV = [
  { label: 'Home', icon: '⌂', screen: 'screen-welcome', go: () => showScreen('screen-welcome') },
  {
    label: 'Parts', icon: '▣', children: [
      { label: 'Parts', dom: 'PAR', screen: 'screen-stock-inquiry', go: () => goToStockInquiry() },
      { label: 'Bike passport', dom: 'DEL', screen: 'screen-wsj', tab: 'pass', go: () => goToWorkshop('pass') },
    ]
  },
  {
    label: 'Purchase', icon: '▼', children: [
      { label: 'Stock reordering', dom: 'REO', screen: 'screen-stock-reordering', go: () => goToStockReordering() },
      { label: 'DDMRP buffers', dom: 'REO', screen: 'screen-buffers', go: () => goToBuffers() },
      { label: 'Purchase orders', dom: 'PO', screen: 'screen-po', go: () => goToPurchaseOrders() },
      { label: 'Receipts & returns', dom: 'RCV', screen: 'screen-rcv', go: () => goToReceipts() },
      { label: 'Supplier invoices', dom: 'INV', screen: 'screen-inv', go: () => goToInvoices() },
      { label: 'Price files', dom: 'PSU', lvl: 2, screen: 'screen-pfile', go: () => goToPriceFiles() },
    ]
  },
  {
    label: 'Sales', icon: '▲', children: [
      { label: 'Quotations', dom: 'SAL', screen: 'screen-sal', tab: 'QO', go: () => goToQuotes() },
      { label: 'Website', dom: 'SAL', screen: 'screen-web', go: () => goToWebsite() },
      { label: 'Sales orders', dom: 'SAL', screen: 'screen-sal', tab: 'SO', go: () => goToSalesOrders() },
      { label: 'Picking', dom: 'DEL', screen: 'screen-pick', tab: 'SO', go: () => goToPicking('SO') },
      { label: 'Deliveries', dom: 'DEL', screen: 'screen-del', go: () => goToDeliveries() },
      { label: 'Customer invoices', dom: 'SAL', screen: 'screen-cinv', go: () => goToCustomerInvoices() },
      { label: 'Projects', dom: 'SAL', screen: 'screen-prj', go: () => goToProjects() },
      { label: 'Lost sales', dom: 'SAL', screen: 'screen-lost', go: () => goToLostSales() },
    ]
  },
  {
    label: 'Workshop', icon: '⚙', children: [
      { label: 'Workshop jobs', dom: 'DEL', screen: 'screen-wsj', tab: 'jobs', go: () => goToWorkshop('jobs') },
      { label: 'Planning', dom: 'DEL', screen: 'screen-wsj', tab: 'plan', go: () => goToWorkshop('plan') },
      { label: 'Warranty claims', dom: 'DEL', screen: 'screen-wsj', tab: 'claims', go: () => goToWorkshop('claims') },
      { label: 'Bike passport', dom: 'DEL', screen: 'screen-wsj', tab: 'pass', go: () => goToWorkshop('pass') },
    ]
  },
  {
    label: 'Manufacturing', icon: '⚒', children: [
      { label: 'Bills of materials', dom: 'MFG', screen: 'screen-bom', go: () => goToBoms() },
      { label: 'Routings', dom: 'MFG', screen: 'screen-rtg', go: () => goToRoutings() },
      { label: 'Cost centres & labour', dom: 'MFG', screen: 'screen-ccn', go: () => goToCostCentres() },
      { label: 'Manufacturing orders', dom: 'MFG', screen: 'screen-mo', go: () => goToMos() },
      { label: 'Production picking', dom: 'DEL', screen: 'screen-pick', tab: 'MO', go: () => goToPicking('MO') },
      { label: 'MRP', dom: 'MFG', screen: 'screen-mrp', go: () => goToMrp() },
      { label: 'Capacity planning', dom: 'MFG', screen: 'screen-cap', go: () => goToCapacity() },
      { label: 'Equipment rentals', dom: 'MFG', screen: 'screen-rnt', go: () => goToRentals() },
      { label: 'S&OP', dom: 'SOP', screen: 'screen-sop', go: () => goToSop() },
    ]
  },
  {
    label: 'Stock', icon: '⇄', children: [
      { label: 'Stock movements', dom: 'MOV', screen: 'screen-mv', go: () => goToMovements() },
      { label: 'Stock counts', dom: 'CNT', screen: 'screen-cnt', go: () => goToCounts() },
      { label: 'Traceability', dom: 'PAR', screen: 'screen-trace', go: () => goToTrace() },
    ]
  },
  {
    label: 'Reports', icon: '▤', children: [
      { label: 'Reports', dom: 'RPT', screen: 'screen-rpt', go: () => goToReports() },
    ]
  },
  {
    label: 'Parameters', icon: '⚙', children: [
      { label: 'Third parties', dom: 'TRD', screen: 'screen-parameters', tab: 'company',
        go: () => { openParameters(); switchParamTab('company'); } },
      { label: 'Departments', dom: 'SET', screen: 'screen-parameters', tab: 'deps',
        go: () => { openParameters(); switchParamTab('deps'); } },
      { label: 'Finance', dom: 'FIN', screen: 'screen-parameters', tab: 'fin',
        go: () => { openParameters(); switchParamTab('fin'); } },
      { label: 'Users', dom: 'USR', screen: 'screen-parameters', tab: 'users',
        go: () => { openParameters(); switchParamTab('users'); } },
      { label: 'Codes', dom: 'SET', screen: 'screen-parameters', tab: 'codes',
        go: () => { openParameters(); switchParamTab('codes'); } },
      { label: 'Pricing', dom: 'SAL', screen: 'screen-parameters', tab: 'pricing',
        go: () => { openParameters(); switchParamTab('pricing'); } },
      { label: 'DDMRP', dom: 'SET', screen: 'screen-parameters', tab: 'ddmrp',
        go: () => { openParameters(); switchParamTab('ddmrp'); } },
      { label: 'General', dom: 'SET', screen: 'screen-parameters', tab: 'general',
        go: () => { openParameters(); switchParamTab('general'); } },
      { label: 'Documents', dom: 'SET', screen: 'screen-parameters', tab: 'docs',
        go: () => { openParameters(); switchParamTab('docs'); } },
      { label: 'Email', dom: 'SET', screen: 'screen-parameters', tab: 'mail',
        go: () => { openParameters(); switchParamTab('mail'); } },
      { label: 'Import', test: () => ['TRD', 'PAR', 'PSU', 'MOV', 'RES', 'MFG'].some(d => can(d, 2)),
        screen: 'screen-parameters', tab: 'import',
        go: () => { openParameters(); switchParamTab('import'); } },
      { label: 'Admin', dom: 'LOG', screen: 'screen-parameters', tab: 'admin',
        go: () => { openParameters(); switchParamTab('admin'); } },
    ]
  },
];

let NAV_LEAVES = [];     // flattened, for highlighting the one in use

// Branches open / closed: all closed the first time, then as the person left
// them — kept in this browser, per user, so the tree comes back the next
// morning the way it was left the evening before.
function navKey() { return 'sm-nav-open-' + (ME && ME.code ? ME.code : ''); }
function navOpenSet() {
  try { return new Set(JSON.parse(localStorage.getItem(navKey()) || '[]')); } catch (e) { return new Set(); }
}
function navToggle(label) {
  const open = navOpenSet();
  if (open.has(label)) open.delete(label); else open.add(label);
  try { localStorage.setItem(navKey(), JSON.stringify([...open])); } catch (e) { /* this session only */ }
  const g = document.querySelector(`.nav-group[data-group="${CSS.escape(label)}"]`);
  if (g) {
    g.classList.toggle('open', open.has(label));
    g.nextElementSibling.style.display = open.has(label) ? '' : 'none';
  }
}

function renderNav() {
  const el = document.getElementById('nav-tree');
  if (!el) return;
  NAV_LEAVES = [];
  let html = `<div class="nav-brand" onclick="showScreen('screen-welcome')" title="Home">
    <img src="/static/design/freyja-64.png" alt="">Freyja</div>`;
  const open = navOpenSet();
  for (const group of NAV) {
    if (!group.children) {
      if (group.dom && !can(group.dom, 1)) continue;
      NAV_LEAVES.push(group);
      html += navLeaf(group, true);
      continue;
    }
    // A branch with nothing the person may open is not shown at all.
    const kids = group.children.filter(c => c.soon || (c.test ? c.test() : !c.dom || can(c.dom, c.lvl || 1)));
    if (!kids.length || kids.every(c => c.soon)) {
      if (!kids.some(c => c.soon)) continue;
    }
    const on = open.has(group.label);
    html += `<div class="nav-group${on ? ' open' : ''}" data-group="${esc(group.label)}" onclick="navToggle('${esc(group.label)}')"
      title="Open / close">${group.icon || ''} ${esc(group.label)}<span class="nav-arrow">▸</span></div>
      <div class="nav-kids"${on ? '' : ' style="display:none;"'}>`;
    for (const kid of kids) {
      if (!kid.soon) NAV_LEAVES.push(kid);
      html += navLeaf(kid, false);
    }
    html += '</div>';
  }
  el.innerHTML = html;
}

function navLeaf(item, top) {
  const id = 'nav-' + item.label.toLowerCase().replace(/[^a-z]+/g, '-');
  if (item.soon) {
    return `<div class="nav-item nav-soon" title="Not built yet">${esc(item.label)}</div>`;
  }
  return `<div class="nav-item${top ? ' nav-top' : ''}" id="${id}" onclick="navGo('${esc(item.label)}')">`
       + `${top ? (item.icon || '') + ' ' : ''}${esc(item.label)}</div>`;
}

function navGo(label) {
  const item = NAV_LEAVES.find(i => i.label === label);
  if (item && item.go) item.go();
}

// Called by showScreen: underline whichever entry leads to the screen on show.
function markNavActive(screenId, tab) {
  document.querySelectorAll('#nav-tree .nav-item').forEach(n => n.classList.remove('active'));
  const match = NAV_LEAVES.find(i => i.screen === screenId && (!i.tab || i.tab === tab))
             || NAV_LEAVES.find(i => i.screen === screenId);
  if (!match) return;
  const id = 'nav-' + match.label.toLowerCase().replace(/[^a-z]+/g, '-');
  document.querySelectorAll(`#nav-tree [id="${id}"]`).forEach(el => el.classList.add('active'));     // the passport is in two groups
}

function showNav(on) {
  document.getElementById('nav-tree').style.display = on ? 'block' : 'none';
  document.body.classList.toggle('has-nav', !!on);
}
