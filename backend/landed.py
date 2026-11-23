"""Freyja — landed cost corrections.

A receipt enters stock at price x supplier coefficient: an estimate, because
freight, customs and fees are invoiced later. When those cost invoices are
allocated to the receipt, the estimate is replaced by what really happened:

    correction = actual costs allocated - estimated costs in the receipt value
    estimated  = qty x (unit value at receipt - PO price x exchange rate)

The correction is split by what became of the goods received:
  * still on hand  -> the weighted average cost of the part at that location
                      is revalued (row in cva with dlv empty);
  * already sold   -> spread over the deliveries that took them, newest first,
                      so their cost and margin become the real ones (cva rows
                      pointing at the delivery line).

It is incremental: mvl.cadj keeps the correction already applied, so adding a
second cost invoice, or deleting one, only posts the difference. Nothing here
is ever edited afterwards — every change is a new cva row, so the history of
why a cost moved is kept.
"""
from datetime import date


def _receipt(conn, mvl_id):
    return conn.execute(
        """SELECT ml.id, ml.sku, ml.qty, ml.val, COALESCE(ml.cadj, 0) AS cadj, ml.fcan,
                  m.loc, m.ddoc, COALESCE(m.rate, 1) AS rate, m.type,
                  o.price AS po_price, h.own
           FROM mvl ml JOIN mvh m ON m.id = ml.mvh
           LEFT JOIN orl o ON o.id = ml.orl LEFT JOIN orh h ON h.id = o.orh
           WHERE ml.id = ?""", (mvl_id,)).fetchone()


def estimated_costs(r):
    """What the coefficient assumed for this receipt line (location currency)."""
    if r["po_price"] is None or r["val"] is None:
        return 0.0
    return round(r["qty"] * (r["val"] - r["po_price"] * r["rate"]), 2)


def price_variance(conn, mvl_id, r=None):
    """(invoiced price - PO price) x invoiced qty over the matched (M) or
    approved (A) supplier invoices of a receipt line, in the location currency.
    A blocked invoice changes nothing until it is approved."""
    r = r or _receipt(conn, mvl_id)
    if r is None or r["po_price"] is None:
        return 0.0
    v = conn.execute("""SELECT COALESCE(SUM(x.qty * (x.price - ?)), 0) FROM inl x JOIN inh i ON i.id = x.inh
                         WHERE x.mvl = ? AND i.type = 'SI' AND i.mst IN ('M','A')""",
                     (r["po_price"], mvl_id)).fetchone()[0]
    return round(v * r["rate"], 2)


def recompute(conn, mvl_id, note=None):
    """Bring one receipt line's correction in line with the costs allocated to it now."""
    r = _receipt(conn, mvl_id)
    if not r or r["type"] != "RS" or r["fcan"] or r["own"] is None:
        return 0.0
    actual = conn.execute("SELECT COALESCE(SUM(amt), 0) FROM coa WHERE mvl = ?", (mvl_id,)).fetchone()[0]
    # No real cost yet: the estimate stands.
    target = round(actual - estimated_costs(r), 2) if actual else 0.0
    # The supplier's real price: what a matched or approved invoice charged
    # above / below the PO price, in the location currency.
    target = round(target + price_variance(conn, mvl_id, r), 2)
    incr = round(target - r["cadj"], 2)
    if abs(incr) < 0.005:
        return 0.0
    today = date.today().isoformat()
    q = r["qty"]
    onhand = conn.execute("SELECT COALESCE(SUM(qty), 0) FROM stk WHERE sku = ? AND own = ? AND loc = ?",
                          (r["sku"], r["own"], r["loc"])).fetchone()[0]
    in_stock = max(0.0, min(onhand, q))
    stock_part = round(incr * in_stock / q, 2) if q else 0.0
    sold_part = round(incr - stock_part, 2)

    if stock_part and onhand > 0:
        tot = conn.execute("SELECT SUM(qty * val) FROM stk WHERE sku = ? AND own = ? AND loc = ?",
                           (r["sku"], r["own"], r["loc"])).fetchone()[0] or 0
        new_val = (tot + stock_part) / onhand
        conn.execute("UPDATE stk SET val = ? WHERE sku = ? AND own = ? AND loc = ?",
                     (round(new_val, 6), r["sku"], r["own"], r["loc"]))
        conn.execute("INSERT INTO cva (rcv, dlv, amt, ddoc, note) VALUES (?, NULL, ?, ?, ?)",
                     (mvl_id, stock_part, today, note or f"stock on hand ({in_stock:g}) revalued"))

    if sold_part:
        # The deliveries that took the goods received, newest first, up to the
        # quantity that has left the shelf since.
        left = q - in_stock
        dls = conn.execute(
            """SELECT ml.id, ml.qty FROM mvl ml JOIN mvh m ON m.id = ml.mvh AND m.type = 'DC'
               JOIN orl o ON o.id = ml.orl JOIN orh h ON h.id = o.orh
               WHERE ml.sku = ? AND m.loc = ? AND h.own = ? AND ml.fcan = 0 AND m.ddoc >= ?
               ORDER BY m.ddoc DESC, ml.id DESC""", (r["sku"], r["loc"], r["own"], r["ddoc"])).fetchall()
        take = []
        for d in dls:
            if left <= 1e-9:
                break
            t = min(d["qty"], left)
            take.append((d["id"], t))
            left -= t
        sold_q = q - in_stock
        amts = [round(sold_part * t / sold_q, 2) for _, t in take]
        if take and left <= 1e-9:
            amts[-1] = round(amts[-1] + sold_part - sum(amts), 2)   # the cents add back up
        posted = 0.0
        for (dl, t), amt in zip(take, amts):
            posted += amt
            conn.execute("INSERT INTO cva (rcv, dlv, amt, ddoc, note) VALUES (?, ?, ?, ?, ?)",
                         (mvl_id, dl, amt, today, note or f"{t:g} delivered before the real costs arrived"))
        rest = round(sold_part - posted, 2)
        if rest:
            # Left by another way (adjustment, transfer): kept on record, not on a margin.
            conn.execute("INSERT INTO cva (rcv, dlv, amt, ddoc, note) VALUES (?, NULL, ?, ?, ?)",
                         (mvl_id, rest, today, "left the location without a delivery (adjustment / transfer)"))
    conn.execute("UPDATE mvl SET cadj = ? WHERE id = ?", (target, mvl_id))
    return incr


def recompute_all(conn):
    """Every receipt line with allocated costs, or a correction to undo. Safe to
    run any time: a line already right posts nothing."""
    ids = [r[0] for r in conn.execute(
        "SELECT DISTINCT ml.id FROM mvl ml JOIN mvh m ON m.id = ml.mvh AND m.type = 'RS' "
        "WHERE ml.id IN (SELECT mvl FROM coa) OR COALESCE(ml.cadj, 0) <> 0 "
        "OR ml.id IN (SELECT x.mvl FROM inl x JOIN inh i ON i.id = x.inh AND i.type = 'SI' AND i.mst IN ('M','A'))")]
    for i in ids:
        recompute(conn, i)


def delivery_adjustment(conn, dlv_id):
    """Total correction on one delivery line (location currency)."""
    return conn.execute("SELECT COALESCE(SUM(amt), 0) FROM cva WHERE dlv = ?", (dlv_id,)).fetchone()[0]
