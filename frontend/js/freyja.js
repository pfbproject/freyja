// Freyja the helper — the dog in the corner.
//
// She never interrupts: she sits in the bottom-right corner and only talks when
// clicked. The one exception is the very first sign-in of a person on a new
// install, when she opens once with the first steps (then never again on her own).
//
// What she holds:
//   - First steps: company → warehouse → supplier → part → opening stock →
//     backups → users, ticked by the data itself (GET /api/firststeps).
//   - About this screen: two lines on the screen in use.
//   - Links to the user guide and to Rate Freyja.
// "Hide Freyja" folds her into a small paw tab; clicking it brings her back.
//
// The long grey explanations on the screens are folded behind a "? How this
// works" link (see foldHints below), so the screens stay light.

const GUIDE_URL = 'https://github.com/pfbproject/freyja/tree/main/docs/guide';

const SCREEN_HELP = {
  'screen-welcome': 'Your day at a glance: every tile is something waiting for you. Click a tile to open the list behind it, or a line to open that document.',
  'screen-stock-inquiry': 'Find a part by number, name or brand (use * as a wildcard), or create one. The tabs show its stock, suppliers, orders, rules and history.',
  'screen-stock-reordering': 'Click Calculate: Freyja proposes what to buy or make from your reorder rules. Tick the lines and create the draft purchase or manufacturing orders.',
  'screen-buffers': 'DDMRP buffers: red, yellow and green zones per part. Recalculate shows the proposed changes first; nothing changes until you validate.',
  'screen-po': 'Your purchase orders. One order per supplier; once sent, only the delivery dates can change.',
  'screen-rcv': 'Receive what arrived against the purchase orders, or return goods to a supplier. Stock moves when you post.',
  'screen-inv': 'Supplier invoices, matched against what you ordered and received. Differences outside the tolerance are flagged.',
  'screen-sal': 'Quotations and sales orders. A confirmed order reserves its need; deliver it from here or through picking.',
  'screen-pick': 'Picking lists: what to take from the shelves, line by line, before the delivery is posted.',
  'screen-del': 'Deliveries and interventions: stock leaves when you post them, and they wait to be invoiced.',
  'screen-cinv': 'Customer invoices and credit notes, made from the deliveries. Tick paid when the money is in.',
  'screen-prj': 'Projects: a sales order is the budget; purchase and manufacturing orders count against it.',
  'screen-web': 'Your website: publish the parts you ticked, and turn the requests of its visitors into quotations.',
  'screen-wsj': 'The workshop: a bike comes in, the parts and labour are noted, and each line says who pays: the customer, the warranty or you.',
  'screen-lost': 'Lost sales: what customers asked for that you could not sell. It feeds the reorder proposals.',
  'screen-bom': 'Bills of materials: what a made part is made of, with revisions and validity dates.',
  'screen-rtg': 'Routings: the operations to make a part, with times per cost centre.',
  'screen-ccn': 'Cost centres and labour types, with their rates and capacity.',
  'screen-mo': 'Manufacturing orders: plan, release, issue the components, report the work and receive the made parts.',
  'screen-mrp': 'MRP: what to make and buy, week by week, from orders and stock.',
  'screen-cap': 'Capacity: the load on each cost centre against what it can do, week by week.',
  'screen-sop': 'S&OP: the big picture of demand, supply and capacity for decision makers.',
  'screen-rnt': 'Equipment rentals: a rented machine, its window, and what each manufacturing order owes for it.',
  'screen-mv': 'Every stock movement, and manual ones: adjustments in and out, transfers between warehouses.',
  'screen-cnt': 'Stock counts: count, compare, and post the differences as one movement.',
  'screen-trace': 'Traceability: follow a lot or serial number from receipt to delivery.',
  'screen-rpt': 'Reports: pick one, set the filters, and export to Excel or PDF.',
  'screen-pfile': 'Manufacturer price files: import, check, then update the prices.',
  'screen-parameters': 'Set up Freyja: your company and partners, users, codes, prices, documents, e-mails and backups.',
};

const FS_GO = {
  company: () => { openParameters(); switchParamTab('company'); },
  parts: () => goToStockInquiry(),
  stock: () => goToMovements(),
  backup: () => { openParameters(); switchParamTab('general'); },
  users: () => { openParameters(); switchParamTab('users'); },
};

let fyOpen = false;
let fySteps = null;

function fyKey(k) { return `freyja-${k}-${ME && ME.code ? ME.code : ''}`; }
function fyGet(k) { try { return localStorage.getItem(fyKey(k)); } catch (e) { return null; } }
function fySet(k, v) { try { if (v === null) localStorage.removeItem(fyKey(k)); else localStorage.setItem(fyKey(k), v); } catch (e) { /* this session only */ } }

function fyScreen() {
  const s = document.querySelector('.screen.active');
  return s ? s.id : '';
}

function freyjaMount() {
  if (document.getElementById('freyja-buddy')) return;
  const b = document.createElement('div');
  b.id = 'freyja-buddy';
  b.innerHTML = `
    <div id="freyja-bubble" role="dialog" aria-label="Freyja"></div>
    <button id="freyja-dog" type="button" title="Freyja — click me for help" onclick="freyjaToggle()">
      <img src="/static/design/freyja-mascot.png" alt="Freyja"></button>
    <button id="freyja-paw" type="button" title="Bring Freyja back" onclick="freyjaShow()">🐾</button>`;
  document.body.appendChild(b);
}

// Called after every sign-in (users.js adoptUser → app start).
async function freyjaStart() {
  freyjaMount();
  const box = document.getElementById('freyja-buddy');
  box.style.display = '';
  box.classList.toggle('hidden', fyGet('hidden') === '1');
  await freyjaLoadSteps();
  // Once, on the very first visit of this person with steps still to do.
  if (fySteps && !fySteps.all_done && !fyGet('hello') && fyGet('hidden') !== '1' && can('TRD', 2)) {
    fySet('hello', '1');
    // after the first screen has opened (a new install jumps to Parameters), so it stays open
    setTimeout(() => freyjaToggle(true), 1500);
  }
}

function freyjaStop() {
  const box = document.getElementById('freyja-buddy');
  if (box) box.style.display = 'none';
  fyOpen = false;
}

async function freyjaLoadSteps() {
  try { fySteps = await api('/firststeps'); } catch (e) { fySteps = null; }
}

async function freyjaToggle(force) {
  fyOpen = force === undefined ? !fyOpen : force;
  const bub = document.getElementById('freyja-bubble');
  if (!fyOpen) { bub.classList.remove('open'); return; }
  await freyjaLoadSteps();
  freyjaRender();
  bub.classList.add('open');
}

function freyjaRender() {
  const bub = document.getElementById('freyja-bubble');
  const parts = [`<div class="fy-head"><b>Woof! I'm Freyja.</b>
      <button class="fy-x" type="button" title="Close" onclick="freyjaToggle(false)">×</button></div>`];
  if (fySteps && !fySteps.all_done) {
    const n = fySteps.steps.filter(s => s.done).length;
    parts.push(`<div class="fy-sec"><div class="fy-title">First steps <span>${n} of ${fySteps.steps.length}</span></div>
      <div class="fy-bar"><i style="width:${Math.round(n / fySteps.steps.length * 100)}%"></i></div>
      <ol class="fy-steps">${fySteps.steps.map(s => `
        <li class="${s.done ? 'done' : ''}" ${s.done ? '' : `onclick="freyjaGo('${s.go}')" title="Take me there"`}>
          <span class="fy-tick">${s.done ? '✓' : ''}</span>
          <span><b>${esc(s.title)}</b>${s.done ? '' : `<br><small>${esc(s.how)}</small>`}</span></li>`).join('')}</ol></div>`);
  } else if (fySteps) {
    parts.push(`<div class="fy-sec fy-done">All set up. Good job! 🐾</div>`);
  }
  const help = SCREEN_HELP[fyScreen()];
  if (help) {
    parts.push(`<div class="fy-sec"><div class="fy-title">About this screen</div><p>${esc(help)}</p>
      <p class="fy-small">Click <span class="help-q">?</span> next to a section to read more.</p></div>`);
  }
  parts.push(`<div class="fy-links">
      <a href="${GUIDE_URL}" target="_blank" rel="noopener">User guide</a>
      <a href="#" onclick="freyjaToggle(false); openRating(); return false;">Rate Freyja</a>
      <a href="#" onclick="freyjaHide(); return false;">Hide me</a></div>`);
  bub.innerHTML = parts.join('');
}

function freyjaGo(where) {
  const f = FS_GO[where];
  fyGoing = true;
  try { if (f) f(); } finally { setTimeout(() => { fyGoing = false; if (fyOpen) freyjaRender(); }, 300); }
}

function freyjaHide() {
  fySet('hidden', '1');
  freyjaToggle(false);
  document.getElementById('freyja-buddy').classList.add('hidden');
}

function freyjaShow() {
  fySet('hidden', null);
  document.getElementById('freyja-buddy').classList.remove('hidden');
  freyjaToggle(true);
}

// Moving to another screen closes the bubble, so it never sits on top of the
// work, except when Freyja herself took the person there (a first step).
let fyGoing = false;
document.addEventListener('DOMContentLoaded', () => {
  const show = window.showScreen;
  window.showScreen = function (...args) {
    const r = show.apply(this, args);
    if (fyOpen) { if (fyGoing) freyjaRender(); else freyjaToggle(false); }
    return r;
  };
});

// ─── The long grey explanations fold behind "? How this works" ───
// Only the fixed ones written in the page (with no id: those with an id are
// filled by the screens with live information, and stay visible).
const FOLD_MIN = 140;
function foldHints(root) {
  (root || document).querySelectorAll('.hint:not([id]):not(.folded)').forEach(h => {
    if (h.closest('.login-box, #freyja-buddy, .modal-box') || h.textContent.trim().length < FOLD_MIN) return;
    h.classList.add('folded');
    const q = document.createElement('div');
    q.className = 'help-line';
    q.innerHTML = '<button type="button" class="help-q" title="Explain">?</button> <span>How this works</span>';
    q.addEventListener('click', () => {
      const open = h.classList.toggle('unfolded');
      q.querySelector('span').textContent = open ? 'Hide' : 'How this works';
    });
    h.parentNode.insertBefore(q, h);
  });
}
document.addEventListener('DOMContentLoaded', () => foldHints());
