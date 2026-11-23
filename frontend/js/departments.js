// Freyja — departments (departments.py): the list (Parameters > Departments) and the
// small selectors on document headers and lines. Defaults are put by the database (the creator's home
// department, the header's, the order line's), so these only change it.

let DEP_ALL = null;        // every department, for the selectors: [{id, code, name, own, own_code, fact}]
let DEP_EDIT = null;       // the list being edited in Parameters
let DEP_COMPS = [];

async function loadDeps(force) {
  if (DEP_ALL && !force) return DEP_ALL;
  try { const r = await api('/departments'); DEP_ALL = r.deps; DEP_COMPS = r.companies; } catch (e) { DEP_ALL = []; }
  return DEP_ALL;
}

// Departments a document of this own company can take (own = id or code; empty list = none set up).
function depsFor(own) {
  return (DEP_ALL || []).filter(d => d.fact && (!d.own || d.own === own || d.own_code === own));
}

function depOptions(cur, own, blank = '— none —') {
  const list = depsFor(own);
  const has = !cur || list.some(d => d.code === cur);
  return `<option value="">${blank}</option>` + (has ? '' : `<option value="${esc(cur)}" selected>${esc(cur)}</option>`)
    + list.map(d => `<option value="${esc(d.code)}" ${d.code === cur ? 'selected' : ''}>${esc(d.code)} — ${esc(d.name)}</option>`).join('');
}

// Header selector: changing it carries the lines that still had the old department. after = a function name to call.
function depHeadSelect(doc, id, cur, own, enabled, after) {
  if (DEP_ALL === null) { loadDeps().then(() => { if (typeof window[String(after).replace('()', '')] === 'function') window[String(after).replace('()', '')](); }); }
  if (!enabled || !depsFor(own).length) return cur ? ` <span class="flag flag-cheap" title="Department">${esc(cur)}</span>` : ' <i>none</i>';
  return ` <select class="prj-sel dep-sel" title="Department — the lines with the old one follow"
      onchange="depAssign('${doc}', ${id}, this.value, true, '${String(after).replace('()', '')}')">${depOptions(cur, own)}</select>`;
}

// Line selector: that line only.
function depLineSelect(table, id, cur, own, enabled, after) {
  if (!enabled || !depsFor(own).length) return cur ? ` <span class="flag flag-cheap" title="Department">${esc(cur)}</span>` : '';
  return ` <select class="prj-sel dep-sel" title="Department of this line"
      onchange="depAssign('${table}', ${id}, this.value, false, '${String(after).replace('()', '')}')">${depOptions(cur, own, '— dept —')}</select>`;
}

async function depAssign(doc, id, dep, lines, after) {
  try {
    const r = await api('/departments/assign', 'POST', { doc, id, dep, lines });
    if (typeof toast === 'function') toast(`Department ${r.dep_code || 'removed'}${r.lines ? ` — ${r.lines} line(s) followed` : ''}`);
  } catch (e) { alertMsg(e.message); }
  if (after && typeof window[after] === 'function') window[after]();
}

function alertMsg(text) {
  // the screen's own message line if there is one in view, else a toast
  const box = [...document.querySelectorAll('.screen.active .msg')].find(e => e.offsetParent !== null);
  if (box) { box.textContent = text; box.className = 'msg err'; } else if (typeof toast === 'function') toast(text);
}

// ── Parameters > Departments ──
async function loadDepsTab() {
  await loadDeps(true);
  DEP_EDIT = DEP_ALL.map(d => ({ ...d }));
  document.querySelectorAll('.dep-w').forEach(e => e.style.display = can('SET', 2) ? '' : 'none');
  renderDepsTab();
}

function renderDepsTab() {
  const w = can('SET', 2), ro = w ? '' : ' disabled';
  const comps = DEP_COMPS.map(c => `<option value="${esc(c.code)}">${esc(c.code)} — ${esc(c.name)}</option>`).join('');
  document.getElementById('dep-body').innerHTML = DEP_EDIT.map((d, i) => `<tr data-i="${i}">
      <td><input class="cell-input d-code" value="${esc(d.code || '')}"${ro}></td>
      <td><input class="cell-input d-name" value="${esc(d.name || '')}"${ro}></td>
      <td><select class="cell-input d-own"${ro}><option value="">every company</option>${comps.replace(`value="${esc(d.own_code || '')}"`, `value="${esc(d.own_code || '')}" selected`)}</select></td>
      <td style="text-align:center;"><input type="checkbox" class="d-fact" ${d.fact !== 0 ? 'checked' : ''}${ro}></td>
      <td>${d.used ? d.used + ' document(s) / user(s)' : ''}</td>
      <td>${w && !d.used ? `<button class="act-btn small" onclick="depRemove(${i})">Remove</button>` : ''}</td></tr>`).join('')
    || '<tr><td colspan="6" class="empty-msg">No department yet — e.g. PARTS, WORKSHOP, MFG.</td></tr>';
  document.getElementById('dep-comps').innerHTML = DEP_COMPS.map(c => `<label style="display:inline-flex; gap:6px; align-items:center; margin-right:18px;">
      <input type="checkbox" class="d-req" data-code="${esc(c.code)}" ${c.dreq ? 'checked' : ''}${ro}> ${esc(c.code)} — ${esc(c.name)}</label>`).join('')
    || '<i>No own company.</i>';
}

function depCollect() {
  DEP_EDIT = [...document.querySelectorAll('#dep-body tr[data-i]')].map(tr => ({ ...DEP_EDIT[tr.dataset.i],
    code: tr.querySelector('.d-code').value.trim().toUpperCase(), name: tr.querySelector('.d-name').value.trim(),
    own_code: tr.querySelector('.d-own').value || null, fact: tr.querySelector('.d-fact').checked ? 1 : 0 }));
}
function depAdd() { depCollect(); DEP_EDIT.push({ code: '', name: '', fact: 1 }); renderDepsTab(); }
function depRemove(i) { depCollect(); DEP_EDIT.splice(i, 1); renderDepsTab(); }

async function depSave() {
  depCollect();
  try {
    const r = await api('/departments', 'PUT', {
      deps: DEP_EDIT.map(d => ({ id: d.id || null, code: d.code, name: d.name, own: d.own_code || null, fact: d.fact })),
      companies: [...document.querySelectorAll('.d-req')].map(c => ({ code: c.dataset.code, dreq: c.checked ? 1 : 0 })) });
    DEP_ALL = r.deps; DEP_COMPS = r.companies; DEP_EDIT = r.deps.map(d => ({ ...d }));
    renderDepsTab();
    setMsg('dep-msg', 'Saved.', 'ok');
  } catch (e) { setMsg('dep-msg', esc(e.message), 'err'); }
}
