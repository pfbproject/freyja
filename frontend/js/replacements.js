// Freyja — part replacements ("replaced by").
// Opening a replaced part shows the part itself with a banner and a link to
// the one that replaces it; the Replacements tab shows the chain, the history,
// and lets a replacement be entered or undone (undone = closed, kept).

let RPL = null;

async function loadReplacements(sku) {
  const banner = document.getElementById('part-rpl-banner');
  RPL = null;
  if (!sku) {
    banner.style.display = 'none';
    document.getElementById('rpl-chain').innerHTML = '<span class="empty-msg">Look up a part first.</span>';
    document.getElementById('rpl-hist').innerHTML = '';
    document.getElementById('rpl-form').style.display = 'none';
    document.getElementById('rpl-note').textContent = '';
    return;
  }
  try { RPL = await api(`/parts/${enc(sku)}/replacements`); } catch (e) { banner.style.display = 'none'; return; }
  renderReplacements();
}

function rplLink(sku) {
  return `<a onclick="selectPart(${esc(JSON.stringify(sku))})">${esc(sku)}</a>`;
}

function renderReplacements() {
  const r = RPL, banner = document.getElementById('part-rpl-banner');
  const d = x => esc(x ? utcLocal(x) : '');
  if (r.replaced_by) {
    const b = r.replaced_by;
    banner.className = 'rpl-banner';
    banner.innerHTML = `⚠ <b>Replaced by</b> ${rplLink(b.new)} — ${esc(b.new_name || '')} · since ${esc(b.dfrom)} · ${esc(b.typ_name)}` +
      (b.rsn ? ` · “${esc(b.rsn)}”` : '') + (b.cre_code ? ` <span class="hint" style="margin:0;">(${esc(b.cre_code)})</span>` : '') +
      (r.current !== b.new ? ` · today's part: ${rplLink(r.current)}` : '');
    banner.style.display = '';
  } else if (r.replaces.length) {
    banner.className = 'rpl-banner info';
    banner.innerHTML = `Replaces ${r.replaces.map(x => rplLink(x.old) + ` <span class="hint" style="margin:0;">(${esc(x.typ_name)}, since ${esc(x.dfrom)})</span>`).join(', ')}`;
    banner.style.display = '';
  } else {
    banner.style.display = 'none';
  }
  // chain: what it replaces -> this part -> what replaces it, down to today's part
  const before = r.replaces.map(x => `<span class="rpl-node" onclick='selectPart(${JSON.stringify(x.old)})'>${esc(x.old)}<small>${esc(x.old_name || '')}</small></span>
    <span class="rpl-arrow">→ ${esc(x.typ_name)} →</span>`).join('');
  const after = r.chain.map((c, i) => (i ? `<span class="rpl-arrow">→ ${esc(c.typ_name)} →</span>` : '') +
    `<span class="rpl-node ${i ? '' : 'me'}" ${i ? `onclick='selectPart(${JSON.stringify(c.sku)})'` : ''}>${esc(c.sku)}<small>${esc(c.name || '')}</small></span>`).join('');
  document.getElementById('rpl-chain').innerHTML = (r.chain.length > 1 || r.replaces.length) ? before + after
    : '<span class="hint" style="margin:0;">Not replaced, replaces nothing.</span>';
  document.getElementById('rpl-note').innerHTML = r.rules_unused
    ? `This part has ${r.rules_unused} reorder rule(s): they are no longer used — set the rule on ${rplLink(r.current)}.` : '';
  document.getElementById('rpl-hist').innerHTML = r.history.map(h => `<tr${h.dend ? ' style="opacity:.6;"' : ''}>
      <td>${h.old === r.sku ? esc(h.old) : rplLink(h.old)}</td><td>${h.new === r.sku ? esc(h.new) : rplLink(h.new)}</td>
      <td>${esc(h.typ_name)}</td><td>${esc(h.dfrom)}</td><td>${esc(h.rsn || '')}</td>
      <td>${d(h.dcre)} ${esc(h.cre_code || '')}</td><td>${h.dend ? d(h.dend) + ' ' + esc(h.end_code || '') : '<b>active</b>'}</td></tr>`).join('')
    || '<tr><td colspan="7" class="empty-msg">No replacement recorded.</td></tr>';
  const edit = can('PAR', 2);
  document.getElementById('rpl-form').style.display = edit ? '' : 'none';
  document.getElementById('rpl-undo-btn').style.display = edit && r.replaced_by ? '' : 'none';
  document.getElementById('rpl-new').value = '';
  document.getElementById('rpl-rsn').value = '';
  document.getElementById('rpl-dfrom').value = '';
}

async function addReplacement() {
  if (!RPL) return;
  const body = { new: document.getElementById('rpl-new').value.trim(), typ: document.getElementById('rpl-typ').value,
                 dfrom: document.getElementById('rpl-dfrom').value || null, rsn: document.getElementById('rpl-rsn').value.trim() || null };
  if (!body.new) { setMsg('rpl-msg', 'Type the part number that replaces it', 'err'); return; }
  try {
    RPL = await api(`/parts/${enc(RPL.sku)}/replacements`, 'POST', body);
    renderReplacements();
    setMsg('rpl-msg', `${esc(RPL.sku)} is now replaced by ${esc(body.new.toUpperCase())}.`, 'ok');
  } catch (e) { setMsg('rpl-msg', esc(e.message), 'err'); }
}

async function undoReplacement() {
  if (!RPL) return;
  try {
    RPL = await api(`/parts/${enc(RPL.sku)}/replacements/undo`, 'POST', { rsn: document.getElementById('rpl-rsn').value.trim() || null });
    renderReplacements();
    setMsg('rpl-msg', 'Replacement undone — it stays in the history.', 'ok');
  } catch (e) { setMsg('rpl-msg', esc(e.message), 'err'); }
}

// Sales: the part typed is replaced? -> its replacement info, else null.
async function replacementChoice(sku) {
  try {
    const r = await api(`/parts/${enc(sku)}/replacements`);
    return r.replaced_by ? r : null;
  } catch (e) { return null; }
}

function saleLineSwitch(sku) {
  document.getElementById('sl-sku').value = sku;
  addSaleLine.keep = true;              // already the current part
  addSaleLine();
}

function saleLineKeep() {
  addSaleLine.keep = true;
  addSaleLine();
}
