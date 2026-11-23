// Freyja — traceability (Stock > Traceability): find a lot / serial number, see every movement,
// what it was made from (backward) and what it went into, down to the customers who received it (forward — a recall).

const TRC_TYPE = { RS: 'received from', RT: 'returned to', DC: 'delivered to', RC: 'returned by', AI: 'adjusted in', AO: 'adjusted out',
                   TR: 'transferred', OB: 'opening', MI: 'issued to', MR: 'made on' };

async function goToTrace(sku, num) {
  showScreen('screen-trace');
  if (sku && num) { document.getElementById('trc-q').value = num; return traceOpen(sku, num); }
}

async function traceSearch() {
  const q = document.getElementById('trc-q').value.trim();
  let rows;
  try { rows = await api('/trace/search?q=' + enc(q)); } catch (e) { setMsg('trc-msg', esc(e.message), 'err'); return; }
  setMsg('trc-msg', '');
  document.getElementById('trc-result').innerHTML = `<table class="stock-table" data-plain><thead><tr><th>Number</th><th>Part</th>
      <th>First seen</th><th class="num">Movements</th></tr></thead><tbody>
    ${rows.map(r => `<tr style="cursor:pointer;" onclick="traceOpen('${esc(r.sku)}', '${esc(r.num)}')"><td><b>${esc(r.num)}</b></td>
      <td>${esc(r.sku)} <span class="hint" style="margin:0;">${esc(r.name)}</span></td><td>${bomDay(r.dfirst)}</td><td class="num">${r.nmoves}</td></tr>`).join('')
      || '<tr><td colspan="4" class="empty-msg">No lot or serial number matches.</td></tr>'}</tbody></table>`;
}

function traceMoves(moves) {
  return `<table class="stock-table" data-plain style="margin:4px 0;"><thead><tr><th>Day</th><th>Document</th><th>What</th><th>Where</th>
      <th>Who</th><th class="num">Qty</th></tr></thead><tbody>
    ${moves.map(m => `<tr${m.fcan ? ' style="opacity:.45; text-decoration:line-through;"' : ''}><td>${bomDay(m.ddoc)}</td><td><b>${esc(m.doc)}</b></td>
      <td>${esc(TRC_TYPE[m.type] || m.type)}${m.mo_num ? ' ' + esc(m.mo_num) + ' (' + esc(m.mo_sku) + ')' : ''}</td>
      <td>${esc(m.loc_full)}${m.dest_full && m.dest_full !== m.loc_full ? ' → ' + esc(m.dest_full) : ''}</td>
      <td>${['RS', 'RT', 'DC', 'RC'].includes(m.type) ? esc(m.trd_code) + ' <span class="hint" style="margin:0;">' + esc(m.trd_name) + '</span>' : ''}</td>
      <td class="num">${qtyFmt(m.qty)}${m.dexp ? ` <span class="hint" style="margin:0;">exp ${bomDay(m.dexp)}</span>` : ''}</td></tr>`).join('')}</tbody></table>`;
}

function traceTree(links, depth = 0) {
  return links.map(l => `<div style="margin-left:${depth ? 22 : 0}px; border-left:3px solid #9fc5e8; padding-left:10px; margin-top:8px;">
      <div><b>${esc(l.sku)} ${esc(l.num)}</b> <span class="hint" style="margin:0;">via ${esc(l.via)}</span>
        <button class="act-btn small" onclick="traceOpen('${esc(l.sku)}', '${esc(l.num)}')">Open</button></div>
      ${traceMoves(l.moves)}${traceTree(l.links || [], depth + 1)}</div>`).join('');
}

async function traceOpen(sku, num) {
  let d;
  try { d = await api(`/trace?sku=${enc(sku)}&num=${enc(num)}`); } catch (e) { setMsg('trc-msg', esc(e.message), 'err'); return; }
  setMsg('trc-msg', '');
  const customers = [];
  const walk = ls => ls.forEach(l => { l.moves.filter(m => m.type === 'DC' && !m.fcan).forEach(m => customers.push(`${m.trd_code} (${l.sku} ${l.num}, ${m.doc})`)); walk(l.links || []); });
  walk(d.forward);
  d.moves.filter(m => m.type === 'DC' && !m.fcan).forEach(m => customers.unshift(`${m.trd_code} (${m.doc})`));
  document.getElementById('trc-result').innerHTML = `
    <h3 style="margin:8px 0 4px;">${esc(d.sku)} — ${esc(d.name)} · ${d.trk === 'S' ? 'serial' : 'lot'} <b>${esc(d.num)}</b></h3>
    ${traceMoves(d.moves)}
    <h4 style="margin:14px 0 2px;">Made from (backward)</h4>
    ${d.backward.length ? traceTree(d.backward) : '<div class="hint" style="margin:0;">Not made here, or made from parts without numbers.</div>'}
    <h4 style="margin:14px 0 2px;">Went into (forward)</h4>
    ${d.forward.length ? traceTree(d.forward) : '<div class="hint" style="margin:0;">Not used in a manufacturing order.</div>'}
    <h4 style="margin:14px 0 2px;">Customers who received it${d.forward.length ? ' or what it went into' : ''}</h4>
    <div>${customers.length ? customers.map(esc).join(' · ') : '<span class="hint" style="margin:0;">None.</span>'}</div>`;
}
