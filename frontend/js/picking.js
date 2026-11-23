// Freyja — picking (Sales > Picking).
// For a warehouse that uses picking: the confirmed orders to pick, making and
// printing a picking list (bins decided and held), entering what was picked,
// which posts the delivery and opens the delivery note.

let PICK_LOCS = [];
let PICK_DONE = null;       // the list being confirmed
let PICK_MODE = 'SO';       // SO = sales orders (Sales > Picking) · MO = components for production

async function goToPicking(mode) {
  if (mode) PICK_MODE = mode;
  const mo = PICK_MODE === 'MO';
  showScreen('screen-pick', PICK_MODE);
  document.getElementById('pick-badge').innerHTML = mo ? 'Production<br>picking' : 'Picking';
  document.getElementById('pick-todo-title').textContent = mo ? 'Manufacturing orders to pick' : 'Orders to pick';
  document.getElementById('pick-todo-head').innerHTML = mo
    ? '<tr><th style="width:12%;">Order</th><th>Part made</th><th style="width:12%;">Start</th><th style="width:26%;">Components</th><th style="width:170px;"></th></tr>'
    : '<tr><th style="width:12%;">Order</th><th>Customer</th><th style="width:12%;">Promised</th><th style="width:26%;">Lines</th><th style="width:170px;"></th></tr>';
  document.getElementById('pick-todo-hint').textContent = mo
    ? 'Released manufacturing orders with components still to issue here (backflushed ones are not picked), the earliest start first. Validating the list issues what was picked to the order.'
    : 'Confirmed orders with something left to pick here, the oldest promised date first. A picking list takes what is in stock now; what is missing stays on the order.';
  document.getElementById('pick-open-for').textContent = mo ? 'For' : 'Customer';
  document.getElementById('pick-post-btn').textContent = mo ? 'Issue to the order' : 'Post the delivery';
  try { PICK_LOCS = await api('/picking/locations'); } catch (e) { PICK_LOCS = []; }
  const mine = PICK_LOCS.filter(l => l.fpick && l.mine);
  const sel = document.getElementById('pick-loc');
  const keep = sel.value;
  sel.innerHTML = mine.map(l => `<option value="${l.id}">${esc(l.full)} — ${esc(l.name)}</option>`).join('');
  if (keep && mine.some(l => String(l.id) === keep)) sel.value = keep;
  else if (homeLocId() && mine.some(l => l.id === homeLocId())) sel.value = homeLocId();
  document.getElementById('pick-none').style.display = mine.length ? 'none' : '';
  document.getElementById('pick-body').style.display = mine.length ? '' : 'none';
  closePickDone();
  if (mine.length) loadPicking();
}

async function loadPicking() {
  const loc = document.getElementById('pick-loc').value;
  if (!loc) return;
  const edit = can('DEL', 2);
  try {
    const mo = PICK_MODE === 'MO';
    const [todo, open] = await Promise.all([api(mo ? `/mo/to-pick?loc_id=${loc}` : `/picking/to-pick?loc_id=${loc}`),
                                            api(`/picking?loc_id=${loc}&src=${PICK_MODE}`)]);
    document.getElementById('pick-todo').innerHTML = mo ? todo.map(o => {
      const all = o.ready === o.nlines, none = !o.lines.some(l => l.available > 0);
      const state = all ? `${o.nlines} component(s), all in stock`
        : none ? `<span class="hint" style="margin:0;">${o.nlines} component(s), nothing in stock</span>`
        : `${o.ready} of ${o.nlines} component(s) fully in stock`;
      return `<tr><td><b>${esc(o.num)}</b></td><td>${esc(o.msku)} — ${esc(o.part_name)} <span class="hint" style="margin:0;">× ${qtyFmt(o.mqty)}</span></td>
        <td>${esc(o.mstart ?? '')}</td>
        <td title="${esc(o.lines.map(l => `${l.sku}: ${qtyFmt(l.to_pick)} to pick, ${qtyFmt(l.available)} available`).join('\n'))}">${state}</td>
        <td>${edit && !none ? `<button class="act-btn small primary" onclick="makeMoPicking(${o.id})">Picking list</button>` : ''}</td></tr>`;
    }).join('') || '<tr><td colspan="5" class="empty-msg">No component to pick here.</td></tr>'
    : todo.map(o => {
      const all = o.ready === o.nlines, none = !o.lines.some(l => l.available > 0);
      const state = (o.emergency ? '<span class="flag flag-emg" title="Goods ordered in emergency for this order have arrived — a customer is waiting">emergency arrived</span> ' : '') +
        (o.blocked ? '<span class="flag flag-late">customer on hold</span>'
        : all ? `${o.nlines} line(s), all in stock`
        : none ? `<span class="hint" style="margin:0;">${o.nlines} line(s), nothing in stock</span>`
        : `${o.ready} of ${o.nlines} line(s) fully in stock`);
      return `<tr><td><b>${esc(o.num)}</b>${o.cref ? `<div class="hint" style="margin:0;">${esc(o.cref)}</div>` : ''}</td>
        <td>${esc(o.customer_name)}</td><td>${esc(o.promised ?? '')}</td>
        <td title="${esc(o.lines.map(l => `${l.sku}: ${qtyFmt(l.to_pick)} to pick, ${qtyFmt(l.available)} available`).join('\n'))}">${state}</td>
        <td>${edit && !none && !o.blocked ? `<button class="act-btn small primary" onclick="makePicking(${o.id})">Picking list</button>` : ''}</td></tr>`;
    }).join('') || '<tr><td colspan="5" class="empty-msg">Nothing to pick here.</td></tr>';
    document.getElementById('pick-open').innerHTML = open.map(p => `<tr>
        <td><b>${esc(p.num)}</b></td><td>${esc(p.so_num)}</td><td>${esc(p.customer_name)}</td>
        <td>${esc(utcLocal(p.dcre))}</td><td>${p.dprt ? 'yes' : '<span class="flag flag-late">not yet</span>'}</td><td>${p.nlines}</td>
        <td class="nowrap"><button class="act-btn small" onclick="printPicking(${p.id})">Print</button>
          ${edit ? `<button class="act-btn small primary" onclick="openPickDone(${p.id})">Picking done</button>
          <button class="act-btn small" onclick="if (armed(this)) cancelPicking(${p.id})">Cancel</button>` : ''}</td></tr>`).join('')
      || '<tr><td colspan="7" class="empty-msg">No open picking list.</td></tr>';
  } catch (e) { setMsg('pick-msg', esc(e.message), 'err'); }
}

function printPicking(id) {
  printDoc(`/print/picking/${id}`);
  setTimeout(loadPicking, 1500);         // "printed" shows up
}

async function makePicking(soId) {
  const loc = parseInt(document.getElementById('pick-loc').value, 10);
  try {
    const p = await api('/picking', 'POST', { so_id: soId, loc_id: loc });
    setMsg('pick-msg', `${esc(p.num)} made — ${p.lines.length} line(s) to pick` +
      (p.missing.length ? `; not in stock, stays on the order: ${p.missing.map(esc).join(', ')}` : '') + '.', 'ok');
    printPicking(p.id);
    loadPicking();
  } catch (e) { setMsg('pick-msg', esc(e.message), 'err'); }
}

async function makeMoPicking(moId) {
  try {
    const r = await api(`/mo/${moId}/picking`, 'POST', {});
    setMsg('pick-msg', `${esc(r.picking.num)} made for ${esc(r.num)}` +
      (r.missing.length ? `; not in stock, stays to issue: ${r.missing.map(esc).join(', ')}` : '') + '.', 'ok');
    printPicking(r.picking.id);
    loadPicking();
  } catch (e) { setMsg('pick-msg', esc(e.message), 'err'); }
}

async function cancelPicking(id) {
  try {
    const p = await api(`/picking/${id}/cancel`, 'POST');
    setMsg('pick-msg', `${esc(p.num)} cancelled — its lines are to pick again.`, 'ok');
    closePickDone();
    loadPicking();
  } catch (e) { setMsg('pick-msg', esc(e.message), 'err'); }
}

async function openPickDone(id) {
  try { PICK_DONE = await api(`/picking/${id}`); } catch (e) { setMsg('pick-msg', esc(e.message), 'err'); return; }
  document.getElementById('pick-done-title').textContent =
    `${PICK_DONE.num} — ${PICK_DONE.so_num} — ${PICK_DONE.customer_name}`;
  document.getElementById('pick-done-lines').innerHTML = PICK_DONE.lines.map(l => `<tr>
      <td><b>${esc(l.bin ?? '—')}</b></td><td>${esc(l.sku)}</td><td>${esc(l.name)}</td>
      <td class="num">${qtyFmt(l.qty)} ${esc(l.uni ?? '')}</td>
      <td><input class="cell-input edit num pick-q" data-line="${l.line}" type="number" min="0" max="${l.qty}" step="any"
           value="${l.qty}" style="width:90px;">${l.trk ? `<input class="cell-input edit pick-n" data-line="${l.line}" style="width:160px; display:block; margin-top:3px;"
           value="${esc(l.suggest || '')}" title="The ${l.trk === 'S' ? 'serial' : 'lot'} numbers actually taken (suggested: the oldest first)">` : ''}</td></tr>`).join('');
  document.getElementById('pick-done-box').style.display = '';
  setMsg('pick-msg', '');
  document.querySelector('.pick-q')?.focus();
}

function closePickDone() {
  PICK_DONE = null;
  document.getElementById('pick-done-box').style.display = 'none';
}

async function postPickDone() {
  if (!PICK_DONE) return;
  const lines = [...document.querySelectorAll('.pick-q')].map(i => {
    const n = document.querySelector(`.pick-n[data-line="${i.dataset.line}"]`);
    return { line: parseInt(i.dataset.line, 10), qty: i.value === '' ? 0 : parseFloat(i.value), nums: n && n.value.trim() ? n.value.trim() : null };
  });
  try {
    const r = await api(`/picking/${PICK_DONE.id}/done`, 'POST', { lines });
    const mo = PICK_DONE.src_type === 'MO';
    setMsg('pick-msg', `${mo ? 'Issue' : 'Delivery'} ${esc(r.delivery.num)} posted` +
      (r.short.length ? ` — short, stays ${mo ? 'to issue' : 'on the order'}: ${r.short.map(esc).join(', ')}` : '') + '.', 'ok');
    closePickDone();
    printDoc(`/print/move/${r.delivery.id}`);
    loadPicking();
  } catch (e) { setMsg('pick-msg', esc(e.message), 'err'); }
}
