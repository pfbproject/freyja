// Freyja — equipment rentals (rental.py): book, follow, extend, return, settle over the MOs.

let RNT_CUR = null;          // the rental open in the detail
let RNT_EQUIP = [];          // rented equipment (cost centres ticked rented)
let RNT_REASONS = [];        // extension reasons (cod rnt.rsn)
let RNT_LOCS = [];           // own warehouses / plants

const RNT_STAT = { BOOKED: ['Booked', '#1565c0'], RETURNED: ['Returned — to settle', '#c1560e'], SETTLED: ['Settled', '#2e7d32'],
                   CANCELLED: ['Cancelled', '#777'] };
const rntStat = s => `<span style="color:${(RNT_STAT[s] || [s, ''])[1]}; font-weight:700;">${(RNT_STAT[s] || [s])[0]}</span>`;
const rntMoney = v => v === null || v === undefined ? '—' : Number(v).toLocaleString('en-IE', { minimumFractionDigits: 2, maximumFractionDigits: 2 });

async function goToRentals(num) {
  showScreen('screen-rnt');
  document.querySelectorAll('.rnt-w').forEach(e => e.style.display = can('MFG', 2) ? '' : 'none');
  ensureSupplierList();
  if (!RNT_REASONS.length) { try { RNT_REASONS = await api('/codes/rnt.rsn'); } catch (e) { RNT_REASONS = []; } }
  if (num) { await rntOpen(num); return; }
  rntBack();
  await rntList();
}

function rntBack() {
  RNT_CUR = null;
  document.getElementById('rnt-detail').style.display = 'none';
  document.getElementById('rnt-listbox').style.display = '';
  setMsg('rnt-msg', '');
}

function rntNewToggle(on) {
  document.getElementById('rnt-new').style.display = on ? '' : 'none';
  if (!on) return;
  const none = !RNT_EQUIP.length;
  document.getElementById('rnt-n-none').style.display = none ? '' : 'none';
  document.getElementById('rnt-n-form').style.display = none ? 'none' : '';
  document.getElementById('rnt-n-btn').style.display = none ? 'none' : '';
  document.getElementById('rnt-n-ccn').innerHTML =
    RNT_EQUIP.map(c => `<option value="${esc(c.code)}">${esc(c.code)} — ${esc(c.name)}</option>`).join('');
  if (none) return;
  if (!document.getElementById('rnt-n-from').value) document.getElementById('rnt-n-from').value = todayIso();
  (RNT_LOCS.length ? Promise.resolve() : api('/locations').then(l => { RNT_LOCS = l.filter(x => x.fown && ['WH', 'PL'].includes(x.type)); })
    .catch(() => {})).then(() => {
    document.getElementById('rnt-n-loc').innerHTML = RNT_LOCS.map(l => `<option value="${l.id}">${esc(l.full)} — ${esc(l.name)}</option>`).join('');
    rntPlantDefault();
  });
  document.getElementById('rnt-n-sup').focus();
}

// What is rented, and until when — counted on the equipment's working days, like the server does.
function rntUntil() {
  const c = RNT_EQUIP.find(x => x.code === document.getElementById('rnt-n-ccn').value);
  const from = document.getElementById('rnt-n-from').value, n = parseInt(document.getElementById('rnt-n-days').value, 10) || 0;
  const rate = parseFloat(document.getElementById('rnt-n-rate').value) || 0;
  const wd = (c && c.days) || '1234567';
  const days = { 1: 'Mon', 2: 'Tue', 3: 'Wed', 4: 'Thu', 5: 'Fri', 6: 'Sat', 7: 'Sun' };
  const out = document.getElementById('rnt-n-until');
  if (c) document.getElementById('rnt-n-what').innerHTML = `<b>What you rent:</b> the machine <b>${esc(c.code)} — ${esc(c.name)}</b>.
    It is not a part: nothing goes into stock. It is a cost centre that the routing operations use (where the work is done);
    renting it opens its hours for those days. The PO gets a <i>fee</i> line for the days.
    ${c.loc_full ? `Its home plant is ${esc(c.loc_full)} — pick another plant below if it goes elsewhere this time.` : ''}`;
  if (!from || n < 1) { out.textContent = '—'; return; }
  let d = new Date(from + 'T00:00:00'), k = 0, guard = 0;
  const iso = x => x.getDay() === 0 ? 7 : x.getDay();
  if (!wd.includes(String(iso(d)))) { out.innerHTML = `<span style="color:#b00020;">${days[iso(d)]} is not a working day of ${esc(c ? c.code : '')} (${esc(wd)})</span>`; return; }
  while (guard++ < 400) {
    if (wd.includes(String(iso(d)))) { k++; if (k >= n) break; }
    d.setDate(d.getDate() + 1);
  }
  const ymd = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
  out.innerHTML = `<b>${days[iso(d)]} ${bomDay(ymd)}</b><br><span class="hint" style="margin:0;">${n} working day${n > 1 ? 's' : ''}
    (${esc(wd)})${rate ? ` · ${rntMoney(n * rate)}` : ''}</span>`;
}

// The plant: the equipment's own location, else the person's home location.
function rntPlantDefault() {
  const c = RNT_EQUIP.find(x => x.code === document.getElementById('rnt-n-ccn').value);
  const sel = document.getElementById('rnt-n-loc');
  const want = (c && c.loc) || (typeof homeLocId === 'function' ? homeLocId() : null);
  if (want && [...sel.options].some(o => Number(o.value) === Number(want))) sel.value = String(want);
  rntUntil();
}

const rntAlerts = list => list.map(a => `<div class="msg ${a.level === 'err' ? 'err' : a.level === 'info' ? 'ok' : 'warn'}"
  style="display:block; margin:4px 0;">${esc(a.text)}</div>`).join('');

async function rntList() {
  let r;
  try { r = await api(`/rentals?stat=${enc(document.getElementById('rnt-f-stat').value)}`); }
  catch (e) { setMsg('rnt-msg', esc(e.message), 'err'); return; }
  RNT_EQUIP = r.equipment;
  document.getElementById('rnt-uncovered').innerHTML = r.uncovered.length ? `<div class="msg warn" style="display:block; margin-bottom:10px;">
    <b>Planned on rented equipment with no rental booked:</b><br>${r.uncovered.map(u =>
      `<a href="#" onclick="goToMos(${u.mo}); return false;">${esc(u.num)}</a> op ${u.opr} on ${esc(u.ccn)}, ${bomDay(u.dstart)} → ${bomDay(u.dend)}
       (${u.days} day${u.days > 1 ? 's' : ''} not covered)`).join('<br>')} — book the rental, or move the order.</div>` : '';
  document.getElementById('rnt-tbody').innerHTML = r.rentals.map(x => `
    <tr style="cursor:pointer;" onclick="rntOpen('${esc(x.num)}')">
      <td><b>${esc(x.num)}</b></td><td>${esc(x.ccn_code)} <span class="hint" style="margin:0;">${esc(x.ccn_name)} · ${esc(x.sup_code)}</span></td>
      <td>${bomDay(x.dfrom)}</td><td>${x.booked_days} d</td>
      <td>${x.kept_days ? x.kept_days + ' d' : x.current_days + ' d'}${x.extra_days ? ` <span class="flag flag-over">+${x.extra_days}</span>` : ''}</td>
      <td>${rntStat(x.stat)}</td><td class="num">${rntMoney(x.total)}</td>
      <td class="num">${qtyFmt(x.hours_used)} / ${qtyFmt(x.hours_avail)} h${x.utilisation !== null ? ` <span class="hint" style="margin:0;">${x.utilisation}%</span>` : ''}</td>
      <td>${x.mos || ''}</td>
      <td>${x.alerts.length ? `<span class="flag ${x.alerts.some(a => a.level === 'err') ? 'flag-late' : 'flag-short'}" title="${esc(x.alerts.map(a => a.text).join(' · '))}">${x.alerts.length} to look at</span>` : ''}</td></tr>`).join('')
    || '<tr><td colspan="10" class="empty-msg">No rental.</td></tr>';
}

async function rntBook() {
  const v = id => document.getElementById(id).value;
  try {
    const r = await api('/rentals', 'POST', { ccn: v('rnt-n-ccn'), supplier: v('rnt-n-sup').trim(), dfrom: v('rnt-n-from'),
      days: parseInt(v('rnt-n-days'), 10) || 0, hday: parseFloat(v('rnt-n-hday')) || 8, drate: parseFloat(v('rnt-n-rate')),
      loc_id: parseInt(v('rnt-n-loc'), 10) || null,
      note: v('rnt-n-note').trim() || null });
    rntNewToggle(false);
    RNT_CUR = r; rntRender();
    setMsg('rnt-msg', `${esc(r.num)} booked — draft PO ${esc(r.po_num)} made; send it from Purchase orders.`, 'ok');
  } catch (e) { setMsg('rnt-msg', esc(e.message), 'err'); }
}

async function rntOpen(num, reason, mo) {
  const q = new URLSearchParams();
  if (reason) q.set('reason', reason);
  if (mo) q.set('mo', mo);
  try { RNT_CUR = await api(`/rentals/${enc(num)}${q.toString() ? '?' + q : ''}`); } catch (e) { setMsg('rnt-msg', esc(e.message), 'err'); return; }
  rntRender();
}

function rntRender() {
  const r = RNT_CUR;
  document.getElementById('rnt-listbox').style.display = 'none';
  document.getElementById('rnt-detail').style.display = '';
  document.getElementById('rnt-title').innerHTML = `${esc(r.num)} — ${esc(r.ccn_code)} ${esc(r.ccn_name)} &nbsp; ${rntStat(r.stat)}`;
  document.getElementById('rnt-print').onclick = () => printDoc(`/print/rental/${enc(r.num)}`);
  document.getElementById('rnt-info').innerHTML = [
    `<b>From</b> ${esc(r.sup_code)} ${esc(r.sup_name)}`,
    `<b>PO</b> ${r.po ? `<span class="link" onclick="openPO(${r.po})">${esc(r.po_num)}</span>` : '—'}`,
    `<b>Booked</b> ${bomDay(r.dfrom)} → ${bomDay(r.dbook)} (${r.booked_days} d)`,
    r.extra_days ? `<b>Kept until</b> ${bomDay(r.dret || r.dto)} <span class="flag flag-over">+${r.extra_days} d</span>` : '',
    r.dret ? `<b>Returned</b> ${bomDay(r.dret)}` : '',
    `${qtyFmt(r.hday)} h a day at ${rntMoney(r.drate)} ${esc(r.cur)}`,
    `<b>Plant</b> ${esc(r.loc_full)}`,
    `<b>Department</b>${depHeadSelect('rnt', r.id, r.dep_code, r.own, can('MFG', 2) && r.stat !== 'CANCELLED', 'rntReload()')}`,
  ].filter(Boolean).join(' &nbsp;·&nbsp; ');
  document.getElementById('rnt-alerts').innerHTML = rntAlerts(r.alerts || []);
  const k = (label, val, sub, cls = '') => `<div class="prj-kpi ${cls}"><div class="k">${label}</div><div class="v">${val}</div>
    <div class="s">${sub || ''}</div></div>`;
  document.getElementById('rnt-kpis').innerHTML = [
    k('Booked days', rntMoney(r.base), `${r.booked_days} d × ${rntMoney(r.drate)}`),
    k('Extra days', rntMoney(r.ext), r.extra_days ? `${r.extra_days} d` : 'none'),
    k('Incident fees', rntMoney(r.fees_total), `${r.fees.length} fee${r.fees.length === 1 ? '' : 's'}`),
    k('Total', rntMoney(r.total), esc(r.cur)),
    k('Used', `${qtyFmt(r.hours_used)} / ${qtyFmt(r.hours_avail)} h`, r.utilisation !== null ? `${r.utilisation}% — idle ${rntMoney(r.idle_cost)}` : ''),
    k('Cost / hour used', rntMoney(r.per_hour), `planned ${rntMoney(r.planned_per_hour)}`,
      r.per_hour === null ? '' : r.per_hour > r.planned_per_hour + 0.005 ? 'bad' : 'good'),
  ].join('');

  // actions: one small card each
  const w2 = can('MFG', 2), w3 = can('MFG', 3), a = [];
  const card = (title, body, wide) => `<div class="rnt-act${wide ? ' wide' : ''}"><div class="rnt-act-h">${title}</div><div class="rnt-act-b">${body}</div></div>`;
  const moOpts = (r.usage || []).map(u => `<option value="${esc(u.num)}">${esc(u.num)} — ${esc(u.msku || '')}</option>`).join('');
  const retDay = todayIso() > r.dto ? todayIso() : (todayIso() < r.dfrom ? r.dfrom : todayIso());
  if (r.stat === 'BOOKED' && w2) {
    a.push(card('Keep it longer', `<input id="rnt-x-days" type="number" min="1" step="1" value="1" class="cell-input num" style="width:60px;"> day(s)
      <input id="rnt-x-note" type="text" class="cell-input" placeholder="why (optional)" style="flex:1; min-width:120px;">
      <button class="act-btn" id="rnt-x-btn" onclick="rntExtend()">Add the days</button>`));
    a.push(card('Back to the rental company', `last day kept <input id="rnt-ret" type="date" class="cell-input" value="${retDay}" style="width:150px;">
      <button class="act-btn primary" id="rnt-ret-btn" onclick="rntReturn()">Record the return</button>`));
  }
  if (['BOOKED', 'RETURNED'].includes(r.stat) && w2) {
    a.push(card('Incident — damage, over-usage', `<input id="rnt-f-mo" list="rnt-mo-list" class="cell-input" placeholder="MO" style="width:110px;">
      <datalist id="rnt-mo-list">${moOpts}</datalist>
      <input id="rnt-f-amt" type="number" min="0" step="0.01" class="cell-input num" placeholder="amount" style="width:90px;">
      <input id="rnt-f-txt" type="text" class="cell-input" placeholder="what happened" style="flex:1; min-width:120px;">
      <button class="act-btn" id="rnt-f-btn" onclick="rntFee()">Add to the PO</button>`));
  }
  if (r.stat === 'RETURNED' && w3) {
    const p = r.proposal;
    const opts = RNT_REASONS.filter(c => c.fact !== 0).map(c => `<option value="${esc(c.code)}" ${c.code === r.reason ? 'selected' : ''}>${esc(c.name)}</option>`).join('');
    a.push(card('Settle — put the cost on the MOs', `${r.extra_days ? `<div class="hint" style="margin:0 0 6px; width:100%;">Kept <b>${r.extra_days} day(s)</b>
        longer than booked. <b>Proposed:</b> ${esc(p ? p.why : '')}</div>
      <label>Why <select id="rnt-s-rsn" class="cell-input" style="width:200px;" onchange="rntPreview()">${opts}</select></label>
      <input id="rnt-s-mo" list="rnt-mo-list" class="cell-input" placeholder="MO that pays" value="${esc(r.reason_mo || '')}"
             style="width:130px; ${r.reason_rule === 'MO' ? '' : 'display:none;'}" onchange="rntPreview()">` : ''}
      <input id="rnt-s-note" type="text" class="cell-input" placeholder="note (optional)" style="flex:1; min-width:140px;">
      <button class="act-btn primary" id="rnt-s-btn" onclick="if (armed(this)) rntSettle()">Settle</button>`, true));
  }
  if (r.stat === 'BOOKED' && w2 && !(r.usage || []).some(u => u.hours)) {
    a.push(card('Not needed after all', `<button class="act-btn" onclick="if (armed(this)) rntCancel()">Cancel the rental and its draft PO</button>`));
  }
  document.getElementById('rnt-acts').innerHTML = a.join('');

  document.getElementById('rnt-split-state').textContent = r.stat === 'SETTLED'
    ? `— settled${r.reason ? ', extra days: ' + ((RNT_REASONS.find(c => c.code === r.reason) || {}).name || r.reason) + (r.reason_mo ? ' → ' + r.reason_mo : '') : ''}`
    : '— preview, not on the MOs yet';
  document.getElementById('rnt-usage').innerHTML = (r.usage || []).map(u => `<tr>
      <td><a href="#" onclick="goToMos(${u.mo}); return false;"><b>${esc(u.num)}</b></a></td><td>${esc(u.msku || '')}</td>
      <td>${u.dfirst ? bomDay(u.dfirst) + (u.dlast !== u.dfirst ? ' → ' + bomDay(u.dlast) : '') : ''}</td>
      <td class="num">${qtyFmt(u.hours)}</td><td class="num">${u.share}%</td><td class="num">${rntMoney(u.base)}</td>
      <td class="num">${u.ext ? rntMoney(u.ext) : ''}</td><td class="num">${u.fee ? rntMoney(u.fee) : ''}</td>
      <td class="num"><b>${rntMoney(u.total)}</b></td><td class="num">${rntMoney(u.mach)}</td>
      <td class="num" style="color:${u.adj > 0.005 ? '#c62828' : '#2e7d32'};">${rntMoney(u.adj)}</td></tr>`).join('')
    + (r.unallocated ? `<tr><td colspan="8"><i>Not charged to any MO (nothing reported on it)</i></td><td class="num">${rntMoney(r.unallocated)}</td><td colspan="2"></td></tr>` : '')
    + (r.to_claim ? `<tr><td colspan="8"><i>Claimed from the rental company</i></td><td class="num">${rntMoney(r.to_claim)}</td><td colspan="2"></td></tr>` : '')
    || '<tr><td colspan="11" class="empty-msg">Nothing reported on it yet.</td></tr>';
  document.getElementById('rnt-lines').innerHTML = (r.lines || []).map(l => `<tr>
      <td>${esc(l.po)} / ${l.line}</td><td>${esc(l.fee)}</td><td>${esc(l.txt || '')}</td><td class="num">${qtyFmt(l.qty)}</td>
      <td class="num">${rntMoney(l.amount)}</td><td>${esc(l.mo_num || '')}</td></tr>`).join('')
    || '<tr><td colspan="6" class="empty-msg">No PO line.</td></tr>';
}

async function rntReload() { await rntOpen(RNT_CUR.num); }

async function rntPreview() {
  const rsn = document.getElementById('rnt-s-rsn')?.value, mo = document.getElementById('rnt-s-mo')?.value.trim();
  const note = document.getElementById('rnt-s-note')?.value || '';
  await rntOpen(RNT_CUR.num, rsn, mo);
  if (document.getElementById('rnt-s-note')) document.getElementById('rnt-s-note').value = note;
}

async function rntAct(path, body, msg) {
  try {
    RNT_CUR = await api(`/rentals/${enc(RNT_CUR.num)}/${path}`, 'POST', body);
    rntRender();
    setMsg('rnt-msg', msg(RNT_CUR), 'ok');
  } catch (e) { setMsg('rnt-msg', esc(e.message), 'err'); }
}

function rntExtend() {
  const days = parseInt(document.getElementById('rnt-x-days').value, 10) || 0;
  rntAct('extend', { days, note: document.getElementById('rnt-x-note').value.trim() || null },
         r => `Kept until ${bomDay(r.dto)} — ${days} day(s) added to ${esc(r.po_num)}.`);
}
function rntReturn() {
  rntAct('return', { dret: document.getElementById('rnt-ret').value || null },
         r => `Returned ${bomDay(r.dret)}${r.extra_days ? ` — ${r.extra_days} extra day(s) on the PO` : ''}. Check the invoice, then settle.`);
}
function rntFee() {
  rntAct('fee', { mo: document.getElementById('rnt-f-mo').value.trim(), amount: parseFloat(document.getElementById('rnt-f-amt').value),
                  txt: document.getElementById('rnt-f-txt').value.trim() }, r => `Incident fee added to ${esc(r.po_num)}.`);
}
function rntSettle() {
  rntAct('settle', { reason: document.getElementById('rnt-s-rsn')?.value || null, mo: document.getElementById('rnt-s-mo')?.value.trim() || null,
                     note: document.getElementById('rnt-s-note')?.value.trim() || null },
         r => `Settled — ${rntMoney(r.total)} ${esc(r.cur)} put on ${r.usage.length} MO(s).`);
}
function rntCancel() { rntAct('cancel', {}, r => `${esc(r.num)} cancelled.`); }

async function rntReasons() {
  const box = document.getElementById('rnt-reasons');
  if (box.innerHTML) { box.innerHTML = ''; return; }
  let r;
  try { r = await api('/rentals/reasons?months=12'); } catch (e) { setMsg('rnt-msg', esc(e.message), 'err'); return; }
  box.innerHTML = `<h4 style="margin:6px 0 4px;">Extra rental days by reason — since ${bomDay(r.since)}</h4>
    <table class="stock-table" data-plain style="max-width:720px;"><thead><tr><th>Reason</th><th class="num">Rentals</th>
      <th class="num">Extra days</th><th class="num">Share</th><th class="num">Cost (${esc(r.cur)})</th></tr></thead>
    <tbody>${r.reasons.map(x => `<tr><td>${esc(x.name)}</td><td class="num">${x.rentals}</td><td class="num">${x.days}</td>
      <td class="num"><span style="display:inline-block; height:8px; width:${x.pct}px; background:var(--orange); margin-right:6px;"></span>${x.pct}%</td>
      <td class="num">${rntMoney(x.cost)}</td></tr>`).join('') || '<tr><td colspan="5" class="empty-msg">No rental settled with extra days yet.</td></tr>'}</tbody></table>
    <div class="hint">If absence keeps coming up, the answer is a second qualified person — not cheaper rentals.</div>`;
}
