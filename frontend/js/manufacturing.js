// Freyja — Manufacturing: bills of materials.
// One part made, its revisions (draft / released / obsolete, with validity),
// the components of the selected revision, the exploded tree with its material
// cost, and where the part is used.

let BOM_PART = null;       // { sku, name, uni, ptyp }
let BOM_REVS = [];
let BOM_CUR = null;        // the revision open below
let BOM_LINES = [];        // its lines being edited

const BOM_STAT = { DRAFT: ['Draft', '#9a7400'], RELEASED: ['Released', '#2e9e44'], OBSOLETE: ['Obsolete', '#777'] };
const bomStat = s => `<span style="color:${(BOM_STAT[s] || [s, ''])[1]}; font-weight:700;">${(BOM_STAT[s] || [s])[0]}</span>`;
const bomDay = s => fmtDate(s);

async function goToBoms(sku) {
  showScreen('screen-bom');
  if (sku) { document.getElementById('bom-sku').value = sku; return bomFind(); }
  if (!BOM_PART) bomFind();
}

// A plain part number opens that part; anything else (or a wildcard) lists the parts with a BOM.
async function bomFind() {
  const q = document.getElementById('bom-sku').value.trim();
  const list = document.getElementById('bom-list');
  if (q && !q.includes('*')) {
    try { await bomOpenPart(q); list.style.display = 'none'; return; } catch (e) { /* not a part: search */ }
  }
  let d;
  try { d = await api(`/boms${q ? '?q=' + enc(q) : ''}`); } catch (e) { setMsg('bom-msg', esc(e.message), 'err'); return; }
  list.style.display = '';
  document.getElementById('bom-part').style.display = 'none';
  document.getElementById('bom-list-body').innerHTML = d.parts.map(p => `
    <tr style="cursor:pointer;" onclick="bomOpenPart('${esc(p.sku)}')">
      <td><b>${esc(p.sku)}</b></td><td>${esc(p.name)}</td><td class="num">${p.nrev}</td>
      <td>${p.rev_today ? 'rev ' + esc(p.rev_today) : '<span class="hint" style="margin:0;">none</span>'}</td>
      <td class="num">${p.ndraft || ''}</td></tr>`).join('')
    || `<tr><td colspan="5" class="empty-msg">${q ? 'No part with a bill of materials matches.' : 'No bill of materials yet — type a made part above to start one.'}</td></tr>`;
}

async function bomOpenPart(sku, keepId) {
  const d = await api(`/boms?sku=${enc(sku)}`);
  BOM_PART = d.part;
  BOM_REVS = d.revisions;
  document.getElementById('bom-sku').value = BOM_PART.sku;
  document.getElementById('bom-list').style.display = 'none';
  document.getElementById('bom-part').style.display = '';
  const made = ['M', 'BM', 'K'].includes((BOM_PART.ptyp || 'B').toUpperCase());
  document.getElementById('bom-title').innerHTML = `${esc(BOM_PART.sku)} — ${esc(BOM_PART.name)}` +
    ((BOM_PART.ptyp || '').toUpperCase() === 'K' ? ' <span class="flag flag-cheap" title="A kit: this bill of materials is what it contains">kit content</span>' : '') +
    (made ? '' : ' <span class="flag flag-over">bought part — set it to Made in Parts info to give it a bill of materials</span>');
  document.querySelectorAll('.bom-w').forEach(b => b.style.display = can('MFG', 2) && made ? '' : 'none');
  renderBomRevs();
  const pick = keepId || (BOM_REVS.find(r => r.applies_today) || BOM_REVS.find(r => r.stat === 'DRAFT') || BOM_REVS[BOM_REVS.length - 1] || {}).id;
  if (pick) await bomOpen(pick); else document.getElementById('bom-detail').style.display = 'none';
}

function renderBomRevs() {
  document.getElementById('bom-revs').innerHTML = BOM_REVS.map(r => `
    <tr style="cursor:pointer;${BOM_CUR && BOM_CUR.id === r.id ? ' outline:2px solid var(--orange);' : ''}" onclick="bomOpen(${r.id})">
      <td><b>${esc(r.rev)}</b></td><td>${bomStat(r.stat)}</td>
      <td>${r.dfrom ? bomDay(r.dfrom) : '<i>always</i>'}</td><td>${r.dto ? bomDay(r.dto) : ''}</td>
      <td class="num">${r.qty}</td><td class="num">${r.nlines}</td>
      <td>${r.applies_today ? '<span class="flag flag-cheap">today</span>' : ''}</td><td>${esc(r.note || '')}</td></tr>`).join('')
    || '<tr><td colspan="8" class="empty-msg">No revision yet — "+ New revision" starts revision A.</td></tr>';
}

async function bomOpen(id) {
  try { BOM_CUR = await api(`/boms/${id}`); } catch (e) { setMsg('bom-msg', esc(e.message), 'err'); return; }
  BOM_LINES = BOM_CUR.lines.map(l => ({ ...l }));
  document.getElementById('bom-detail').style.display = '';
  renderBomRevs();
  renderBomHead();
  renderBomLines();
  setMsg('bom-msg', '');
  document.getElementById('bom-x-day').value = todayIso();
  document.getElementById('bom-tree').innerHTML = '';
  document.getElementById('bom-used').innerHTML = '';
  const active = document.querySelector('#screen-bom .tab-btn.active');
  if (active && active.id === 'bom-tab-btn-tree') bomExplode();
  if (active && active.id === 'bom-tab-btn-used') bomWhereUsed();
}

function bomDraft() { return BOM_CUR && BOM_CUR.stat === 'DRAFT' && can('MFG', 2); }

function renderBomHead() {
  const b = BOM_CUR, draft = bomDraft(), rel = b.stat === 'RELEASED' && can('MFG', 2);
  const set = (id, v, on) => { const e = document.getElementById(id); e.value = v ?? ''; e.disabled = !on; };
  set('bom-rev', b.rev, draft);
  set('bom-qty', b.qty, draft);
  set('bom-dfrom', b.dfrom, draft || rel);
  set('bom-dto', b.dto, draft || rel);
  set('bom-note', b.note, draft || rel);
  document.getElementById('bom-stat').innerHTML = bomStat(b.stat) +
    (b.drel ? ` <span class="hint" style="margin:0;">${utcLocal(b.drel)}${b.rel_code ? ' by ' + esc(b.rel_code) : ''}</span>` : '');
  document.getElementById('bom-save-head').style.display = draft || rel ? '' : 'none';
  document.querySelectorAll('.bom-d').forEach(e => e.style.display = draft ? '' : 'none');
  const acts = [];
  if (draft) acts.push('<button class="act-btn primary" onclick="bomSaveLines()">Save components</button>');
  if (b.stat === 'DRAFT' && can('MFG', 3)) acts.push('<button class="act-btn" onclick="bomAction(\'release\')">Release</button>');
  if (b.stat === 'RELEASED' && can('MFG', 3)) acts.push('<button class="act-btn" onclick="if (armed(this)) bomAction(\'obsolete\')">Make obsolete</button>');
  if (b.stat !== 'DRAFT' && can('MFG', 3)) acts.push('<button class="act-btn" onclick="if (armed(this)) bomAction(\'draft\')">Back to draft</button>');
  if (b.stat === 'DRAFT' && can('MFG', 2)) acts.push('<button class="act-btn" onclick="if (armed(this)) bomDelete()">Delete the draft</button>');
  document.getElementById('bom-actions').innerHTML = acts.join('');
}

function renderBomLines() {
  const draft = bomDraft(), ro = draft ? '' : ' disabled';
  document.getElementById('bom-lines').innerHTML = BOM_LINES.map((l, i) => `
    <tr data-i="${i}">
      <td class="num">${l.line || (i + 1) * 10}</td>
      <td><input class="cell-input bl-sku" data-part autocomplete="off" placeholder="type a ref or a name" value="${esc(l.sku || '')}" onchange="bomLineSku(${i}, this.value)"${ro}></td>
      <td>${esc(l.name || '')}${l.made ? (l.has_bom ? ' <span class="flag flag-cheap" title="Made — has a released bill of materials">made</span>'
                                                        : ' <span class="flag flag-over" title="Made but no released bill of materials">made, no BOM</span>') : ''}</td>
      <td><input class="cell-input num bl-qty" type="number" min="0" step="any" value="${l.qty ?? ''}"${ro}></td>
      <td>${esc(l.uni || '')}</td>
      <td><input class="cell-input num bl-scrap" type="number" min="0" max="99" step="any" value="${l.scrap ?? 0}"${ro}></td>
      <td style="text-align:center;"><input type="checkbox" class="bl-phan" ${l.fphan ? 'checked' : ''}${ro}></td>
      <td style="text-align:center;"><input type="checkbox" class="bl-bfl" ${l.fbfl ? 'checked' : ''}${ro}></td>
      <td><input class="cell-input num bl-opr" type="number" min="0" step="10" value="${l.opr ?? ''}"${ro}></td>
      <td><input class="cell-input bl-note" value="${esc(l.note || '')}"${ro}></td>
      <td>${draft ? `<button class="act-btn small" onclick="bomRemoveLine(${i})">Remove</button>` : ''}</td>
    </tr>`).join('') || `<tr><td colspan="11" class="empty-msg">${draft ? 'No component yet — "+ Component".' : 'No component.'}</td></tr>`;
}

function bomCollect() {
  document.querySelectorAll('#bom-lines tr[data-i]').forEach(tr => {
    const l = BOM_LINES[Number(tr.dataset.i)];
    l.sku = tr.querySelector('.bl-sku').value.trim().toUpperCase();
    l.qty = parseFloat(tr.querySelector('.bl-qty').value);
    l.scrap = parseFloat(tr.querySelector('.bl-scrap').value || 0);
    l.fphan = tr.querySelector('.bl-phan').checked ? 1 : 0;
    l.fbfl = tr.querySelector('.bl-bfl').checked ? 1 : 0;
    l.opr = tr.querySelector('.bl-opr').value ? Number(tr.querySelector('.bl-opr').value) : null;
    l.note = tr.querySelector('.bl-note').value.trim() || null;
  });
}

async function bomLineSku(i, v) {
  bomCollect();
  const l = BOM_LINES[i];
  try {
    const p = await api(`/parts/${enc(v.trim())}`);
    Object.assign(l, { sku: p.sku, name: p.name, uni: p.unit, made: ['M', 'BM'].includes((p.ptyp || 'B').toUpperCase()), has_bom: null });
    setMsg('bom-msg', '');
  } catch (e) {
    Object.assign(l, { name: '', uni: '' });
    setMsg('bom-msg', `Part ${esc(v)} not found — type part of its reference or name and pick it in the list.`, 'err');
  }
  renderBomLines();
}

function bomAddLine() { bomCollect(); BOM_LINES.push({ qty: 1, scrap: 0 }); renderBomLines(); }
function bomImportList() {
  openListImport({ target: 'BOM', title: 'Import components into the bill of materials',
    onAdd: rows => {
      bomCollect();
      BOM_LINES = BOM_LINES.filter(l => l.sku);
      rows.forEach(r => BOM_LINES.push({ sku: r.sku, name: r.name, uni: r.uni, qty: r.qty, scrap: 0 }));
      renderBomLines();
      setMsg('bom-msg', `${rows.length} component(s) added to the draft — check them, then Save.`, 'ok');
      return true;
    } });
}
function bomRemoveLine(i) { bomCollect(); BOM_LINES.splice(i, 1); renderBomLines(); }

async function bomSaveLines() {
  bomCollect();
  const lines = BOM_LINES.filter(l => l.sku).map(l => ({ sku: l.sku, qty: l.qty, scrap: l.scrap || 0, fphan: l.fphan || 0,
                                                        fbfl: l.fbfl || 0, opr: l.opr ?? null, note: l.note || null }));
  try {
    BOM_CUR = await api(`/boms/${BOM_CUR.id}/lines`, 'PUT', lines);
    BOM_LINES = BOM_CUR.lines.map(l => ({ ...l }));
    renderBomLines();
    await bomRefreshRevs();
    setMsg('bom-msg', 'Components saved.', 'ok');
  } catch (e) { setMsg('bom-msg', esc(e.message), 'err'); }
}

async function bomSaveHead() {
  const v = id => document.getElementById(id).value;
  const body = { dfrom: v('bom-dfrom') || null, dto: v('bom-dto') || null, note: v('bom-note') };
  const clear = [];
  if (!body.dfrom) clear.push('dfrom');
  if (!body.dto) clear.push('dto');
  if (!body.note.trim()) clear.push('note');
  if (bomDraft()) { body.qty = parseFloat(v('bom-qty')); body.rev = v('bom-rev'); }
  try {
    BOM_CUR = await api(`/boms/${BOM_CUR.id}`, 'PATCH', { ...body, clear });
    await bomRefreshRevs();
    renderBomHead();
    setMsg('bom-msg', 'Saved.', 'ok');
  } catch (e) { setMsg('bom-msg', esc(e.message), 'err'); }
}

async function bomRefreshRevs() {
  BOM_REVS = (await api(`/boms?sku=${enc(BOM_PART.sku)}`)).revisions;
  renderBomRevs();
}

async function bomAction(action) {
  try {
    if (bomDraft() && action === 'release') await bomSaveLines();
    BOM_CUR = await api(`/boms/${BOM_CUR.id}/action`, 'POST', { action });
    BOM_LINES = BOM_CUR.lines.map(l => ({ ...l }));
    await bomRefreshRevs();
    renderBomHead();
    renderBomLines();
    setMsg('bom-msg', { release: `Revision ${esc(BOM_CUR.rev)} released.`, obsolete: `Revision ${esc(BOM_CUR.rev)} is obsolete.`,
                        draft: `Revision ${esc(BOM_CUR.rev)} is a draft again.` }[action], 'ok');
  } catch (e) { setMsg('bom-msg', esc(e.message), 'err'); }
}

async function bomNew() {
  try {
    const b = await api('/boms', 'POST', { sku: BOM_PART.sku });
    await bomOpenPart(BOM_PART.sku, b.id);
    setMsg('bom-msg', `Revision ${esc(b.rev)} created — add its components.`, 'ok');
  } catch (e) { setMsg('bom-msg', esc(e.message), 'err'); }
}

async function bomCopy() {
  if (!BOM_CUR) { setMsg('bom-msg', 'Select the revision to copy first.', 'err'); return; }
  try {
    const from = BOM_CUR.rev;
    const b = await api(`/boms/${BOM_CUR.id}/copy`, 'POST', {});
    await bomOpenPart(BOM_PART.sku, b.id);
    setMsg('bom-msg', `Revision ${esc(b.rev)} created from ${esc(from)} — change it, give it its validity, release it.`, 'ok');
  } catch (e) { setMsg('bom-msg', esc(e.message), 'err'); }
}

async function bomDelete() {
  try {
    await api(`/boms/${BOM_CUR.id}`, 'DELETE');
    BOM_CUR = null;
    await bomOpenPart(BOM_PART.sku);
    setMsg('bom-msg', 'Draft deleted.', 'ok');
  } catch (e) { setMsg('bom-msg', esc(e.message), 'err'); }
}

function switchBomTab(name) {
  ['lines', 'tree', 'used'].forEach(n => {
    document.getElementById('bom-tab-btn-' + n).classList.toggle('active', n === name);
    document.getElementById('bom-tab-' + n).classList.toggle('active', n === name);
  });
  if (name === 'tree') bomExplode();
  if (name === 'used') bomWhereUsed();
}

// The tree of the revision open (a draft or obsolete one too), level by level, with the material cost.
async function bomExplode() {
  const box = document.getElementById('bom-tree');
  const qty = parseFloat(document.getElementById('bom-x-qty').value) || 1;
  const day = document.getElementById('bom-x-day').value || todayIso();
  let d;
  try { d = await api(`/boms/explode?sku=${enc(BOM_PART.sku)}&qty=${qty}&day=${day}&bom=${BOM_CUR.id}`); }
  catch (e) { box.innerHTML = `<div class="msg err">${esc(e.message)}</div>`; return; }
  const n = v => v == null ? '—' : qtyFmt(v);
  const m = v => v == null ? '—' : num(v, 2);
  box.innerHTML = `
    <table class="stock-table" data-plain>
      <thead><tr><th>Component</th><th>Name</th><th class="num">Per</th><th class="num">Scrap %</th><th class="num">Needed</th>
        <th>Unit</th><th>Kind</th><th class="num">Unit cost</th><th class="num">Cost (${esc(d.cur || '')})</th></tr></thead>
      <tbody>${d.rows.map(r => `<tr>
        <td style="padding-left:${8 + (r.level - 1) * 22}px;">${r.level > 1 ? '└ ' : ''}<b>${esc(r.sku)}</b></td>
        <td>${esc(r.name)}</td><td class="num">${n(r.qty_per)}${r.per !== 1 ? ' / ' + n(r.per) : ''}</td>
        <td class="num">${r.scrap || ''}</td><td class="num"><b>${n(r.qty)}</b></td><td>${esc(r.unit || '')}</td>
        <td>${r.phantom ? '<span class="flag flag-price">phantom</span> ' : ''}${r.made ? 'made, rev ' + esc(r.rev) : 'bought'}${r.backflush ? ' · backflush' : ''}</td>
        <td class="num">${m(r.unit_cost)}</td><td class="num">${m(r.cost)}${r.conv ? `<div class="hint" style="margin:0;">incl. making ${m(r.conv)}</div>` : ''}</td></tr>`).join('')}</tbody>
    </table>
    <table class="ddm-fig" style="max-width:420px; margin:10px 0 0 auto;">
      <tr><td>Materials</td><td>${m(d.material_cost)}</td></tr>
      <tr><td>Machine time</td><td>${m(d.machine_cost)}</td></tr>
      <tr><td>Labour</td><td>${m(d.labour_cost)}</td></tr>
      <tr class="tot"><td>Total for ${n(d.qty)} ${esc(d.unit || '')}</td><td>${m(d.total_cost)} ${esc(d.cur || '')}</td></tr>
      <tr><td><b>Per unit</b></td><td><b>${m(d.unit_cost)}</b></td></tr>
    </table>
    <div class="totals-row" style="margin-top:8px;"><span class="hint" style="margin:0;">Revision ${esc(d.rev)} of ${esc(d.sku)} for ${n(d.qty)}
      ${esc(d.unit || '')}, on ${bomDay(d.date)}${d.routing ? `, routing rev ${esc(d.routing.rev)} (${n(d.routing.days)} working days)` : ''}.
      Bought components at landed cost (purchase price × supplier coefficient); made ones at their own materials, machine
      time and labour. This standard cost is the MC base of the pricing rules.</span></div>
    ${d.problems.length ? `<div class="msg err" style="margin-top:8px;">${d.problems.map(esc).join('<br>')}</div>` : ''}`;
}

function bomXQuery() {
  const qty = parseFloat(document.getElementById('bom-x-qty').value) || 1;
  const day = document.getElementById('bom-x-day').value || todayIso();
  return `sku=${enc(BOM_PART.sku)}&qty=${qty}&day=${day}&bom=${BOM_CUR.id}`;
}

// The full tree (every sub-BOM opened under its made part): Excel, PDF file, or the print page.
async function bomExport(kind) {
  if (!BOM_PART || !BOM_CUR) return;
  if (kind === 'print') { printDoc(`/print/bom?${bomXQuery()}`); return; }
  try {
    const res = await fetch(`${API}/boms/explode/${kind}?${bomXQuery()}`, { headers: TOKEN ? { 'X-Token': TOKEN } : {} });
    if (!res.ok) { let m = 'Export failed'; try { m = (await res.json()).detail || m; } catch (e) { /* */ } throw new Error(m); }
    const blob = await res.blob();
    const m = (res.headers.get('Content-Disposition') || '').match(/filename="([^"]+)"/);
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = m ? m[1] : `bom.${kind}`;
    document.body.appendChild(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 2000);
    if (a.download.endsWith('.html')) setMsg('bom-msg', 'No browser on the server to print the PDF — saved as a page instead (use Print).', 'err');
  } catch (e) { setMsg('bom-msg', esc(e.message), 'err'); }
}

async function bomWhereUsed() {
  const box = document.getElementById('bom-used');
  let d;
  try { d = await api(`/parts/${enc(BOM_PART.sku)}/where-used`); }
  catch (e) { box.innerHTML = `<div class="msg err">${esc(e.message)}</div>`; return; }
  box.innerHTML = `
    <table class="stock-table" data-plain>
      <thead><tr><th>Level</th><th>Used in</th><th>Name</th><th>Revision</th><th>Status</th><th class="num">Qty</th>
        <th>Valid</th><th>Applies today</th></tr></thead>
      <tbody>${d.rows.map(r => `<tr style="cursor:pointer;" onclick="bomOpenPart('${esc(r.sku)}', ${r.id})">
        <td style="padding-left:${8 + (r.level - 1) * 22}px;">${r.level}</td><td><b>${esc(r.sku)}</b>
          ${r.level > 1 ? `<span class="hint" style="margin:0;">via ${esc(r.component)}</span>` : ''}</td>
        <td>${esc(r.name)}</td><td>${esc(r.rev)}</td><td>${bomStat(r.stat)}</td>
        <td class="num">${qtyFmt(r.qty)}${r.per !== 1 ? ' / ' + qtyFmt(r.per) : ''}${r.fphan ? ' <span class="flag flag-price">phantom</span>' : ''}</td>
        <td>${r.dfrom ? bomDay(r.dfrom) : 'always'}${r.dto ? ' → ' + bomDay(r.dto) : ''}</td>
        <td>${r.applies_today ? '<span class="flag flag-cheap">today</span>' : ''}</td></tr>`).join('')
        || '<tr><td colspan="8" class="empty-msg">Not used in any bill of materials.</td></tr>'}</tbody>
    </table>
    <div class="hint">Every bill of materials using ${esc(d.sku)}, then the parts using those, up the tree. Click a line to open it.</div>`;
}


// ══════════════ Cost centres, labour types, working calendar ══════════════

let MFG_RES = { ccn: [], lab: [], cal: [], cur: '' };

async function goToCostCentres() {
  showScreen('screen-ccn');
  await loadResources();
  document.getElementById('cap-start').value = todayIso();
}

async function loadResources() {
  try { MFG_RES = await api('/mfg/resources'); } catch (e) { setMsg('ccn-msg', esc(e.message), 'err'); return; }
  renderResources();
}

function switchCcnTab(name) {
  ['ccn', 'lab', 'cal', 'cap'].forEach(n => {
    document.getElementById('ccn-tab-btn-' + n).classList.toggle('active', n === name);
    document.getElementById('ccn-tab-' + n).classList.toggle('active', n === name);
  });
  if (name === 'cap') loadCapacity();
  setMsg('ccn-msg', '');
}

function renderResources() {
  const w3 = can('MFG', 3), w2 = can('MFG', 2);
  document.querySelectorAll('.mfg-w3').forEach(e => e.style.display = w3 ? '' : 'none');
  document.querySelectorAll('.mfg-w2').forEach(e => e.style.display = w2 ? '' : 'none');
  const ro3 = w3 ? '' : ' disabled', ro2 = w2 ? '' : ' disabled';
  const inp = (cls, v, extra = '', ro = ro3) => `<input class="cell-input ${cls}" value="${esc(v ?? '')}"${extra}${ro}>`;
  const numI = (cls, v, ro = ro3) => `<input class="cell-input num ${cls}" type="number" min="0" step="any" value="${v ?? ''}"${ro}>`;
  document.getElementById('ccn-body').innerHTML = MFG_RES.ccn.map((c, i) => `<tr data-i="${i}">
      <td>${inp('c-code', c.code)}</td><td>${inp('c-name', c.name)}</td><td>${inp('c-loc', c.loc_full, ' placeholder="any"')}</td>
      <td>${numI('c-nmach', c.nmach)}</td><td>${numI('c-hshift', c.hshift)}</td><td>${numI('c-nshift', c.nshift)}</td>
      <td>${inp('c-days', c.days ?? '12345')}</td><td>${numI('c-eff', c.eff ?? 100)}</td>
      <td class="num">${c.frent ? '<span class="hint" style="margin:0;" title="Only while a rental runs">rental</span>' : (c.day_hours ?? '')}</td><td>${numI('c-rate', c.rate)}</td>
      <td style="text-align:center;"><input type="checkbox" class="c-frent" ${c.frent ? 'checked' : ''}${ro3}></td>
      <td style="text-align:center;"><input type="checkbox" class="c-fact" ${c.fact !== 0 ? 'checked' : ''}${ro3}></td>
      <td>${c.used ? c.used + ' op(s)' : ''}</td>
      <td>${w3 && !c.used ? `<button class="act-btn small" onclick="ccnRemove('ccn', ${i})">Remove</button>` : ''}</td></tr>`).join('')
    || '<tr><td colspan="14" class="empty-msg">No cost centre yet.</td></tr>';
  document.getElementById('lab-body').innerHTML = MFG_RES.lab.map((b, i) => `<tr data-i="${i}">
      <td>${inp('b-code', b.code)}</td><td>${inp('b-name', b.name)}</td><td>${numI('b-rate', b.rate)}</td>
      <td><input class="cell-input num b-srate" type="number" min="0" step="any" value="${b.srate ?? ''}" placeholder="—"
           title="Selling price per hour, for the labour of a kit sold"${ro3}></td>
      <td>${numI('b-npeop', b.npeop)}</td><td>${numI('b-hday', b.hday)}</td><td>${inp('b-days', b.days ?? '12345')}</td>
      <td>${numI('b-eff', b.eff ?? 100)}</td><td class="num">${b.day_hours ?? ''}</td>
      <td style="text-align:center;"><input type="checkbox" class="b-fact" ${b.fact !== 0 ? 'checked' : ''}${ro3}></td>
      <td>${b.used ? b.used + ' op(s)' : ''}</td>
      <td>${w3 && !b.used ? `<button class="act-btn small" onclick="ccnRemove('lab', ${i})">Remove</button>` : ''}</td></tr>`).join('')
    || '<tr><td colspan="12" class="empty-msg">No labour type yet.</td></tr>';
  const opts = (list, sel, blank) => `<option value="">${blank}</option>` + list.map(x =>
    `<option value="${esc(x.code)}" ${x.code === sel ? 'selected' : ''}>${esc(x.code)} — ${esc(x.name)}</option>`).join('');
  document.getElementById('cal-body').innerHTML = MFG_RES.cal.map((e, i) => `<tr data-i="${i}">
      <td><input class="cell-input k-from" type="date" value="${e.dfrom ?? ''}"${ro2}></td>
      <td><input class="cell-input k-to" type="date" value="${e.dto ?? ''}"${ro2}></td>
      <td><select class="cell-input k-ccn"${ro2}>${opts(MFG_RES.ccn, e.ccn_code, 'whole plant')}</select></td>
      <td><select class="cell-input k-lab"${ro2}>${opts(MFG_RES.lab, e.lab_code, 'everyone')}</select></td>
      <td>${numI('k-hours', e.hours ?? 0, ro2)}</td><td>${inp('k-note', e.note, '', ro2)}</td>
      <td>${w2 ? `<button class="act-btn small" onclick="ccnRemove('cal', ${i})">Remove</button>` : ''}</td></tr>`).join('')
    || '<tr><td colspan="7" class="empty-msg">No exception: every working day is a normal day.</td></tr>';
}

function ccnCollect(kind) {
  const rows = [...document.querySelectorAll(`#${kind}-body tr[data-i]`)];
  const g = (tr, c) => tr.querySelector('.' + c).value.trim();
  const n = (tr, c) => parseFloat(g(tr, c) || 0);
  if (kind === 'ccn') MFG_RES.ccn = rows.map(tr => ({ ...MFG_RES.ccn[tr.dataset.i], code: g(tr, 'c-code').toUpperCase(),
    name: g(tr, 'c-name'), loc_full: g(tr, 'c-loc').toUpperCase(), nmach: n(tr, 'c-nmach'), hshift: n(tr, 'c-hshift'),
    nshift: n(tr, 'c-nshift'), days: g(tr, 'c-days'), eff: n(tr, 'c-eff'), rate: n(tr, 'c-rate'),
    frent: tr.querySelector('.c-frent').checked ? 1 : 0, fact: tr.querySelector('.c-fact').checked ? 1 : 0 }));
  if (kind === 'lab') MFG_RES.lab = rows.map(tr => ({ ...MFG_RES.lab[tr.dataset.i], code: g(tr, 'b-code').toUpperCase(),
    name: g(tr, 'b-name'), rate: n(tr, 'b-rate'), srate: g(tr, 'b-srate') === '' ? null : n(tr, 'b-srate'), npeop: n(tr, 'b-npeop'), hday: n(tr, 'b-hday'), days: g(tr, 'b-days'),
    eff: n(tr, 'b-eff'), fact: tr.querySelector('.b-fact').checked ? 1 : 0 }));
  if (kind === 'cal') MFG_RES.cal = rows.map(tr => ({ dfrom: g(tr, 'k-from'), dto: g(tr, 'k-to') || g(tr, 'k-from'),
    ccn_code: g(tr, 'k-ccn') || null, lab_code: g(tr, 'k-lab') || null, hours: n(tr, 'k-hours'), note: g(tr, 'k-note') || null }));
}

function ccnAdd(kind) {
  ccnCollect(kind);
  const blank = { ccn: { code: '', name: '', nmach: 1, hshift: 8, nshift: 1, days: '12345', eff: 100, rate: 0, fact: 1 },
                  lab: { code: '', name: '', rate: 0, npeop: 1, hday: 8, days: '12345', eff: 100, fact: 1 },
                  cal: { dfrom: todayIso(), dto: todayIso(), hours: 0 } }[kind];
  MFG_RES[kind].push(blank);
  renderResources();
}

function ccnRemove(kind, i) { ccnCollect(kind); MFG_RES[kind].splice(i, 1); renderResources(); }

async function ccnSave(kind) {
  ccnCollect(kind);
  try {
    if (kind === 'ccn') MFG_RES = await api('/mfg/cost-centres', 'PUT', MFG_RES.ccn.map(c => ({
      id: c.id || null, code: c.code, name: c.name, loc: c.loc_full || null, nmach: c.nmach, hshift: c.hshift,
      nshift: c.nshift, days: c.days, eff: c.eff, rate: c.rate, fact: c.fact, note: c.note || null, frent: c.frent || 0 })));
    if (kind === 'lab') MFG_RES = await api('/mfg/labour', 'PUT', MFG_RES.lab.map(b => ({
      id: b.id || null, code: b.code, name: b.name, rate: b.rate, srate: b.srate ?? null, npeop: b.npeop, hday: b.hday, days: b.days,
      eff: b.eff, fact: b.fact, note: b.note || null })));
    if (kind === 'cal') MFG_RES = await api('/mfg/calendar', 'PUT', MFG_RES.cal.map(e => ({
      dfrom: e.dfrom, dto: e.dto, ccn: e.ccn_code, lab: e.lab_code, hours: e.hours, note: e.note })));
    renderResources();
    setMsg('ccn-msg', 'Saved.', 'ok');
  } catch (e) { setMsg('ccn-msg', esc(e.message), 'err'); }
}

async function loadCapacity() {
  const box = document.getElementById('cap-body');
  const start = document.getElementById('cap-start').value || todayIso();
  const weeks = document.getElementById('cap-weeks').value || 8;
  let d;
  try { d = await api(`/mfg/capacity?start=${start}&weeks=${weeks}`); } catch (e) { box.innerHTML = `<div class="msg err">${esc(e.message)}</div>`; return; }
  const head = d.weeks.map(w => `<th class="num">${new Date(w + 'T00:00:00').toLocaleDateString('en-IE', { day: '2-digit', month: 'short' })}</th>`).join('');
  const part = (title, rows) => `<tr><th colspan="${d.weeks.length + 1}" style="text-align:left;">${title}</th></tr>` + rows.map(r =>
    `<tr><td><b>${esc(r.code)}</b> <span class="hint" style="margin:0;">${esc(r.name)}</span></td>${r.hours.map(h =>
      `<td class="num"${h ? '' : ' style="opacity:.45;"'}>${h ? qtyFmt(h) : '0'}</td>`).join('')}</tr>`).join('');
  box.innerHTML = `<table class="stock-table" data-plain><thead><tr><th>Hours available, week of</th>${head}</tr></thead><tbody>
    ${part('Cost centres', d.ccn)}${part('Labour', d.lab)}</tbody></table>`;
}


// ══════════════ Routings ══════════════

let RTG_PART = null, RTG_REVS = [], RTG_CUR = null, RTG_OPS = [];

async function goToRoutings(sku) {
  showScreen('screen-rtg');
  if (!MFG_RES.ccn.length) { try { MFG_RES = await api('/mfg/resources'); } catch (e) { /* read-only */ } }
  if (sku) { document.getElementById('rtg-sku').value = sku; return rtgFind(); }
  if (!RTG_PART) rtgFind();
}

async function rtgFind() {
  const q = document.getElementById('rtg-sku').value.trim();
  const list = document.getElementById('rtg-list');
  if (q && !q.includes('*')) {
    try { await rtgOpenPart(q); list.style.display = 'none'; return; } catch (e) { /* search */ }
  }
  let d;
  try { d = await api(`/routings${q ? '?q=' + enc(q) : ''}`); } catch (e) { setMsg('rtg-msg', esc(e.message), 'err'); return; }
  list.style.display = '';
  document.getElementById('rtg-part').style.display = 'none';
  document.getElementById('rtg-list-body').innerHTML = d.parts.map(p => `
    <tr style="cursor:pointer;" onclick="rtgOpenPart('${esc(p.sku)}')"><td><b>${esc(p.sku)}</b></td><td>${esc(p.name)}</td>
      <td class="num">${p.nrev}</td><td>${p.rev_today ? 'rev ' + esc(p.rev_today) : '<span class="hint" style="margin:0;">none</span>'}</td>
      <td class="num">${p.ndraft || ''}</td></tr>`).join('')
    || `<tr><td colspan="5" class="empty-msg">${q ? 'No part with a routing matches.' : 'No routing yet — type a made part above to start one.'}</td></tr>`;
}

async function rtgOpenPart(sku, keepId) {
  const d = await api(`/routings?sku=${enc(sku)}`);
  RTG_PART = d.part; RTG_REVS = d.revisions;
  document.getElementById('rtg-sku').value = RTG_PART.sku;
  document.getElementById('rtg-list').style.display = 'none';
  document.getElementById('rtg-part').style.display = '';
  const made = ['M', 'BM', 'K'].includes((RTG_PART.ptyp || 'B').toUpperCase());
  document.getElementById('rtg-title').innerHTML = `${esc(RTG_PART.sku)} — ${esc(RTG_PART.name)}` +
    ((RTG_PART.ptyp || '').toUpperCase() === 'K' ? ' <span class="flag flag-cheap" title="A kit: the labour of this routing is sold with it">kit labour</span>' : '') +
    (made ? '' : ' <span class="flag flag-over">bought part — set it to Made in Parts info first</span>');
  document.querySelectorAll('.rtg-w').forEach(b => b.style.display = can('MFG', 2) && made ? '' : 'none');
  renderRtgRevs();
  const pick = keepId || (RTG_REVS.find(r => r.applies_today) || RTG_REVS.find(r => r.stat === 'DRAFT') || RTG_REVS[RTG_REVS.length - 1] || {}).id;
  if (pick) await rtgOpen(pick); else document.getElementById('rtg-detail').style.display = 'none';
}

function renderRtgRevs() {
  document.getElementById('rtg-revs').innerHTML = RTG_REVS.map(r => `
    <tr style="cursor:pointer;${RTG_CUR && RTG_CUR.id === r.id ? ' outline:2px solid var(--orange);' : ''}" onclick="rtgOpen(${r.id})">
      <td><b>${esc(r.rev)}</b></td><td>${bomStat(r.stat)}</td><td>${r.dfrom ? bomDay(r.dfrom) : '<i>always</i>'}</td>
      <td>${r.dto ? bomDay(r.dto) : ''}</td><td class="num">${r.nops}</td>
      <td>${r.applies_today ? '<span class="flag flag-cheap">today</span>' : ''}</td><td>${esc(r.note || '')}</td></tr>`).join('')
    || '<tr><td colspan="7" class="empty-msg">No revision yet — "+ New revision" starts revision A.</td></tr>';
}

async function rtgOpen(id) {
  try { RTG_CUR = await api(`/routings/${id}`); } catch (e) { setMsg('rtg-msg', esc(e.message), 'err'); return; }
  RTG_OPS = RTG_CUR.ops.map(o => ({ ...o, labour: o.labour.map(l => ({ ...l })) }));
  document.getElementById('rtg-detail').style.display = '';
  renderRtgRevs(); renderRtgHead(); renderRtgOps();
  document.getElementById('rtg-cost').innerHTML = '';
  setMsg('rtg-msg', '');
}

function rtgDraft() { return RTG_CUR && RTG_CUR.stat === 'DRAFT' && can('MFG', 2); }

function renderRtgHead() {
  const r = RTG_CUR, draft = rtgDraft(), rel = r.stat === 'RELEASED' && can('MFG', 2);
  const set = (id, v, on) => { const e = document.getElementById(id); e.value = v ?? ''; e.disabled = !on; };
  set('rtg-rev', r.rev, draft); set('rtg-dfrom', r.dfrom, draft || rel); set('rtg-dto', r.dto, draft || rel); set('rtg-note', r.note, draft || rel);
  document.getElementById('rtg-stat').innerHTML = bomStat(r.stat) +
    (r.drel ? ` <span class="hint" style="margin:0;">${utcLocal(r.drel)}${r.rel_code ? ' by ' + esc(r.rel_code) : ''}</span>` : '');
  document.getElementById('rtg-save-head').style.display = draft || rel ? '' : 'none';
  document.querySelectorAll('.rtg-d').forEach(e => e.style.display = draft ? '' : 'none');
  const acts = [];
  if (draft) acts.push('<button class="act-btn primary" onclick="rtgSaveOps()">Save operations</button>');
  if (r.stat === 'DRAFT' && can('MFG', 3)) acts.push('<button class="act-btn" onclick="rtgAction(\'release\')">Release</button>');
  if (r.stat === 'RELEASED' && can('MFG', 3)) acts.push('<button class="act-btn" onclick="if (armed(this)) rtgAction(\'obsolete\')">Make obsolete</button>');
  if (r.stat !== 'DRAFT' && can('MFG', 3)) acts.push('<button class="act-btn" onclick="if (armed(this)) rtgAction(\'draft\')">Back to draft</button>');
  if (r.stat === 'DRAFT' && can('MFG', 2)) acts.push('<button class="act-btn" onclick="if (armed(this)) rtgDelete()">Delete the draft</button>');
  document.getElementById('rtg-actions').innerHTML = acts.join('');
}

function renderRtgOps() {
  const draft = rtgDraft(), ro = draft ? '' : ' disabled';
  const ccnOpts = sel => MFG_RES.ccn.filter(c => c.fact || c.code === sel).map(c =>
    `<option value="${esc(c.code)}" ${c.code === sel ? 'selected' : ''}>${esc(c.code)} — ${esc(c.name)}</option>`).join('');
  const labOpts = sel => MFG_RES.lab.filter(b => b.fact || b.code === sel).map(b =>
    `<option value="${esc(b.code)}" ${b.code === sel ? 'selected' : ''}>${esc(b.code)}</option>`).join('');
  const nI = (cls, v, w = 70) => `<input class="cell-input num ${cls}" type="number" min="0" step="any" style="width:${w}px;" value="${v ?? 0}"${ro}>`;
  document.getElementById('rtg-ops').innerHTML = RTG_OPS.map((o, i) => `<tr data-i="${i}" style="vertical-align:top;">
      <td><input class="cell-input num o-opr" type="number" min="1" step="10" value="${o.opr ?? (i + 1) * 10}"${ro}></td>
      <td><input class="cell-input o-name" value="${esc(o.name || '')}" placeholder="Cut, weld, paint…"${ro}></td>
      <td><select class="cell-input o-ccn"${ro}>${ccnOpts(o.ccn_code)}</select></td>
      <td>${nI('o-setup', o.setup)}</td><td>${nI('o-run', o.run)}</td><td>${nI('o-wait', o.wait, 60)}</td>
      <td>${(o.labour || []).map((l, j) => `<div class="o-lab" data-j="${j}" style="display:flex; gap:4px; margin-bottom:3px; align-items:center;">
          <select class="cell-input l-lab" style="width:110px;"${ro}>${labOpts(l.lab_code)}</select>
          ${nI('l-npeop', l.npeop ?? 1, 50)}${nI('l-setup', l.setup, 60)}${nI('l-run', l.run, 60)}
          ${draft ? `<button class="act-btn small" onclick="rtgDelLab(${i}, ${j})">×</button>` : ''}</div>`).join('')}
        ${draft ? `<button class="act-btn small" onclick="rtgAddLab(${i})">+ labour</button>` : (o.labour || []).length || o.sub_code ? '' : '<span class="hint" style="margin:0;">machine only</span>'}
        ${draft || o.sub_code ? `<div style="display:flex; gap:4px; align-items:center; margin-top:4px; flex-wrap:wrap;" title="Done outside by a subcontractor: no machine or labour of ours — its price per unit and lead time instead">
          <span class="hint" style="margin:0;">Subcontracted to</span>
          <input class="cell-input o-sub" style="width:80px;" placeholder="code" value="${esc(o.sub_code || '')}"${ro}>
          <input class="cell-input num o-sprice" type="number" min="0" step="any" style="width:70px;" placeholder="price/u" value="${o.sprice ?? ''}"${ro}>
          <input class="cell-input num o-slead" type="number" min="0" step="1" style="width:55px;" placeholder="days" value="${o.slead ?? ''}"${ro}></div>` : ''}</td>
      <td>${draft ? `<button class="act-btn small" onclick="rtgDelOp(${i})">Remove</button>` : ''}</td></tr>`).join('')
    || `<tr><td colspan="8" class="empty-msg">${draft ? (MFG_RES.ccn.length ? 'No operation yet — "+ Operation".' : 'Set up the cost centres first (Manufacturing > Cost centres & labour).') : 'No operation.'}</td></tr>`;
}

function rtgCollect() {
  document.querySelectorAll('#rtg-ops tr[data-i]').forEach(tr => {
    const o = RTG_OPS[Number(tr.dataset.i)];
    const v = c => tr.querySelector('.' + c).value;
    Object.assign(o, { opr: Number(v('o-opr')) || null, name: v('o-name').trim(), ccn_code: v('o-ccn'),
                       setup: parseFloat(v('o-setup') || 0), run: parseFloat(v('o-run') || 0), wait: parseFloat(v('o-wait') || 0),
                       ...(tr.querySelector('.o-sub') ? { sub_code: v('o-sub').trim().toUpperCase() || null,
                         sprice: v('o-sprice') === '' ? null : parseFloat(v('o-sprice')), slead: v('o-slead') === '' ? null : parseInt(v('o-slead'), 10) } : {}) });
    o.labour = [...tr.querySelectorAll('.o-lab')].map(div => ({ lab_code: div.querySelector('.l-lab').value,
      npeop: parseFloat(div.querySelector('.l-npeop').value || 1), setup: parseFloat(div.querySelector('.l-setup').value || 0),
      run: parseFloat(div.querySelector('.l-run').value || 0) }));
  });
}

function rtgAddOp() {
  rtgCollect();
  const last = RTG_OPS.length ? Math.max(...RTG_OPS.map(o => o.opr || 0)) : 0;
  RTG_OPS.push({ opr: last + 10, name: '', ccn_code: (MFG_RES.ccn[0] || {}).code, setup: 0, run: 0, wait: 0, labour: [] });
  renderRtgOps();
}
function rtgDelOp(i) { rtgCollect(); RTG_OPS.splice(i, 1); renderRtgOps(); }
function rtgAddLab(i) { rtgCollect(); RTG_OPS[i].labour.push({ lab_code: (MFG_RES.lab[0] || {}).code, npeop: 1, setup: 0, run: 0 }); renderRtgOps(); }
function rtgDelLab(i, j) { rtgCollect(); RTG_OPS[i].labour.splice(j, 1); renderRtgOps(); }

async function rtgSaveOps() {
  rtgCollect();
  const ops = RTG_OPS.map(o => ({ opr: o.opr, name: o.name, ccn: o.ccn_code, setup: o.setup, run: o.run, wait: o.wait,
    note: o.note || null, labour: o.labour.map(l => ({ lab: l.lab_code, npeop: l.npeop, setup: l.setup, run: l.run })),
    sub: o.sub_code || null, sprice: o.sprice, slead: o.slead }));
  try {
    RTG_CUR = await api(`/routings/${RTG_CUR.id}/ops`, 'PUT', ops);
    RTG_OPS = RTG_CUR.ops.map(o => ({ ...o, labour: o.labour.map(l => ({ ...l })) }));
    renderRtgOps();
    await rtgRefresh();
    setMsg('rtg-msg', 'Operations saved.', 'ok');
  } catch (e) { setMsg('rtg-msg', esc(e.message), 'err'); }
}

async function rtgRefresh() { RTG_REVS = (await api(`/routings?sku=${enc(RTG_PART.sku)}`)).revisions; renderRtgRevs(); }

async function rtgSaveHead() {
  const v = id => document.getElementById(id).value;
  const body = { dfrom: v('rtg-dfrom') || null, dto: v('rtg-dto') || null, note: v('rtg-note') };
  const clear = [];
  if (!body.dfrom) clear.push('dfrom');
  if (!body.dto) clear.push('dto');
  if (!body.note.trim()) clear.push('note');
  if (rtgDraft()) body.rev = v('rtg-rev');
  try {
    RTG_CUR = await api(`/routings/${RTG_CUR.id}`, 'PATCH', { ...body, clear });
    await rtgRefresh(); renderRtgHead();
    setMsg('rtg-msg', 'Saved.', 'ok');
  } catch (e) { setMsg('rtg-msg', esc(e.message), 'err'); }
}

async function rtgAction(action) {
  try {
    if (rtgDraft() && action === 'release') await rtgSaveOps();
    RTG_CUR = await api(`/routings/${RTG_CUR.id}/action`, 'POST', { action });
    RTG_OPS = RTG_CUR.ops.map(o => ({ ...o, labour: o.labour.map(l => ({ ...l })) }));
    await rtgRefresh(); renderRtgHead(); renderRtgOps();
    setMsg('rtg-msg', { release: 'Released.', obsolete: 'Made obsolete.', draft: 'A draft again.' }[action], 'ok');
  } catch (e) { setMsg('rtg-msg', esc(e.message), 'err'); }
}

async function rtgNew() {
  try { const r = await api('/routings', 'POST', { sku: RTG_PART.sku }); await rtgOpenPart(RTG_PART.sku, r.id);
        setMsg('rtg-msg', `Revision ${esc(r.rev)} created — add its operations.`, 'ok'); }
  catch (e) { setMsg('rtg-msg', esc(e.message), 'err'); }
}

async function rtgCopy() {
  if (!RTG_CUR) return;
  const from = RTG_CUR.rev;
  try { const r = await api(`/routings/${RTG_CUR.id}/copy`, 'POST', {}); await rtgOpenPart(RTG_PART.sku, r.id);
        setMsg('rtg-msg', `Revision ${esc(r.rev)} created from ${esc(from)}.`, 'ok'); }
  catch (e) { setMsg('rtg-msg', esc(e.message), 'err'); }
}

async function rtgDelete() {
  try { await api(`/routings/${RTG_CUR.id}`, 'DELETE'); RTG_CUR = null; await rtgOpenPart(RTG_PART.sku); setMsg('rtg-msg', 'Draft deleted.', 'ok'); }
  catch (e) { setMsg('rtg-msg', esc(e.message), 'err'); }
}

async function rtgCost() {
  const box = document.getElementById('rtg-cost');
  const qty = parseFloat(document.getElementById('rtg-x-qty').value) || 1;
  let d;
  try { d = await api(`/routings/cost?sku=${enc(RTG_PART.sku)}&qty=${qty}&rtg=${RTG_CUR.id}`); }
  catch (e) { box.innerHTML = `<div class="msg err">${esc(e.message)}</div>`; return; }
  const m = v => num(v, 2);
  box.innerHTML = `<table class="stock-table" data-plain style="margin-top:8px;">
    <thead><tr><th>Op</th><th>Name</th><th>Cost centre</th><th class="num">Machine h</th><th class="num">Machine cost</th>
      <th class="num">Labour h</th><th class="num">Labour cost</th><th class="num">Days</th></tr></thead>
    <tbody>${d.ops.map(o => `<tr><td>${o.opr}</td><td>${esc(o.name)}</td><td>${esc(o.ccn)}</td><td class="num">${qtyFmt(o.machine_hours)}</td>
      <td class="num">${m(o.machine_cost)}</td><td class="num">${qtyFmt(o.labour_hours)}</td><td class="num">${m(o.labour_cost)}</td>
      <td class="num">${qtyFmt(o.days)}</td></tr>`).join('')}
    <tr style="font-weight:700;"><td colspan="4">For ${qtyFmt(d.qty)} — per unit ${m((d.machine + d.labour) / d.qty)} ${esc(d.cur || '')}</td>
      <td class="num">${m(d.machine)}</td><td></td><td class="num">${m(d.labour)}</td><td class="num">${qtyFmt(d.days)}</td></tr></tbody></table>`;
}


// ══════════════ Manufacturing orders ══════════════
// Planned (DRAFT) → Released (CONFIRMED) → In progress (PARTIAL) → Closed. Components are picked by the
// storeman (Production picking) or issued here in a plant without picking; operators report each operation;
// the last one receives the good parts; closing settles the actual cost.

let MO_CUR = null, MO_LOCS = [];
const MO_STAT = { DRAFT: ['Planned', '#9a7400'], CONFIRMED: ['Released', '#1f6fb2'], PARTIAL: ['In progress', '#e07b00'],
                  CLOSED: ['Closed', '#2e9e44'], CANCELLED: ['Cancelled', '#777'] };
const moStat = s => `<span style="color:${(MO_STAT[s] || [s, ''])[1]}; font-weight:700;">${(MO_STAT[s] || [s])[0]}</span>`;

async function goToMos(id) {
  showScreen('screen-mo');
  if (!MO_LOCS.length) {
    try { MO_LOCS = (await api('/locations')).filter(l => l.fown && ['WH', 'PL'].includes(l.type)); } catch (e) { MO_LOCS = []; }
    const opts = MO_LOCS.map(l => `<option value="${l.id}">${esc(l.full)} — ${esc(l.name)}</option>`).join('');
    document.getElementById('mo-f-loc').innerHTML = '<option value="">All</option>' + opts;
    document.getElementById('mo-n-loc').innerHTML = opts;
    if (homeLocId() && MO_LOCS.some(l => l.id === homeLocId())) document.getElementById('mo-n-loc').value = homeLocId();
  }
  document.querySelectorAll('.mo-w').forEach(b => b.style.display = can('MFG', 2) ? '' : 'none');
  if (id) { switchMoTab('orders'); return moOpen(id); }
  moList();
}

async function moList() {
  const v = id => document.getElementById(id).value;
  const q = new URLSearchParams({ stat: v('mo-f-stat') });
  if (v('mo-f-q').trim()) q.set('sku', v('mo-f-q').trim());
  if (v('mo-f-loc')) q.set('loc_id', v('mo-f-loc'));
  let rows;
  try { rows = await api('/mo?' + q); } catch (e) { setMsg('mo-msg', esc(e.message), 'err'); return; }
  document.getElementById('mo-list-body').innerHTML = rows.map(r => `
    <tr style="cursor:pointer;${MO_CUR && MO_CUR.id === r.id ? ' outline:2px solid var(--orange);' : ''}" onclick="moOpen(${r.id})">
      <td><b>${esc(r.num)}</b></td><td>${esc(r.msku)} <span class="hint" style="margin:0;">${esc(r.part_name)}${r.mpar_num ? ' · for ' + esc(r.mpar_num) : ''}${r.sws ? ' · swap of ' + esc(r.sws) : ''}</span></td>
      <td class="num">${qtyFmt(r.mqty)}</td><td class="num">${r.received ? qtyFmt(r.received) : ''}</td>
      <td>${bomDay(r.mstart)}</td><td>${bomDay(r.mdue)} ${r.late ? '<span class="flag flag-late">late</span>' : ''}</td>
      <td>${moStat(r.stat)}</td><td>${esc(r.loc_full)}</td>
      <td>${r.so_num ? esc(r.so_num) + ' <span class="hint" style="margin:0;">' + esc(r.trd_name || '') + '</span>' : ''}</td></tr>`).join('')
    || '<tr><td colspan="9" class="empty-msg">No manufacturing order.</td></tr>';
}

function moNewToggle(on) {
  document.getElementById('mo-new').style.display = on ? '' : 'none';
  if (on) document.getElementById('mo-n-sku').focus();
}

async function moSetPrj(prj) {
  try {
    MO_CUR = await api(`/mo/${MO_CUR.id}`, 'PATCH', { prj });
    renderMo();
    setMsg('mo-msg', prj ? `${esc(MO_CUR.num)} is now on ${esc(prj)} (its subcontract PO lines follow).` : 'Off its project.', 'ok');
  } catch (e) { setMsg('mo-msg', esc(e.message), 'err'); renderMo(); }
}

async function moCreate(extra) {
  const v = id => document.getElementById(id).value;
  const body = extra || { sku: v('mo-n-sku').trim(), qty: parseFloat(v('mo-n-qty')) || null, loc_id: parseInt(v('mo-n-loc'), 10) || null,
                          due: v('mo-n-due') || null, start: v('mo-n-start') || null, note: v('mo-n-note').trim() || null,
                          subs: document.getElementById('mo-n-subs').checked };
  try {
    const m = await api('/mo', 'POST', body);
    moNewToggle(false);
    MO_CUR = m; renderMo(); moList();
    const nsub = (m.subs || []).length;
    setMsg('mo-msg', `${esc(m.num)} planned${nsub ? ` with ${nsub} sub-MO${nsub > 1 ? 's' : ''} (${m.subs.map(x => esc(x.num)).join(', ')})` : ''}`
      + ' — check the components and dates, then release it.', 'ok');
    return m;
  } catch (e) { setMsg('mo-msg', esc(e.message), 'err'); }
}

async function moOpen(id) {
  try { MO_CUR = await api(`/mo/${id}`); } catch (e) { setMsg('mo-msg', esc(e.message), 'err'); return; }
  renderMo(); moList(); setMsg('mo-msg', '');
}

async function moReload() { MO_CUR = await api(`/mo/${MO_CUR.id}`); renderMo(); moList(); }

// A parts swap: what comes off, what goes on, and one button when the mechanic has finished.
function moSwapHtml(m, open) {
  const s = m.swap, on = m.components.filter(c => c.sku !== s.sku), cur = esc(m.cost.cur || '');
  const list = rows => rows.map(r => `<li><b>${esc(r.sku)}</b> ${esc(r.name)}${r.qty === 1 ? '' : ` × ${qtyFmt(r.qty)}`}</li>`).join('') || '<li>nothing</li>';
  return `<div class="opt-card" style="margin-top:12px; display:flow-root;"><b>Parts swap</b>: ${esc(s.sku)}${s.num ? `, serial number <b>${esc(s.num)}</b>,` : ''} becomes <b>${esc(m.msku)}</b>${s.num ? ' and keeps its number' : ''}.
    <div style="display:flex; gap:40px; flex-wrap:wrap; margin:8px 0;"><div>Take off<ul style="margin:4px 0 0 18px;">${list(s.off)}</ul></div>
      <div>Put on<ul style="margin:4px 0 0 18px;">${list(on)}</ul></div></div>
    ${open && can('MFG', 2) ? `<label class="opt-pick" style="display:inline-flex;">Minutes it took<input id="mo-swap-min" type="number" min="0" step="5" class="small-input" style="width:90px;" value="${s.mins ?? 0}"></label>
      <button class="act-btn primary" onclick="if (armed(this)) moSwapDone()">Swap done</button>
      <div class="hint">The new parts leave the stock, the old ones go back on the shelf at what they are worth${s.off.length ? ` (${s.off.map(r => `${esc(r.sku)} ${num(r.val)} ${cur}`).join(', ')})` : ''}, and the order closes.</div>` : ''}
    ${m.stat === 'CLOSED' ? `<div class="hint">Done. Back in stock: ${s.off.map(r => `${esc(r.sku)}${r.qty === 1 ? '' : ` × ${qtyFmt(r.qty)}`} at ${num(r.val)} ${cur}`).join(', ') || 'nothing'}.</div>` : ''}</div>`;
}

async function moSwapDone() {
  const v = document.getElementById('mo-swap-min').value;
  try {
    MO_CUR = await api(`/mo/${MO_CUR.id}/swap-done`, 'POST', { minutes: v === '' ? null : parseFloat(v) });
    renderMo(); moList();
    setMsg('mo-msg', `${esc(MO_CUR.msku)} is in stock, ready to deliver. It cost ${num(MO_CUR.cost.received_value)} ${esc(MO_CUR.cost.cur || '')}.`, 'ok');
  } catch (e) { setMsg('mo-msg', esc(e.message), 'err'); }
}

function renderMo() {
  const m = MO_CUR, box = document.getElementById('mo-detail');
  if (!renderMo.prjLoaded) { renderMo.prjLoaded = true; loadOpenProjects().then(() => MO_CUR && renderMo()); }
  if (!m) { box.style.display = 'none'; return; }
  box.style.display = '';
  const draft = m.stat === 'DRAFT' && can('MFG', 2), open = ['CONFIRMED', 'PARTIAL'].includes(m.stat);
  document.getElementById('mo-title').innerHTML = `${esc(m.num)} — ${esc(m.msku)} ${esc(m.part_name)} &nbsp; ${moStat(m.stat)}` +
    (m.start_past ? ' <span class="flag flag-late" title="Scheduled backward from the due day, the start is already past">start is in the past — the due day cannot be met</span>' : '');
  const set = (id, val, on) => { const e = document.getElementById(id); e.value = val ?? ''; e.disabled = !on; };
  set('mo-qty', m.mqty, draft); set('mo-due', m.mdue, draft); set('mo-start', m.mstart, draft); set('mo-note', m.note, can('MFG', 2));
  document.getElementById('mo-info').innerHTML = bikePic(m.pic, 280) + (m.conf ? `<div class="conf" style="font-size:14px; margin-bottom:6px;">${esc(m.conf)}</div>` : '') + [
    `<b>Plant</b> ${esc(m.loc_full)} — ${esc(m.loc_name)}${m.fpick ? ' <span class="hint" style="margin:0;">(picking)</span>' : ''}`,
    `<b>Bill of materials</b> <a href="#" onclick="goToBoms('${esc(m.msku)}'); return false;">rev ${esc(m.bom_rev || '?')}</a>`,
    `<b>Routing</b> ${m.rtg_rev ? `<a href="#" onclick="goToRoutings('${esc(m.msku)}'); return false;">rev ${esc(m.rtg_rev)}</a>` : '<i>none</i>'}`,
    m.mpar_num ? `<b>Sub-MO of</b> <a href="#" onclick="moOpen(${m.mpar}); return false;">${esc(m.mpar_num)}</a>`
      : (m.so_num ? `<b>For</b> ${esc(m.so_num)} line ${m.so_line} — ${esc(m.trd_name || '')}` : '<b>For</b> stock'),
    `<b>Project</b>${prjLineSelect(m.prj_num, null, `moSetPrj(this.value)`, can('MFG', 2) && m.stat !== 'CANCELLED') || ' <i>none</i>'}`,
    `<b>Department</b>${depHeadSelect('orh', m.id, m.dep_code, m.own, can('MFG', 2) && m.stat !== 'CANCELLED', 'moReload')}`,
    `<b>Received</b> ${qtyFmt(m.received)} of ${qtyFmt(m.mqty)} ${esc(m.uni || '')}`,
    m.cre_code ? `<b>By</b> ${esc(m.cre_code)}` : ''].filter(Boolean).join(' &nbsp;·&nbsp; ');
  if (m.swap) document.getElementById('mo-info').insertAdjacentHTML('beforeend', moSwapHtml(m, open));
  document.querySelectorAll('.mo-noswap').forEach(x => { x.style.display = m.swap ? 'none' : ''; });
  document.getElementById('mo-save').style.display = can('MFG', 2) && ['DRAFT', 'CONFIRMED', 'PARTIAL'].includes(m.stat) ? '' : 'none';
  const acts = [];
  if (draft) acts.push('<button class="act-btn primary" onclick="moAction(\'release\')">Release</button>');
  if (m.swap) acts.push(`<button class="act-btn${open ? ' primary' : ''}" onclick="printDoc('/print/swap/${m.id}')">Print the mechanic's sheet</button>`);
  if (m.stat === 'CONFIRMED' && can('MFG', 2) && !m.swap) acts.push('<button class="act-btn" onclick="if (armed(this)) moAction(\'plan\')">Back to planned</button>');
  if ((['DRAFT', 'CONFIRMED'].includes(m.stat) || (m.swap && open)) && can('MFG', 3)) acts.push('<button class="act-btn" onclick="if (armed(this)) moAction(\'cancel\')">Cancel the order</button>');
  if (open && can('MFG', 3) && !m.swap) acts.push('<button class="act-btn" onclick="if (armed(this)) moAction(\'close\')">Close — settle the cost</button>');
  document.getElementById('mo-actions').innerHTML = acts.join('');

  // components
  const left = m.components.filter(c => !c.fbfl && c.to_issue > 0).length;
  document.getElementById('mo-comps').innerHTML = m.components.map(c => `<tr>
      <td>${c.line}</td><td><b>${esc(c.sku)}</b></td><td>${esc(c.name)}${c.sub_mo
        ? ` <span class="flag flag-price" title="Made on its own sub-MO">${esc(c.sub_mo)}</span>`
        : (c.made && !m.swap ? ' <span class="hint" style="margin:0;">made — no sub-MO</span>' : '')}</td><td>${c.opr ?? ''}</td>
      <td>${c.fbfl ? '<span class="flag flag-short" title="Consumed automatically when the operation is reported">backflush</span>' : ''}</td>
      <td class="num">${qtyFmt(c.qty)} ${esc(c.uni || '')}</td><td class="num">${c.issued ? qtyFmt(c.issued) : ''}</td>
      <td class="num">${c.in_picking ? qtyFmt(c.in_picking) : ''}${c.at_sub ? ` <span class="flag flag-price" title="Sent to the subcontractor: still ours, issued from there when the operation is reported">${qtyFmt(c.at_sub)} at sub.</span>` : ''}</td>
      <td class="num">${c.to_issue && !c.fbfl ? '<b>' + qtyFmt(c.to_issue) + '</b>' : ''}</td>
      <td class="num">${c.issued_value ? num(c.issued_value) : ''}</td></tr>`).join('')
    || '<tr><td colspan="10" class="empty-msg">No component.</td></tr>';
  const ca = [];
  if (open && left && can('DEL', 2) && m.fpick) ca.push('<button class="act-btn primary" onclick="moPicking()">Picking list for the storeman</button>');
  if (open && left && can('MFG', 2) && !m.fpick && !m.swap) ca.push('<button class="act-btn primary" onclick="if (armed(this)) moIssue()">Issue the components</button>');
  ca.push(...m.pickings.map(p => `<span class="hint" style="margin:0 6px;">${esc(p.num)} ${esc(p.stat.toLowerCase())}
      <a href="#" onclick="printDoc('/print/picking/${p.id}'); return false;">print</a></span>`));
  document.getElementById('mo-comp-acts').innerHTML = ca.join('');

  // sub-MOs (multi-level)
  const subs = m.subs || [], miss = m.subs_missing || [];
  document.getElementById('mo-subs-box').style.display = subs.length || miss.length ? '' : 'none';
  document.getElementById('mo-subs').innerHTML = subs.map(x => `
    <tr style="cursor:pointer;${x.stat === 'CANCELLED' ? ' opacity:.45;' : ''}" onclick="moOpen(${x.id})">
      <td style="padding-left:${8 + (x.level - 1) * 22}px;">${x.level > 1 ? '└ ' : ''}<b>${esc(x.num)}</b></td>
      <td>${esc(x.msku)} <span class="hint" style="margin:0;">${esc(x.part_name)}</span></td>
      <td class="num">${qtyFmt(x.mqty)}</td><td class="num">${x.received ? qtyFmt(x.received) : ''}</td>
      <td>${bomDay(x.mstart)}</td><td>${bomDay(x.mdue)}</td><td>${moStat(x.stat)}</td></tr>`).join('')
    || '<tr><td colspan="7" class="empty-msg">No sub-MO yet.</td></tr>';
  const sa = [];
  if (miss.length && can('MFG', 2) && ['DRAFT', 'CONFIRMED', 'PARTIAL'].includes(m.stat))
    sa.push(`<button class="act-btn primary" onclick="moSubOrders()">Plan the sub-MOs (${miss.map(esc).join(', ')})</button>`);
  document.getElementById('mo-subs-acts').innerHTML = sa.join('');

  // operations + report form
  const rep = open && can('MFG', 2);
  document.getElementById('mo-ops').innerHTML = m.ops.map(o => `<tr>
      <td><b>${o.opr}</b></td><td>${esc(o.name || '')}</td><td>${esc(o.ccn_code)}</td>
      <td>${bomDay(o.dstart)}${o.dend && o.dend !== o.dstart ? ' → ' + bomDay(o.dend) : ''}</td>
      <td class="num">${qtyFmt(o.good)}${o.scrap ? ` <span class="flag flag-over" title="scrap">${qtyFmt(o.scrap)}</span>` : ''}</td>
      <td class="num">${qtyFmt(o.mh)} / ${qtyFmt(o.plan_mh)}</td><td class="num">${qtyFmt(o.lh)} / ${qtyFmt(o.plan_lh)}</td>
      <td>${o.sub_code ? `<span class="flag flag-price" title="Subcontracted: ${num(o.sprice)} a unit, ${o.slead || 0} day(s)">sub ${esc(o.sub_code)}</span>
            ${o.sub_po ? `<span class="link" onclick="openPO(${o.sub_po_id})">${esc(o.sub_po)}</span>`
              : (['CONFIRMED', 'PARTIAL'].includes(m.stat) && can('PO', 2) ? `<button class="act-btn small" onclick="moSubPo(${o.opr})">PO</button>` : '')}
            ${open && can('MFG', 2) ? `<button class="act-btn small" title="Send the components of this operation to the subcontractor (our stock at their place)" onclick="moSubSend(${o.opr})">Send parts</button>` : ''}
            ${open && can('MFG', 2) && m.components.some(c => c.at_sub > 0) ? `<button class="act-btn small" title="Bring back what is left at the subcontractor" onclick="if (armed(this)) moSubSend(${o.opr}, true)">Bring back</button>` : ''}`
          : (o.labour.map(l => `${esc(l.lab_code)}${l.npeop !== 1 ? ' ×' + l.npeop : ''}`).join(', ') || '<span class="hint" style="margin:0;">machine only</span>')}</td>
      <td>${rep ? `<button class="act-btn small" onclick="moReportForm(${o.opr})">Report</button>` : ''}${o.last ? ' <span class="hint" style="margin:0;" title="Reporting it receives the good parts">receives</span>' : ''}</td></tr>`).join('')
    || `<tr><td colspan="9" class="empty-msg">No routing: ${rep ? '<button class="act-btn small" onclick="moReportForm(null)">Report the quantity made</button>' : 'nothing to report.'}</td></tr>`;
  document.getElementById('mo-rep-form').style.display = 'none';

  // reports
  document.getElementById('mo-reps').innerHTML = m.reports.map(r => `<tr${r.fcan ? ' style="opacity:.45; text-decoration:line-through;"' : ''}>
      <td>${bomDay(r.ddoc)}</td><td>${r.opr ?? '—'}</td><td class="num">${qtyFmt(r.qgood)}</td><td class="num">${r.qscrap ? qtyFmt(r.qscrap) : ''}</td>
      <td class="num">${qtyFmt(r.mh)}</td><td>${r.labour.map(l => `${esc(l.lab_code)} ${qtyFmt(l.hours)} h`).join(', ')}</td>
      <td class="num">${num(r.mcost + r.labour.reduce((a, l) => a + l.cost, 0))}</td><td>${esc(r.mr_num || '')}</td>
      <td>${esc(r.usr_code || '')}</td><td>${esc(r.note || '')}</td>
      <td>${!r.fcan && open && can('MFG', 2) ? `<button class="act-btn small" onclick="if (armed(this)) moCancelReport(${r.id})">Cancel</button>` : ''}</td></tr>`).join('')
    || '<tr><td colspan="11" class="empty-msg">Nothing reported yet.</td></tr>';

  // cost: plan vs actual
  const c = m.cost, p = c.plan, a = c.actual, cur = esc(c.cur || '');
  const row = (label, pv, av) => `<tr><td>${label}</td><td class="num">${num(pv)}</td><td class="num">${num(av)}</td>
      <td class="num" style="color:${av - pv > 0.005 ? '#c62828' : '#2e7d32'};">${pv == null ? '' : num(av - pv)}</td></tr>`;
  document.getElementById('mo-cost').innerHTML = `<table class="stock-table" data-plain style="max-width:640px;">
    <thead><tr><th>${cur}</th><th class="num">Planned</th><th class="num">Actual so far</th><th class="num">Difference</th></tr></thead>
    <tbody>${row('Materials', p.materials, a.materials)}${row('Machine / subcontract', p.machine, a.machine)}${row('Labour', p.labour, a.labour)}
      <tr style="font-weight:700;"><td>Total</td><td class="num">${num(p.total)}</td><td class="num">${num(a.total)}</td>
        <td class="num">${num(a.total - p.total)}</td></tr>
      <tr><td>Per unit planned</td><td class="num">${num(c.plan_unit, 4)}</td><td colspan="2"></td></tr>
      <tr><td>Received into stock (at the planned unit cost)</td><td></td><td class="num">${num(c.received_value)}</td><td></td></tr>
      ${c.variance != null ? `<tr style="font-weight:700;"><td>Variance put on the stock at close</td><td></td><td class="num">${num(c.variance)}</td><td></td></tr>` : ''}
    </tbody></table>
    ${(m.sub_invoices || []).length ? `<div class="hint"><b>Subcontract invoices:</b> ${m.sub_invoices.map(x =>
      `${esc(x.num)} (${esc(x.ref || '')}) op ${x.opr} — ${num(x.amt)} ${esc(x.cur || '')}, ${x.sdif >= 0 ? '+' : ''}${num(x.sdif)}
       ${x.spst === 'WIP' ? 'on this order' : 'to the manufacturing variance (order already closed)'}`).join(' · ')}</div>` : ''}
    ${(m.rentals || []).length ? `<div class="hint"><b>Equipment rentals in the machine cost:</b> ${m.rentals.map(x =>
      `<a href="#" onclick="goToRentals('${esc(x.num)}'); return false;">${esc(x.num)}</a> ${esc(x.ccn_code)} — ${num(x.base + x.ext + x.fee)}
       (correction ${num(x.adj)} on its ${qtyFmt(x.hours)} h)`).join(' · ')}</div>` : ''}
    <div class="hint">${m.moves.map(x => `${esc(x.num)}${x.ncan ? ' (cancelled lines)' : ''}`).join(' · ')}</div>`;
}

async function moSave() {
  const v = id => document.getElementById(id).value;
  const body = { note: v('mo-note') };
  if (MO_CUR.stat === 'DRAFT') {
    body.qty = parseFloat(v('mo-qty')) || null;
    if (v('mo-due') !== (MO_CUR.mdue || '')) body.due = v('mo-due') || null;
    else if (v('mo-start') !== (MO_CUR.mstart || '')) body.start = v('mo-start') || null;
  }
  try { MO_CUR = await api(`/mo/${MO_CUR.id}`, 'PATCH', body); renderMo(); moList();
        setMsg('mo-msg', MO_CUR.stat === 'DRAFT' ? 'Saved — components, operations and dates worked out again.' : 'Note saved.', 'ok'); }
  catch (e) { setMsg('mo-msg', esc(e.message), 'err'); }
}

async function moAction(action) {
  try {
    MO_CUR = await api(`/mo/${MO_CUR.id}/action`, 'POST', { action });
    renderMo(); moList();
    setMsg('mo-msg', { release: 'Released — the components can be picked.', plan: 'Planned again.', cancel: 'Cancelled.',
                       close: `Closed — variance ${num(MO_CUR.cost.variance)} ${esc(MO_CUR.cost.cur || '')} put on the stock.` }[action], 'ok');
  } catch (e) { setMsg('mo-msg', esc(e.message), 'err'); }
}

async function moSubOrders() {
  try {
    const r = await api(`/mo/${MO_CUR.id}/sub-orders`, 'POST', {});
    MO_CUR = r; renderMo(); moList();
    setMsg('mo-msg', `Planned: ${r.made.map(esc).join(', ')} — linked to ${esc(r.num)}, due on its start.`, 'ok');
  } catch (e) { setMsg('mo-msg', esc(e.message), 'err'); }
}

async function moPicking() {
  try {
    const r = await api(`/mo/${MO_CUR.id}/picking`, 'POST', {});
    MO_CUR = r; renderMo();
    setMsg('mo-msg', `${esc(r.picking.num)} made for the storeman` +
      (r.missing.length ? `; not in stock: ${r.missing.map(esc).join(', ')}` : '') + '.', 'ok');
    printDoc(`/print/picking/${r.picking.id}`);
  } catch (e) { setMsg('mo-msg', esc(e.message), 'err'); }
}

async function moIssue() {
  try { const r = await api(`/mo/${MO_CUR.id}/issue`, 'POST', {}); MO_CUR = r; renderMo(); moList();
        setMsg('mo-msg', `${esc(r.posted)} posted.`, 'ok'); }
  catch (e) { setMsg('mo-msg', esc(e.message), 'err'); }
}

async function moReportForm(opr) {
  const o = MO_CUR.ops.find(x => x.opr === opr);
  if (!o && !MFG_RES.lab.length) { try { MFG_RES = await api('/mfg/resources'); } catch (e) { /* none */ } }
  const left = Math.max(MO_CUR.mqty - (o ? o.good : MO_CUR.received), 0);
  const f = document.getElementById('mo-rep-form');
  f.dataset.opr = opr ?? '';
  document.getElementById('mo-rep-title').textContent = o ? `Report operation ${o.opr} — ${o.name || ''}` : 'Report the quantity made';
  document.getElementById('mo-r-good').value = left;
  document.getElementById('mo-r-scrap').value = 0;
  document.getElementById('mo-r-mh').value = '';
  document.getElementById('mo-r-mh').placeholder = 'planned';
  // With no routing there is no planned labour: every active labour type can take the hours worked.
  const labRows = o ? o.labour : MFG_RES.lab.filter(b => b.fact !== 0).map(b => ({ lab_code: b.code }));
  document.getElementById('mo-r-lab').innerHTML = labRows.map(l => `<div class="field"><label>${esc(l.lab_code)} hours</label>
      <input class="searchable mo-r-l" data-lab="${esc(l.lab_code)}" type="number" min="0" step="any" placeholder="${o ? 'planned' : 'hours'}" style="max-width:110px;"></div>`).join('');
  document.getElementById('mo-r-note').value = '';
  document.getElementById('mo-r-nums').value = '';
  document.getElementById('mo-r-nums-f').style.display = (!o || o.last) ? '' : 'none';
  f.style.display = '';
  document.getElementById('mo-r-good').focus();
}

async function moReport() {
  const f = document.getElementById('mo-rep-form'), v = id => document.getElementById(id).value;
  const labs = [...document.querySelectorAll('.mo-r-l')];
  const body = { opr: f.dataset.opr ? Number(f.dataset.opr) : null, qgood: parseFloat(v('mo-r-good')) || 0,
                 qscrap: parseFloat(v('mo-r-scrap')) || 0, note: v('mo-r-note').trim() || null, nums: v('mo-r-nums').trim() || null };
  if (v('mo-r-mh') !== '') body.mh = parseFloat(v('mo-r-mh'));
  if (labs.some(i => i.value !== '')) {
    // typed hours for some types: the others at their planned hours are not guessed — blank = 0
    body.labour = labs.map(i => ({ lab: i.dataset.lab, hours: parseFloat(i.value) || 0 }));
  }
  try {
    const r = await api(`/mo/${MO_CUR.id}/report`, 'POST', body);
    MO_CUR = r; renderMo(); moList();
    setMsg('mo-msg', 'Reported' + (r.posted.length ? ` — ${r.posted.map(esc).join(', ')} posted` : '') + '.', 'ok');
  } catch (e) { setMsg('mo-msg', esc(e.message), 'err'); }
}

async function moCancelReport(id) {
  try { MO_CUR = await api(`/mo/${MO_CUR.id}/report/${id}/cancel`, 'POST'); renderMo(); moList(); setMsg('mo-msg', 'Report cancelled.', 'ok'); }
  catch (e) { setMsg('mo-msg', esc(e.message), 'err'); }
}

// From a sales order line (make to order).
async function moFromSoLine(orlId) {
  showScreen('screen-mo');
  await goToMos();
  const m = await moCreate({ so_line: orlId });
  if (m) document.getElementById('mo-detail').scrollIntoView({ behavior: 'smooth' });
}


// ══════════════ Costs & WIP (Manufacturing orders screen, second tab) ══════════════

function switchMoTab(name) {
  ['orders', 'costs'].forEach(n => {
    document.getElementById('mo-tab-btn-' + n).classList.toggle('active', n === name);
    document.getElementById('mo-tab-' + n).classList.toggle('active', n === name);
  });
  if (name === 'costs') moCosts();
  setMsg('mo-msg', '');
}

async function moCosts() {
  const v = id => document.getElementById(id).value;
  if (!v('mo-c-from')) {
    document.getElementById('mo-c-from').value = todayIso().slice(0, 8) + '01';
    document.getElementById('mo-c-to').value = todayIso();
  }
  const q = new URLSearchParams({ dfrom: v('mo-c-from'), dto: v('mo-c-to') });
  if (v('mo-f-loc')) q.set('loc_id', v('mo-f-loc'));
  let d;
  try { d = await api('/mo/costs?' + q); } catch (e) { setMsg('mo-msg', esc(e.message), 'err'); return; }
  const cur = esc(d.cur || ''), m = x => num(x, 2);
  const diff = x => `<span style="color:${x > 0.005 ? '#c62828' : x < -0.005 ? '#2e7d32' : 'inherit'};">${m(x)}</span>`;
  document.getElementById('mo-wip').innerHTML = d.wip.map(r => `<tr style="cursor:pointer;" onclick="switchMoTab('orders'); moOpen(${r.id})">
      <td><b>${esc(r.num)}</b></td><td>${esc(r.msku)} <span class="hint" style="margin:0;">${esc(r.part_name)}</span></td><td>${moStat(r.stat)}</td>
      <td class="num">${qtyFmt(r.received)} / ${qtyFmt(r.mqty)}</td>
      <td class="num">${m(r.actual.materials)}</td><td class="num">${m(r.actual.machine)}</td><td class="num">${m(r.actual.labour)}</td>
      <td class="num">${m(r.received_value)}</td><td class="num"><b>${m(r.wip)}</b></td><td class="num">${m(r.plan.total)}</td></tr>`).join('')
    + `<tr style="font-weight:700;"><td colspan="8">Work in progress (${cur})</td><td class="num">${m(d.wip_total)}</td><td></td></tr>`;
  document.getElementById('mo-closed').innerHTML = d.closed.map(r => `<tr style="cursor:pointer;" onclick="switchMoTab('orders'); moOpen(${r.id})">
      <td><b>${esc(r.num)}</b></td><td>${esc(r.msku)} <span class="hint" style="margin:0;">${esc(r.part_name)}</span></td><td>${utcLocal(r.mclo)}</td>
      <td class="num">${qtyFmt(r.received)} / ${qtyFmt(r.mqty)}</td>
      <td class="num">${m(r.plan_made)}</td><td class="num">${m(r.actual.materials)}</td><td class="num">${m(r.actual.machine)}</td>
      <td class="num">${m(r.actual.labour)}</td><td class="num">${m(r.actual.total)}</td>
      <td class="num">${r.received ? m(r.actual.total / r.received) : '—'}</td><td class="num"><b>${diff(r.variance)}</b></td></tr>`).join('')
    + `<tr style="font-weight:700;"><td colspan="4">Closed ${bomDay(d.dfrom)} – ${bomDay(d.dto)} (${cur})</td><td class="num">${m(d.closed_plan)}</td>
        <td colspan="3"></td><td class="num">${m(d.closed_actual)}</td><td></td><td class="num">${diff(d.variance_total)}</td></tr>`;
}


// ══════════════ Capacity planning ══════════════
// Load (what the orders still have to do) against capacity (the calendar's hours), week by week,
// per cost centre and per labour type. Firm = released / in progress, planned = planned orders.

let CAP = null, CAP_KIND = 'ccn', CAP_SEL = null;

async function goToCapacity() {
  showScreen('screen-cap');
  if (!document.getElementById('cap-p-start').value) document.getElementById('cap-p-start').value = todayIso();
  const sel = document.getElementById('cap-p-loc');
  if (!sel.options.length) {
    try { if (!MO_LOCS.length) MO_LOCS = (await api('/locations')).filter(l => l.fown && ['WH', 'PL'].includes(l.type)); } catch (e) { /* all */ }
    sel.innerHTML = '<option value="">All plants</option>' + MO_LOCS.map(l => `<option value="${l.id}">${esc(l.full)} — ${esc(l.name)}</option>`).join('');
  }
  capLoad();
}

function switchCapKind(kind) {
  CAP_KIND = kind; CAP_SEL = null;
  ['ccn', 'lab'].forEach(n => document.getElementById('cap-kind-' + n).classList.toggle('active', n === kind));
  renderCap();
}

async function capLoad() {
  const v = id => document.getElementById(id).value;
  const q = new URLSearchParams({ start: v('cap-p-start') || todayIso(), weeks: v('cap-p-weeks') });
  if (v('cap-p-loc')) q.set('loc_id', v('cap-p-loc'));
  try { CAP = await api('/mfg/load?' + q); } catch (e) { setMsg('cpl-msg', esc(e.message), 'err'); return; }
  setMsg('cpl-msg', '');
  renderCap();
}

function capColour(load, cap) {
  if (!load) return 'transparent';
  if (!cap) return '#ef9a9a';
  const p = load / cap * 100;
  return p > 100 ? '#ef9a9a' : p >= 85 ? '#ffe082' : '#c5e1a5';
}

const capWeek = iso => { const d = new Date(iso + 'T00:00:00'); return `${d.getDate()}/${d.getMonth() + 1}`; };

function renderCap() {
  if (!CAP) return;
  const rows = CAP[CAP_KIND];
  const h1 = v => v ? qtyFmt(Math.round(v * 10) / 10) : '';
  document.getElementById('cpl-head').innerHTML = `<tr><th style="min-width:150px;">${CAP_KIND === 'ccn' ? 'Cost centre' : 'Labour type'}</th>
      <th class="num" title="Operations that should already be finished — still to do">Late</th>
      ${CAP.weeks.map(w => `<th class="num" title="Week of ${bomDay(w)}">wk ${capWeek(w)}</th>`).join('')}
      <th class="num" title="Load after the last week shown">Later</th></tr>`;
  document.getElementById('cpl-body').innerHTML = rows.map(r => `<tr style="cursor:pointer;${CAP_SEL === r.id ? ' outline:2px solid var(--orange);' : ''}" onclick="capSelect(${r.id})">
      <td><b>${esc(r.code)}</b> <span class="hint" style="margin:0;">${esc(r.name)}</span></td>
      <td class="num" style="${r.late ? 'background:#ef9a9a; font-weight:700;' : ''}">${h1(r.late)}</td>
      ${r.cap.map((c, w) => `<td class="num" style="background:${capColour(r.load[w], c)}; white-space:nowrap;"
          title="${esc(r.code)} week of ${bomDay(CAP.weeks[w])}: load ${h1(r.load[w]) || 0} h (firm ${h1(r.firm[w]) || 0}, planned ${h1(r.planned[w]) || 0}) of ${h1(c) || 0} h available">
          ${r.load[w] ? `<b>${r.pct[w] === 999 ? '∞' : r.pct[w] + '%'}</b><div style="font-size:11px;">${h1(r.load[w])} / ${h1(c) || 0}</div>`
                      : `<span class="hint" style="margin:0;">${h1(c) || '–'}</span>`}</td>`).join('')}
      <td class="num">${h1(r.after)}</td></tr>`).join('')
    || `<tr><td colspan="${CAP.weeks.length + 3}" class="empty-msg">No active ${CAP_KIND === 'ccn' ? 'cost centre' : 'labour type'} — set them up in Cost centres &amp; labour.</td></tr>`;
  const over = rows.filter(r => r.over.length || r.late);
  document.getElementById('cpl-summary').innerHTML = over.length
    ? '<b>To look at:</b> ' + over.map(r => `${esc(r.code)} ${r.late ? `<span class="flag flag-over">${h1(r.late)} h late</span>` : ''}
        ${r.over.length ? `<span class="flag flag-late">over in ${r.over.length} week(s)</span>` : ''}`).join(' · ')
    : 'No overload and nothing late in this window.';
  renderCapDetail();
  renderCapViews();
}

function capSelect(id) { CAP_SEL = CAP_SEL === id ? null : id; renderCap(); }

function renderCapDetail() {
  const box = document.getElementById('cpl-detail');
  const r = CAP && CAP[CAP_KIND].find(x => x.id === CAP_SEL);
  if (!r || (typeof CAP_VIEW !== 'undefined' && CAP_VIEW !== 'grid')) { box.style.display = 'none'; return; }
  box.style.display = '';
  document.getElementById('cpl-d-title').innerHTML = `${esc(r.code)} — ${esc(r.name)}`;
  document.getElementById('cpl-chart').innerHTML = planChart(CAP.weeks.map(capWeek), [
      { name: 'Firm (released / in progress)', kind: 'bar', color: '#1f6fb2', values: r.firm, stack: 'l' },
      { name: 'Planned', kind: 'bar', color: '#9fc5e8', values: r.planned, stack: 'l' }], { cap: r.cap, height: 220, title: r.code });
  const edit = can('MFG', 2), h1 = v => v ? qtyFmt(Math.round(v * 10) / 10) : '';
  document.getElementById('cpl-d-orders').innerHTML = r.orders.map(o => `<tr>
      <td><span class="link" onclick="goToMos(${o.id})"><b>${esc(o.num)}</b></span>${o.so_num ? `<div class="hint" style="margin:0;">${esc(o.so_num)}</div>` : ''}</td>
      <td>${esc(o.msku)} × ${qtyFmt(o.mqty)}</td><td>${o.opr} ${esc(o.op_name || '')}</td><td>${moStat(o.stat)}</td>
      <td>${bomDay(o.dstart)} → ${bomDay(o.dend)}</td>
      <td class="num" style="${o.late ? 'background:#ef9a9a; font-weight:700;' : ''}">${h1(o.late)}</td>
      ${o.hours.map(h => `<td class="num">${h1(h)}</td>`).join('')}<td class="num">${h1(o.after)}</td>
      <td class="nowrap">${edit ? `<input type="date" class="cell-input" id="cap-due-${o.id}-${o.opr}" value="${esc(o.mdue || '')}" style="width:140px;">
        <button class="act-btn small" onclick="capMove(${o.id}, ${o.opr})">Move</button>` : bomDay(o.mdue)}</td></tr>`).join('')
    || `<tr><td colspan="${CAP.weeks.length + 8}" class="empty-msg">No order loads it.</td></tr>`;
  document.getElementById('cpl-d-head').innerHTML = `<tr><th>Order</th><th>Part</th><th>Operation</th><th>Status</th><th>Planned</th>
      <th class="num">Late</th>${CAP.weeks.map(w => `<th class="num">${capWeek(w)}</th>`).join('')}<th class="num">Later</th>
      <th>Due — move to</th></tr>`;
}

async function capMove(id, opr) {
  const due = document.getElementById(`cap-due-${id}-${opr}`).value;
  if (!due) return;
  try {
    const m = await api(`/mo/${id}`, 'PATCH', { due });
    setMsg('cpl-msg', `${esc(m.num)} now due ${bomDay(m.mdue)}, starts ${bomDay(m.mstart)}.`, 'ok');
    await capLoad();
  } catch (e) { setMsg('cpl-msg', esc(e.message), 'err'); }
}


// ══════════════ MRP ══════════════
// A run worked out on the fly: planned orders (make / buy) level by level, with the exceptions.
// Ticked proposals become planned MOs and draft POs.

let MRP = null, MRP_SEL = new Set(), MRP_PART = null;
const MRP_MSG = { LATE: ['late', 'flag-over'], EXPEDITE: ['expedite', 'flag-late'], NOBOM: ['no BOM', 'flag-over'],
                  NOSUP: ['no supplier', 'flag-over'], RULE: ['restocking rule', 'flag-short'], EXCESS: ['not needed', 'flag-short'] };

async function goToMrp() {
  showScreen('screen-mrp');
  const sel = document.getElementById('mrp-loc');
  if (!sel.options.length) {
    try { if (!MO_LOCS.length) MO_LOCS = (await api('/locations')).filter(l => l.fown && ['WH', 'PL'].includes(l.type)); } catch (e) { /* none */ }
    sel.innerHTML = '<option value="">All my plants / warehouses</option>' + MO_LOCS.map(l => `<option value="${l.id}">${esc(l.full)} — ${esc(l.name)}</option>`).join('');
    if (homeLocId() && MO_LOCS.some(l => l.id === homeLocId())) sel.value = homeLocId();
  }
}

async function mrpRun() {
  const v = id => document.getElementById(id).value;
  const q = new URLSearchParams({ weeks: v('mrp-weeks'), lot: v('mrp-lot'), include_rules: document.getElementById('mrp-rules').checked });
  if (v('mrp-loc')) q.set('loc_id', v('mrp-loc'));
  setMsg('mrp-msg', 'Working it out…');
  try { MRP = await api('/mrp?' + q); } catch (e) { setMsg('mrp-msg', esc(e.message), 'err'); return; }
  MRP_SEL = new Set(); MRP_PART = null;
  setMsg('mrp-msg', `${MRP.planned.length} planned order(s), ${MRP.messages.length} message(s) — up to ${bomDay(MRP.end)}.`, 'ok');
  renderMrp();
}

function renderMrp() {
  if (!MRP) return;
  document.getElementById('mrp-result').style.display = '';
  const f = document.getElementById('mrp-filter').value;
  const rows = MRP.planned.filter(p => !f || (f === 'LATE' ? p.late : p.action === f));
  const edit = can('MFG', 2);
  document.getElementById('mrp-planned').innerHTML = rows.map(p => `<tr style="cursor:pointer;${MRP_PART === p.sku + '|' + p.loc_id ? ' outline:2px solid var(--orange);' : ''}"
        onclick="mrpPart('${esc(p.sku)}|${p.loc_id}')">
      <td onclick="event.stopPropagation()"><input type="checkbox" ${MRP_SEL.has(p.key) ? 'checked' : ''} ${edit ? '' : 'disabled'}
          onchange="this.checked ? MRP_SEL.add('${esc(p.key)}') : MRP_SEL.delete('${esc(p.key)}')"></td>
      <td><span class="flag ${p.action === 'MAKE' ? 'flag-cheap' : 'flag-price'}">${p.action === 'MAKE' ? 'make' : 'buy'}</span></td>
      <td><b>${esc(p.sku)}</b> <span class="hint" style="margin:0;">${esc(p.name)}</span></td>
      <td class="num">${p.llc}</td><td>${esc(p.loc_full)}</td>
      <td onclick="event.stopPropagation()"><input type="number" min="0" step="any" class="cell-input edit num" style="width:80px;" value="${p.qty}"
          onchange="mrpQty('${esc(p.key)}', this.value)" ${edit ? '' : 'disabled'}>
        ${p.qty !== p.need ? `<div class="hint" style="margin:0;" title="Rounded up to the supplier's minimum / multiple">net ${qtyFmt(p.need)}</div>` : ''}</td>
      <td>${bomDay(p.start)} ${p.late ? '<span class="flag flag-over">late</span>' : ''}<div class="hint" style="margin:0;">${esc(p.how)}</div></td>
      <td><b>${bomDay(p.due)}</b></td>
      <td>${p.action === 'BUY' ? (p.supplier ? esc(p.supplier) + ' <span class="hint" style="margin:0;">' + esc(p.supplier_name || '') + '</span>' : '<span class="flag flag-over">no supplier</span>')
            : (p.bom_ok ? '' : '<span class="flag flag-over">no BOM</span>')}</td>
      <td title="${esc(p.pegging.map(g => `${g.ref}: ${g.qty} on ${g.date}`).join('\n'))}">${p.pegging.slice(0, 2).map(g => esc(g.ref)).join(', ')}${p.pegging.length > 2 ? ` +${p.pegging.length - 2}` : ''}</td></tr>`).join('')
    || '<tr><td colspan="10" class="empty-msg">Nothing to plan — the requirements are covered.</td></tr>';
  document.getElementById('mrp-messages').innerHTML = MRP.messages.map(m => `<tr>
      <td><span class="flag ${(MRP_MSG[m.type] || [m.type, ''])[1]}">${(MRP_MSG[m.type] || [m.type])[0]}</span></td>
      <td><span class="link" onclick="mrpPart('${esc(m.sku)}|${m.loc_id}')">${esc(m.sku)}</span></td><td>${esc(m.text)}</td></tr>`).join('')
    || '<tr><td colspan="3" class="empty-msg">No message.</td></tr>';
  renderMrpPart();
}

function mrpQty(key, v) {
  const p = MRP.planned.find(x => x.key === key);
  const q = parseFloat(v);
  if (p && q > 0) { p.qty = q; MRP_SEL.add(key); }
}

function mrpAll(on) {
  const f = document.getElementById('mrp-filter').value;
  MRP_SEL = on ? new Set(MRP.planned.filter(p => !f || (f === 'LATE' ? p.late : p.action === f)).map(p => p.key)) : new Set();
  renderMrp();
}

function mrpPart(key) { MRP_PART = MRP_PART === key ? null : key; renderMrp(); if (MRP_PART) document.getElementById('mrp-part').scrollIntoView({ behavior: 'smooth', block: 'nearest' }); }

function renderMrpPart() {
  const box = document.getElementById('mrp-part');
  const t = MRP && MRP_PART && MRP.parts[MRP_PART];
  if (!t) { box.style.display = 'none'; return; }
  box.style.display = '';
  const n = x => x ? qtyFmt(x) : '';
  document.getElementById('mrp-part-title').innerHTML = `${esc(t.sku)} — ${esc(t.name)} at ${esc(t.loc_full)} &nbsp;
    <span class="hint" style="margin:0;">level ${t.llc} · on hand ${qtyFmt(t.onhand)} ${esc(t.uni || '')} · ${t.make ? 'made' : 'bought' + (t.supplier ? ' from ' + esc(t.supplier) : '')}
    ${t.ruled ? ' · <b>restocking rule here: left to Stock reordering</b>' : ''}</span>`;
  const head = t.weeks.map((w, i) => `<th class="num">${i === t.weeks.length - 1 ? 'later' : capWeek(w)}</th>`).join('');
  const row = (label, arr, neg) => `<tr><td><b>${label}</b></td>${arr.map(x => `<td class="num"${neg && x < 0 ? ' style="background:#ef9a9a; font-weight:700;"' : ''}>${neg ? qtyFmt(x) : n(x)}</td>`).join('')}</tr>`;
  document.getElementById('mrp-part-grid').innerHTML = `<thead><tr><th>Week of</th>${head}</tr></thead><tbody>
    ${row('Requirements', t.gross)}${row('Scheduled receipts', t.receipts)}${row('Planned orders', t.planned)}${row('Projected', t.projected, true)}</tbody>`;
  const list = (arr) => arr.map(x => `<tr><td>${esc(x.type)}</td><td>${esc(x.ref)}</td><td>${bomDay(x.date)}</td><td class="num">${qtyFmt(x.qty)}</td></tr>`).join('')
    || '<tr><td colspan="4" class="empty-msg">None.</td></tr>';
  document.getElementById('mrp-part-req').innerHTML = list(t.requirements);
  document.getElementById('mrp-part-rec').innerHTML = list(t.scheduled);
}

async function mrpFirm() {
  const pick = MRP ? MRP.planned.filter(p => MRP_SEL.has(p.key)) : [];
  if (!pick.length) { setMsg('mrp-msg', 'Tick the planned orders to firm first.', 'err'); return; }
  const make = pick.filter(p => p.action === 'MAKE'), buy = pick.filter(p => p.action === 'BUY');
  const bad = [...make.filter(p => !p.bom_ok).map(p => `${p.sku}: no bill of materials`),
               ...buy.filter(p => !p.supplier).map(p => `${p.sku}: no supplier`)];
  if (bad.length) { setMsg('mrp-msg', 'Cannot firm: ' + bad.map(esc).join(' · '), 'err'); return; }
  let html = '';
  try {
    if (make.length) {
      const r = await api('/mo/from-reorder', 'POST', { lines: make.map(p => ({ sku: p.sku, loc_id: p.loc_id, qty: p.qty, due: p.due })) });
      html += madeMosHtml(r);
    }
    if (buy.length) {
      const r = await api('/purchase-orders/from-reorder', 'POST', { lines: buy.map(p => ({ sku: p.sku, loc_id: p.loc_id, qty: p.qty, supplier: p.supplier, dneed: p.due })) });
      html += `<div style="margin-top:6px;"><b>Draft PO${r.docs.length > 1 ? 's' : ''}:</b> ` + r.docs.map(d =>
        `<button class="act-btn" style="margin:4px 6px 0 0;" onclick="openPO(${d.id})">${esc(d.num)} — ${esc(d.supplier_name || d.supplier)}</button>`).join('') + '</div>';
    }
  } catch (e) { setMsg('mrp-msg', esc(e.message), 'err'); return; }
  await mrpRun();
  setMsg('mrp-msg', '<b>Firmed.</b> The run was worked out again with them.' + html, 'ok');
}


// ── Capacity planning: charts (small multiples) and the planning board (drag an order to move it) ──
let CAP_VIEW = 'grid';

function switchCapView(v) {
  CAP_VIEW = v;
  ['grid', 'charts', 'board'].forEach(n => {
    document.getElementById('cap-view-' + n).classList.toggle('active', n === v);
    document.getElementById('cpl-' + n).style.display = n === v ? '' : 'none';
  });
  document.getElementById('cpl-detail').style.display = v === 'grid' && CAP_SEL ? '' : 'none';
  renderCapViews();
}

function renderCapViews() {
  if (!CAP) return;
  if (CAP_VIEW === 'charts') renderCapCharts();
  if (CAP_VIEW === 'board') renderCapBoard();
}

function renderCapCharts() {
  const labels = CAP.weeks.map(capWeek);
  const rows = CAP[CAP_KIND];
  document.getElementById('cpl-charts').innerHTML = `<div style="display:grid; grid-template-columns:repeat(auto-fill, minmax(460px, 1fr)); gap:14px;">` +
    rows.map(r => `<div><h4 style="margin:0 0 4px;">${esc(r.code)} <span class="hint" style="margin:0;">${esc(r.name)}</span>
        ${r.late ? `<span class="flag flag-over">${qtyFmt(r.late)} h late</span>` : ''}
        ${r.over.length ? `<span class="flag flag-late">over in ${r.over.length} week(s)</span>` : ''}</h4>
      ${planChart(labels, [{ name: 'Firm (released / in progress)', kind: 'bar', color: '#1f6fb2', values: r.firm, stack: 'l' },
                            { name: 'Planned', kind: 'bar', color: '#9fc5e8', values: r.planned, stack: 'l' }],
                  { cap: r.cap, height: 170, width: Math.max(460, labels.length * 34), title: r.code })}</div>`).join('') + '</div>'
    + '<div class="hint">One chart per resource, same weeks: stacked bars = the load, black steps = the hours available. Planning board: move the orders.</div>';
}

function renderCapBoard() {
  const box = document.getElementById('cpl-board');
  const rows = CAP[CAP_KIND];
  const d0 = new Date(CAP.start + 'T00:00:00'), nd = CAP.weeks.length * 7, DW = nd > 120 ? 14 : 24;
  const today = new Date(CAP.today + 'T00:00:00');
  const dayIdx = iso => Math.round((new Date(iso + 'T00:00:00') - d0) / 86400000);
  const edit = can('MFG', 2), W = nd * DW;
  let head = '';
  for (let i = 0; i < nd; i++) {
    const d = new Date(d0.getTime() + i * 86400000), we = d.getDay() === 0 || d.getDay() === 6;
    head += `<div style="position:absolute; left:${i * DW}px; width:${DW}px; top:18px; font-size:10px; text-align:center; color:#52514e;${we ? ' background:#ece8e2;' : ''}">${d.getDate()}</div>`;
    if (d.getDay() === 1) head += `<div style="position:absolute; left:${i * DW + 2}px; top:2px; font-size:11px; font-weight:700;">wk ${capWeek(d.toISOString().slice(0, 10))}</div>`;
  }
  const todayX = dayIdx(CAP.today) * DW;
  let body = '';
  rows.forEach(r => {
    const lanes = [];
    const bars = r.orders.map(o => {
      let s = dayIdx(o.dstart || CAP.today), e = dayIdx(o.dend || o.dstart || CAP.today);
      const late = o.late > 0;
      if (late) { s = Math.max(s, dayIdx(CAP.today) - 1); e = Math.max(e, s); }
      let lane = lanes.findIndex(end => end < s);
      if (lane < 0) { lanes.push(e); lane = lanes.length - 1; } else lanes[lane] = e;
      return { o, s, e, lane, late };
    });
    const h = Math.max(1, lanes.length) * 24 + 16;
    const strip = r.cap.map((c, w) => `<div title="week of ${bomDay(CAP.weeks[w])}: ${qtyFmt(r.load[w])} h of ${qtyFmt(c)} h"
        style="position:absolute; left:${w * 7 * DW}px; width:${7 * DW - 1}px; bottom:0; height:10px; background:${capColour(r.load[w], c) === 'transparent' ? '#e6e3dd' : capColour(r.load[w], c)};
        font-size:8px; line-height:10px; text-align:center;">${r.load[w] ? (r.pct[w] === 999 ? '∞' : r.pct[w] + '%') : ''}</div>`).join('');
    body += `<div style="display:flex; border-top:1px solid #d9d6d0;">
      <div style="width:150px; min-width:150px; padding:4px 6px; position:sticky; left:0; background:#f6f2ec; z-index:2;">
        <b>${esc(r.code)}</b><div class="hint" style="margin:0;">${esc(r.name)}</div></div>
      <div style="position:relative; width:${W}px; height:${h}px;">
        ${bars.map(b => {
          const left = Math.max(0, b.s) * DW, width = Math.max(DW - 2, (Math.min(b.e, nd - 1) - Math.max(b.s, 0) + 1) * DW - 2);
          if (b.s >= nd) return '';
          const bg = b.o.stat === 'DRAFT' ? '#9fc5e8' : '#1f6fb2', fg = b.o.stat === 'DRAFT' ? '#0b0b0b' : '#fff';
          const hrs = b.o.hours.reduce((a, x) => a + x, 0) + b.o.late;
          return `<div class="cb-bar" data-id="${b.o.id}" data-due="${esc(b.o.mdue || '')}" data-move="${edit ? 1 : 0}"
              title="${esc(b.o.num)} op ${b.o.opr} ${esc(b.o.op_name || '')} — ${esc(b.o.msku)} × ${qtyFmt(b.o.mqty)}\n${bomDay(b.o.dstart)} → ${bomDay(b.o.dend)}, ${qtyFmt(Math.round(hrs * 10) / 10)} h left · due ${bomDay(b.o.mdue)}${b.late ? '\nLATE' : ''}${edit ? '\nDrag to move the order, click to open it' : ''}"
              style="position:absolute; left:${left}px; top:${b.lane * 24 + 2}px; width:${width}px; height:20px; border-radius:4px; background:${bg}; color:${fg};
                     font-size:11px; line-height:20px; padding:0 4px; overflow:hidden; white-space:nowrap; box-sizing:border-box; cursor:${edit ? 'grab' : 'pointer'};
                     ${b.late ? 'outline:2px solid #c62828;' : ''}">${esc(String(b.o.num).split('-').pop())}·${b.o.opr}</div>`;
        }).join('')}
        ${strip}
      </div></div>`;
  });
  box.innerHTML = `<div style="overflow-x:auto; background:#fcfcfb; border-radius:6px;" id="cb-scroll">
      <div style="display:flex;"><div style="width:150px; min-width:150px; position:sticky; left:0; background:#f6f2ec; z-index:2;"></div>
        <div style="position:relative; width:${W}px; height:34px;">${head}</div></div>
      <div style="position:relative;">${body}
        ${todayX >= 0 && todayX <= W ? `<div style="position:absolute; top:0; bottom:0; left:${150 + todayX}px; border-left:2px dashed #c62828; pointer-events:none;" title="today"></div>` : ''}</div>
    </div>
    <div class="hint" style="margin:6px 0 0;"><span style="color:#1f6fb2;">■</span> released / in progress &nbsp; <span style="color:#9fc5e8;">■</span> planned &nbsp;
      <span style="outline:2px solid #c62828;">&nbsp;late&nbsp;</span> &nbsp; under each line: the load of the week against its hours (green / yellow / red).
      ${edit ? '<b>Drag a bar</b> left or right to move its order: the new due date reschedules every operation of the order (a released order keeps its components and cost). Click a bar to open the order.' : ''}</div>
    <div id="cb-tip" style="position:fixed; display:none; background:#0b0b0b; color:#fff; padding:3px 8px; border-radius:4px; font-size:12px; pointer-events:none; z-index:50;"></div>`;
  box.querySelectorAll('.cb-bar').forEach(el => el.addEventListener('mousedown', ev => capDragStart(ev, el, DW)));
}

function capDragStart(ev, el, DW) {
  ev.preventDefault();
  const x0 = ev.clientX, left0 = parseFloat(el.style.left), tip = document.getElementById('cb-tip');
  const movable = el.dataset.move === '1' && el.dataset.due;
  let days = 0, moved = false;
  const onMove = e => {
    if (!movable) return;
    const dx = e.clientX - x0;
    if (Math.abs(dx) > 3) moved = true;
    days = Math.round(dx / DW);
    el.style.left = (left0 + days * DW) + 'px';
    el.style.opacity = '0.75';
    const nd = new Date(new Date(el.dataset.due + 'T00:00:00').getTime() + days * 86400000);
    tip.style.display = ''; tip.style.left = (e.clientX + 12) + 'px'; tip.style.top = (e.clientY + 12) + 'px';
    tip.textContent = `${days > 0 ? '+' : ''}${days} day(s) → due ${bomDay(nd.toISOString().slice(0, 10))}`;
  };
  const onUp = async () => {
    document.removeEventListener('mousemove', onMove);
    document.removeEventListener('mouseup', onUp);
    tip.style.display = 'none';
    if (!moved) { goToMos(Number(el.dataset.id)); return; }
    if (!days) { el.style.left = left0 + 'px'; el.style.opacity = ''; return; }
    const due = new Date(new Date(el.dataset.due + 'T00:00:00').getTime() + days * 86400000);
    const iso = `${due.getFullYear()}-${String(due.getMonth() + 1).padStart(2, '0')}-${String(due.getDate()).padStart(2, '0')}`;
    try {
      const m = await api(`/mo/${el.dataset.id}`, 'PATCH', { due: iso });
      setMsg('cpl-msg', `${esc(m.num)} moved: due ${bomDay(m.mdue)}, starts ${bomDay(m.mstart)}.`, 'ok');
      await capLoad();
    } catch (e) { setMsg('cpl-msg', esc(e.message), 'err'); el.style.left = left0 + 'px'; el.style.opacity = ''; }
  };
  document.addEventListener('mousemove', onMove);
  document.addEventListener('mouseup', onUp);
}


// 5.3: components to / from the subcontractor (a transfer to our stock at their place)
async function moSubSend(opr, back = false) {
  try {
    const r = await api(`/mo/${MO_CUR.id}/subcontract/send`, 'POST', { opr, back });
    MO_CUR = r; renderMo();
    setMsg('mo-msg', back ? `${esc(r.posted)}: what was left at the subcontractor is back in the plant.`
      : `${esc(r.posted)}: components sent to the subcontractor — still ours; issued from there when the operation is reported.`, 'ok');
  } catch (e) { setMsg('mo-msg', esc(e.message), 'err'); }
}

async function moSubPo(opr) {
  try {
    const r = await api(`/mo/${MO_CUR.id}/subcontract`, 'POST', { opr });
    MO_CUR = r; renderMo();
    setMsg('mo-msg', `Draft ${esc(r.po.num)} made for the subcontractor — send it from Purchase orders. Report the operation when the parts come back.`, 'ok');
  } catch (e) { setMsg('mo-msg', esc(e.message), 'err'); }
}
