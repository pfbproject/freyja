// Freyja — every list table sorts, filters and counts.
//
// Nothing to call: any <table class="stock-table"> is picked up on its own,
// including the ones screens build later. Click a column header to sort
// (again to reverse), type in the box under a header to filter on that
// column, and the line under the table says "12 of 100 rows".
//
// Every such table also sits in a box that scrolls left / right when the table
// is wider than the screen, so it never spills out of its panel.
//
// Left alone: tables marked data-plain (editing grids, or a table with its own
// sorting), and any table while its rows hold input fields — reordering or
// hiding rows someone is typing into would do more harm than good.

(function () {
  const MIN_ROWS = 3;          // below this, a filter row is just clutter

  function isEditing(tbody) {
    return !!tbody.querySelector('input:not([type=checkbox]), select, textarea');
  }

  function dataRows(tbody) {
    // A single cell spanning the table is a message ("No lines yet"), not data.
    return Array.from(tbody.rows).filter(r => !(r.cells.length === 1 && r.cells[0].colSpan > 1));
  }

  function cellText(row, i, forSort) {
    const c = row.cells[i];
    if (!c) return '';
    if (forSort && c.dataset.iso) return c.dataset.iso;
    const inp = c.querySelector('input, select');
    return (inp ? inp.value : c.textContent).trim();
  }

  // Dates the server sends as 2026-11-27 are shown as 27/11/2026, like the rest
  // of the app; the cell keeps the ISO date to sort on.
  const ISO = /^(\d{4})-(\d{2})-(\d{2})$/;
  // "Nothing …" in an empty list: Freyja has a nap there.
  function napEmpty(tbody) {
    const r = tbody.rows.length === 1 ? tbody.rows[0] : null;
    const c = r && r.cells.length === 1 ? r.cells[0] : null;
    if (!c || !c.classList.contains('empty-msg') || c.querySelector('.freyja-state')) return;
    const t = c.textContent.trim();
    if (/^(Nothing|All clear|No .* yet)/.test(t) && typeof freyjaNap === 'function') c.innerHTML = freyjaNap(esc(t));
  }
  function prettyDates(tbody) {
    tbody.querySelectorAll('td').forEach(c => {
      if (c.dataset.iso || c.children.length) return;
      const t = c.textContent.trim();
      const m = ISO.exec(t);
      if (m) { c.dataset.iso = t; c.textContent = `${m[3]}/${m[2]}/${m[1]}`; }
    });
  }

  function sortKey(t) {
    if (/^\d{4}-\d{2}-\d{2}/.test(t)) return { s: t };
    const n = t.replace(/^[A-Z]{3}\s+/, '').replace(/^[€£$]\s?/, '').replace(/\s+[a-zA-Z]{1,5}$/, '')
      .replace(/%$/, '').replace(/,/g, '').trim();
    if (/^[+-]?\d+(\.\d+)?$/.test(n)) return { n: parseFloat(n) };
    return { s: t.toLowerCase() };
  }

  function compare(a, b) {
    if (a.n !== undefined && b.n !== undefined) return a.n - b.n;
    if (a.n !== undefined) return -1;
    if (b.n !== undefined) return 1;
    return a.s < b.s ? -1 : a.s > b.s ? 1 : 0;
  }

  function apply(table) {
    const st = table._tbl;
    const tbody = table.tBodies[0];
    if (!tbody || st.busy) return;
    st.busy = true;
    try {
      const editing = isEditing(tbody);
      prettyDates(tbody);
      napEmpty(tbody);
      const rows = dataRows(tbody);
      const show = !editing && rows.length >= MIN_ROWS;
      st.filterRow.style.display = show || st.filters.some(f => f.value) ? '' : 'none';
      if (editing) { st.count.textContent = ''; return; }
      // Sort
      if (st.col !== null) {
        const keyed = rows.map((r, idx) => ({ r, idx, k: sortKey(cellText(r, st.col, true)) }));
        keyed.sort((a, b) => compare(a.k, b.k) * st.dir || a.idx - b.idx);
        const same = keyed.every((x, i) => x.r === rows[i]);
        if (!same) keyed.forEach(x => tbody.appendChild(x.r));
      }
      // Filter
      const want = st.filters.map(f => f.value.trim().toLowerCase());
      let shown = 0;
      rows.forEach(r => {
        const ok = want.every((w, i) => !w || cellText(r, st.colOf[i]).toLowerCase().includes(w));
        r.style.display = ok ? '' : 'none';
        if (ok) shown++;
      });
      st.count.textContent = rows.length >= MIN_ROWS || want.some(Boolean)
        ? (shown === rows.length ? `${rows.length} rows` : `${shown} of ${rows.length} rows`) : '';
      st.heads.forEach((h, i) => {
        const a = h.querySelector('.tbl-arrow');
        if (a) a.textContent = st.col === st.colOf[i] ? (st.dir > 0 ? ' ▲' : ' ▼') : '';
      });
    } finally {
      st.busy = false;
    }
  }

  function enhance(table) {
    if (table._tbl || table.hasAttribute('data-plain') || !table.tHead || !table.tBodies[0]) return;
    const headRow = table.tHead.rows[0];
    if (!headRow) return;
    // A table that already sorts itself keeps its own behaviour.
    if (headRow.querySelector('[onclick]')) return;
    const heads = Array.from(headRow.cells);
    const st = { col: null, dir: 1, heads, filters: [], colOf: [], busy: false };
    table._tbl = st;

    let ci = 0;
    const fr = document.createElement('tr');
    fr.className = 'tbl-filter-row';
    heads.forEach((h, i) => {
      st.colOf[i] = ci;
      ci += h.colSpan || 1;
      const td = document.createElement('th');
      td.colSpan = h.colSpan || 1;
      if (h.textContent.trim()) {
        const inp = document.createElement('input');
        inp.className = 'tbl-filter';
        inp.placeholder = 'filter';
        inp.addEventListener('input', () => apply(table));
        inp.addEventListener('click', e => e.stopPropagation());
        td.appendChild(inp);
        st.filters.push(inp);
      } else {
        st.filters.push({ value: '' });
      }
      fr.appendChild(td);
      if (h.textContent.trim()) {
        h.classList.add('tbl-sortable');
        const arrow = document.createElement('span');
        arrow.className = 'tbl-arrow';
        h.appendChild(arrow);
        h.addEventListener('click', () => {
          if (isEditing(table.tBodies[0])) return;
          const c = st.colOf[i];
          st.dir = st.col === c ? -st.dir : 1;
          st.col = c;
          apply(table);
        });
      }
    });
    table.tHead.appendChild(fr);
    st.filterRow = fr;
    st.count = document.createElement('div');
    st.count.className = 'tbl-count';
    const box = table.parentElement && table.parentElement.classList.contains('tbl-scroll') ? table.parentElement : table;
    box.insertAdjacentElement('afterend', st.count);

    new MutationObserver(() => { if (!st.busy) apply(table); })
      .observe(table.tBodies[0], { childList: true });
    apply(table);
  }

  function wrap(table) {
    const p = table.parentElement;
    if (!p || table._wrapped || p.classList.contains('tbl-scroll')) return;
    table._wrapped = true;
    const ox = getComputedStyle(p).overflowX;
    if ((ox === 'auto' || ox === 'scroll') && p.children.length === 1) return;   // already scrolls
    const box = document.createElement('div');
    box.className = 'tbl-scroll';
    p.insertBefore(box, table);
    box.appendChild(table);
  }

  function scan(root) {
    // any empty list, enhanced or not
    const tb = root.closest ? root.closest('tbody') : null;
    if (tb) napEmpty(tb);
    if (root.querySelectorAll) root.querySelectorAll('tbody').forEach(napEmpty);
    const all = root.querySelectorAll ? Array.from(root.querySelectorAll('table.stock-table')) : [];
    if (root.matches && root.matches('table.stock-table')) all.push(root);
    all.forEach(t => { wrap(t); enhance(t); });
  }

  document.addEventListener('DOMContentLoaded', () => {
    scan(document);
    new MutationObserver(muts => muts.forEach(m => m.addedNodes.forEach(n => n.nodeType === 1 && scan(n))))
      .observe(document.body, { childList: true, subtree: true });
  });
})();
