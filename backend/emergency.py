"""Freyja — stock orders and emergency orders.

A purchase order is a stock order (orh.otyp S, or empty) or an emergency order
(E). The reorder only ever makes stock orders. An emergency order is made from
a customer order line that cannot be served: "Emergency order" on the line.

  * the supplier's emergency lead time (trd.elead, empty = the normal one) sets
    the expected date, and its emergency surcharge (trd.esur %) is added to the
    price — the real cost of the urgency goes into the landed cost
  * the PO line is pegged to the sales order line (orl.peg): when the goods
    arrive they are held for that customer — another order cannot take them
    (picking leaves them out; a direct delivery is refused unless forced)
  * a draft emergency order to the same supplier is reused: one PO per
    supplier, however many lines are waiting
  * the minimum order value does not hold up an emergency order

Held for a sales order line = what arrived on its pegged PO lines, less what
was delivered on the line since the first of them arrived, never more than
the line still owes.
"""
from datetime import date, timedelta
from typing import Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

import audit
import auth
import numbering
import units
from core import get_conn, begin_write

router = APIRouter()

TYPES = {"S": "Stock order", "E": "Emergency order"}


def otyp_of(h) -> str:
    v = (h["otyp"] if "otyp" in h.keys() else None) or "S"
    return v if v in TYPES else "S"


# ═════════════════════════════ What is held, for whom ═════════════════════════════

def _held_line(conn, so_line):
    """(held qty, arrived, ordered, po numbers) for one open sales order line (a v_so_line row)."""
    pegs = conn.execute(
        "SELECT v.id, v.po_num, v.qty, v.qty_rcv, v.qty_transit, v.qty_open, v.qty_draft, v.fshrt, v.stat "
        "FROM v_po_line v JOIN orl o ON o.id = v.id WHERE o.peg = ? AND v.stat <> 'CANCELLED'", (so_line["id"],)).fetchall()
    if not pegs:
        return 0.0, 0.0, 0.0, []
    arrived = sum(max(p["qty_rcv"] - p["qty_transit"], 0) for p in pegs)
    ordered = sum(p["qty_rcv"] if p["fshrt"] else p["qty"] for p in pegs)
    nums = sorted({p["po_num"] for p in pegs if p["po_num"]})
    if arrived <= 1e-9:
        return 0.0, 0.0, round(ordered, 3), nums
    first = conn.execute(
        "SELECT MIN(h.dcre) FROM mvl l JOIN mvh h ON h.id = l.mvh "
        f"WHERE h.type = 'RS' AND l.fcan = 0 AND l.orl IN ({','.join('?' * len(pegs))})",
        [p["id"] for p in pegs]).fetchone()[0]
    since = conn.execute(
        "SELECT COALESCE(SUM(CASE WHEN h.type = 'DC' THEN l.qty ELSE -l.qty END), 0) FROM mvl l "
        "JOIN mvh h ON h.id = l.mvh WHERE l.orl = ? AND l.fcan = 0 AND h.type IN ('DC','RC') AND h.dcre >= ?",
        (so_line["id"], first or "")).fetchone()[0]
    held = max(0.0, min(so_line["qty_open"], arrived - max(since, 0)))
    return round(held, 3), round(arrived, 3), round(ordered, 3), nums


def held_by_line(conn, sku, loc):
    """{sales order line id: qty held for it} at this warehouse."""
    out = {}
    for r in conn.execute(
            "SELECT DISTINCT v.id, v.qty_open FROM v_so_line v JOIN orl p ON p.peg = v.id "
            "WHERE v.sku = ? AND v.loc = ? AND v.qty_open > 0", (sku, loc)):
        h = _held_line(conn, r)[0]
        if h > 1e-9:
            out[r["id"]] = h
    return out


def held_for_others(conn, sku, loc, lines=()):
    """Qty of this part at this warehouse held for sales order lines other than these."""
    keep = set(lines)
    return round(sum(q for k, q in held_by_line(conn, sku, loc).items() if k not in keep), 3)


def line_status(conn, so_line_id):
    """For a sales order line: its emergency orders and what is held for it."""
    v = conn.execute("SELECT * FROM v_so_line WHERE id = ?", (so_line_id,)).fetchone()
    if not v:
        return None
    held, arrived, ordered, nums = _held_line(conn, v)
    if not nums:
        return None
    return {"pos": nums, "ordered": ordered, "arrived": arrived, "held": held}


def check_delivery(conn, loc_id, lines, force=False):
    """A direct delivery (no picking): lines = [(so line id, sku, qty)]. Refused
    when it would take what is held for another customer's emergency order."""
    if force:
        return
    need, ids = {}, set()
    for orl, sku, qty in lines:
        need[sku] = need.get(sku, 0) + qty
        ids.add(orl)
    for sku, q in need.items():
        other = held_for_others(conn, sku, loc_id, ids)
        if other <= 1e-9:
            continue
        onhand = conn.execute("SELECT COALESCE(SUM(qty), 0) FROM stk WHERE sku = ? AND loc = ? AND sts = 'OK'",
                              (sku, loc_id)).fetchone()[0]
        if onhand - q < other - 1e-9:
            who = held_by_line(conn, sku, loc_id)
            nums = [r["num"] for r in conn.execute(
                f"SELECT DISTINCT num FROM v_so_line WHERE id IN ({','.join('?' * len(who))})", list(who))
                if r["num"]] if who else []
            raise HTTPException(409, f"PEGGED: {other:g} x {sku} arrived on an emergency order for "
                                     f"{', '.join(nums) or 'another order'} — deliver that order first, "
                                     "or deliver anyway")


# ═════════════════════════════ Making an emergency order ═════════════════════════════

def _supplier_for(conn, sku, code=None):
    if code:
        t = conn.execute("SELECT * FROM trd WHERE code = ? COLLATE NOCASE", (code.strip(),)).fetchone()
        if not t or "S" not in (t["role"] or ""):
            raise HTTPException(400, f"Supplier {code} not found")
    else:
        r = conn.execute("SELECT t.* FROM psu p JOIN trd t ON t.id = p.trd WHERE p.sku = ? AND t.fact = 1 "
                         "ORDER BY p.fdef DESC, t.name LIMIT 1", (sku,)).fetchone()
        if not r:
            r = conn.execute("SELECT t.* FROM par p JOIN cod c ON c.dom = 'par.brd' AND c.code = p.brd "
                             "JOIN trd t ON t.id = c.sdef WHERE p.sku = ? AND t.fact = 1", (sku,)).fetchone()
        if not r:
            raise HTTPException(400, f"{sku} has no supplier — add one on the part (Suppliers tab), or pick the supplier")
        t = r
    if not t["fact"]:
        raise HTTPException(400, f"{t['code']} is inactive")
    return t


def shortage(conn, v):
    """What an open sales order line is short of: what it still owes, less the
    stock it can have (on hand, less what the other open lines owe and what is
    held for other emergency orders), less what is already on emergency order for it."""
    onhand = conn.execute("SELECT COALESCE(SUM(qty), 0) FROM stk WHERE sku = ? AND loc = ? AND sts = 'OK'",
                          (v["sku"], v["loc"])).fetchone()[0]
    others = conn.execute("SELECT COALESCE(SUM(qty_open), 0) FROM v_so_line WHERE sku = ? AND loc = ? AND id <> ? "
                          "AND qty_open > 0", (v["sku"], v["loc"], v["id"])).fetchone()[0]
    free = max(0.0, onhand - others)
    held, arrived, ordered, _ = _held_line(conn, v)
    coming = max(0.0, ordered - arrived)
    return round(max(0.0, v["qty_open"] - max(free, held) - coming), 3)


class EmergencyIn(BaseModel):
    supplier: Optional[str] = None   # empty = the part's default supplier
    qty: Optional[float] = None      # empty = what the line is short of


@router.post("/api/sales/{doc_id}/lines/{line}/emergency", status_code=201)
def make_emergency(doc_id: int, line: int, body: EmergencyIn, request: Request):
    import purchasing
    conn = begin_write(get_conn())
    try:
        h = conn.execute("SELECT * FROM orh WHERE id = ? AND type = 'SO'", (doc_id,)).fetchone()
        if not h:
            raise HTTPException(404, "Sales order not found")
        if h["stat"] not in ("CONFIRMED", "PARTIAL"):
            raise HTTPException(400, f"{h['num']} is {h['stat']} — an emergency order is for a confirmed order")
        row = conn.execute("SELECT * FROM orl WHERE orh = ? AND line = ?", (doc_id, line)).fetchone()
        if not row or row["ltyp"] != "P":
            raise HTTPException(404, f"Part line {line} not found")
        v = conn.execute("SELECT * FROM v_so_line WHERE id = ?", (row["id"],)).fetchone()
        if not v or v["qty_open"] <= 1e-9:
            raise HTTPException(400, f"{h['num']} line {line} is not owed any more")
        auth.check_loc(request, row["loc"])
        qty = body.qty
        if qty is None:
            qty = shortage(conn, v)
            if qty <= 1e-9:
                raise HTTPException(400, f"{row['sku']}: enough in stock or already on emergency order for this line — "
                                         "type a quantity to order anyway")
        if qty <= 0:
            raise HTTPException(400, "Quantity must be above zero")
        s = _supplier_for(conn, row["sku"], body.supplier)
        own = conn.execute("SELECT trd FROM loc WHERE id = ?", (row["loc"],)).fetchone()["trd"]
        trk = audit.tracks(audit.track(conn, "orh", "type = 'PO' AND trd = ? AND stat = 'DRAFT'", (s["id"],)),
                           audit.track(conn, "orl", "orh IN (SELECT id FROM orh WHERE type = 'PO' AND trd = ? "
                                                    "AND stat = 'DRAFT')", (s["id"],))).start()
        po = conn.execute("SELECT id FROM orh WHERE type = 'PO' AND stat = 'DRAFT' AND otyp = 'E' AND trd = ? AND own = ? "
                          "ORDER BY id DESC LIMIT 1", (s["id"], own)).fetchone()
        if po:
            po_id = po["id"]
        else:
            loc_cur = conn.execute("SELECT cur FROM loc WHERE id = ?", (row["loc"],)).fetchone()["cur"]
            po_id = conn.execute(
                "INSERT INTO orh (num, type, stat, trd, own, cur, dcrea, cre, otyp, note) "
                "VALUES (?, 'PO', 'DRAFT', ?, ?, ?, ?, ?, 'E', ?)",
                (numbering.next_number(conn, "PO"), s["id"], own,
                 purchasing._po_currency(conn, s["id"], row["sku"], loc_cur), date.today().isoformat(),
                 auth.me_id(request), f"Emergency for {h['num']}")).lastrowid
        lead = s["elead"] if s["elead"] is not None else None
        dexp = (date.today() + timedelta(days=int(lead))).isoformat() if lead is not None else None
        dneed = row["dneed"] or date.today().isoformat()
        purchasing._add_line(conn, po_id, s["id"], row["sku"], row["loc"], qty, None, dexp, dneed)
        new = conn.execute("SELECT * FROM orl WHERE orh = ? ORDER BY line DESC LIMIT 1", (po_id,)).fetchone()
        sur = s["esur"] or 0
        if sur and new["price"] is not None:
            conn.execute("UPDATE orl SET price = ?, pprc = CASE WHEN pprc IS NULL THEN NULL ELSE ROUND(pprc * ?, 6) END "
                         "WHERE id = ?", (round(new["price"] * (1 + sur / 100), 6), 1 + sur / 100, new["id"]))
        conn.execute("UPDATE orl SET peg = ? WHERE id = ?", (row["id"], new["id"]))
        if row["prj"]:
            conn.execute("UPDATE orl SET prj = ? WHERE id = ?", (row["prj"], new["id"]))
        conn.commit()
        trk.done()
        out = purchasing._po_full(conn, po_id)
        out["added_line"] = new["line"]
        out["added_qty"] = new["qty"]
        out["surcharge"] = sur
        return out
    finally:
        conn.close()


@router.get("/api/sales/{doc_id}/lines/{line}/emergency")
def emergency_preview(doc_id: int, line: int):
    """What an emergency order for this line would be: the shortage, the
    supplier, its emergency lead time and surcharge."""
    conn = get_conn()
    try:
        row = conn.execute("SELECT l.* FROM orl l JOIN orh h ON h.id = l.orh AND h.type = 'SO' "
                           "WHERE l.orh = ? AND l.line = ?", (doc_id, line)).fetchone()
        if not row or row["ltyp"] != "P":
            raise HTTPException(404, f"Part line {line} not found")
        v = conn.execute("SELECT * FROM v_so_line WHERE id = ?", (row["id"],)).fetchone()
        try:
            s = _supplier_for(conn, row["sku"])
        except HTTPException:
            s = None
        sups = [dict(r) for r in conn.execute(
            "SELECT t.code, t.name, t.elead, t.esur, COALESCE(p.lead, t.lead) AS lead, p.fdef FROM psu p "
            "JOIN trd t ON t.id = p.trd WHERE p.sku = ? AND t.fact = 1 ORDER BY p.fdef DESC, t.name", (row["sku"],))]
        return {"sku": row["sku"], "qty_open": v["qty_open"] if v else 0,
                "short": shortage(conn, v) if v else 0, "supplier": s["code"] if s else None,
                "suppliers": sups, "status": line_status(conn, row["id"])}
    finally:
        conn.close()


class OtypIn(BaseModel):
    otyp: str


@router.post("/api/purchase-orders/{po_id}/type")
def set_type(po_id: int, body: OtypIn):
    """A draft PO changes type (a stock order made by hand that is in fact urgent…)."""
    import purchasing
    t = (body.otyp or "").strip().upper()
    if t not in TYPES:
        raise HTTPException(400, "Type: S stock order or E emergency order")
    conn = begin_write(get_conn())
    try:
        h = conn.execute("SELECT stat FROM orh WHERE id = ? AND type = 'PO'", (po_id,)).fetchone()
        if not h:
            raise HTTPException(404, "Purchase order not found")
        if h["stat"] != "DRAFT":
            raise HTTPException(400, "Only a draft changes type")
        with audit.track(conn, "orh", "id = ?", (po_id,)):
            conn.execute("UPDATE orh SET otyp = ? WHERE id = ?", (t, po_id))
            conn.commit()
        return purchasing._po_full(conn, po_id)
    finally:
        conn.close()
