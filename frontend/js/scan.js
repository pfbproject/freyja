// Freyja — barcode scanning on the screens.
//
// A USB / Bluetooth scanner types the code and presses Enter, like a keyboard.
// Each screen that takes scans has a scan box (scanBox below); what was scanned
// goes to /api/scan, which says whether it is a part (its part number, one of its
// barcodes, its 2nd part number) or a bin ("BIN:" labels), then the screen's own
// handler acts on it. A short beep says yes or no, so the person can keep their
// eyes on the shelf.

let _audio = null;
function scanBeep(ok) {
  try {
    _audio = _audio || new (window.AudioContext || window.webkitAudioContext)();
    const o = _audio.createOscillator(), g = _audio.createGain();
    o.frequency.value = ok ? 1320 : 220;
    o.type = ok ? 'sine' : 'square';
    g.gain.value = 0.08;
    o.connect(g); g.connect(_audio.destination);
    o.start(); o.stop(_audio.currentTime + (ok ? 0.09 : 0.35));
  } catch (e) { /* no sound: fine */ }
}

function scanBox(id, handler, hint) {
  return `<div class="scan-row">
    <label class="scan-label" for="${id}">▥ Scan</label>
    <input id="${id}" class="scan-input" autocomplete="off" spellcheck="false"
      placeholder="${esc(hint || 'scan a barcode, or type a part number and press Enter')}"
      onkeydown="if (event.key === 'Enter') { event.preventDefault(); scanGo(this, '${handler}'); }">
    <span class="scan-say" id="${id}-say"></span></div>`;
}

function scanSay(input, kind, html) {
  const el = document.getElementById(input.id + '-say');
  if (el) { el.className = 'scan-say ' + (kind || ''); el.innerHTML = html; }
  scanBeep(kind !== 'err');
}

async function scanGo(input, handler) {
  const code = input.value.trim();
  input.value = '';
  if (!code) return;
  let r;
  try { r = await api('/scan?code=' + encodeURIComponent(code)); }
  catch (e) { scanSay(input, 'err', esc(e.message)); return; }
  try { await window[handler](r, input); }
  catch (e) { scanSay(input, 'err', esc(e.message)); }
  input.focus();
}

function scanFlash(row) {
  if (!row) return;
  row.classList.remove('scan-hit'); void row.offsetWidth; row.classList.add('scan-hit');
  row.scrollIntoView({ block: 'nearest' });
}

// ─── Parts: open the part ───
async function scanParts(r, input) {
  if (r.kind !== 'part') { scanSay(input, 'err', `That is a bin label (${esc(r.bin)}), not a part.`); return; }
  await selectPart(r.sku);
  scanSay(input, 'ok', `<b>${esc(r.sku)}</b> ${esc(r.name || '')}`);
}

// ─── Goods receipt: one scan = one more received on the first line of that part not yet full ───
async function scanReceipt(r, input) {
  if (r.kind !== 'part') { scanSay(input, 'ok', `Bin <b>${esc(r.bin)}</b>: scanned parts go there.`); input.dataset.bin = r.bin; return; }
  if (!rcvData || !rcvData.lines.length) { scanSay(input, 'err', 'Load the open lines first.'); return; }
  const rows = rcvData.lines.map((l, i) => ({ l, i, inp: document.querySelector(`.rcv-qty[data-i="${i}"]`) }))
    .filter(x => x.l.sku === r.sku && x.inp);
  if (!rows.length) { scanSay(input, 'err', `<b>${esc(r.sku)}</b> is not on these orders — put it aside.`); return; }
  const x = rows.find(x => (parseFloat(x.inp.value) || 0) < rcvMax(x.l)) || null;
  if (!x) { scanSay(input, 'err', `<b>${esc(r.sku)}</b>: all ordered quantity already scanned — too many?`); return; }
  x.inp.value = (parseFloat(x.inp.value) || 0) + 1;
  if (input.dataset.bin) { const b = document.querySelector(`.rcv-bin[data-i="${x.i}"]`); if (b && !b.value) b.value = input.dataset.bin; }
  updateReceiptSummary();
  scanFlash(x.inp.closest('tr'));
  scanSay(input, 'ok', `<b>${esc(r.sku)}</b> ${x.inp.value} of ${qtyFmt(rcvMax(x.l))} · ${esc(x.l.po_num ?? '')}`);
}

// ─── Picking: the first scan starts counting from zero; a row turns green when complete ───
let PICK_SCAN = null;
async function scanPick(r, input) {
  if (r.kind !== 'part') { scanSay(input, 'ok', `Bin <b>${esc(r.bin)}</b>`); return; }
  if (!PICK_DONE) { scanSay(input, 'err', 'Open a picking list first.'); return; }
  if (PICK_SCAN !== PICK_DONE.id) {           // first scan of this list: count from zero
    PICK_SCAN = PICK_DONE.id;
    document.querySelectorAll('#pick-done-lines .pick-q').forEach(q => { q.value = 0; });
  }
  const lines = PICK_DONE.lines.filter(l => l.sku === r.sku);
  if (!lines.length) { scanSay(input, 'err', `Wrong part: <b>${esc(r.sku)}</b> is not on this list.`); return; }
  let hit = null;
  for (const l of lines) {
    const q = document.querySelector(`#pick-done-lines .pick-q[data-line="${l.line}"]`);
    if (q && (parseFloat(q.value) || 0) < l.qty) { hit = { l, q }; break; }
  }
  if (!hit) { scanSay(input, 'err', `<b>${esc(r.sku)}</b>: already all picked — one too many.`); return; }
  hit.q.value = (parseFloat(hit.q.value) || 0) + 1;
  const row = hit.q.closest('tr');
  row.classList.toggle('scan-done', parseFloat(hit.q.value) >= hit.l.qty);
  scanFlash(row);
  const left = PICK_DONE.lines.reduce((s, l) => {
    const q = document.querySelector(`#pick-done-lines .pick-q[data-line="${l.line}"]`);
    return s + Math.max(0, l.qty - (parseFloat(q && q.value) || 0));
  }, 0);
  scanSay(input, 'ok', `<b>${esc(r.sku)}</b> ${hit.q.value} of ${qtyFmt(hit.l.qty)}` + (left ? ` · ${qtyFmt(left)} still to pick` : ' · <b>all picked ✓</b>'));
}

// ─── Stock counts: scan the bin, then each part (one scan = one more counted) ───
async function scanCount(r, input) {
  if (!CNT || CNT.stat !== 'OPEN') { scanSay(input, 'err', 'Open a count first.'); return; }
  if (r.kind === 'bin') { input.dataset.bin = r.bin; scanSay(input, 'ok', `Counting bin <b>${esc(r.bin)}</b> — now scan the parts.`); return; }
  const bin = input.dataset.bin || null;
  const cands = CNT.lines.filter(l => l.sku === r.sku && (!bin || (l.bin || '') === bin));
  if (!cands.length) {
    scanSay(input, 'err', `<b>${esc(r.sku)}</b> is not on this count${bin ? ' in bin ' + esc(bin) : ''}.`);
    return;
  }
  const l = cands.find(x => x.sts === 'OK') || cands[0];
  const sel = document.getElementById('cnt-sheet');
  if (sel && sel.value && String(l.sht) !== sel.value) { sel.value = String(l.sht); renderCountLines(); }
  const inp = document.querySelector(`#cnt-tbody .cnt-q[data-id="${l.id}"][data-f="cqt1"]`);
  if (!inp) { scanSay(input, 'err', 'That line cannot be counted any more.'); return; }
  inp.value = (parseFloat(inp.value) || 0) + 1;
  await saveCountQty(inp);
  scanFlash(document.querySelector(`#cnt-tbody tr[data-id="${l.id}"]`));
  scanSay(input, 'ok', `<b>${esc(r.sku)}</b>${l.bin ? ' in ' + esc(l.bin) : ''}: ${inp.value}`);
}

// ─── Sales / counter: one scan = one more on the order ───
async function scanSale(r, input) {
  if (r.kind !== 'part') { scanSay(input, 'err', 'That is a bin label, not a part.'); return; }
  if (typeof currentSale === 'undefined' || !currentSale) { scanSay(input, 'err', 'Create or open the order first.'); return; }
  document.getElementById('sl-type').value = 'P';
  if (typeof onSaleLineType === 'function') onSaleLineType();
  document.getElementById('sl-sku').value = r.sku;
  document.getElementById('sl-qty').value = 1;
  await addSaleLine();
  scanSay(input, 'ok', `<b>${esc(r.sku)}</b> ${esc(r.name || '')} — added`);
}

// ─── A part's barcodes and labels (Parts > Parts info) ───
async function loadPartBarcodes(sku) {
  const el = document.getElementById('part-barcodes');
  if (!el) return;
  if (!sku) { el.innerHTML = ''; return; }
  let rows = [];
  try { rows = await api(`/parts/${encodeURIComponent(sku)}/barcodes`); } catch (e) { el.innerHTML = ''; return; }
  const edit = can('PAR', 2);
  el.innerHTML = `<b>Barcodes</b> <span class="hint" style="margin:0;">its own part number always scans; add the manufacturer's EAN / UPC here</span>
    <div style="display:flex; gap:6px; flex-wrap:wrap; align-items:center; margin-top:6px;">
      ${rows.map(b => `<span class="bc-chip">${esc(b.code)} <small>${esc(b.kind)}</small>${edit
        ? ` <a href="#" title="Remove" onclick="delPartBarcode('${esc(sku)}', '${esc(b.code)}'); return false;">×</a>` : ''}</span>`).join('')}
      ${edit ? `<input id="bc-new" class="small-input" placeholder="scan or type a barcode" style="width:200px;"
          onkeydown="if (event.key === 'Enter') { event.preventDefault(); addPartBarcode('${esc(sku)}'); }">
        <select id="bc-kind" class="small-input"><option>EAN</option><option>UPC</option><option value="MFR">Manufacturer</option>
          <option value="SUP">Supplier</option><option value="OWN">Own</option></select>` : ''}
      <button class="act-btn small" onclick="printPartLabels('${esc(sku)}')">Print labels</button>
    </div><div id="bc-msg" class="msg"></div>`;
}
async function addPartBarcode(sku) {
  const code = document.getElementById('bc-new').value.trim();
  if (!code) return;
  try { await api(`/parts/${encodeURIComponent(sku)}/barcodes`, 'POST', { code, kind: document.getElementById('bc-kind').value }); scanBeep(true); loadPartBarcodes(sku); }
  catch (e) { setMsg('bc-msg', esc(e.message), 'err'); scanBeep(false); }
}
async function delPartBarcode(sku, code) {
  try { await api(`/parts/${encodeURIComponent(sku)}/barcodes/${encodeURIComponent(code)}`, 'DELETE'); loadPartBarcodes(sku); }
  catch (e) { setMsg('bc-msg', esc(e.message), 'err'); }
}
function printLabels(path) {
  window.open(`/print/labels/${path}&token=${encodeURIComponent(TOKEN || '')}`, '_blank');
}
function printPartLabels(sku) {
  const n = prompt('How many labels?', '1');
  if (!n) return;
  const fmt = confirm('A4 sticker sheet (3 × 8)?\nOK = A4 sheet · Cancel = small label printer') ? 'a4' : 'roll';
  printLabels(`parts?skus=${encodeURIComponent(sku)}&copies=${parseInt(n, 10) || 1}&fmt=${fmt}`);
}
async function printBinLabels() {
  let bins = [];
  try { bins = await api('/labels/bins'); } catch (e) { /* type them */ }
  const v = prompt('Bins to print (separate with commas):', bins.join(', '));
  if (!v) return;
  const fmt = confirm('A4 sticker sheet (3 × 8)?\nOK = A4 sheet · Cancel = small label printer') ? 'a4' : 'roll';
  printLabels(`bins?bins=${encodeURIComponent(v)}&fmt=${fmt}`);
}
