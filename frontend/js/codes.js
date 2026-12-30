// Freyja — the codebook screen, and the brand suppliers grid.
//
// The codebook is the list of every code list the software holds. Labels and
// descriptions are editable everywhere, because that is the point of it: the
// wording on every screen comes from here. Code values are only editable on
// lists the software does not act on, and only while nothing uses them.

let COD_DOMAINS = [];
let COD_ROWS = [];
let COD_DOM = null;

// Lists whose codes carry a number and / or a text, and what they mean there.
const COD_ATTR = {
  'vat.cls': { num: 'Rate %' },
  'par.uni': { num: 'Decimals' },
  'orl.fee': { num: 'Default amount', ref: 'VAT class' },
};

async function loadCodeDomains() {
  if (!can('SET', 1)) return;
  COD_DOMAINS = await api('/code-domains');
  const sel = document.getElementById('cod-dom');
  sel.innerHTML = COD_DOMAINS.map(d =>
    `<option value="${esc(d.dom)}">${esc(d.name)}${d.flog ? ' (fixed list)' : ''} — ${d.n}</option>`).join('');
  if (COD_DOM && COD_DOMAINS.some(d => d.dom === COD_DOM)) sel.value = COD_DOM;
  await loadCodes();
}

async function loadCodes() {
  const sel = document.getElementById('cod-dom');
  COD_DOM = sel.value;
  const dom = COD_DOMAINS.find(d => d.dom === COD_DOM) || {};
  document.getElementById('cod-dom-hint').innerHTML =
    esc(dom.des || '') + (dom.flog
      ? ' <b>The software acts on this list</b>, so codes cannot be added, renamed or deleted — the labels can.'
      : ' Codes here are yours to add, rename and retire.');
  document.getElementById('cod-add-btn').style.display = (dom.flog || !can('SET', 2)) ? 'none' : '';
  COD_ROWS = await api(`/codes/${enc(COD_DOM)}?include_inactive=true`);
  renderCodes();
  setMsg('cod-msg', '');
}

function renderCodes() {
  const editable = can('SET', 2);
  const ro = editable ? '' : 'readonly';
  const at = COD_ATTR[COD_DOM] || {};
  const thn = document.getElementById('cod-th-num'), thr = document.getElementById('cod-th-ref');
  thn.style.display = at.num ? '' : 'none'; thn.textContent = at.num || '';
  thr.style.display = at.ref ? '' : 'none'; thr.textContent = at.ref || '';
  const brd = COD_DOM === 'par.brd';
  document.getElementById('cod-th-sdef').style.display = brd ? '' : 'none';
  document.getElementById('cod-th-ssec').style.display = brd ? '' : 'none';
  document.getElementById('cod-tbody').innerHTML = COD_ROWS.map((c, i) => `
    <tr${c.fact ? '' : ' style="opacity:.55;"'}>
      <td><input class="cell-input cod-code" value="${esc(c.code)}"
                 ${c.flog || !c.isNew ? 'readonly' : ''} ${ro}></td>
      <td><input class="cell-input cod-name" value="${esc(c.name || '')}" ${ro}></td>
      <td><input class="cell-input cod-des" value="${esc(c.des || '')}" ${ro}></td>
      <td style="${at.num ? '' : 'display:none;'}"><input class="cell-input cod-num" type="number" step="any" value="${c.num ?? ''}" ${ro}></td>
      <td style="${at.ref ? '' : 'display:none;'}"><input class="cell-input cod-ref" value="${esc(c.ref ?? '')}" ${ro}></td>
      <td style="${brd ? '' : 'display:none;'}"><input class="cell-input cod-sdef" placeholder="supplier code" value="${esc(c.sdef ?? '')}" ${ro}></td>
      <td style="${brd ? '' : 'display:none;'}"><input class="cell-input cod-ssec" placeholder="codes, separated by ," value="${esc(c.ssec ?? '')}" ${ro}></td>
      <td><input class="cell-input cod-sort" type="number" value="${c.sort ?? 0}" ${ro} style="width:60px;"></td>
      <td style="text-align:center;"><input type="checkbox" class="cod-fact"
             ${c.fact ? 'checked' : ''} ${editable ? '' : 'disabled'}></td>
      <td>${(!c.flog && editable) ? `<button class="act-btn" onclick="if (armed(this)) deleteCode(${i})">Delete</button>` : (c.flog ? '<span class="flag flag-off">fixed</span>' : '')}</td>
    </tr>`).join('') || '<tr><td colspan="6" class="empty-msg">No codes in this list.</td></tr>';
}

function collectCodeRows() {
  const g = c => Array.from(document.querySelectorAll(c));
  const codes = g('.cod-code'), names = g('.cod-name'), dess = g('.cod-des'),
        sorts = g('.cod-sort'), facts = g('.cod-fact'), nums = g('.cod-num'), refs = g('.cod-ref'),
        sdefs = g('.cod-sdef'), ssecs = g('.cod-ssec');
  return codes.map((c, i) => Object.assign({}, COD_ROWS[i], {
    code: COD_DOM === 'par.uni' ? c.value.trim() : c.value.trim().toUpperCase(),
    num: nums[i].value === '' ? null : Number(nums[i].value),
    ref: refs[i].value.trim().toUpperCase() || null,
    sdef: sdefs[i].value.trim() || null,
    ssec: ssecs[i].value.split(',').map(x => x.trim()).filter(Boolean).join(', ') || null,
    name: names[i].value.trim(),
    des: dess[i].value.trim(),
    sort: Number(sorts[i].value || 0),
    fact: facts[i].checked ? 1 : 0,
  }));
}

function addCodeRow() {
  COD_ROWS = collectCodeRows();
  const next = Math.max(0, ...COD_ROWS.map(c => c.sort || 0)) + 1;
  COD_ROWS.push({ code: '', name: '', des: '', sort: next, fact: 1, flog: 0, isNew: true });
  renderCodes();
}

async function deleteCode(i) {
  const row = collectCodeRows()[i];
  if (row.isNew) { COD_ROWS = collectCodeRows(); COD_ROWS.splice(i, 1); renderCodes(); return; }
  try {
    await api(`/codes/${enc(COD_DOM)}/${enc(row.code)}`, 'DELETE');
    await loadCodeDomains();
    setMsg('cod-msg', 'Deleted.', 'ok');
  } catch (e) { setMsg('cod-msg', esc(e.message), 'err'); }
}

// Saved row by row: each one carries its own reason for being refused, and a
// code that is in use must not stop the others from saving.
async function saveCodes() {
  const rows = collectCodeRows();
  const problems = [];
  for (const [i, r] of rows.entries()) {
    const was = COD_ROWS[i] || {};
    try {
      if (r.isNew) {
        if (!r.code) { problems.push('A new code needs a code value'); continue; }
        await api('/codes', 'POST', { dom: COD_DOM, code: r.code, name: r.name, des: r.des, sort: r.sort,
                                      num: r.num, ref: r.ref });
      } else if (r.code !== was.code || r.name !== (was.name || '') ||
                 r.des !== (was.des || '') || r.sort !== was.sort || r.fact !== was.fact ||
                 r.num !== (was.num ?? null) || (r.ref || null) !== (was.ref || null) ||
                 (COD_DOM === 'par.brd' && ((r.sdef || null) !== (was.sdef || null) || (r.ssec || null) !== (was.ssec || null)))) {
        const clear = [];
        if (r.num === null) clear.push('num');
        if (!r.ref) clear.push('ref');
        await api(`/codes/${enc(COD_DOM)}/${enc(was.code)}`, 'PATCH',
                  { code: r.code, name: r.name, des: r.des, sort: r.sort, fact: r.fact,
                    num: r.num, ref: r.ref || undefined, clear,
                    ...(COD_DOM === 'par.brd' ? { sdef: r.sdef || '', ssec: r.ssec || '' } : {}) });
      }
    } catch (e) { problems.push(`${r.code || '(new)'}: ${e.message}`); }
  }
  await loadCodeDomains();
  if (COD_DOM === 'par.brd') BRAND_CODES = [];        // the part screen's list changed
  if (COD_DOM === 'par.uni' && typeof UNIT_CODES !== 'undefined') UNIT_CODES = [];
  if (COD_DOM === 'vat.cls' && typeof VAT_CLASSES !== 'undefined') VAT_CLASSES = [];
  if (COD_DOM === 'orl.fee' && typeof feeTypes !== 'undefined') feeTypes = [];
  setMsg('cod-msg', problems.length ? problems.map(esc).join('<br>') : 'Saved.',
         problems.length ? 'err' : 'ok');
}

// ═════════════════════════════ Brands ═════════════════════════════

let BRAND_CODES = [];

async function ensureBrands(force = false) {
  if (BRAND_CODES.length && !force) return BRAND_CODES;
  try { BRAND_CODES = await api('/codes/par.brd'); } catch (e) { BRAND_CODES = []; }
  return BRAND_CODES;
}

function brandOptions(selected, blank = '— none —') {
  return `<option value="">${blank}</option>` + BRAND_CODES.map(b =>
    `<option value="${esc(b.code)}" ${b.code === selected ? 'selected' : ''}>${esc(b.name)} (${esc(b.code)})</option>`
  ).join('');
}

// Add a brand without leaving the part screen — the reason the list can be
// locked down without getting in anybody's way.
async function quickAddBrand() {
  if (!can('SET', 2)) { setMsg('part-msg', 'You cannot add brands — ask an administrator.', 'err'); return; }
  const code = (prompt('New brand code (capitals, no spaces):') || '').trim().toUpperCase();
  if (!code) return;
  const name = (prompt('Brand name:', code) || code).trim();
  try {
    await api('/codes', 'POST', { dom: 'par.brd', code, name });
    await ensureBrands(true);
    document.getElementById('info-brd').innerHTML = brandOptions(code);
    setMsg('part-msg', `Brand ${esc(code)} added.`, 'ok');
  } catch (e) { setMsg('part-msg', esc(e.message), 'err'); }
}

// ═════════════════════════════ Brand suppliers (third party screen) ═════════════════════════════

let BSU_ROWS = [];

async function loadBrandSuppliers(code, isSupplier) {
  const block = document.getElementById('bsu-block');
  if (!code || !isSupplier || !can('PSU', 1)) { block.style.display = 'none'; return; }
  block.style.display = 'block';
  await ensureBrands();
  document.getElementById('bsu-new-brd').innerHTML = brandOptions('', '— pick a brand —');
  BSU_ROWS = await api(`/third-parties/${enc(code)}/brands`);
  renderBrandSuppliers();
  setMsg('bsu-msg', '');
}

function renderBrandSuppliers() {
  const editable = can('PSU', 2);
  document.getElementById('bsu-tbody').innerHTML = BSU_ROWS.map(b => `
    <tr>
      <td>${esc(b.brd_name || b.brd)} <span class="hint" style="margin:0;">(${esc(b.brd)})</span></td>
      <td style="text-align:center;"><input type="checkbox" ${b.fdef ? 'checked' : ''} ${editable ? '' : 'disabled'}
             title="Default: parts of this brand with no supplier of their own are bought here"
             onchange="setBrandDefault('${esc(b.brd)}', this.checked)"></td>
      <td>${editable ? `<button class="act-btn" onclick="if (armed(this)) removeBrandSupplier('${esc(b.brd)}')">Remove</button>` : ''}</td>
    </tr>`).join('') || '<tr><td colspan="3" class="empty-msg">This supplier carries no brands yet.</td></tr>';
}

async function addBrandSupplier() {
  const brd = document.getElementById('bsu-new-brd').value;
  if (!brd) { setMsg('bsu-msg', 'Pick a brand.', 'err'); return; }
  try {
    BSU_ROWS = await api(`/third-parties/${enc(paramCompany.code)}/brands`, 'POST',
      { brd, fdef: document.getElementById('bsu-new-def').checked ? 1 : 0 });
    document.getElementById('bsu-new-def').checked = false;
    renderBrandSuppliers();
    BRAND_CODES = [];
    setMsg('bsu-msg', 'Added.', 'ok');
  } catch (e) { setMsg('bsu-msg', esc(e.message), 'err'); }
}

async function setBrandDefault(brd, on) {
  try {
    BSU_ROWS = await api(`/third-parties/${enc(paramCompany.code)}/brands/${enc(brd)}`, 'PATCH', { brd, fdef: on ? 1 : 0 });
    renderBrandSuppliers();
    BRAND_CODES = [];
    setMsg('bsu-msg', on ? `Default supplier of ${esc(brd)} now — the previous default stays as another supplier.`
                         : `No longer the default for ${esc(brd)} — still listed as another supplier.`, 'ok');
  } catch (e) { setMsg('bsu-msg', esc(e.message), 'err'); }
}

async function removeBrandSupplier(brd) {
  try {
    BSU_ROWS = await api(`/third-parties/${enc(paramCompany.code)}/brands/${enc(brd)}`, 'DELETE');
    renderBrandSuppliers();
    BRAND_CODES = [];
    setMsg('bsu-msg', 'Removed.', 'ok');
  } catch (e) { setMsg('bsu-msg', esc(e.message), 'err'); }
}

// Shared location list (the movements screen builds its pickers from the same call).
let LOC_LIST = [];
async function ensureLocList(force = false) {
  if (LOC_LIST.length && !force) return LOC_LIST;
  try { LOC_LIST = await api('/locations'); } catch (e) { LOC_LIST = []; }
  return LOC_LIST;
}

// ═════════════════════════════ Document numbers (General tab) ═════════════════════════════

let SEQ_ROWS = [];

async function loadSequences() {
  try { SEQ_ROWS = await api('/sequences'); } catch (e) { SEQ_ROWS = []; }
  renderSequences();
}

function seqExample(r) {
  const now = new Date();
  const yy = String(now.getFullYear()).slice(2);
  const mm = String(now.getMonth() + 1).padStart(2, '0');
  const dkey = r.dpat === 'YY' ? yy : (r.dpat === 'YYMM' ? yy + mm : '');
  return `${r.pref ?? ''}${dkey}${r.sep ?? ''}${String(r.nxt ?? 1).padStart(r.wid ?? 4, '0')}`;
}

function renderSequences() {
  const ro = can('SET', 2) ? '' : 'readonly';
  const dis = can('SET', 2) ? '' : 'disabled';
  document.getElementById('seq-tbody').innerHTML = SEQ_ROWS.map((r, i) => `
    <tr>
      <td>${esc(r.name)} <span class="hint" style="margin:0;">(${esc(r.doc)})</span></td>
      <td><input class="cell-input seq-pref" value="${esc(r.pref ?? '')}" maxlength="6" ${ro}></td>
      <td><select class="seq-dpat" ${dis} onchange="refreshSeqExamples()">
            <option value="" ${r.dpat === '' ? 'selected' : ''}>never resets</option>
            <option value="YY" ${r.dpat === 'YY' ? 'selected' : ''}>YY — yearly</option>
            <option value="YYMM" ${r.dpat === 'YYMM' ? 'selected' : ''}>YYMM — monthly</option>
          </select></td>
      <td><input class="cell-input seq-sep" value="${esc(r.sep ?? '')}" maxlength="2" style="width:40px;" ${ro}></td>
      <td><input class="cell-input seq-wid" type="number" min="1" max="10" value="${r.wid}" style="width:60px;" ${ro}></td>
      <td><input class="cell-input seq-nxt" type="number" min="1" value="${r.nxt}" style="width:80px;" ${ro}></td>
      <td class="seq-eg"><b>${esc(seqExample(r))}</b></td>
    </tr>`).join('');
  document.querySelectorAll('#seq-tbody input').forEach(el => el.addEventListener('input', refreshSeqExamples));
}

function collectSeqRows() {
  const g = c => Array.from(document.querySelectorAll(c));
  const pref = g('.seq-pref'), dpat = g('.seq-dpat'), sep = g('.seq-sep'),
        wid = g('.seq-wid'), nxt = g('.seq-nxt');
  return SEQ_ROWS.map((r, i) => ({
    doc: r.doc, name: r.name,
    pref: pref[i].value.trim(),
    dpat: dpat[i].value,
    sep: sep[i].value,
    wid: Number(wid[i].value || 4),
    nxt: Number(nxt[i].value || 1),
  }));
}

function refreshSeqExamples() {
  const rows = collectSeqRows();
  document.querySelectorAll('#seq-tbody .seq-eg').forEach((td, i) => {
    td.innerHTML = `<b>${esc(seqExample(rows[i]))}</b>`;
  });
}

async function saveSequences() {
  try {
    SEQ_ROWS = await api('/sequences', 'PUT', collectSeqRows());
    renderSequences();
    setMsg('seq-msg', 'Saved.', 'ok');
  } catch (e) { setMsg('seq-msg', esc(e.message), 'err'); }
}


// ═════════════════════════════ Pricing rules (Parameters > Pricing) ═════════════════════════════

let PRC_ROWS = [];
let PRC_BASES = [];
let PRC_PTYPES = [];

async function loadPriceRules() {
  await ensureBrands();
  if (!PRC_BASES.length) { try { PRC_BASES = await api('/codes/prc.base'); } catch (e) { PRC_BASES = []; } }
  if (!PRC_PTYPES.length) { try { PRC_PTYPES = await api('/codes/par.ptyp'); } catch (e) { PRC_PTYPES = []; } }
  try { PRC_ROWS = await api('/pricing/rules'); } catch (e) { PRC_ROWS = []; }
  renderPriceRules();
}

function prcMargin(coef) {
  const c = parseFloat(coef);
  return c > 0 ? `${((1 - 1 / c) * 100).toFixed(1)}%` : '';
}

function renderPriceRules() {
  const ed = can('SET', 2);
  const dis = ed ? '' : 'disabled';
  const opt = (list, sel, blank) => (blank ? `<option value="">${blank}</option>` : '') +
    list.map(([v, t]) => `<option value="${esc(v)}" ${v === (sel || '') ? 'selected' : ''}>${esc(t)}</option>`).join('');
  document.getElementById('prc-tbody').innerHTML = PRC_ROWS.map((r, i) => `
    <tr data-i="${i}">
      <td><select class="prc-brd" ${dis}>${opt(BRAND_CODES.map(b => [b.code, b.name]), r.brd, 'any')}</select></td>
      <td><input class="cell-input prc-ctg" value="${esc(r.ctg ?? '')}" placeholder="any" ${dis}></td>
      <td><input class="cell-input prc-lvl" value="${esc(r.lvl ?? '')}" placeholder="any" maxlength="1" style="width:50px;" ${dis}></td>
      <td><select class="prc-ptyp" ${dis}>${opt(PRC_PTYPES.map(t => [t.code, t.name]), r.ptyp, 'any')}</select></td>
      <td><input class="cell-input prc-cus" value="${esc(r.customer ?? '')}" placeholder="every customer" style="width:110px;" ${dis}></td>
      <td><select class="prc-base" ${dis}>${opt(PRC_BASES.filter(b => b.code !== 'FIX').map(b => [b.code, b.name]), r.base || 'PP')}</select></td>
      <td><input class="cell-input prc-coef" type="number" step="0.01" min="0" value="${r.coef ?? ''}"
                 oninput="this.closest('tr').querySelector('.prc-mrg').textContent = prcMargin(this.value)" ${dis}></td>
      <td class="prc-mrg">${prcMargin(r.coef)}</td>
      <td><input class="cell-input prc-qmin" type="number" step="any" min="0" value="${r.qmin ?? ''}" placeholder="any" style="width:70px;"
                 title="Quantity break: the rule applies from this quantity on" ${dis}></td>
      <td><input class="cell-input prc-dfrom" type="date" value="${r.dfrom ?? ''}" ${dis}></td>
      <td><input class="cell-input prc-dto" type="date" value="${r.dto ?? ''}" ${dis}></td>
      <td><input class="cell-input prc-note" value="${esc(r.note ?? '')}" ${dis}></td>
      <td>${ed ? `<button class="act-btn" onclick="removePriceRule(${i})">Remove</button>` : ''}</td>
    </tr>`).join('') || '<tr><td colspan="13" class="empty-msg">No rule yet: no price is proposed, the user types it. Add a default rule (everything empty).</td></tr>';
}

function collectPriceRules() {
  return Array.from(document.querySelectorAll('#prc-tbody tr[data-i]')).map(tr => {
    const g = c => tr.querySelector(c).value.trim();
    return { id: PRC_ROWS[Number(tr.dataset.i)].id || null, brd: g('.prc-brd') || null, ctg: g('.prc-ctg') || null,
             lvl: g('.prc-lvl').toUpperCase() || null, ptyp: g('.prc-ptyp') || null, base: g('.prc-base'),
             coef: parseFloat(g('.prc-coef')), note: g('.prc-note') || null,
             customer: g('.prc-cus').toUpperCase() || null, qmin: parseFloat(g('.prc-qmin')) || null, dfrom: g('.prc-dfrom') || null, dto: g('.prc-dto') || null };
  });
}

function addPriceRule() {
  PRC_ROWS = collectPriceRules();
  PRC_ROWS.push({ base: 'PP', coef: 1.5 });
  renderPriceRules();
}

function removePriceRule(i) {
  PRC_ROWS = collectPriceRules();
  PRC_ROWS.splice(i, 1);
  renderPriceRules();
}

async function savePriceRules() {
  try {
    PRC_ROWS = await api('/pricing/rules', 'PUT', collectPriceRules());
    renderPriceRules();
    setMsg('prc-msg', 'Saved — new quotation lines use these rules.', 'ok');
  } catch (e) { setMsg('prc-msg', esc(e.message), 'err'); }
}

// ═════════════════════════════ General settings ═════════════════════════════

async function loadSettings() {
  try {
    const s = await api('/settings');
    document.getElementById('cfg-coef-months').value = s['coef.months'] ?? 12;
    document.getElementById('cfg-cnt-post').value = s['cnt.post'] ?? '3';
    document.getElementById('cfg-cnt-sort').value = s['cnt.sort'] ?? 'BIN';
    const sts = (s['cnt.sts'] ?? 'OK,DM,QT,BL').split(',');
    document.getElementById('cfg-cnt-sts').innerHTML = CNT_STS.map(([c, n]) =>
      `<label><input type="checkbox" value="${c}"${sts.includes(c) ? ' checked' : ''}> ${n}</label>`).join('');
    document.getElementById('cfg-cnt-book-l').checked = s['cnt.book.L'] === '1';
    document.getElementById('cfg-cnt-book-q').checked = (s['cnt.book.Q'] ?? '1') === '1';
    document.getElementById('cfg-cnt-zero-l').checked = s['cnt.zero.L'] === '1';
    document.getElementById('cfg-cnt-zero-q').checked = (s['cnt.zero.Q'] ?? '1') === '1';
    document.getElementById('cfg-cnt-lines').value = s['cnt.lines'] ?? 40;
    document.getElementById('cfg-cnt-tolp').value = s['cnt.tolp'] ?? '';
    document.getElementById('cfg-cnt-tolv').value = s['cnt.tolv'] ?? '';
    document.getElementById('cfg-rpt-screen').value = s['rpt.screen'] ?? 500;
    document.getElementById('cfg-inv-tolp').value = s['inv.tolp'] ?? '';
    document.getElementById('cfg-inv-tolv').value = s['inv.tolv'] ?? '';
    document.getElementById('cfg-inv-auto').checked = (s['inv.auto'] ?? '1') === '1';
    document.getElementById('cfg-opt-name').value = s['opt.name'] ?? '';
  } catch (e) { /* keeps the screen usable */ }
  document.getElementById('cfg-coef-months').readOnly = !can('SET', 2);
}

async function saveSettings() {
  try {
    await api('/settings', 'PUT', {
      coef_months: parseInt(document.getElementById('cfg-coef-months').value, 10),
      cnt_post: parseInt(document.getElementById('cfg-cnt-post').value, 10),
      cnt_sort: document.getElementById('cfg-cnt-sort').value,
      cnt_sts: [...document.querySelectorAll('#cfg-cnt-sts input:checked')].map(i => i.value),
      cnt_book_l: document.getElementById('cfg-cnt-book-l').checked,
      cnt_book_q: document.getElementById('cfg-cnt-book-q').checked,
      cnt_zero_l: document.getElementById('cfg-cnt-zero-l').checked,
      cnt_zero_q: document.getElementById('cfg-cnt-zero-q').checked,
      cnt_lines: parseInt(document.getElementById('cfg-cnt-lines').value, 10) || 40,
      cnt_tolp: document.getElementById('cfg-cnt-tolp').value,
      cnt_tolv: document.getElementById('cfg-cnt-tolv').value,
      rpt_screen: parseInt(document.getElementById('cfg-rpt-screen').value, 10) || 500,
      inv_tolp: document.getElementById('cfg-inv-tolp').value,
      inv_tolv: document.getElementById('cfg-inv-tolv').value,
      inv_auto: document.getElementById('cfg-inv-auto').checked,
      opt_name: document.getElementById('cfg-opt-name').value,
    });
    for (const id of ['cfg-msg', 'cfg-cnt-msg', 'cfg-rpt-msg', 'cfg-inv-msg', 'cfg-opt-msg']) setMsg(id, 'Saved.', 'ok');
  } catch (e) { for (const id of ['cfg-msg', 'cfg-cnt-msg', 'cfg-rpt-msg', 'cfg-inv-msg', 'cfg-opt-msg']) setMsg(id, esc(e.message), 'err'); }
}
