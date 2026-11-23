// Freyja — Parameters > Finance (finance.py): settings, chart of accounts, account rules,
// VAT codes, the account family of fee / cost / labour types, posting, the journal, the trial balance and the exports.

let FIN = null;            // GET /finance/setup
let FIN_SUB = 'settings';
const FIN_SUBS = [
  ['settings', 'Settings'], ['accounts', 'Chart of accounts'], ['rules', 'Account rules'], ['taxes', 'VAT codes'],
  ['families', 'Families'], ['post', 'Posting'], ['journal', 'Journal'], ['balance', 'Trial balance'], ['exports', 'Exports'], ['erpnext', 'ERPNext'],
];
const FIN_KINDS = { A: 'Asset', L: 'Liability', Q: 'Equity', I: 'Income', X: 'Expense' };
const FIN_SRC = { INV: 'Invoice', MV: 'Movement', MCF: 'MO costs', MOC: 'MO close', CVA: 'Landed cost', RNA: 'Rental' };

function finMoney(v) {
  if (v === null || v === undefined || v === '') return '';
  return Number(v).toLocaleString('en-IE', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}
function finW(lvl = 9) { return can('FIN', lvl); }
function finMsg(text, kind) { setMsg('fin-msg', text, kind); }

async function loadFinanceTab(sub) {
  if (sub) FIN_SUB = sub;
  finMsg('');
  try { FIN = await api('/finance/setup'); } catch (e) { finMsg(esc(e.message), 'err'); return; }
  if (DEP_ALL === null && typeof loadDeps === 'function') await loadDeps();
  finSub(FIN_SUB);
}

function finSub(name) {
  FIN_SUB = name;
  document.getElementById('fin-subs').innerHTML = FIN_SUBS.map(([k, l]) =>
    `<button class="fin-subbtn${k === name ? ' on' : ''}" onclick="finSub('${k}')">${l}</button>`).join('');
  finMsg('');
  ({ settings: finSettings, accounts: finAccounts, rules: finRules, taxes: finTaxes, families: finFamilies,
     post: finPending, journal: finJournal, balance: finBalance, exports: finExports, erpnext: finErp }[name])();
}

const finBody = html => { document.getElementById('fin-body').innerHTML = html; };
const finOwnOptions = (cur, blank = 'every company') => (blank === null ? '' : `<option value="">${blank}</option>`) +
  (FIN.closes || []).map(c => `<option value="${esc(c.code)}" ${c.code === cur ? 'selected' : ''}>${esc(c.code)} — ${esc(c.name)}</option>`).join('');
const finOpts = (list, cur, blank) => (blank !== undefined ? `<option value="">${blank}</option>` : '') +
  list.map(([v, l]) => `<option value="${esc(v)}" ${String(v) === String(cur ?? '') ? 'selected' : ''}>${esc(l)}</option>`).join('');
const finAccList = () => `<datalist id="fin-accs">${FIN.accounts.filter(a => a.fact).map(a =>
  `<option value="${esc(a.code)}">${esc(a.name)}</option>`).join('')}</datalist>`;
const finFamOpts = (cur, blank = 'any') => finOpts(FIN.families.map(f => [f.code, `${f.code} — ${f.name}`]), cur, blank);
const finVregOpts = (cur, blank = 'any') => finOpts([['DOM', 'Domestic'], ['EU', 'EU'], ['EXP', 'Export / import']], cur, blank);
const finDepOpts = cur => finOpts((DEP_ALL || []).map(d => [d.code, `${d.code} — ${d.name}`]), cur, 'any');

// ── Settings ──
function finSettings() {
  const w = finW(), ro = w ? '' : ' disabled';
  finBody(`
    <div class="fin-grid">
      <label>Stock in the books</label>
      <div><label class="fin-radio"><input type="radio" name="fin-perp" value="1" ${FIN.perpetual ? 'checked' : ''}${ro}> Perpetual — every movement posts stock against GRNI, cost of sales, WIP…</label>
        <label class="fin-radio"><input type="radio" name="fin-perp" value="0" ${FIN.perpetual ? '' : 'checked'}${ro}> Periodic — only the invoices post (purchases to PUR); the stock is booked by the accountant</label></div>
      <label>Post from</label>
      <div><input type="date" id="fin-start" class="cell-input" style="width:160px;" value="${esc(FIN.start || '')}"${ro}>
        <span class="hint" style="margin:0 0 0 8px;">documents dated before are left alone (empty = everything)</span></div>
      <label>Journal codes</label>
      <div>${['SAL', 'PUR', 'STK', 'MFG'].map(k => `<span class="fin-inline">${{ SAL: 'Sales', PUR: 'Purchases', STK: 'Stock', MFG: 'Manufacturing' }[k]}
        <input class="cell-input fin-jnl" data-k="${k}" maxlength="10" style="width:80px;" value="${esc(FIN.jnl[k] || k)}"${ro}></span>`).join('')}</div>
      <label>CSV separator</label>
      <div><select id="fin-sep" class="cell-input" style="width:180px;"${ro}>${finOpts([[',', 'Comma ,'], [';', 'Semicolon ;'], ['\t', 'Tab']], FIN.sep)}</select></div>
      <label>Analytic dimensions</label>
      <div><table class="stock-table" data-plain style="max-width:520px;">
        <thead><tr><th style="width:12%;">Out</th><th>Dimension</th><th style="width:45%;">Column name in the export</th></tr></thead>
        <tbody>${FIN.dims.map(d => `<tr><td style="text-align:center;"><input type="checkbox" class="fin-dim" data-dim="${d.dim}" ${d.on ? 'checked' : ''}${ro}></td>
          <td>${esc({ dep: 'Department', prj: 'Project', loc: 'Plant / warehouse' }[d.dim] || d.dim)}</td>
          <td><input class="cell-input fin-dimcol" data-dim="${d.dim}" value="${esc(d.col || '')}"${ro}></td></tr>`).join('')}</tbody></table></div>
      <label>Night export</label>
      <div><label class="fin-inline"><input type="checkbox" id="fin-auto" ${FIN.auto ? 'checked' : ''}${ro}> every night at
          <input type="time" id="fin-auto-time" class="cell-input" style="width:140px;" value="${esc(FIN.auto_time || '02:00')}"${ro}></label>
        <div style="margin-top:4px;">CSV files to <input id="fin-auto-dir" class="cell-input" style="width:420px;" value="${esc(FIN.auto_dir || '')}"
          placeholder="${esc(FIN.auto_dir_default)}"${ro}></div>
        <div class="hint" style="margin:4px 0 0;">Posts everything, then makes one batch per company with every entry up to yesterday not
          exported yet, and writes its CSV in that folder (empty = the software's data\\exports). Documents that cannot be posted wait for
          their rule and go out in a later batch. Runs while the software is running — if it was off at that time, it runs when it starts.</div>
        <div id="fin-auto-last" style="margin-top:6px;">${finAutoLast(FIN.auto_last)}</div>
        ${finW(2) ? '<button class="act-btn small" style="margin-top:4px;" onclick="finAutoRun()">Run it now</button>' : ''}</div>
      <label>Books closed up to</label>
      <div>${(FIN.closes || []).map(c => `<span class="fin-inline"><b>${esc(c.code)}</b> ${c.fclo ? esc(c.fclo) : '<i>open</i>'}</span>`).join('') || '<i>No own company.</i>'}
        <div class="hint" style="margin:2px 0 0;">Set by an export with “close” (Exports). A document dated in a closed period posts on the day after.</div></div>
    </div>
    <div class="totals-row" style="margin-top:10px;"><span></span>${w ? '<button class="act-btn primary" onclick="finSaveSettings()">Save</button>' : ''}</div>`);
}

function finAutoLast(l) {
  if (!l) return '<i>Not run yet.</i>';
  const b = (l.batches || []).map(x => `${esc(x.num)} ${esc(x.own)} (${x.nent} entries)${x.file ? ` → ${esc(x.file)}` : ''}`).join('<br>');
  return `<b>Last run</b> ${esc(utcLocal(l.ran))}, up to ${esc(l.dto)}: ${b || 'nothing new'}`
    + (l.problems ? `<br><span style="color:#c62828;">${l.problems} document(s) could not be posted — see Posting.</span>` : '')
    + (l.error ? `<br><span style="color:#c62828;">${esc(l.error)}</span>` : '');
}
async function finAutoRun() {
  try {
    const l = await api('/finance/auto/run', 'POST');
    FIN.auto_last = l;
    document.getElementById('fin-auto-last').innerHTML = finAutoLast(l);
    finMsg(l.error ? esc(l.error) : `Done — ${l.batches.length} batch(es).`, l.error ? 'err' : 'ok');
  } catch (e) { finMsg(esc(e.message), 'err'); }
}

async function finSaveSettings() {
  const jnl = {}; document.querySelectorAll('.fin-jnl').forEach(i => { jnl[i.dataset.k] = i.value.trim(); });
  const dims = [...document.querySelectorAll('.fin-dim')].map(c => ({ dim: c.dataset.dim, on: c.checked ? 1 : 0,
    col: document.querySelector(`.fin-dimcol[data-dim="${c.dataset.dim}"]`).value }));
  try {
    FIN = await api('/finance/settings', 'PUT', { perpetual: document.querySelector('input[name="fin-perp"]:checked').value === '1',
      start: document.getElementById('fin-start').value || null, jnl, dims, sep: document.getElementById('fin-sep').value,
      auto: document.getElementById('fin-auto').checked, auto_time: document.getElementById('fin-auto-time').value || '02:00',
      auto_dir: document.getElementById('fin-auto-dir').value.trim() || null });
    finSettings(); finMsg('Saved.', 'ok');
  } catch (e) { finMsg(esc(e.message), 'err'); }
}

// ── Chart of accounts ──
let FIN_ACC = [];
function finAccounts(keep) {
  if (!keep) FIN_ACC = FIN.accounts.map(a => ({ ...a }));
  const w = finW(), ro = w ? '' : ' disabled';
  finBody(`
    <div class="totals-row" style="margin-bottom:6px;"><input class="cell-input" id="fin-acc-q" placeholder="Find an account…" style="max-width:260px;"
      oninput="finAccFilter(this.value)"><span>${w ? `<button class="act-btn" onclick="finSeed()" title="Adds the Irish accounts, rules and VAT codes that are missing — nothing is overwritten">Add missing Irish defaults</button>` : ''}</span></div>
    <table class="stock-table" data-plain>
      <thead><tr><th style="width:12%;">Account</th><th>Name</th><th style="width:13%;">Kind</th><th style="width:16%;" title="Empty = every own company">Company</th>
        <th style="width:7%;">Active</th><th style="width:22%;">Note</th><th style="width:8%;"></th></tr></thead>
      <tbody id="fin-acc-body">${FIN_ACC.map((a, i) => `<tr data-i="${i}">
        <td><input class="cell-input a-code" value="${esc(a.code)}"${ro}></td>
        <td><input class="cell-input a-name" value="${esc(a.name)}"${ro}></td>
        <td><select class="cell-input a-kind"${ro}>${finOpts(Object.entries(FIN_KINDS), a.kind)}</select></td>
        <td><select class="cell-input a-own"${ro}>${finOwnOptions(a.own_code)}</select></td>
        <td style="text-align:center;"><input type="checkbox" class="a-fact" ${a.fact ? 'checked' : ''}${ro}></td>
        <td><input class="cell-input a-note" value="${esc(a.note || '')}"${ro}></td>
        <td>${w ? `<button class="act-btn small" onclick="finAccDel(${i})">Remove</button>` : ''}</td></tr>`).join('')
      || '<tr><td colspan="7" class="empty-msg">No account — “Add missing Irish defaults” gives a starting chart.</td></tr>'}</tbody>
    </table>
    ${w ? `<div class="totals-row" style="margin-top:8px;"><button class="act-btn" onclick="finAccAdd()">+ Account</button>
      <button class="act-btn primary" onclick="finSaveAccounts()">Save</button></div>` : ''}
    <div class="hint">An account used by a rule or already in the journal cannot be removed — set it inactive. A company-specific account
      beats the shared one with the same code for that company.</div>`);
}
function finAccFilter(q) {
  q = q.trim().toLowerCase();
  document.querySelectorAll('#fin-acc-body tr[data-i]').forEach(tr => {
    const a = FIN_ACC[tr.dataset.i]; tr.style.display = !q || `${a.code} ${a.name}`.toLowerCase().includes(q) ? '' : 'none';
  });
}
function finAccCollect() {
  FIN_ACC = [...document.querySelectorAll('#fin-acc-body tr[data-i]')].map(tr => ({ ...FIN_ACC[tr.dataset.i],
    code: tr.querySelector('.a-code').value.trim(), name: tr.querySelector('.a-name').value.trim(),
    kind: tr.querySelector('.a-kind').value, own_code: tr.querySelector('.a-own').value || null,
    fact: tr.querySelector('.a-fact').checked ? 1 : 0, note: tr.querySelector('.a-note').value.trim() }));
}
function finAccAdd() { finAccCollect(); FIN_ACC.push({ code: '', name: '', kind: 'X', fact: 1 }); finAccounts(true); }
function finAccDel(i) { finAccCollect(); FIN_ACC.splice(i, 1); finAccounts(true); }
async function finSaveAccounts() {
  finAccCollect();
  try {
    FIN = await api('/finance/accounts', 'PUT', FIN_ACC.map(a => ({ id: a.id || null, own: a.own_code || null, code: a.code, name: a.name,
      kind: a.kind, fact: a.fact, note: a.note || null })));
    finAccounts(); finMsg('Chart saved.', 'ok');
  } catch (e) { finMsg(esc(e.message), 'err'); }
}
async function finSeed() {
  try { FIN = await api('/finance/seed', 'POST'); finSub(FIN_SUB); finMsg('Irish defaults added where missing.', 'ok'); }
  catch (e) { finMsg(esc(e.message), 'err'); }
}

// ── Account rules ──
let FIN_RULES = [];
function finRules(keep) {
  if (!keep) FIN_RULES = FIN.rules.map(r => ({ ...r }));
  const w = finW(), ro = w ? '' : ' disabled';
  const flowOpts = cur => finOpts(FIN.flows.map(f => [f.code, `${f.code} — ${f.name}`]), cur);
  finBody(`${finAccList()}
    <div class="fin-test">
      <b>Test a line</b>
      <select id="fin-t-flow" class="cell-input">${flowOpts('SALE')}</select>
      <select id="fin-t-fam" class="cell-input">${finFamOpts('', '— family —')}</select>
      <select id="fin-t-dep" class="cell-input">${finOpts((DEP_ALL || []).map(d => [d.code, d.code]), '', '— dept —')}</select>
      <select id="fin-t-vreg" class="cell-input">${finVregOpts('', '— VAT regime —')}</select>
      <select id="fin-t-own" class="cell-input">${finOwnOptions('', '— company —')}</select>
      <button class="act-btn" onclick="finTest()">Which account?</button>
      <span id="fin-t-out"></span>
    </div>
    <table class="stock-table" data-plain>
      <thead><tr><th style="width:17%;">Flow</th><th style="width:15%;">Family</th><th style="width:13%;">Department</th><th style="width:12%;">VAT regime</th>
        <th style="width:12%;">Company</th><th style="width:11%;">Account</th><th>Note</th><th style="width:7%;"></th></tr></thead>
      <tbody id="fin-rule-body">${FIN_RULES.map((r, i) => {
        const acc = FIN.accounts.find(a => a.code === r.acc);
        return `<tr data-i="${i}">
        <td><select class="cell-input r-flow"${ro}>${flowOpts(r.flow)}</select></td>
        <td><select class="cell-input r-fam"${ro}>${finFamOpts(r.fam)}</select></td>
        <td><select class="cell-input r-dep"${ro}>${finDepOpts(r.dep_code)}</select></td>
        <td><select class="cell-input r-vreg"${ro}>${finVregOpts(r.vreg)}</select></td>
        <td><select class="cell-input r-own"${ro}>${finOwnOptions(r.own_code, 'any')}</select></td>
        <td><input class="cell-input r-acc" list="fin-accs" value="${esc(r.acc || '')}" title="${esc(acc ? acc.name : '')}"${ro}></td>
        <td><input class="cell-input r-note" value="${esc(r.note || '')}" placeholder="${esc(acc ? acc.name : '')}"${ro}></td>
        <td>${w ? `<button class="act-btn small" onclick="finRuleDel(${i})">Remove</button>` : ''}</td></tr>`; }).join('')
      || '<tr><td colspan="8" class="empty-msg">No rule yet.</td></tr>'}</tbody>
    </table>
    ${w ? `<div class="totals-row" style="margin-top:8px;"><button class="act-btn" onclick="finRuleAdd()">+ Rule</button>
      <button class="act-btn primary" onclick="finSaveRules()">Save</button></div>` : ''}
    <div class="hint">Each line of a document has a <b>flow</b> (sale, cost of sales, stock, GRNI…) and the account comes from the most precise
      rule that fits: a matching VAT regime counts most, then the department, then the account family (from the part card, the fee or cost
      type, or the part type), then the company. “any” matches everything. E.g. SALE + department WSHOP → 4110 Workshop sales, while the
      counter's sales stay on 4000.</div>`);
}
function finRuleCollect() {
  FIN_RULES = [...document.querySelectorAll('#fin-rule-body tr[data-i]')].map(tr => ({ ...FIN_RULES[tr.dataset.i],
    flow: tr.querySelector('.r-flow').value, fam: tr.querySelector('.r-fam').value || null, dep_code: tr.querySelector('.r-dep').value || null,
    vreg: tr.querySelector('.r-vreg').value || null, own_code: tr.querySelector('.r-own').value || null,
    acc: tr.querySelector('.r-acc').value.trim(), note: tr.querySelector('.r-note').value.trim() }));
}
function finRuleAdd() { finRuleCollect(); FIN_RULES.push({ flow: 'SALE', acc: '' }); finRules(true); }
function finRuleDel(i) { finRuleCollect(); FIN_RULES.splice(i, 1); finRules(true); }
async function finSaveRules() {
  finRuleCollect();
  try {
    FIN = await api('/finance/rules', 'PUT', FIN_RULES.map(r => ({ own: r.own_code, flow: r.flow, fam: r.fam, dep: r.dep_code, vreg: r.vreg,
      acc: r.acc, note: r.note || null })));
    finRules(); finMsg('Rules saved.', 'ok');
  } catch (e) { finMsg(esc(e.message), 'err'); }
}
async function finTest() {
  const p = new URLSearchParams({ flow: document.getElementById('fin-t-flow').value });
  [['fam', 'fin-t-fam'], ['dep', 'fin-t-dep'], ['vreg', 'fin-t-vreg'], ['own', 'fin-t-own']].forEach(([k, id]) => {
    const v = document.getElementById(id).value; if (v) p.set(k, v); });
  const out = document.getElementById('fin-t-out');
  try {
    const r = await api(`/finance/resolve?${p}`);
    out.innerHTML = r.acc ? `→ <b>${esc(r.acc)}</b> ${esc(r.acc_name || '')}` : '<span style="color:var(--red, #c62828);">no rule fits — the document would not post</span>';
  } catch (e) { out.textContent = e.message; }
}

// ── VAT codes ──
let FIN_TAX = [];
function finTaxes(keep) {
  if (!keep) FIN_TAX = FIN.taxes.map(t => ({ ...t, own_code: ((FIN.closes || []).find(c => c.id === t.own) || {}).code || null }));
  const w = finW(), ro = w ? '' : ' disabled';
  finBody(`${finAccList()}
    <table class="stock-table" data-plain>
      <thead><tr><th style="width:10%;">Side</th><th style="width:12%;">VAT regime</th><th style="width:8%;" title="Empty = any rate">Rate %</th>
        <th style="width:10%;">Tax code</th><th style="width:10%;">Account</th><th style="width:8%;" title="Reverse charge: input and output VAT both posted">Self-assessed</th>
        <th style="width:10%;" title="Output account of the self-assessed VAT">Output acc.</th><th style="width:12%;">Company</th><th>Note</th><th style="width:7%;"></th></tr></thead>
      <tbody id="fin-tax-body">${FIN_TAX.map((t, i) => `<tr data-i="${i}">
        <td><select class="cell-input t-side"${ro}>${finOpts([['S', 'Sales'], ['P', 'Purchases']], t.side)}</select></td>
        <td><select class="cell-input t-vreg"${ro}>${finVregOpts(t.vreg, undefined)}</select></td>
        <td><input class="cell-input t-rate" type="number" step="0.1" value="${t.rate ?? ''}"${ro}></td>
        <td><input class="cell-input t-code" value="${esc(t.code || '')}"${ro}></td>
        <td><input class="cell-input t-acc" list="fin-accs" value="${esc(t.acc || '')}" placeholder="none"${ro}></td>
        <td style="text-align:center;"><input type="checkbox" class="t-self" ${t.fself ? 'checked' : ''}${ro}></td>
        <td><input class="cell-input t-acc2" list="fin-accs" value="${esc(t.acc2 || '')}"${ro}></td>
        <td><select class="cell-input t-own"${ro}>${finOwnOptions(t.own_code, 'any')}</select></td>
        <td><input class="cell-input t-note" value="${esc(t.note || '')}"${ro}></td>
        <td>${w ? `<button class="act-btn small" onclick="finTaxDel(${i})">Remove</button>` : ''}</td></tr>`).join('')
      || '<tr><td colspan="10" class="empty-msg">No VAT code.</td></tr>'}</tbody>
    </table>
    ${w ? `<div class="totals-row" style="margin-top:8px;"><button class="act-btn" onclick="finTaxAdd()">+ VAT code</button>
      <button class="act-btn primary" onclick="finSaveTaxes()">Save</button></div>` : ''}
    <div class="hint">The VAT of a line is found by side, the third party's VAT regime and the rate. No account = no VAT line (zero rate,
      exports). <b>Self-assessed</b> (EU purchases, reverse charge): the VAT is posted both as input (account) and as output (output account),
      so it nets to zero but is reported. Supplier invoices carry no VAT amount in the software yet: their VAT is worked out from the
      supplier's regime and the part's VAT class.</div>`);
}
function finTaxCollect() {
  FIN_TAX = [...document.querySelectorAll('#fin-tax-body tr[data-i]')].map(tr => {
    const rate = tr.querySelector('.t-rate').value;
    return { ...FIN_TAX[tr.dataset.i], side: tr.querySelector('.t-side').value, vreg: tr.querySelector('.t-vreg').value,
      rate: rate === '' ? null : Number(rate), code: tr.querySelector('.t-code').value.trim(), acc: tr.querySelector('.t-acc').value.trim() || null,
      fself: tr.querySelector('.t-self').checked ? 1 : 0, acc2: tr.querySelector('.t-acc2').value.trim() || null,
      own_code: tr.querySelector('.t-own').value || null, note: tr.querySelector('.t-note').value.trim() || null };
  });
}
function finTaxAdd() { finTaxCollect(); FIN_TAX.push({ side: 'S', vreg: 'DOM', rate: 23, code: '' }); finTaxes(true); }
function finTaxDel(i) { finTaxCollect(); FIN_TAX.splice(i, 1); finTaxes(true); }
async function finSaveTaxes() {
  finTaxCollect();
  try {
    FIN = await api('/finance/taxes', 'PUT', FIN_TAX.map(t => ({ own: t.own_code, side: t.side, vreg: t.vreg, rate: t.rate, code: t.code,
      acc: t.acc, fself: t.fself, srate: t.srate ?? null, acc2: t.acc2, note: t.note })));
    finTaxes(); finMsg('VAT codes saved.', 'ok');
  } catch (e) { finMsg(esc(e.message), 'err'); }
}

// ── Families of fee, cost and labour types ──
function finFamilies() {
  const w = finW(), ro = w ? '' : ' disabled';
  const row = (dom, code, name, afam, dflt) => `<tr><td>${esc(code)}</td><td>${esc(name || '')}</td>
    <td><select class="cell-input f-fam" data-dom="${dom}" data-code="${esc(code)}"${ro}>${finFamOpts(afam, dflt ? `— default: ${dflt} —` : '— default —')}</select></td></tr>`;
  const table = (title, rows) => `<h4 style="margin:14px 0 4px;">${title}</h4><table class="stock-table" data-plain style="max-width:760px;">
    <thead><tr><th style="width:20%;">Code</th><th>Name</th><th style="width:38%;">Account family</th></tr></thead><tbody>${rows || '<tr><td colspan="3" class="empty-msg">None.</td></tr>'}</tbody></table>`;
  finBody(`
    <div class="hint" style="margin-top:0;">Parts take their family on the part card (Account family), else from their type: bought → GOODS,
      made → MADE, kit → KIT, service → SERVICE. The families themselves are a code list: Parameters &gt; Codes &gt; acc.fam.</div>
    ${table('Fee types on order lines', FIN.fees.filter(f => f.dom === 'orl.fee').map(f => row('orl.fee', f.code, f.name, f.afam, f.dflt)).join(''))}
    ${table('Cost types on cost invoices', FIN.fees.filter(f => f.dom === 'inl.ctype').map(f => row('inl.ctype', f.code, f.name, f.afam, f.dflt)).join(''))}
    ${table('Labour types', FIN.labour.map(l => row('lab', l.code, l.name, l.afam, 'SERVICE')).join(''))}
    ${w ? '<div class="totals-row" style="margin-top:10px; max-width:760px;"><span></span><button class="act-btn primary" onclick="finSaveFamilies()">Save</button></div>' : ''}`);
}
async function finSaveFamilies() {
  try {
    FIN = await api('/finance/families', 'PUT', [...document.querySelectorAll('.f-fam')].map(s => ({ dom: s.dataset.dom, code: s.dataset.code, afam: s.value || null })));
    finFamilies(); finMsg('Families saved.', 'ok');
  } catch (e) { finMsg(esc(e.message), 'err'); }
}

// ── Posting ──
const finSrcLabel = s => FIN_SRC[s] || s;
function finProblems(list) {
  if (!list.length) return '';
  return `<h4 style="margin:12px 0 4px; color:#c62828;">Cannot be posted (${list.length})</h4>
    <table class="stock-table" data-plain><thead><tr><th style="width:14%;">Document</th><th style="width:12%;">Type</th><th style="width:11%;">Date</th><th>Why</th></tr></thead>
    <tbody>${list.map(p => `<tr><td>${esc(p.snum || '#' + p.sid)}</td><td>${esc(finSrcLabel(p.src))}</td><td>${esc(p.date || '')}</td><td>${esc(p.msg)}</td></tr>`).join('')}</tbody></table>
    <div class="hint">Usually a missing rule or VAT code: add it (Account rules / VAT codes) and the document posts on the next run.</div>`;
}
async function finPending() {
  finBody('<div class="empty-msg">Working out what is waiting…</div>');
  let r;
  try { r = await api('/finance/pending'); } catch (e) { finBody(''); finMsg(esc(e.message), 'err'); return; }
  finBody(`
    <div class="totals-row"><span><b>${r.count}</b> entr${r.count === 1 ? 'y' : 'ies'} waiting to be posted
      ${r.problems.length ? `, <b style="color:#c62828;">${r.problems.length}</b> document(s) blocked` : ''}</span>
      ${finW(2) && r.count ? '<button class="act-btn primary" onclick="finPost()">Post now</button>' : ''}</div>
    ${r.count ? `<table class="stock-table" data-plain style="margin-top:6px;"><thead><tr><th style="width:14%;">Document</th><th style="width:12%;">Type</th>
      <th style="width:10%;">Date</th><th style="width:7%;">Journal</th><th>Text</th><th style="width:7%;">Lines</th><th style="width:12%; text-align:right;">Amount ${esc(FIN.cur || '')}</th></tr></thead>
      <tbody>${r.entries.map(e => `<tr><td>${esc(e.snum || '')}${e.kind === 'C' ? ' <span class="flag flag-cheap" title="Correction of an entry already posted">corr.</span>' : ''}</td>
        <td>${esc(finSrcLabel(e.src))}</td><td>${esc(e.ddoc)}</td><td>${esc(e.jnl)}</td><td>${esc(e.txt || '')}</td><td>${e.nlines}</td>
        <td style="text-align:right;">${finMoney(e.amount)}</td></tr>`).join('')}</tbody></table>` : ''}
    ${finProblems(r.problems)}
    <div class="hint">Posting reads the invoices${FIN.perpetual ? ', stock movements, manufacturing orders, landed costs and rentals' : ''}
      and writes balanced journal entries. Nothing posted is ever edited: if a document changes afterwards, a correction entry is added.
      An export also posts first, so this is only to look ahead.</div>`);
}
async function finPost() {
  try {
    const r = await api('/finance/post', 'POST');
    await finPending();
    finMsg(`${r.posted} entr${r.posted === 1 ? 'y' : 'ies'} posted${r.problems.length ? ` — ${r.problems.length} document(s) still blocked` : ''}.`, r.problems.length ? 'err' : 'ok');
  } catch (e) { finMsg(esc(e.message), 'err'); }
}

// ── Journal ──
let FIN_JF = { own: '', dfrom: '', dto: '', acc: '', q: '', jnl: '', batch: '' };
function finJournal() {
  const f = FIN_JF;
  finBody(`${finAccList()}
    <div class="fin-test">
      <select id="fin-j-own" class="cell-input">${finOwnOptions(f.own, 'every company')}</select>
      <input type="date" id="fin-j-from" class="cell-input" value="${esc(f.dfrom)}" title="From">
      <input type="date" id="fin-j-to" class="cell-input" value="${esc(f.dto)}" title="To">
      <select id="fin-j-jnl" class="cell-input">${finOpts(Object.values(FIN.jnl).map(j => [j, j]), f.jnl, 'every journal')}</select>
      <input id="fin-j-acc" class="cell-input" list="fin-accs" placeholder="Account" value="${esc(f.acc)}" style="width:110px;">
      <input id="fin-j-q" class="cell-input" placeholder="Document, entry, text" value="${esc(f.q)}" style="width:180px;"
        onkeydown="if(event.key==='Enter')finJournalLoad()">
      <button class="act-btn" onclick="finJournalLoad()">Show</button>
      ${f.batch ? `<span class="fin-exp">batch ${esc(f.batch)} <a href="#" onclick="FIN_JF.batch=''; finJournal(); return false;" title="Every entry">×</a></span>` : ''}
    </div>
    <div id="fin-j-out"></div>`);
  finJournalLoad();
}
async function finJournalLoad() {
  FIN_JF = { own: document.getElementById('fin-j-own').value, dfrom: document.getElementById('fin-j-from').value,
    dto: document.getElementById('fin-j-to').value, jnl: document.getElementById('fin-j-jnl').value,
    acc: document.getElementById('fin-j-acc').value.trim(), q: document.getElementById('fin-j-q').value.trim(), batch: FIN_JF.batch || '' };
  const p = new URLSearchParams(Object.entries(FIN_JF).filter(([, v]) => v));
  if (FIN_JF.batch) p.set('limit', '2000');
  const out = document.getElementById('fin-j-out');
  let r;
  try { r = await api(`/finance/journal?${p}`); } catch (e) { out.innerHTML = `<div class="msg err">${esc(e.message)}</div>`; return; }
  const dims = FIN.dims.filter(d => d.on);
  out.innerHTML = r.entries.length ? r.entries.map(e => `
    <div class="fin-entry">
      <div class="fin-entry-h"><b>${esc(e.num)}</b> <span>${esc(e.ddoc)}</span> <span>${esc(e.own_code)}</span> <span>${esc(e.jnl)}</span>
        <span>${esc(finSrcLabel(e.src))} ${esc(e.snum || '')}</span>${e.kind === 'C' ? '<span class="flag flag-cheap">correction</span>' : ''}
        <span class="fin-entry-t">${esc(e.txt || '')}</span>${e.jex_num ? `<span class="fin-exp" title="Exported">${esc(e.jex_num)}</span>` : ''}</div>
      <table class="stock-table" data-plain><tbody>${e.lines.map(l => `<tr>
        <td style="width:9%;"><a href="#" onclick="document.getElementById('fin-j-acc').value='${esc(l.acc)}'; finJournalLoad(); return false;">${esc(l.acc)}</a></td>
        <td style="width:20%;">${esc(l.acc_name || '')}</td><td style="width:9%;">${esc(l.flow || '')}</td>
        <td style="width:11%; text-align:right;">${finMoney(l.dr || '')}</td><td style="width:11%; text-align:right;">${finMoney(l.cr || '')}</td>
        <td>${[l.party, l.vcod && `${l.vcod} on ${finMoney(l.vbase)}`, l.sku, ...dims.map(d => l[d.dim] && `${d.col}: ${l[d.dim]}`),
              l.cur && l.famt != null && l.cur !== r.cur ? `${finMoney(l.famt)} ${l.cur}` : ''].filter(Boolean).map(esc).join(' · ')}</td></tr>`).join('')}
        <tr class="fin-tot"><td colspan="3"></td><td style="text-align:right;">${finMoney(e.dr)}</td><td style="text-align:right;">${finMoney(e.cr)}</td><td></td></tr>
      </tbody></table>
    </div>`).join('') + (r.entries.length >= 200 && !FIN_JF.batch ? '<div class="hint">The 200 latest — narrow the dates to see older ones.</div>' : '')
    : '<div class="empty-msg">No entry. Post first (Posting), or widen the filter.</div>';
}

// ── Trial balance ──
function finBalance() {
  finBody(`
    <div class="fin-test">
      <select id="fin-b-own" class="cell-input">${finOwnOptions('', 'every company')}</select>
      <label>up to <input type="date" id="fin-b-to" class="cell-input" value="${todayIso()}"></label>
      <button class="act-btn" onclick="finBalanceLoad()">Show</button>
    </div><div id="fin-b-out"></div>`);
  finBalanceLoad();
}
async function finBalanceLoad() {
  const p = new URLSearchParams();
  const own = document.getElementById('fin-b-own').value, dto = document.getElementById('fin-b-to').value;
  if (own) p.set('own', own); if (dto) p.set('dto', dto);
  const out = document.getElementById('fin-b-out');
  let r;
  try { r = await api(`/finance/balance?${p}`); } catch (e) { out.innerHTML = `<div class="msg err">${esc(e.message)}</div>`; return; }
  out.innerHTML = `<table class="stock-table" data-plain style="max-width:900px;">
    <thead><tr><th style="width:11%;">Account</th><th>Name</th><th style="width:11%;">Kind</th><th style="width:14%; text-align:right;">Debit</th>
      <th style="width:14%; text-align:right;">Credit</th><th style="width:14%; text-align:right;">Balance ${esc(r.cur || '')}</th></tr></thead>
    <tbody>${r.accounts.map(a => `<tr><td><a href="#" onclick="FIN_JF={own:'${esc(own)}',dfrom:'',dto:'${esc(dto)}',acc:'${esc(a.acc)}',q:'',jnl:'',batch:''}; finSub('journal'); return false;">${esc(a.acc)}</a></td>
      <td>${esc(a.name || '— not in the chart —')}</td><td>${esc(FIN_KINDS[a.kind] || '')}</td><td style="text-align:right;">${finMoney(a.dr)}</td>
      <td style="text-align:right;">${finMoney(a.cr)}</td><td style="text-align:right; font-weight:600;">${finMoney(a.bal)}</td></tr>`).join('')
      || '<tr><td colspan="6" class="empty-msg">Nothing posted.</td></tr>'}
      <tr class="fin-tot"><td colspan="3">Total</td><td style="text-align:right;">${finMoney(r.dr)}</td><td style="text-align:right;">${finMoney(r.cr)}</td>
        <td style="text-align:right;">${finMoney((r.dr || 0) - (r.cr || 0))}</td></tr></tbody></table>
    <div class="hint">Only what this software posts (sales, purchases, stock, manufacturing) — not the bank, payroll or the accountant's journals.</div>`;
}

// ── Exports ──
async function finExports() {
  let list = [];
  try { list = await api('/finance/exports'); } catch (e) { finMsg(esc(e.message), 'err'); }
  const w = finW(2);
  const last = new Date(); last.setDate(0);           // the last day of last month
  finBody(`
    ${w ? `<div class="fin-test">
      <b>New export</b>
      <select id="fin-x-own" class="cell-input">${finOwnOptions((FIN.closes[0] || {}).code, null)}</select>
      <label>entries up to <input type="date" id="fin-x-to" class="cell-input" value="${last.toISOString().slice(0, 10)}"></label>
      ${finW(3) ? '<label title="No posting before this day afterwards — later changes post on the next open day"><input type="checkbox" id="fin-x-close"> and close the books up to that day</label>' : ''}
      <button class="act-btn primary" onclick="finExport()">Export</button>
    </div>` : ''}
    <table class="stock-table" data-plain style="margin-top:6px;">
      <thead><tr><th style="width:13%;">Batch</th><th style="width:9%;">Company</th><th style="width:11%;">Up to</th><th style="width:8%;">Entries</th>
        <th style="width:8%;">Lines</th><th style="width:13%; text-align:right;">Debit = Credit</th><th style="width:8%;">Closed</th><th>Made</th><th style="width:10%;"></th></tr></thead>
      <tbody>${list.map(x => `<tr><td><a href="#" onclick="FIN_JF={own:'',dfrom:'',dto:'',acc:'',q:'',jnl:'',batch:'${esc(x.num)}'}; finSub('journal'); return false;">${esc(x.num)}</a></td>
        <td>${esc(x.own_code)}</td><td>${esc(x.dto)}</td><td>${x.nent}</td><td>${x.nlin}</td><td style="text-align:right;">${finMoney(x.dr)}</td>
        <td>${x.fclose ? 'yes' : ''}</td><td>${esc(utcLocal(x.dcre))} ${x.cre_code ? esc(x.cre_code) : '<i>night run</i>'}</td>
        <td><button class="act-btn small" onclick="finCsv('${esc(x.num)}')">CSV</button></td></tr>`).join('')
      || '<tr><td colspan="9" class="empty-msg">No export yet.</td></tr>'}</tbody></table>
    <div class="hint">An export posts what is waiting, then takes every entry of that company not exported yet, dated up to the day — each
      entry goes out once. It is refused while a document of that period cannot be posted. The CSV opens in Excel and imports into most
      accounting software; an integrator can pull the same batches from <code>/api/finance/api/entries?after=&lt;last batch&gt;</code>
      and the customers / suppliers from <code>/api/finance/api/parties</code>.</div>`);
}
async function finExport() {
  const close = document.getElementById('fin-x-close');
  try {
    const b = await api('/finance/exports', 'POST', { own: document.getElementById('fin-x-own').value,
      dto: document.getElementById('fin-x-to').value, close: !!(close && close.checked) });
    FIN = await api('/finance/setup');
    await finExports();
    finMsg(`Export ${esc(b.num)} made — ${b.nent} entries.`, 'ok');
    finCsv(b.num);
  } catch (e) { finMsg(esc(e.message), 'err'); }
}
function finCsv(num) { downloadFrom(`${API}/finance/exports/${encodeURIComponent(num)}/csv`, {}, 'fin-msg'); }


// ── ERPNext (erpnext.py): invoices out as journal entries, payments back as the paid tick ──
let ERP = null;
const ERP_LIST = { account: [], cost_center: [], company: [] };

async function finErp() {
  try { ERP = await api('/finance/erpnext'); } catch (e) { finMsg(esc(e.message), 'err'); return; }
  finErpDraw();
}

function finErpDraw() {
  const w = finW(), ro = w ? '' : ' disabled';
  const dl = (id, list) => `<datalist id="${id}">${list.map(n => `<option value="${esc(n)}">`).join('')}</datalist>`;
  const last = ERP.last;
  const lastHtml = !last ? '<i>Not run yet.</i>' :
    `<b>Last run</b> ${esc(utcLocal(last.ran))}: ${last.sent} sent${last.linked ? `, ${last.linked} found already there` : ''},
     ${last.checked} invoice(s) read back, ${last.ticked} ticked paid${last.unticked ? `, ${last.unticked} unticked (payment cancelled in ERPNext)` : ''}`
    + (last.errors ? `<br><span style="color:#c62828;">${last.errors} entr${last.errors > 1 ? 'ies' : 'y'} not sent — see below.</span>` : '')
    + (last.error ? `<br><span style="color:#c62828;">${esc(last.error)}</span>` : '');
  const counter = (last && last.open_counter) || [];
  finBody(`${dl('erp-accs', ERP_LIST.account)}${dl('erp-ccs', ERP_LIST.cost_center)}${dl('erp-cos', ERP_LIST.company)}
    ${ERP.perpetual ? `<div class="msg err" style="display:block;">The connector sends invoices only. Set <b>Settings &gt; Stock in the books</b>
      to <b>Periodic</b> before switching it on — stock stays in the movements of Freyja.</div>` : ''}
    <div class="hint" style="margin-top:0;">Freyja sends the journal entries of its <b>invoices</b> (customer invoices and credit notes,
      supplier invoices, credit notes and cost invoices) to ERPNext, and reads the <b>payments</b> back: an invoice is ticked paid when
      ERPNext shows nothing left to pay. Nothing about stock goes out; customer status and credit limits are not synchronised.</div>
    <h4 class="fin-h">Connection</h4>
    <div class="fin-grid">
      <label>Switched on</label>
      <div><label class="fin-inline"><input type="checkbox" id="erp-on" ${ERP.on ? 'checked' : ''}${ro}> send and read every
        <input type="number" id="erp-every" class="cell-input" min="5" max="1440" style="width:70px;" value="${ERP.every}"${ro}> minutes</label></div>
      <label>ERPNext address</label>
      <div><input id="erp-url" class="cell-input" style="width:360px;" placeholder="https://erp.example.ie" value="${esc(ERP.url)}"${ro}></div>
      <label>API key / secret</label>
      <div><input id="erp-key" class="cell-input" style="width:200px;" value="${esc(ERP.key)}"${ro}>
        <input id="erp-secret" type="password" class="cell-input" style="width:200px;" autocomplete="new-password"
          placeholder="${ERP.secret_set ? 'saved — type to change' : 'API secret'}"${ro}>
        <div class="hint" style="margin:2px 0 0;">In ERPNext: User &gt; the API user &gt; Settings &gt; API Access &gt; Generate Keys.
          The user needs the role Accounts Manager.</div></div>
      <label>Send from</label>
      <div><input type="date" id="erp-from" class="cell-input" style="width:160px;" value="${esc(ERP.from)}"${ro}>
        <span class="hint" style="margin:0 0 0 8px;">entries dated before stay out of ERPNext</span></div>
      <label>In ERPNext</label>
      <div><label class="fin-radio"><input type="radio" name="erp-sub" value="1" ${ERP.submit ? 'checked' : ''}${ro}> submitted (in the ledger at once)</label>
        <label class="fin-radio"><input type="radio" name="erp-sub" value="0" ${ERP.submit ? '' : 'checked'}${ro}> as drafts (finance submits them —
          payments are only read on submitted entries)</label></div>
      <label>New parties</label>
      <div><span class="fin-inline">Customer group <input id="erp-cg" class="cell-input" style="width:170px;" value="${esc(ERP.cgroup)}"${ro}></span>
        <span class="fin-inline">Territory <input id="erp-te" class="cell-input" style="width:140px;" value="${esc(ERP.territory)}"${ro}></span>
        <span class="fin-inline">Supplier group <input id="erp-sg" class="cell-input" style="width:170px;" value="${esc(ERP.sgroup)}"${ro}></span>
        <div class="hint" style="margin:2px 0 0;">A customer / supplier is linked to the ERPNext one with the same name, or created there.
          Two with the same name: link it by hand below.</div></div>
    </div>
    <div class="totals-row" style="margin-top:8px;"><span id="erp-test-out"></span>
      <span>${w ? `<button class="act-btn" onclick="finErpTest()">Test the connection</button>
        <button class="act-btn primary" onclick="finErpSave()">Save</button>` : ''}</span></div>

    <h4 class="fin-h">Status</h4>
    <div>${lastHtml}</div>
    <div style="margin-top:4px;">${ERP.waiting} entr${ERP.waiting === 1 ? 'y' : 'ies'} waiting to go · ${ERP.sent} sent so far
      ${finW(2) ? `<button class="act-btn small" style="margin-left:8px;" onclick="finErpRun()">Run it now</button>` : ''}</div>
    ${ERP.errors.length ? `<table class="stock-table" data-plain style="margin-top:6px;">
      <thead><tr><th style="width:14%;">Entry</th><th style="width:14%;">Document</th><th style="width:10%;">Date</th><th>Why it did not go</th></tr></thead>
      <tbody>${ERP.errors.map(e => `<tr><td>${esc(e.num)}</td><td>${esc(e.snum || '')}</td><td>${esc(e.ddoc)}</td>
        <td style="color:#c62828;">${esc(e.erpe)}</td></tr>`).join('')}</tbody></table>
      <div class="hint">They are tried again on every run — fix the mapping or the link and wait for the next one (or Run it now).</div>` : ''}
    ${counter.length ? `<h4 class="fin-h">Ticked paid in Freyja, still open in ERPNext</h4>
      <table class="stock-table" data-plain><thead><tr><th>Invoice</th><th>Customer</th><th>Ticked on</th><th>Still due in ERPNext (${esc(ERP.base || '')})</th></tr></thead>
      <tbody>${counter.map(o => `<tr><td>${esc(o.num)}</td><td>${esc(o.party)}</td><td>${esc(o.dpay || '')}</td>
        <td style="text-align:right;">${finMoney(o.left)}</td></tr>`).join('')}</tbody></table>
      <div class="hint">Ticked by hand (a cash sale at the counter, for instance) while ERPNext has no payment for it yet. Nothing is changed: finance books the payment in ERPNext, or unticks the invoice by hand.</div>` : ''}

    <h4 class="fin-h">Companies</h4>
    <table class="stock-table" data-plain style="max-width:820px;">
      <thead><tr><th style="width:22%;">Own company</th><th>ERPNext company</th><th>Default cost centre</th></tr></thead>
      <tbody>${ERP.companies.map(c => `<tr><td><b>${esc(c.code)}</b> ${esc(c.name)}</td>
        <td><input class="cell-input erp-co" data-code="${esc(c.code)}" list="erp-cos" value="${esc(c.company)}"${ro}></td>
        <td><input class="cell-input erp-cc" data-code="${esc(c.code)}" list="erp-ccs" value="${esc(c.cc)}"${ro}></td></tr>`).join('')}</tbody></table>

    <h4 class="fin-h">Accounts</h4>
    <div class="totals-row" style="margin-bottom:4px;"><span class="hint" style="margin:0;">Every account the invoices post to needs its ERPNext account
      (the full name, e.g. “Debtors - TC”).</span>${w ? '<button class="act-btn small" onclick="finErpLoad()">Load the lists from ERPNext</button>' : ''}</div>
    <table class="stock-table" data-plain style="max-width:820px;">
      <thead><tr><th style="width:12%;">Account</th><th style="width:34%;">Name</th><th>ERPNext account</th></tr></thead>
      <tbody>${ERP.accounts.map(a => `<tr><td>${esc(a.code)}</td><td>${esc(a.name)}</td>
        <td><input class="cell-input erp-acc" data-code="${esc(a.code)}" list="erp-accs" value="${esc(a.ext)}"${ro}></td></tr>`).join('')
        || '<tr><td colspan="3" class="empty-msg">No account yet.</td></tr>'}</tbody></table>

    ${ERP.departments.length ? `<h4 class="fin-h">Departments → cost centres <span class="hint" style="font-weight:normal;">(empty = the company's default)</span></h4>
    <table class="stock-table" data-plain style="max-width:820px;">
      <thead><tr><th style="width:12%;">Department</th><th style="width:34%;">Name</th><th>ERPNext cost centre</th></tr></thead>
      <tbody>${ERP.departments.map(d => `<tr><td>${esc(d.code)}</td><td>${esc(d.name)}</td>
        <td><input class="cell-input erp-dep" data-code="${esc(d.code)}" list="erp-ccs" value="${esc(d.ext)}"${ro}></td></tr>`).join('')}</tbody></table>` : ''}
    ${w ? '<div class="totals-row" style="margin-top:8px;"><span></span><button class="act-btn primary" onclick="finErpSaveMaps()">Save the names</button></div>' : ''}

    <h4 class="fin-h">Third parties</h4>
    <table class="stock-table" data-plain style="max-width:820px;">
      <thead><tr><th style="width:14%;">Code</th><th>Name</th><th style="width:22%;">ERPNext customer</th><th style="width:22%;">ERPNext supplier</th><th style="width:9%;"></th></tr></thead>
      <tbody>${ERP.parties.map(p => `<tr><td>${esc(p.code)}</td><td>${esc(p.name)}</td>
        <td><input class="cell-input erp-pc" data-code="${esc(p.code)}" value="${esc(p.erpc || '')}"${ro}></td>
        <td><input class="cell-input erp-ps" data-code="${esc(p.code)}" value="${esc(p.erps || '')}"${ro}></td>
        <td>${w ? `<button class="act-btn small" onclick="finErpLink('${esc(p.code)}')">Save</button>` : ''}</td></tr>`).join('')
        || '<tr><td colspan="5" class="empty-msg">None sent yet.</td></tr>'}</tbody></table>
    <div class="hint">Filled by the connector. Change it only to point a third party at another ERPNext customer / supplier
      (empty = found again by its name on the next run).</div>`);
}

async function finErpSave() {
  try {
    ERP = await api('/finance/erpnext/settings', 'PUT', { on: document.getElementById('erp-on').checked,
      url: document.getElementById('erp-url').value.trim(), key: document.getElementById('erp-key').value.trim(),
      secret: document.getElementById('erp-secret').value || null,
      submit: document.querySelector('input[name="erp-sub"]:checked').value === '1',
      every: Number(document.getElementById('erp-every').value) || 15, dfrom: document.getElementById('erp-from').value || null,
      cgroup: document.getElementById('erp-cg').value, sgroup: document.getElementById('erp-sg').value,
      territory: document.getElementById('erp-te').value });
    finErpDraw(); finMsg('Saved.', 'ok');
  } catch (e) { finMsg(esc(e.message), 'err'); }
}

async function finErpTest() {
  const out = document.getElementById('erp-test-out');
  out.textContent = 'Testing…';
  try {
    const t = await api('/finance/erpnext/test', 'POST');
    ERP_LIST.company = t.companies.map(c => c.name);
    out.innerHTML = `<span style="color:#2e7d32;">Connected as <b>${esc(t.user)}</b> — companies: ${t.companies.map(c =>
      `${esc(c.name)} (${esc(c.default_currency || '')})`).join(', ')}</span>`
      + t.warnings.map(x => `<br><span style="color:#c62828;">${esc(x)}</span>`).join('');
  } catch (e) { out.innerHTML = `<span style="color:#c62828;">${esc(e.message)}</span>`; }
}

async function finErpLoad() {
  const co = (ERP.companies.find(c => c.company) || {}).company || '';
  try {
    const q = co ? `&company=${encodeURIComponent(co)}` : '';
    [ERP_LIST.company, ERP_LIST.account, ERP_LIST.cost_center] = await Promise.all([
      api('/finance/erpnext/lookup?kind=company'), api(`/finance/erpnext/lookup?kind=account${q}`),
      api(`/finance/erpnext/lookup?kind=cost_center${q}`)]);
    finErpDraw();
    finMsg(`${ERP_LIST.account.length} accounts and ${ERP_LIST.cost_center.length} cost centres loaded — pick them in the fields.`, 'ok');
  } catch (e) { finMsg(esc(e.message), 'err'); }
}

async function finErpSaveMaps() {
  const rows = [];
  const add = (sel, kind) => document.querySelectorAll(sel).forEach(i => rows.push({ kind, code: i.dataset.code, ext: i.value.trim() || null }));
  add('.erp-co', 'CO'); add('.erp-cc', 'CC'); add('.erp-acc', 'ACC'); add('.erp-dep', 'DEP');
  try { ERP = await api('/finance/erpnext/maps', 'PUT', rows); finErpDraw(); finMsg('Saved.', 'ok'); }
  catch (e) { finMsg(esc(e.message), 'err'); }
}

async function finErpLink(code) {
  const v = cls => (document.querySelector(`.${cls}[data-code="${CSS.escape(code)}"]`) || {}).value || null;
  try { ERP = await api(`/finance/erpnext/parties/${encodeURIComponent(code)}`, 'PUT', { erpc: v('erp-pc'), erps: v('erp-ps') });
    finErpDraw(); finMsg(`${esc(code)} saved.`, 'ok'); }
  catch (e) { finMsg(esc(e.message), 'err'); }
}

async function finErpRun() {
  finMsg('Running…');
  try {
    const r = await api('/finance/erpnext/run', 'POST');
    ERP = await api('/finance/erpnext');
    finErpDraw();
    finMsg(r.error ? esc(r.error) : `Done — ${r.sent} sent, ${r.ticked} ticked paid.`, r.error ? 'err' : 'ok');
  } catch (e) { finMsg(esc(e.message), 'err'); }
}
