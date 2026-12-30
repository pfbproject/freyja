// Freyja — part specs (partspecs.py, 1.1).
// Parts > Specs: what a part is and what it accepts. The parts of a build are compared with each other.

let SPC = null;          // the part's specs as the server gave them
let SPC_ROWS = [];       // what is being edited
const SPC_ACTS = { IN: 'one of', MAX: 'at most', MIN: 'at least' };

async function loadSpecs(sku) {
  const box = document.getElementById('spc-box');
  SPC = null; SPC_ROWS = [];
  setMsg('spc-msg', '');
  if (!sku) { box.innerHTML = '<p class="empty-msg">Look up a part first.</p>'; return; }
  try {
    const d = await api(`/parts/${enc(sku)}/specs`);
    if (sku !== currentSku) return;              // another part was opened meanwhile
    SPC = d;
  } catch (e) { box.innerHTML = ''; setMsg('spc-msg', esc(e.message), 'err'); return; }
  spcTake();
}

function spcTake() { SPC_ROWS = SPC.specs.map(s => ({ ...s })); renderSpecs(); }

function renderSpecs() {
  const ed = can('PAR', 2), dis = ed ? '' : 'disabled';
  const row = (s, i) => `<tr>
    <td><select class="small-input opt-w" aria-label="Spec" ${dis} onchange="spcSet(${i}, 'spec', this.value)"><option value="">spec…</option>
      ${SPC.names.filter(n => n.fact || n.code === s.spec).map(n => `<option value="${esc(n.code)}" ${n.code === s.spec ? 'selected' : ''}>${esc(n.name)}${n.fact ? '' : ' (retired)'}</option>`).join('')}</select></td>
    ${s.act === 'IS' ? '' : `<td><select class="small-input opt-w" aria-label="Limit" ${dis} onchange="spcSet(${i}, 'act', this.value)">
      ${Object.entries(SPC_ACTS).map(([k, t]) => `<option value="${k}" ${k === s.act ? 'selected' : ''}>${t}</option>`).join('')}</select></td>`}
    <td><input class="small-input opt-w" value="${esc(s.val)}" maxlength="200" aria-label="Value" ${dis} onchange="spcSet(${i}, 'val', this.value)"
         placeholder="${s.act === 'IS' || s.act === 'IN' ? '60, or DISC; RIM' : '40'}"></td>
    <td>${ed ? `<button class="act-btn small" title="Remove this spec" onclick="spcDrop(${i})">✕</button>` : ''}</td></tr>`;
  const list = is => SPC_ROWS.map((s, i) => (s.act === 'IS') === is ? row(s, i) : '').join('');
  const card = (title, sub, is, head) => `<div class="opt-card"><div class="opt-head"><b>${title}</b><span class="hint" style="margin:0;">${sub}</span></div>
    <table class="stock-table" data-plain style="max-width:760px;"><thead><tr><th style="width:38%;">Spec</th>${head}<th>Value</th><th style="width:7%;"></th></tr></thead>
    <tbody>${list(is) || `<tr><td colspan="${is ? 3 : 4}" class="empty-msg">Nothing yet.</td></tr>`}</tbody></table>
    ${ed ? `<button class="act-btn small" style="margin-top:6px;" onclick="spcAdd('${is ? 'IS' : 'IN'}')">+ Spec</button>` : ''}</div>`;
  document.getElementById('spc-box').innerHTML =
    card(`What ${esc(SPC.sku)} is`, 'A deep wheel: rim depth 60, brake DISC', true, '')
    + card('What it accepts from the other parts', 'A mudguard: rim depth, at most 40', false, '<th style="width:18%;">Limit</th>')
    + (ed ? `<div class="field-row" style="align-items:flex-end; gap:8px; flex-wrap:wrap;">
        <button class="act-btn primary" onclick="saveSpecs()">Save the specs</button>
        <input id="spc-src" data-part autocomplete="off" class="small-input" placeholder="another part" style="width:160px;">
        <button class="act-btn" onclick="copySpecs()">Copy its specs</button>
        <span class="hint" style="margin:0;">New spec names: Parameters &gt; Codes &gt; Specs.</span></div>` : '');
}

function spcTouched() { setMsg('spc-msg', 'Not saved yet.', 'warn'); }
function spcSet(i, f, v) { SPC_ROWS[i][f] = v; spcTouched(); }
function spcAdd(act) { SPC_ROWS.push({ act, spec: '', val: '' }); renderSpecs(); spcTouched(); }
function spcDrop(i) { SPC_ROWS.splice(i, 1); renderSpecs(); spcTouched(); }

async function saveSpecs() {
  try {
    SPC = await api(`/parts/${enc(SPC.sku)}/specs`, 'PUT', SPC_ROWS);
    spcTake();
    setMsg('spc-msg', 'Specs saved. The website follows at the next Publish now (Sales &gt; Website).', 'ok');
  } catch (e) { setMsg('spc-msg', esc(e.message), 'err'); }
}

// Proposed on the screen, saved only with the button: a similar wheel is mostly the same.
async function copySpecs() {
  const src = document.getElementById('spc-src').value.trim();
  if (!src) { setMsg('spc-msg', 'Type the part to copy the specs from.', 'err'); return; }
  try {
    const d = await api(`/parts/${enc(src)}/specs`);
    if (!d.specs.length) { setMsg('spc-msg', `${esc(d.sku)} has no specs to copy.`, 'err'); return; }
    SPC_ROWS = d.specs.map(s => ({ ...s }));
    renderSpecs();
    setMsg('spc-msg', `Copied from ${esc(d.sku)}, not saved yet: change what is different, then save.`, 'warn');
  } catch (e) { setMsg('spc-msg', esc(e.message), 'err'); }
}

// Under a configuration: what does not fit any more, and what could not be checked.
function fitSay(f) {
  if (!f) return '';
  return (f.bad ? `<div class="msg err" style="margin:6px 0 0;">Cannot be made any more: ${esc(f.bad)}</div>` : '')
    + (f.gaps && f.gaps.length ? `<div class="msg warn" style="margin:6px 0 0;">Not checked, please look: ${f.gaps.map(esc).join(' · ')}</div>` : '');
}
