// Freyja — Sales > Website (website.py, 1.1): the requests that came in, what is
// published, and the connection to the website.

let WEB = null;
let WEB_CONN = false;      // the connection settings are open

async function goToWebsite() {
  showScreen('screen-web');
  setMsg('web-msg', '');
  await ensureLocList();
  await webDo('/website', 'GET');
}

async function webDo(path, method, body, done) {
  try {
    const r = await api(path, method, body);
    if (r.requests) WEB = r;
    renderWebsite();
    if (done) setMsg('web-msg', typeof done === 'function' ? done(r) : done, 'ok');
    return r;
  } catch (e) { setMsg('web-msg', esc(e.message), 'err'); return null; }
}

function renderWebsite() {
  const w = WEB, ed = can('SAL', 2), set = can('SET', 3);
  const news = w.requests.filter(r => r.stat === 'NEW'), old = w.requests.filter(r => r.stat !== 'NEW'),
    drafts = old.filter(r => r.quote_stat === 'DRAFT');
  document.getElementById('web-body').innerHTML = `
    <h3 style="margin:0 0 8px;">Requests</h3>
    <div class="web-pub">${ed && w.ready ? '<button class="act-btn primary" onclick="webCollect()">Collect now</button>' : ''}
      <span class="hint" style="margin:0;">${!w.ready ? 'Not connected yet: open Connection below.' : w.auto ? `Collected on its own every ${esc(w.auto)} min while Freyja runs.` : 'Collected when you click.'}</span>
      ${w.ready ? `<label class="web-tick"><input type="checkbox" ${w.auto_quote ? 'checked' : ''} ${set ? '' : 'disabled'} onchange="webAuto(this)"> Make the quotation automatically
        <span class="hint" style="margin:0;">a draft: you check it and send it</span></label>` : ''}</div>
    ${drafts.length ? `<div class="web-drafts"><b>To check and send (${drafts.length})</b>${drafts.map(r => `<a onclick="webOpen(${r.orh})"><b>${esc(r.quote)}</b> ${esc(r.name || '')}, ${esc(r.model_name || r.sku)}</a>`).join('')}</div>` : ''}
    <table class="stock-table" data-plain><thead><tr><th style="width:12%;">Sent</th><th style="width:18%;">Customer</th><th>What they want</th>
      <th class="num" style="width:10%;">Price shown</th><th style="width:20%;"></th></tr></thead>
      <tbody>${news.map(r => `<tr><td>${esc(utcLocal(r.dcre))}</td><td><b>${esc(r.name)}</b><br>${esc(r.mail)}</td>
        <td><b>${esc(r.model_name || r.sku)}</b>: ${r.choices.map(esc).join(' · ')}${r.note ? `<br><i>${esc(r.note)}</i>` : ''}${r.why ? `<div class="msg warn" style="margin:6px 0 0;">Waiting for you: ${esc(r.why)}</div>` : ''}${bikePic(r.pic, 150)}</td>
        <td class="num">${r.price === null ? '—' : money(r.price, r.cur)}</td>
        <td>${ed ? `<button class="act-btn small primary" onclick="webQuote(${r.id}, this)">Make the quotation</button>
          <button class="act-btn small" title="Spam or a mistake: the name and email are erased" onclick="if (armed(this)) webDo('/website/requests/${r.id}/dismiss', 'POST')">Dismiss</button>` : ''}</td></tr>`).join('')
        || '<tr><td colspan="5" class="empty-msg">Nothing waiting.</td></tr>'}</tbody></table>
    ${old.length ? `<details style="margin:8px 0;"><summary style="cursor:pointer;">Handled (${old.length})</summary><table class="stock-table" data-plain><tbody>
      ${old.map(r => `<tr><td style="width:12%;">${esc(utcLocal(r.dcre))}</td><td style="width:18%;">${esc(r.name || 'erased')}</td><td>${esc(r.model_name || r.sku)}: ${r.choices.map(esc).join(' · ')}</td>
        <td style="width:20%;">${r.quote ? `<a onclick="webOpen(${r.orh})"><b>${esc(r.quote)}</b></a>` : r.stat === 'QUOTED' ? 'quoted' : 'dismissed'}</td></tr>`).join('')}</tbody></table></details>` : ''}

    <h3 style="margin:22px 0 8px;">On the website</h3>
    <div class="web-pub">${ed && w.ready ? `<button class="act-btn${w.changed ? ' primary' : ''}" onclick="webPublish(this)">Publish now</button>` : ''}
      <span>${w.published ? `Last published ${esc(utcLocal(w.published))}.` : 'Never published.'} ${w.changed ? '<b>Something changed since: publish to show it.</b>' : w.published ? 'Up to date.' : ''}</span></div>
    ${w.warnings.map(x => `<div class="msg warn">${esc(x)}</div>`).join('')}
    <table class="stock-table" data-plain><thead><tr><th style="width:18%;">Part</th><th>Name</th><th class="num" style="width:16%;">From (${w.vat ? 'incl.' : 'excl.'} VAT)</th>
      <th class="num" style="width:10%;">Options</th><th class="num" style="width:10%;">Weeks</th></tr></thead>
      <tbody>${w.models.map(m => `<tr><td><a onclick='webPart(${esc(JSON.stringify(m.sku))})'><b>${esc(m.sku)}</b></a></td><td>${esc(m.name)}</td>
        <td class="num">${m.price === null ? 'on request' : money(m.price, w.cur)}</td><td class="num">${m.options}</td><td class="num">${m.weeks ?? '—'}</td></tr>`).join('')
        || '<tr><td colspan="5" class="empty-msg">No part is ticked yet: Parts &gt; Options &gt; Sold on the website.</td></tr>'}</tbody></table>

    <details ${WEB_CONN || (!w.ready && set) ? 'open' : ''} style="margin-top:22px;" ontoggle="WEB_CONN = this.open"><summary style="cursor:pointer;"><b>Connection</b></summary>
    ${set ? `<ol class="hint" style="font-size:14px;"><li>Make the key, then download the website files and copy the <b>freyja</b> folder to your website.</li>
        <li>Type the address of the mailbox file, save and test.</li><li>Paste freyja-block.html into your page.</li></ol>
      <div class="field-row" style="align-items:flex-end; flex-wrap:wrap;">
        <button class="act-btn" title="${w.has_key ? 'The mailbox file on the website stops working until you replace it' : ''}" onclick="${w.has_key ? 'if (armed(this)) ' : ''}webDo('/website/key', 'POST', undefined, 'New key made. Download the website files and put them on the website.')">${w.has_key ? 'New key' : 'Make the key'}</button>
        ${w.has_key ? `<button class="act-btn" onclick="webKit()">Download the website files</button>` : ''}</div>
      <div class="field-row" style="align-items:flex-end; flex-wrap:wrap; margin-top:10px;">
        <div class="field" style="min-width:46%;"><label>Address</label><input id="web-url" class="searchable" value="${esc(w.url)}" placeholder="https://www.your-site.com/freyja/freyja-mailbox.php"></div>
        <div class="field"><label>Quotations from</label><select id="web-loc" class="searchable"><option value="">pick a warehouse</option>
          ${LOC_LIST.filter(l => l.fown && ['WH', 'PL'].includes(l.type)).map(l => `<option value="${l.id}" ${l.id === w.loc_id ? 'selected' : ''}>${esc(l.full)} — ${esc(l.name)}</option>`).join('')}</select></div>
        <div class="field"><label>Collect every (min)</label><input id="web-auto" type="number" min="1" max="1440" class="searchable" style="max-width:90px;" value="${esc(w.auto)}" placeholder="by hand"></div>
        <label><input id="web-vat" type="checkbox" ${w.vat ? 'checked' : ''}> show prices with VAT</label>
        <label title="The finished bikes nobody ordered, at this warehouse. Never their number or how many. The website follows on its own when one is sold, if Freyja collects by itself."><input id="web-stock" type="checkbox" ${w.stock ? 'checked' : ''}> show what is in stock, ready now</label>
        <button class="act-btn primary" onclick="webSave()">Save</button>
        ${w.ready ? `<button class="act-btn" onclick="webDo('/website/test', 'POST', undefined, 'The website answers and accepts the key.')">Test</button>` : ''}</div>`
      : '<p class="hint">Somebody with full rights on the settings connects the website.</p>'}</details>`;
}

const webSave = () => webDo('/website', 'PUT', {
  url: document.getElementById('web-url').value.trim() || null,
  loc_id: parseInt(document.getElementById('web-loc').value, 10) || null,
  auto: parseInt(document.getElementById('web-auto').value, 10) || null,
  vat: document.getElementById('web-vat').checked, stock: document.getElementById('web-stock').checked }, 'Saved.');
const webMade = r => r.made ? ` ${r.made} quotation${r.made > 1 ? 's' : ''} made: check ${r.made > 1 ? 'them' : 'it'}, then send.` : '';
const webCollect = () => webDo('/website/collect', 'POST', undefined, r => (r.new ? `${r.new} new request${r.new > 1 ? 's' : ''}.` : 'Nothing new on the website.') + webMade(r));
async function webAuto(box) {
  const on = box.checked;
  if (!await webDo('/website/auto-quote', 'PUT', { on }, r => (on ? 'Each request becomes a draft quotation.' : 'Each request waits for your click.') + webMade(r))) box.checked = !on;
}
async function webPublish(b) {
  b.disabled = true; b.textContent = 'Publishing…';
  if (!await webDo('/website/publish', 'POST', undefined, 'Published: the website shows it now.')) { b.disabled = false; b.textContent = 'Publish now'; }
}

async function webQuote(id, b) {
  b.disabled = true;
  try {
    const r = await api(`/website/requests/${id}/quote`, 'POST');
    WEB = await api('/website');
    renderWebsite();
    if (!renderSale.prjLoaded) { renderSale.prjLoaded = true; await loadOpenProjects(); }   // else it redraws and wipes the message
    await webOpen(r.quote);
    setMsg('sal-msg', `${r.new_customer ? `New prospect ${esc(r.customer)}, a customer once the quotation is accepted` : `${esc(r.customer)} was known by this email address`}. Check it, then send it.`
      + (r.differs ? ` <b>The website showed ${num(r.shown)}, today it is ${num(r.now)}.</b>` : ''), r.differs ? 'warn' : 'ok');
  } catch (e) { b.disabled = false; setMsg('web-msg', esc(e.message), 'err'); }
}
async function webOpen(id) { await goToQuotes(); await openSale(id); }
async function webPart(sku) { await goToStockInquiry(); await selectPart(sku); switchTab('opt'); }

async function webKit() {
  try {
    const r = await fetch(`${API}/website/kit`);
    if (!r.ok) throw new Error((await r.json()).detail || `Error ${r.status}`);
    const a = Object.assign(document.createElement('a'), { href: URL.createObjectURL(await r.blob()), download: 'freyja-website.zip' });
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 5000);
  } catch (e) { setMsg('web-msg', esc(e.message), 'err'); }
}
