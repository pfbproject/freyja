"""Freyja — the sell side: quotations, sales orders, deliveries.

Nothing new was invented here. A quotation and a sales order are orh/orl rows
like a purchase order, and a delivery is an mvh/mvl movement like a receipt —
which is why they inherit the valuation, the history and the audit trail
without a line of extra code.

  Quotation (QO)  DRAFT -> SENT -> ACCEPTED / REJECTED / EXPIRED
                  accepting one creates the sales order and keeps the link back
  Sales order (SO) DRAFT -> CONFIRMED -> PARTIAL -> CLOSED / CANCELLED
  Delivery (DC)   stock out at weighted average cost, so every line carries a
                  real margin rather than a guess

Reserved stock is never stored: it is what open sales order lines still owe
(view v_qres), the mirror image of quantity on order on the buy side.
"""
import contextvars
from datetime import date, timedelta
import json
from typing import List, Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel
from core import Day, begin_write

import audit
import auth
import credit
import kits
import projects
import files
import landed
import numbering
import partopts
import pricing
import stock_moves
import tracking
import units

router = APIRouter()
_get_conn = None

QUOTE_DAYS = 30          # default validity of a new quotation


def init(get_conn):
    global _get_conn
    _get_conn = get_conn


def conn_():
    return _get_conn()


def today() -> str:
    return date.today().isoformat()


# ═════════════════════════════ Shared helpers ═════════════════════════════

def _trd(conn, code: str, role: str):
    t = conn.execute("SELECT id, code, name, role, fact, mail, vreg, vatn, disc FROM trd WHERE code = ?",
                     (code,)).fetchone()
    if not t:
        raise HTTPException(404, f"Third party {code} not found")
    if not set(role) & set(t["role"] or ""):
        raise HTTPException(400, f"{code} is a prospect: make a quotation, they become a customer when it is accepted"
                            if role == "C" and "P" in (t["role"] or "") else f"{code} does not have role {role[0]}")
    if not t["fact"]:
        raise HTTPException(400, f"{t['code']} — {t['name']} is inactive: it cannot be used on a new document")
    return t


def _loc(conn, loc_id: int):
    l = conn.execute("SELECT id, full, name, type, cur, trd FROM loc WHERE id = ?", (loc_id,)).fetchone()
    if not l:
        raise HTTPException(404, "Location not found")
    return l


def _own_of(conn, loc_id: int):
    """Whose stock sits at this location — the company that sells it."""
    r = conn.execute("SELECT t.id, t.code, t.name FROM loc l JOIN trd t ON t.id = l.trd WHERE l.id = ?",
                     (loc_id,)).fetchone()
    if not r:
        raise HTTPException(404, "Location not found")
    return r


def _doc(conn, doc_id: int, types=("QO", "SO")):
    h = conn.execute("SELECT * FROM orh WHERE id = ?", (doc_id,)).fetchone()
    if not h or h["type"] not in types:
        raise HTTPException(404, "Document not found")
    return h


def _editable(h):
    """A quote is editable until it is accepted; an order until it is confirmed."""
    if h["type"] == "QO" and h["stat"] in ("DRAFT", "SENT"):
        return
    if h["type"] == "SO" and h["stat"] == "DRAFT":
        return
    raise HTTPException(400, f"{h['num']} is {h['stat']} — its lines can no longer be changed")


def _net(ln):
    """Unit price after the line discount."""
    return (ln["price"] or 0) * (1 - (ln["disc"] or 0) / 100)


def _amount(ln):
    t = ln["ltyp"]
    if t == "T":
        return 0.0
    if t == "D":
        return round(ln["price"] or 0, 2)
    return round((ln["qty"] or 0) * _net(ln), 2)


def _recalc(conn, doc_id: int):
    """Percentage discount lines follow the document: their amount is worked out
    again from the part and fee lines whenever something changes."""
    rows = conn.execute("SELECT * FROM orl WHERE orh = ? ORDER BY line", (doc_id,)).fetchall()
    base = sum(_amount(r) for r in rows if r["ltyp"] in ("P", "F"))
    for r in rows:
        if r["ltyp"] == "D" and r["dpct"] is not None:
            conn.execute("UPDATE orl SET price = ? WHERE id = ?", (-round(base * r["dpct"] / 100, 2), r["id"]))


def vat_summary(lines):
    """Net, VAT per rate and total. A document discount is spread over the VAT
    rates in proportion to the lines it reduces, so the VAT stays right."""
    buckets = {}
    for l in lines:
        if l["ltyp"] in ("P", "F") and not l.get("fshrt_void"):
            k = float(l["vrat"] or 0)
            buckets[k] = buckets.get(k, 0) + l["amount"]
    goods = sum(buckets.values())
    disc = sum(l["amount"] for l in lines if l["ltyp"] == "D")
    out = []
    for rate, net in sorted(buckets.items(), reverse=True):
        share = disc * net / goods if goods else 0
        base = round(net + share, 2)
        out.append({"rate": rate, "base": base, "vat": round(base * rate / 100, 2)})
    total_net = round(goods + disc, 2)
    total_vat = round(sum(b["vat"] for b in out), 2)
    return {"vat_lines": out, "total_net": total_net, "total_vat": total_vat,
            "total_gross": round(total_net + total_vat, 2)}


def _full(conn, doc_id: int):
    h = conn.execute(
        "SELECT h.*, t.code AS trd_code, t.name AS trd_name, t.vatn AS trd_vatn, t.mail AS trd_mail, "
        "o.code AS own_code, o.name AS own_name, "
        "u.code AS cre_code, s.num AS src_num, l.full AS loc_full, l.name AS loc_name, "
        "rg.name AS vreg_name, (SELECT code FROM dep WHERE id = h.dep) AS dep_code "
        "FROM orh h LEFT JOIN trd t ON t.id = h.trd LEFT JOIN trd o ON o.id = h.own "
        "LEFT JOIN usr u ON u.id = h.cre LEFT JOIN orh s ON s.id = h.src "
        "LEFT JOIN loc l ON l.id = h.loc "
        "LEFT JOIN cod rg ON rg.dom = 'trd.vreg' AND rg.code = COALESCE(h.vreg, 'DOM') WHERE h.id = ?",
        (doc_id,)).fetchone()
    if not h:
        raise HTTPException(404, "Document not found")
    d = dict(h)
    d["vreg"] = d["vreg"] or "DOM"
    if d.get("trd"):
        d["credit"] = credit.status_of(conn, d["trd"])
        d["credit"].update(credit.owed_by(conn, d["trd"]).get(d["trd"], {"owed": 0.0, "overdue": 0.0}))
    lines = conn.execute(
        "SELECT l.*, p.name AS part_name, CASE WHEN p.mdl IS NOT NULL THEN p.des END AS conf, p.uni, p.ptyp, p.kmake, lo.full AS loc_full, lo.name AS loc_name, lo.fpick, "
        "lb.rate AS lab_rate, lb.code AS lab_code, pj.num AS prj_num, (SELECT code FROM dep WHERE id = l.dep) AS dep_code, "
        "fc.name AS fee_name, COALESCE(v.qty_del, 0) AS qty_del, COALESCE(v.qty_open, 0) AS qty_open, "
        "COALESCE(v.qty_cx, 0) AS qty_cx, COALESCE(v.qty_inv, 0) AS qty_inv, COALESCE(v.qty_to_inv, 0) AS qty_to_inv, "
        "(SELECT COALESCE(SUM(k.qty), 0) FROM orl k JOIN orh kh ON kh.id = k.orh AND kh.type = 'PK' "
        " AND kh.stat IN ('OPEN','POSTING') WHERE k.src = l.id) AS qty_pick, "
        "(SELECT COALESCE(SUM(CASE WHEN ih.type = 'CU' THEN x.qty ELSE -x.qty END), 0) FROM inl x "
        " JOIN inh ih ON ih.id = x.inh AND ih.type IN ('CU','CC') WHERE x.orl = l.id) AS inv_any "
        "FROM orl l LEFT JOIN par p ON p.sku = l.sku JOIN loc lo ON lo.id = l.loc "
        "LEFT JOIN cod fc ON fc.dom = 'orl.fee' AND fc.code = l.fee "
        "LEFT JOIN v_so_line v ON v.id = l.id LEFT JOIN lab lb ON lb.id = l.lab LEFT JOIN prj pj ON pj.id = l.prj "
        "WHERE l.orh = ? ORDER BY l.line", (doc_id,)).fetchall()
    out = []
    for r in lines:
        ln = dict(r)
        if ln.get("opts"):
            ln["conf"] = ln["txt"]           # the configuration, shown small under the name
            if h["type"] == "QO" and h["stat"] in ("DRAFT", "SENT"):
                ln["fit"] = partopts.fit_of(conn, ln["sku"], json.loads(ln["opts"]))     # on the screen only, never printed
        if ln["goes"]:                       # a spare for the bike on another line: said, never refused
            to = next((x for x in lines if x["line"] == ln["goes"] and x["ltyp"] == "P"), None)
            ln["goes_bad"] = partopts.goes_with(conn, to, ln["sku"]) if to and h["stat"] in ("DRAFT", "SENT", "CONFIRMED") else None
        if ln["ltyp"] == "P":                # the picture: as sent, or today's
            ln["pic"] = json.loads(ln["pic"]) if ln["pic"] else partopts.picture_of(conn, ln["sku"], ln["opts"])
        ln["net"] = round(_net(ln), 4) if ln["ltyp"] in ("P", "F") else None
        ln["amount"] = _amount(ln)
        ln["cost"] = ln["margin"] = ln["margin_pct"] = ln["floor"] = None
        ln["below_cost"] = False
        ln["service"] = (ln.get("ptyp") or "").upper() == "S"
        ln["made"] = (ln.get("ptyp") or "B").upper() in ("M", "BM") or (
            (ln.get("ptyp") or "").upper() == "K" and bool(ln.get("kmake")) and ln["ltyp"] == "P")
        ln["mos"] = [dict(m) for m in conn.execute(
            "SELECT id, num, stat, mqty, mdue FROM orh WHERE type = 'MO' AND morl = ? AND stat <> 'CANCELLED' ORDER BY id",
            (ln["id"],))] if ln["made"] else []
        if ln["ltyp"] == "P" and h["type"] == "SO":
            import emergency                       # 5.2: its emergency orders and what is held for it
            ln["emg"] = emergency.line_status(conn, ln["id"])
            if h["stat"] in ("CONFIRMED", "PARTIAL"):
                import swaps                       # 1.1: a finished one that a few parts turn into this one
                ln["swaps"] = swaps.for_line(conn, ln)
        if ln["ltyp"] == "P":
            _, cost = (None, partopts.cost_of(conn, ln["sku"], json.loads(ln["opts"]), h["cur"], ln["qty"])) if ln.get("opts") else \
                stock_moves.avg_cost(conn, ln["sku"], h["own"], ln["loc"])
            if ln.get("opts") and cost is not None:
                cost = round(cost, 4)
            ln["cost"] = cost
            if cost is not None:
                ln["margin"] = round(ln["amount"] - cost * ln["qty"], 2)
                ln["margin_pct"] = round((1 - cost / ln["net"]) * 100, 1) if ln["net"] else None
            b = pricing.bases(conn, ln["sku"], ln["loc"], h["cur"])
            floor = [x for x in (b["LC"], b["WAP"], cost if ln.get("opts") else None) if x is not None]
            ln["floor"] = round(max(floor), 4) if floor else None
            ln["below_cost"] = bool(ln["floor"] is not None and ln["net"] is not None
                                    and ln["net"] < ln["floor"] - 1e-9 and not ln["kit"])
        elif ln["ltyp"] == "F" and ln.get("lab"):
            # Labour of a kit: its cost is the hours at the labour type's cost rate.
            ln["cost"] = ln["lab_rate"] or 0
            ln["margin"] = round(ln["amount"] - ln["cost"] * ln["qty"], 2)
        out.append(ln)
    # Kits: each kit line carries the total of its lines, and its lines follow it.
    tot = kits.kit_totals(out)
    for ln in out:
        if ln["ltyp"] == "K":
            t = tot.get(ln["id"], {"amount": 0.0, "cost": 0.0, "margin": 0.0, "ncomp": 0})
            ln["kit_amount"], ln["kit_cost"], ln["kit_margin"] = t["amount"], t["cost"], t["margin"]
            ln["kit_unit"] = round(t["amount"] / ln["qty"], 4) if ln["qty"] else None
            ln["kit_margin_pct"] = round(t["margin"] / t["amount"] * 100, 1) if t["amount"] else None
            ln["kit_mode"] = "FLAT" if ln["kflat"] is not None else "SUM"
    by_line = {ln["id"]: ln for ln in out}
    ordered = []
    for ln in out:
        if ln["kit"] and ln["kit"] in by_line:
            continue
        ordered.append(ln)
        if ln["ltyp"] == "K":
            ordered.extend(x for x in out if x["kit"] == ln["id"])
    out = ordered
    d["lines"] = out
    # Open picking lists of the order (the SO screen prints them and posts the
    # delivery when the parts reach the counter).
    pks = conn.execute("""SELECT h.id, h.num, h.stat, h.loc, h.dcre, h.dprt, l.full AS loc_full
                          FROM orh h JOIN loc l ON l.id = h.loc
                          WHERE h.type = 'PK' AND h.src = ? AND h.stat IN ('OPEN','POSTING') ORDER BY h.id""", (doc_id,)).fetchall()
    d["pickings"] = []
    for k in pks:
        pk = dict(k)
        pk["lines"] = [dict(x) for x in conn.execute(
            """SELECT k.line, k.sku, k.bin, k.qty, p.name, p.uni, ol.line AS so_line FROM orl k
               JOIN par p ON p.sku = k.sku JOIN orl ol ON ol.id = k.src WHERE k.orh = ?
               ORDER BY k.bin IS NULL, k.bin, k.sku""", (k["id"],))]
        d["pickings"].append(pk)
    d.update(vat_summary(out))
    d["total"] = d["total_net"]
    d["total_cost"] = round(sum((l["cost"] or 0) * l["qty"] for l in out
                                if l["ltyp"] == "P" or (l["ltyp"] == "F" and l.get("lab"))), 2)
    d["total_margin"] = round(d["total_net"] - d["total_cost"], 2)
    return d


# ═════════════════════════════ Lists ═════════════════════════════

@router.get("/api/sales")
def list_sales(type: str = "SO", stat: Optional[str] = None, customer: Optional[str] = None,
               limit: int = 100):
    if type not in ("QO", "SO"):
        raise HTTPException(400, "Type must be QO or SO")
    conn = conn_()
    try:
        sql = ("SELECT h.id, h.num, h.type, h.stat, h.dcrea, h.dsent, h.dval, h.cur, h.cref, "
               "h.loc, t.code AS trd_code, t.name AS trd_name, s.num AS src_num, "
               "(SELECT COUNT(*) FROM orl WHERE orh = h.id) AS nlines, "
               "(SELECT ROUND(SUM(CASE ltyp WHEN 'T' THEN 0 WHEN 'D' THEN COALESCE(price, 0) "
               "  ELSE qty * COALESCE(price, 0) * (1 - COALESCE(disc, 0) / 100.0) END), 2) "
               "  FROM orl WHERE orh = h.id) AS total "
               "FROM orh h LEFT JOIN trd t ON t.id = h.trd LEFT JOIN orh s ON s.id = h.src "
               "WHERE h.type = ?")
        params: list = [type]
        if stat:
            sql += " AND h.stat = ?"; params.append(stat)
        if customer:
            sql += " AND t.code = ?"; params.append(customer)
        sql += " ORDER BY h.id DESC LIMIT ?"; params.append(limit)
        rows = [dict(r) for r in conn.execute(sql, params)]
        import billing
        pend = billing.pending_mvl(conn)
        open_dl = {r[0] for r in conn.execute(
            f"SELECT DISTINCT mvh FROM mvl WHERE id IN ({','.join('?' * len(pend))})", list(pend))} if pend else set()
        for r in rows:
            r["to_invoice"] = r["id"] in open_dl
        return rows
    finally:
        conn.close()


@router.get("/api/sales/{doc_id}")
def get_sale(doc_id: int):
    conn = conn_()
    try:
        return _full(conn, doc_id)
    finally:
        conn.close()


# ═════════════════════════════ Creating ═════════════════════════════

class SaleCreate(BaseModel):
    type: str = "QO"            # QO or SO
    customer: str
    loc_id: int                 # the warehouse it ships from
    cref: Optional[str] = None
    dval: Optional[Day] = None
    note: Optional[str] = None


@router.post("/api/sales", status_code=201)
def create_sale(body: SaleCreate, request: Request):
    if body.type not in ("QO", "SO"):
        raise HTTPException(400, "Type must be QO (quotation) or SO (sales order)")
    conn = begin_write(conn_())
    try:
        c = _trd(conn, body.customer.strip(), "CP" if body.type == "QO" else "C")       # a quotation can go to a prospect
        if body.type == "SO":
            credit.check_not_blocked(conn, c["id"], "A new sales order")
        loc = _loc(conn, body.loc_id)
        auth.check_loc(request, loc["id"], loc["full"])
        own = _own_of(conn, body.loc_id)
        dval = body.dval or (date.today() + timedelta(days=QUOTE_DAYS)).isoformat() if body.type == "QO" else None
        cur = loc["cur"]
        row = conn.execute(
            "INSERT INTO orh (num, type, stat, trd, own, cur, dcrea, dval, cref, loc, vreg, note, cre) "
            "VALUES (?, ?, 'DRAFT', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (numbering.next_number(conn, body.type), body.type, c["id"], own["id"], cur, today(),
             dval, (body.cref or "").strip() or None, loc["id"], c["vreg"] or "DOM",
             (body.note or "").strip() or None, auth.me_id(request)))
        conn.commit()
        return _full(conn, row.lastrowid)
    finally:
        conn.close()


class SaleLineIn(BaseModel):
    ltyp: str = "P"                 # P part · F fee · D discount · T text
    sku: Optional[str] = None       # P
    qty: Optional[float] = None     # P (F: default 1)
    price: Optional[float] = None   # P / F: unit price; empty = proposed. D: fixed amount (positive)
    disc: Optional[float] = None    # P / F: line discount %; empty = the customer's
    fee: Optional[str] = None       # F: fee type
    dpct: Optional[float] = None    # D: % of the document
    txt: Optional[str] = None       # F / D / T: description or text
    loc_id: Optional[int] = None
    dneed: Optional[Day] = None
    kit: Optional[int] = None       # P / F: added to the kit on this line number (an extra)
    prj: Optional[str] = None       # P / F: the project number (PR26-00001); a kit's lines follow it
    options: Optional[dict] = None  # P: a model with options, its choices {'SIZE': 'L', …} (partopts.py)
    goes: Optional[int] = None      # P: a part for the bike on this line number (a spare wheel)
    kx: Optional[str] = None        # with kit: I included in the flat rate (no charge) · C charged on top (default)


def _goes(conn, doc_id, line_no, me=None):
    """The line of a bike a part goes with: checked, 0 or empty = none."""
    if not line_no:
        return None
    b = conn.execute("SELECT l.line, l.opts, p.mdl FROM orl l JOIN par p ON p.sku = l.sku WHERE l.orh = ? AND l.line = ? AND l.ltyp = 'P'", (doc_id, line_no)).fetchone()
    if not b or line_no == me or not (b["opts"] or b["mdl"]):
        raise HTTPException(400, f"Line {line_no} is not a configured part (a bike) of this document")
    return line_no


def _kit_line(conn, doc_id, line_no):
    k = conn.execute("SELECT * FROM orl WHERE orh = ? AND line = ? AND ltyp = 'K'", (doc_id, line_no)).fetchone()
    if not k:
        raise HTTPException(404, f"Line {line_no} is not a kit")
    return k


def _add_kit(conn, h, part, body, loc_id, vreg, cust):
    """A sales kit: the kit line and its lines (kits.py)."""
    if body.kit:
        raise HTTPException(400, "A kit cannot be added inside another kit")
    if body.qty is None or body.qty <= 0:
        raise HTTPException(400, "Quantity must be above zero")
    qty = round(units.check_qty(conn, part["sku"], body.qty), units.QDEC)
    fee_vat = {r["code"]: r["ref"] for r in conn.execute("SELECT code, ref FROM cod WHERE dom = 'orl.fee'")}

    def ins(ltyp, sku=None, loc=None, qty=1, price=None, fee=None, txt=None, lab=None, kit=None,
            kflat=None, kprt=None, dneed=None, nodisc=False):
        line = (conn.execute("SELECT MAX(line) FROM orl WHERE orh = ?", (h["id"],)).fetchone()[0] or 0) + 1
        vcod = vrat = disc = None
        if ltyp == "P":
            vcls = conn.execute("SELECT vcls FROM par WHERE sku = ?", (sku,)).fetchone()[0]
            vcod, vrat = pricing.vat_for(conn, vreg, vcls)
        elif ltyp == "F":
            vcod, vrat = pricing.vat_for(conn, vreg, fee_vat.get(fee))
        if ltyp in ("P", "F") and not nodisc:
            disc = cust["disc"] if cust else None
        return conn.execute(
            "INSERT INTO orl (orh, line, ltyp, sku, loc, qty, price, disc, fee, txt, vcod, vrat, dneed, kit, kflat, kprt, lab) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (h["id"], line, ltyp, sku, loc, qty, price, disc, fee, txt, vcod, vrat, dneed, kit, kflat, kprt, lab)).lastrowid
    kid = kits.explode(conn, h, part, qty, loc_id, ins, flat=body.price, dneed=body.dneed)
    if body.prj:
        pid = projects.check_for_order(conn, body.prj, h["trd"])
        conn.execute("UPDATE orl SET prj = ? WHERE id = ? OR kit = ?", (pid, kid, kid))


def _untouched_live(conn, h, row):
    """A part line of a live order that nothing has happened to yet (not
    delivered, not invoiced) can still be corrected — typically the line just
    added after a wrong part came back."""
    if h["type"] != "SO" or h["stat"] not in ("CONFIRMED", "PARTIAL", "CLOSED") or row["ltyp"] != "P":
        return False
    v = conn.execute("SELECT qty_del, qty_cx, qty_inv FROM v_so_line WHERE id = ?", (row["id"],)).fetchone()
    if conn.execute("SELECT 1 FROM orl k JOIN orh h ON h.id = k.orh AND h.type = 'PK' "
                    "WHERE k.src = ? AND h.stat IN ('OPEN','POSTING')",
                    (row["id"],)).fetchone():
        raise HTTPException(400, f"Line {row['line']} is on an open picking list — cancel the list to change it")
    return bool(v) and not v["qty_del"] and not v["qty_cx"] and not v["qty_inv"]


def _check_disc(v):
    if v is not None and not (0 <= v <= 100):
        raise HTTPException(400, "A discount is between 0 and 100%")
    return v


@router.post("/api/sales/{doc_id}/lines", status_code=201)
def add_line(doc_id: int, body: SaleLineIn, request: Request):
    conn = begin_write(conn_())
    try:
        h = _doc(conn, doc_id)
        trk = audit.order(conn, doc_id).start()
        t = (body.ltyp or "P").upper()
        # A part can be added to a live order (the right part after a wrong one
        # came back): it is owed at once and the order reopens.
        live = h["type"] == "SO" and h["stat"] in ("CONFIRMED", "PARTIAL", "CLOSED") and t == "P"
        if not live:
            _editable(h)
        if t not in ("P", "F", "D", "T"):
            raise HTTPException(400, "Line type is P (part), F (fee), D (discount) or T (text)")
        loc_id = body.loc_id or h["loc"]
        if not loc_id:
            raise HTTPException(400, "Pick the warehouse this line ships from")
        auth.check_loc(request, loc_id)
        cust = conn.execute("SELECT id, disc, vreg FROM trd WHERE id = ?", (h["trd"],)).fetchone()
        vreg = h["vreg"] or (cust["vreg"] if cust else None) or "DOM"
        txt = (body.txt or "").strip() or None
        sku = fee = dpct = vcod = vrat = None
        qty, price, disc = 1.0, None, None
        kit_id = kx = opts = qprice = None
        if body.kit:
            if t not in ("P", "F"):
                raise HTTPException(400, "Only a part or a fee can be added to a kit")
            kit_id = _kit_line(conn, doc_id, body.kit)["id"]
            kx = (body.kx or "C").upper()
            if kx not in ("I", "C"):
                raise HTTPException(400, "An extra on a kit is I (included in the flat rate) or C (charged on top)")
        if t == "P":
            sku = (body.sku or "").strip().upper()
            part = conn.execute("SELECT sku, name, vcls, ptyp, kmake, kprc, kprt FROM par WHERE sku = ? COLLATE NOCASE",
                                (sku,)).fetchone()
            if not part:
                raise HTTPException(404, f"Part {sku} not found")
            sku = part["sku"]
            if body.options or partopts.needs_choices(conn, sku):
                # a model. Quotation: the choices are kept, no part is made. Order: the line is for their build
                if h["type"] == "QO":
                    opts, txt, qprice = partopts.for_quote(conn, sku, body.options or {}, loc_id, h["cur"], h["trd"], body.qty)
                else:
                    sku = partopts.build(conn, sku, body.options or {}, auth.me_id(request))
                    part = conn.execute("SELECT sku, name, vcls, ptyp, kmake, kprc, kprt FROM par WHERE sku = ?", (sku,)).fetchone()
            if kits.is_sales_kit(part):
                if live:
                    raise HTTPException(400, f"{h['num']} is {h['stat']} — a kit can only be added while the order is a draft")
                _add_kit(conn, h, part, body, loc_id, vreg, cust)
                _recalc(conn, doc_id)
                conn.commit()
                trk.done()
                return _full(conn, doc_id)
            if body.qty is None or body.qty <= 0:
                raise HTTPException(400, "Quantity must be above zero")
            qty = round(units.check_qty(conn, sku, body.qty), units.QDEC)
            price = body.price if body.price is not None or not opts else qprice
            if price is None and not opts:         # the price proposed on the screen (customer rules, made part on a quote)
                price = pricing.price_for(conn, sku, loc_id, h["cur"], h["trd"], qty=qty, quote=h["type"] == "QO")["price"]
            if price is None and live:
                raise HTTPException(400, f"No price proposed for {sku} — type the price")
            disc = _check_disc(body.disc if body.disc is not None else (cust["disc"] if cust else None))
            vcod, vrat = pricing.vat_for(conn, vreg, part["vcls"])
        elif t == "F":
            fee = (body.fee or "").strip().upper()
            f = conn.execute("SELECT code, name, num, ref FROM cod WHERE dom = 'orl.fee' AND code = ? AND fact = 1",
                             (fee,)).fetchone()
            if not f:
                raise HTTPException(400, "Pick a fee type (Parameters > Codes > Fee types)")
            qty = round(body.qty, units.QDEC) if body.qty and body.qty > 0 else 1.0
            price = body.price if body.price is not None else f["num"]
            if price is None:
                raise HTTPException(400, f"Type the amount of the {f['name'].lower()} fee")
            disc = _check_disc(body.disc)
            txt = txt or f["name"]
            vcod, vrat = pricing.vat_for(conn, vreg, f["ref"])
        elif t == "D":
            if body.dpct is not None:
                if not (0 < body.dpct <= 100):
                    raise HTTPException(400, "A discount % is between 0 and 100")
                dpct = body.dpct
                txt = txt or f"Discount {dpct:g}%"
                price = 0
            else:
                if body.price is None or body.price == 0:
                    raise HTTPException(400, "Type a discount % or an amount")
                price = -abs(body.price)
                txt = txt or "Discount"
        else:
            if not txt:
                raise HTTPException(400, "Type the text of the line")
        if kx == "I":
            price, disc = 0, None            # included in the flat rate: no charge, its cost still counts
        prj_id = projects.check_for_order(conn, body.prj, h["trd"]) if body.prj and t in ("P", "F") else None
        if prj_id is None and kit_id:        # an extra on a kit goes to the kit's project
            prj_id = conn.execute("SELECT prj FROM orl WHERE id = ?", (kit_id,)).fetchone()[0]
        line = (conn.execute("SELECT MAX(line) FROM orl WHERE orh = ?", (doc_id,)).fetchone()[0] or 0) + 1
        conn.execute(
            "INSERT INTO orl (orh, line, ltyp, sku, loc, qty, price, disc, fee, txt, dpct, vcod, vrat, dneed, kit, kx, prj, opts, goes) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (doc_id, line, t, sku, loc_id, qty, price, disc, fee, txt, dpct, vcod, vrat,
             body.dneed if t == "P" else None, kit_id, kx, prj_id, opts, _goes(conn, doc_id, body.goes) if t == "P" else None))
        if h["stat"] != "DRAFT":                       # added to a document that is out already
            partopts.freeze_pictures(conn, doc_id)
        _recalc(conn, doc_id)
        conn.commit()
        trk.done()
        if live:
            _refresh_status(conn, doc_id)
            conn.commit()
            trk.done()
        return _full(conn, doc_id)
    finally:
        conn.close()


class SaleLinePatch(BaseModel):
    qty: Optional[float] = None
    price: Optional[float] = None
    disc: Optional[float] = None
    dpct: Optional[float] = None
    txt: Optional[str] = None
    dneed: Optional[Day] = None
    fshrt: Optional[int] = None      # close the line short
    lost_rsn: Optional[str] = None   # ... and why: what was still owed becomes a lost sale (lostsales.py)
    lost_note: Optional[str] = None
    kx: Optional[str] = None         # an extra on a kit: I included in the flat rate · C charged on top
    prj: Optional[str] = None        # the project number; '' takes the line off its project
    goes: Optional[int] = None       # the bike's line number it goes with (0 = none)
    options: Optional[dict] = None   # a quotation line on a model: its new choices (price empty = the one proposed for them)


@router.patch("/api/sales/{doc_id}/lines/{line}")
def update_line(doc_id: int, line: int, body: SaleLinePatch, request: Request):
    conn = begin_write(conn_())
    try:
        h = _doc(conn, doc_id)
        trk = audit.order(conn, doc_id).start()
        row = conn.execute("SELECT * FROM orl WHERE orh = ? AND line = ?", (doc_id, line)).fetchone()
        if not row:
            raise HTTPException(404, f"Line {line} not found")
        if body.prj is not None:
            # The project of a line can change at any time (it moves no stock, no money):
            # a kit takes all its lines with it.
            pid = projects.check_for_order(conn, body.prj, h["trd"]) if body.prj.strip() else None
            conn.execute("UPDATE orl SET prj = ? WHERE id = ? OR kit = ?", (pid, row["id"], row["id"] if row["ltyp"] == "K" else -1))
            if set(getattr(body, "model_fields_set", None) or body.__fields_set__) <= {"prj"}:
                conn.commit()
                trk.done()
                return _full(conn, doc_id)
        if row["ltyp"] == "K":
            return _patch_kit(conn, h, row, body, trk)
        flat_kit = None
        if row["kit"]:
            k = conn.execute("SELECT * FROM orl WHERE id = ?", (row["kit"],)).fetchone()
            flat_kit = k if k and k["kflat"] is not None else None
            if body.price is not None and (row["kx"] == "I" or (flat_kit and not row["kx"])):
                raise HTTPException(400, f"Line {line} is in the flat rate of kit line {k['line']} — "
                                         "change the kit's price, or charge it on top")
            if body.kx is not None:
                kx = (body.kx or "").upper()
                if not row["kx"] or kx not in ("I", "C"):
                    raise HTTPException(400, "Only a line added to a kit is included (I) or charged on top (C)")
                if kx != row["kx"]:
                    _editable_or_untouched(conn, h, row)
                    if kx == "I":
                        conn.execute("UPDATE orl SET kx = 'I', price = 0, disc = NULL WHERE id = ?", (row["id"],))
                    else:
                        pr = (pricing.price_for(conn, row["sku"], row["loc"], h["cur"], h["trd"], qty=row["qty"])["price"]
                              if row["ltyp"] == "P"
                              else None)
                        cust = conn.execute("SELECT disc FROM trd WHERE id = ?", (h["trd"],)).fetchone()
                        conn.execute("UPDATE orl SET kx = 'C', price = ?, disc = ? WHERE id = ?",
                                     (pr if pr is not None else 0, cust["disc"] if cust else None, row["id"]))
        sets, vals = [], []
        # Closing a line short is allowed on a live order: it is how you stop
        # owing a customer something they no longer want.
        touched = set(getattr(body, "model_fields_set", None) or body.__fields_set__)
        if body.fshrt is not None:
            if touched & {"qty", "price", "disc", "dpct"}:
                _editable_or_untouched(conn, h, row)     # closing a line short never opens its price
            sets.append("fshrt = ?"); vals.append(1 if body.fshrt else 0)
            if body.fshrt and not row["fshrt"] and (body.lost_rsn or "").strip() and h["type"] == "SO":
                import lostsales
                v = conn.execute("SELECT qty_open FROM v_so_line WHERE id = ?", (row["id"],)).fetchone()
                lostsales.from_short(conn, h, row, v["qty_open"] if v else 0, body.lost_rsn, body.lost_note,
                                     auth.me_id(request))
        elif not _untouched_live(conn, h, row):
            _editable(h)
        price = body.price
        if body.options is not None:
            if not row["opts"]:
                raise HTTPException(400, f"Line {line} has no options to change" + (
                    " — on an order its part number is already made: remove the line and add the model again" if h["type"] == "SO" else ""))
            opts, txt, proposed = partopts.for_quote(conn, row["sku"], body.options, row["loc"], h["cur"], h["trd"], body.qty or row["qty"])
            price = proposed if price is None else price
            sets += ["pic = NULL", "opts = ?", "txt = ?", "price = ?"]; vals += [opts, txt, price]
            price = None
        if body.qty is not None:
            if body.qty <= 0:
                raise HTTPException(400, "Quantity must be above zero")
            if row["ltyp"] == "P":
                units.check_qty(conn, row["sku"], body.qty)
            sets.append("qty = ?"); vals.append(round(body.qty, units.QDEC))
        if price is not None:
            if row["ltyp"] == "D" and not price:
                raise HTTPException(400, "Type a discount % or an amount")
            sets.append("price = ?"); vals.append(-abs(price) if row["ltyp"] == "D" else price)
            if row["ltyp"] == "D":
                sets.append("dpct = NULL")
        if body.disc is not None:
            sets.append("disc = ?"); vals.append(_check_disc(body.disc) or None)
        if body.dpct is not None and row["ltyp"] == "D":
            if not (0 < body.dpct <= 100):
                raise HTTPException(400, "A discount % is between 0 and 100")
            sets += ["dpct = ?", "price = 0"]; vals.append(body.dpct)
        if body.txt is not None or body.dpct is not None:
            txt = (body.txt if body.txt is not None else row["txt"] or "").strip()
            if row["ltyp"] == "T" and not txt:
                raise HTTPException(400, "Type the text of the line, or remove it")
            if row["ltyp"] == "D" and txt in ("", "Discount", f"Discount {row['dpct'] or 0:g}%"):      # our own words follow the figure
                txt = f"Discount {body.dpct:g}%" if body.dpct is not None else "Discount"
            if not row["opts"]:                      # there the text is the configuration
                sets.append("txt = ?"); vals.append(txt or None)
        if body.goes is not None and row["ltyp"] == "P":
            sets.append("goes = ?"); vals.append(_goes(conn, doc_id, body.goes, line))
        if body.dneed is not None:
            sets.append("dneed = ?"); vals.append(body.dneed or None)
        if sets:
            conn.execute(f"UPDATE orl SET {', '.join(sets)} WHERE orh = ? AND line = ?", (*vals, doc_id, line))
        if body.options is not None and h["stat"] != "DRAFT":
            partopts.freeze_pictures(conn, doc_id)   # the customer's copy shows the new bike
        if flat_kit and not row["kx"] and body.qty is not None:
            kits.respread(conn, flat_kit["id"])
        _recalc(conn, doc_id)
        conn.commit()
        trk.done()
        _refresh_status(conn, doc_id)
        conn.commit()
        trk.done()
        return _full(conn, doc_id)
    finally:
        conn.close()


def _editable_or_untouched(conn, h, row):
    if not _untouched_live(conn, h, row):
        _editable(h)


def _patch_kit(conn, h, row, body, trk):
    """A kit line: its quantity scales its lines, its price is the flat rate."""
    _editable(h)
    if body.qty is not None:
        if body.qty <= 0:
            raise HTTPException(400, "Quantity must be above zero")
        units.check_qty(conn, row["sku"], body.qty)
        kits.rescale(conn, row["id"], round(body.qty, units.QDEC))
    if body.price is not None:
        if row["kflat"] is None:
            raise HTTPException(400, "This kit is priced as the sum of its lines — change the lines' prices")
        if body.price < 0:
            raise HTTPException(400, "A price cannot be negative")
        conn.execute("UPDATE orl SET kflat = ? WHERE id = ?", (body.price, row["id"]))
        kits.respread(conn, row["id"])
    if body.txt is not None:
        conn.execute("UPDATE orl SET txt = ? WHERE id = ?", (body.txt.strip() or None, row["id"]))
    if body.dneed is not None:
        conn.execute("UPDATE orl SET dneed = ? WHERE kit = ? AND ltyp = 'P'", (body.dneed or None, row["id"]))
        conn.execute("UPDATE orl SET dneed = ? WHERE id = ?", (body.dneed or None, row["id"]))
    _recalc(conn, h["id"])
    conn.commit()
    trk.done()
    return _full(conn, h["id"])


@router.delete("/api/sales/{doc_id}/lines/{line}")
def delete_line(doc_id: int, line: int):
    conn = begin_write(conn_())
    try:
        h = _doc(conn, doc_id)
        trk = audit.order(conn, doc_id).start()
        _editable(h)
        row = conn.execute("SELECT * FROM orl WHERE orh = ? AND line = ?", (doc_id, line)).fetchone()
        if row and row["ltyp"] == "K":
            conn.execute("DELETE FROM orl WHERE kit = ?", (row["id"],))     # the kit goes with all its lines
        conn.execute("DELETE FROM orl WHERE orh = ? AND line = ?", (doc_id, line))
        if row and row["kit"] and not row["kx"]:
            kits.respread(conn, row["kit"])
        _recalc(conn, doc_id)
        conn.commit()
        trk.done()
        return _full(conn, doc_id)
    finally:
        conn.close()


# ═════════════════════════════ Lifecycle ═════════════════════════════

class ActionIn(BaseModel):
    action: str
    lost_rsn: Optional[str] = None      # reject / expire a quotation: why it was lost -> lost sales (lostsales.py)
    lost_note: Optional[str] = None


@router.post("/api/sales/{doc_id}/action")
def sale_action(doc_id: int, body: ActionIn, request: Request):
    """send · accept · reject · confirm · cancel · reopen"""
    conn = begin_write(conn_())
    try:
        h = _doc(conn, doc_id)
        trk = audit.order(conn, doc_id).start()
        act = (body.action or "").lower()
        stat = h["stat"]
        nlines = conn.execute("SELECT COUNT(*) FROM orl WHERE orh = ?", (doc_id,)).fetchone()[0]

        if act == "send":
            if h["type"] != "QO":
                raise HTTPException(400, "Only a quotation is sent — confirm the sales order")
            if stat != "DRAFT":
                raise HTTPException(400, f"{h['num']} is already {stat}")
            if not nlines:
                raise HTTPException(400, "Add at least one line first")
            conn.execute("UPDATE orh SET stat = 'SENT', dsent = ? WHERE id = ?", (auth.now(), doc_id))
            partopts.freeze_pictures(conn, doc_id)
            files.queue(request, h["type"], doc_id)

        elif act == "accept":
            if h["type"] != "QO":
                raise HTTPException(400, "Only a quotation can be accepted")
            if stat not in ("DRAFT", "SENT"):
                raise HTTPException(400, f"This quotation is {stat}")
            credit.check_not_blocked(conn, h["trd"], "Turning the quotation into an order")
            partopts.freeze_pictures(conn, doc_id)       # accepted from a draft: the order copies it
            role = conn.execute("SELECT role FROM trd WHERE id = ?", (h["trd"],)).fetchone()["role"]
            if "C" not in role:                          # the prospect said yes: a customer from now on, same code
                conn.execute("UPDATE trd SET role = ? WHERE id = ?", ("".join(x for x in "OCSMT" if x in role + "C"), h["trd"]))
            new_id = _quote_to_order(conn, h, request)
            conn.execute("UPDATE orh SET stat = 'ACCEPTED' WHERE id = ?", (doc_id,))
            conn.commit()
            trk.done()
            return {"quote": _full(conn, doc_id), "order": _full(conn, new_id)}

        elif act in ("reject", "expire"):
            if h["type"] != "QO":
                raise HTTPException(400, f"Only a quotation can be {'rejected' if act == 'reject' else 'expired'}")
            if stat not in ("DRAFT", "SENT"):
                raise HTTPException(400, f"This quotation is {stat}")
            conn.execute("UPDATE orh SET stat = ? WHERE id = ?", ("REJECTED" if act == "reject" else "EXPIRED", doc_id))
            if (body.lost_rsn or "").strip():
                import lostsales
                lostsales.from_quote(conn, h, body.lost_rsn, body.lost_note, auth.me_id(request))

        elif act == "confirm":
            if h["type"] != "SO":
                raise HTTPException(400, "Only a sales order can be confirmed")
            if stat != "DRAFT":
                raise HTTPException(400, f"{h['num']} is already {stat}")
            if not nlines:
                raise HTTPException(400, "Add at least one line first")
            _check_vat_number(conn, h)
            credit.check_not_blocked(conn, h["trd"], "Confirming an order")
            import departments
            departments.check_order(conn, doc_id, "Confirming the order")
            conn.execute("UPDATE orh SET stat = 'CONFIRMED', dsent = ? WHERE id = ?", (auth.now(), doc_id))
            partopts.freeze_pictures(conn, doc_id)
            files.queue(request, "SO", doc_id)

        elif act == "unconfirm":
            # The customer changes the order after it was confirmed: back to
            # draft while nothing has been picked, delivered or invoiced.
            if h["type"] != "SO" or stat != "CONFIRMED":
                raise HTTPException(400, f"Only a confirmed order goes back to draft ({h['num']} is {stat})")
            used = conn.execute("SELECT COALESCE(SUM(qty_del + qty_cx + ABS(qty_inv)), 0) FROM v_so_line WHERE so = ?",
                                (doc_id,)).fetchone()[0]
            if used:
                raise HTTPException(400, f"{h['num']} has deliveries or invoices — it cannot go back to draft")
            if conn.execute("SELECT 1 FROM orh WHERE type = 'PK' AND src = ? AND stat IN ('OPEN','POSTING')", (doc_id,)).fetchone():
                raise HTTPException(400, f"{h['num']} is on an open picking list — cancel the list first")
            conn.execute("UPDATE orh SET stat = 'DRAFT', dsent = NULL WHERE id = ?", (doc_id,))

        elif act == "cancel":
            if stat == "CANCELLED" or (h["type"] == "QO" and stat not in ("DRAFT", "SENT")):
                raise HTTPException(400, f"{h['num']} is {stat} — it cannot be cancelled")
            if conn.execute("SELECT 1 FROM orh WHERE type = 'PK' AND src = ? AND stat IN ('OPEN','POSTING')", (doc_id,)).fetchone():
                raise HTTPException(400, f"{h['num']} is on an open picking list — cancel the list first")
            delivered = conn.execute(
                "SELECT COALESCE(SUM(qty_del), 0) FROM v_so_line WHERE so = ?", (doc_id,)).fetchone()[0]
            if delivered:
                raise HTTPException(400, "Something has already been delivered — close the open lines short instead")
            conn.execute("UPDATE orh SET stat = 'CANCELLED' WHERE id = ?", (doc_id,))

        elif act == "reopen":
            if stat not in ("CANCELLED", "REJECTED", "EXPIRED"):
                raise HTTPException(400, f"{h['num']} is {stat} and does not need reopening")
            conn.execute("UPDATE orh SET stat = 'DRAFT' WHERE id = ?", (doc_id,))
            if h["type"] == "QO":
                conn.execute("UPDATE orl SET pic = NULL WHERE orh = ?", (doc_id,))      # a draft shows today's picture again

        else:
            raise HTTPException(400, f"Unknown action {body.action}")

        conn.commit()
        trk.done()
        _refresh_status(conn, doc_id)
        conn.commit()
        trk.done()
        return _full(conn, doc_id)
    finally:
        conn.close()


def _check_vat_number(conn, h):
    """Reverse charge only holds with the customer's VAT number on the document."""
    if (h["vreg"] or "DOM") == "EU":
        t = conn.execute("SELECT code, vatn FROM trd WHERE id = ?", (h["trd"],)).fetchone()
        if not t or not (t["vatn"] or "").strip():
            raise HTTPException(400, f"{t['code'] if t else 'The customer'} is invoiced under EU reverse charge — "
                                     "add their VAT number on the third party first")


def _quote_to_order(conn, quote, request):
    """Accepting a quote copies it into a sales order and keeps the link both
    ways, so you can always see which quote won and what it turned into."""
    new_id = conn.execute(
        "INSERT INTO orh (num, type, stat, trd, own, cur, dcrea, src, cref, loc, vreg, note, cre) "
        "VALUES (?, 'SO', 'DRAFT', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (numbering.next_number(conn, "SO"), quote["trd"], quote["own"], quote["cur"], today(),
         quote["id"], quote["cref"], quote["loc"], quote["vreg"], quote["note"], auth.me_id(request))).lastrowid
    cols = ("line", "ltyp", "sku", "loc", "qty", "price", "disc", "fee", "txt", "dpct", "vcod", "vrat", "dneed",
            "kx", "kflat", "kprt", "lab", "prj", "pic", "goes")
    ids = {}
    rows = conn.execute("SELECT * FROM orl WHERE orh = ? ORDER BY ltyp <> 'K', line", (quote["id"],)).fetchall()
    for l in rows:       # kit lines first, so their lines can point to the copy
        l = dict(l)
        if l["opts"]:    # a model with choices: accepted, so its build is made now (its name holds the choices)
            l["sku"], l["txt"] = partopts.build(conn, l["sku"], json.loads(l["opts"]), auth.me_id(request)), None
        ids[l["id"]] = conn.execute(
            f"INSERT INTO orl (orh, kit, {', '.join(cols)}) VALUES (?, ?, {', '.join('?' * len(cols))})",
            (new_id, ids.get(l["kit"]) if l["kit"] else None, *[l[c] for c in cols])).lastrowid
    return new_id


def _refresh_status(conn, doc_id: int):
    """CONFIRMED / PARTIAL / CLOSED is a consequence of what has been delivered,
    so it is recalculated rather than trusted — including reopening a CLOSED
    order when a delivery is cancelled."""
    h = conn.execute("SELECT id, type, stat FROM orh WHERE id = ?", (doc_id,)).fetchone()
    if not h or h["type"] != "SO" or h["stat"] in ("DRAFT", "CANCELLED"):
        return
    rows = conn.execute("SELECT qty, qty_del, qty_cx, fshrt FROM v_so_line WHERE so = ?", (doc_id,)).fetchall()
    if not rows:
        return
    any_del = any(r["qty_del"] or r["qty_cx"] for r in rows)
    all_done = all(r["fshrt"] or r["qty_del"] + r["qty_cx"] >= r["qty"] - 1e-9 for r in rows)
    stat = "CLOSED" if all_done else ("PARTIAL" if any_del else "CONFIRMED")
    if stat != h["stat"]:
        conn.execute("UPDATE orh SET stat = ? WHERE id = ?", (stat, doc_id))


# ═════════════════════════════ Availability ═════════════════════════════

@router.get("/api/parts/{sku}/availability")
def availability(sku: str, loc_id: Optional[int] = None):
    """On hand, reserved, available and on order — the four numbers somebody
    needs before promising a customer a date. Reserved is never stored: it is
    what open sales order lines still owe."""
    conn = conn_()
    try:
        sku = (sku or "").strip().upper()
        sql = ("SELECT l.id AS loc_id, l.full AS loc_full, l.name AS loc_name, "
               "COALESCE((SELECT SUM(qty) FROM stk WHERE sku = ? AND loc = l.id AND sts = 'OK'), 0) AS onhand, "
               "COALESCE((SELECT SUM(qty) FROM stk WHERE sku = ? AND loc = l.id AND sts = 'DM'), 0) AS damaged, "
               "COALESCE((SELECT SUM(qty) FROM stk WHERE sku = ? AND loc = l.id AND sts IN ('QT','BL')), 0) AS held, "
               "COALESCE((SELECT SUM(qty) FROM stk WHERE sku = ? AND loc = l.id AND sts = 'IT'), 0) AS transit, "
               "COALESCE((SELECT qres FROM v_qres WHERE sku = ? AND loc = l.id), 0) AS reserved, "
               "COALESCE((SELECT qto FROM v_qto WHERE sku = ? AND loc = l.id), 0) AS onorder "
               "FROM loc l JOIN trd t ON t.id = l.trd "
               "WHERE instr(t.role, 'O') > 0 AND l.type IN ('WH','PL')")
        params = [sku] * 6
        if loc_id:
            sql += " AND l.id = ?"; params.append(loc_id)
        rows = []
        for r in conn.execute(sql + " ORDER BY l.full", params):
            d = dict(r)
            d["available"] = round(d["onhand"] - d["reserved"], units.QDEC)
            rows.append(d)
        return rows
    finally:
        conn.close()


# ═════════════════════════════ Deliveries ═════════════════════════════

def _credit(conn, trd_id):
    d = credit.status_of(conn, trd_id)
    d.update(credit.owed_by(conn, trd_id).get(trd_id, {"owed": 0.0, "overdue": 0.0}))
    return d


@router.get("/api/parts/{sku}/so-lines")
def part_so_lines(sku: str):
    """Confirmed customer order lines still to deliver for a part — what is
    reserved (Parts screen, tab Customer orders)."""
    conn = conn_()
    try:
        p = conn.execute("SELECT sku FROM par WHERE sku = ?", (sku.strip().upper(),)).fetchone() or \
            conn.execute("SELECT sku FROM par WHERE sku = ?", (sku.strip(),)).fetchone()
        if not p:
            raise HTTPException(404, f"Part {sku} not found")
        rows = conn.execute(
            """SELECT v.so, v.num, v.line, v.stat, t.code AS customer, t.name AS customer_name,
                      COALESCE(t.cst, 'G') AS cst, l.full AS loc_full, l.name AS loc_name,
                      v.qty, v.qty_del, v.qty_open, v.dneed, v.dexp,
                      COALESCE((SELECT SUM(qty) FROM stk WHERE sku = v.sku AND loc = v.loc
                                AND sts = 'OK'), 0) AS onhand
               FROM v_so_line v JOIN trd t ON t.id = v.trd JOIN loc l ON l.id = v.loc
               WHERE v.sku = ? AND v.qty_open > 0
               ORDER BY v.dneed IS NULL, v.dneed, v.num, v.line""", (p["sku"],)).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


@router.get("/api/deliveries/open-lines")
def open_lines(customer: str, loc_id: int, type: str = "DC"):
    """DC: what is still owed to this customer from this warehouse, with what is
    actually on the shelf beside it. RC: what was delivered and can come back."""
    conn = conn_()
    try:
        c = _trd(conn, customer.strip(), "C")
        if type == "RC":
            rows = conn.execute(
                "SELECT v.id AS orl, v.so, v.num, v.line, v.sku, v.qty, v.qty_del, v.qty_del AS qty_open, "
                "v.price, v.dneed, p.name AS part_name, p.uni, "
                "COALESCE((SELECT SUM(qty) FROM stk WHERE sku = v.sku AND loc = v.loc AND sts = 'OK'), 0) AS onhand, "
                "NULL AS bins FROM v_so_line v JOIN par p ON p.sku = v.sku "
                "WHERE v.trd = ? AND v.loc = ? AND v.qty_del > 0 AND COALESCE(p.ptyp, '') <> 'S' ORDER BY v.so DESC, v.line",
                (c["id"], loc_id)).fetchall()
            return {"customer": dict(c), "credit": _credit(conn, c["id"]), "lines": [dict(r) for r in rows]}
        rows = conn.execute(
            "SELECT v.id AS orl, v.so, v.num, v.line, v.sku, v.qty, v.qty_del, v.qty_open, v.price, "
            "v.dneed, p.name AS part_name, p.uni, "
            "COALESCE((SELECT SUM(qty) FROM stk WHERE sku = v.sku AND loc = v.loc AND sts = 'OK'), 0) AS onhand, "
            "(SELECT GROUP_CONCAT(bin || ' (' || CAST(qty AS INT) || ')', ', ') FROM stk "
            " WHERE sku = v.sku AND loc = v.loc AND qty > 0 AND sts = 'OK') AS bins "
            "FROM v_so_line v JOIN par p ON p.sku = v.sku "
            "WHERE v.trd = ? AND v.loc = ? AND v.qty_open > 0 ORDER BY v.dneed, v.so, v.line",
            (c["id"], loc_id)).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["itv"] = _is_itv_line(conn, {"id": r["orl"], "sku": r["sku"]})   # goes on an intervention
            out.append(d)
        labs = [dict(r) for r in conn.execute("SELECT code, name FROM lab WHERE fact = 1 ORDER BY code")]
        return {"customer": dict(c), "credit": _credit(conn, c["id"]), "lines": out, "labs": labs}
    finally:
        conn.close()


# Set by picking.py while it posts the delivery of a picking list: a warehouse
# that uses picking only delivers that way.
FROM_PICKING = contextvars.ContextVar("from_picking", default=False)


class DeliveryLineIn(BaseModel):
    orl: int
    qty: float
    bin: Optional[str] = None
    nums: Optional[str] = None     # serial / lot numbers going out (tracked part); empty = the oldest
    hrs: Optional[float] = None    # a service line: hours actually worked (empty = its quantity)


class DeliveryIn(BaseModel):
    type: str = "DC"            # DC delivery, RC return from customer
    rret: Optional[str] = None  # RC: EX exchange (damaged) · WP wrong part · RF refund
    customer: str
    loc_id: int
    ddoc: Optional[Day] = None
    note: Optional[str] = None
    lines: List[DeliveryLineIn]
    tech: Optional[str] = None      # services: the technician
    lab: Optional[str] = None       # services: their labour type code (its cost rate makes the cost)
    work: Optional[str] = None      # services: the work done (the note of the intervention)
    peg_ok: bool = False            # deliver even what is held for another customer's emergency order


def _is_itv_line(conn, r):
    """A service line outside a kit goes on an intervention; a kit is delivered whole."""
    if not stock_moves.is_service(conn, r["sku"]):
        return False
    k = conn.execute("SELECT kit FROM orl WHERE id = ?", (r["id"],)).fetchone()
    return not (k and k["kit"])


@router.post("/api/deliveries", status_code=201)
def post_delivery(body: DeliveryIn, request: Request):
    """Stock leaves at its weighted average cost, so the margin on the line is
    the real one rather than a standard cost."""
    if body.type not in ("DC", "RC"):
        raise HTTPException(400, "Type must be DC (delivery) or RC (return from customer)")
    lines = [l for l in body.lines if l.qty and l.qty > 0]
    if not lines:
        raise HTTPException(400, "Nothing to deliver")
    ddoc = body.ddoc or today()
    conn = begin_write(conn_())
    try:
        c = _trd(conn, body.customer.strip(), "C")
        if body.type == "DC":
            credit.check_not_blocked(conn, c["id"], "Delivering")
        loc = _loc(conn, body.loc_id)
        auth.check_loc(request, loc["id"], loc["full"])
        own = _own_of(conn, body.loc_id)

        so_lines, asked = {}, {}
        for l in lines:
            r = conn.execute("SELECT * FROM v_so_line WHERE id = ?", (l.orl,)).fetchone()
            if not r:
                raise HTTPException(404, f"Sales order line {l.orl} not found")
            if r["trd"] != c["id"]:
                raise HTTPException(400, f"{r['num']} line {r['line']} is not an order of {c['code']}")
            if r["loc"] != loc["id"]:
                raise HTTPException(400, f"{r['num']} line {r['line']} does not ship from {loc['full']}")
            # The same order line can come twice (two bins): what counts is the total.
            asked[l.orl] = round(asked.get(l.orl, 0) + l.qty, 6)
            if body.type == "DC" and asked[l.orl] > r["qty_open"] + 1e-9:
                raise HTTPException(400, f"{r['num']} line {r['line']}: only {r['qty_open']:g} still to deliver")
            if body.type == "RC" and asked[l.orl] > r["qty_del"] + 1e-9:
                raise HTTPException(400, f"{r['num']} line {r['line']}: only {r['qty_del']:g} delivered — "
                                         "cannot take more back")
            units.check_qty(conn, r["sku"], l.qty, f"{r['num']} line {r['line']}")
            if body.type == "RC" and stock_moves.is_service(conn, r["sku"]):
                raise HTTPException(400, f"{r['num']} line {r['line']}: a service done is not returned — "
                                         "cancel the intervention, or credit it")
            so_lines[l.orl] = r
        itv = {l.orl for l in lines if body.type == "DC" and _is_itv_line(conn, so_lines[l.orl])}
        goods = [l for l in lines if l.orl not in itv]
        services = [l for l in lines if l.orl in itv]
        # Goods from a warehouse that picks go through the picking list; services never do.
        if goods and body.type == "DC" and not FROM_PICKING.get() and \
                conn.execute("SELECT fpick FROM loc WHERE id = ?", (loc["id"],)).fetchone()["fpick"]:
            raise HTTPException(400, f"{loc['full']} uses picking — print the picking list from the sales order, "
                                     "the delivery is posted when the picking is done"
                                     + (" (services can be posted on their own as an intervention)" if services else ""))
        if goods and body.type == "DC":
            # 5.2: stock that arrived on an emergency order is held for its customer
            import emergency
            emergency.check_delivery(conn, loc["id"], [(l.orl, so_lines[l.orl]["sku"], l.qty) for l in goods],
                                     force=body.peg_ok or FROM_PICKING.get())
        lab = None
        if services and (body.lab or "").strip():
            lab = conn.execute("SELECT id, code, rate FROM lab WHERE code = ? COLLATE NOCASE", (body.lab.strip(),)).fetchone()
            if not lab:
                raise HTTPException(400, f"Labour type {body.lab} not found")
        for l in services:
            if l.hrs is not None and l.hrs < 0:
                raise HTTPException(400, "Hours worked cannot be negative")
        rret = (body.rret or "").strip().upper() or None
        if body.type == "RC" and rret not in ("EX", "WP", "RF"):
            raise HTTPException(400, "Pick why the part comes back: exchange (damaged), wrong part or refund")
        if body.type == "DC":
            rret = None

        itv_id = None
        if services:
            # The services: an intervention of their own (IV), its cost = the hours worked x the technician's rate.
            itv_id = conn.execute(
                "INSERT INTO mvh (num, type, trd, loc, ddoc, note, cre, fitv, tech, lab) VALUES (?, 'DC', ?, ?, ?, ?, ?, 1, ?, ?)",
                (numbering.next_number(conn, "IV"), c["id"], loc["id"], ddoc,
                 (body.work or body.note or "").strip() or None, auth.me_id(request),
                 (body.tech or "").strip() or None, lab["id"] if lab else None)).lastrowid
            for n, l in enumerate(services, start=1):
                sl = so_lines[l.orl]
                qty = round(l.qty, units.QDEC)
                hrs = l.hrs if l.hrs is not None else (qty if lab else None)
                val = round((hrs or 0) * lab["rate"] / qty, 6) if lab and qty else 0.0
                conn.execute("INSERT INTO mvl (mvh, line, orl, sku, qty, val, finv, hrs) VALUES (?, ?, ?, ?, ?, ?, 1, ?)",
                             (itv_id, n, l.orl, sl["sku"], qty, val, hrs))
        lines = goods
        mvh_id = None
        if goods:
            mvh_id = conn.execute(
                "INSERT INTO mvh (num, type, trd, loc, ddoc, note, cre, rret) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (numbering.next_number(conn, body.type), body.type, c["id"], loc["id"], ddoc,
                 (body.note or "").strip() or None, auth.me_id(request), rret)).lastrowid

        for n, l in enumerate(lines, start=1):
            sl = so_lines[l.orl]
            qty = round(l.qty, units.QDEC)
            bin_ = (l.bin or "").strip() or None
            if body.type == "DC":
                cost, taken = stock_moves.remove_spread(conn, sl["sku"], own["id"], loc["id"], qty, bin_,
                                                        ddoc, f"{sl['sku']} at {loc['full']}")
                if not bin_ and len(taken) == 1:
                    bin_ = taken[0][0]          # record where it actually came from
            else:
                _, cost = stock_moves.avg_cost(conn, sl["sku"], own["id"], loc["id"])
                cost = cost or 0
                # A damaged part is kept apart (status Damaged) until it goes
                # back to the supplier or is scrapped.
                stock_moves.add_stock(conn, sl["sku"], own["id"], loc["id"], qty, cost, bin_, ddoc,
                                      stock_moves.DAMAGED if rret == "EX" else stock_moves.USABLE)
            ml_id = conn.execute(
                "INSERT INTO mvl (mvh, line, orl, sku, qty, val, bin, finv, sts) VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?)",
                (mvh_id, n, l.orl, sl["sku"], qty, cost, bin_, "DM" if rret == "EX" else None)).lastrowid
            tracking.record(conn, ml_id, l.nums)

        # Exchange: the new part goes out at once, on the same order lines —
        # nothing changes on the order or the invoice.
        repl_id = None
        if rret == "EX":
            repl_id = conn.execute(
                "INSERT INTO mvh (num, type, trd, loc, ddoc, note, cre, lnk) VALUES (?, 'DC', ?, ?, ?, ?, ?, ?)",
                (numbering.next_number(conn, "DC"), c["id"], loc["id"], ddoc,
                 f"Replacement for damaged part(s) returned", auth.me_id(request), mvh_id)).lastrowid
            for n, l in enumerate(lines, start=1):
                sl = so_lines[l.orl]
                qty = round(l.qty, units.QDEC)
                cost, taken = stock_moves.remove_spread(conn, sl["sku"], own["id"], loc["id"], qty, None,
                                                        ddoc, f"Replacement {sl['sku']} at {loc['full']}")
                rl = conn.execute(
                    "INSERT INTO mvl (mvh, line, orl, sku, qty, val, bin, finv) VALUES (?, ?, ?, ?, ?, ?, ?, 1)",
                    (repl_id, n, l.orl, sl["sku"], qty, cost, taken[0][0] if len(taken) == 1 else None)).lastrowid
                tracking.record(conn, rl)
            conn.execute("UPDATE mvh SET lnk = ? WHERE id = ?", (repl_id, mvh_id))

        # One transaction to the end: a return is never saved without its credit note.
        sos = sorted({s["so"] for s in so_lines.values()})
        for so in sos:
            _refresh_status(conn, so)
        # Wrong part / refund on goods already invoiced: the credit note is due now.
        credits = []
        if rret in ("WP", "RF"):
            import billing
            for so in sos:
                cc = billing.credit_due(conn, so, request, rmv=mvh_id)
                if cc:
                    credits.append(cc)
        conn.commit()
        if mvh_id:
            files.queue(request, "DL", mvh_id)
        if itv_id:
            files.queue(request, "DL", itv_id)
        if repl_id:
            files.queue(request, "DL", repl_id)
        out = get_delivery(mvh_id or itv_id)
        # Goods and services in one go: the delivery, and its intervention alongside.
        out["intervention"] = get_delivery(itv_id) if itv_id and mvh_id else None
        out["replacement"] = get_delivery(repl_id) if repl_id else None
        out["credits"] = credits
        out["orders"] = [dict(r) for r in conn.execute(
            f"SELECT id, num FROM orh WHERE id IN ({','.join('?' * len(sos))})", sos)] if sos else []
        return out
    finally:
        conn.close()


@router.get("/api/deliveries")
def list_deliveries(customer: Optional[str] = None, limit: int = 50):
    conn = conn_()
    try:
        sql = ("SELECT h.id, h.num, h.type, h.ddoc, h.note, h.rret, h.fitv, h.tech, t.code AS trd_code, t.name AS trd_name, "
               "l.full AS loc_full, l.name AS loc_name, (SELECT name FROM cod WHERE dom = 'mvh.rret' AND code = h.rret) AS rret_name, "
               "(SELECT num FROM mvh x WHERE x.id = h.lnk) AS lnk_num, "
               "(SELECT COUNT(*) FROM mvl WHERE mvh = h.id AND fcan = 0) AS nlines, "
               "(SELECT GROUP_CONCAT(num, ', ') FROM (SELECT DISTINCT i.num FROM inl x JOIN inh i ON i.id = x.inh "
               "  JOIN mvl m ON m.id = x.mvl WHERE m.mvh = h.id AND i.type = 'CU' ORDER BY i.num)) AS inv_nums "
               "FROM mvh h JOIN trd t ON t.id = h.trd JOIN loc l ON l.id = h.loc "
               "WHERE h.type IN ('DC','RC')")
        params: list = []
        if customer:
            sql += " AND t.code = ?"; params.append(customer)
        sql += " ORDER BY h.id DESC LIMIT ?"; params.append(limit)
        rows = [dict(r) for r in conn.execute(sql, params)]
        import billing
        pend = billing.pending_mvl(conn)
        open_dl = {r[0] for r in conn.execute(
            f"SELECT DISTINCT mvh FROM mvl WHERE id IN ({','.join('?' * len(pend))})", list(pend))} if pend else set()
        for r in rows:
            r["to_invoice"] = r["id"] in open_dl
        return rows
    finally:
        conn.close()


@router.get("/api/deliveries/{mvh_id}")
def get_delivery(mvh_id: int):
    conn = conn_()
    try:
        h = conn.execute(
            "SELECT h.*, t.code AS trd_code, t.name AS trd_name, l.full AS loc_full, l.name AS loc_name, "
            "(SELECT name FROM cod WHERE dom = 'mvh.rret' AND code = h.rret) AS rret_name, "
            "(SELECT num FROM mvh x WHERE x.id = h.lnk) AS lnk_num, b.code AS lab_code, b.name AS lab_name, "
            "u.code AS cre_code FROM mvh h JOIN trd t ON t.id = h.trd JOIN loc l ON l.id = h.loc "
            "LEFT JOIN usr u ON u.id = h.cre LEFT JOIN lab b ON b.id = h.lab WHERE h.id = ?", (mvh_id,)).fetchone()
        if not h or h["type"] not in ("DC", "RC"):
            raise HTTPException(404, "Delivery not found")
        lines = conn.execute(
            "SELECT m.*, p.name AS part_name, p.uni, o.num AS so_num, o.id AS so_id, ol.line AS so_line, "
            "ol.price * (1 - COALESCE(ol.disc, 0) / 100.0) AS price, ol.price AS list_price, ol.disc, "
            "(SELECT COALESCE(SUM(amt), 0) FROM cva WHERE cva.dlv = m.id) AS dadj "
            "FROM mvl m JOIN par p ON p.sku = m.sku "
            "LEFT JOIN orl ol ON ol.id = m.orl LEFT JOIN orh o ON o.id = ol.orh "
            "WHERE m.mvh = ? ORDER BY m.line", (mvh_id,)).fetchall()
        d = dict(h)
        d["lines"] = []
        for r in lines:
            ln = dict(r)
            ln["amount"] = round((ln["qty"] or 0) * (ln["price"] or 0), 2)
            # The real cost: the average cost it left at, corrected by the real
            # landed costs that arrived afterwards (cva).
            ln["cost_total"] = round((ln["qty"] or 0) * (ln["val"] or 0) + (ln["dadj"] or 0), 2)
            ln["unit_cost"] = round(ln["cost_total"] / ln["qty"], 4) if ln["qty"] else None
            ln["margin"] = round(ln["amount"] - ln["cost_total"], 2)
            d["lines"].append(ln)
        d["total"] = round(sum(l["amount"] for l in d["lines"]), 2)
        d["total_cost"] = round(sum(l["cost_total"] for l in d["lines"]), 2)
        d["total_margin"] = round(d["total"] - d["total_cost"], 2)
        # Invoicing: the invoices made from it and what is left to invoice.
        d["invoices"] = [dict(r) for r in conn.execute(
            "SELECT DISTINCT i.id, i.num, i.type FROM inl x JOIN inh i ON i.id = x.inh JOIN mvl m ON m.id = x.mvl "
            "WHERE m.mvh = ? AND i.type IN ('CU','CC') ORDER BY i.id", (mvh_id,))]
        d["to_invoice"] = 0.0
        if h["type"] == "DC" and not h["lnk"]:
            import billing
            pend = billing.pending_mvl(conn, h["trd"])
            d["to_invoice"] = round(sum(pend.get(l["id"], 0) * (l["price"] or 0) for l in d["lines"]), 2)
        return d
    finally:
        conn.close()
