"""Freyja — purchasing: part suppliers, purchase orders, receipts.

Rules (from the design sessions):
- A part can have several suppliers (psu); one default. Landed cost = price x supplier coef.
- Reorder lines become DRAFT POs grouped by supplier + own company; one PO can
  deliver to several locations (location is on the line).
- DRAFT: everything editable. SENT / PARTIAL: only expected dates; a quantity
  change = close the line short + add a new line. CLOSED / CANCELLED: read only.
- A sent line can be put ON HOLD (with a reason): it still counts as on order
  (the reorder won't propose it again) but cannot be received until released,
  and is not flagged late / overdue while held.
- Qty on order (QTO) is never stored: computed from open PO lines (views.sql).
- A receipt = one supplier + one location, lines from one or more POs.
  Stock is valued at receipt with price x coef (x exchange rate when the PO
  currency differs from the location currency). The weighted average cost is
  recalculated over all bins of the part at that location for that owner.
"""
import math
import sqlite3
from datetime import date, timedelta
from html import escape
from typing import List, Optional

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel
from core import Day, begin_write

import audit
import auth
import currency
import kits
import projects
import numbering
import pricing
import tracking
import units

from stock_moves import add_stock, remove_valued, resolve_sku, change_status, check_status, USABLE, TRANSIT

router = APIRouter()
_get_conn = None  # set by main.py (avoids a circular import)


def init(get_conn):
    global _get_conn
    _get_conn = get_conn


def conn_():
    return _get_conn()


def today() -> str:
    return date.today().isoformat()


def _trd(conn, code: str, role: Optional[str] = None, active: bool = True):
    t = conn.execute("SELECT id, code, name, role, lead, coef, mail, minv, fact FROM trd WHERE code = ?",
                     (code,)).fetchone()
    if not t:
        raise HTTPException(404, f"Third party {code} not found")
    if role and role not in t["role"]:
        raise HTTPException(400, f"{code} does not have role {role}")
    if active and not t["fact"]:
        raise HTTPException(400, f"{t['code']} — {t['name']} is inactive: it cannot be used on a new document")
    return t


def _own_loc(conn, loc_id: int):
    """A stock location (warehouse / plant) of an own company."""
    l = conn.execute(
        "SELECT l.id, l.full, l.name, l.cur, l.type, t.id AS own, t.code AS own_code, t.name AS own_name "
        "FROM loc l JOIN trd t ON t.id = l.trd WHERE l.id = ?", (loc_id,)).fetchone()
    if not l:
        raise HTTPException(404, f"Location {loc_id} not found")
    o = conn.execute("SELECT role, fact, code, name FROM trd WHERE id = ?", (l["own"],)).fetchone()
    if "O" not in o["role"]:
        raise HTTPException(400, f"Location {l['full']} does not belong to an own company")
    if not o["fact"]:
        raise HTTPException(400, f"{o['code']} — {o['name']} is inactive")
    return l


def _part(conn, sku: str):
    """The part, found by exact number or the same number in another case."""
    real = resolve_sku(conn, sku)
    p = conn.execute("SELECT sku, name, uni FROM par WHERE sku = ?", (real,)).fetchone() if real else None
    if not p:
        raise HTTPException(404, f"Part {sku} not found")
    return p


def round_order_qty(qty: float, moq: Optional[float], mult: Optional[float]):
    """Bring a quantity up to what the supplier actually sells: at least the
    minimum order quantity, and a whole number of order multiples.
    Returns (rounded qty, why) — why is None when nothing changed."""
    q = round(qty, units.QDEC)
    why = []
    if moq and q < moq:
        q = round(moq, 2)
        why.append(f"minimum order quantity {moq:g}")
    if mult and mult > 0:
        steps = math.ceil(round(q / mult, 6))
        rounded = round(steps * mult, 2)
        if rounded != q:
            q = rounded
            why.append(f"multiple of {mult:g}")
    return q, (" and ".join(why) if why else None)


def supplier_pack(conn, sku: str, supplier_id: int):
    """How this supplier sells this part, in stock units (units.pack_of), or
    None when it is not one of the part's suppliers."""
    r = conn.execute("SELECT price, lead, moq, mult, puni, pfac FROM v_psu WHERE sku = ? AND trd = ?",
                     (sku, supplier_id)).fetchone()
    if not r:
        return None
    pk = units.pack_of(r["puni"], r["pfac"], r["price"], r["moq"], r["mult"])
    pk.update({"price": r["price"], "lead": r["lead"], "moq": r["moq"], "mult": r["mult"]})
    return pk


def _effective_lead(psu_lead, trd_lead) -> int:
    for v in (psu_lead, trd_lead):
        if v is not None:
            return int(v)
    return 0


# ═════════════════════════════ Part x supplier ═════════════════════════════

def _suppliers_of(conn, sku: str):
    rows = conn.execute(
        """SELECT p.id, t.code, t.name, p.ref, p.price, p.cur, p.pdfrom, p.lead, t.lead AS trd_lead,
                  p.moq, p.mult, COALESCE(t.coef, 1) AS coef, p.fdef, t.fact, p.puni, p.pfac, a.uni AS suni
           FROM v_psu p JOIN trd t ON t.id = p.trd JOIN par a ON a.sku = p.sku WHERE p.sku = ?
           ORDER BY p.fdef DESC, t.name""", (sku,)).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["lead_eff"] = _effective_lead(r["lead"], r["trd_lead"])
        pk = units.pack_of(r["puni"], r["pfac"], r["price"], r["moq"], r["mult"])
        d["pfac"] = pk["pfac"]
        d["price_su"] = round(pk["price_su"], 6) if pk["price_su"] is not None else None
        d["pack"] = units.pack_label(r["puni"], pk["pfac"], r["suni"])
        d["fauto"] = int(bool(r["puni"]) and units.factor(r["puni"], r["suni"]) is not None)  # factor worked out
        # Landed cost per STOCK unit, so suppliers selling by the box and by the
        # piece compare on the same basis.
        d["landed"] = round(pk["price_su"] * r["coef"], 4) if pk["price_su"] is not None else None
        out.append(d)
    # Cheapest landed cost, compared within the same currency only.
    for d in out:
        same = [x["landed"] for x in out if x["landed"] is not None and x["cur"] == d["cur"]]
        d["cheapest"] = d["landed"] is not None and d["landed"] == min(same)
    return out


@router.get("/api/parts/{sku}/suppliers")
def list_part_suppliers(sku: str):
    conn = conn_()
    try:
        sku = _part(conn, sku)["sku"]
        return _suppliers_of(conn, sku)
    finally:
        conn.close()


class PartSupplierIn(BaseModel):
    supplier: Optional[str] = None     # third party code (create only)
    ref: Optional[str] = None
    price: Optional[float] = None
    cur: Optional[str] = None
    lead: Optional[int] = None
    moq: Optional[float] = None        # minimum order quantity
    mult: Optional[float] = None       # order multiple
    fdef: Optional[int] = None
    puni: Optional[str] = None         # purchase unit; empty / the stock unit = sold in the stock unit
    pfac: Optional[float] = None       # stock units in one purchase unit (packs only; standard units are worked out)
    clear: List[str] = []              # fields to empty: ref / price / cur / lead / moq / mult / puni
    dfrom: Optional[Day] = None        # the price is valid from this day (default today; history kept)


def _purchase_unit(conn, sku: str, puni: Optional[str], pfac: Optional[float]):
    """(puni, pfac) to store for a supplier of this part: the stock unit itself
    means no purchase unit; between standard units the factor is the truth
    (1 kg = 1000 g) and is not typed; a pack needs its size."""
    suni = conn.execute("SELECT uni FROM par WHERE sku = ?", (sku,)).fetchone()["uni"]
    code = units.unit_code(conn, puni) if (puni or "").strip() else None
    if not code or (suni and code.lower() == suni.lower()):
        return None, None
    known = units.factor(code, suni)
    if known is not None:
        return code, known
    if pfac is None or pfac <= 0:
        raise HTTPException(400, f"How many {suni or 'units'} in one {code}? Type the factor (e.g. 12 for a box of 12)")
    units.check_qty(conn, sku, round(pfac, 6), f"One {code}")
    return code, pfac


def _set_default(conn, sku: str, psu_id: int):
    conn.execute("UPDATE psu SET fdef = 0 WHERE sku = ? AND id <> ?", (sku, psu_id))
    conn.execute("UPDATE psu SET fdef = 1 WHERE id = ?", (psu_id,))


@router.post("/api/parts/{sku}/suppliers", status_code=201)
def add_part_supplier(sku: str, body: PartSupplierIn):
    conn = begin_write(conn_())
    try:
        sku = _part(conn, sku)["sku"]
        if not body.supplier:
            raise HTTPException(400, "Supplier code is required")
        t = _trd(conn, body.supplier.strip(), "S")
        first = not conn.execute("SELECT 1 FROM psu WHERE sku = ?", (sku,)).fetchone()
        cur = currency.check(conn, body.cur)
        if not cur:  # default: supplier's ship-from location currency
            sf = conn.execute("SELECT cur FROM loc WHERE trd = ? AND type = 'SF' AND cur IS NOT NULL LIMIT 1",
                              (t["id"],)).fetchone()
            cur = sf["cur"] if sf else None
        puni, pfac = _purchase_unit(conn, sku, body.puni, body.pfac)
        trk = audit.tracks(audit.track(conn, "psu", "sku = ?", (sku,)),
                           audit.track(conn, "prc", "side = 'P' AND sku = ?", (sku,))).start()
        try:
            c = conn.execute(
                "INSERT INTO psu (sku, trd, ref, lead, moq, mult, fdef, puni, pfac) "
                "VALUES (?, ?, ?, ?, ?, ?, 0, ?, ?)",
                (sku, t["id"], (body.ref or "").strip() or None, body.lead,
                 body.moq, body.mult, puni, pfac))
        except sqlite3.IntegrityError:
            raise HTTPException(409, f"{t['code']} is already a supplier of {sku}")
        if body.price is not None:
            if body.price < 0:
                raise HTTPException(400, "A price cannot be negative")
            pricing.set_price(conn, "P", sku, t["id"], body.price, cur, body.dfrom)
        if first or body.fdef:
            _set_default(conn, sku, c.lastrowid)   # first supplier = default automatically
        conn.commit()
        trk.done()
        return _suppliers_of(conn, sku)
    finally:
        conn.close()


@router.patch("/api/parts/{sku}/suppliers/{code}")
def update_part_supplier(sku: str, code: str, body: PartSupplierIn):
    conn = begin_write(conn_())
    try:
        t = _trd(conn, code)
        sku = _part(conn, sku)["sku"]
        row = conn.execute("SELECT id, puni, pfac, price, cur, moq, mult FROM v_psu WHERE sku = ? AND trd = ?",
                           (sku, t["id"])).fetchone()
        if not row:
            raise HTTPException(404, f"{code} is not a supplier of {sku}")
        trk = audit.tracks(audit.track(conn, "psu", "sku = ?", (sku,)),
                           audit.track(conn, "prc", "side = 'P' AND sku = ?", (sku,))).start()
        new_price, new_cur = row["price"], row["cur"]
        if body.puni is not None or body.pfac is not None or "puni" in body.clear:
            want = None if "puni" in body.clear else (body.puni if body.puni is not None else row["puni"])
            puni, pfac = _purchase_unit(conn, sku, want, body.pfac if body.pfac is not None else row["pfac"])
            conn.execute("UPDATE psu SET puni = ?, pfac = ? WHERE id = ?", (puni, pfac, row["id"]))
            if (puni or "") != (row["puni"] or ""):
                # Another unit: the price and quantities are converted so they
                # mean the same thing (16.25 a piece = 195.00 a box of 12) —
                # never silently re-read as per box. PO lines already made keep
                # the unit they were made with (frozen on the line).
                old_f = (row["pfac"] or 1) if row["puni"] else 1
                new_f = (pfac or 1) if puni else 1
                r = new_f / old_f
                price = round(row["price"] * r, 6) if row["price"] is not None and body.price is None else None
                moq = row["moq"] / r if row["moq"] else None
                mult = row["mult"] / r if row["mult"] else None
                if puni and units.whole(puni):
                    # Bought in whole boxes: a minimum of half a box is one box,
                    # a multiple smaller than a box is just "whole boxes".
                    moq = math.ceil(round(moq, 6)) if moq else None
                    mult = mult if mult and abs(mult - round(mult)) < 1e-9 and mult >= 1 else None
                conn.execute("UPDATE psu SET moq = ?, mult = ? WHERE id = ?",
                             (round(moq, 6) if moq else None, round(mult, 6) if mult else None, row["id"]))
                if price is not None:
                    new_price = price
        for f in ("ref", "lead", "moq", "mult"):
            v = getattr(body, f)
            if v is not None:
                if f in ("moq", "mult") and v < 0:
                    raise HTTPException(400, f"{f} cannot be negative")
                conn.execute(f"UPDATE psu SET {f} = ? WHERE id = ?",
                             (v.strip() or None if isinstance(v, str) else v, row["id"]))
        for f in body.clear:
            if f in ("ref", "lead", "moq", "mult"):
                conn.execute(f"UPDATE psu SET {f} = NULL WHERE id = ?", (row["id"],))
        # The price lives in the price table: a change is a new dated line, the old one is kept.
        if body.price is not None:
            if body.price < 0:
                raise HTTPException(400, "A price cannot be negative")
            new_price = body.price
        if body.cur is not None:
            new_cur = currency.check(conn, body.cur) or None
        if "price" in body.clear:
            new_price = None
        if "cur" in body.clear:
            new_cur = None
        if (new_price, new_cur) != (row["price"], row["cur"]) or body.dfrom:
            pricing.set_price(conn, "P", sku, t["id"], new_price, new_cur, body.dfrom)
        if body.fdef:
            _set_default(conn, sku, row["id"])
        conn.commit()
        trk.done()
        return _suppliers_of(conn, sku)
    finally:
        conn.close()


@router.delete("/api/parts/{sku}/suppliers/{code}")
def delete_part_supplier(sku: str, code: str):
    conn = begin_write(conn_())
    try:
        t = _trd(conn, code)
        row = conn.execute("SELECT id, fdef FROM psu WHERE sku = ? AND trd = ?", (sku, t["id"])).fetchone()
        if not row:
            raise HTTPException(404, f"{code} is not a supplier of {sku}")
        trk = audit.track(conn, "psu", "sku = ?", (sku,)).start()
        conn.execute("DELETE FROM psu WHERE id = ?", (row["id"],))
        if row["fdef"]:  # promote another supplier to default, if any
            nxt = conn.execute("SELECT id FROM psu WHERE sku = ? ORDER BY id LIMIT 1", (sku,)).fetchone()
            if nxt:
                _set_default(conn, sku, nxt["id"])
        conn.commit()
        trk.done()
        return _suppliers_of(conn, sku)
    finally:
        conn.close()


@router.get("/api/parts/{sku}/po-lines")
def part_po_lines(sku: str):
    """Open and draft PO lines for a part — the Parts Inquiry 'Open POs' tab."""
    conn = conn_()
    try:
        sku = _part(conn, sku)["sku"]
        rows = conn.execute(
            """SELECT v.po, v.po_num, v.line, v.stat, t.code AS supplier, t.name AS supplier_name,
                      l.full AS loc_full, l.name AS loc_name, v.qty, v.qty_rcv, v.qty_open, v.qty_draft,
                      v.price, v.cur, v.dexp, v.dneed, v.flate, v.fover, v.fhold, v.hold, v.qty_transit
               FROM v_po_line v JOIN trd t ON t.id = v.trd JOIN loc l ON l.id = v.loc
               WHERE v.sku = ? AND (v.qty_open > 0 OR v.qty_draft > 0 OR v.qty_transit > 0)
               ORDER BY v.dexp, v.po, v.line""", (sku,)).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


# ═════════════════════════════ Purchase orders ═════════════════════════════

def _po_header(conn, po_id: int):
    h = conn.execute(
        """SELECT h.id, h.num, h.type, h.stat, h.cur, h.dcrea, h.dsent, h.note, h.fovr,
                  COALESCE(h.otyp, 'S') AS otyp, s.elead, s.esur,
                  s.code AS supplier, s.name AS supplier_name, s.mail AS supplier_mail,
                  s.minv, s.fact AS supplier_active,
                  o.code AS own_code, o.name AS own_name, h.dep, (SELECT code FROM dep WHERE id = h.dep) AS dep_code
           FROM orh h JOIN trd s ON s.id = h.trd JOIN trd o ON o.id = h.own
           WHERE h.id = ? AND h.type = 'PO'""", (po_id,)).fetchone()
    if not h:
        raise HTTPException(404, f"Purchase order {po_id} not found")
    return h


def _po_lines(conn, po_id: int):
    rows = conn.execute(
        """SELECT v.id, v.line, v.sku, p.name, p.uni, v.loc, l.full AS loc_full, l.name AS loc_name,
                  v.qty, v.price, v.dexp, v.dneed, v.fshrt, v.fhold, v.hold,
                  v.qty_rcv, v.qty_transit, v.qty_open, v.flate, v.fover,
                  ps.price AS psu_price, ps.ref AS supplier_ref, ps.moq, ps.mult, ps.puni AS ps_puni, ps.pfac AS ps_pfac,
                  o.puni, o.pfac, o.pprc, (SELECT num FROM prj WHERE id = o.prj) AS prj_num,
                  o.dep, (SELECT code FROM dep WHERE id = o.dep) AS dep_code,
                  o.peg, (SELECT sh.num FROM orl sl JOIN orh sh ON sh.id = sl.orh WHERE sl.id = o.peg) AS peg_num,
                  (SELECT sl.line FROM orl sl WHERE sl.id = o.peg) AS peg_line,
                  (SELECT st.code FROM orl sl JOIN orh sh ON sh.id = sl.orh JOIN trd st ON st.id = sh.trd
                   WHERE sl.id = o.peg) AS peg_customer
           FROM v_po_line v
           JOIN orl o ON o.id = v.id
           JOIN par p ON p.sku = v.sku
           JOIN loc l ON l.id = v.loc
           LEFT JOIN v_psu ps ON ps.sku = v.sku AND ps.trd = v.trd
           WHERE v.po = ? ORDER BY v.line""", (po_id,)).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["ltyp"] = "P"
        pk = units.pack_of(r["ps_puni"], r["ps_pfac"], r["psu_price"], r["moq"], r["mult"])
        d["moq"], d["mult"] = pk["moq_su"], pk["mult_su"]              # in stock units, like qty
        d["fprice"] = int(pk["price_su"] is not None and r["price"] is not None
                          and abs(r["price"] - pk["price_su"]) > 1e-6)  # price differs from supplier price
        # The line in the supplier's unit: 2 BOX at 25.00 (frozen when it was made).
        d["pqty"] = round(r["qty"] / r["pfac"], 4) if r["puni"] and r["pfac"] else None
        d["pack"] = units.pack_label(r["puni"], r["pfac"], r["uni"])
        fit, _why = round_order_qty(r["qty"], pk["moq_su"], pk["mult_su"])
        d["fmult"] = int(abs(fit - r["qty"]) > 1e-9)                     # not a sellable quantity
        d["qty_fit"] = fit
        # A line closed short only counts what was actually received.
        d["qty_eff"] = r["qty_rcv"] if r["fshrt"] else r["qty"]
        d["amt"] = round((r["price"] or 0) * d["qty_eff"], 2)
        out.append(d)
    # Fee and text lines: no part, never received — charged / printed only.
    for r in conn.execute(
            "SELECT l.id, l.line, l.ltyp, l.fee, l.txt, l.qty, l.price, l.mop, l.rnt, l.rmo, c.name AS fee_name, "
            "(SELECT num FROM prj WHERE id = l.prj) AS prj_num, (SELECT num FROM rnt WHERE id = l.rnt) AS rnt_num, "
            "(SELECT num FROM orh WHERE id = l.rmo) AS rmo_num, l.dep, (SELECT code FROM dep WHERE id = l.dep) AS dep_code "
            "FROM orl l "
            "LEFT JOIN cod c ON c.dom = 'orl.fee' AND c.code = l.fee "
            "WHERE l.orh = ? AND l.ltyp IN ('F','T')", (po_id,)):
        d = dict(r)
        d.update({"sku": None, "name": r["txt"] or r["fee_name"], "qty_rcv": 0, "qty_transit": 0, "qty_open": 0,
                  "qty_eff": r["qty"],
                  "fshrt": 0, "fhold": 0, "flate": 0, "fover": 0, "fprice": 0, "fmult": 0,
                  "amt": round((r["price"] or 0) * (r["qty"] or 0), 2) if r["ltyp"] == "F" else 0})
        out.append(d)
    out.sort(key=lambda x: x["line"])
    return out


def _po_full(conn, po_id: int):
    h = dict(_po_header(conn, po_id))
    h["otyp_name"] = {"S": "Stock order", "E": "Emergency order"}.get(h["otyp"], h["otyp"])
    h["lines"] = _po_lines(conn, po_id)
    h["total"] = round(sum(l["amt"] for l in h["lines"]), 2)
    h["total_goods"] = round(sum(l["amt"] for l in h["lines"] if l["ltyp"] == "P"), 2)
    h["total_fees"] = round(h["total"] - h["total_goods"], 2)
    h["has_receipt"] = any(l["qty_rcv"] > 0 for l in h["lines"])
    # Below the supplier's minimum order value? Goods only — fees do not count.
    # An emergency order is never held up by it (5.2).
    h["fmin"] = int(bool(h["minv"]) and h["otyp"] != "E" and h["total_goods"] < (h["minv"] or 0) - 1e-9)
    return h


def _refresh_status(conn, po_id: int):
    """SENT / PARTIAL / CLOSED from what was received and closed short. A closed
    PO is reconsidered too: a cancelled receipt line or a return reopens it."""
    h = conn.execute("SELECT stat FROM orh WHERE id = ?", (po_id,)).fetchone()
    if h["stat"] not in ("SENT", "PARTIAL", "CLOSED"):
        return
    lines = conn.execute("SELECT qty, qty_rcv, fshrt FROM v_po_line WHERE po = ?", (po_id,)).fetchall()
    if lines and all(l["fshrt"] or l["qty_rcv"] >= l["qty"] for l in lines):
        new = "CLOSED"
    elif any(l["qty_rcv"] > 0 for l in lines):
        new = "PARTIAL"
    else:
        new = "SENT"
    conn.execute("UPDATE orh SET stat = ? WHERE id = ?", (new, po_id))


def _po_currency(conn, supplier_id: int, sku: Optional[str], loc_cur: Optional[str]):
    """Supplier price currency for the part, else supplier ship-from currency,
    else the delivery location currency."""
    if sku:
        r = conn.execute("SELECT cur FROM v_psu WHERE sku = ? AND trd = ? AND cur IS NOT NULL",
                         (sku, supplier_id)).fetchone()
        if r:
            return r["cur"]
    r = conn.execute("SELECT cur FROM loc WHERE trd = ? AND type = 'SF' AND cur IS NOT NULL LIMIT 1",
                     (supplier_id,)).fetchone()
    return r["cur"] if r else loc_cur


def _add_line(conn, po_id: int, supplier_id: int, sku: str, loc_id: int, qty: float,
              price: Optional[float], dexp: Optional[str], dneed: Optional[str],
              pqty: Optional[float] = None, pprc: Optional[float] = None):
    """qty / price in stock units, or pqty / pprc in the supplier's purchase
    unit (2 BOX at 25.00). Stored in stock units, with the purchase unit, its
    factor and the price per purchase unit frozen on the line."""
    sku = _part(conn, sku)["sku"]
    ps = supplier_pack(conn, sku, supplier_id)
    fac = ps["pfac"] if ps else 1.0
    if pqty is not None:
        qty = pqty * fac
    if qty is None or qty <= 0:
        raise HTTPException(400, f"{sku}: quantity must be more than 0")
    qty = round(units.check_qty(conn, sku, qty), units.QDEC)
    if ps:
        qty, _why = round_order_qty(qty, ps["moq_su"], ps["mult_su"])
    trd_lead = conn.execute("SELECT lead FROM trd WHERE id = ?", (supplier_id,)).fetchone()["lead"]
    lead = _effective_lead(ps["lead"] if ps else None, trd_lead)
    if pprc is not None:
        price = pprc / fac
    elif price is None and ps and ps["price"] is not None:
        price, pprc = ps["price_su"], ps["price"]
    if pprc is None and price is not None:
        pprc = price * fac
    # Need date = today + lead time (the earliest it can realistically come);
    # expected date defaults to it until the supplier confirms another.
    # A need date given (a customer order waiting) stays the need date; the
    # expected date is still what the lead time allows, so a late one shows.
    earliest = (date.today() + timedelta(days=lead)).isoformat()
    dneed = dneed or earliest
    dexp = dexp or max(dneed, earliest)
    line = conn.execute("SELECT COALESCE(MAX(line), 0) + 1 FROM orl WHERE orh = ?", (po_id,)).fetchone()[0]
    puni = ps["puni"] if ps else None
    conn.execute(
        "INSERT INTO orl (orh, line, sku, loc, qty, price, dexp, dneed, puni, pfac, pprc) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (po_id, line, sku, loc_id, qty, price, dexp, dneed, puni, fac if puni else None,
         round(pprc, 6) if puni and pprc is not None else None))
    # PO with no currency yet (supplier has none set): take the delivery location's.
    conn.execute("UPDATE orh SET cur = (SELECT cur FROM loc WHERE id = ?) WHERE id = ? AND cur IS NULL",
                 (loc_id, po_id))


@router.get("/api/purchase-orders")
def list_pos(stat: Optional[str] = None, supplier: Optional[str] = None, open_only: bool = False,
             otyp: Optional[str] = None):
    conn = conn_()
    try:
        sql = """SELECT h.id, h.num, h.stat, h.cur, h.dcrea, h.dsent, s.code AS supplier, s.name AS supplier_name,
                        o.name AS own_name,
                        COUNT(v.id) + (SELECT COUNT(*) FROM orl f WHERE f.orh = h.id AND f.ltyp = 'F') AS nlines,
                        COALESCE(SUM(v.qty_open), 0) AS qty_open,
                        ROUND(COALESCE(SUM(CASE WHEN v.fshrt = 1 THEN v.qty_rcv ELSE v.qty END
                                           * COALESCE(v.price, 0)), 0), 2) AS goods,
                        ROUND(COALESCE(SUM(CASE WHEN v.fshrt = 1 THEN v.qty_rcv ELSE v.qty END
                                           * COALESCE(v.price, 0)), 0)
                              + COALESCE((SELECT SUM(qty * COALESCE(price, 0)) FROM orl f
                                          WHERE f.orh = h.id AND f.ltyp = 'F'), 0), 2) AS total,
                        MAX(v.fover) AS fover, MAX(v.flate) AS flate,
                        SUM(CASE WHEN v.fhold = 1 AND v.qty_open > 0 THEN 1 ELSE 0 END) AS nhold,
                        s.minv, h.fovr, COALESCE(h.otyp, 'S') AS otyp
                 FROM orh h JOIN trd s ON s.id = h.trd JOIN trd o ON o.id = h.own
                 LEFT JOIN v_po_line v ON v.po = h.id
                 WHERE h.type = 'PO'"""
        params = []
        if stat:
            sql += " AND h.stat = ?"; params.append(stat)
        if open_only:
            sql += " AND h.stat IN ('DRAFT','SENT','PARTIAL')"
        if otyp:
            sql += " AND COALESCE(h.otyp, 'S') = ?"; params.append(otyp.strip().upper())
        if supplier:
            sql += " AND (s.code LIKE ? COLLATE NOCASE OR s.name LIKE ? COLLATE NOCASE)"
            params += [f"%{supplier}%", f"%{supplier}%"]
        sql += " GROUP BY h.id ORDER BY h.id DESC LIMIT 500"
        rows = []
        for r in conn.execute(sql, params).fetchall():
            d = dict(r)
            d["fmin"] = int(bool(d["minv"]) and d["otyp"] != "E" and d["goods"] < (d["minv"] or 0) - 1e-9)
            rows.append(d)
        return rows
    finally:
        conn.close()


class POCreate(BaseModel):
    supplier: str
    own: str        # own company code
    otyp: Optional[str] = None      # S stock order (default) · E emergency order


@router.post("/api/purchase-orders", status_code=201)
def create_po(body: POCreate, request: Request):
    """Empty DRAFT PO for an ad-hoc purchase (manual PO)."""
    conn = begin_write(conn_())
    try:
        s = _trd(conn, body.supplier.strip(), "S")
        o = _trd(conn, body.own.strip(), "O")
        otyp = (body.otyp or "S").strip().upper()
        if otyp not in ("S", "E"):
            raise HTTPException(400, "Type: S stock order or E emergency order")
        c = conn.execute("INSERT INTO orh (num, type, stat, trd, own, cur, dcrea, cre, otyp) "
                         "VALUES (?, 'PO', 'DRAFT', ?, ?, ?, ?, ?, ?)",
                         (numbering.next_number(conn, "PO"), s["id"], o["id"],
                          _po_currency(conn, s["id"], None, None), today(), auth.me_id(request), otyp))
        conn.commit()
        return _po_full(conn, c.lastrowid)
    finally:
        conn.close()


class ReorderLineIn(BaseModel):
    sku: str
    loc_id: int
    qty: float
    supplier: str
    dneed: Optional[Day] = None     # customer orders waiting: when they need it


class FromReorderIn(BaseModel):
    lines: List[ReorderLineIn]


@router.post("/api/purchase-orders/from-reorder", status_code=201)
def create_from_reorder(body: FromReorderIn, request: Request):
    """Turn selected reorder lines into DRAFT POs: one per supplier + own company."""
    if not body.lines:
        raise HTTPException(400, "No lines selected")
    conn = begin_write(conn_())
    try:
        groups = {}
        for ln in body.lines:
            s = _trd(conn, ln.supplier, "S")
            loc = _own_loc(conn, ln.loc_id)
            groups.setdefault((s["id"], loc["own"]), []).append((ln, loc))
        created = []
        for (sid, own), items in groups.items():
            cur = _po_currency(conn, sid, items[0][0].sku, items[0][1]["cur"])
            c = conn.execute("INSERT INTO orh (num, type, stat, trd, own, cur, dcrea, cre, otyp) "
                             "VALUES (?, 'PO', 'DRAFT', ?, ?, ?, ?, ?, 'S')",     # the reorder makes stock orders
                             (numbering.next_number(conn, "PO"), sid, own, cur, today(), auth.me_id(request)))
            for ln, loc in items:
                _add_line(conn, c.lastrowid, sid, ln.sku, loc["id"], ln.qty, None, None, ln.dneed)
            created.append(c.lastrowid)
        conn.commit()
        docs = [dict(r) for r in conn.execute(
            f"SELECT h.id, h.num, t.code AS supplier, t.name AS supplier_name FROM orh h JOIN trd t ON t.id = h.trd "
            f"WHERE h.id IN ({','.join('?' * len(created))}) ORDER BY h.id", created)]
        return {"created": created, "docs": docs}
    finally:
        conn.close()


@router.get("/api/purchase-orders/{po_id}")
def get_po(po_id: int):
    conn = conn_()
    try:
        return _po_full(conn, po_id)
    finally:
        conn.close()


class POAction(BaseModel):
    action: str                     # send | cancel | reopen
    override: bool = False          # send below the supplier's minimum order value
    note: Optional[str] = None      # why it was sent below the minimum


@router.post("/api/purchase-orders/{po_id}/action")
def po_action(po_id: int, body: POAction, request: Request):
    conn = begin_write(conn_())
    try:
        h = _po_full(conn, po_id)
        trk = audit.order(conn, po_id).start()
        if body.action == "send":
            import files
            files.queue(request, "PO", po_id)          # its PDF is stored once sent
            if h["stat"] != "DRAFT":
                raise HTTPException(400, f"Only a draft can be sent (PO is {h['stat']})")
            if not h["lines"]:
                raise HTTPException(400, "Add at least one line before sending")
            # a part — or a fee that is the order itself: a subcontracted operation, an equipment rental
            if not any(l["ltyp"] == "P" or (l["ltyp"] == "F" and (l.get("mop") or l.get("rnt"))) for l in h["lines"]):
                raise HTTPException(400, "Add at least one part before sending")
            missing = [l["sku"] for l in h["lines"] if l["ltyp"] == "P" and l["price"] is None]
            if missing:
                raise HTTPException(400, f"Price missing on: {', '.join(missing)}")
            import departments
            departments.check_order(conn, po_id, "Sending the PO")
            # Minimum order value: the PO stays a draft until it reaches it, or
            # until someone sends it below the minimum on purpose (with a reason).
            minv = h["minv"] if h["otyp"] != "E" else None      # an emergency order goes whatever its value
            if minv and h["total_goods"] < minv - 1e-9 and not body.override:
                raise HTTPException(400,
                    f"Below {h['supplier']}'s minimum order value: {h['cur'] or ''} {h['total_goods']:,.2f} "
                    f"of {h['cur'] or ''} {minv:,.2f}. Add lines, or send it anyway with a reason.")
            if body.override and minv and h["total_goods"] < minv - 1e-9:
                if not (body.note or "").strip():
                    raise HTTPException(400, "Give a reason for sending below the minimum order value")
                conn.execute("UPDATE orh SET fovr = 1, note = ? WHERE id = ?", (body.note.strip(), po_id))
            conn.execute("UPDATE orh SET stat = 'SENT', dsent = ? WHERE id = ?", (auth.now(), po_id))
        elif body.action == "cancel":
            if h["stat"] in ("CLOSED", "CANCELLED"):
                raise HTTPException(400, f"PO is already {h['stat']}")
            if h["has_receipt"]:
                raise HTTPException(400, "Goods already received — close the open lines short instead")
            conn.execute("UPDATE orh SET stat = 'CANCELLED' WHERE id = ?", (po_id,))
        elif body.action == "reopen":
            if h["stat"] != "SENT" or h["has_receipt"]:
                raise HTTPException(400, "Only a sent PO with no receipt can go back to draft")
            conn.execute("UPDATE orh SET stat = 'DRAFT', dsent = NULL WHERE id = ?", (po_id,))
        else:
            raise HTTPException(400, f"Unknown action {body.action}")
        conn.commit()
        trk.done()
        return _po_full(conn, po_id)
    finally:
        conn.close()


class POLineIn(BaseModel):
    ltyp: Optional[str] = None     # P part (default) · F fee · T text
    fee: Optional[str] = None      # F: fee type (cod dom 'orl.fee')
    txt: Optional[str] = None      # F / T: description or text
    sku: Optional[str] = None
    loc_id: Optional[int] = None
    qty: Optional[float] = None
    price: Optional[float] = None
    pqty: Optional[float] = None   # qty in the purchase unit (2 BOX) — instead of qty
    pprc: Optional[float] = None   # price per purchase unit — instead of price
    dexp: Optional[Day] = None
    dneed: Optional[Day] = None
    fshrt: Optional[int] = None
    fhold: Optional[int] = None    # 1 = put on hold, 0 = release
    hold: Optional[str] = None     # reason for the hold
    prj: Optional[str] = None      # the project it is bought for (PR26-00001); '' on a PATCH takes it off


@router.post("/api/purchase-orders/{po_id}/lines", status_code=201)
def add_po_line(po_id: int, body: POLineIn):
    conn = begin_write(conn_())
    try:
        h = _po_header(conn, po_id)
        trk = audit.order(conn, po_id).start()
        if h["stat"] not in ("DRAFT", "SENT", "PARTIAL"):
            raise HTTPException(400, f"PO is {h['stat']} — no new lines")
        t = (body.ltyp or "P").upper()
        before = conn.execute("SELECT COALESCE(MAX(line), 0) FROM orl WHERE orh = ?", (po_id,)).fetchone()[0]
        pid = projects.check_for_order(conn, body.prj) if body.prj and t in ("P", "F") else None

        def tag():
            if pid:
                conn.execute("UPDATE orl SET prj = ? WHERE orh = ? AND line > ? AND ltyp IN ('P','F')", (pid, po_id, before))
        if t in ("F", "T"):
            _add_extra_line(conn, po_id, t, body)
            tag()
            conn.commit()
            trk.done()
            return _po_full(conn, po_id)
        if t != "P":
            raise HTTPException(400, "Line type on a PO is P (part), F (fee) or T (text)")
        if not body.sku or not body.loc_id:
            raise HTTPException(400, "Part and delivery location are required")
        loc = _own_loc(conn, body.loc_id)
        own_id = conn.execute("SELECT own FROM orh WHERE id = ?", (po_id,)).fetchone()["own"]
        if loc["own"] != own_id:
            raise HTTPException(400, f"{loc['full']} is not a location of {h['own_name']}")
        sid = conn.execute("SELECT trd FROM orh WHERE id = ?", (po_id,)).fetchone()["trd"]
        part = conn.execute("SELECT sku, ptyp, kmake FROM par WHERE sku = ? COLLATE NOCASE", (body.sku.strip(),)).fetchone()
        if part and kits.is_sales_kit(part):
            # A kit is bought as its components (its bill of materials), at the supplier's prices.
            if body.qty is None or body.qty <= 0:
                raise HTTPException(400, "Quantity must be above zero")
            comps, _ = kits.content(conn, part["sku"], body.qty)
            for c in comps:
                _add_line(conn, po_id, sid, c["sku"], loc["id"], c["qty"], None, body.dexp, body.dneed, None, None)
        else:
            _add_line(conn, po_id, sid, body.sku.strip(), loc["id"], body.qty, body.price, body.dexp, body.dneed,
                      body.pqty, body.pprc)
        tag()
        _refresh_status(conn, po_id)
        conn.commit()
        trk.done()
        return _po_full(conn, po_id)
    finally:
        conn.close()


def _add_extra_line(conn, po_id, t, body):
    """A fee the supplier charges (freight, packing…) or a text for the supplier.
    Delivered nowhere: the fee is paid when the supplier invoices it — as a cost
    invoice allocated to the receipt, so it lands in the cost of the goods."""
    txt = (body.txt or "").strip() or None
    fee, price, qty = None, None, 1.0
    if t == "F":
        fee = (body.fee or "").strip().upper()
        f = conn.execute("SELECT name, num FROM cod WHERE dom = 'orl.fee' AND code = ? AND fact = 1", (fee,)).fetchone()
        if not f:
            raise HTTPException(400, "Pick a fee type (Parameters > Codes > Fee types)")
        price = body.price if body.price is not None else f["num"]
        if price is None:
            raise HTTPException(400, f"Type the amount of the {f['name'].lower()} fee")
        qty = round(body.qty, units.QDEC) if body.qty and body.qty > 0 else 1.0
        txt = txt or f["name"]
    elif not txt:
        raise HTTPException(400, "Type the text of the line")
    loc = conn.execute("SELECT loc FROM orl WHERE orh = ? ORDER BY line LIMIT 1", (po_id,)).fetchone()
    loc_id = body.loc_id or (loc["loc"] if loc else None)
    if not loc_id:
        own = conn.execute("SELECT own FROM orh WHERE id = ?", (po_id,)).fetchone()["own"]
        r = conn.execute("SELECT id FROM loc WHERE trd = ? ORDER BY full LIMIT 1", (own,)).fetchone()
        loc_id = r["id"] if r else None
    line = (conn.execute("SELECT MAX(line) FROM orl WHERE orh = ?", (po_id,)).fetchone()[0] or 0) + 1
    conn.execute("INSERT INTO orl (orh, line, ltyp, loc, qty, price, fee, txt) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                 (po_id, line, t, loc_id, qty, price, fee, txt))


@router.patch("/api/purchase-orders/{po_id}/lines/{line}")
def update_po_line(po_id: int, line: int, body: POLineIn):
    conn = begin_write(conn_())
    try:
        h = _po_header(conn, po_id)
        trk = audit.order(conn, po_id).start()
        x = conn.execute("SELECT * FROM orl WHERE orh = ? AND line = ?", (po_id, line)).fetchone()
        if x and body.prj is not None:
            # The project of a line can change at any time: it moves no stock, no money.
            if h["stat"] == "CANCELLED":
                raise HTTPException(400, "PO is cancelled — read only")
            conn.execute("UPDATE orl SET prj = ? WHERE id = ?",
                         (projects.check_for_order(conn, body.prj) if body.prj.strip() else None, x["id"]))
            if set(getattr(body, "model_fields_set", None) or body.__fields_set__) <= {"prj"}:
                conn.commit()
                trk.done()
                return _po_full(conn, po_id)
        if x and x["ltyp"] in ("F", "T"):
            # Fees and texts: editable while the PO is a draft.
            if h["stat"] != "DRAFT":
                raise HTTPException(400, "PO already sent: fee and text lines can no longer change")
            sets, vals = [], []
            if body.qty is not None and x["ltyp"] == "F":
                if body.qty <= 0:
                    raise HTTPException(400, "Quantity must be more than 0")
                sets.append("qty = ?"); vals.append(round(body.qty, units.QDEC))
            if body.price is not None and x["ltyp"] == "F":
                sets.append("price = ?"); vals.append(body.price)
            if body.txt is not None:
                sets.append("txt = ?"); vals.append(body.txt.strip() or None)
            if sets:
                conn.execute(f"UPDATE orl SET {', '.join(sets)} WHERE id = ?", (*vals, x["id"]))
                conn.commit()
                trk.done()
            return _po_full(conn, po_id)
        l = conn.execute("SELECT * FROM v_po_line WHERE po = ? AND line = ?", (po_id, line)).fetchone()
        if not l:
            raise HTTPException(404, f"Line {line} not found on PO {po_id}")
        stat = h["stat"]
        if stat in ("CLOSED", "CANCELLED"):
            raise HTTPException(400, f"PO is {stat} — read only")
        sets, vals = [], []
        o = conn.execute("SELECT puni, pfac FROM orl WHERE id = ?", (l["id"],)).fetchone()
        fac = o["pfac"] if o["puni"] and o["pfac"] else 1.0
        if stat == "DRAFT":
            qty = body.pqty * fac if body.pqty is not None else body.qty
            if qty is not None:
                if qty <= 0:
                    raise HTTPException(400, "Quantity must be more than 0")
                units.check_qty(conn, l["sku"], qty)
                sets.append("qty = ?"); vals.append(round(qty, units.QDEC))
            if body.pprc is not None:
                sets.append("price = ?"); vals.append(body.pprc / fac)
                sets.append("pprc = ?"); vals.append(body.pprc if o["puni"] else None)
            elif body.price is not None:
                sets.append("price = ?"); vals.append(body.price)
                sets.append("pprc = ?"); vals.append(round(body.price * fac, 6) if o["puni"] else None)
            if body.loc_id is not None:
                loc = _own_loc(conn, body.loc_id)
                if loc["own"] != l["own"]:
                    raise HTTPException(400, f"{loc['full']} is not a location of {h['own_name']}")
                sets.append("loc = ?"); vals.append(loc["id"])
            if body.dneed is not None:
                sets.append("dneed = ?"); vals.append(body.dneed or None)
            if body.fhold:
                raise HTTPException(400, "A draft line cannot be put on hold — edit or delete it instead")
        else:  # SENT / PARTIAL
            if any(v is not None for v in (body.qty, body.price, body.pqty, body.pprc, body.loc_id, body.dneed)):
                raise HTTPException(400, "PO already sent: only the expected date can change. "
                                         "For a new quantity, close the line short and add a new line.")
            if body.fshrt is not None:
                if l["fshrt"] and not body.fshrt:
                    raise HTTPException(400, "A line closed short cannot be reopened — add a new line")
                if body.fshrt and l["qty_rcv"] >= l["qty"]:
                    raise HTTPException(400, "Line is already fully received")
                sets.append("fshrt = ?"); vals.append(1 if body.fshrt else 0)
                if body.fshrt:   # closing short ends any hold
                    sets.append("fhold = 0")
            if body.fhold is not None:
                if body.fhold:
                    if l["fshrt"] or l["qty_open"] <= 0:
                        raise HTTPException(400, "Only a line still expected can be put on hold")
                    sets.append("fhold = 1"); sets.append("hold = ?"); vals.append((body.hold or "").strip() or None)
                else:
                    sets.append("fhold = 0"); sets.append("hold = NULL")
            elif body.hold is not None and l["fhold"]:
                sets.append("hold = ?"); vals.append(body.hold.strip() or None)
        if body.dexp is not None:
            sets.append("dexp = ?"); vals.append(body.dexp or None)
        if sets:
            conn.execute(f"UPDATE orl SET {', '.join(sets)} WHERE id = ?", (*vals, l["id"]))
            _refresh_status(conn, po_id)
            conn.commit()
            trk.done()
        return _po_full(conn, po_id)
    finally:
        conn.close()


@router.delete("/api/purchase-orders/{po_id}/lines/{line}")
def delete_po_line(po_id: int, line: int):
    conn = begin_write(conn_())
    try:
        h = _po_header(conn, po_id)
        trk = audit.order(conn, po_id).start()
        if h["stat"] != "DRAFT":
            raise HTTPException(400, "Lines can only be deleted on a draft — close it short instead")
        conn.execute("DELETE FROM orl WHERE orh = ? AND line = ?", (po_id, line))
        conn.commit()
        trk.done()
        return _po_full(conn, po_id)
    finally:
        conn.close()


# ═════════════════════════════ Receipts ═════════════════════════════

@router.get("/api/receipts/open-lines")
def receipt_open_lines(supplier: str, loc_id: int, type: str = "RS"):
    """RS: PO lines still expected at this location.
    RT: PO lines already received there, i.e. what can be sent back."""
    if type not in ("RS", "RT"):
        raise HTTPException(400, "Type must be RS (receipt) or RT (return to supplier)")
    conn = conn_()
    try:
        s = _trd(conn, supplier, "S", active=False)
        loc = _own_loc(conn, loc_id)
        having = "v.qty_open > 0 AND v.fhold = 0" if type == "RS" else "v.qty_rcv > 0"
        rows = conn.execute(
            f"""SELECT v.id AS orl, v.po, v.po_num, v.line, v.sku, p.name, p.uni, p.trk, v.qty, v.qty_rcv, v.qty_open,
                      v.price, v.cur, v.dexp, v.fover, o.puni, o.pfac, o.peg,
                      (SELECT sh.num FROM orl sl JOIN orh sh ON sh.id = sl.orh WHERE sl.id = o.peg) AS peg_num,
                      (SELECT st.code FROM orl sl JOIN orh sh ON sh.id = sl.orh JOIN trd st ON st.id = sh.trd
                       WHERE sl.id = o.peg) AS peg_customer,
                      (SELECT COALESCE(otyp, 'S') FROM orh WHERE id = v.po) AS otyp,
                      (SELECT bin FROM stk WHERE sku = v.sku AND loc = v.loc AND own = v.own AND bin IS NOT NULL
                       ORDER BY qty DESC LIMIT 1) AS bin
               FROM v_po_line v JOIN par p ON p.sku = v.sku JOIN orl o ON o.id = v.id
               WHERE v.trd = ? AND v.loc = ? AND {having}
               ORDER BY v.dexp, v.po, v.line""", (s["id"], loc["id"])).fetchall()
        held = conn.execute(
            "SELECT po, po_num, line, sku, hold FROM v_po_line WHERE trd = ? AND loc = ? AND qty_open > 0 AND fhold = 1 "
            "ORDER BY po, line", (s["id"], loc["id"])).fetchall()
        return {"loc_cur": loc["cur"], "coef": s["coef"] if s["coef"] is not None else 1,
                "lines": [dict(r) for r in rows], "held": [dict(r) for r in held] if type == "RS" else []}
    finally:
        conn.close()


class ReceiptLineIn(BaseModel):
    orl: int
    qty: float
    bin: Optional[str] = None
    sts: Optional[str] = None       # RT: the stock status it goes back from (damaged, quarantine...)
    nums: Optional[str] = None      # serial / lot numbers (tracked part); empty = worked out


class ReceiptIn(BaseModel):
    supplier: str
    loc_id: int
    type: str = "RS"                 # RS receipt · RT return to supplier
    ddoc: Optional[Day] = None
    rate: Optional[float] = None     # PO currency -> location currency, when they differ
    note: Optional[str] = None       # reason, for a return
    lines: List[ReceiptLineIn]


def _receive_into_stock(conn, sku: str, own: int, loc: int, qty: float, unit_cost: float,
                        bin_: Optional[str], ddoc: str):
    """Same stock + average cost rule as every other movement (stock_moves.add_stock)."""
    return add_stock(conn, sku, own, loc, qty, unit_cost, bin_, ddoc)


@router.post("/api/receipts", status_code=201)
def post_receipt(body: ReceiptIn, request: Request):
    """RS: receive open PO lines. RT: send received goods back to the supplier
    (stock out at the PO line's landed cost; the PO line reopens)."""
    conn = begin_write(conn_())
    try:
        mvh_id = _post_receipt(conn, request, body)
        if body.type == "RS":
            import invoicing
            invoicing.auto_draft(conn, request, mvh_id)      # its invoice to receive (setting)
        conn.commit()
        return _receipt_full(conn, mvh_id)
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _post_receipt(conn, request, body: ReceiptIn, transit: bool = False, eta: Optional[str] = None):
    """Receipt / return document. transit=True: the goods are invoiced and on
    their way (supplier invoice in advance) — they enter stock In transit, not
    usable, and come in later with an arrival. Returns the document id."""
    if body.type not in ("RS", "RT"):
        raise HTTPException(400, "Type must be RS (receipt) or RT (return to supplier)")
    out = body.type == "RT"
    word = "returning" if out else "receiving"
    lines = [l for l in body.lines if l.qty and l.qty > 0]
    if not lines:
        raise HTTPException(400, f"Enter a quantity on at least one line")
    note = (body.note or "").strip() or None
    if out and not note:
        raise HTTPException(400, "A reason is required for a return")
    s = _trd(conn, body.supplier, "S", active=not out)   # a return to an inactive supplier is fine
    loc = _own_loc(conn, body.loc_id)
    ddoc = body.ddoc or today()
    coef = s["coef"] if s["coef"] is not None else 1
    ids = [l.orl for l in lines]
    if len(ids) != len(set(ids)):
        raise HTTPException(400, "The same PO line appears twice")
    po_lines = {r["id"]: r for r in conn.execute(
        f"SELECT * FROM v_po_line WHERE id IN ({','.join('?' * len(ids))})", ids).fetchall()}
    curs = set()
    for l in lines:
        pl = po_lines.get(l.orl)
        if not pl:
            raise HTTPException(404, f"PO line {l.orl} not found")
        where = f"{pl['po_num'] or 'PO ' + str(pl['po'])} line {pl['line']} ({pl['sku']})"
        units.check_qty(conn, pl["sku"], l.qty, where)
        if pl["trd"] != s["id"]:
            raise HTTPException(400, f"{where} is not from supplier {s['code']}")
        if pl["loc"] != loc["id"]:
            raise HTTPException(400, f"{where} is not delivered to {loc['full']}")
        if not out and pl["fhold"]:
            raise HTTPException(400, f"{where} is on hold — release it on the PO first")
        room = pl["qty_rcv"] if out else pl["qty_open"]
        if round(l.qty, units.QDEC) > room + 1e-9:
            raise HTTPException(400, f"{where}: {'invoicing' if transit else word} {l.qty:g} but only {room:g} "
                                     f"{'received' if out else 'open'}")
        if pl["price"] is None:
            raise HTTPException(400, f"{where}: no price on the PO line")
        curs.add(pl["cur"])
    if len(curs) > 1:
        raise HTTPException(400, f"Lines in different currencies ({', '.join(sorted(map(str, curs)))}) — one document per currency")
    po_cur = curs.pop()
    rate = 1.0
    if po_cur and loc["cur"] and po_cur != loc["cur"]:
        if not body.rate or body.rate <= 0:
            raise HTTPException(400, f"PO in {po_cur}, stock in {loc['cur']}: enter the exchange rate "
                                     f"(1 {po_cur} = ? {loc['cur']})")
        rate = body.rate

    c = conn.execute("INSERT INTO mvh (num, type, trd, loc, ddoc, rate, note, cre, deta) "
                     "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                     (numbering.next_number(conn, body.type), body.type, s["id"], loc["id"], ddoc,
                      rate if rate != 1.0 else None, note, auth.me_id(request), eta if transit else None))
    mvh_id = c.lastrowid
    for n, l in enumerate(lines, start=1):
        pl = po_lines[l.orl]
        unit_cost = round(pl["price"] * rate * coef, 6)
        qty = round(l.qty, units.QDEC)
        bin_ = None if transit else ((l.bin or "").strip() or None)
        sts = TRANSIT if transit else (check_status(l.sts, allow_transit=True) if out else USABLE)
        ml_id = conn.execute("INSERT INTO mvl (mvh, line, orl, sku, qty, val, bin, finv, sts) VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?)",
                             (mvh_id, n, pl["id"], pl["sku"], qty, unit_cost, bin_, None if sts == USABLE else sts)).lastrowid
        where = f"{pl['po_num'] or 'PO ' + str(pl['po'])} line {pl['line']} ({pl['sku']})"
        if out:
            remove_valued(conn, pl["sku"], pl["own"], loc["id"], qty, unit_cost, bin_, ddoc, where, sts)
        else:
            add_stock(conn, pl["sku"], pl["own"], loc["id"], qty, unit_cost, bin_, ddoc, sts)
        tracking.record(conn, ml_id, l.nums)
        if transit and eta:
            conn.execute("UPDATE orl SET dexp = ? WHERE id = ?", (eta, pl["id"]))
    for po in {po_lines[l.orl]["po"] for l in lines}:
        _refresh_status(conn, po)
    return mvh_id


def transit_left(conn, mvl_id: int) -> float:
    """What is still on its way on a receipt line in transit: its quantity
    minus the arrivals, capped by what really is in transit for that part
    there (a return or a write-off from transit takes some away)."""
    r = conn.execute(
        """SELECT ml.qty, ml.sku, ml.fcan, m.loc, h.own,
                  (SELECT COALESCE(SUM(a.qty), 0) FROM mvl a WHERE a.src = ml.id AND a.fcan = 0) AS arrived
           FROM mvl ml JOIN mvh m ON m.id = ml.mvh JOIN orl o ON o.id = ml.orl JOIN orh h ON h.id = o.orh
           WHERE ml.id = ? AND ml.sts = 'IT'""", (mvl_id,)).fetchone()
    if not r or r["fcan"]:
        return 0.0
    there = conn.execute("SELECT COALESCE(SUM(qty), 0) FROM stk WHERE sku = ? AND own = ? AND loc = ? AND sts = 'IT'",
                         (r["sku"], r["own"], r["loc"])).fetchone()[0]
    return round(max(0.0, min(r["qty"] - r["arrived"], there)), units.QDEC)


class ArrivalLineIn(BaseModel):
    line: int
    qty: float
    bin: Optional[str] = None


class ArrivalIn(BaseModel):
    ddoc: Optional[Day] = None
    note: Optional[str] = None
    lines: List[ArrivalLineIn]


@router.post("/api/receipts/{mvh_id}/arrive", status_code=201)
def post_arrival(mvh_id: int, body: ArrivalIn, request: Request):
    """Goods in transit have landed: they go from In transit to usable stock at
    the value they already carry (set by the invoice, corrected by any freight
    or customs allocated meanwhile). Part can arrive now and the rest later."""
    conn = begin_write(conn_())
    try:
        h = conn.execute("SELECT m.*, l.full AS loc_full FROM mvh m JOIN loc l ON l.id = m.loc "
                         "WHERE m.id = ? AND m.type = 'RS'", (mvh_id,)).fetchone()
        if not h:
            raise HTTPException(404, "Receipt not found")
        auth.check_loc(request, h["loc"], h["loc_full"])
        lines = [l for l in body.lines if l.qty and l.qty > 0]
        if not lines:
            raise HTTPException(400, "Enter the quantity that arrived on at least one line")
        ddoc = body.ddoc or today()
        own = None
        todo = []
        for l in lines:
            ml = conn.execute("SELECT ml.*, h.own FROM mvl ml JOIN orl o ON o.id = ml.orl JOIN orh h ON h.id = o.orh "
                              "WHERE ml.mvh = ? AND ml.line = ?", (mvh_id, l.line)).fetchone()
            if not ml or ml["sts"] != TRANSIT:
                raise HTTPException(400, f"{h['num']} line {l.line} is not in transit")
            qty = round(l.qty, units.QDEC)
            left = transit_left(conn, ml["id"])
            if qty > left + 1e-9:
                raise HTTPException(400, f"{h['num']} line {l.line} ({ml['sku']}): only {left:g} still in transit")
            units.check_qty(conn, ml["sku"], l.qty, f"Line {l.line}")
            own = ml["own"]
            todo.append((ml, qty, (l.bin or "").strip() or None))
        a = conn.execute(
            "INSERT INTO mvh (num, type, trd, loc, dest, ddoc, note, cre, lnk) VALUES (?, 'TR', ?, ?, ?, ?, ?, ?, ?)",
            (numbering.next_number(conn, "TR"), own, h["loc"], h["loc"], ddoc,
             (body.note or "").strip() or f"Arrival of {h['num']} (was in transit)", auth.me_id(request), mvh_id)
        ).lastrowid
        for n, (ml, qty, bin_) in enumerate(todo, start=1):
            unit, _ = change_status(conn, ml["sku"], ml["own"], h["loc"], qty, TRANSIT, None, USABLE, bin_, ddoc,
                                    f"{h['num']} line {ml['line']}")
            na = conn.execute("INSERT INTO mvl (mvh, line, orl, sku, qty, val, bin2, sts, sts2, src) "
                              "VALUES (?, ?, ?, ?, ?, ?, ?, 'IT', 'OK', ?)",
                              (a, n, ml["orl"], ml["sku"], qty, round(unit, 6), bin_, ml["id"])).lastrowid
            tracking.record(conn, na)
        conn.commit()
        out = _receipt_full(conn, mvh_id)
        out["arrival"] = conn.execute("SELECT num FROM mvh WHERE id = ?", (a,)).fetchone()["num"]
        return out
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


@router.post("/api/receipts/{mvh_id}/lines/{line}/cancel")
def cancel_receipt_line(mvh_id: int, line: int):
    """Cancel one line of a receipt / return: it stays visible, marked cancelled,
    with no effect on stock. The stock and the average cost go back to where they
    were, the PO line reopens, and the line is no longer invoice-ready."""
    conn = begin_write(conn_())
    try:
        h = conn.execute("SELECT id, type, loc, ddoc FROM mvh WHERE id = ? AND type IN ('RS','RT')",
                         (mvh_id,)).fetchone()
        if not h:
            raise HTTPException(404, f"Receipt {mvh_id} not found")
        l = conn.execute("SELECT * FROM mvl WHERE mvh = ? AND line = ?", (mvh_id, line)).fetchone()
        if not l:
            raise HTTPException(404, f"Line {line} not found on receipt {mvh_id}")
        if l["fcan"]:
            raise HTTPException(400, f"Line {line} is already cancelled")
        inv = conn.execute("SELECT i.ref FROM inl x JOIN inh i ON i.id = x.inh "
                           "WHERE x.mvl = ? AND COALESCE(i.mst, '') <> 'W'", (l["id"],)).fetchone()
        if inv:
            raise HTTPException(400, f"Line {line} is already on invoice {inv['ref']} — credit the invoice first")
        cost = conn.execute("SELECT COUNT(*) FROM coa WHERE mvl = ?", (l["id"],)).fetchone()[0]
        if cost:
            raise HTTPException(400, f"Line {line} carries allocated costs — remove them first")
        own = conn.execute("SELECT own FROM orl o JOIN orh x ON x.id = o.orh WHERE o.id = ?",
                           (l["orl"],)).fetchone()
        if not own:
            raise HTTPException(400, f"Line {line} is not linked to a purchase order")
        where = f"Line {line} ({l['sku']})"
        trk = audit.track(conn, "mvl", "id = ?", (l["id"],)).start()
        sts = l["sts"] or USABLE
        if conn.execute("SELECT 1 FROM mvl WHERE src = ? AND fcan = 0", (l["id"],)).fetchone():
            raise HTTPException(400, f"Line {line} has already arrived (partly) — it cannot be cancelled")
        if h["type"] == "RS":     # undo a receipt: take the goods back out
            remove_valued(conn, l["sku"], own["own"], h["loc"], l["qty"], l["val"] or 0, l["bin"], today(), where, sts)
        else:                      # undo a return: put the goods back in
            add_stock(conn, l["sku"], own["own"], h["loc"], l["qty"], l["val"] or 0, l["bin"], today(), sts)
        conn.execute("UPDATE mvl SET fcan = 1, finv = 0 WHERE id = ?", (l["id"],))
        import invoicing
        invoicing.consume_drafts(conn, l["id"], l["qty"])     # off its invoice to receive
        po = conn.execute("SELECT orh FROM orl WHERE id = ?", (l["orl"],)).fetchone()["orh"]
        _refresh_status(conn, po)
        conn.commit()
        trk.done()
        return _receipt_full(conn, mvh_id)
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


# Receipt status is NOT stored: it is worked out from the lines, so it can never
# drift. TO INVOICE -> PART INVOICED -> INVOICED, or CANCELLED when nothing is left.
RECEIPT_STATUS = {
    "CANCELLED": "Cancelled",
    "TO_INV": "To invoice",
    "PART_INV": "Partly invoiced",
    "EXPECTED": "Waiting for supplier invoice",
    "INVOICED": "Invoiced",
}


# Qty of a receipt line on posted invoices / on invoices to receive.
_INV_Q = ("SELECT COALESCE(SUM(x.qty), 0) FROM inl x JOIN inh i ON i.id = x.inh "
          "WHERE x.mvl = ml.id AND COALESCE(i.mst, '') <> 'W'")
_DRAFT_Q = ("SELECT COALESCE(SUM(x.qty), 0) FROM inl x JOIN inh i ON i.id = x.inh "
            "WHERE x.mvl = ml.id AND i.mst = 'W'")


def _receipt_stat(conn, mvh_id: int):
    rows = conn.execute(
        f"""SELECT ml.fcan, ml.qty, ({_INV_Q}) AS inv, ({_DRAFT_Q}) AS drf
           FROM mvl ml WHERE ml.mvh = ?""", (mvh_id,)).fetchall()
    live = [r for r in rows if not r["fcan"]]
    ncan = len(rows) - len(live)
    if not live:
        code = "CANCELLED"
    elif all(r["inv"] >= r["qty"] - 1e-7 for r in live):
        code = "INVOICED"
    elif not any(r["inv"] for r in live) and all(r["inv"] + r["drf"] >= r["qty"] - 1e-7 for r in live):
        code = "EXPECTED"
    elif any(r["inv"] for r in live):
        code = "PART_INV"
    else:
        code = "TO_INV"
    return code, RECEIPT_STATUS[code], ncan


def _receipt_full(conn, mvh_id: int):
    h = conn.execute(
        """SELECT m.id, m.num, m.type, m.ddoc, m.note, m.rate, m.deta, t.code AS supplier, t.name AS supplier_name,
                  l.full AS loc_full, l.name AS loc_name, l.cur, l.id AS loc_id
           FROM mvh m JOIN trd t ON t.id = m.trd JOIN loc l ON l.id = m.loc
           WHERE m.id = ? AND m.type IN ('RS','RT')""", (mvh_id,)).fetchone()
    if not h:
        raise HTTPException(404, f"Receipt {mvh_id} not found")
    lines = conn.execute(
        """SELECT ml.id AS mvl, ml.line, ml.sku, p.name, p.uni, ml.qty, ml.val, ml.bin, ml.finv, ml.fcan, ml.sts,
                  o.orh AS po, (SELECT num FROM orh WHERE id = o.orh) AS po_num, o.line AS po_line,
                  (SELECT GROUP_CONCAT(i.ref, ', ') FROM inl x JOIN inh i ON i.id = x.inh
                    WHERE x.mvl = ml.id AND COALESCE(i.mst, '') <> 'W') AS invoice,
                  (SELECT COALESCE(SUM(x.qty), 0) FROM inl x JOIN inh i ON i.id = x.inh
                    WHERE x.mvl = ml.id AND COALESCE(i.mst, '') <> 'W') AS qty_inv,
                  (SELECT COALESCE(SUM(x.qty), 0) FROM inl x JOIN inh i ON i.id = x.inh
                    WHERE x.mvl = ml.id AND i.mst = 'W') AS qty_draft,
                  (SELECT GROUP_CONCAT(i.num, ', ') FROM inl x JOIN inh i ON i.id = x.inh
                    WHERE x.mvl = ml.id AND i.mst = 'W') AS draft
           FROM mvl ml JOIN par p ON p.sku = ml.sku LEFT JOIN orl o ON o.id = ml.orl
           WHERE ml.mvh = ? ORDER BY ml.line""", (mvh_id,)).fetchall()
    d = dict(h)
    d["lines"] = [dict(r) for r in lines]
    for ln in d["lines"]:
        ln["transit_left"] = transit_left(conn, ln["mvl"]) if ln["sts"] == TRANSIT else 0.0
    d["transit_left"] = round(sum(ln["transit_left"] for ln in d["lines"]), 2)
    d["arrivals"] = [dict(r) for r in conn.execute(
        "SELECT id, num, ddoc FROM mvh WHERE lnk = ? AND type = 'TR' ORDER BY id", (mvh_id,))]
    d["total"] = round(sum(r["qty"] * (r["val"] or 0) for r in lines if not r["fcan"]), 2)
    d["stat"], d["stat_name"], d["ncancelled"] = _receipt_stat(conn, mvh_id)
    d["drafts"] = [dict(r) for r in conn.execute(
        """SELECT DISTINCT i.id, i.num FROM inl x JOIN inh i ON i.id = x.inh JOIN mvl ml ON ml.id = x.mvl
           WHERE ml.mvh = ? AND i.mst = 'W' ORDER BY i.id""", (mvh_id,))]
    return d


@router.get("/api/receipts")
def list_receipts(supplier: Optional[str] = None, type: Optional[str] = None, limit: int = 100):
    conn = conn_()
    try:
        sql = """SELECT m.id, m.num, m.type, m.ddoc, m.note, m.deta, t.code AS supplier, t.name AS supplier_name,
                        l.full AS loc_full, l.name AS loc_name, l.cur,
                        SUM(CASE WHEN ml.sts = 'IT' AND ml.fcan = 0 THEN 1 ELSE 0 END) AS nit,
                        COUNT(ml.id) AS nlines,
                        SUM(ml.fcan) AS ncancelled,
                        ROUND(SUM(CASE WHEN ml.fcan = 0 THEN ml.qty * COALESCE(ml.val, 0) ELSE 0 END), 2) AS total
                 FROM mvh m JOIN trd t ON t.id = m.trd JOIN loc l ON l.id = m.loc
                 LEFT JOIN mvl ml ON ml.mvh = m.id
                 WHERE m.type IN ('RS','RT')"""
        params = []
        if supplier:
            sql += " AND t.code = ?"; params.append(supplier)
        if type:
            sql += " AND m.type = ?"; params.append(type)
        sql += " GROUP BY m.id ORDER BY m.id DESC LIMIT ?"; params.append(limit)
        rows = [dict(r) for r in conn.execute(sql, params).fetchall()]
        for r in rows:
            r["stat"], r["stat_name"], _ = _receipt_stat(conn, r["id"])
            r["transit_left"] = round(sum(transit_left(conn, x[0]) for x in conn.execute(
                "SELECT id FROM mvl WHERE mvh = ? AND sts = 'IT'", (r["id"],))), 2) if r["nit"] else 0.0
        return rows
    finally:
        conn.close()


@router.get("/api/receipts/{mvh_id}")
def get_receipt(mvh_id: int):
    conn = conn_()
    try:
        return _receipt_full(conn, mvh_id)
    finally:
        conn.close()
