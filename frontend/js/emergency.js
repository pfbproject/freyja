// Freyja — stock orders and emergency orders (emergency.py).
// From a sales order line that cannot be served: "Emergency order" makes (or
// adds to) a draft emergency PO to the supplier, at its emergency lead time and
// surcharge; what arrives on it is held for that line.

// On a sales order line: its emergency orders and what has arrived for it.
function emgStatus(l) {
  const e = l.emg;
  if (!e) return '';
  const tip = `Emergency order ${e.pos.join(', ')}: ${qtyFmt(e.ordered)} ordered, ${qtyFmt(e.arrived)} arrived` +
    (e.held ? `, ${qtyFmt(e.held)} held for this line` : '');
  return ` <span class="flag flag-emg" title="${esc(tip)}">emergency ${esc(e.pos.join(', '))}` +
    (e.arrived ? ` · ${qtyFmt(e.held)} held` : ` · ${qtyFmt(e.ordered)} coming`) + '</span>';
}

async function emergencyAsk(line) {
  let p;
  try { p = await api(`/sales/${currentSale.id}/lines/${line}/emergency`); } catch (e) { setMsg('sal-msg', esc(e.message), 'err'); return; }
  if (!p.suppliers.length) {
    setMsg('sal-msg', `${esc(p.sku)} has no supplier — add one on the part (Suppliers tab) first.`, 'err');
    return;
  }
  const opt = s => {
    const lead = s.elead !== null && s.elead !== undefined ? `${s.elead} day(s) in emergency` : `${s.lead ?? 0} day(s), no emergency lead time set`;
    return `<option value="${esc(s.code)}" ${s.code === p.supplier ? 'selected' : ''}>${esc(s.code)} — ${esc(s.name)} · ${lead}` +
      (s.esur ? ` · +${s.esur}%` : '') + '</option>';
  };
  setMsg('sal-msg', `<b>Emergency order for line ${line}</b> (${esc(p.sku)}, ${qtyFmt(p.qty_open)} still owed` +
    (p.status ? `, already ${qtyFmt(p.status.ordered)} on ${esc(p.status.pos.join(', '))}` : '') + `):
    qty <input id="emg-qty" type="number" min="0" step="any" class="small-input" style="width:80px;" value="${p.short > 0 ? p.short : ''}"
      placeholder="${p.short > 0 ? '' : 'enough in stock'}">
    from <select id="emg-sup" class="small-input">${p.suppliers.map(opt).join('')}</select>
    <button class="act-btn small primary" onclick="emergencyGo(${line})">Create the emergency order</button>
    <button class="act-btn small" onclick="setMsg('sal-msg', '')">Cancel</button>`, 'warn');
}

async function emergencyGo(line) {
  const q = parseFloat(document.getElementById('emg-qty').value);
  if (!(q > 0)) { setMsg('sal-msg', 'Type the quantity to order.', 'err'); return; }
  try {
    const po = await api(`/sales/${currentSale.id}/lines/${line}/emergency`, 'POST',
                         { supplier: document.getElementById('emg-sup').value, qty: q });
    currentSale = await api(`/sales/${currentSale.id}`);
    renderSale();
    setMsg('sal-msg', `${qtyFmt(po.added_qty)} added to emergency order <b>${esc(po.num)}</b> (${esc(po.supplier)})` +
      (po.surcharge ? `, surcharge +${po.surcharge}%` : '') + ` — still a draft: ` +
      `<button class="act-btn small primary" onclick="openPO(${po.id})">Open ${esc(po.num)} and send it</button>`, 'ok');
  } catch (e) { setMsg('sal-msg', esc(e.message), 'err'); }
}

// Purchase orders: the type badge, and a draft that changes type.
function poTypeBadge(otyp) {
  return otyp === 'E' ? ' <span class="flag flag-emg" title="A customer is waiting: emergency lead time and surcharge">emergency order</span>' : '';
}

async function setPOType(otyp) {
  try {
    currentPO = await api(`/purchase-orders/${currentPO.id}/type`, 'POST', { otyp });
    renderPODetail();
  } catch (e) { setMsg('po-msg', esc(e.message), 'err'); }
}

// A line of an emergency PO: who it is for.
function pegFlag(l) {
  return l.peg_num ? ` <span class="flag flag-emg" title="Held for this customer order line when it arrives">for ${esc(l.peg_num)}` +
    (l.peg_line ? `/${l.peg_line}` : '') + (l.peg_customer ? ` · ${esc(l.peg_customer)}` : '') + '</span>' : '';
}
