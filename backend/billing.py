"""Freyja — customer invoices (CU) and credit notes (CC).

An invoice is made from deliveries — one, or several of the same customer
(even from several orders, as long as currency, VAT regime and our company
are the same). Each invoice line points to the delivery line it bills, so a
delivery is never invoiced twice. With the goods come the fees of those orders
not yet invoiced, and their discount lines (a % discount follows the goods of
each invoice; a fixed discount goes on the first invoice). An order of fees
only (a service) is invoiced from the order.

A replacement sent for a damaged part (exchange) is never invoiced: the
customer already paid for the part it replaces.

A credit note comes from two places:
  * goods coming back for good after they were invoiced (return reason wrong
    part / refund): the returned quantity is credited at the price it was
    invoiced at — created on its own when the return is posted;
  * an invoice that was wrong: "credit this invoice" reverses all of it, and
    the order lines become invoiceable again.
Invoices are never deleted: numbers stay sequential, a mistake is corrected
by a credit note, as an accountant expects.

All amounts are excluding VAT on the lines; VAT is worked out per rate on the
document, a document discount spread over the rates (same rule as the order).
"""
from datetime import date, timedelta
from typing import List, Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel
from core import begin_write

import auth
import numbering
import partyspec
import units

router = APIRouter()
_get_conn = None


def init(get_conn):
    global _get_conn
    _get_conn = get_conn


def conn_():
    return _get_conn()


def _r2(v):
    return round(v + 0.0, 2)


def _so(conn, so_id):
    h = conn.execute("SELECT * FROM orh WHERE id = ? AND type = 'SO'", (so_id,)).fetchone()
    if not h:
        raise HTTPException(404, "Sales order not found")
    return h


def _net(price, disc):
    return (price or 0) * (1 - (disc or 0) / 100)


def _invoiced_qty(conn, orl_id):
    return conn.execute(
        "SELECT COALESCE(SUM(CASE WHEN h.type = 'CU' THEN x.qty ELSE -x.qty END), 0) FROM inl x "
        "JOIN inh h ON h.id = x.inh AND h.type IN ('CU','CC') WHERE x.orl = ?", (orl_id,)).fetchone()[0]


def _invoiced_amt(conn, orl_id):
    """Net amount of an order line on invoices minus credit notes (a discount: negative)."""
    return _r2(conn.execute(
        "SELECT COALESCE(SUM(CASE WHEN h.type = 'CU' THEN x.amt ELSE -x.amt END), 0) FROM inl x "
        "JOIN inh h ON h.id = x.inh AND h.type IN ('CU','CC') WHERE x.orl = ?", (orl_id,)).fetchone()[0])


def _goods_invoiced(conn, so_id):
    """Net amount of the part lines of an order on invoices minus credit notes."""
    return conn.execute(
        "SELECT COALESCE(SUM(CASE WHEN h.type = 'CU' THEN x.amt ELSE -x.amt END), 0) FROM inl x "
        "JOIN inh h ON h.id = x.inh AND h.type IN ('CU','CC') JOIN orl l ON l.id = x.orl "
        "WHERE l.orh = ? AND l.ltyp = 'P'", (so_id,)).fetchone()[0]


def pending(conn, so_id):
    """What the order still has to invoice (> 0) and to credit, line by line."""
    h = _so(conn, so_id)
    inv, cred = [], []
    lines = conn.execute("SELECT l.*, CASE WHEN p.mdl IS NOT NULL AND p.des IS NOT NULL THEN p.name || ' — ' || p.des ELSE p.name END AS part_name FROM orl l LEFT JOIN par p ON p.sku = l.sku "
                         "WHERE l.orh = ? ORDER BY l.line", (so_id,)).fetchall()
    for l in lines:
        if l["ltyp"] == "P":
            v = conn.execute("SELECT qty_to_inv FROM v_so_line WHERE id = ?", (l["id"],)).fetchone()
            q = round(v[0], units.QDEC) if v else 0
            row = {"orl": l["id"], "line": l["line"], "ltyp": "P", "sku": l["sku"], "txt": l["part_name"],
                   "price": l["price"], "disc": l["disc"], "vrat": l["vrat"]}
            if q > 1e-9:
                inv.append(row | {"qty": q, "amt": _r2(q * _net(l["price"], l["disc"]))})
            elif q < -1e-9:
                cred.append(row | {"qty": -q, "amt": _r2(-q * _net(l["price"], l["disc"]))})
        elif l["ltyp"] == "F":
            q = round(l["qty"] - _invoiced_qty(conn, l["id"]), units.QDEC)
            if q > 1e-9:
                inv.append({"orl": l["id"], "line": l["line"], "ltyp": "F", "sku": None, "txt": l["txt"],
                            "price": l["price"], "disc": l["disc"], "vrat": l["vrat"], "qty": q,
                            "amt": _r2(q * _net(l["price"], l["disc"]))})
    # Discount lines: a % follows the goods of the document, a fixed amount
    # goes once, on the first invoice. Goods coming back take their share of a
    # fixed discount with them: half the goods returned, half the discount.
    for docs in (inv, cred):
        goods = sum(x["amt"] for x in docs)
        if not docs:
            continue
        for l in lines:
            if l["ltyp"] != "D":
                continue
            if l["dpct"] is not None:
                amt = -_r2(goods * l["dpct"] / 100)
            elif docs is inv and abs(_invoiced_amt(conn, l["id"])) < 0.005:
                amt = _r2(l["price"] or 0)
            elif docs is cred:
                base = _goods_invoiced(conn, so_id)
                amt = _r2(_invoiced_amt(conn, l["id"]) * min(goods / base, 1)) if base > 0.005 else 0
            else:
                continue
            if amt:
                docs.append({"orl": l["id"], "line": l["line"], "ltyp": "D", "sku": None, "txt": l["txt"],
                             "price": amt, "disc": None, "vrat": None, "qty": 1, "amt": amt})
    return h, inv, cred


def _create(conn, request, h, typ, rows, src=None, rmv=None, note=None):
    """h: the order (or a dict with id = order or None, trd, own, cref, cur)."""
    ddoc = date.today()
    ddue = partyspec.due_date(conn, h["trd"], ddoc)      # payment terms of the customer
    net = _r2(sum(r["amt"] for r in rows))
    inh_id = conn.execute(
        "INSERT INTO inh (num, type, trd, own, ref, ddoc, ddue, cur, amt, note, cre, orh, src, rmv) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (numbering.next_number(conn, typ), typ, h["trd"], h["own"], h["cref"], ddoc.isoformat(),
         ddue.isoformat() if typ == "CU" else None, h["cur"], net, note, auth.me_id(request), h["id"], src, rmv)
    ).lastrowid
    import files
    files.queue(request, "INV", inh_id)        # its PDF is stored once the request succeeds
    for n, r in enumerate(rows, start=1):
        conn.execute(
            "INSERT INTO inl (inh, line, sku, qty, price, amt, orl, ltyp, txt, disc, vrat, mvl) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (inh_id, n, r["sku"], r["qty"], r["price"], r["amt"], r["orl"], r["ltyp"], r["txt"], r["disc"],
             r["vrat"], r.get("mvl")))
    return inh_id

# ═════════════════════════════ Invoicing deliveries ═════════════════════════════

def _inv_by_mvl(conn, mvl_id):
    return conn.execute(
        "SELECT COALESCE(SUM(CASE WHEN h.type = 'CU' THEN x.qty ELSE -x.qty END), 0) FROM inl x "
        "JOIN inh h ON h.id = x.inh AND h.type IN ('CU','CC') WHERE x.mvl = ?", (mvl_id,)).fetchone()[0]


def _alloc(conn, orl_id, qty_to_inv):
    """Spread what an order line still has to invoice over its delivery lines
    not invoiced yet, the latest first (the older ones were invoiced first).
    Replacements (exchange) are left out: they are free."""
    out, left = {}, qty_to_inv
    for m in conn.execute(
            "SELECT m.id, m.qty FROM mvl m JOIN mvh h ON h.id = m.mvh "
            "WHERE m.orl = ? AND h.type = 'DC' AND h.lnk IS NULL AND m.fcan = 0 "
            "ORDER BY h.ddoc DESC, h.id DESC, m.id DESC", (orl_id,)).fetchall():
        if left <= 1e-9:
            break
        q = round(min(left, m["qty"] - _inv_by_mvl(conn, m["id"])), units.QDEC)
        if q > 1e-9:
            out[m["id"]] = q
            left = round(left - q, units.QDEC)
    return out


def pending_mvl(conn, trd_id=None, so_id=None):
    """{delivery line: quantity still to invoice}."""
    sql, params = "SELECT id, qty_to_inv FROM v_so_line WHERE qty_to_inv > 0.000001", []
    if trd_id:
        sql += " AND trd = ?"; params.append(trd_id)
    if so_id:
        sql += " AND so = ?"; params.append(so_id)
    out = {}
    for r in conn.execute(sql, params).fetchall():
        out.update(_alloc(conn, r["id"], r["qty_to_inv"]))
    return out


def deliveries_pending(conn, trd_id=None):
    """The deliveries with something left to invoice, with the amount."""
    pend = pending_mvl(conn, trd_id)
    if not pend:
        return []
    ids = list(pend)
    rows = conn.execute(
        f"""SELECT m.id AS mvl, m.mvh, h.num, h.ddoc, t.code AS trd_code, t.name AS trd_name,
                   COALESCE(t.cst, 'G') AS cst, o.num AS so_num, o.cur, COALESCE(o.vreg, 'DOM') AS vreg,
                   l.price, l.disc
            FROM mvl m JOIN mvh h ON h.id = m.mvh JOIN trd t ON t.id = h.trd
            JOIN orl l ON l.id = m.orl JOIN orh o ON o.id = l.orh
            WHERE m.id IN ({','.join('?' * len(ids))}) ORDER BY h.ddoc, h.id, m.line""", ids).fetchall()
    out = {}
    for r in rows:
        d = out.setdefault(r["mvh"], {"id": r["mvh"], "num": r["num"], "ddoc": r["ddoc"], "trd_code": r["trd_code"],
                                      "trd_name": r["trd_name"], "cst": r["cst"], "cur": r["cur"],
                                      "vreg": r["vreg"], "orders": [], "nlines": 0, "amount": 0.0})
        if r["so_num"] not in d["orders"]:
            d["orders"].append(r["so_num"])
        d["nlines"] += 1
        d["amount"] += pend[r["mvl"]] * _net(r["price"], r["disc"])
    for d in out.values():
        d["amount"] = _r2(d["amount"])
    return list(out.values())


def _order_extras(conn, o, goods):
    """Fees not invoiced yet and discount lines of one order, for an invoice
    carrying `goods` (excl. VAT) of that order."""
    rows = []
    lines = conn.execute("SELECT * FROM orl WHERE orh = ? ORDER BY line", (o["id"],)).fetchall()
    for l in lines:
        if l["ltyp"] == "F":
            q = round(l["qty"] - _invoiced_qty(conn, l["id"]), units.QDEC)
            if q > 1e-9:
                rows.append({"orl": l["id"], "ltyp": "F", "sku": None, "txt": l["txt"], "price": l["price"],
                             "disc": l["disc"], "vrat": l["vrat"], "qty": q,
                             "amt": _r2(q * _net(l["price"], l["disc"]))})
    base = goods + sum(r["amt"] for r in rows)
    for l in lines:
        if l["ltyp"] != "D":
            continue
        if l["dpct"] is not None:
            amt = -_r2(base * l["dpct"] / 100)
        elif abs(_invoiced_amt(conn, l["id"])) < 0.005:
            amt = _r2(l["price"] or 0)
        else:
            continue
        if amt:
            rows.append({"orl": l["id"], "ltyp": "D", "sku": None, "txt": l["txt"], "price": amt,
                         "disc": None, "vrat": None, "qty": 1, "amt": amt})
    return rows


def _check_same(orders):
    first = orders[0]
    for o in orders[1:]:
        for k, what in (("trd", "customer"), ("own", "company"), ("cur", "currency")):
            if o[k] != first[k]:
                raise HTTPException(400, f"{first['num']} and {o['num']} have a different {what} — "
                                         "they cannot go on the same invoice")
        if (o["vreg"] or "DOM") != (first["vreg"] or "DOM"):
            raise HTTPException(400, f"{first['num']} and {o['num']} have a different VAT regime — "
                                     "they cannot go on the same invoice")


def _check_vatn(conn, o):
    if (o["vreg"] or "DOM") == "EU":
        t = conn.execute("SELECT vatn FROM trd WHERE id = ?", (o["trd"],)).fetchone()
        if not t or not (t["vatn"] or "").strip():
            raise HTTPException(400, "EU reverse charge needs the customer's VAT number on the invoice")


def _header(orders):
    refs = []
    for o in orders:
        if o["cref"] and o["cref"] not in refs:
            refs.append(o["cref"])
    f = orders[0]
    return {"id": f["id"] if len(orders) == 1 else None, "trd": f["trd"], "own": f["own"],
            "cref": ", ".join(refs) or None, "cur": f["cur"]}


def invoice_deliveries(conn, request, mvh_ids, so_id=None):
    """One invoice for the deliveries given (only the lines of so_id if given)."""
    mvh_ids = sorted(set(int(i) for i in mvh_ids))
    if not mvh_ids:
        raise HTTPException(400, "Pick at least one delivery")
    heads = conn.execute(f"SELECT id, num, type, trd, lnk FROM mvh WHERE id IN ({','.join('?' * len(mvh_ids))})",
                         mvh_ids).fetchall()
    if len(heads) != len(mvh_ids) or any(h["type"] != "DC" for h in heads):
        raise HTTPException(404, "Only deliveries (DL) can be invoiced")
    if len({h["trd"] for h in heads}) > 1:
        raise HTTPException(400, "The deliveries are for different customers — one invoice per customer")
    pend = pending_mvl(conn, heads[0]["trd"], so_id)
    lines = conn.execute(
        f"""SELECT m.id AS mvl, m.orl, m.sku, h.num AS dl_num, l.orh, l.price, l.disc, l.vrat, 
                   CASE WHEN p.mdl IS NOT NULL AND p.des IS NOT NULL THEN p.name || ' — ' || p.des ELSE p.name END AS part_name
            FROM mvl m JOIN mvh h ON h.id = m.mvh JOIN orl l ON l.id = m.orl LEFT JOIN par p ON p.sku = m.sku
            WHERE m.mvh IN ({','.join('?' * len(mvh_ids))}) ORDER BY l.orh, h.ddoc, h.id, m.line""",
        mvh_ids).fetchall()
    goods = [l for l in lines if pend.get(l["mvl"], 0) > 1e-9]
    if not goods:
        nums = ", ".join(h["num"] for h in heads)
        if any(h["lnk"] for h in heads):
            raise HTTPException(400, f"Nothing to invoice on {nums} — a replacement for a damaged part is not invoiced")
        raise HTTPException(400, f"Nothing left to invoice on {nums}")
    order_ids = []
    for l in goods:
        if l["orh"] not in order_ids:
            order_ids.append(l["orh"])
    orders = [conn.execute("SELECT * FROM orh WHERE id = ?", (i,)).fetchone() for i in order_ids]
    _check_same(orders)
    _check_vatn(conn, orders[0])
    rows = []
    for o in orders:
        mine = []
        for l in goods:
            if l["orh"] != o["id"]:
                continue
            q = pend[l["mvl"]]
            mine.append({"orl": l["orl"], "mvl": l["mvl"], "ltyp": "P", "sku": l["sku"], "txt": l["part_name"],
                         "price": l["price"], "disc": l["disc"], "vrat": l["vrat"], "qty": q,
                         "amt": _r2(q * _net(l["price"], l["disc"]))})
        rows += mine + _order_extras(conn, o, sum(r["amt"] for r in mine))
    return _create(conn, request, _header(orders), "CU", rows)


def credit_due(conn, so_id, request, rmv=None):
    """Credit note for what came back after being invoiced. None when nothing
    was invoiced (the next invoice is simply smaller)."""
    h, _, cred = pending(conn, so_id)
    goods = [r for r in cred if r["ltyp"] == "P"]
    if not goods:
        return None
    inh_id = _create(conn, request, h, "CC", cred, rmv=rmv, note="Goods returned")
    return full(conn, inh_id)


def full(conn, inh_id):
    import sales
    h = conn.execute(
        """SELECT i.*, t.code AS trd_code, t.name AS trd_name, t.vatn AS trd_vatn, t.mail AS trd_mail,
                  o.code AS own_code, o.name AS own_name, s.cref AS so_cref,
                  COALESCE(s.num, (SELECT GROUP_CONCAT(num, ', ') FROM (SELECT DISTINCT so.num FROM inl x
                      JOIN orl l ON l.id = x.orl JOIN orh so ON so.id = l.orh WHERE x.inh = i.id ORDER BY so.num))) AS so_num,
                  COALESCE(s.vreg, (SELECT so.vreg FROM inl x JOIN orl l ON l.id = x.orl
                      JOIN orh so ON so.id = l.orh WHERE x.inh = i.id LIMIT 1)) AS vreg,
                  (SELECT GROUP_CONCAT(num, ', ') FROM (SELECT DISTINCT dm.num FROM inl x JOIN mvl ml ON ml.id = x.mvl
                      JOIN mvh dm ON dm.id = ml.mvh WHERE x.inh = i.id ORDER BY dm.num)) AS dl_nums,
                  sr.num AS src_num, m.num AS rmv_num, u.code AS cre_code, pu.code AS pusr_code,
                  (SELECT GROUP_CONCAT(num, ', ') FROM inh c WHERE c.src = i.id) AS credited_by
           FROM inh i JOIN trd t ON t.id = i.trd LEFT JOIN trd o ON o.id = i.own
           LEFT JOIN orh s ON s.id = i.orh LEFT JOIN inh sr ON sr.id = i.src
           LEFT JOIN mvh m ON m.id = i.rmv LEFT JOIN usr u ON u.id = i.cre LEFT JOIN usr pu ON pu.id = i.pusr
           WHERE i.id = ? AND i.type IN ('CU','CC')""", (inh_id,)).fetchone()
    if not h:
        raise HTTPException(404, "Customer invoice not found")
    d = dict(h)
    d["vreg"] = d["vreg"] or "DOM"
    d["lines"] = []
    for r in conn.execute("SELECT x.*, p.uni, dm.num AS dl_num, so.num AS so_num, ol.kit, ol.kx, ol.orh AS so_id FROM inl x "
                          "LEFT JOIN par p ON p.sku = x.sku LEFT JOIN mvl ml ON ml.id = x.mvl "
                          "LEFT JOIN mvh dm ON dm.id = ml.mvh LEFT JOIN orl ol ON ol.id = x.orl "
                          "LEFT JOIN orh so ON so.id = ol.orh WHERE x.inh = ? ORDER BY x.line", (inh_id,)):
        ln = dict(r)
        ln["amount"] = ln["amt"]
        ln["net"] = _net(ln["price"], ln["disc"]) if ln["ltyp"] in ("P", "F") else None
        d["lines"].append(ln)
    d.update(sales.vat_summary(d["lines"]))
    return d


# ═════════════════════════════ Endpoints ═════════════════════════════

@router.get("/api/sales/{so_id}/billing")
def billing_preview(so_id: int):
    conn = conn_()
    try:
        h, inv, cred = pending(conn, so_id)
        docs = [dict(r) for r in conn.execute(
            "SELECT id, num, type, ddoc, amt FROM inh i WHERE type IN ('CU','CC') AND (orh = ? OR EXISTS ("
            "SELECT 1 FROM inl x JOIN orl l ON l.id = x.orl WHERE x.inh = i.id AND l.orh = ?)) ORDER BY id",
            (so_id, so_id))]
        dls = {}
        for m in pending_mvl(conn, so_id=so_id):
            r = conn.execute("SELECT h.id, h.num FROM mvl m JOIN mvh h ON h.id = m.mvh WHERE m.id = ?", (m,)).fetchone()
            dls[r["id"]] = r["num"]
        has_parts = conn.execute("SELECT 1 FROM orl WHERE orh = ? AND ltyp = 'P'", (so_id,)).fetchone() is not None
        return {"to_invoice": inv, "to_credit": cred, "docs": docs,
                "deliveries": [{"id": k, "num": v} for k, v in sorted(dls.items())],
                "fees_only": _fees_invoiceable(conn, h, has_parts) and not dls,
                "total_to_invoice": _r2(sum(r["amt"] for r in inv)),
                "total_to_credit": _r2(sum(r["amt"] for r in cred))}
    finally:
        conn.close()


def _fees_invoiceable(conn, h, has_parts):
    """Fees go with the goods. On their own only for an order of fees only
    (a service), or when goods of the order were already invoiced."""
    if h["stat"] in ("DRAFT", "CANCELLED"):
        return False
    if not any(r["ltyp"] == "F" for r in _order_extras(conn, h, 0)):
        return False
    if not has_parts:
        return True
    return conn.execute("SELECT 1 FROM v_so_line WHERE so = ? AND qty_inv > 0", (h["id"],)).fetchone() is not None


@router.post("/api/sales/{so_id}/invoice", status_code=201)
def invoice_order(so_id: int, request: Request):
    """From the order: its deliveries not invoiced yet (only its own lines),
    or its fees when there is nothing to deliver."""
    conn = begin_write(conn_())
    try:
        h = _so(conn, so_id)
        if h["stat"] in ("DRAFT", "CANCELLED"):
            raise HTTPException(400, f"{h['num']} is {h['stat']} — confirm and deliver it first")
        mvh_ids = {r[0] for r in conn.execute(
            f"SELECT DISTINCT mvh FROM mvl WHERE id IN ({','.join('?' * len(p))})", list(p))} \
            if (p := pending_mvl(conn, so_id=so_id)) else set()
        if mvh_ids:
            inh_id = invoice_deliveries(conn, request, mvh_ids, so_id=so_id)
        else:
            has_parts = conn.execute("SELECT 1 FROM orl WHERE orh = ? AND ltyp = 'P'", (so_id,)).fetchone()
            if not _fees_invoiceable(conn, h, has_parts):
                raise HTTPException(400, f"Nothing to invoice on {h['num']} — deliver first")
            _check_vatn(conn, h)
            inh_id = _create(conn, request, h, "CU", _order_extras(conn, h, 0))
        conn.commit()
        return full(conn, inh_id)
    finally:
        conn.close()


class DeliveriesIn(BaseModel):
    ids: List[int]


@router.get("/api/deliveries-to-invoice")
def deliveries_to_invoice(customer: Optional[str] = None):
    conn = conn_()
    try:
        trd_id = None
        if customer:
            t = conn.execute("SELECT id FROM trd WHERE code = ?", (customer.strip().upper(),)).fetchone()
            if not t:
                return []
            trd_id = t["id"]
        return deliveries_pending(conn, trd_id)
    finally:
        conn.close()


@router.post("/api/deliveries/invoice", status_code=201)
def invoice_delivery_list(body: DeliveriesIn, request: Request):
    """One invoice for one or several deliveries of the same customer."""
    conn = begin_write(conn_())
    try:
        inh_id = invoice_deliveries(conn, request, body.ids)
        conn.commit()
        return full(conn, inh_id)
    finally:
        conn.close()


@router.post("/api/sales/{so_id}/credit", status_code=201)
def credit_order(so_id: int, request: Request):
    conn = begin_write(conn_())
    try:
        cc = credit_due(conn, so_id, request)
        if not cc:
            raise HTTPException(400, "Nothing to credit on this order")
        conn.commit()
        return cc
    finally:
        conn.close()


@router.post("/api/customer-invoices/{inh_id}/credit", status_code=201)
def credit_invoice(inh_id: int, request: Request):
    """Reverse an invoice: same lines on a credit note, and the order lines are
    invoiceable again. What was already credited (goods returned) is left out,
    so an invoice is never credited for more than it was."""
    conn = begin_write(conn_())
    try:
        i = conn.execute("SELECT * FROM inh WHERE id = ?", (inh_id,)).fetchone()
        if not i or i["type"] != "CU":
            raise HTTPException(404, "Only a customer invoice can be credited")
        if conn.execute("SELECT 1 FROM inh WHERE src = ?", (inh_id,)).fetchone():
            raise HTTPException(400, f"{i['num']} has already been credited")
        h = {"id": i["orh"], "trd": i["trd"], "own": i["own"], "cref": i["ref"], "cur": i["cur"]}
        rows = [dict(r) for r in conn.execute(
            "SELECT orl, mvl, ltyp, sku, txt, price, disc, vrat, qty, amt FROM inl WHERE inh = ? ORDER BY line",
            (inh_id,))]
        left, keep, less = {}, [], False
        for r in rows:
            o = r["orl"]
            if o is None:
                keep.append(r)
                continue
            if r["ltyp"] == "D":                       # a discount is followed by its amount
                have = left.setdefault(o, _invoiced_amt(conn, o))
                amt = r["amt"] if abs(r["amt"]) <= abs(have) + 0.005 else have
                left[o] = _r2(have - amt)
                if abs(amt) < 0.005:
                    less = True
                    continue
                if amt != r["amt"]:
                    less = True
                    r = r | {"amt": amt, "price": amt}
            else:                                      # parts and fees by their quantity
                have = left.setdefault(o, round(_invoiced_qty(conn, o), units.QDEC))
                q = round(min(r["qty"], max(have, 0)), units.QDEC)
                left[o] = round(have - q, units.QDEC)
                if q <= 1e-9:
                    less = True
                    continue
                if q < r["qty"] - 1e-9:
                    less = True
                    r = r | {"qty": q, "amt": _r2(q * _net(r["price"], r["disc"]))}
            keep.append(r)
        if not keep:
            raise HTTPException(400, f"Everything on {i['num']} has already been credited")
        cc = _create(conn, request, h, "CC", keep, src=inh_id,
                     note=f"Cancels what was left of invoice {i['num']}" if less else f"Cancels invoice {i['num']}")
        conn.commit()
        return full(conn, cc)
    finally:
        conn.close()


@router.get("/api/customer-invoices")
def list_customer_invoices(type: Optional[str] = None, customer: Optional[str] = None,
                           so: Optional[int] = None, paid: Optional[str] = None, limit: int = 200):
    conn = conn_()
    try:
        sql = """SELECT i.id, i.num, i.type, i.ddoc, i.ddue, i.cur, i.amt, i.fpay, i.dpay, i.pref,
                        t.code AS trd_code, t.name AS trd_name, COALESCE(t.cst, 'G') AS cst,
                        COALESCE(s.num, (SELECT GROUP_CONCAT(num, ', ') FROM (SELECT DISTINCT so.num FROM inl x
                            JOIN orl l ON l.id = x.orl JOIN orh so ON so.id = l.orh WHERE x.inh = i.id
                            ORDER BY so.num))) AS so_num, s.id AS so_id, sr.num AS src_num,
                        (SELECT GROUP_CONCAT(num, ', ') FROM (SELECT DISTINCT dm.num FROM inl x JOIN mvl ml ON ml.id = x.mvl
                            JOIN mvh dm ON dm.id = ml.mvh WHERE x.inh = i.id ORDER BY dm.num)) AS dl_nums,
                        (SELECT ROUND(SUM(x.amt * COALESCE(x.vrat, 0) / 100.0), 2) FROM inl x WHERE x.inh = i.id) AS vat_est
                 FROM inh i JOIN trd t ON t.id = i.trd LEFT JOIN orh s ON s.id = i.orh
                 LEFT JOIN inh sr ON sr.id = i.src
                 WHERE i.type IN ('CU','CC')"""
        params: list = []
        if type in ("CU", "CC"):
            sql += " AND i.type = ?"; params.append(type)
        if customer:
            sql += " AND t.code = ?"; params.append(customer.strip())
        if so:
            sql += (" AND (i.orh = ? OR EXISTS (SELECT 1 FROM inl x JOIN orl l ON l.id = x.orl "
                    "WHERE x.inh = i.id AND l.orh = ?))"); params += [so, so]
        if paid == "0":
            sql += " AND i.fpay = 0"
        elif paid == "1":
            sql += " AND i.fpay = 1"
        elif paid == "overdue":
            sql += " AND i.fpay = 0 AND i.type = 'CU' AND i.ddue < date('now')"
        sql += " ORDER BY i.id DESC LIMIT ?"; params.append(limit)
        out = []
        for r in conn.execute(sql, params):
            d = dict(r)
            full_d = full(conn, d["id"])        # exact VAT (discounts spread over the rates)
            d["total_vat"], d["total_gross"] = full_d["total_vat"], full_d["total_gross"]
            out.append(d)
        return out
    finally:
        conn.close()


@router.get("/api/customer-invoices/{inh_id}")
def get_customer_invoice(inh_id: int):
    conn = conn_()
    try:
        return full(conn, inh_id)
    finally:
        conn.close()
