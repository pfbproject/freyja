// Freyja — part options (partopts.py, 1.1).
// Parts > Options: the options of a made part and the parts behind each choice.
// Sales: a model with options shows one list per option on the line being typed.

let OPT = null;          // the part's options as the server gave them
let OPT_GRID = [];       // what is being edited
let OPT_DIRTY = false;
let OPT_WEB = new Set();   // options whose website details are open

async function loadOptions(sku) {
  const box = document.getElementById('opt-box');
  OPT = null; OPT_GRID = []; OPT_DIRTY = false;
  document.getElementById('opt-try').innerHTML = '';
  document.getElementById('opt-builds').innerHTML = '';
  setMsg('opt-msg', '');
  if (!sku) { box.innerHTML = '<p class="empty-msg">Look up a part first.</p>'; return; }
  try { OPT = await api(`/parts/${enc(sku)}/options`); } catch (e) { setMsg('opt-msg', esc(e.message), 'err'); return; }
  optTake();
}

function optTake() {
  OPT_GRID = JSON.parse(JSON.stringify(OPT.options));
  OPT_DIRTY = false;
  if (OPT_WEB.sku !== OPT.sku) { OPT_WEB = new Set(); OPT_WEB.sku = OPT.sku; }
  renderOptions(); renderOptTry(); renderOptBuilds();
}

const optMade = () => OPT && ['M', 'BM', 'K'].includes(OPT.ptyp);

function renderOptions() {
  const box = document.getElementById('opt-box');
  if (OPT.model) {
    box.innerHTML = `<p>Build of <a onclick='selectPart(${JSON.stringify(OPT.model)})'><b>${esc(OPT.model)}</b></a>:
      ${OPT.choices.map(c => `${esc(c.on)} <b>${esc(c.vn)}</b>`).join(' · ')}</p>
      <div class="hint">The options are set on the model. This build keeps the bill of materials it was made with.</div>`;
    return;
  }
  if (!optMade()) {
    box.innerHTML = `<p class="empty-msg">Options change what a part is made of: set the type of ${esc(OPT.sku)} to
      <b>Made</b> in Parts info first.</p>`;
    return;
  }
  const ed = can('PAR', 2), dis = ed ? '' : 'disabled';
  box.innerHTML = optWebHtml(ed, dis) + (OPT.bom_rev ? '' : `<div class="hint" style="margin-top:0;">No released bill of materials on ${esc(OPT.sku)} yet:
      put there the parts every build has, and here only what changes.</div>`)
    + OPT_GRID.map((o, i) => `<div class="opt-card">
      <div class="opt-head">
        <input class="small-input" style="width:110px;" value="${esc(o.code)}" placeholder="SIZE" maxlength="12" aria-label="Option code" ${dis}
               title="The first option goes into the part number unless you untick it"
               onchange="optSet(${i}, 'code', this.value.trim().toUpperCase())">
        <input class="small-input" style="width:190px;" value="${esc(o.name || '')}" placeholder="Size" aria-label="Option name" ${dis}
               onchange="optSet(${i}, 'name', this.value)">
        <label title="Unticked: the customer can leave it out"><input type="checkbox" ${o.required ? 'checked' : ''} ${dis}
               onchange="optSet(${i}, 'required', this.checked)"> must be chosen</label>
        <label title="Its choice goes into the part number of the build: ${esc(OPT.sku)}-M001. One option at most, usually the size."><input type="checkbox" ${o.in_sku ? 'checked' : ''} ${dis}
               onchange="optInSku(${i}, this.checked)"> in the part number</label>
        <label title="Its choice is shown in the name of the build. Everything else goes into its description."><input type="checkbox" ${o.in_name || o.in_sku ? 'checked' : ''} ${o.in_sku ? 'disabled' : dis}
               onchange="optSet(${i}, 'in_name', this.checked)"> in the name</label>
        <label title="Ticked: a finished one in stock can become the one a customer wants by changing these parts (wheels, saddle). Leave it unticked for size or colour."><input type="checkbox" ${o.swap ? 'checked' : ''} ${dis}
               onchange="optSet(${i}, 'swap', this.checked); renderOptions()"> can be changed on a finished one</label>
        ${o.swap ? `<label>in <input class="small-input" type="number" min="0" max="600" step="5" style="width:64px; text-align:right;" value="${o.minutes ?? ''}" placeholder="0" aria-label="Minutes to change it" ${dis}
               onchange="optSet(${i}, 'minutes', this.value === '' ? null : Math.round(this.value))"> min</label>` : ''}
        <input class="small-input" style="width:170px;" value="${esc(o.group || '')}" placeholder="group: Frame, Wheels…" title="The heading it is shown under on the website" ${dis}
               onchange="optSet(${i}, 'group', this.value)">
        <button class="act-btn small" onclick="optWebToggle(${i})">${OPT_WEB.has(i) ? 'Hide' : 'Show'} website details and rules</button>
        ${ed ? `<span class="opt-right">
          <button class="act-btn small" ${i ? '' : 'disabled'} title="Earlier in the list" onclick="optMove(${i}, -1)">↑</button>
          <button class="act-btn small" ${i < OPT_GRID.length - 1 ? '' : 'disabled'} title="Later in the list" onclick="optMove(${i}, 1)">↓</button>
          <button class="act-btn small" onclick="if (armed(this)) optDrop(${i})">Remove option</button></span>` : ''}
      </div>
      <table class="stock-table" data-plain>
        <thead><tr><th style="width:9%;" title="Short code of the choice">Code</th><th style="width:15%;">Choice</th>
          <th class="num" style="width:9%;" title="Added to the model's price">+ ${esc(OPT.cur)}</th>
          <th style="width:6%;" title="Proposed first">Default</th><th style="width:6%;" title="Unticked: no longer offered">Offered</th>
          <th>Parts it changes</th><th style="width:5%;"></th></tr></thead>
        <tbody>${o.values.map((v, j) => `<tr>
          <td><input class="small-input opt-w" value="${esc(v.code)}" maxlength="12" aria-label="Choice code" ${dis}
                     onchange="optVal(${i}, ${j}, 'code', this.value.trim().toUpperCase())"></td>
          <td><input class="small-input opt-w" value="${esc(v.name || '')}" aria-label="Choice name" ${dis} onchange="optVal(${i}, ${j}, 'name', this.value)"></td>
          <td><input class="small-input opt-w" type="number" step="0.01" style="text-align:right;" value="${v.price || ''}" placeholder="0" aria-label="Price added" ${dis}
                     onchange="optVal(${i}, ${j}, 'price', parseFloat(this.value) || 0)"></td>
          <td style="text-align:center;"><input type="checkbox" ${v.default ? 'checked' : ''} ${dis} aria-label="Default" onchange="optDefault(${i}, ${j}, this.checked)"></td>
          <td style="text-align:center;"><input type="checkbox" ${v.active ? 'checked' : ''} ${dis} aria-label="Offered" onchange="optVal(${i}, ${j}, 'active', this.checked)"></td>
          <td>${v.lines.map((l, k) => optLine(i, j, k, l, dis)).join('')}
            ${ed ? `<button class="act-btn small" onclick="optAddLine(${i}, ${j})">+ Part</button>` : ''}</td>
          <td>${ed ? `<button class="act-btn small" title="Remove this choice" onclick="if (armed(this)) optDropVal(${i}, ${j})">✕</button>` : ''}</td></tr>${OPT_WEB.has(i) ? optWebRow(i, j, v, dis) : ''}`).join('')
          || '<tr><td colspan="7" class="empty-msg">No choice yet.</td></tr>'}</tbody></table>
      ${ed ? `<button class="act-btn small" style="margin-top:6px;" onclick="optAddVal(${i})">+ Choice</button>` : ''}
    </div>`).join('')
    + (OPT_GRID.length ? '' : '<p class="empty-msg">No option yet: add Size, Colour, Wheels…</p>')
    + (ed ? `<div class="field-row" style="align-items:flex-end; gap:8px; flex-wrap:wrap;">
        <button class="act-btn" onclick="optAdd()">+ Option</button>
        <button class="act-btn primary" onclick="saveOptions()">Save the options</button>
        ${OPT.options.length || OPT_GRID.length ? '' : `<input id="opt-src" data-part="made" autocomplete="off" class="small-input" placeholder="another model" style="width:160px;">
          <button class="act-btn" onclick="copyOptions()">Copy its options</button>`}</div>` : '');
}

function optLine(i, j, k, l, dis) {
  const set = f => `optLineSet(${i}, ${j}, ${k}, '${f}', this.value)`;
  const comps = OPT.bom.map(b => b.sku);
  if (l.old && !comps.includes(l.old)) comps.push(l.old);
  const withs = OPT_GRID.flatMap((o, n) => n === i ? [] : o.values.map(v => [`${o.code}=${v.code}`, `${o.name || o.code} ${v.name || v.code}`]));
  if (l.wth && !withs.some(w => w[0] === l.wth)) withs.push([l.wth, l.wth]);
  return `<div class="opt-line">
    <select class="small-input" aria-label="Change" ${dis} onchange="${set('act')}">
      <option value="A" ${l.act === 'A' ? 'selected' : ''}>add</option>
      <option value="R" ${l.act === 'R' ? 'selected' : ''}>use</option>
      <option value="X" ${l.act === 'X' ? 'selected' : ''}>leave out</option></select>
    ${l.act !== 'X' ? `<input class="small-input" data-part autocomplete="off" style="width:140px;" placeholder="part number" title="${esc(l.name || '')}"
        value="${esc(l.sku || '')}" ${dis} onchange="${set('sku')}">` : ''}
    ${l.act !== 'A' ? `${l.act === 'R' ? 'instead of' : ''}<select class="small-input" style="max-width:170px;" aria-label="Component of the model" ${dis} onchange="${set('old')}">
        <option value="">component…</option>${comps.map(c => `<option ${c === l.old ? 'selected' : ''}>${esc(c)}</option>`).join('')}</select>` : ''}
    ${l.act !== 'X' ? `× <input class="small-input" type="number" min="0" step="any" style="width:70px;" value="${l.qty ?? ''}" placeholder="${l.act === 'R' ? 'same' : '1'}"
        aria-label="Quantity" ${dis} onchange="${set('qty')}">` : ''}
    ${withs.length ? `<select class="small-input" style="max-width:150px;" title="Only when this other choice is made too" ${dis} onchange="${set('wth')}">
        <option value="">always</option>${withs.map(w => `<option value="${esc(w[0])}" ${w[0] === l.wth ? 'selected' : ''}>with ${esc(w[1])}</option>`).join('')}</select>` : ''}
    ${dis ? '' : `<button class="act-btn small" title="Remove this part" onclick="optDropLine(${i}, ${j}, ${k})">✕</button>`}</div>`;
}

// ─── What the website shows, and what does not go together ───

// The picture of a configuration (partopts.picture): its layers stacked, back to front.
const bikePic = (layers, width) => layers && layers.length ? `<div class="bike-pic" style="width:${width}px;">${layers.map(q =>
  `<img alt="" src="${optPicUrl(q.f)}" style="transform:translate(${q.x}%,${q.y}%);">`).join('')}</div>` : '';
const optPicUrl = f => `/api/website/pictures/${f}?token=${enc(TOKEN || '')}`;
const optOthers = i => OPT_GRID.flatMap((o, n) => n === i ? [] : o.values.map(v => [`${o.code}=${v.code}`, `${o.name || o.code} ${v.name || v.code}`]));

function optWebHtml(ed, dis) {
  const w = OPT.web;
  return `<div class="opt-card"><div class="opt-head" style="margin-bottom:0;">
      <label><input type="checkbox" id="opt-web-on" ${w.on ? 'checked' : ''} ${dis} onchange="saveOptWeb()"> <b>Sold on the website</b></label>
      <label>Ready in <input id="opt-web-weeks" type="number" min="0" max="104" class="small-input" style="width:70px;" value="${w.weeks ?? ''}" ${dis} onchange="saveOptWeb()"> weeks</label>
      ${w.picture ? `<img class="opt-pic" src="${optPicUrl(w.picture)}" alt="Main picture">` : ''}
      ${ed ? `<label class="act-btn small" title="One photo of the whole product. Leave it out if every choice has its own see-through picture.">${w.picture ? 'Replace' : 'Add'} main picture
        <input type="file" accept="image/png,image/webp,image/jpeg" hidden onchange="optMainPic(this)"></label>
        ${w.picture ? '<button class="act-btn small" onclick="saveOptWeb(null)">Remove it</button>' : ''}` : ''}
      <span class="hint" style="margin:0;">Its components are never shown. Publish in Sales &gt; Website.</span></div></div>`;
}

function optWebRow(i, j, v, dis) {
  const others = optOthers(i), name = k => (others.find(x => x[0] === k) || [k, k])[1];
  const pick = (cls, first, on) => `<select class="small-input ${cls}" ${dis} onchange="${on}"><option value="">${first}</option>${others.map(x => `<option value="${esc(x[0])}">${esc(x[1])}</option>`).join('')}</select>`;
  return `<tr class="opt-web"><td colspan="7"><div class="opt-line">
      <label>Note <input class="small-input" style="width:160px;" maxlength="80" value="${esc(v.note || '')}" placeholder="170 to 180 cm" ${dis} onchange="optVal(${i}, ${j}, 'note', this.value)"></label>
      <label>Extra weeks <input type="number" min="0" max="104" class="small-input" style="width:64px;" value="${v.weeks ?? ''}" ${dis} onchange="optVal(${i}, ${j}, 'weeks', this.value === '' ? null : parseInt(this.value, 10))"></label>
      <label><input type="checkbox" ${v.swatch ? 'checked' : ''} ${dis} onchange="optVal(${i}, ${j}, 'swatch', this.checked ? '#888888' : null); renderOptions()"> Colour dot</label>
      ${v.swatch ? `<input type="color" value="${esc(v.swatch)}" ${dis} aria-label="Colour" onchange="optVal(${i}, ${j}, 'swatch', this.value)">` : ''}
    </div><div class="opt-line">
      <span>Does not go with</span>${v.not_with.map((k, n) => `<span class="flag">${esc(name(k))} ${dis ? '' : `<a title="Remove" onclick="optNotWith(${i}, ${j}, ${n})">✕</a>`}</span>`).join('') || (dis ? '—' : '')}
      ${dis ? '' : pick('', '+ choice…', `optNotWith(${i}, ${j}, null, this.value)`)}
    </div><div class="opt-line">
      <span>Pictures</span>${v.pictures.map((q, n) => `<span class="opt-picbox"><img class="opt-pic" src="${optPicUrl(q.file)}" alt="">
        <label title="A higher layer lies on top">layer <input type="number" min="0" max="99" class="small-input" style="width:60px;" value="${q.z}" ${dis} onchange="optPic(${i}, ${j}, ${n}, 'z', parseInt(this.value, 10) || 0)"></label>
        <select class="small-input" title="Only when this other choice is made too" ${dis} onchange="optPic(${i}, ${j}, ${n}, 'wth', this.value || null)"><option value="">always</option>
          ${others.map(x => `<option value="${esc(x[0])}" ${x[0] === q.wth ? 'selected' : ''}>with ${esc(x[1])}</option>`).join('')}</select>
        ${dis ? '' : `<button class="act-btn small" title="Remove this picture" onclick="optPicDrop(${i}, ${j}, ${n})">✕</button>`}</span>`).join('')}
      ${dis ? '' : `<label class="act-btn small">+ Picture<input type="file" accept="image/png,image/webp,image/jpeg" hidden onchange="optPicAdd(${i}, ${j}, this)"></label>`}
    </div><div class="opt-line">
      <span title="A longer stem carries the handlebar further: no extra picture needed">Moves</span>${v.moves.map((q, n) => `<span class="opt-picbox">layers
        ${['first', 'last', 'x', 'y'].map((f, k) => `${['', 'to', 'right', 'down'][k]} <input type="number" step="${k < 2 ? 1 : 'any'}" class="small-input" style="width:${k < 2 ? 56 : 74}px;" value="${q[f]}" ${dis} onchange="optMovePic(${i}, ${j}, ${n}, '${f}', parseFloat(this.value) || 0)">${k > 1 ? '%' : ''}`).join(' ')}
        ${dis ? '' : `<button class="act-btn small" title="Remove this move" onclick="optMoveDrop(${i}, ${j}, ${n})">✕</button>`}</span>`).join('')}
      ${dis ? '' : `<button class="act-btn small" onclick="optMoveAdd(${i}, ${j})">+ Move</button>`}
    </div></td></tr>`;
}

function optWebToggle(i) { if (OPT_WEB.has(i)) OPT_WEB.delete(i); else OPT_WEB.add(i); renderOptions(); }
function optInSku(i, on) { OPT_GRID.forEach((o, n) => { o.in_sku = on && n === i; }); optTouched(); }
function optNotWith(i, j, n, add) {
  const l = OPT_GRID[i].values[j].not_with;
  if (add) { if (!l.includes(add)) l.push(add); } else l.splice(n, 1);
  optTouched();
}
function optPic(i, j, n, f, v) { OPT_GRID[i].values[j].pictures[n][f] = v; optTouched(false); }
function optMovePic(i, j, n, f, v) { OPT_GRID[i].values[j].moves[n][f] = v; optTouched(false); }
function optMoveDrop(i, j, n) { OPT_GRID[i].values[j].moves.splice(n, 1); optTouched(); }
function optMoveAdd(i, j) { OPT_GRID[i].values[j].moves.push({ first: 1, last: 1, x: 0, y: 0 }); optTouched(); }
function optPicDrop(i, j, n) { OPT_GRID[i].values[j].pictures.splice(n, 1); optTouched(); }

// One picture read from the computer and kept by Freyja -> its name there.
async function optUpload(input) {
  const file = input.files[0];
  if (!file) return null;
  const content = await new Promise((ok, no) => { const r = new FileReader(); r.onload = () => ok(r.result); r.onerror = () => no(new Error('The picture could not be read')); r.readAsDataURL(file); });
  return (await api('/website/pictures', 'POST', { content })).file;
}
async function optPicAdd(i, j, input) {
  try {
    const file = await optUpload(input);
    if (file) { OPT_GRID[i].values[j].pictures.push({ file, z: i + 1, wth: null }); optTouched(); }
  } catch (e) { setMsg('opt-msg', esc(e.message), 'err'); }
}
async function optMainPic(input) {
  try { const f = await optUpload(input); if (f) await saveOptWeb(f); } catch (e) { setMsg('opt-msg', esc(e.message), 'err'); }
}
async function saveOptWeb(picture = OPT.web.picture) {
  const w = document.getElementById('opt-web-weeks').value;
  try {
    const d = await api(`/parts/${enc(OPT.sku)}/website`, 'PUT', { on: document.getElementById('opt-web-on').checked, weeks: w === '' ? null : parseInt(w, 10), picture });
    OPT.web = d.web;                             // the grid being edited below is left alone
    renderOptions();
    setMsg('opt-msg', (d.web.on ? 'Saved. It is on the website after the next Publish now (Sales &gt; Website).' : 'Saved. It leaves the website at the next publish.') + (OPT_DIRTY ? ' The options themselves are not saved yet.' : ''), OPT_DIRTY ? 'warn' : 'ok');
  } catch (e) { setMsg('opt-msg', esc(e.message), 'err'); renderOptions(); }
}

function optTouched(redraw = true) {
  OPT_DIRTY = true;
  if (redraw) renderOptions();
  setMsg('opt-msg', 'Not saved yet.', 'warn');
}
function optSet(i, f, v) { OPT_GRID[i][f] = v; optTouched(f === 'code'); }
function optVal(i, j, f, v) { OPT_GRID[i].values[j][f] = v; optTouched(f === 'code'); }
function optDefault(i, j, on) { OPT_GRID[i].values.forEach((v, n) => { v.default = on && n === j; }); optTouched(); }
function optLineSet(i, j, k, f, v) {
  const l = OPT_GRID[i].values[j].lines[k];
  l[f] = f === 'qty' ? (v === '' ? null : parseFloat(v)) : (f === 'sku' ? v.trim().toUpperCase() : v) || null;
  optTouched(f === 'act');
}
function optMove(i, d) { OPT_WEB.clear(); const o = OPT_GRID.splice(i, 1)[0]; OPT_GRID.splice(i + d, 0, o); optTouched(); }
function optDrop(i) { OPT_GRID.splice(i, 1); OPT_WEB.clear(); optTouched(); }
function optDropVal(i, j) { OPT_GRID[i].values.splice(j, 1); optTouched(); }
function optDropLine(i, j, k) { OPT_GRID[i].values[j].lines.splice(k, 1); optTouched(); }
const optBlank = () => ({ code: '', name: '', price: 0, default: false, active: true, lines: [], not_with: [], note: null, weeks: null, swatch: null, pictures: [], moves: [] });
function optAdd() { OPT_GRID.push({ code: '', name: '', required: true, group: null, in_name: false, swap: false, minutes: null, in_sku: !OPT_GRID.length, values: [optBlank()] }); optTouched(); }
function optAddVal(i) { OPT_GRID[i].values.push(optBlank()); optTouched(); }
function optAddLine(i, j) { OPT_GRID[i].values[j].lines.push({ act: 'A', sku: null, old: null, qty: null, opr: null, wth: null }); optTouched(); }

async function saveOptions() {
  try {
    OPT = await api(`/parts/${enc(OPT.sku)}/options`, 'PUT', OPT_GRID);
    optTake();
    setMsg('opt-msg', 'Options saved. Orders and builds already made are not changed.', 'ok');
  } catch (e) { setMsg('opt-msg', esc(e.message), 'err'); }
}

async function copyOptions() {
  const source = document.getElementById('opt-src').value.trim();
  if (!source) { setMsg('opt-msg', 'Type the model to copy the options from.', 'err'); return; }
  try {
    OPT = await api(`/parts/${enc(OPT.sku)}/options/copy`, 'POST', { source });
    optTake();
    setMsg('opt-msg', `Options copied from ${esc(source.toUpperCase())}: check the parts behind each choice.`, 'ok');
  } catch (e) { setMsg('opt-msg', esc(e.message), 'err'); }
}

// One list per option; id prefix + index, the default choice first proposed.
function optSelects(prefix, options, cur, onchange) {
  return options.map((o, n) => `<label class="opt-pick">${esc(o.name)}
    <select id="${prefix}${n}" data-opt="${esc(o.code)}" class="small-input sl-P" onchange="${onchange}">
      ${o.values.some(v => v.default && v.active) && o.required ? '' : `<option value="">${o.required ? 'choose…' : 'none'}</option>`}
      ${o.values.filter(v => v.active).map(v => `<option value="${esc(v.code)}" ${v.default ? 'selected' : ''}>${esc(v.name)}${v.price ? ` (${v.price > 0 ? '+' : ''}${num(v.price)} ${esc(cur)})` : ''}</option>`).join('')}
    </select></label>`).join('');
}
function optRead(boxId) {
  const out = {};
  document.querySelectorAll(`#${boxId} select[data-opt]`).forEach(s => { if (s.value) out[s.dataset.opt] = s.value; });
  return out;
}

function renderOptTry() {
  const box = document.getElementById('opt-try');
  if (OPT.model || !OPT.options.length || !can('SAL', 1)) { box.innerHTML = ''; return; }
  box.innerHTML = `<h3 style="margin:18px 0 6px;">Try it</h3>
    <div id="opt-try-pick" class="opt-picks">${optSelects('opt-try-', OPT.options, OPT.cur, 'optTry()')}</div><div id="opt-try-out"></div>`;
  optTry();
}

async function optTry() {
  const out = document.getElementById('opt-try-out');
  const sku = OPT.sku;
  try {
    const r = await api(`/parts/${enc(sku)}/configure`, 'POST', { choices: optRead('opt-try-pick'), loc_id: homeLocId() });
    if (!OPT || OPT.sku !== sku) return;
    out.innerHTML = `<p><b>${esc(r.sku)}</b> ${r.exists ? '(already made once)' : '(the number it would get)'} · price
        <b>${r.price === null ? '—' : money(r.price, r.cur)}</b> <span class="hint" style="margin:0;">${esc(r.source || r.notes.join(' · '))}</span></p>
      <table class="stock-table" data-plain style="max-width:640px;"><thead><tr><th style="width:30%;">Component</th><th>Name</th><th class="num" style="width:15%;">Qty</th></tr></thead>
      <tbody>${r.lines.map(l => `<tr><td>${esc(l.sku)}</td><td>${esc(l.name)}</td><td class="num">${qtyFmt(l.qty)} ${esc(l.uni || '')}</td></tr>`).join('')}</tbody></table>${fitSay({ gaps: r.gaps })}${r.ready.same.length ? `<div class="ready-say">${r.ready.same.map(f => `${qtyFmt(f.free)} in stock at ${esc(f.loc_full)}${stockNums(f)}`).join('<br>')}</div>` : ''}
      ${can('MFG', 2) ? r.ready.swaps.map(s => `<div class="ready-say">For our own stock: ${esc(s.sku)} becomes this one, ${swapSay(s)}. About ${s.mins || '?'} min each.${s.missing.length ? ` Not in stock: ${s.missing.map(esc).join(', ')}.` : ''}
        ${s.free > 1 ? `<input type="number" class="small-input" style="width:64px;" min="1" max="${s.free}" value="1" aria-label="How many">` : ''}
        <button class="act-btn small" onclick='if (armed(this)) optSwap(this, ${esc(JSON.stringify(s.sku))}, ${s.loc})'>Make the swap</button></div>`).join('') : ''}`;
  } catch (e) { out.innerHTML = `<p class="hint">${esc(e.message)}</p>`; }
}

// A finished one becomes another without an order: the shop would rather have it with the other wheels.
async function optSwap(btn, sku, loc) {
  const n = btn.parentElement.querySelector('input');
  try {
    const m = await api('/swaps', 'POST', { model: OPT.sku, choices: optRead('opt-try-pick'), loc_id: loc, sku, qty: n ? parseInt(n.value, 10) || 1 : 1 });
    await goToMos(m.id);
    setMsg('mo-msg', `${m.all.map(esc).join(', ')} made: print the sheet for the mechanic, then press <b>Swap done</b> when it is finished.`, 'ok');
  } catch (e) { setMsg('opt-msg', esc(e.message), 'err'); }
}

function renderOptBuilds() {
  document.getElementById('opt-builds').innerHTML = OPT.builds.length ? `<h3 style="margin:18px 0 6px;">Builds sold</h3>
    <table class="stock-table" data-plain><thead><tr><th style="width:30%;">Part</th><th>Name</th><th class="num" style="width:12%;">In stock</th></tr></thead>
    <tbody>${OPT.builds.map(b => `<tr><td><a onclick='selectPart(${esc(JSON.stringify(b.sku))})'><b>${esc(b.sku)}</b></a></td><td>${esc(b.name)}</td>
      <td class="num">${qtyFmt(b.onhand)}</td></tr>`).join('')}</tbody></table>` : '';
}

// ═════════════════════════════ On a sales line ═════════════════════════════

function clearSaleOptions() {
  const b = document.getElementById('sl-opts'); b.innerHTML = ''; b.dataset.sku = '';
  document.getElementById('sl-stock').innerHTML = '';
}

// What is finished and nobody ordered: sold as it is, in one click, before anything is configured.
const stockNums = f => f.nums.length ? ` · serial ${f.nums.slice(0, 3).map(esc).join(', ')}${f.nums.length > 3 ? '…' : ''}` : '';
const stockSell = (f, label) => `<button type="button" class="act-btn small primary" onclick='addStockBuild(${esc(JSON.stringify(f.sku))}, ${f.loc})'>${label}</button>`;
async function showModelStock(sku) {
  const box = document.getElementById('sl-stock');
  let rows = [];
  try { rows = await api(`/models/${enc(sku)}/stock`); } catch (e) { /* the options still work */ }
  if (document.getElementById('sl-opts').dataset.sku !== sku) return;
  box.innerHTML = rows.length ? `<h4 style="margin:6px 0;">In stock now</h4><div class="opt-models">${rows.map(f => `<div class="opt-model stock">
      ${bikePic(f.pic, 150)}<span><b>${esc(f.sku)}</b> ${esc(f.name)}</span><span class="conf">${esc(f.des || '')}</span>
      <span class="hint" style="margin:0;">${qtyFmt(f.free)} free at ${esc(f.loc_full)}${stockNums(f)}</span>${stockSell(f, 'Sell this one')}</div>`).join('')}</div>
    <h4 style="margin:14px 0 6px;">Or build a new one</h4>` : '';
}

// The choices made: the same one is ready, or a finished one becomes it by changing a few parts.
const swapSay = s => `${s.changes.map(c => `${esc(c.on.toLowerCase())}: ${esc(c.from || 'none')} → <b>${esc(c.to || 'none')}</b>`).join(', ')}`;
function readySay(r) {
  const same = r.same.map(f => `<div class="ready-say"><b>The same one is ready now</b>: ${esc(f.sku)}, ${qtyFmt(f.free)} free at ${esc(f.loc_full)}${stockNums(f)} ${stockSell(f, 'Sell this one')}</div>`);
  const swaps = r.same.length ? [] : r.swaps.slice(0, 1).map(s => `<div class="ready-say"><b>${s.missing.length ? 'Nearly ready' : 'Ready quickly'}</b>: take ${esc(s.sku)}${s.nums[0] ? ` (serial ${esc(s.nums[0])})` : ''} from stock and change the ${swapSay(s)}.
      About ${s.mins || '?'} min of work.${s.missing.length ? ` <span style="color:#b26a00;">Not in stock: ${s.missing.map(esc).join(', ')}.</span>` : ' The parts are in stock.'}
      <span class="hint" style="margin:0;">Add the line as usual: once the order is confirmed, <b>Swap parts</b> on the line makes the job.</span></div>`);
  return same.concat(swaps).join('');
}

// True when the part typed is a model with options: its lists are shown, with the price and what is missing.
async function saleOptions(sku) {
  const box = document.getElementById('sl-opts');
  if (box.dataset.sku !== sku) {
    let d;
    try { d = await api(`/parts/${enc(sku)}/options`); } catch (e) { clearSaleOptions(); return false; }
    if (document.getElementById('sl-sku').value.trim().toUpperCase() !== sku) return true;   // typed over meanwhile
    if (!d.options.length) { clearSaleOptions(); return false; }
    box.innerHTML = optSelects('sl-opt-', d.options, d.cur, 'showLineAvailability()');
    box.dataset.sku = sku;
    showModelStock(sku);
  }
  const out = document.getElementById('sl-avail'), pf = document.getElementById('sl-price');
  try {
    const r = await api(`/parts/${enc(sku)}/configure`, 'POST', { choices: optRead('sl-opts'), loc_id: currentSale.loc,
      customer: currentSale.trd_code, qty: parseFloat(document.getElementById('sl-qty').value) || 1, quote: currentSale.type === 'QO' });
    if (box.dataset.sku !== sku) return true;
    pf.placeholder = r.price !== null ? `${num(r.price)} (proposed)` : 'Unit price';
    pf.dataset.proposed = r.price !== null ? r.price : '';
    out.innerHTML = `${readySay(r.ready)}${bikePic(r.pic, 220)}${currentSale.type === 'QO' ? 'Its part number is made when the quotation is accepted' : `<b>${esc(r.sku)}</b>`}: ${r.lines.map(l => `${esc(l.sku)}${l.qty === 1 ? '' : ' × ' + qtyFmt(l.qty)}`).join(' · ')}
      <br>Price ${r.price !== null ? `<b>${num(r.price)}</b> — ${esc(r.source || '')}` : esc(r.notes.join(' · '))}${r.floor !== null ? ` · cost floor ${num(r.floor)}` : ''}${fitSay({ gaps: r.gaps })}`;
  } catch (e) {
    pf.placeholder = 'Unit price'; pf.dataset.proposed = '';
    out.textContent = e.message;
  }
  return true;
}
