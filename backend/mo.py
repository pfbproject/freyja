"""Freyja — manufacturing orders (MO).

An MO is an order of type MO (orh / orl): the part made (msku), how many (mqty),
where (loc: the plant / warehouse it is made and stocked in), when (mstart,
mdue), for whom (make to order: src = the sales order, morl = its line).

  Planned   (DRAFT)      everything editable. Its components (orl lines) come
                         from the bill of materials valid on the start day,
                         phantoms opened up, scrap included; its operations
                         (mop / mol) from the routing; dates are scheduled
                         backward from the due day over the cost centres'
                         working days.
  Released  (CONFIRMED)  frozen, with its planned cost (pmat / pmach / plab).
                         The storeman picks the components on a picking list
                         (PK, src = the MO): validating the picking issues them
                         (movement MI, at average cost). A warehouse without
                         picking can issue straight from the MO.
  In progress (PARTIAL)  the operators report each operation: good and scrap
                         quantity, machine hours, labour hours per type (mcf /
                         mcl, costed at the rates of the day). The last operation
                         receives the good quantity into stock (movement MR) at
                         the planned unit cost, and consumes the backflushed
                         components of its quantity.
  Closed    (CLOSED)     actual cost = components issued + machine + labour.
                         The difference with what was received (the variance)
                         goes onto the average cost of the part still in stock
                         at that location — actual costing, settled at close.
  Cancelled              only while nothing has moved.
"""
import json
import math
from datetime import date, timedelta
from typing import List, Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

import audit
import auth
import currency
import manufacturing as mfg
import numbering
import projects
import sales
import stock_moves
import tracking
import units
from core import REORDER_LOC_TYPES, get_conn, Day, begin_write

router = APIRouter()

OPEN = ("CONFIRMED", "PARTIAL")


def _today():
    return date.today().isoformat()


def _plant(conn, loc_id):
    l = conn.execute("SELECT l.id, l.full, l.name, l.type, l.trd, l.fpick, t.role FROM loc l JOIN trd t ON t.id = l.trd "
                     "WHERE l.id = ?", (loc_id,)).fetchone()
    if not l:
        raise HTTPException(404, "Location not found")
    if "O" not in (l["role"] or "") or l["type"] not in REORDER_LOC_TYPES:
        raise HTTPException(400, f"{l['full']} is not one of your own warehouses or plants")
    return l


def _mo(conn, mo_id):
    h = conn.execute("SELECT * FROM orh WHERE id = ? AND type = 'MO'", (mo_id,)).fetchone()
    if not h:
        raise HTTPException(404, "Manufacturing order not found")
    return h


# ═════════════════════════════ Components, operations, schedule ═════════════════════════════

def components(conn, bom_id, qty, day):
    """The component lines for qty of the part: phantoms opened up (their own BOM in place)."""
    out = {}

    def add(b, need_parent, opr_parent, path):
        for l in conn.execute("SELECT l.*, p.ptyp FROM bml l JOIN par p ON p.sku = l.sku WHERE l.bom = ? ORDER BY l.line",
                              (b["id"],)).fetchall():
            need = need_parent / b["qty"] * l["qty"] * (1 + (l["scrap"] or 0) / 100)
            if l["fphan"]:
                child = mfg.applicable(conn, l["sku"], day)
                if not child:
                    raise HTTPException(400, f"{l['sku']} is a phantom with no released bill of materials on {day}")
                if l["sku"] in path:
                    raise HTTPException(400, "Loop in the bills of materials through " + l["sku"])
                add(child, need, l["opr"] or opr_parent, path | {l["sku"]})
                continue
            key = (l["sku"], l["opr"] or opr_parent, l["fbfl"])
            out[key] = out.get(key, 0) + need

    b = conn.execute("SELECT * FROM bom WHERE id = ?", (bom_id,)).fetchone()
    add(b, float(qty), None, {b["sku"]})
    return [{"sku": k[0], "opr": k[1], "fbfl": k[2], "qty": round(v, units.QDEC)} for k, v in out.items()]


def _workday(conn, ccn_id, d, exc):
    c = conn.execute("SELECT * FROM ccn WHERE id = ?", (ccn_id,)).fetchone()
    return mfg.day_hours(dict(c), "ccn", d, exc, rentals=False) > 0 if c else d.isoweekday() <= 5


def schedule(conn, ops, qty, due: Optional[str] = None, start: Optional[str] = None):
    """Dates of each operation: backward from the due day (or forward from the start), each taking
    ceil(machine hours / hours a day of one machine) working days of its cost centre, then its wait days."""
    exc = mfg._exceptions(conn)

    def length(o):
        if o.get("sub"):
            return max(1, int(o.get("slead") or 0))
        c = conn.execute("SELECT hshift, nshift, eff FROM ccn WHERE id = ?", (o["ccn"],)).fetchone()
        per = c["hshift"] * c["nshift"] * c["eff"] / 100 if c else 8
        return max(1, math.ceil((o["setup"] + o["run"] * qty) / per - 1e-9)) if per else 1

    def step(d, n, ccn, back):
        """n working days of ccn ending (back) / starting on d: returns the other end."""
        k = 0
        while not _workday(conn, ccn, d, exc):
            d += timedelta(days=-1 if back else 1)
        while True:
            if _workday(conn, ccn, d, exc):
                k += 1
                if k >= n:
                    return d
            d += timedelta(days=-1 if back else 1)

    if not ops:
        d = due or start or _today()
        return d, d
    if not due:                                   # forward, from the start (or today)
        d = date.fromisoformat(start or _today())
        for o in ops:
            o["dstart"] = d.isoformat()
            end = step(d, length(o), o["ccn"], back=False)
            o["dend"] = end.isoformat()
            d = end + timedelta(days=1 + int(math.ceil(o["wait"])))
        return ops[0]["dstart"], ops[-1]["dend"]
    d = date.fromisoformat(due or _today())
    for o in reversed(ops):
        o["dend"] = d.isoformat()
        s = step(d, length(o), o["ccn"], back=True)
        o["dstart"] = s.isoformat()
        d = s - timedelta(days=1 + int(math.ceil(o["wait"])))
    return ops[0]["dstart"], ops[-1]["dend"]


def _build(conn, mo_id, sku, qty, loc, bom_id, rtg_id, due, start):
    """(Re)write the components, the operations and the dates of a planned order."""
    day = start or due or _today()
    comps = components(conn, bom_id, qty, day)
    conn.execute("DELETE FROM orl WHERE orh = ?", (mo_id,))
    for n, c in enumerate(sorted(comps, key=lambda c: (c["opr"] or 0, c["sku"])), start=1):
        if c["qty"] <= 0:
            continue
        conn.execute("INSERT INTO orl (orh, line, ltyp, sku, loc, qty, opr, fbfl) VALUES (?, ?, 'P', ?, ?, ?, ?, ?)",
                     (mo_id, n * 10, c["sku"], loc, c["qty"], c["opr"], 1 if c["fbfl"] else 0))
    conn.execute("DELETE FROM mol WHERE mop IN (SELECT id FROM mop WHERE orh = ?)", (mo_id,))
    conn.execute("DELETE FROM mop WHERE orh = ?", (mo_id,))
    ops = []
    if rtg_id:
        for o in conn.execute("SELECT * FROM rto WHERE rtg = ? ORDER BY opr", (rtg_id,)).fetchall():
            ops.append(dict(o))
    mstart, mdue = schedule(conn, ops, qty, due, start)
    for o in ops:
        oid = conn.execute("INSERT INTO mop (orh, opr, name, ccn, setup, run, wait, dstart, dend, sub, sprice, slead) "
                           "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                           (mo_id, o["opr"], o["name"], o["ccn"], o["setup"], o["run"], o["wait"],
                            o.get("dstart"), o.get("dend"), o.get("sub"), o.get("sprice"), o.get("slead"))).lastrowid
        conn.execute("INSERT INTO mol (mop, lab, npeop, setup, run) SELECT ?, lab, npeop, setup, run FROM rtl WHERE rto = ?",
                     (oid, o["id"]))
    ex = mfg.explode(conn, sku, qty, day, bom_id)
    rc = mfg.routing_cost(conn, sku, qty, day, rtg_id) if rtg_id else None
    # planned cost of THIS order: its own components (made ones at their full cost) + its own operations
    pmat = sum(r["cost"] or 0 for r in ex["rows"] if r["level"] == 1)
    conn.execute("UPDATE orh SET mstart = ?, mdue = ?, pmat = ?, pmach = ?, plab = ? WHERE id = ?",
                 (mstart, mdue, round(pmat, 4), rc["machine"] if rc else 0, rc["labour"] if rc else 0, mo_id))


# ═════════════════════════════ Reading ═════════════════════════════

def _issued(conn, orl_id):
    """Issued to the order (not cancelled): qty and value."""
    r = conn.execute("SELECT COALESCE(SUM(l.qty), 0), COALESCE(SUM(l.qty * COALESCE(l.val, 0)), 0) FROM mvl l "
                     "JOIN mvh h ON h.id = l.mvh AND h.type = 'MI' WHERE l.orl = ? AND l.fcan = 0", (orl_id,)).fetchone()
    return r[0], r[1]


def _in_picking(conn, orl_id):
    r = conn.execute("SELECT COALESCE(SUM(l.qty), 0) FROM orl l JOIN orh h ON h.id = l.orh AND h.type = 'PK' "
                     "WHERE h.stat IN ('OPEN','POSTING') AND l.src = ?", (orl_id,)).fetchone()
    return r[0]


# ═════════════════════════════ Subcontracting: components sent out (5.3) ═════════════════════════════
# Components the subcontractor works with are sent to OUR stock at their place
# (a Consignment location of the subcontractor, made the first time): a
# transfer (TR) linked to the order. They stay ours until the subcontracted
# operation is reported: then what the quantity used is issued (MI) from
# there, like a backflush. What is left can come back by another transfer.

def sub_location(conn, sub_id, plant_id, create=True):
    """Our consignment location at the subcontractor (type CS), made on first use."""
    r = conn.execute("SELECT * FROM loc WHERE trd = ? AND type = 'CS' ORDER BY COALESCE(fdef, 0) DESC, id LIMIT 1",
                     (sub_id,)).fetchone()
    if r or not create:
        return r
    t = conn.execute("SELECT code, name FROM trd WHERE id = ?", (sub_id,)).fetchone()
    cur = conn.execute("SELECT cur FROM loc WHERE id = ?", (plant_id,)).fetchone()["cur"]
    code, n = "CS", 1
    while conn.execute("SELECT 1 FROM loc WHERE trd = ? AND code = ?", (sub_id, code)).fetchone():
        n += 1
        code = f"CS{n}"
    conn.execute("INSERT INTO loc (trd, code, full, name, type, cur) VALUES (?, ?, ?, ?, 'CS', ?)",
                 (sub_id, code, t["code"] + code, f"Our stock at {t['name']}"[:60], cur))
    return conn.execute("SELECT * FROM loc WHERE trd = ? AND code = ?", (sub_id, code)).fetchone()


def _at_sub(conn, orl_id):
    """(sent, back, consumed there) of one component: sent out by TR from the plant,
    sent back by TR, issued (MI) from a location held by a third party."""
    r = conn.execute(
        """SELECT COALESCE(SUM(CASE WHEN h.type = 'TR' AND lt.type = 'CS' THEN l.qty END), 0),
                  COALESCE(SUM(CASE WHEN h.type = 'TR' AND lf.type = 'CS' THEN l.qty END), 0),
                  COALESCE(SUM(CASE WHEN h.type = 'MI' AND lf.type = 'CS' THEN l.qty END), 0)
           FROM mvl l JOIN mvh h ON h.id = l.mvh JOIN loc lf ON lf.id = h.loc LEFT JOIN loc lt ON lt.id = h.dest
           WHERE l.orl = ? AND l.fcan = 0 AND h.mor IS NOT NULL""", (orl_id,)).fetchone()
    return r[0], r[1], r[2]


def _received(conn, mo_id):
    r = conn.execute("SELECT COALESCE(SUM(l.qty), 0), COALESCE(SUM(l.qty * COALESCE(l.val, 0)), 0) FROM mvl l "
                     "JOIN mvh h ON h.id = l.mvh AND h.type = 'MR' JOIN orh o ON o.id = h.mor "
                     "WHERE h.mor = ? AND l.sku = o.msku AND l.fcan = 0", (mo_id,)).fetchone()
    return r[0], r[1]


def _taken_off(conn, mo_id):
    """A parts swap: the value of the old parts it put back into stock (they are no production)."""
    return conn.execute("SELECT COALESCE(SUM(l.qty * COALESCE(l.val, 0)), 0) FROM mvl l JOIN mvh h ON h.id = l.mvh AND h.type = 'MR' "
                        "JOIN orh o ON o.id = h.mor WHERE h.mor = ? AND l.sku <> o.msku AND l.fcan = 0", (mo_id,)).fetchone()[0]


def mo_full(conn, mo_id):
    h = conn.execute(
        "SELECT o.*, p.name AS part_name, CASE WHEN p.mdl IS NOT NULL THEN p.des END AS conf, p.uni, l.full AS loc_full, l.name AS loc_name, l.fpick, t.code AS trd_code, "
        "t.name AS trd_name, s.num AS so_num, sl.line AS so_line, b.rev AS bom_rev, r.rev AS rtg_rev, u.code AS cre_code, "
        "(SELECT num FROM prj WHERE id = o.prj) AS prj_num, "
        "(SELECT num FROM orh x WHERE x.id = o.mpar) AS mpar_num, (SELECT code FROM dep WHERE id = o.dep) AS dep_code "
        "FROM orh o JOIN par p ON p.sku = o.msku JOIN loc l ON l.id = o.loc LEFT JOIN trd t ON t.id = o.trd "
        "LEFT JOIN orh s ON s.id = o.src LEFT JOIN orl sl ON sl.id = o.morl LEFT JOIN bom b ON b.id = o.mbom "
        "LEFT JOIN rtg r ON r.id = o.mrtg LEFT JOIN usr u ON u.id = o.cre WHERE o.id = ? AND o.type = 'MO'",
        (mo_id,)).fetchone()
    if not h:
        raise HTTPException(404, "Manufacturing order not found")
    out = dict(h)
    import partopts                                    # the customer's bike as it was ordered, else as it is drawn today
    k = conn.execute("SELECT pic FROM orl WHERE id = ? AND sku = ?", (h["morl"], h["msku"])).fetchone() if h["morl"] else None
    out["pic"] = json.loads(k["pic"]) if k and k["pic"] else partopts.picture_of(conn, h["msku"])
    comps, mat_actual = [], 0.0
    for l in conn.execute("SELECT l.*, p.name, p.uni FROM orl l JOIN par p ON p.sku = l.sku WHERE l.orh = ? ORDER BY l.line",
                          (mo_id,)).fetchall():
        iq, iv = _issued(conn, l["id"])
        pk = _in_picking(conn, l["id"])
        sent, back, used = _at_sub(conn, l["id"])
        at_sub = round(max(sent - back - used, 0), units.QDEC)      # 5.3: at the subcontractor, still ours
        mat_actual += iv
        comps.append(dict(l) | {"issued": round(iq, units.QDEC), "issued_value": round(iv, 4), "in_picking": round(pk, units.QDEC),
                                "sent": round(sent - back, units.QDEC), "at_sub": at_sub,
                                "to_issue": round(max(l["qty"] - iq - pk - at_sub, 0), units.QDEC)})
    out["components"] = comps
    mat_actual -= _taken_off(conn, mo_id)
    import swaps
    out["swap"] = swaps.detail(conn, h)
    reps = [dict(r) for r in conn.execute(
        "SELECT f.*, o.opr, o.name AS op_name, u.code AS usr_code, m.num AS mr_num FROM mcf f LEFT JOIN mop o ON o.id = f.mop "
        "LEFT JOIN usr u ON u.id = f.usr LEFT JOIN mvh m ON m.id = f.mvh WHERE f.orh = ? ORDER BY f.id", (mo_id,))]
    for r in reps:
        r["labour"] = [dict(x) for x in conn.execute("SELECT c.*, b.code AS lab_code FROM mcl c JOIN lab b ON b.id = c.lab "
                                                       "WHERE c.mcf = ?", (r["id"],))]
    out["reports"] = reps
    ops = []
    last = conn.execute("SELECT MAX(opr) FROM mop WHERE orh = ?", (mo_id,)).fetchone()[0]
    for o in conn.execute("SELECT o.*, c.code AS ccn_code, c.name AS ccn_name, t.code AS sub_code, t.name AS sub_name, "
                          "(SELECT h.num FROM orl x JOIN orh h ON h.id = x.orh WHERE x.mop = o.id AND h.stat <> 'CANCELLED' "
                          " ORDER BY h.id DESC LIMIT 1) AS sub_po, "
                          "(SELECT h.id FROM orl x JOIN orh h ON h.id = x.orh WHERE x.mop = o.id AND h.stat <> 'CANCELLED' "
                          " ORDER BY h.id DESC LIMIT 1) AS sub_po_id "
                          "FROM mop o JOIN ccn c ON c.id = o.ccn LEFT JOIN trd t ON t.id = o.sub "
                          "WHERE o.orh = ? ORDER BY o.opr", (mo_id,)).fetchall():
        mine = [r for r in reps if r["mop"] == o["id"] and not r["fcan"]]
        lab = [dict(x) for x in conn.execute("SELECT m.*, b.code AS lab_code FROM mol m JOIN lab b ON b.id = m.lab WHERE m.mop = ?",
                                              (o["id"],))]
        sl = sub_location(conn, o["sub"], h["loc"], create=False) if o["sub"] else None
        ops.append(dict(o) | {
            "sub_loc": sl["full"] if sl else None,
            "labour": lab, "last": o["opr"] == last,
            "plan_mh": round(o["setup"] + o["run"] * h["mqty"], 3),
            "plan_lh": round(sum((x["setup"] + x["run"] * h["mqty"]) * x["npeop"] for x in lab), 3),
            "good": round(sum(r["qgood"] for r in mine), units.QDEC), "scrap": round(sum(r["qscrap"] for r in mine), units.QDEC),
            "mh": round(sum(r["mh"] for r in mine), 3),
            "lh": round(sum(x["hours"] for r in mine for x in r["labour"]), 3)})
    out["ops"] = ops
    rq, rv = _received(conn, mo_id)
    live = [r for r in reps if not r["fcan"]]
    # machine: the reports at the cost centre rates, corrected by the rentals settled on it (rental.py)
    rent = [dict(x) for x in conn.execute(
        "SELECT a.*, r.num, c.code AS ccn_code FROM rna a JOIN rnt r ON r.id = a.rnt JOIN ccn c ON c.id = r.ccn "
        "WHERE a.mo = ? ORDER BY r.id", (mo_id,))]
    out["rentals"] = rent
    # 5.3: subcontract invoices — what they invoiced above / below the price absorbed at the report
    sinv = [dict(x) for x in conn.execute(
        """SELECT x.id, i.num, i.ref, i.ddoc, t.code AS sub_code, o.opr, x.qty, x.amt, i.cur, x.sdif, x.spst
           FROM inl x JOIN inh i ON i.id = x.inh JOIN trd t ON t.id = i.trd JOIN orl pl ON pl.id = x.orl
           JOIN mop o ON o.id = pl.mop WHERE o.orh = ? AND i.type IN ('SI','CN') AND i.mst IS NOT 'W'
           ORDER BY i.id""", (mo_id,))]
    out["sub_invoices"] = sinv
    mach = sum(r["mcost"] for r in live) + sum(x["adj"] for x in rent) + \
        sum(x["sdif"] or 0 for x in sinv if x["spst"] == "WIP")
    labc = sum(x["cost"] for r in live for x in r["labour"])
    out["received"] = round(rq, units.QDEC)
    out["cost"] = {"plan": {"materials": h["pmat"], "machine": h["pmach"], "labour": h["plab"],
                            "total": round((h["pmat"] or 0) + (h["pmach"] or 0) + (h["plab"] or 0), 4)},
                   "actual": {"materials": round(mat_actual, 4), "machine": round(mach, 4), "labour": round(labc, 4),
                              "total": round(mat_actual + mach + labc, 4)},
                   "received_value": round(rv, 4), "variance": h["mvar"], "cur": currency.base_code(conn)}
    p = out["cost"]["plan"]
    out["cost"]["plan_unit"] = round(p["total"] / h["mqty"], 4) if h["mqty"] else None
    out["subs"] = _subs_tree(conn, mo_id)
    live_subs = {r["msku"] for r in out["subs"] if r["level"] == 1 and r["stat"] != "CANCELLED"}
    for c in comps:
        c["sub_mo"] = next((r["num"] for r in out["subs"] if r["level"] == 1 and r["msku"] == c["sku"]
                            and r["stat"] != "CANCELLED"), None)
        c["made"] = bool(mfg._is_made(conn.execute("SELECT * FROM par WHERE sku = ?", (c["sku"],)).fetchone()))
    out["subs_missing"] = [] if h["sws"] else sorted({c["sku"] for c in comps if c["made"] and c["sku"] not in live_subs and c["sku"] != h["msku"]})
    out["start_past"] = bool(h["stat"] == "DRAFT" and h["mstart"] and h["mstart"] < _today())
    out["pickings"] = [dict(r) for r in conn.execute(
        "SELECT id, num, stat, dcre, dprt FROM orh WHERE type = 'PK' AND src = ? ORDER BY id", (mo_id,))]
    out["moves"] = [dict(r) for r in conn.execute(
        "SELECT h.id, h.num, h.type, h.ddoc, COUNT(l.id) AS nlines, SUM(l.fcan) AS ncan FROM mvh h JOIN mvl l ON l.mvh = h.id "
        "WHERE h.mor = ? GROUP BY h.id ORDER BY h.id", (mo_id,))]
    return out


@router.get("/api/mo")
def list_mos(stat: Optional[str] = None, sku: Optional[str] = None, loc_id: Optional[int] = None,
             so: Optional[int] = None, request: Request = None, limit: int = 200):
    conn = get_conn()
    try:
        sql = ("SELECT o.id, o.num, o.stat, o.msku, p.name AS part_name, o.mqty, o.mstart, o.mdue, o.loc, l.full AS loc_full, "
               "o.sws, s.num AS so_num, t.name AS trd_name, (SELECT num FROM orh x WHERE x.id = o.mpar) AS mpar_num, "
               "(SELECT COALESCE(SUM(ml.qty), 0) FROM mvl ml JOIN mvh mh ON mh.id = ml.mvh AND mh.type = 'MR' "
               " WHERE mh.mor = o.id AND ml.sku = o.msku AND ml.fcan = 0) AS received "
               "FROM orh o JOIN par p ON p.sku = o.msku JOIN loc l ON l.id = o.loc LEFT JOIN orh s ON s.id = o.src "
               "LEFT JOIN trd t ON t.id = o.trd WHERE o.type = 'MO'")
        args = []
        if stat == "OPEN":
            sql += " AND o.stat IN ('DRAFT','CONFIRMED','PARTIAL')"
        elif stat and stat != "ALL":
            sql += " AND o.stat = ?"; args.append(stat)
        if sku:
            like = sku.strip().replace("*", "%")
            sql += " AND (o.msku LIKE ? OR o.num LIKE ?)"; args += [like, like]
        if loc_id:
            sql += " AND o.loc = ?"; args.append(loc_id)
        if so:
            sql += " AND o.src = ?"; args.append(so)
        mine = auth.allowed_locs(auth.user_of(request)) if request else None
        if mine is not None:
            sql += f" AND o.loc IN ({','.join(str(int(x)) for x in mine) or 'NULL'})"
        rows = conn.execute(sql + " ORDER BY o.mdue IS NULL, o.mdue, o.id LIMIT ?", (*args, limit)).fetchall()
        today = _today()
        return [dict(r) | {"late": bool(r["stat"] in ("DRAFT",) + OPEN and r["mdue"] and r["mdue"] < today
                                        and r["received"] < r["mqty"])} for r in rows]
    finally:
        conn.close()


@router.get("/api/mo/to-pick")
def mo_to_pick(loc_id: int, request: Request):
    """Released orders at this plant with components still to pick (not backflushed), earliest start first,
    with what is free in the bins right now."""
    import picking
    conn = get_conn()
    try:
        auth.check_loc(request, loc_id)
        out = []
        for h in conn.execute("SELECT o.id, o.num, o.msku, o.mqty, o.mstart, o.mdue, o.own, p.name AS part_name FROM orh o "
                              "JOIN par p ON p.sku = o.msku WHERE o.type = 'MO' AND o.stat IN ('CONFIRMED','PARTIAL') "
                              "AND o.loc = ? ORDER BY o.mstart IS NULL, o.mstart, o.num", (loc_id,)).fetchall():
            lines = []
            for c in mo_full(conn, h["id"])["components"]:
                if c["fbfl"] or c["to_issue"] <= 0:
                    continue
                free = sum(q for _, q in picking._free_bins(conn, c["sku"], h["own"], loc_id))
                lines.append({"sku": c["sku"], "opr": c["opr"], "to_pick": c["to_issue"],
                              "available": round(min(free, c["to_issue"]), units.QDEC)})
            if lines:
                out.append(dict(h, lines=lines, nlines=len(lines),
                                ready=sum(1 for l in lines if l["available"] >= l["to_pick"] - 1e-9)))
        return out
    finally:
        conn.close()


@router.get("/api/mo/costs")
def mo_costs(request: Request, dfrom: Optional[str] = None, dto: Optional[str] = None, loc_id: Optional[int] = None):
    """Actual costing at a glance. WIP: open orders, what went in (components, machine, labour) less what came out
    (received at planned cost). Closed in the period: planned vs actual per bucket and the variance put on stock."""
    conn = get_conn()
    try:
        today = _today()
        dfrom = dfrom or (date.today().replace(day=1)).isoformat()
        dto = dto or today
        mine = auth.allowed_locs(auth.user_of(request))
        where = ""
        args = []
        if loc_id:
            where += " AND o.loc = ?"; args.append(loc_id)
        if mine is not None:
            where += f" AND o.loc IN ({','.join(str(int(x)) for x in mine) or 'NULL'})"

        def row(h):
            f = mo_full(conn, h["id"])
            c = f["cost"]
            return {"id": h["id"], "num": h["num"], "stat": h["stat"], "msku": h["msku"], "part_name": f["part_name"],
                    "loc_full": f["loc_full"], "mqty": h["mqty"], "received": f["received"], "so_num": f["so_num"],
                    "mdue": h["mdue"], "mclo": h["mclo"], "plan": c["plan"], "actual": c["actual"],
                    "received_value": c["received_value"], "variance": c["variance"],
                    "wip": round(c["actual"]["total"] - c["received_value"], 4),
                    # what the planned cost of the quantity actually made would have been
                    "plan_made": round(c["plan"]["total"] / h["mqty"] * f["received"], 4) if h["mqty"] else None}
        wip = [row(h) for h in conn.execute(
            f"SELECT o.* FROM orh o WHERE o.type = 'MO' AND o.stat IN ('CONFIRMED','PARTIAL'){where} ORDER BY o.num", args)]
        closed = [row(h) for h in conn.execute(
            f"SELECT o.* FROM orh o WHERE o.type = 'MO' AND o.stat = 'CLOSED' AND substr(o.mclo, 1, 10) BETWEEN ? AND ?"
            f"{where} ORDER BY o.mclo", (dfrom, dto, *args))]
        tot = lambda rows, k: round(sum(r[k] or 0 for r in rows), 2)
        return {"cur": currency.base_code(conn), "dfrom": dfrom, "dto": dto,
                "wip": wip, "wip_total": tot(wip, "wip"),
                "closed": closed, "variance_total": tot(closed, "variance"),
                "closed_actual": round(sum(r["actual"]["total"] for r in closed), 2),
                "closed_plan": round(sum(r["plan_made"] or 0 for r in closed), 2)}
    finally:
        conn.close()


@router.get("/api/mo/{mo_id}")
def get_mo(mo_id: int):
    conn = get_conn()
    try:
        return mo_full(conn, mo_id)
    finally:
        conn.close()


# ═════════════════════════════ Planning ═════════════════════════════

class MoIn(BaseModel):
    sku: Optional[str] = None
    qty: Optional[float] = None
    loc_id: Optional[int] = None
    due: Optional[Day] = None
    start: Optional[Day] = None
    so_line: Optional[int] = None      # make to order: the sales order line (its id)
    bom: Optional[int] = None          # a revision other than the one valid then
    rtg: Optional[int] = None
    note: Optional[str] = None
    prj: Optional[str] = None          # the project it is made for (empty: the sales order line's); '' on a PATCH takes it off
    subs: bool = False                 # also plan the sub-MOs of its made components (multi-level), linked to it


def _revisions(conn, sku, day, bom, rtg):
    b = conn.execute("SELECT * FROM bom WHERE id = ? AND sku = ?", (bom, sku)).fetchone() if bom else mfg.applicable(conn, sku, day)
    if not b:
        raise HTTPException(400, f"{sku} has no released bill of materials valid on {day}")
    if b["stat"] == "OBSOLETE":
        raise HTTPException(400, f"Bill of materials rev {b['rev']} is obsolete")
    r = conn.execute("SELECT * FROM rtg WHERE id = ? AND sku = ?", (rtg, sku)).fetchone() if rtg else \
        mfg.applicable(conn, sku, day, "rtg")
    return b, r


@router.post("/api/mo", status_code=201)
def create_mo(body: MoIn, request: Request):
    conn = begin_write(get_conn())
    try:
        so = sol = None
        if body.so_line:
            sol = conn.execute("SELECT l.*, h.stat AS so_stat, h.trd AS customer, h.id AS so_id, h.num AS so_num FROM orl l "
                               "JOIN orh h ON h.id = l.orh AND h.type = 'SO' WHERE l.id = ?", (body.so_line,)).fetchone()
            if not sol:
                raise HTTPException(404, "Sales order line not found")
            if sol["so_stat"] not in ("CONFIRMED", "PARTIAL"):
                raise HTTPException(400, f"{sol['so_num']} is not confirmed")
            so = sol["so_id"]
        p = mfg._part(conn, body.sku or (sol["sku"] if sol else None))
        if (p["ptyp"] or "B").upper() not in mfg.MADE_TYPES:
            raise HTTPException(400, f"{p['sku']} is a bought part — it is not manufactured")
        if (p["ptyp"] or "").upper() == "K" and not p["kmake"]:
            raise HTTPException(400, f"{p['sku']} is a kit sold as its components — tick 'made' on the kit "
                                     "to build it on a manufacturing order")
        import partopts
        if partopts.needs_choices(conn, p["sku"]):
            raise HTTPException(400, f"{p['sku']} has options: make the build that was chosen "
                                     f"({p['sku']}-…, on the sales order), not the model")
        if sol and sol["sku"] != p["sku"]:
            raise HTTPException(400, f"Sales order line is for {sol['sku']}, not {p['sku']}")
        qty = body.qty
        if qty is None and sol:
            v = conn.execute("SELECT qty_open FROM v_so_line WHERE id = ?", (sol["id"],)).fetchone()
            qty = v["qty_open"] if v else sol["qty"]
        if not qty or qty <= 0:
            raise HTTPException(400, "The quantity to make has to be above zero")
        units.check_qty(conn, p["sku"], qty, "Quantity to make")
        loc = _plant(conn, body.loc_id or (sol["loc"] if sol else None))
        auth.check_loc(request, loc["id"])
        due = body.due or ((sol["dneed"] or sol["dexp"]) if sol else None)
        for v in (due, body.start):
            if v:
                mfg._check_dates(v, None)
        day = body.start or due or _today()
        b, r = _revisions(conn, p["sku"], day, body.bom, body.rtg)
        # The project: typed, or the one of the sales order line it is made for.
        prj_id = projects.check_for_order(conn, body.prj) if body.prj else (sol["prj"] if sol else None)
        num = numbering.next_number(conn, "MO")
        mid = conn.execute(
            "INSERT INTO orh (num, type, stat, trd, own, loc, src, note, cre, msku, mqty, mbom, mrtg, morl) "
            "VALUES (?, 'MO', 'DRAFT', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (num, sol["customer"] if sol else loc["trd"], loc["trd"], loc["id"], so, (body.note or "").strip() or None,
             auth.me_id(request), p["sku"], qty, b["id"], r["id"] if r else None, sol["id"] if sol else None)).lastrowid
        _build(conn, mid, p["sku"], qty, loc["id"], b["id"], r["id"] if r else None, due if due else None,
               body.start if not due else None)
        if prj_id:
            conn.execute("UPDATE orh SET prj = ? WHERE id = ?", (prj_id, mid))
        if body.subs:
            _make_subs(conn, mid, auth.me_id(request))
        conn.commit()
        return mo_full(conn, mid)
    finally:
        conn.close()


# ═════════════════════════════ Sub-MOs (multi-level) ═════════════════════════════

def _make_subs(conn, parent_id, who, path=None):
    """Plan a sub-MO for each made (non-phantom) component of the order that has none yet, linked to it
    (mpar): same plant, same project, due on the parent's start; then the same for the sub-MOs, level by
    level. A made component's cost is counted on its sub-MO; the parent counts the rest. Returns the numbers."""
    h = _mo(conn, parent_id)
    if h["sws"]:
        return []                                            # a parts swap takes a finished one: nothing to make first
    path = (path or set()) | {h["msku"]}
    made = []
    for c in conn.execute("SELECT l.sku, SUM(l.qty) AS qty FROM orl l WHERE l.orh = ? GROUP BY l.sku ORDER BY MIN(l.line)",
                          (parent_id,)).fetchall():
        p = conn.execute("SELECT * FROM par WHERE sku = ?", (c["sku"],)).fetchone()
        if not p or not mfg._is_made(p) or c["sku"] in path:
            continue
        if conn.execute("SELECT 1 FROM orh WHERE type = 'MO' AND mpar = ? AND msku = ? AND stat <> 'CANCELLED'",
                        (parent_id, c["sku"])).fetchone():
            continue                                         # already has its sub-MO
        due = h["mstart"] or h["mdue"] or _today()
        b, r = _revisions(conn, c["sku"], due, None, None)
        num = numbering.next_number(conn, "MO")
        sid = conn.execute(
            "INSERT INTO orh (num, type, stat, trd, own, loc, note, cre, msku, mqty, mbom, mrtg, prj, mpar) "
            "VALUES (?, 'MO', 'DRAFT', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (num, h["trd"], h["own"], h["loc"], f"Sub-assembly for {h['num']}", who, c["sku"], c["qty"], b["id"],
             r["id"] if r else None, h["prj"], parent_id)).lastrowid
        _build(conn, sid, c["sku"], c["qty"], h["loc"], b["id"], r["id"] if r else None, due, None)
        made.append(num)
        made += _make_subs(conn, sid, who, path)
    return made


@router.post("/api/mo/{mo_id}/sub-orders", status_code=201)
def create_sub_orders(mo_id: int, request: Request):
    """Plan the missing sub-MOs of an order (and theirs), linked to it."""
    conn = begin_write(get_conn())
    try:
        h = _mo(conn, mo_id)
        auth.check_loc(request, h["loc"])
        if h["stat"] not in ("DRAFT",) + OPEN:
            raise HTTPException(400, f"{h['num']} is {h['stat'].lower()} — no sub-MO for it")
        made = _make_subs(conn, mo_id, auth.me_id(request))
        if not made:
            raise HTTPException(400, "No made component without its sub-MO — nothing to plan")
        conn.commit()
        return mo_full(conn, mo_id) | {"made": made}
    finally:
        conn.close()


def _subs_tree(conn, mo_id, level=1):
    out = []
    for r in conn.execute("SELECT o.id, o.num, o.stat, o.msku, o.mqty, o.mstart, o.mdue, p.name AS part_name, "
                          "(SELECT COALESCE(SUM(ml.qty), 0) FROM mvl ml JOIN mvh mh ON mh.id = ml.mvh AND mh.type = 'MR' "
                          " WHERE mh.mor = o.id AND ml.sku = o.msku AND ml.fcan = 0) AS received "
                          "FROM orh o JOIN par p ON p.sku = o.msku WHERE o.type = 'MO' AND o.mpar = ? ORDER BY o.id",
                          (mo_id,)).fetchall():
        out.append(dict(r) | {"level": level})
        out += _subs_tree(conn, r["id"], level + 1)
    return out


class ReoLineIn(BaseModel):
    sku: str
    loc_id: int
    qty: float
    due: Optional[Day] = None


class ReoIn(BaseModel):
    lines: List[ReoLineIn]


@router.post("/api/mo/from-reorder", status_code=201)
def mo_from_reorder(body: ReoIn, request: Request):
    """Planned orders for the make lines of Stock reordering, one per line. A line that cannot be planned
    (no bill of materials released...) is reported, the others are made."""
    made, errors = [], []
    for l in body.lines:
        try:
            m = create_mo(MoIn(sku=l.sku, qty=l.qty, loc_id=l.loc_id, due=l.due or None,
                               note="From stock reordering"), request)
            made.append({"id": m["id"], "num": m["num"], "sku": m["msku"], "qty": m["mqty"], "mdue": m["mdue"]})
        except HTTPException as e:
            errors.append(f"{l.sku}: {e.detail}")
    if not made and errors:
        raise HTTPException(400, " · ".join(errors))
    return {"created": made, "errors": errors}


@router.patch("/api/mo/{mo_id}")
def update_mo(mo_id: int, body: MoIn, request: Request):
    """A planned order: quantity, dates, revisions — components, operations and dates are worked out again."""
    conn = begin_write(get_conn())
    try:
        h = _mo(conn, mo_id)
        auth.check_loc(request, h["loc"])
        if body.prj is not None:
            # The project can change at any time; its subcontract PO lines follow it.
            pid = projects.check_for_order(conn, body.prj) if body.prj.strip() else None
            with audit.track(conn, "orh", "id = ?", (mo_id,)):
                conn.execute("UPDATE orh SET prj = ? WHERE id = ?", (pid, mo_id))
                conn.execute("UPDATE orl SET prj = ? WHERE mop IN (SELECT id FROM mop WHERE orh = ?)", (pid, mo_id))
                for sub in _subs_tree(conn, mo_id):          # its sub-MOs follow it (still open ones)
                    if sub["stat"] not in ("CLOSED", "CANCELLED"):
                        conn.execute("UPDATE orh SET prj = ? WHERE id = ?", (pid, sub["id"]))
                        conn.execute("UPDATE orl SET prj = ? WHERE mop IN (SELECT id FROM mop WHERE orh = ?)", (pid, sub["id"]))
                conn.commit()
            if set(getattr(body, "model_fields_set", None) or body.__fields_set__) <= {"prj"}:
                return mo_full(conn, mo_id)
            h = _mo(conn, mo_id)
        if h["stat"] != "DRAFT":
            if h["stat"] not in OPEN or any(v is not None for v in (body.qty, body.bom, body.rtg)):
                raise HTTPException(400, f"{h['num']} is {'released' if h['stat'] in OPEN else h['stat'].lower()} — "
                                         "only its dates and note can change" if h["stat"] in OPEN else
                                         f"{h['num']} is {h['stat'].lower()}")
            with audit.track(conn, "orh", "id = ?", (mo_id,)):
                if body.note is not None:
                    conn.execute("UPDATE orh SET note = ? WHERE id = ?", (body.note.strip() or None, mo_id))
                if body.due or body.start:
                    for v in (body.due, body.start):
                        if v:
                            mfg._check_dates(v, None)
                    _reschedule(conn, h, body.due, None if body.due else body.start)
                conn.commit()
            return mo_full(conn, mo_id)
        qty = body.qty if body.qty is not None else h["mqty"]
        if qty <= 0:
            raise HTTPException(400, "The quantity to make has to be above zero")
        units.check_qty(conn, h["msku"], qty, "Quantity to make")
        due = body.due if body.due is not None else (None if body.start else h["mdue"])
        start = body.start if body.start is not None and not body.due else None
        for v in (due, start):
            if v:
                mfg._check_dates(v, None)
        day = start or due or _today()
        b, r = _revisions(conn, h["msku"], day, body.bom or h["mbom"], body.rtg or h["mrtg"])
        with audit.track(conn, "orh", "id = ?", (mo_id,)):
            conn.execute("UPDATE orh SET mqty = ?, mbom = ?, mrtg = ?, note = COALESCE(?, note) WHERE id = ?",
                         (qty, b["id"], r["id"] if r else None, body.note, mo_id))
            _build(conn, mo_id, h["msku"], qty, h["loc"], b["id"], r["id"] if r else None, due, start)
            conn.commit()
        return mo_full(conn, mo_id)
    finally:
        conn.close()


def _reschedule(conn, h, due, start):
    """New dates for a released order: its operations are scheduled again (components and cost stay)."""
    ops = [dict(o) for o in conn.execute("SELECT * FROM mop WHERE orh = ? ORDER BY opr", (h["id"],))]
    mstart, mdue = schedule(conn, ops, h["mqty"], due, start)
    for o in ops:
        conn.execute("UPDATE mop SET dstart = ?, dend = ? WHERE id = ?", (o.get("dstart"), o.get("dend"), o["id"]))
    conn.execute("UPDATE orh SET mstart = ?, mdue = ? WHERE id = ?", (mstart, mdue, h["id"]))


def _moved(conn, mo_id):
    return conn.execute("SELECT 1 FROM mvh WHERE mor = ? UNION SELECT 1 FROM mcf WHERE orh = ? AND fcan = 0",
                        (mo_id, mo_id)).fetchone() is not None


class MoActIn(BaseModel):
    action: str                        # release / plan / cancel / close


@router.post("/api/mo/{mo_id}/action")
def mo_action(mo_id: int, body: MoActIn, request: Request):
    conn = begin_write(get_conn())
    try:
        h = _mo(conn, mo_id)
        auth.check_loc(request, h["loc"])
        act = (body.action or "").lower()
        if h["sws"] and act in ("plan", "close"):
            raise HTTPException(400, f"{h['num']} is a parts swap: report it done, or cancel it")
        if act in ("cancel", "close") and not auth.can(request, "MFG", 3):
            raise HTTPException(403, "Cancelling or closing a manufacturing order needs Manufacturing level 3")
        open_pk = conn.execute("SELECT num FROM orh WHERE type = 'PK' AND src = ? AND stat IN ('OPEN','POSTING')",
                               (mo_id,)).fetchone()
        sets, vals = None, []
        if act == "release":
            if h["stat"] != "DRAFT":
                raise HTTPException(400, f"{h['num']} is not planned")
            if not conn.execute("SELECT 1 FROM orl WHERE orh = ?", (mo_id,)).fetchone():
                raise HTTPException(400, "No component to make it from")
            import departments
            departments.check_order(conn, mo_id, "Releasing the order")
            sets = "stat = 'CONFIRMED', dsent = ?"; vals = [audit.now()]
        elif act == "plan":
            if h["stat"] != "CONFIRMED" or _moved(conn, mo_id) or open_pk:
                raise HTTPException(400, f"{h['num']} has moved already (components, reports or a picking list) — "
                                         "it can no longer go back to planned")
            sets = "stat = 'DRAFT', dsent = NULL"
        elif act == "cancel":
            if h["sws"] and h["stat"] in OPEN and not open_pk:
                import swaps
                swaps.undo_issue(conn, h)
            elif h["stat"] not in ("DRAFT", "CONFIRMED") or _moved(conn, mo_id) or open_pk:
                raise HTTPException(400, f"{h['num']} has moved already — close it instead")
            sets = "stat = 'CANCELLED'"
            # its sub-MOs still planned (draft) go with it; released ones are left to cancel by hand
            for sub in _subs_tree(conn, mo_id):
                if sub["stat"] == "DRAFT":
                    conn.execute("UPDATE orh SET stat = 'CANCELLED' WHERE id = ?", (sub["id"],))
        elif act == "close":
            if h["stat"] not in OPEN:
                raise HTTPException(400, f"{h['num']} is not in progress")
            if open_pk:
                raise HTTPException(400, f"Picking list {open_pk['num']} is still open — validate or cancel it first")
            full = mo_full(conn, mo_id)
            var = round(full["cost"]["actual"]["total"] - full["cost"]["received_value"], 4)
            onstk = _revalue(conn, h["msku"], h["own"], h["loc"], var) if abs(var) > 1e-6 else 0.0
            sets = "stat = 'CLOSED', mvar = ?, mclo = ?, mvst = ?"; vals = [var, audit.now(), onstk]
        else:
            raise HTTPException(400, "Action is release, plan, cancel or close")
        with audit.track(conn, "orh", "id = ?", (mo_id,)):
            conn.execute(f"UPDATE orh SET {sets} WHERE id = ?", (*vals, mo_id))
            conn.commit()
        return mo_full(conn, mo_id)
    finally:
        conn.close()


def _revalue(conn, sku, own, loc, amount):
    """Put a cost difference onto the average cost of what is in stock (nothing in stock: it stays a variance).
    Returns the amount that went on the stock (the rest is a manufacturing variance for the accounts)."""
    q, avg = stock_moves.avg_cost(conn, sku, own, loc)
    if q > 0 and avg is not None:
        new = round(max(avg + amount / q, 0), 6)
        conn.execute("UPDATE stk SET val = ? WHERE sku = ? AND own = ? AND loc = ?", (new, sku, own, loc))
        return round((new - avg) * q, 2)
    return 0.0


# ═════════════════════════════ Components out ═════════════════════════════

def _issue(conn, h, lines, ddoc, note, who, loc=None):
    """Post one material issue (MI) for (orl, qty, bin) lines; returns (id, num).
    loc: issue from there instead of the plant (5.3: our stock at the subcontractor)."""
    num = numbering.next_number(conn, "MI")
    loc = loc or h["loc"]
    mid = conn.execute("INSERT INTO mvh (num, type, trd, loc, ddoc, note, cre, mor) VALUES (?, 'MI', ?, ?, ?, ?, ?, ?)",
                       (num, h["own"], loc, ddoc, note, who, h["id"])).lastrowid
    n = 0
    for item in lines:
        orl, qty, bin_ = item[:3]
        nums = item[3] if len(item) > 3 else None
        l = conn.execute("SELECT sku FROM orl WHERE id = ? AND orh = ?", (orl, h["id"])).fetchone()
        if not l:
            raise HTTPException(400, "A line is not a component of this order")
        if h["swn"] and l["sku"] == h["sws"]:                   # a parts swap is planned on one numbered piece
            if nums and nums.strip() != h["swn"]:
                raise HTTPException(400, f"{h['num']} is for {l['sku']} {h['swn']}, not {nums.strip()}")
            nums = h["swn"]
        unit, taken = stock_moves.remove_spread(conn, l["sku"], h["own"], loc, qty, bin_, ddoc,
                                                f"{h['num']} / {l['sku']}")
        for b, q in taken:
            n += 1
            ml = conn.execute("INSERT INTO mvl (mvh, line, orl, sku, qty, val, bin) VALUES (?, ?, ?, ?, ?, ?, ?)",
                              (mid, n, orl, l["sku"], q, unit, b)).lastrowid
            tracking.record(conn, ml, nums if len(taken) == 1 else None)
    return mid, num


class IssueLineIn(BaseModel):
    orl: int
    qty: float
    bin: Optional[str] = None
    nums: Optional[str] = None         # serial / lot numbers taken (tracked part)


class IssueIn(BaseModel):
    lines: List[IssueLineIn] = []      # empty = everything still to issue (not backflushed)
    ddoc: Optional[Day] = None
    note: Optional[str] = None


@router.post("/api/mo/{mo_id}/issue")
def issue(mo_id: int, body: IssueIn, request: Request):
    """Issue components straight from the order (a warehouse without picking, or a top-up)."""
    conn = begin_write(get_conn())
    try:
        h = _mo(conn, mo_id)
        auth.check_loc(request, h["loc"])
        if h["stat"] not in OPEN:
            raise HTTPException(400, f"{h['num']} is not released")
        if conn.execute("SELECT fpick FROM loc WHERE id = ?", (h["loc"],)).fetchone()["fpick"]:
            raise HTTPException(400, "This plant uses picking — make a picking list: the components are issued "
                                     "when the storeman validates it")
        if body.lines:
            todo = [(l.orl, round(l.qty, units.QDEC), l.bin, l.nums) for l in body.lines if l.qty > 0]
        else:
            todo = [(c["id"], c["to_issue"], None) for c in mo_full(conn, mo_id)["components"]
                    if not c["fbfl"] and c["to_issue"] > 0]
        if not todo:
            raise HTTPException(400, "Nothing left to issue")
        for orl, q, *_ in todo:
            sku = conn.execute("SELECT sku FROM orl WHERE id = ?", (orl,)).fetchone()
            if sku:
                units.check_qty(conn, sku["sku"], q, "Quantity")
        mid, num = _issue(conn, h, todo, body.ddoc or _today(), (body.note or "").strip() or f"Issue to {h['num']}",
                          auth.me_id(request))
        conn.execute("UPDATE orh SET stat = 'PARTIAL' WHERE id = ? AND stat = 'CONFIRMED'", (mo_id,))
        conn.commit()
        return mo_full(conn, mo_id) | {"posted": num}
    finally:
        conn.close()


class SubIn(BaseModel):
    opr: int


@router.post("/api/mo/{mo_id}/subcontract", status_code=201)
def subcontract(mo_id: int, body: SubIn, request: Request):
    """A draft PO to the subcontractor for a subcontracted operation: one fee line (Subcontracting) for the
    quantity at the routing's price, expected at the operation's planned end. Reporting the operation when the
    parts come back counts its cost on the order (price x quantity)."""
    import purchasing
    conn = begin_write(get_conn())
    try:
        h = _mo(conn, mo_id)
        auth.check_loc(request, h["loc"])
        if h["stat"] not in OPEN:
            raise HTTPException(400, f"{h['num']} is not released")
        op = conn.execute("SELECT o.*, t.code AS sub_code FROM mop o LEFT JOIN trd t ON t.id = o.sub "
                          "WHERE o.orh = ? AND o.opr = ?", (mo_id, body.opr)).fetchone()
        if not op or not op["sub"]:
            raise HTTPException(400, f"Operation {body.opr} is not subcontracted")
        if conn.execute("SELECT 1 FROM orl x JOIN orh p ON p.id = x.orh WHERE x.mop = ? AND p.stat <> 'CANCELLED'",
                        (op["id"],)).fetchone():
            raise HTTPException(400, f"Operation {body.opr} already has a subcontract PO")
        loc = conn.execute("SELECT cur FROM loc WHERE id = ?", (h["loc"],)).fetchone()
        cur = purchasing._po_currency(conn, op["sub"], None, loc["cur"])
        rate = currency.rate_between(conn, currency.base_code(conn), cur) or 1.0
        num = numbering.next_number(conn, "PO")
        pid = conn.execute("INSERT INTO orh (num, type, stat, trd, own, cur, dcrea, cre, note) VALUES (?, 'PO', 'DRAFT', ?, ?, ?, ?, ?, ?)",
                           (num, op["sub"], h["own"], cur, _today(), auth.me_id(request),
                            f"Subcontracting for {h['num']}")).lastrowid
        conn.execute("INSERT INTO orl (orh, line, ltyp, loc, qty, price, fee, txt, dexp, dneed, mop, prj) "
                     "VALUES (?, 1, 'F', ?, ?, ?, 'SUB', ?, ?, ?, ?, ?)",
                     (pid, h["loc"], h["mqty"], round((op["sprice"] or 0) * rate, 4),
                      f"{h['num']} op {op['opr']} {op['name']} — {h['mqty']:g} x {h['msku']}", op["dend"], op["dend"], op["id"],
                      h["prj"]))
        conn.commit()
        return mo_full(conn, mo_id) | {"po": {"id": pid, "num": num}}
    finally:
        conn.close()


def op_sub_code(conn, op):
    r = conn.execute("SELECT code FROM trd WHERE id = ?", (op["sub"],)).fetchone()
    return r["code"] if r else "the subcontractor"


class SendLineIn(BaseModel):
    orl: int
    qty: float
    bin: Optional[str] = None
    nums: Optional[str] = None


class SendIn(BaseModel):
    opr: int
    lines: List[SendLineIn] = []       # empty = the components of that operation still to issue
    back: bool = False                 # True: what is left at the subcontractor comes back to the plant
    ddoc: Optional[Day] = None
    note: Optional[str] = None


@router.post("/api/mo/{mo_id}/subcontract/send", status_code=201)
def send_components(mo_id: int, body: SendIn, request: Request):
    """5.3 — send components to the subcontractor of an operation (or bring back what is left): a transfer
    to / from our consignment location at their place, linked to the order. They stay ours until the
    operation is reported; then the quantity used is issued from there."""
    conn = begin_write(get_conn())
    try:
        h = _mo(conn, mo_id)
        auth.check_loc(request, h["loc"])
        if h["stat"] not in OPEN:
            raise HTTPException(400, f"{h['num']} is not released")
        op = conn.execute("SELECT * FROM mop WHERE orh = ? AND opr = ?", (mo_id, body.opr)).fetchone()
        if not op or not op["sub"]:
            raise HTTPException(400, f"Operation {body.opr} is not subcontracted")
        sl = sub_location(conn, op["sub"], h["loc"])
        full = mo_full(conn, mo_id)
        by = {c["id"]: c for c in full["components"]}
        if body.lines:
            todo = [(l.orl, round(l.qty, units.QDEC), (l.bin or "").strip() or None, l.nums) for l in body.lines if l.qty > 0]
        elif body.back:
            todo = [(c["id"], c["at_sub"], None, None) for c in full["components"] if c["at_sub"] > 0]
        else:
            todo = [(c["id"], c["to_issue"], None, None) for c in full["components"]
                    if c["opr"] == body.opr and c["to_issue"] > 0]
        if not todo:
            raise HTTPException(400, ("Nothing at the subcontractor to bring back" if body.back else
                                      f"No component of operation {body.opr} left to send — pick the lines and quantities"))
        src, dst = (sl, conn.execute("SELECT * FROM loc WHERE id = ?", (h["loc"],)).fetchone()) if body.back else \
            (conn.execute("SELECT * FROM loc WHERE id = ?", (h["loc"],)).fetchone(), sl)
        rate = 1.0
        if src["cur"] and dst["cur"] and src["cur"] != dst["cur"]:
            rate = currency.rate_between(conn, src["cur"], dst["cur"]) or 1.0
        ddoc = body.ddoc or _today()
        num = numbering.next_number(conn, "TR")
        mid = conn.execute("INSERT INTO mvh (num, type, trd, loc, dest, ddoc, note, rate, cre, mor) "
                           "VALUES (?, 'TR', ?, ?, ?, ?, ?, ?, ?, ?)",
                           (num, h["own"], src["id"], dst["id"], ddoc,
                            (body.note or "").strip() or (f"Back from {op_sub_code(conn, op)} for {h['num']}" if body.back
                                                          else f"Sent to {op_sub_code(conn, op)} for {h['num']} op {op['opr']}"),
                            rate if rate != 1.0 else None, auth.me_id(request), mo_id)).lastrowid
        n = 0
        for orl, qty, bin_, nums in todo:
            c = by.get(orl)
            if not c:
                raise HTTPException(400, "A line is not a component of this order")
            if body.back and qty > c["at_sub"] + 1e-9:
                raise HTTPException(400, f"{c['sku']}: only {c['at_sub']:g} at the subcontractor")
            units.check_qty(conn, c["sku"], qty, c["sku"])
            unit, taken = stock_moves.remove_spread(conn, c["sku"], h["own"], src["id"], qty, bin_, ddoc,
                                                    f"{h['num']} / {c['sku']}")
            for b, q in taken:
                stock_moves.add_stock(conn, c["sku"], h["own"], dst["id"], q, unit * rate, None, ddoc)
                n += 1
                ml = conn.execute("INSERT INTO mvl (mvh, line, orl, sku, qty, val, bin) VALUES (?, ?, ?, ?, ?, ?, ?)",
                                  (mid, n, orl, c["sku"], q, round(unit, 6), b)).lastrowid
                tracking.record(conn, ml, nums if len(taken) == 1 else None)
        conn.commit()
        return mo_full(conn, mo_id) | {"posted": num}
    finally:
        conn.close()


class PickIn(BaseModel):
    opr: Optional[int] = None          # only the components of this operation


@router.post("/api/mo/{mo_id}/picking", status_code=201)
def make_picking(mo_id: int, body: PickIn, request: Request):
    """A picking list for the storeman: the components still to issue (not backflushed), from the bins
    with free stock, in walking order. Validating it (Picking screen) issues what was picked."""
    import picking
    conn = begin_write(get_conn())
    try:
        h = _mo(conn, mo_id)
        auth.check_loc(request, h["loc"])
        if h["stat"] not in OPEN:
            raise HTTPException(400, f"{h['num']} is not released")
        todo, missing = [], []
        for c in mo_full(conn, mo_id)["components"]:
            if c["fbfl"] or c["to_issue"] <= 0 or (body.opr and c["opr"] != body.opr):
                continue
            left = c["to_issue"]
            for bin_, free in picking._free_bins(conn, c["sku"], h["own"], h["loc"]):
                if left <= 1e-9:
                    break
                take = round(min(left, free), units.QDEC)
                todo.append((c["id"], c["sku"], bin_, take))
                left = round(left - take, units.QDEC)
            if left > 1e-9:
                missing.append(f"{c['sku']} ({left:g} short)")
        if not todo:
            raise HTTPException(400, "Nothing to pick" + (f" — not in stock: {', '.join(missing)}" if missing else ""))
        num = numbering.next_number(conn, "PK")
        pid = conn.execute("INSERT INTO orh (num, type, stat, trd, own, src, loc, cre, note) VALUES (?, 'PK', 'OPEN', ?, ?, ?, ?, ?, ?)",
                           (num, h["trd"], h["own"], mo_id, h["loc"], auth.me_id(request),
                            f"Components for {h['num']}" + (f" op {body.opr}" if body.opr else ""))).lastrowid
        todo.sort(key=lambda t: (t[2] is None, t[2] or "", t[1]))
        for n, (orl, sku, bin_, q) in enumerate(todo, start=1):
            conn.execute("INSERT INTO orl (orh, line, ltyp, sku, loc, qty, src, bin) VALUES (?, ?, 'P', ?, ?, ?, ?, ?)",
                         (pid, n, sku, h["loc"], q, orl, bin_))
        conn.commit()
        return mo_full(conn, mo_id) | {"picking": {"id": pid, "num": num}, "missing": missing}
    finally:
        conn.close()


def issue_from_picking(pk, picked, ddoc, note, request):
    """Called by the Picking screen's "done" for a list made from an MO: issue what was picked."""
    conn = get_conn()
    try:
        h = _mo(conn, pk["orh"])
        if h["stat"] not in OPEN:
            raise HTTPException(400, f"{h['num']} is not released any more")
        mid, num = _issue(conn, h, [(l["orl"], q, l["bin"], l.get("nums")) for l, q in picked if q], ddoc or _today(),
                          (note or "").strip() or f"Picking {pk['num']} for {h['num']}", auth.me_id(request))
        conn.execute("UPDATE orh SET stat = 'PARTIAL' WHERE id = ? AND stat = 'CONFIRMED'", (h["id"],))
        conn.commit()
        return {"id": mid, "num": num}
    finally:
        conn.close()


# ═════════════════════════════ Reports from the shop ═════════════════════════════

class RepLabIn(BaseModel):
    lab: str
    hours: float


class ReportIn(BaseModel):
    opr: Optional[int] = None          # the operation (empty for an order without routing)
    qgood: float = 0
    qscrap: float = 0
    mh: Optional[float] = None         # machine hours (empty = the planned ones for this quantity)
    labour: Optional[List[RepLabIn]] = None   # empty = the planned labour for this quantity
    ddoc: Optional[Day] = None
    note: Optional[str] = None
    nums: Optional[str] = None         # serial / lot numbers of the good parts received (tracked part)


@router.post("/api/mo/{mo_id}/report")
def report(mo_id: int, body: ReportIn, request: Request):
    """What was done on an operation. On the last one (or with no routing) the good quantity is
    received into stock and the backflushed components of the quantity are consumed."""
    conn = begin_write(get_conn())
    try:
        h = _mo(conn, mo_id)
        auth.check_loc(request, h["loc"])
        if h["stat"] not in OPEN:
            raise HTTPException(400, f"{h['num']} is not released")
        if h["sws"]:
            raise HTTPException(400, f"{h['num']} is a parts swap: report it done")
        if body.qgood < 0 or body.qscrap < 0 or (body.qgood == 0 and body.qscrap == 0 and not body.mh and not body.labour):
            raise HTTPException(400, "Report a good or scrap quantity, or hours")
        ops = conn.execute("SELECT * FROM mop WHERE orh = ? ORDER BY opr", (mo_id,)).fetchall()
        op = None
        if ops:
            op = next((o for o in ops if o["opr"] == body.opr), None)
            if not op:
                raise HTTPException(400, f"Pick the operation ({', '.join(str(o['opr']) for o in ops)})")
        last = not ops or op["opr"] == ops[-1]["opr"]
        if body.qgood:
            units.check_qty(conn, h["msku"], body.qgood, "Good quantity")
        ddoc = body.ddoc or _today()
        q = body.qgood + body.qscrap
        mh = body.mh if body.mh is not None else ((op["setup"] if q and not _reported(conn, op["id"]) else 0)
                                                 + op["run"] * q if op else 0)
        rate = conn.execute("SELECT rate FROM ccn WHERE id = ?", (op["ccn"],)).fetchone()["rate"] if op else 0
        sub = bool(op and op["sub"])
        if sub:
            mh, rate = 0.0, 0.0
        if sub:
            labs = []
        elif body.labour is not None:
            labs = []
            for l in body.labour:
                b = conn.execute("SELECT id, rate FROM lab WHERE code = ?", ((l.lab or "").strip().upper(),)).fetchone()
                if not b:
                    raise HTTPException(400, f"Unknown labour type {l.lab}")
                if l.hours < 0:
                    raise HTTPException(400, "Hours cannot be negative")
                labs.append((b["id"], l.hours, l.hours * b["rate"]))
        else:
            first = op and not _reported(conn, op["id"])
            labs = [(m["lab"], (m["setup"] * (1 if first else 0) + m["run"] * q) * m["npeop"],
                     (m["setup"] * (1 if first else 0) + m["run"] * q) * m["npeop"] * m["rate"])
                    for m in conn.execute("SELECT m.*, b.rate FROM mol m JOIN lab b ON b.id = m.lab WHERE m.mop = ?",
                                          (op["id"],)).fetchall()] if op else []
        fid = conn.execute("INSERT INTO mcf (orh, mop, ddoc, qgood, qscrap, mh, mcost, usr, dcre, note) "
                           "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                           (mo_id, op["id"] if op else None, ddoc, body.qgood, body.qscrap, round(mh, 4),
                            round((op["sprice"] or 0) * q if sub else mh * rate, 4), auth.me_id(request), audit.now(),
                            (body.note or "").strip() or None)).lastrowid
        for lab, hours, cost in labs:
            conn.execute("INSERT INTO mcl (mcf, lab, hours, cost) VALUES (?, ?, ?, ?)", (fid, lab, round(hours, 4), round(cost, 4)))
        posted = []
        # 5.3: a subcontracted operation uses up the components sent to the subcontractor, for its quantity
        if q and sub:
            sl = sub_location(conn, op["sub"], h["loc"], create=False)
            use = []
            if sl:
                for c in conn.execute("SELECT * FROM orl WHERE orh = ?", (mo_id,)).fetchall():
                    sent, back, used = _at_sub(conn, c["id"])
                    there = round(sent - back - used, units.QDEC)
                    if there <= 1e-9:
                        continue
                    need = round(min(c["qty"] / h["mqty"] * q, there), units.QDEC)
                    if need > 0:
                        use.append((c["id"], need, None))
            if use:
                mid, num = _issue(conn, h, use, ddoc, f"Used by {op_sub_code(conn, op)} on {h['num']} op {op['opr']}",
                                  auth.me_id(request), loc=sl["id"])
                conn.execute("UPDATE mcf SET msub = ? WHERE id = ?", (mid, fid))
                posted.append(num)
        used_there = {u[0] for u in (use if q and sub else [])}
        # backflush: the components of this operation (or of no operation, on the last one) for the quantity
        if q:
            bf = []
            for c in conn.execute("SELECT * FROM orl WHERE orh = ? AND fbfl = 1", (mo_id,)).fetchall():
                if c["id"] in used_there:
                    continue                                   # 5.3: already taken from the subcontractor's
                if (op and c["opr"] == op["opr"]) or (last and (c["opr"] is None or not any(o["opr"] == c["opr"] for o in ops))):
                    need = round(c["qty"] / h["mqty"] * q, units.QDEC)
                    if need > 0:
                        bf.append((c["id"], need, None))
            if bf:
                mid, num = _issue(conn, h, bf, ddoc, f"Backflush {h['num']}" + (f" op {op['opr']}" if op else ""),
                                  auth.me_id(request))
                conn.execute("UPDATE mcf SET mbf = ? WHERE id = ?", (mid, fid))
                posted.append(num)
        if last and body.qgood:
            unit = ((h["pmat"] or 0) + (h["pmach"] or 0) + (h["plab"] or 0)) / h["mqty"] if h["mqty"] else 0
            num = numbering.next_number(conn, "MR")
            rid = conn.execute("INSERT INTO mvh (num, type, trd, loc, ddoc, note, cre, mor) VALUES (?, 'MR', ?, ?, ?, ?, ?, ?)",
                               (num, h["own"], h["loc"], ddoc, f"Made on {h['num']}", auth.me_id(request), mo_id)).lastrowid
            stock_moves.add_stock(conn, h["msku"], h["own"], h["loc"], body.qgood, unit, None, ddoc)
            ml = conn.execute("INSERT INTO mvl (mvh, line, sku, qty, val) VALUES (?, 1, ?, ?, ?)",
                              (rid, h["msku"], body.qgood, round(unit, 6))).lastrowid
            tracking.record(conn, ml, body.nums)
            conn.execute("UPDATE mcf SET mvh = ? WHERE id = ?", (rid, fid))
            posted.append(num)
        conn.execute("UPDATE orh SET stat = 'PARTIAL' WHERE id = ? AND stat = 'CONFIRMED'", (mo_id,))
        conn.commit()
        return mo_full(conn, mo_id) | {"posted": posted}
    finally:
        conn.close()


def _reported(conn, mop_id):
    return conn.execute("SELECT 1 FROM mcf WHERE mop = ? AND fcan = 0", (mop_id,)).fetchone() is not None


@router.post("/api/mo/{mo_id}/report/{mcf_id}/cancel")
def cancel_report(mo_id: int, mcf_id: int, request: Request):
    """Undo a report: its hours, its receipt (if the parts are still in stock) and its backflush."""
    conn = begin_write(get_conn())
    try:
        h = _mo(conn, mo_id)
        auth.check_loc(request, h["loc"])
        if h["stat"] not in OPEN:
            raise HTTPException(400, f"{h['num']} is {h['stat'].lower()}")
        f = conn.execute("SELECT * FROM mcf WHERE id = ? AND orh = ? AND fcan = 0", (mcf_id, mo_id)).fetchone()
        if not f:
            raise HTTPException(404, "Report not found")
        ddoc = _today()
        if f["mvh"]:
            for l in conn.execute("SELECT * FROM mvl WHERE mvh = ? AND fcan = 0", (f["mvh"],)).fetchall():
                stock_moves.remove_valued(conn, l["sku"], h["own"], h["loc"], l["qty"], l["val"] or 0, l["bin"], ddoc,
                                          f"Cancel the receipt of {h['num']}")
                conn.execute("UPDATE mvl SET fcan = 1 WHERE id = ?", (l["id"],))
        # the backflush posted by the same report goes back into stock, at the cost it left at
        for mv in (f["mbf"], f["msub"]):            # 5.3: and what it used up at the subcontractor's
            if not mv:
                continue
            at = conn.execute("SELECT loc FROM mvh WHERE id = ?", (mv,)).fetchone()["loc"]
            for l in conn.execute("SELECT * FROM mvl WHERE mvh = ? AND fcan = 0", (mv,)).fetchall():
                stock_moves.add_stock(conn, l["sku"], h["own"], at, l["qty"], l["val"] or 0, l["bin"], ddoc)
                conn.execute("UPDATE mvl SET fcan = 1 WHERE id = ?", (l["id"],))
        conn.execute("UPDATE mcf SET fcan = 1 WHERE id = ?", (mcf_id,))
        conn.commit()
        return mo_full(conn, mo_id)
    finally:
        conn.close()
