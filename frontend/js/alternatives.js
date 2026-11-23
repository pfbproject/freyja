// Freyja — alternatives (cross-references, alternatives.py).
// Parts > Alternatives: the equivalents of a part, with what is available of
// each. Sales: a line asking more than is available offers the ones in stock.

let ALT = null;

async function loadAlternatives(sku) {
  const tb = document.getElementById('alt-tbody');
  ALT = null;
  document.getElementById('alt-form').style.display = sku && can('PAR', 2) ? '' : 'none';
  setMsg('alt-msg', '');
  if (!sku) { tb.innerHTML = '<tr><td colspan="8" class="empty-msg">Look up a part first.</td></tr>'; return; }
  try { ALT = await api(`/parts/${enc(sku)}/alternatives`); } catch (e) { setMsg('alt-msg', esc(e.message), 'err'); return; }
  renderAlternatives();
}

function renderAlternatives() {
  const edit = can('PAR', 2);
  const onorder = a => a.stock.reduce((t, s) => t + (s.onorder || 0), 0);
  document.getElementById('alt-tbody').innerHTML = ALT.alternatives.map(a => `<tr>
      <td><a onclick='selectPart(${JSON.stringify(a.sku)})'><b>${esc(a.sku)}</b></a></td>
      <td>${esc(a.name || '')}</td><td>${esc(a.brd || '')}</td>
      <td>${a.way === 'both' ? 'both ways' : `<span title="${esc(a.way_name)}">one way: ${esc(a.sku)} for ${esc(ALT.sku)}</span>`}</td>
      <td class="num" title="${esc(a.stock.map(s => `${s.loc_full}: ${qtyFmt(s.available)} available (${qtyFmt(s.onhand)} on hand)`).join('\n'))}">
        <b>${qtyFmt(a.available)}</b> ${esc(a.uni || '')}</td>
      <td class="num">${qtyFmt(onorder(a))}</td>
      <td>${esc(a.note || '')}</td>
      <td>${edit ? `<button class="act-btn small" onclick="if (armed(this)) removeAlternative('${esc(a.sku)}')">Remove</button>` : ''}</td></tr>`).join('')
    || '<tr><td colspan="8" class="empty-msg">No alternative recorded.</td></tr>';
}

async function addAlternative() {
  if (!ALT) return;
  const sku = document.getElementById('alt-sku').value.trim();
  if (!sku) { setMsg('alt-msg', 'Type the part that can be sold instead', 'err'); return; }
  try {
    ALT = await api(`/parts/${enc(ALT.sku)}/alternatives`, 'POST', {
      sku, both: document.getElementById('alt-both').value === '1',
      note: document.getElementById('alt-note').value.trim() || null });
    ['alt-sku', 'alt-note'].forEach(id => document.getElementById(id).value = '');
    renderAlternatives();
    setMsg('alt-msg', `${esc(sku.toUpperCase())} added.`, 'ok');
  } catch (e) { setMsg('alt-msg', esc(e.message), 'err'); }
}

async function removeAlternative(other) {
  try {
    ALT = await api(`/parts/${enc(ALT.sku)}/alternatives/${enc(other)}`, 'DELETE');
    renderAlternatives();
    setMsg('alt-msg', `${esc(other)} is no longer an alternative (both ways).`, 'ok');
  } catch (e) { setMsg('alt-msg', esc(e.message), 'err'); }
}

// Sales line being typed: not enough here? -> the alternatives with stock at this warehouse, as buttons.
async function altOffersHtml(sku, locId, qty, available) {
  if (!locId || !(qty > available + 1e-9)) return '';
  let r;
  try { r = await api(`/parts/${enc(sku)}/alternatives?loc_id=${locId}`); } catch (e) { return ''; }
  const inStock = r.alternatives.filter(a => a.available > 0);
  if (!inStock.length) return r.alternatives.length
    ? `<br><span class="hint" style="margin:0;">Alternatives (${r.alternatives.map(a => esc(a.sku)).join(', ')}): none in stock here either.</span>` : '';
  return `<br><b>Not enough — in stock instead:</b> ` + inStock.map(a =>
    `<button class="act-btn small" title="${esc(a.name || '')}${a.note ? ' — ' + esc(a.note) : ''}"
       onclick="saleLineUseAlt('${esc(a.sku)}')">${esc(a.sku)} · ${qtyFmt(a.available)} available</button>`).join(' ');
}

function saleLineUseAlt(sku) {
  document.getElementById('sl-sku').value = sku;
  document.getElementById('sl-price').value = '';
  showLineAvailability();
}
