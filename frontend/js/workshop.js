// Freyja — the workshop (workshop.py, bikes.py, 1.1).
// Four tabs: the jobs, the planning, the warranty claims on suppliers, and the passport of one bike.

let WS_SET = null, WS_JOB = null, WS_PASS = null, WS_TAB = 'jobs';
const WS_STAT = { BOOKED: ['Booked', '#8a6d00'], IN: ['On the stand', '#1b6fb0'], WAIT: ['Waiting for parts', '#b26a00'], DONE: ['Finished', '#2e7d32'], OUT: ['Collected', '#666'], CANCELLED: ['Cancelled', '#b00020'],
                  OPEN: ['To send', '#8a6d00'], SENT: ['Sent', '#1b6fb0'], ACCEPTED: ['Accepted', '#2e7d32'], REFUSED: ['Refused', '#b00020'] };
const WS_PAY = { C: 'Customer', W: 'Warranty', G: 'Goodwill' };
const wsStat = s => `<b style="color:${(WS_STAT[s] || [])[1] || 'inherit'};">${esc((WS_STAT[s] || [s])[0])}</b>`;
const wsEl = id => document.getElementById(id);
const wsWar = w => (!w ? '' : w.until ? `<span class="flag ${w.ok ? 'flag-cheap' : 'flag-over'}">warranty ${w.ok ? 'until' : 'ended'} ${fmtDate(w.until)}</span>` : `<span class="hint" style="margin:0;">${esc(w.why)}</span>`);
const wsOpts = (rows, val, empty) => (empty === undefined ? '' : `<option value="">${empty}</option>`) + rows.map(([v, t]) => `<option value="${esc(v)}" ${String(v) === String(val ?? '') ? 'selected' : ''}>${esc(t)}</option>`).join('');

async function goToWorkshop(tab = 'jobs', id) {
  showScreen('screen-wsj', tab);
  try { WS_SET = await api('/workshop/setup'); } catch (e) { setMsg('ws-msg', esc(e.message), 'err'); return; }
  ensureCustomerList();
  await wsTab(tab);
  if (id) await wsOpen(id);
}

async function wsTab(tab) {
  WS_TAB = tab;
  ['jobs', 'plan', 'claims', 'pass'].forEach(t => {
    wsEl('ws-tab-btn-' + t).classList.toggle('active', t === tab);
    wsEl('ws-tab-' + t).style.display = t === tab ? '' : 'none';
  });
  if (typeof markNavActive === 'function') markNavActive('screen-wsj', tab);
  setMsg('ws-msg', '');
  await ({ jobs: wsList, plan: wsPlan, claims: wsClaims, pass: wsFind })[tab]();
}
const wsTry = async (fn, ok) => { try { const r = await fn(); if (ok) setMsg('ws-msg', ok, 'ok'); return r; } catch (e) { setMsg('ws-msg', esc(e.message), 'err'); return null; } };

// ═════════ Jobs ═════════

async function wsList() {
  const r = await wsTry(() => api(`/workshop?stat=${enc(wsEl('ws-f-stat').value)}&q=${enc(wsEl('ws-f-q').value)}`));
  if (!r) return;
  wsEl('ws-new-btn').style.display = can('DEL', 2) ? '' : 'none';
  wsEl('ws-list').innerHTML = r.map(j => `<tr style="cursor:pointer;" onclick="wsOpen(${j.id})"><td><b>${esc(j.num)}</b></td><td>${wsStat(j.stat)}</td>
    <td>${esc(j.bike || '')} ${j.snum ? `<span class="hint" style="margin:0;">${esc(j.snum)}</span>` : ''}</td><td>${esc(j.trd_name)}</td><td>${esc((j.fault || '').slice(0, 90))}</td>
    <td>${fmtDate(j.dplan)} ${j.late ? '<span class="flag flag-late">late</span>' : ''}</td><td>${esc(j.mech_name || '')}</td><td class="num">${j.mins ? qtyFmt(j.mins) + ' min' : ''}</td></tr>`).join('')
    || '<tr><td colspan="8" class="empty-msg">No job here.</td></tr>';
}

// New: one of ours, found by its number; or any other bike, in words.
function wsNew(pre) {
  WS_JOB = null;
  const box = wsEl('ws-detail');
  box.style.display = '';
  box.innerHTML = `<h3 style="margin:0 0 8px;">New workshop job</h3>
    <div class="opt-picks">
      <label class="opt-pick">Bike<select id="wn-kind" class="small-input" onchange="wsNewKind()"><option value="own">one we sold or made</option><option value="other">another brand</option></select></label>
      <label class="opt-pick wn-own">Find it<input id="wn-q" class="small-input" style="width:230px;" placeholder="serial number, bike or customer" onkeydown="if (event.key === 'Enter') wsNewFind()"></label>
      <button class="act-btn small wn-own" onclick="wsNewFind()">Find</button>
      <label class="opt-pick wn-other">Brand and model<input id="wn-bike" class="small-input" style="width:230px;" maxlength="120" placeholder="Giant Defy, blue"></label>
      <label class="opt-pick wn-other">Frame number<input id="wn-num" class="small-input" style="width:150px;" maxlength="40"></label></div>
    <div id="wn-found" class="opt-models" style="margin:8px 0;"></div>
    <div class="opt-picks">
      <label class="opt-pick">Customer<input id="wn-cus" list="customer-list" class="small-input" style="width:150px;" placeholder="code"></label>
      <label class="opt-pick">Workshop<select id="wn-loc" class="small-input">${wsOpts(WS_SET.locations.map(l => [l.id, `${l.full} — ${l.name}`]), homeLocId())}</select></label>
      <label class="opt-pick">Day<input id="wn-day" type="date" class="small-input" value="${todayIso()}"></label>
      <label class="opt-pick">Mechanic<select id="wn-mech" class="small-input">${wsOpts(WS_SET.mechanics.map(m => [m.code, m.name]), '', 'nobody yet')}</select></label></div>
    <label style="display:block; margin:8px 0;">What is wrong<br><textarea id="wn-fault" class="searchable" rows="2" maxlength="1000" style="width:100%; box-sizing:border-box; font:inherit;"></textarea></label>
    <button class="act-btn primary" onclick="wsCreate()">Book the job</button> <button class="act-btn" onclick="wsClose()">Close</button>`;
  wsNewKind();
  if (pre) { wsEl('wn-q').value = pre.num; wsNewPick(pre.sku, pre.num, pre.name, pre.customer_code || ''); }
  box.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
}
function wsNewKind() {
  const own = wsEl('wn-kind').value === 'own';
  document.querySelectorAll('#ws-detail .wn-own').forEach(e => { e.style.display = own ? '' : 'none'; });
  document.querySelectorAll('#ws-detail .wn-other').forEach(e => { e.style.display = own ? 'none' : ''; });
  const f = wsEl('wn-found'); f.innerHTML = ''; delete f.dataset.sku; delete f.dataset.num;
}
async function wsNewFind() {
  const r = await wsTry(() => api('/bikes?limit=8&q=' + enc(wsEl('wn-q').value)));
  if (r) wsEl('wn-found').innerHTML = r.map(b => `<button type="button" class="opt-model" onclick='wsNewPick(${[b.sku, b.num, b.name, b.customer_code || ''].map(x => esc(JSON.stringify(x))).join(', ')})'>
    <b>${esc(b.num)}</b><span>${esc(b.name)}</span><span class="hint" style="margin:0;">${b.customer ? `${esc(b.customer)}, ${fmtDate(b.sold)}` : 'not sold'}</span>${wsWar(b.warranty)}</button>`).join('') || '<span class="hint">No bike with that. Is it another brand?</span>';
}
function wsNewPick(sku, num, name, cus) {
  const f = wsEl('wn-found');
  f.dataset.sku = sku; f.dataset.num = num;
  f.innerHTML = `<div class="opt-model on stock"><b>${esc(num)}</b><span>${esc(name)}</span></div>`;
  if (cus) wsEl('wn-cus').value = cus;
}
async function wsCreate() {
  const own = wsEl('wn-kind').value === 'own', f = wsEl('wn-found').dataset;
  if (own && !f.sku) { setMsg('ws-msg', 'Find the bike first, or choose "another brand".', 'err'); return; }
  const j = await wsTry(() => api('/workshop', 'POST', { customer: wsEl('wn-cus').value.trim() || null, loc_id: parseInt(wsEl('wn-loc').value, 10) || null, sku: own ? f.sku : null,
    snum: own ? f.num : wsEl('wn-num').value.trim() || null, bike: own ? null : wsEl('wn-bike').value.trim(), fault: wsEl('wn-fault').value, dplan: wsEl('wn-day').value || null, mech: wsEl('wn-mech').value }));
  if (j) { WS_JOB = j; wsRender(); wsList(); setMsg('ws-msg', `${esc(j.num)} booked. Print it to go with the bike.`, 'ok'); }
}
function wsClose() { WS_JOB = null; wsEl('ws-detail').style.display = 'none'; }

async function wsOpen(id) {
  if (WS_TAB !== 'jobs') await wsTab('jobs');
  const j = await wsTry(() => api('/workshop/' + id));
  if (j) { WS_JOB = j; setMsg('ws-msg', ''); wsRender(); wsEl('ws-detail').scrollIntoView({ behavior: 'smooth', block: 'nearest' }); }
}

function wsRender() {
  const j = WS_JOB, box = wsEl('ws-detail'), live = ['BOOKED', 'IN', 'WAIT'].includes(j.stat), ed = live && can('DEL', 2), dis = ed ? '' : 'disabled', cur = esc(j.cur || '');
  const btn = (a, t, main) => `<button class="act-btn${main ? ' primary' : ''}" onclick="${a === 'done' || a === 'cancel' ? 'if (armed(this)) ' : ''}wsAct('${a}')">${t}</button>`;
  const t = j.totals, line = l => `<tr><td>${l.line}</td>
      <td>${l.kind === 'P' ? `<b>${esc(l.sku)}</b> ${esc(l.part_name)}` : `${esc(l.txt || l.lab_name || 'Labour')} <span class="hint" style="margin:0;">labour</span>`}
        ${l.osku ? `<div class="hint" style="margin:0;">replaces ${l.osku === l.sku ? 'the one on it' : esc(l.osku)}${l.onum ? ` (${esc(l.onum)})` : ''} ${wsWar(l.warranty)}</div>` : ''}
        ${l.claim ? `<div class="hint" style="margin:0;"><a href="#" onclick="wsClaimOpen(${l.claim.id}); return false;">${esc(l.claim.num)}</a> ${wsStat(l.claim.stat)}${live && l.claim.stat === 'REFUSED' && l.payer === 'W' ? ' <span class="flag flag-late">choose who pays</span>' : ''}</div>`
          : ed && l.kind === 'P' && l.payer === 'W' ? `<button class="act-btn small" title="The supplier has to agree first, or sends the part. The job waits. Otherwise the claim opens by itself when the job is finished." onclick="wsClaimNow(${l.line})">Claim now</button>` : ''}
        ${l.kind === 'P' && l.trk ? `<div class="hint" style="margin:0;">new serial number ${ed ? `<input class="cell-input edit" style="width:130px;" value="${esc(l.nnum || '')}" placeholder="the oldest" onchange="wsLine(${l.line}, { nnum: this.value })">` : esc(l.nnum || '')}</div>` : ''}</td>
      <td class="num nowrap">${ed ? `<input type="number" min="0" step="any" class="cell-input edit" style="width:70px; text-align:right;" value="${l.qty}" onchange="wsLine(${l.line}, { qty: parseFloat(this.value) })">` : qtyFmt(l.qty)} ${l.kind === 'L' ? 'min' : esc(l.uni || '')}
        ${l.free !== null && l.free !== undefined && l.free < l.qty ? `<div><span class="flag flag-late">${qtyFmt(l.free)} in stock</span></div>` : ''}</td>
      <td class="num nowrap">${l.payer === 'C' && l.price === null ? '<span class="flag flag-late">no price</span> ' : ''}${ed ? `<input type="number" min="0" step="0.01" class="cell-input edit" style="width:90px; text-align:right;" value="${l.price ?? ''}" onchange="wsLine(${l.line}, { price: parseFloat(this.value) })">` : num(l.price)}${l.kind === 'L' ? ' /h' : ''}</td>
      <td>${ed ? `<select class="cell-input edit" aria-label="Who pays" onchange="wsLine(${l.line}, { payer: this.value })">${wsOpts(Object.entries(WS_PAY), l.payer)}</select>` : esc(WS_PAY[l.payer])}</td>
      <td class="num">${l.payer === 'C' ? num(l.amount) : '0.00'}</td><td class="num">${num(l.cost)}</td>
      <td>${ed ? `<button class="act-btn small" title="Remove this line" onclick="wsDrop(${l.line})">✕</button>` : ''}</td></tr>`;
  box.style.display = '';
  box.innerHTML = `<div style="display:flow-root;">${j.pic ? `<div style="float:right;">${bikePic(j.pic, 200)}</div>` : ''}
    <h3 style="margin:0 0 6px;">${esc(j.num)} — ${esc(j.part_name || j.bike)} &nbsp; ${wsStat(j.stat)}</h3>
    <p style="margin:0 0 4px;">${j.snum ? `Serial number ${j.sku ? `<a href="#" onclick='wsPassOf(${esc(JSON.stringify(j.sku))}, ${esc(JSON.stringify(j.snum))}); return false;'><b>${esc(j.snum)}</b></a>` : `<b>${esc(j.snum)}</b>`} · ` : ''}${esc(j.trd_name)}${j.phon ? ` · ${esc(j.phon)}` : ''} · ${esc(j.loc_full)}
      ${j.sold ? ` · delivered ${fmtDate(j.sold.ddoc)}` : ''} ${wsWar(j.warranty)}</p>
    ${j.so_num ? `<p style="margin:0 0 4px;">Customer's part: <span class="link" onclick="wsSale(${j.so})">${esc(j.so_num)}</span>, invoice it as usual.</p>` : ''}</div>
    <div class="opt-picks"><label class="opt-pick">Day<input id="ws-day" type="date" class="small-input" value="${esc(j.dplan || '')}" ${dis} onchange="wsPatch({ dplan: this.value })"></label>
      <label class="opt-pick">Mechanic<select id="ws-mech" class="small-input" ${dis} onchange="wsPatch({ mech: this.value })">${wsOpts(WS_SET.mechanics.map(m => [m.code, m.name]), j.mech_code, 'nobody yet')}</select></label></div>
    <div style="display:grid; grid-template-columns:repeat(auto-fit, minmax(280px, 1fr)); gap:12px; margin:8px 0;">
      <label>What is wrong<br><textarea class="searchable" rows="2" maxlength="1000" style="width:100%; box-sizing:border-box; font:inherit;" ${dis} onchange="wsPatch({ fault: this.value })">${esc(j.fault || '')}</textarea></label>
      <label>What was done (printed for the customer)<br><textarea class="searchable" rows="2" maxlength="2000" style="width:100%; box-sizing:border-box; font:inherit;" ${can('DEL', 2) && j.stat !== 'CANCELLED' ? '' : 'disabled'} onchange="wsPatch({ work: this.value })">${esc(j.work || '')}</textarea></label></div>
    <table class="stock-table" data-plain><thead><tr><th style="width:4%;">#</th><th>Part or labour</th><th class="num" style="width:12%;">Qty</th><th class="num" style="width:13%;">Price, excl. VAT</th>
      <th style="width:11%;">Who pays</th><th class="num" style="width:10%;">Customer pays</th><th class="num" style="width:9%;">Costs us</th><th style="width:4%;"></th></tr></thead>
      <tbody>${j.lines.map(line).join('') || '<tr><td colspan="8" class="empty-msg">No part or labour yet.</td></tr>'}</tbody></table>
    ${ed ? `<div class="opt-picks" style="margin-top:8px;">
      <label class="opt-pick">Part<input id="wl-sku" data-part autocomplete="off" class="small-input" style="width:140px;" placeholder="Part number"></label>
      <label class="opt-pick">Qty<input id="wl-qty" type="number" min="0" step="any" class="small-input" style="width:70px;" value="1"></label>
      ${j.bike_parts.length ? `<label class="opt-pick">Replaces<select id="wl-old" class="small-input" style="max-width:260px;"><option value="">the same part, or nothing</option>${j.bike_parts.map((x, i) => `<option value="${i}">${esc(x.name)}${x.num ? ` (${esc(x.num)})` : ''}${x.warranty.ok ? ', under warranty' : ''}</option>`).join('')}</select></label>` : ''}
      <button class="act-btn" onclick="wsAddPart()">+ Part</button>
      <label class="opt-pick" style="margin-left:18px;">Labour<input id="wl-min" type="number" min="0" step="5" class="small-input" style="width:80px;" placeholder="minutes"></label>
      <input id="wl-txt" class="small-input" style="width:180px;" placeholder="what for (optional)" aria-label="What the labour is for"><button class="act-btn" onclick="wsAddLabour()">+ Labour</button></div>` : ''}
    <div class="totals-row" style="margin:10px 0;"><span class="hint" style="margin:0;">Costs us ${num(t.cost)}${t.warranty ? ` · of it warranty ${num(t.warranty)}` : ''}${t.goodwill ? ` · goodwill ${num(t.goodwill)}` : ''}${t.recovered ? ` · back from suppliers ${num(t.recovered)}` : ''}
        · result <b>${num(t.result)}</b></span><span>Customer pays, excl. VAT <b>${cur} ${num(t.customer)}</b></span></div>
    ${j.claims.length ? `<h4 style="margin:12px 0 4px;">Claims on suppliers</h4>${j.claims.map(c => `<p style="margin:2px 0;"><a href="#" onclick="wsClaimOpen(${c.id}); return false;"><b>${esc(c.num)}</b></a> ${esc(c.trd_name)} — ${esc(c.part_name)} ${wsStat(c.stat)}</p>`).join('')}` : ''}
    <div style="display:flex; gap:6px; flex-wrap:wrap; margin-top:10px;">
      ${can('DEL', 2) ? (['BOOKED', 'WAIT'].includes(j.stat) ? btn('in', 'On the stand', j.stat === 'BOOKED') : '') + (['BOOKED', 'IN'].includes(j.stat) ? btn('wait', 'Waiting for parts') : '')
        + (live ? btn('done', 'Finished', j.stat !== 'BOOKED') : '') + (j.stat === 'DONE' ? btn('out', 'Collected', true) : '') + (live ? btn('cancel', 'Cancel the job') : '') : ''}
      <button class="act-btn" onclick="printDoc('/print/workshop/${j.id}')">Print</button><button class="act-btn" onclick="wsClose()">Close</button></div>
    ${ed ? '<div class="hint">Finished: the parts leave the stock, what the customer pays becomes a sales order ready to invoice, and each warranty part opens a claim on its supplier.</div>' : ''}`;
}

const wsTake = async (fn, ok) => { const j = await wsTry(fn, ok); if (j) { WS_JOB = j; wsList(); } if (WS_JOB) wsRender(); return j; };
async function wsSale(id) { await goToSales('SO'); await openSale(id); }
const wsPatch = b => wsTake(() => api('/workshop/' + WS_JOB.id, 'PATCH', b), 'Saved.');
const wsLine = (n, b) => wsTake(() => api(`/workshop/${WS_JOB.id}/lines/${n}`, 'PATCH', b), 'Saved.');
const wsDrop = n => wsTake(() => api(`/workshop/${WS_JOB.id}/lines/${n}`, 'DELETE'));
function wsAddPart() {
  const sku = wsEl('wl-sku').value.trim(), old = wsEl('wl-old') && wsEl('wl-old').value !== '' ? WS_JOB.bike_parts[wsEl('wl-old').value] : null;
  if (!sku) { setMsg('ws-msg', 'Type a part number.', 'err'); return; }
  wsTake(() => api(`/workshop/${WS_JOB.id}/lines`, 'POST', { kind: 'P', sku, qty: parseFloat(wsEl('wl-qty').value) || 1, osku: old ? old.sku : null, onum: old ? old.num : null }), 'Added.');
}
function wsAddLabour() {
  const qty = parseFloat(wsEl('wl-min').value);
  if (!qty) { setMsg('ws-msg', 'Type the minutes.', 'err'); return; }
  wsTake(() => api(`/workshop/${WS_JOB.id}/lines`, 'POST', { kind: 'L', qty, txt: wsEl('wl-txt').value }), 'Added.');
}
async function wsClaimNow(n) {
  const j = await wsTake(() => api(`/workshop/${WS_JOB.id}/lines/${n}/claim`, 'POST'));
  if (j) setMsg('ws-msg', `${esc(j.lines.find(l => l.line === n).claim.num)} is open: send it to ${esc(j.claims[j.claims.length - 1].trd_name)}. The job waits.`, 'ok');
}
async function wsAct(a) {
  const j = await wsTake(() => api(`/workshop/${WS_JOB.id}/action`, 'POST', { action: a }));
  if (j) setMsg('ws-msg', j.to_deliver ? `Finished, but the parts were not delivered: ${esc(j.to_deliver)}. Deliver them from ${esc(j.so_num)}.` : { in: 'On the stand.', wait: 'Waiting for parts.', out: 'Collected.', cancel: 'Cancelled.',
    done: `Finished.${j.so_num ? ` ${esc(j.so_num)} is ready to invoice.` : ''}${j.claims.length ? ` ${j.claims.length} claim${j.claims.length > 1 ? 's' : ''} to send to suppliers.` : ''}` }[a], j.to_deliver ? 'warn' : 'ok');
}

// ═════════ Planning ═════════

async function wsPlan() {
  const from = wsEl('ws-p-from');
  if (!from.value) from.value = todayIso();
  const p = await wsTry(() => api('/workshop/plan?days=7&start=' + enc(from.value)));
  if (!p) return;
  const day = d => new Date(d + 'T12:00').toLocaleDateString('en-IE', { weekday: 'short', day: 'numeric', month: 'short' });
  wsEl('ws-plan').innerHTML = `<table class="stock-table" data-plain><thead><tr><th style="width:12%;">Mechanic</th>${p.days.map(d => `<th>${day(d.day)}${d.minutes ? '' : '<div class="hint" style="margin:0;">closed</div>'}</th>`).join('')}</tr></thead>
    <tbody>${p.mechanics.map(m => `<tr><td><b>${esc(m.name || 'nobody yet')}</b></td>${m.days.map((d, i) => { const has = p.days[i].minutes, over = m.name && d.booked > has;
      return `<td style="vertical-align:top;">${d.jobs.map(j => `<div style="margin-bottom:5px; cursor:pointer;" onclick="wsOpen(${j.id})"><b>${esc(j.num)}</b> ${esc(j.bike || '')}<div class="hint" style="margin:0;">${esc(j.trd_name)}${j.mins ? ` · ${qtyFmt(j.mins)} min` : ''}${j.stat === 'WAIT' ? ' · waiting for parts' : ''}</div></div>`).join('')}
        ${d.jobs.length ? `<div class="hint" style="margin:0; ${over ? 'color:#b00020; font-weight:700;' : ''}">${qtyFmt(d.booked)}${m.name ? ` of ${qtyFmt(has)}` : ''} min</div>` : ''}</td>`; }).join('')}</tr>`).join('')
      || `<tr><td colspan="${p.days.length + 1}" class="empty-msg">Nothing planned on these days.</td></tr>`}</tbody></table>`;
}
function wsPlanMove(n) { const f = wsEl('ws-p-from'), d = new Date(f.value + 'T12:00'); d.setDate(d.getDate() + n); f.value = d.toISOString().slice(0, 10); wsPlan(); }

// ═════════ Claims ═════════

async function wsClaims() {
  const r = await wsTry(() => api(`/claims?stat=${enc(wsEl('ws-c-stat').value)}&q=${enc(wsEl('ws-c-q').value)}`));
  if (!r) return;
  const cell = (id, v, w = 90) => `<label class="opt-pick">${id[1]}<input id="wc-${id[0]}" type="number" min="0" step="0.01" class="small-input" style="width:${w}px;" value="${v ?? ''}"></label>`;
  wsEl('ws-claims').innerHTML = r.map(c => {
    const live = ['OPEN', 'SENT'].includes(c.stat) && can('DEL', 2);
    return `<details class="opt-card" data-claim="${c.id}"><summary style="cursor:pointer;"><b>${esc(c.num)}</b> ${wsStat(c.stat)} — ${esc(c.trd_name)}: ${qtyFmt(c.qty)} × ${esc(c.sku)} ${esc(c.part_name)}${c.snum ? ` (${esc(c.snum)})` : ''}
        <span class="hint" style="margin:0;">asked ${num((c.apart || 0) + (c.alab || 0))}${c.stat === 'ACCEPTED' ? ` · got ${num((c.rpart || 0) + (c.rlab || 0) + (c.rval || 0))}` : ''}</span></summary>
      <p style="margin:8px 0;">From <a href="#" onclick="wsOpen(${c.wsj}); return false;">${esc(c.job)}</a>, ${c.ddone ? `finished ${fmtDate(c.ddone)}` : 'not finished yet'}, bike ${esc(c.bike_sku || c.bike || '')} ${esc(c.bike_num || '')}${c.trd_mail ? ` · ${esc(c.trd_mail)}` : ''}${c.dsent ? ` · sent ${fmtDate(c.dsent)}` : ''}${c.dres ? ` · answered ${fmtDate(c.dres)}` : ''}${c.mv_num ? ` · replacement in ${esc(c.mv_num)}` : ''}${c.cn_num ? ` · credit note ${esc(c.cn_num)} (${esc(c.cn_ref)}), VAT ${num(c.cn_vat)}` : ''}</p>
      ${live ? `<div class="opt-picks">${cell(['apart', 'Asked, part'], c.apart)}${cell(['alab', 'Asked, labour'], c.alab)}
          <label class="opt-pick">Their reference<input id="wc-ref" class="small-input" style="width:130px;" maxlength="60" value="${esc(c.ref || '')}"></label>
          <label class="opt-pick">Reason<input id="wc-rsn" class="small-input" style="width:260px;" maxlength="1000" value="${esc(c.rsn || '')}"></label>
          <button class="act-btn small" onclick="wsClaim(this, '')">Save</button>${c.stat === 'OPEN' ? '<button class="act-btn small primary" onclick="wsClaim(this, \'sent\')">I sent it</button>' : ''}</div>
        <div class="opt-picks" style="margin-top:8px;"><b>They accept:</b>${cell(['rqty', 'Replacement pieces'], '', 70)}${c.trk ? '<label class="opt-pick">Their serial number<input id="wc-rnums" class="small-input" style="width:130px;"></label>' : ''}
          ${cell(['rpart', 'Credit for the part'], '')}${cell(['rlab', 'Money for the labour'], '')}<label class="opt-pick">Credit note no.<input id="wc-cnref" class="small-input" style="width:120px;" maxlength="60"></label>
          <label class="opt-pick">VAT on it<input id="wc-vat" type="number" min="0" step="0.01" class="small-input" style="width:90px;" placeholder="calculated"></label>
          <button class="act-btn small primary" onclick="if (armed(this)) wsClaim(this, 'accepted')">Accepted</button><button class="act-btn small" onclick="if (armed(this)) wsClaim(this, 'refused')">Refused</button></div>`
      : `<p style="margin:4px 0;">${esc(c.rsn || '')} ${c.ref ? `Reference ${esc(c.ref)}.` : ''} ${c.stat === 'ACCEPTED' ? `Credit ${num(c.rpart || 0)} · replacement ${qtyFmt(c.rqty || 0)} · labour ${num(c.rlab || 0)}` : ''}</p>
        ${c.stat === 'REFUSED' && can('DEL', 2) ? '<button class="act-btn small" onclick="wsClaim(this, \'reopen\')">Ask again</button>' : ''}`}</details>`;
  }).join('') || '<p class="empty-msg">No claim here. One opens for each warranty part when a job is finished, or before with "Claim now" on the line.</p>';
}
async function wsClaim(btn, action) {
  const card = btn.closest('[data-claim]'), v = id => { const e = card.querySelector('#wc-' + id); return e ? e.value.trim() : ''; }, body = {};
  if (action) body.action = action;
  ['apart', 'alab', ...(action === 'accepted' ? ['rpart', 'rlab', 'rqty', 'vat'] : [])].forEach(k => { if (v(k) !== '') body[k] = parseFloat(v(k)); });
  if (action === 'accepted') { body.rnums = v('rnums') || null; body.cnref = v('cnref') || null; }
  if (action !== 'reopen') { body.ref = v('ref'); body.rsn = v('rsn'); }
  const c = await wsTry(() => api('/claims/' + card.dataset.claim, 'PATCH', body));
  if (c) { await wsClaims(); setMsg('ws-msg', { '': 'Saved.', sent: `${esc(c.num)} sent.`, refused: c.job_stat && ['BOOKED', 'IN', 'WAIT'].includes(c.job_stat) ? `Refused. Open ${esc(c.job)} and choose who pays.` : 'Refused: the cost stays with us.', reopen: 'Open again.',
    accepted: `Accepted.${c.mv_num ? ` The replacement is in stock (${esc(c.mv_num)}).` : ''}${c.cn_num ? ` Credit note ${esc(c.cn_num)} is recorded.` : ''}${c.job_stat === 'WAIT' ? ` ${esc(c.job)} can go on.` : ''}` }[action], 'ok'); }
}
async function wsClaimOpen(id) {
  wsEl('ws-c-stat').value = 'ALL';
  await wsTab('claims');
  const e = document.querySelector(`[data-claim="${id}"]`);
  if (e) { e.open = true; e.scrollIntoView({ behavior: 'smooth' }); }
}

// ═════════ Passport ═════════

async function wsFind() {
  const r = await wsTry(() => api('/bikes?q=' + enc(wsEl('ws-b-q').value)));
  if (r) wsEl('ws-bikes').innerHTML = r.map(b => `<tr style="cursor:pointer;" onclick='wsPass(${esc(JSON.stringify(b.sku))}, ${esc(JSON.stringify(b.num))})'><td><b>${esc(b.num)}</b></td><td>${esc(b.sku)} ${esc(b.name)}</td>
    <td>${esc(b.customer || '')}</td><td>${fmtDate(b.sold)}</td><td>${wsWar(b.warranty)}</td></tr>`).join('') || '<tr><td colspan="5" class="empty-msg">No bike with a serial number here.</td></tr>';
}
async function wsPassOf(sku, num) { await wsTab('pass'); await wsPass(sku, num); }
async function wsPass(sku, num) {
  const p = await wsTry(() => api(`/bikes/passport?sku=${enc(sku)}&num=${enc(num)}`));
  if (p) { WS_PASS = p; wsPassRender(); wsEl('ws-pass').scrollIntoView({ behavior: 'smooth', block: 'nearest' }); }
}
function wsPassRender() {
  const p = WS_PASS, ed = can('DEL', 2);
  wsEl('ws-pass').innerHTML = `<div class="opt-card" style="display:flow-root;">${p.pic ? `<div style="float:right;">${bikePic(p.pic, 220)}</div>` : ''}<h3 style="margin:0 0 6px;">${esc(p.num)} — ${esc(p.name)}</h3>
    <p style="margin:0 0 6px;">${esc(p.sku)}${p.mo ? ` · made on ${can('MFG', 1) ? `<span class="link" onclick="goToMos(${p.mo_id})">${esc(p.mo)}</span>` : esc(p.mo)}` : ''} · ${p.sold ? `delivered to <b>${esc(p.sold.name)}</b> on ${fmtDate(p.sold.ddoc)}` : 'not delivered yet'} ${wsWar(p.warranty)}</p>
    <p class="conf">${esc(p.des || '')}</p>
    ${ed ? '<button class="act-btn small primary" onclick="wsBookThis()">Book it in the workshop</button> ' : ''}<button class="act-btn small" onclick="printDoc('/print/passport?sku=${esc(enc(p.sku))}&num=${esc(enc(p.num))}')">Print the passport</button></div>
    <table class="stock-table" data-plain style="margin-top:10px;"><thead><tr><th style="width:16%;">Ref</th><th>On the bike</th><th class="num" style="width:7%;">Qty</th><th style="width:22%;">Serial number</th><th style="width:20%;">Warranty</th></tr></thead>
    <tbody>${p.parts.map((x, i) => `<tr><td><b>${esc(x.sku)}</b></td><td>${esc(x.name)}${x.since ? ` <span class="hint" style="margin:0;">fitted ${fmtDate(x.since)}</span>` : ''}</td><td class="num">${qtyFmt(x.qty)}</td>
      <td>${x.num ? `<b>${esc(x.num)}</b>` : ed && x.qty === 1 ? `<input class="cell-input edit" style="width:130px;" placeholder="note it" maxlength="40" aria-label="Serial number" onchange="wsNote(${i}, this.value)">` : ''}</td><td>${wsWar(x.warranty)}</td></tr>`).join('')}</tbody></table>
    <h4 style="margin:14px 0 4px;">History</h4><table class="stock-table" data-plain><tbody>${p.history.map(h => `<tr><td style="width:12%;">${fmtDate(h.day)}</td><td style="width:14%;">${h.job ? `<a href="#" onclick="wsOpen(${h.job}); return false;">${esc(h.doc)}</a>` : esc(h.doc)}</td><td>${esc(h.what)}</td></tr>`).join('')}</tbody></table>`;
}
async function wsNote(i, v) {
  if (!v.trim()) return;
  const p = await wsTry(() => api('/bikes/passport/number', 'POST', { sku: WS_PASS.sku, num: WS_PASS.num, part: WS_PASS.parts[i].sku, pnum: v }), 'Serial number noted.');
  if (p) WS_PASS = p;
  wsPassRender();
}
async function wsBookThis() {
  const p = WS_PASS;
  await wsTab('jobs');
  wsNew({ sku: p.sku, num: p.num, name: p.name, customer_code: p.sold ? p.sold.code : '' });
}
