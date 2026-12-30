"""Freyja — supplier invoices, credit notes and cost invoices.

Three documents, all in inh / inl (+ coa for cost allocation):

  SI  Supplier invoice — the supplier's invoice for goods received. Each line
      points at a receipt line (mvl of an RS movement), so a receipt line can be
      invoiced once and only once.
  CN  Credit note — the same against return lines (RT), what the supplier owes back.
  CI  Cost invoice — freight, customs, insurance, fees. It carries no goods; its
      amount is ALLOCATED over receipt lines (coa), in proportion to their value
      by default, and the split is editable. It can come from anyone (a forwarder,
      customs) and needs no order.

Landed cost: stock is valued at receipt with the supplier's coefficient (an
estimate). V1 does NOT revalue stock when the real costs arrive; instead the
actual allocated costs are compared with the estimate to suggest a better
coefficient for the next receipts (see /api/suppliers/{code}/coefficient).

Currency: a cost invoice in another currency than the receipts it is allocated to
carries a rate, and the allocated amounts (coa.amt) are stored converted into the
receipt's currency, so everything downstream stays in one currency.
"""
from datetime import date
from typing import List, Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel
from core import Day, begin_write

import audit
import auth
import currency
import landed
import numbering
import partyspec
import units

router = APIRouter()
_get_conn = None

INVOICE_TYPES = ("SI", "CN", "CI")
# Which movement type each invoice type consumes.
MOVE_OF_TYPE = {"SI": "RS", "CN": "RT"}


def init(get_conn):
    global _get_conn
    _get_conn = get_conn


def conn_():
    return _get_conn()


def today() -> str:
    return date.today().isoformat()


def _trd(conn, code: str, role: Optional[str] = None, active: bool = True):
    t = conn.execute("SELECT id, code, name, role, coef, fact FROM trd WHERE code = ?", (code,)).fetchone()
    if not t:
        raise HTTPException(404, f"Third party {code} not found")
    if role and role not in t["role"]:
        raise HTTPException(400, f"{code} does not have role {role}")
    if active and not t["fact"]:
        raise HTTPException(400, f"{t['code']} — {t['name']} is inactive: it cannot be used on a new document")
    return t


def _round(x: float) -> float:
    return round(x + 0.0, 2)


# ═════════════════════════════ Three-way match (SI) ═════════════════════════════
# PO <-> receipt <-> invoice, line by line: the quantity invoiced (with what
# earlier invoices took) against what was received, and the unit price against
# the PO price — in the unit the supplier sells in, so a box price rounded on
# their side is not a false variance. Line amounts are never compared, so
# rounding cannot block a partial invoice; the invoice-level amount tolerance
# absorbs the cents.
MATCH = {"M": "Matched", "B": "Blocked", "A": "Approved", "W": "Waiting for supplier invoice"}

# An INVOICE TO RECEIVE (mst W, number EI..) is what we expect the supplier to
# bill for goods received, prepared at PO prices — made automatically at each
# receipt (setting inv.auto) or saved by hand. It reserves its receipt lines,
# can be corrected and printed, has no effect on stock value and cannot be
# paid. When their invoice arrives it is posted with their number, and posting
# any supplier invoice on those receipt lines takes the qty off the drafts.


def tolerances(conn):
    def val(key, default):
        r = conn.execute("SELECT val FROM cfg WHERE key = ?", (key,)).fetchone()
        v = r[0] if r else default
        try:
            return float(v) if v not in (None, "") else 0.0
        except ValueError:
            return 0.0
    return {"pct": val("inv.tolp", "2"), "amt": val("inv.tolv", "10")}


def invoiced_qty(conn, mvl_id, before_inh=None) -> float:
    """Qty of a receipt / return line already on posted invoices (before_inh:
    only those recorded before that one). Invoices to receive do not count."""
    sql = ("SELECT COALESCE(SUM(x.qty), 0) FROM inl x JOIN inh i ON i.id = x.inh "
           "WHERE x.mvl = ? AND COALESCE(i.mst, '') <> 'W'")
    p = [mvl_id]
    if before_inh:
        sql += " AND x.inh < ?"; p.append(before_inh)
    return round(conn.execute(sql, p).fetchone()[0] or 0, units.QDEC)


def drafted_qty(conn, mvl_id, exclude_inh=None) -> float:
    """Qty of a receipt line reserved on invoices to receive."""
    return round(conn.execute(
        "SELECT COALESCE(SUM(x.qty), 0) FROM inl x JOIN inh i ON i.id = x.inh "
        "WHERE x.mvl = ? AND i.mst = 'W' AND i.id IS NOT ?", (mvl_id, exclude_inh)).fetchone()[0] or 0, units.QDEC)


def _refresh_draft(conn, inh_id):
    """Total and variance of an invoice to receive after a change; gone when empty."""
    rows = [dict(r) for r in conn.execute("SELECT mvl, qty, price, amt FROM inl WHERE inh = ?", (inh_id,))]
    if not rows:
        conn.execute("DELETE FROM inh WHERE id = ?", (inh_id,))
        return
    for r in rows:
        r["already"] = invoiced_qty(conn, r["mvl"])
    m = match_lines(conn, rows)
    conn.execute("UPDATE inh SET amt = ?, mvar = ? WHERE id = ?",
                 (_round(sum(r["amt"] for r in rows)), m["var"], inh_id))


def consume_drafts(conn, mvl_id, qty, prefer=None):
    """Posting (or cancelling) qty of a receipt line takes it off the invoices
    to receive that reserved it — the preferred one first, then the oldest."""
    left = qty
    touched = set()
    for r in conn.execute("""SELECT x.id, x.inh, x.qty, x.price FROM inl x JOIN inh i ON i.id = x.inh
                             WHERE x.mvl = ? AND i.mst = 'W' ORDER BY (x.inh = ?) DESC, x.inh""",
                          (mvl_id, prefer or 0)).fetchall():
        if left <= 1e-9:
            break
        take = min(r["qty"], left)
        rest = round(r["qty"] - take, units.QDEC)
        if rest <= 1e-9:
            conn.execute("DELETE FROM inl WHERE id = ?", (r["id"],))
        else:
            conn.execute("UPDATE inl SET qty = ?, amt = ? WHERE id = ?", (rest, _round(rest * (r["price"] or 0)), r["id"]))
        left = round(left - take, units.QDEC)
        touched.add(r["inh"])
    for h in touched:
        _refresh_draft(conn, h)


def match_lines(conn, rows, before_inh=None):
    """rows: [{mvl, qty, price}] -> per-line checks, total variance, status."""
    tol = tolerances(conn)
    out, total = [], 0.0
    for r in rows:
        m = conn.execute("""SELECT ml.qty AS rcv, o.price AS po_price, o.pprc, o.pfac, o.puni
                              FROM mvl ml LEFT JOIN orl o ON o.id = ml.orl WHERE ml.id = ?""",
                         (r["mvl"],)).fetchone()
        before = invoiced_qty(conn, r["mvl"], before_inh) if before_inh else r.get("already", 0.0)
        qty, price = r["qty"] or 0.0, r["price"] or 0.0
        over = round(before + qty - m["rcv"], units.QDEC)
        pct, var, poff = None, 0.0, False
        if m["po_price"] is not None:
            fac = m["pfac"] or 1
            po_pu = m["pprc"] if m["pprc"] is not None else m["po_price"] * fac
            inv_pu = price * fac
            if po_pu:
                pct = round((inv_pu - po_pu) / po_pu * 100, 2)
                poff = abs(pct) > tol["pct"] + 1e-9
            else:
                poff = inv_pu > 1e-9
            var = _round(_round(qty * price) - qty * m["po_price"])
        total += var
        out.append({"mvl": r["mvl"], "rcv": m["rcv"], "before": before, "qty_over": over if over > 1e-9 else 0.0,
                    "po_price": m["po_price"], "pct": pct, "price_off": poff, "var": var})
    total = _round(total)
    reasons = []
    if any(l["qty_over"] for l in out):
        reasons.append("more invoiced than received")
    if any(l["price_off"] for l in out):
        reasons.append(f"price off the PO by more than {tol['pct']:g}%")
    if abs(total) > tol["amt"] + 0.005:
        reasons.append(f"price variance {total:+,.2f} over the {tol['amt']:g} tolerance")
    return {"lines": out, "var": total, "stat": "B" if reasons else "M", "reasons": reasons, "tol": tol}


# ═════════════════════════════ Lines waiting to be invoiced ═════════════════════════════

@router.get("/api/invoices/pending")
def pending_lines(supplier: str, type: str = "SI"):
    """Receipt lines (SI) or return lines (CN) of a supplier that are not on an
    invoice yet. Cancelled lines never show up."""
    if type not in MOVE_OF_TYPE:
        raise HTTPException(400, "Type must be SI (supplier invoice) or CN (credit note)")
    conn = conn_()
    try:
        s = _trd(conn, supplier, active=False)
        rows = conn.execute(
            """SELECT ml.id AS mvl, m.id AS doc, m.num AS doc_num, m.ddoc, ml.line, ml.sku, p.name, ml.qty, ml.bin,
                      p.uni, o.puni, o.pfac, o.pprc, o.orh AS po, (SELECT num FROM orh WHERE id = o.orh) AS po_num, o.line AS po_line, o.price, h.cur,
                      l.full AS loc_full, l.name AS loc_name,
                      ml.qty AS qty_rcv,
                      (SELECT COALESCE(SUM(x.qty), 0) FROM inl x JOIN inh i ON i.id = x.inh
                        WHERE x.mvl = ml.id AND COALESCE(i.mst, '') <> 'W') AS qty_inv
               FROM mvl ml
               JOIN mvh m ON m.id = ml.mvh AND m.type = ?
               JOIN par p ON p.sku = ml.sku
               JOIN loc l ON l.id = m.loc
               LEFT JOIN orl o ON o.id = ml.orl
               LEFT JOIN orh h ON h.id = o.orh
               WHERE m.trd = ? AND ml.fcan = 0
                 AND ml.qty - (SELECT COALESCE(SUM(x.qty), 0) FROM inl x JOIN inh i ON i.id = x.inh
                               WHERE x.mvl = ml.id AND COALESCE(i.mst, '') <> 'W') > 0.0000001
               ORDER BY m.ddoc, m.id, ml.line""",
            (MOVE_OF_TYPE[type], s["id"])).fetchall()
        lines = []
        for r in rows:
            d = dict(r)
            d["qty"] = round(d["qty_rcv"] - d["qty_inv"], units.QDEC)     # what is left to invoice
            # On an invoice to receive: its (maybe corrected) price is proposed.
            dr = conn.execute("""SELECT i.id, i.num, x.qty, x.price FROM inl x JOIN inh i ON i.id = x.inh
                                 WHERE x.mvl = ? AND i.mst = 'W' ORDER BY i.id""", (d["mvl"],)).fetchall()
            d["qty_draft"] = round(sum(x["qty"] for x in dr), units.QDEC)
            d["drafts"] = [{"id": x["id"], "num": x["num"]} for x in dr]
            if dr:
                d["price"] = dr[-1]["price"]
            d["amt"] = _round(d["qty"] * (d["price"] or 0))
            lines.append(d)
        return {"supplier": s["code"], "supplier_name": s["name"], "lines": lines, "tol": tolerances(conn)}
    finally:
        conn.close()


@router.get("/api/invoices/allocation-candidates")
def allocation_candidates(supplier: Optional[str] = None, loc_id: Optional[int] = None,
                          dfrom: Optional[str] = None, dto: Optional[str] = None, limit: int = 200):
    """Receipt lines a cost invoice can be spread over. Filter by the supplier who
    shipped, the location it landed at, and a date range."""
    conn = conn_()
    try:
        sql = """SELECT ml.id AS mvl, m.id AS doc, m.num AS doc_num, m.ddoc, ml.line, ml.sku, p.name, ml.qty,
                        t.code AS supplier, t.name AS supplier_name, l.cur,
                        l.full AS loc_full, l.name AS loc_name,
                        ROUND(ml.qty * COALESCE(o.price, ml.val) * COALESCE(m.rate, 1), 2) AS goods,
                        (SELECT ROUND(COALESCE(SUM(amt), 0), 2) FROM coa WHERE coa.mvl = ml.id) AS allocated
                 FROM mvl ml
                 JOIN mvh m ON m.id = ml.mvh AND m.type = 'RS'
                 JOIN par p ON p.sku = ml.sku
                 JOIN trd t ON t.id = m.trd
                 JOIN loc l ON l.id = m.loc
                 LEFT JOIN orl o ON o.id = ml.orl
                 WHERE ml.fcan = 0"""
        params: list = []
        if supplier:
            sql += " AND t.code = ?"; params.append(supplier)
        if loc_id:
            sql += " AND m.loc = ?"; params.append(loc_id)
        if dfrom:
            sql += " AND m.ddoc >= ?"; params.append(dfrom)
        if dto:
            sql += " AND m.ddoc <= ?"; params.append(dto)
        sql += " ORDER BY m.ddoc DESC, m.id DESC, ml.line LIMIT ?"; params.append(limit)
        return [dict(r) for r in conn.execute(sql, params).fetchall()]
    finally:
        conn.close()


@router.get("/api/invoices/po-lines")
def advance_candidates(supplier: str):
    """PO lines of a supplier still to come — what an invoice can cover before
    the goods arrive (a long transit: paid first, shipped, received later)."""
    conn = conn_()
    try:
        s = _trd(conn, supplier, active=False)
        rows = conn.execute(
            """SELECT v.id AS orl, v.po, v.po_num, v.line, v.sku, p.name, p.uni, v.qty, v.qty_rcv, v.qty_open,
                      v.price, v.cur, v.dexp, l.id AS loc_id, l.full AS loc_full, l.name AS loc_name, l.cur AS loc_cur,
                      ROUND(v.qty_open * v.price, 2) AS amt, o.puni, o.pfac, o.pprc
               FROM v_po_line v JOIN par p ON p.sku = v.sku JOIN loc l ON l.id = v.loc JOIN orl o ON o.id = v.id
               WHERE v.trd = ? AND v.qty_open > 0 AND v.fhold = 0
               ORDER BY v.dexp, v.po, v.line""", (s["id"],)).fetchall()
        return {"supplier": s["code"], "supplier_name": s["name"], "lines": [dict(r) for r in rows],
                "tol": tolerances(conn)}
    finally:
        conn.close()


# ═════════════════════════════ Create / read / delete ═════════════════════════════

class InvoiceLineIn(BaseModel):
    mvl: Optional[int] = None      # SI / CN: the receipt or return line invoiced
    orl: Optional[int] = None      # SI in advance: the PO line invoiced before the goods arrive
    qty: Optional[float] = None
    price: Optional[float] = None
    amt: Optional[float] = None    # CI: the cost amount; SI / CN: computed from qty x price
    ctype: Optional[str] = None    # CI: cost type (cod dom 'inl.ctype')


class AllocationIn(BaseModel):
    mvl: int
    amt: float                     # share of the invoice total, in the invoice currency


class InvoiceIn(BaseModel):
    type: str
    trd: str                       # supplier / forwarder / customs...
    ref: Optional[str] = None      # their invoice number
    ddoc: Optional[Day] = None
    ddue: Optional[Day] = None
    cur: Optional[str] = None
    amt: Optional[float] = None    # the total they invoiced, as printed on the document
    rate: Optional[float] = None   # CI: invoice currency -> receipt currency · SI in advance: PO -> stock currency
    advance: bool = False          # SI: invoice before the goods — they go In transit
    eta: Optional[Day] = None      # SI in advance: expected arrival date
    note: Optional[str] = None
    lines: List[InvoiceLineIn] = []
    alloc: List[AllocationIn] = []
    draft: bool = False            # SI: save as an invoice to receive (no number of theirs yet)
    from_draft: Optional[int] = None   # posting an invoice to receive: its qty is taken first
    vat: Optional[float] = None    # 5.1: the VAT printed on their invoice (0 if none) — required
    vat_ok: bool = False           # keep it although it differs from the calculated VAT


def _spread(total: float, weights: List[float]) -> List[float]:
    """Split total in proportion to weights, to the cent, with the rounding
    difference put on the largest share so the parts always add back up."""
    s = sum(weights)
    if s <= 0:
        n = len(weights)
        parts = [_round(total / n)] * n if n else []
    else:
        parts = [_round(total * w / s) for w in weights]
    if parts:
        diff = _round(total - sum(parts))
        if diff:
            i = max(range(len(parts)), key=lambda k: weights[k] if s > 0 else 1)
            parts[i] = _round(parts[i] + diff)
    return parts


VAT_GAP = 0.05                     # rounding a supplier may do line by line


def expected_vat(conn, trd_id, own, rows):
    """The VAT the supplier should charge on these lines: rows with sku (goods) or ctype (costs) and amt."""
    import finance
    cache, by_rate = {}, {}
    vreg = conn.execute("SELECT vreg FROM trd WHERE id = ?", (trd_id,)).fetchone()[0] or "DOM"
    for r in rows:
        if r.get("ctype") is not None or not r.get("sku"):
            c = conn.execute("SELECT ref FROM cod WHERE dom = 'inl.ctype' AND code = ?", (r.get("ctype"),)).fetchone()
            cls = c["ref"] if c and c["ref"] else ("EXE" if r.get("ctype") == "CU" else "STD")
        else:
            p = conn.execute("SELECT vcls FROM par WHERE sku = ?", (r["sku"],)).fetchone()
            cls = p["vcls"] if p else None
        rate = finance.vat_rate_of_class(conn, cls, cache)
        by_rate[rate] = by_rate.get(rate, 0.0) + (r.get("amt") or 0)
    return finance.purchase_vat(conn, own, vreg, by_rate)


def check_vat(conn, body, trd_id, own, rows, total):
    """5.1: their VAT is required on a posted supplier document; a gap with the calculation must be confirmed."""
    if body.vat is None:
        raise HTTPException(400, "Enter the VAT shown on their invoice (0 if there is none)")
    if body.vat < 0:
        raise HTTPException(400, "VAT is typed as on their document, without a sign (a credit note too)")
    calc = expected_vat(conn, trd_id, own, rows)
    gap = _round(body.vat - calc["charged"])
    if abs(gap) > VAT_GAP + 1e-9 and not body.vat_ok:
        how = " + ".join(f"{l['rate']:g}% on {l['base']:,.2f}" + (" — reverse charge, none charged" if l["self"] else
                                                                    " — none charged in this regime" if l["none"] and l["rate"] else "")
                         for l in calc["lines"]) or "no VAT"
        raise HTTPException(400, f"VAT {body.vat:,.2f} differs from the calculated {calc['charged']:,.2f} ({how}; VAT regime "
                                 f"{calc['vreg']}) by {gap:+,.2f}. Check their invoice — or confirm to keep it as on their invoice.")
    return calc


class VatCalcIn(BaseModel):
    type: str = "SI"
    trd: str
    lines: List[InvoiceLineIn] = []


@router.post("/api/invoices/vat-calc")
def vat_calc(body: VatCalcIn):
    """The VAT the supplier should charge on the lines being entered (the screen shows it next to their VAT)."""
    conn = conn_()
    try:
        t = _trd(conn, body.trd, active=False)
        rows = []
        for l in body.lines:
            sku = None
            if l.mvl:
                r = conn.execute("SELECT sku FROM mvl WHERE id = ?", (l.mvl,)).fetchone()
                sku = r["sku"] if r else None
            elif l.orl:
                r = conn.execute("SELECT sku FROM orl WHERE id = ?", (l.orl,)).fetchone()
                sku = r["sku"] if r else None
            amt = l.amt if l.amt is not None else (l.qty or 0) * (l.price or 0)
            rows.append({"sku": sku, "ctype": l.ctype if body.type == "CI" else None, "amt": _round(amt)})
        return expected_vat(conn, t["id"], None, rows)
    finally:
        conn.close()


@router.post("/api/invoices", status_code=201)
def create_invoice(body: InvoiceIn, request: Request):
    if body.type not in INVOICE_TYPES:
        raise HTTPException(400, f"Type must be one of {', '.join(INVOICE_TYPES)}")
    ref = (body.ref or "").strip() or None
    if body.draft and (body.type != "SI" or body.advance):
        raise HTTPException(400, "Only a supplier invoice for goods received can be saved to receive")
    if not ref and not body.draft:
        raise HTTPException(400, "Enter their invoice number")
    conn = begin_write(conn_())
    try:
        t = _trd(conn, body.trd)
        ddoc = body.ddoc or today()
        if not body.ddue and body.type in ("SI", "CI") and not body.draft and \
                conn.execute("SELECT pter FROM trd WHERE id = ?", (t["id"],)).fetchone()[0]:
            body.ddue = partyspec.due_date(conn, t["id"], ddoc).isoformat()   # their payment terms
        lines = [l for l in body.lines if (l.mvl or l.amt or (l.orl and l.qty))]
        if not lines:
            raise HTTPException(400, "Add at least one line")
        if body.advance:
            # Invoice before the goods: the PO lines invoiced go In transit
            # (one receipt per warehouse), and the invoice is matched to them.
            if body.type != "SI":
                raise HTTPException(400, "Only a supplier invoice can come before the goods")
            import purchasing
            if not body.eta:
                raise HTTPException(400, "Give the expected arrival date of the goods")
            by_loc = {}
            for n, l in enumerate(lines, start=1):
                if not l.orl or l.mvl:
                    raise HTTPException(400, f"Line {n}: pick the purchase order line it invoices")
                pl = conn.execute("SELECT loc FROM orl WHERE id = ?", (l.orl,)).fetchone()
                if not pl:
                    raise HTTPException(404, f"Line {n}: PO line {l.orl} not found")
                by_loc.setdefault(pl["loc"], []).append(l)
            for loc_id, ls in by_loc.items():
                rid = purchasing._post_receipt(conn, request, purchasing.ReceiptIn(
                    supplier=t["code"], loc_id=loc_id, type="RS", ddoc=ddoc, rate=body.rate,
                    note=f"In transit — invoice {ref}",
                    lines=[purchasing.ReceiptLineIn(orl=l.orl, qty=l.qty) for l in ls]), transit=True, eta=body.eta)
                got = {r["orl"]: r["id"] for r in conn.execute("SELECT id, orl FROM mvl WHERE mvh = ?", (rid,))}
                for l in ls:
                    l.mvl = got[l.orl]
        dup = ref and conn.execute("SELECT id, num FROM inh WHERE trd = ? AND ref = ? AND type = ?",
                                   (t["id"], ref, body.type)).fetchone()
        if dup:
            raise HTTPException(409, f"Invoice {ref} already recorded for {t['code']} (number {dup['id']})")

        own, cur, rows, rate = None, currency.check(conn, body.cur), [], 1.0
        if body.type in MOVE_OF_TYPE:
            # --- goods: every line must point at a receipt / return line not yet invoiced
            want = MOVE_OF_TYPE[body.type]
            for n, l in enumerate(lines, start=1):
                if not l.mvl and l.orl and body.type == "SI" and not body.advance:
                    # 5.3: a subcontracting line (the PO fee line of a subcontracted operation)
                    rows.append(_subcon_row(conn, n, l, t, body.draft))
                    own = own or rows[-1]["own"]
                    cur = cur or rows[-1]["cur"]
                    continue
                if not l.mvl:
                    raise HTTPException(400, f"Line {n}: pick the received line it invoices")
                m = conn.execute(
                    """SELECT ml.id, ml.sku, ml.qty, ml.fcan, m.type, m.trd, m.loc,
                              o.price, o.orh AS po, h.cur, h.own
                       FROM mvl ml JOIN mvh m ON m.id = ml.mvh
                       LEFT JOIN orl o ON o.id = ml.orl
                       LEFT JOIN orh h ON h.id = o.orh WHERE ml.id = ?""", (l.mvl,)).fetchone()
                if not m:
                    raise HTTPException(404, f"Line {n}: received line {l.mvl} not found")
                if m["type"] != want or m["trd"] != t["id"] or m["fcan"]:
                    raise HTTPException(400, f"Line {n}: that line is not an open "
                                             f"{'receipt' if want == 'RS' else 'return'} from {t['code']}")
                if any(x["mvl"] == m["id"] for x in rows):
                    raise HTTPException(400, f"Line {n}: the same received line appears twice")
                already = invoiced_qty(conn, m["id"])
                left = round(m["qty"] - already, units.QDEC)
                if body.type == "CN" and l.qty is not None and l.qty > left + 1e-9:
                    raise HTTPException(400, f"Line {n}: {l.qty:g} credited but only {left:g} left to credit")
                if body.draft:
                    # an invoice to receive only takes what no other one has reserved
                    left = round(left - drafted_qty(conn, m["id"]), units.QDEC)
                    if left <= 1e-9 or (l.qty is not None and l.qty > left + 1e-9):
                        raise HTTPException(400, f"Line {n} ({m['sku']}): only {max(left, 0):g} left that is not "
                                                 "already invoiced or on an invoice to receive")
                if l.qty is not None:
                    units.check_qty(conn, m["sku"], l.qty, f"Line {n}")
                qty = round(l.qty if l.qty is not None else left, units.QDEC)
                if qty <= 0:
                    raise HTTPException(400, f"Line {n}: quantity must be more than 0")
                price = l.price if l.price is not None else (m["price"] or 0)
                own = own or m["own"]
                cur = cur or m["cur"]
                rows.append({"mvl": m["id"], "sku": m["sku"], "qty": qty, "price": price,
                             "amt": _round(qty * price), "ctype": None, "already": already, "rcv": m["qty"], "orl": None})
        else:
            # --- cost invoice: cost lines, then the split over receipt lines
            for n, l in enumerate(lines, start=1):
                if l.amt is None:
                    raise HTTPException(400, f"Line {n}: enter an amount")
                if l.ctype:
                    ok = conn.execute("SELECT 1 FROM cod WHERE dom = 'inl.ctype' AND code = ? AND fact = 1",
                                      (l.ctype,)).fetchone()
                    if not ok:
                        raise HTTPException(400, f"Line {n}: unknown cost type '{l.ctype}'")
                rows.append({"mvl": None, "sku": None, "qty": None, "price": None,
                             "amt": _round(l.amt), "ctype": l.ctype})
            if not body.alloc:
                raise HTTPException(400, "Pick the receipt lines this cost belongs to")

        total = _round(sum(r["amt"] for r in rows))
        if body.amt is not None and abs(_round(body.amt) - total) > 0.009:
            raise HTTPException(400, f"The lines add up to {total:,.2f} but the invoice says "
                                     f"{_round(body.amt):,.2f} — fix the lines or the invoice amount")

        # --- allocation targets (cost invoice)
        targets = []
        if body.type == "CI":
            seen = set()
            alloc_cur = None
            for a in body.alloc:
                if a.mvl in seen:
                    raise HTTPException(400, "The same receipt line appears twice in the split")
                seen.add(a.mvl)
                m = conn.execute(
                    """SELECT ml.id, ml.fcan, m.type, m.loc, l.cur,
                              (SELECT own FROM orh WHERE id = (SELECT orh FROM orl WHERE id = ml.orl)) AS own
                       FROM mvl ml JOIN mvh m ON m.id = ml.mvh JOIN loc l ON l.id = m.loc
                       WHERE ml.id = ?""", (a.mvl,)).fetchone()
                if not m or m["type"] != "RS" or m["fcan"]:
                    raise HTTPException(400, f"Receipt line {a.mvl} cannot take costs")
                if alloc_cur and m["cur"] != alloc_cur:
                    raise HTTPException(400, "The receipt lines are in different currencies — "
                                             "one cost invoice per currency")
                alloc_cur = m["cur"]
                own = own or m["own"]
                targets.append({"mvl": m["id"], "amt": _round(a.amt)})
            alloc_total = _round(sum(x["amt"] for x in targets))
            if abs(alloc_total - total) > 0.009:
                raise HTTPException(400, f"The split adds up to {alloc_total:,.2f} but the invoice is "
                                         f"{total:,.2f} — every cent has to be allocated")
            rate = 1.0
            if cur and alloc_cur and cur != alloc_cur:
                if not body.rate or body.rate <= 0:
                    raise HTTPException(400, f"Invoice in {cur}, receipts in {alloc_cur}: enter the exchange "
                                             f"rate (1 {cur} = ? {alloc_cur})")
                rate = body.rate

        calc = None if body.draft else check_vat(conn, body, t["id"], own, rows, total)
        match = match_lines(conn, [r for r in rows if r["mvl"]]) if body.type == "SI" else None
        mst = "W" if body.draft else (match["stat"] if match else None)
        c = conn.execute(
            "INSERT INTO inh (num, type, trd, own, ref, ddoc, ddue, cur, amt, rate, note, cre, mst, mvar, vat, vatc) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (numbering.next_number(conn, "EI" if body.draft else body.type), body.type, t["id"], own, ref, ddoc,
             body.ddue or None, cur, total,
             (rate if body.type == "CI" and rate != 1.0 else None), (body.note or "").strip() or None,
             auth.me_id(request), mst, match["var"] if match else None,
             None if body.draft else _round(body.vat), calc["charged"] if calc else None))
        inh_id = c.lastrowid
        for n, r in enumerate(rows, start=1):
            lc = conn.execute(
                "INSERT INTO inl (inh, line, mvl, sku, qty, price, amt, ctype, orl, ltyp, txt) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (inh_id, n, r["mvl"], r["sku"], r["qty"], r["price"], r["amt"], r["ctype"], r.get("orl"),
                 "F" if r.get("orl") else None, r.get("txt")))
            if r.get("orl") and not body.draft:
                _subcon_variance(conn, lc.lastrowid, cur, ddoc)
            if body.type == "CI":
                # Each cost line is split over the targets in the same proportions,
                # converted into the receipts' currency.
                parts = _spread(r["amt"], [x["amt"] for x in targets])
                for tgt, part in zip(targets, parts):
                    if part:
                        conn.execute("INSERT INTO coa (inl, mvl, amt) VALUES (?, ?, ?)",
                                     (lc.lastrowid, tgt["mvl"], _round(part * rate)))
            elif r["mvl"] and not body.draft:
                # Still something to invoice on the line? It stays invoice-ready.
                full = r["already"] + r["qty"] >= r["rcv"] - 1e-9
                conn.execute("UPDATE mvl SET finv = ? WHERE id = ?", (0 if full else 1, r["mvl"]))
                if body.type == "SI":
                    consume_drafts(conn, r["mvl"], r["qty"], prefer=body.from_draft)
        if match and match["stat"] == "M" and not body.draft:
            # The supplier's real price goes into the landed cost of the receipt.
            for r in rows:
                if r["mvl"]:
                    landed.recompute(conn, r["mvl"], note=f"price on invoice {ref}")
        if body.type == "CI":
            # The real costs replace the estimate: stock on hand and margins follow.
            for tgt in targets:
                landed.recompute(conn, tgt["mvl"], note=None)
        conn.commit()
        return _invoice_full(conn, inh_id)
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


# ═════════════════════════════ Subcontracting invoices (5.3) ═════════════════════════════
# A subcontractor invoices the PO fee line of a subcontracted operation. The
# operation's report already put price x quantity (the routing's price) on the
# order; what the invoice says above or below that goes onto the order too
# (WIP, so the close puts it on the stock), or — the order already closed —
# to the manufacturing variance.

def subcon_invoiced(conn, orl_id, exclude_draft=True):
    return conn.execute("SELECT COALESCE(SUM(x.qty), 0) FROM inl x JOIN inh i ON i.id = x.inh "
                        "WHERE x.orl = ? AND i.type = 'SI'" + (" AND i.mst IS NOT 'W'" if exclude_draft else ""),
                        (orl_id,)).fetchone()[0]


def _subcon_row(conn, n, l, t, draft):
    o = conn.execute("""SELECT o.id, o.qty, o.price, o.txt, o.mop, h.trd, h.stat, h.num, h.cur, h.own
                        FROM orl o JOIN orh h ON h.id = o.orh WHERE o.id = ? AND h.type = 'PO' AND o.ltyp = 'F'""",
                     (l.orl,)).fetchone()
    if not o or not o["mop"]:
        raise HTTPException(400, f"Line {n}: only the subcontracting line of a purchase order can be invoiced without a receipt")
    if draft:
        raise HTTPException(400, f"Line {n}: a subcontracting line is posted with their invoice, not saved to receive")
    if o["trd"] != t["id"]:
        raise HTTPException(400, f"Line {n}: {o['num']} is not an order to {t['code']}")
    if o["stat"] in ("DRAFT", "CANCELLED"):
        raise HTTPException(400, f"Line {n}: {o['num']} is {o['stat'].lower()} — send it first")
    left = round(o["qty"] - subcon_invoiced(conn, o["id"]), units.QDEC)
    qty = round(l.qty if l.qty is not None else left, units.QDEC)
    if qty <= 0:
        raise HTTPException(400, f"Line {n}: quantity must be more than 0")
    if qty > left + 1e-9:
        raise HTTPException(400, f"Line {n}: {qty:g} invoiced but only {max(left, 0):g} left on {o['num']}")
    price = l.price if l.price is not None else (o["price"] or 0)
    return {"mvl": None, "orl": o["id"], "sku": None, "qty": qty, "price": price, "amt": _round(qty * price),
            "ctype": None, "txt": o["txt"], "own": o["own"], "cur": o["cur"]}


def _subcon_variance(conn, inl_id, cur, ddoc):
    """The difference with what the report absorbs (routing price x quantity, base currency)."""
    r = conn.execute("""SELECT x.qty, x.amt, p.sprice, m.orh AS mo, mo.stat FROM inl x JOIN orl o ON o.id = x.orl
                        JOIN mop p ON p.id = o.mop JOIN mop m ON m.id = o.mop JOIN orh mo ON mo.id = m.orh
                        WHERE x.id = ?""", (inl_id,)).fetchone()
    amt_b = currency.to_base(conn, r["amt"], cur or currency.base_code(conn))
    if amt_b is None:
        amt_b = r["amt"]
    dif = round(amt_b - (r["sprice"] or 0) * (r["qty"] or 0), 4)
    conn.execute("UPDATE inl SET sdif = ?, spst = ? WHERE id = ?",
                 (dif, "VAR" if r["stat"] in ("CLOSED", "CANCELLED") else "WIP", inl_id))


@router.get("/api/invoices/subcontract-lines")
def subcontract_lines(supplier: str):
    """5.3: the subcontracting lines of a subcontractor's sent orders still to invoice."""
    conn = conn_()
    try:
        t = _trd(conn, supplier, active=False)
        out = []
        for o in conn.execute("""SELECT o.id AS orl, h.num AS po_num, h.id AS po, o.line, o.qty, o.price, o.txt, h.cur,
                                        m.num AS mo_num, p.opr
                                 FROM orl o JOIN orh h ON h.id = o.orh JOIN mop p ON p.id = o.mop JOIN orh m ON m.id = p.orh
                                 WHERE h.type = 'PO' AND h.trd = ? AND o.ltyp = 'F' AND o.mop IS NOT NULL
                                   AND h.stat NOT IN ('DRAFT', 'CANCELLED') ORDER BY h.id, o.line""", (t["id"],)):
            left = round(o["qty"] - subcon_invoiced(conn, o["orl"]), units.QDEC)
            if left > 1e-9:
                out.append(dict(o) | {"left": left})
        return out
    finally:
        conn.close()


def _invoice_full(conn, inh_id: int):
    h = conn.execute(
        """SELECT i.id, i.num, i.type, i.ref, i.ddoc, i.ddue, i.cur, i.amt, i.rate, i.note, i.fpay, i.dpay, i.pref,
                  i.vat, i.vatc, i.mst, i.mvar, i.mrsn, i.mdat, mu.code AS musr_code,
                  t.code AS trd_code, t.name AS trd_name, o.code AS own_code, o.name AS own_name,
                  c.name AS type_name
           FROM inh i JOIN trd t ON t.id = i.trd
           LEFT JOIN usr mu ON mu.id = i.musr
           LEFT JOIN trd o ON o.id = i.own
           LEFT JOIN cod c ON c.dom = 'inh.type' AND c.code = i.type
           WHERE i.id = ?""", (inh_id,)).fetchone()
    if not h:
        raise HTTPException(404, f"Invoice {inh_id} not found")
    lines = conn.execute(
        """SELECT x.line, x.mvl, x.sku, COALESCE(p.name, x.txt) AS name, x.qty, x.price, x.amt, x.ctype, cc.name AS ctype_name,
                  x.orl, x.sdif, x.spst,
                  m.id AS doc, m.num AS doc_num, ml.line AS doc_line, o.orh AS po, (SELECT num FROM orh WHERE id = o.orh) AS po_num,
                  p.uni, o.puni, o.pfac
           FROM inl x
           LEFT JOIN par p ON p.sku = x.sku
           LEFT JOIN cod cc ON cc.dom = 'inl.ctype' AND cc.code = x.ctype
           LEFT JOIN mvl ml ON ml.id = x.mvl
           LEFT JOIN mvh m ON m.id = ml.mvh
           LEFT JOIN orl o ON o.id = COALESCE(ml.orl, x.orl)
           WHERE x.inh = ? ORDER BY x.line""", (inh_id,)).fetchall()
    alloc = conn.execute(
        """SELECT x.line, a.mvl, a.amt, ml.sku, ml.qty, m.id AS doc, m.num AS doc_num, ml.line AS doc_line,
                  l.full AS loc_full, l.cur
           FROM coa a JOIN inl x ON x.id = a.inl
           JOIN mvl ml ON ml.id = a.mvl JOIN mvh m ON m.id = ml.mvh JOIN loc l ON l.id = m.loc
           WHERE x.inh = ? ORDER BY x.line, m.id, ml.line""", (inh_id,)).fetchall()
    d = dict(h)
    d["lines"] = [dict(r) for r in lines]
    d["alloc"] = [dict(r) for r in alloc]
    d["match"] = None
    if d["type"] == "SI" and d["mst"]:
        rows = [{"mvl": l["mvl"], "qty": l["qty"], "price": l["price"]} for l in d["lines"] if l["mvl"]]
        if d["mst"] == "W":
            for r in rows:
                r["already"] = invoiced_qty(conn, r["mvl"])
            m = match_lines(conn, rows)
        else:
            m = match_lines(conn, rows, before_inh=inh_id)
        by = {x["mvl"]: x for x in m["lines"]}
        for l in d["lines"]:
            l["match"] = by.get(l["mvl"])
        d["match"] = {"stat": d["mst"], "name": MATCH.get(d["mst"]), "var": d["mvar"], "reasons": m["reasons"],
                      "tol": m["tol"]}
    return d


@router.get("/api/invoices")
def list_invoices(type: Optional[str] = None, trd: Optional[str] = None, limit: int = 100,
                  match: Optional[str] = None):
    conn = conn_()
    try:
        sql = """SELECT i.id, i.num, i.type, i.ref, i.ddoc, i.ddue, i.cur, i.amt, i.vat, i.note, i.fpay, i.dpay, i.pref, i.mst, i.mvar,
                        t.code AS trd_code, t.name AS trd_name, o.name AS own_name,
                        c.name AS type_name, COUNT(x.id) AS nlines
                 FROM inh i JOIN trd t ON t.id = i.trd
                 LEFT JOIN trd o ON o.id = i.own
                 LEFT JOIN cod c ON c.dom = 'inh.type' AND c.code = i.type
                 LEFT JOIN inl x ON x.inh = i.id
                 WHERE i.type NOT IN ('CU','CC')"""
        params: list = []
        if type:
            sql += " AND i.type = ?"; params.append(type)
        if trd:
            sql += " AND t.code = ?"; params.append(trd)
        if match:
            sql += " AND i.mst = ?"; params.append(match.upper())
        sql += " GROUP BY i.id ORDER BY i.id DESC LIMIT ?"; params.append(limit)
        return [dict(r) for r in conn.execute(sql, params).fetchall()]
    finally:
        conn.close()


@router.get("/api/invoices/{inh_id}")
def get_invoice(inh_id: int):
    conn = conn_()
    try:
        return _invoice_full(conn, inh_id)
    finally:
        conn.close()


@router.delete("/api/invoices/{inh_id}")
def delete_invoice(inh_id: int):
    """Remove an invoice recorded by mistake: its lines go back to 'to invoice'
    and its cost allocations are released."""
    conn = begin_write(conn_())
    try:
        h = conn.execute("SELECT id, ref, type, fpay FROM inh WHERE id = ?", (inh_id,)).fetchone()
        if not h:
            raise HTTPException(404, f"Invoice {inh_id} not found")
        if h["fpay"]:
            raise HTTPException(400, f"Invoice {h['ref']} is ticked as paid — untick it first")
        trk = audit.track(conn, "inh", "id = ?", (inh_id,)).start()
        mvls = [r["mvl"] for r in conn.execute("SELECT mvl FROM inl WHERE inh = ? AND mvl IS NOT NULL",
                                               (inh_id,)).fetchall()]
        costed = [r[0] for r in conn.execute(
            "SELECT DISTINCT mvl FROM coa WHERE inl IN (SELECT id FROM inl WHERE inh = ?)", (inh_id,))]
        conn.execute("DELETE FROM coa WHERE inl IN (SELECT id FROM inl WHERE inh = ?)", (inh_id,))
        conn.execute("DELETE FROM inl WHERE inh = ?", (inh_id,))
        # a credit note made from a warranty claim: the claim waits for an answer again (a replacement part received stays received)
        conn.execute("UPDATE wcl SET stat = CASE WHEN rqty > 0 THEN stat ELSE 'SENT' END, rpart = NULL, rlab = NULL, cn = NULL, "
                     "dres = CASE WHEN rqty > 0 THEN dres END WHERE cn = ?", (inh_id,))
        conn.execute("DELETE FROM inh WHERE id = ?", (inh_id,))
        for m in mvls:
            conn.execute("UPDATE mvl SET finv = 1 WHERE id = ? AND fcan = 0", (m,))
        for m in set(costed) | (set(mvls) if h["type"] == "SI" else set()):
            landed.recompute(conn, m)     # its costs / price come back out of stock and margins
        conn.commit()
        trk.done()
        return {"deleted": inh_id, "ref": h["ref"]}
    finally:
        conn.close()


# ═════════════════════════════ Invoices to receive ═════════════════════════════

def _draft(conn, inh_id):
    h = conn.execute("SELECT i.*, t.code AS trd_code FROM inh i JOIN trd t ON t.id = i.trd WHERE i.id = ?",
                     (inh_id,)).fetchone()
    if not h:
        raise HTTPException(404, f"Invoice {inh_id} not found")
    if h["mst"] != "W":
        raise HTTPException(400, f"{h['num']} is not an invoice to receive")
    return h


class DraftLineIn(BaseModel):
    qty: Optional[float] = None
    price: Optional[float] = None


@router.patch("/api/invoices/{inh_id}/lines/{line}")
def edit_draft_line(inh_id: int, line: int, body: DraftLineIn):
    """Correct an invoice to receive: qty and price of a line."""
    conn = begin_write(conn_())
    try:
        h = _draft(conn, inh_id)
        l = conn.execute("SELECT x.*, ml.qty AS rcv FROM inl x JOIN mvl ml ON ml.id = x.mvl "
                         "WHERE x.inh = ? AND x.line = ?", (inh_id, line)).fetchone()
        if not l:
            raise HTTPException(404, f"Line {line} not found on {h['num']}")
        trk = audit.track(conn, "inl", "id = ?", (l["id"],)).start()
        qty, price = l["qty"], l["price"]
        if body.qty is not None:
            units.check_qty(conn, l["sku"], body.qty, f"Line {line}")
            free = round(l["rcv"] - invoiced_qty(conn, l["mvl"]) - drafted_qty(conn, l["mvl"], exclude_inh=inh_id),
                         units.QDEC)
            if body.qty <= 0 or body.qty > free + 1e-9:
                raise HTTPException(400, f"Line {line}: between 0 and {free:g} (what is left on that receipt line)")
            qty = round(body.qty, units.QDEC)
        if body.price is not None:
            if body.price < 0:
                raise HTTPException(400, f"Line {line}: a price of 0 or more")
            price = body.price
        conn.execute("UPDATE inl SET qty = ?, price = ?, amt = ? WHERE id = ?", (qty, price, _round(qty * price), l["id"]))
        _refresh_draft(conn, inh_id)
        conn.commit()
        trk.done()
        return _invoice_full(conn, inh_id)
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


@router.delete("/api/invoices/{inh_id}/lines/{line}")
def remove_draft_line(inh_id: int, line: int):
    """Take a line off an invoice to receive: it is back to invoice. The last
    line removed removes the invoice to receive."""
    conn = begin_write(conn_())
    try:
        h = _draft(conn, inh_id)
        trk = audit.track(conn, "inh", "id = ?", (inh_id,)).start()
        if not conn.execute("DELETE FROM inl WHERE inh = ? AND line = ?", (inh_id, line)).rowcount:
            raise HTTPException(404, f"Line {line} not found on {h['num']}")
        _refresh_draft(conn, inh_id)
        conn.commit()
        trk.done()
        left = conn.execute("SELECT 1 FROM inh WHERE id = ?", (inh_id,)).fetchone()
        return _invoice_full(conn, inh_id) if left else {"deleted": inh_id, "num": h["num"]}
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


class DraftPostIn(BaseModel):
    ref: str
    ddoc: Optional[Day] = None
    ddue: Optional[Day] = None
    amt: Optional[float] = None    # their total, checked against the lines
    note: Optional[str] = None
    vat: Optional[float] = None    # the VAT on their invoice
    vat_ok: bool = False


@router.post("/api/invoices/{inh_id}/post")
def post_draft(inh_id: int, body: DraftPostIn, request: Request):
    """Their invoice has arrived and says what the invoice to receive says (or
    it was corrected to say it): it becomes the supplier invoice, matched."""
    conn = begin_write(conn_())
    try:
        h = _draft(conn, inh_id)
        lines = conn.execute("SELECT mvl, qty, price FROM inl WHERE inh = ? ORDER BY line", (inh_id,)).fetchall()
        trd, cur = h["trd_code"], h["cur"]
    finally:
        conn.close()
    return create_invoice(InvoiceIn(
        type="SI", trd=trd, ref=body.ref, ddoc=body.ddoc, ddue=body.ddue, cur=cur, amt=body.amt,
        note=body.note, from_draft=inh_id, vat=body.vat, vat_ok=body.vat_ok,
        lines=[InvoiceLineIn(mvl=l["mvl"], qty=l["qty"], price=l["price"]) for l in lines]), request)


def auto_draft(conn, request, mvh_id):
    """At a receipt from a supplier: its invoice to receive, at the PO prices
    (setting inv.auto). Nothing is made for goods already invoiced in advance."""
    r = conn.execute("SELECT val FROM cfg WHERE key = 'inv.auto'").fetchone()
    if not r or r[0] != "1":
        return None
    m = conn.execute("SELECT m.id, m.num, m.type, m.ddoc, t.code FROM mvh m JOIN trd t ON t.id = m.trd "
                     "WHERE m.id = ?", (mvh_id,)).fetchone()
    if not m or m["type"] != "RS":
        return None
    rows = [dict(x) for x in conn.execute(
        """SELECT ml.id AS mvl, ml.sku, ml.qty, o.price, h.own, h.cur FROM mvl ml
           JOIN orl o ON o.id = ml.orl JOIN orh h ON h.id = o.orh
           WHERE ml.mvh = ? AND ml.fcan = 0 AND o.price IS NOT NULL ORDER BY ml.line""", (mvh_id,))]
    made = []
    groups = {}
    for x in rows:                 # one per company + currency (an invoice has one of each)
        x["already"] = 0.0
        groups.setdefault((x["own"], x["cur"]), []).append(x)
    for (own, cur), grp in groups.items():
        total = _round(sum(_round(x["qty"] * x["price"]) for x in grp))
        var = match_lines(conn, grp)["var"]
        c = conn.execute(
            "INSERT INTO inh (num, type, trd, own, ddoc, cur, amt, note, cre, mst, mvar) "
            "VALUES (?, 'SI', (SELECT id FROM trd WHERE code = ?), ?, ?, ?, ?, ?, ?, 'W', ?)",
            (numbering.next_number(conn, "EI"), m["code"], own, m["ddoc"], cur, total,
             f"Expected for receipt {m['num']}", auth.me_id(request), var))
        for n, x in enumerate(grp, start=1):
            conn.execute("INSERT INTO inl (inh, line, mvl, sku, qty, price, amt) VALUES (?, ?, ?, ?, ?, ?, ?)",
                         (c.lastrowid, n, x["mvl"], x["sku"], x["qty"], x["price"], _round(x["qty"] * x["price"])))
        made.append(c.lastrowid)
    return made


class ApproveIn(BaseModel):
    reason: str


@router.post("/api/invoices/{inh_id}/approve")
def approve_invoice(inh_id: int, body: ApproveIn, request: Request):
    """Release a supplier invoice blocked by the three-way match: it can be paid,
    and its price goes into the landed cost of the goods."""
    reason = (body.reason or "").strip()
    if not reason:
        raise HTTPException(400, "Say why the invoice is accepted as it is")
    conn = begin_write(conn_())
    try:
        h = conn.execute("SELECT id, num, ref, type, mst FROM inh WHERE id = ?", (inh_id,)).fetchone()
        if not h:
            raise HTTPException(404, f"Invoice {inh_id} not found")
        if h["type"] != "SI" or h["mst"] != "B":
            raise HTTPException(400, f"{h['num']} is not blocked by the three-way match")
        trk = audit.track(conn, "inh", "id = ?", (inh_id,)).start()
        conn.execute("UPDATE inh SET mst = 'A', mrsn = ?, musr = ?, mdat = ? WHERE id = ?",
                     (reason, auth.me_id(request), audit.now(), inh_id))
        for (m,) in conn.execute("SELECT mvl FROM inl WHERE inh = ? AND mvl IS NOT NULL", (inh_id,)).fetchall():
            landed.recompute(conn, m, note=f"price on invoice {h['ref']} (approved)")
        conn.commit()
        trk.done()
        return _invoice_full(conn, inh_id)
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


# ═════════════════════════════ Coefficient from actual costs ═════════════════════════════

@router.get("/api/suppliers/{code}/coefficient")
def supplier_coefficient(code: str, dfrom: Optional[str] = None, months: Optional[int] = None):
    """What the landed-cost coefficient should be, from what actually happened:
    (goods + costs actually allocated) / goods, over this supplier's receipts.
    Only receipts that already carry costs count, otherwise the answer would drift
    towards 1 simply because the invoices have not arrived yet."""
    conn = conn_()
    try:
        s = _trd(conn, code, active=False)
        # The window: typed on the screen > the supplier's own > the general setting.
        if not dfrom:
            if months is None:
                own = conn.execute("SELECT cmon FROM trd WHERE id = ?", (s["id"],)).fetchone()[0]
                gen = conn.execute("SELECT val FROM cfg WHERE key = 'coef.months'").fetchone()
                months = own if own else int(gen[0]) if gen and gen[0] else 12
            if months and months > 0:
                from datetime import date as _d
                t = _d.today()
                y, m = divmod(t.month - 1 - months, 12)
                dfrom = _d(t.year + y, m + 1, min(t.day, 28)).isoformat()
        sql = """SELECT m.id AS doc, m.num AS doc_num, m.ddoc, l.cur,
                        ROUND(SUM(ml.qty * COALESCE(o.price, ml.val) * COALESCE(m.rate, 1)), 2) AS goods,
                        ROUND(SUM((SELECT COALESCE(SUM(amt), 0) FROM coa WHERE coa.mvl = ml.id)), 2) AS costs
                 FROM mvl ml
                 JOIN mvh m ON m.id = ml.mvh AND m.type = 'RS'
                 JOIN loc l ON l.id = m.loc
                 LEFT JOIN orl o ON o.id = ml.orl
                 WHERE m.trd = ? AND ml.fcan = 0"""
        params: list = [s["id"]]
        if dfrom:
            sql += " AND m.ddoc >= ?"; params.append(dfrom)
        sql += " GROUP BY m.id ORDER BY m.ddoc"
        rows = [dict(r) for r in conn.execute(sql, params).fetchall()]
        with_costs = [r for r in rows if r["costs"]]
        # Warehouses can be in different currencies: everything is added up in
        # the base currency, or GBP and EUR would be summed as if they were one.
        goods = sum(currency.to_base(conn, r["goods"] or 0, r["cur"]) for r in with_costs)
        costs = sum(currency.to_base(conn, r["costs"] or 0, r["cur"]) for r in with_costs)
        current = s["coef"]
        suggested = round((goods + costs) / goods, 4) if goods else None
        for r in rows:
            r["coef"] = round((r["goods"] + r["costs"]) / r["goods"], 4) if r["goods"] else None
            r["estimated"] = _round((current - 1) * r["goods"]) if current else None
            r["gap"] = _round(r["costs"] - r["estimated"]) if r["estimated"] is not None else None
        return {"supplier": s["code"], "supplier_name": s["name"], "current": current,
                "dfrom": dfrom, "months": months, "base_cur": currency.base_code(conn),
                "suggested": suggested, "goods": _round(goods), "costs": _round(costs),
                "receipts_with_costs": len(with_costs), "receipts": rows}
    finally:
        conn.close()
