"""Freyja — picking.

For a warehouse that uses picking (loc.fpick = 1), a confirmed sales order is
not delivered straight away:

  confirmed order   its lines are TO PICK (qty still to deliver, not on a list)
  picking list      PK26-0001 for one order at one warehouse: for each line the
                    bin(s) to take from, in walking order (bin code). The bins
                    are decided when the list is made and that stock is HELD
                    for it: another list never sends a picker to the same
                    pieces. The lines are now IN PICKING.
  picking done      the picker's quantities are entered (what was actually
                    taken). That posts the delivery (DC) from those bins, at
                    average cost, exactly like a delivery typed by hand, and
                    the delivery note can be printed. A short pick leaves the
                    rest on the order, to pick again.
  cancel            the lines go back to TO PICK, the stock is free again.

A warehouse without picking keeps delivering directly (Sales > Deliveries).

Storage: a picking list is an order of type PK (orh) — src = the sales order,
loc = the warehouse — and its lines are order lines (orl) with src = the sales
order line, bin and qpk (picked). Statuses OPEN / POSTING / DONE / CANCELLED.
The API keeps the names the screens use (orh = the sales order, orl = its line).
"""
from datetime import date
from typing import List, Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

import audit
import auth
import credit
import emergency
import numbering
import sales
import stock_moves
import tracking
import units
from core import REORDER_LOC_TYPES, get_conn, Day, begin_write

router = APIRouter()


def uses_picking(conn, loc_id) -> bool:
    r = conn.execute("SELECT fpick FROM loc WHERE id = ?", (loc_id,)).fetchone()
    return bool(r and r["fpick"])


def held(conn, sku, loc, bin_, exclude_pkh=None):
    """Qty of this part in this bin held by open picking lists."""
    r = conn.execute("SELECT COALESCE(SUM(l.qty), 0) FROM orl l JOIN orh h ON h.id = l.orh AND h.type = 'PK' "
                     "WHERE h.stat IN ('OPEN','POSTING') AND l.sku = ? AND h.loc = ? AND l.bin IS ? AND h.id IS NOT ?",
                     (sku, loc, bin_, exclude_pkh)).fetchone()
    return r[0] or 0


def in_picking(conn, orl_id):
    """Qty of a sales order line on open picking lists."""
    r = conn.execute("SELECT COALESCE(SUM(l.qty), 0) FROM orl l JOIN orh h ON h.id = l.orh AND h.type = 'PK' "
                     "WHERE h.stat IN ('OPEN','POSTING') AND l.src = ?", (orl_id,)).fetchone()
    return r[0] or 0


def _to_pick(conn, so_id, loc_id):
    """Lines of the order at this warehouse with what is left to pick."""
    rows = conn.execute("""SELECT v.id AS orl, v.line, v.sku, p.name, p.uni, v.qty, v.qty_open
                           FROM v_so_line v JOIN par p ON p.sku = v.sku
                           WHERE v.so = ? AND v.loc = ? AND v.qty_open > 0 AND COALESCE(p.ptyp, '') <> 'S'
                           ORDER BY v.line""",
                        (so_id, loc_id)).fetchall()
    out = []
    for r in rows:
        left = round(r["qty_open"] - in_picking(conn, r["orl"]), units.QDEC)
        if left > 1e-9:
            out.append(dict(r, to_pick=left))
    return out


def _free_for(conn, line, own, loc):
    """Usable stock a sales order line can take: free in the bins, less what
    arrived on emergency orders for other customers (5.2, emergency.py)."""
    free = sum(q for _, q in _free_bins(conn, line["sku"], own, loc))
    return max(0.0, round(free - emergency.held_for_others(conn, line["sku"], loc, [line["orl"]]), units.QDEC))


def _free_bins(conn, sku, own, loc):
    """[(bin, free qty)] of usable stock, in walking order (bin code, no bin last)."""
    rows = conn.execute("SELECT bin, SUM(qty) AS q FROM stk WHERE sku = ? AND own = ? AND loc = ? AND sts = 'OK' "
                        "AND qty > 0 GROUP BY bin ORDER BY bin IS NULL, bin", (sku, own, loc)).fetchall()
    out = []
    for r in rows:
        free = round(r["q"] - held(conn, sku, loc, r["bin"]), units.QDEC)
        if free > 1e-9:
            out.append((r["bin"], free))
    return out


# ═════════════════════════════ Reading ═════════════════════════════

def picking_full(conn, pkh_id):
    h = conn.execute("""SELECT h.id, h.num, h.src AS orh, h.loc, h.stat, h.cre, h.dcre, h.dprt, h.mvh, h.note,
                               o.num AS so_num, o.id AS so_id, o.type AS src_type, o.msku,
                               t.code AS customer, t.name AS customer_name,
                               l.full AS loc_full, l.name AS loc_name, u.code AS cre_code, m.num AS dl_num,
                               o.cref, (SELECT MIN(dexp) FROM orl WHERE orh = o.id) AS promised
                        FROM orh h JOIN orh o ON o.id = h.src LEFT JOIN trd t ON t.id = o.trd JOIN loc l ON l.id = h.loc
                        LEFT JOIN usr u ON u.id = h.cre LEFT JOIN mvh m ON m.id = h.mvh
                        WHERE h.id = ? AND h.type = 'PK'""",
                     (pkh_id,)).fetchone()
    if not h:
        raise HTTPException(404, "Picking list not found")
    lines = conn.execute("""SELECT k.id, k.orh AS pkh, k.line, k.src AS orl, k.sku, k.bin, k.qty, k.qpk,
                                   p.name, p.uni, ol.line AS so_line FROM orl k JOIN par p ON p.sku = k.sku
                            JOIN orl ol ON ol.id = k.src WHERE k.orh = ?
                            ORDER BY k.bin IS NULL, k.bin, k.sku""", (pkh_id,)).fetchall()
    out = []
    for l in lines:
        d = dict(l)
        d["trk"] = tracking.kind(conn, l["sku"])
        d["suggest"] = ", ".join((f"{n}:{q:g}" if d["trk"] == "L" else n) for n, q in
                                 tracking.suggest(conn, l["sku"], h["loc"], l["qty"]) if n) if d["trk"] else ""
        out.append(d)
    return dict(h, lines=out)


@router.get("/api/picking/locations")
def picking_locations(request: Request):
    """Own warehouses and plants, with whether they use picking."""
    conn = get_conn()
    try:
        rows = conn.execute(f"""SELECT l.id, l.full, l.name, l.fpick FROM loc l JOIN trd t ON t.id = l.trd
                               WHERE instr(t.role, 'O') > 0 AND l.type IN ({','.join('?' * len(REORDER_LOC_TYPES))})
                               ORDER BY l.full""", REORDER_LOC_TYPES).fetchall()
    finally:
        conn.close()
    mine = auth.allowed_locs(auth.user_of(request))
    return [dict(r, mine=mine is None or r["id"] in mine) for r in rows]


class PickLocsIn(BaseModel):
    ids: List[int]


@router.put("/api/picking/locations")
def set_picking_locations(body: PickLocsIn):
    conn = begin_write(get_conn())
    try:
        trk = audit.track(conn, "loc").start()
        conn.execute(f"UPDATE loc SET fpick = CASE WHEN id IN ({','.join('?' * len(body.ids)) or 'NULL'}) "
                     f"THEN 1 ELSE 0 END", body.ids)
        conn.commit()
        trk.done()
    finally:
        conn.close()
    return {"ok": True}


@router.get("/api/picking/to-pick")
def orders_to_pick(loc_id: int, request: Request):
    """Confirmed orders with something left to pick at this warehouse, oldest
    promised date first, with what is available right now."""
    conn = get_conn()
    try:
        auth.check_loc(request, loc_id)
        own = sales._own_of(conn, loc_id)
        orders = conn.execute("""SELECT DISTINCT o.id, o.num, o.cref, t.code AS customer, t.name AS customer_name,
                                        t.cst, (SELECT MIN(dexp) FROM orl WHERE orh = o.id AND loc = ?) AS promised
                                 FROM v_so_line v JOIN orh o ON o.id = v.so JOIN trd t ON t.id = o.trd
                                 WHERE v.loc = ? AND v.qty_open > 0 AND o.stat IN ('CONFIRMED','PARTIAL')
                                 ORDER BY promised IS NULL, promised, o.num""", (loc_id, loc_id)).fetchall()
        out = []
        for o in orders:
            lines = _to_pick(conn, o["id"], loc_id)
            if not lines:
                continue
            ready = emg = 0
            for l in lines:
                l["available"] = round(min(_free_for(conn, l, own["id"], loc_id), l["to_pick"]), units.QDEC)
                l["held"] = emergency.held_by_line(conn, l["sku"], loc_id).get(l["orl"], 0)
                ready += 1 if l["available"] >= l["to_pick"] - 1e-9 else 0
                emg += 1 if l["held"] > 1e-9 else 0
            out.append(dict(o, lines=lines, nlines=len(lines), ready=ready, emergency=emg,
                            blocked=o["cst"] == "R"))
        # 5.2: an order whose emergency goods have arrived comes first — a customer is waiting for them
        out.sort(key=lambda o: 0 if o["emergency"] else 1)
        return out
    finally:
        conn.close()


@router.get("/api/picking")
def list_pickings(request: Request, loc_id: Optional[int] = None, stat: str = "OPEN", limit: int = 100,
                  src: Optional[str] = None):
    conn = get_conn()
    try:
        sql = """SELECT h.id, h.num, h.stat, h.dcre, h.dprt, o.num AS so_num, o.type AS src_type, o.msku,
                        CASE WHEN o.type = 'MO' THEN 'Production of ' || o.msku ELSE t.name END AS customer_name,
                        l.full AS loc_full, m.num AS dl_num, h.mvh,
                        (SELECT COUNT(*) FROM orl WHERE orh = h.id) AS nlines
                 FROM orh h JOIN orh o ON o.id = h.src LEFT JOIN trd t ON t.id = o.trd JOIN loc l ON l.id = h.loc
                 LEFT JOIN mvh m ON m.id = h.mvh WHERE h.type = 'PK'"""
        p = []
        if loc_id:
            sql += " AND h.loc = ?"; p.append(loc_id)
        if stat and stat != "ALL":
            sql += " AND h.stat = ?"; p.append(stat)
        if src in ("SO", "MO"):
            sql += " AND o.type = ?"; p.append(src)
        mine = auth.allowed_locs(auth.user_of(request))
        if mine is not None:
            sql += f" AND h.loc IN ({','.join(str(int(x)) for x in mine) or 'NULL'})"
        sql += " ORDER BY h.id DESC LIMIT ?"; p.append(limit)
        return [dict(r) for r in conn.execute(sql, p)]
    finally:
        conn.close()


@router.get("/api/picking/{pkh_id}")
def get_picking(pkh_id: int):
    conn = get_conn()
    try:
        return picking_full(conn, pkh_id)
    finally:
        conn.close()


# ═════════════════════════════ Making a list ═════════════════════════════

class PickNewIn(BaseModel):
    so_id: int
    loc_id: int


@router.post("/api/picking", status_code=201)
def create_picking(body: PickNewIn, request: Request):
    """One picking list for what can be picked of an order at a warehouse now.
    Lines with nothing in stock stay to pick; a line partly in stock is picked
    for what there is."""
    conn = begin_write(get_conn())
    try:
        auth.check_loc(request, body.loc_id)
        if not uses_picking(conn, body.loc_id):
            raise HTTPException(400, "This warehouse does not use picking — deliver directly (Sales > Deliveries)")
        o = conn.execute("SELECT id, num, trd, own, stat, type FROM orh WHERE id = ?", (body.so_id,)).fetchone()
        if not o or o["type"] != "SO":
            raise HTTPException(404, "Sales order not found")
        if o["stat"] not in ("CONFIRMED", "PARTIAL"):
            raise HTTPException(400, f"{o['num']} is {o['stat']} — only a confirmed order is picked")
        credit.check_not_blocked(conn, o["trd"], "Picking")
        own = sales._own_of(conn, body.loc_id)
        todo, missing = [], []
        for l in _to_pick(conn, o["id"], body.loc_id):
            cap = _free_for(conn, l, own["id"], body.loc_id)
            left = round(min(l["to_pick"], cap), units.QDEC)
            short = round(l["to_pick"] - left, units.QDEC)
            for bin_, free in _free_bins(conn, l["sku"], own["id"], body.loc_id):
                if left <= 1e-9:
                    break
                take = round(min(left, free), units.QDEC)
                todo.append((l["orl"], l["sku"], bin_, take))
                left = round(left - take, units.QDEC)
            if left + short > 1e-9:
                missing.append(f"{l['sku']} ({left + short:g} short)")
        if not todo:
            raise HTTPException(400, f"Nothing of {o['num']} is in stock at this warehouse right now"
                                     + (f": {', '.join(missing)}" if missing else ""))
        num = numbering.next_number(conn, "PK")
        pid = conn.execute("INSERT INTO orh (num, type, stat, trd, own, src, loc, cre) "
                           "VALUES (?, 'PK', 'OPEN', ?, ?, ?, ?, ?)",
                           (num, o["trd"], o["own"], o["id"], body.loc_id, auth.me_id(request))).lastrowid
        todo.sort(key=lambda t: (t[2] is None, t[2] or "", t[1]))
        for n, (orl, sku, bin_, q) in enumerate(todo, start=1):
            conn.execute("INSERT INTO orl (orh, line, ltyp, sku, loc, qty, src, bin) VALUES (?, ?, 'P', ?, ?, ?, ?, ?)",
                         (pid, n, sku, body.loc_id, q, orl, bin_))
        conn.commit()
        out = picking_full(conn, pid)
        out["missing"] = missing
        return out
    finally:
        conn.close()


# ═════════════════════════════ Done / cancel ═════════════════════════════

class PickedLineIn(BaseModel):
    line: int
    qty: float                     # what was actually taken (0 = not found)
    nums: Optional[str] = None     # the serial / lot numbers taken (tracked part); empty = the suggested ones


class PickDoneIn(BaseModel):
    lines: List[PickedLineIn] = []  # lines not given = picked as listed
    ddoc: Optional[Day] = None
    note: Optional[str] = None


@router.post("/api/picking/{pkh_id}/done")
def picking_done(pkh_id: int, body: PickDoneIn, request: Request):
    """Post the delivery for what was picked, from the bins of the list."""
    conn = begin_write(get_conn())
    try:
        h = picking_full(conn, pkh_id)
        auth.check_loc(request, h["loc"])
        if h["stat"] != "OPEN":
            raise HTTPException(400, f"{h['num']} is {h['stat']}")
        got = {l.line: l.qty for l in body.lines}
        nums = {l.line: l.nums for l in body.lines if l.nums}
        picked = []
        for l in h["lines"]:
            q = got.get(l["line"], l["qty"])
            if q is None or q < 0:
                raise HTTPException(400, f"Line {l['line']} ({l['sku']}): a quantity of 0 or more")
            if q > l["qty"] + 1e-9:
                raise HTTPException(400, f"Line {l['line']} ({l['sku']}): {q:g} picked but only {l['qty']:g} on "
                                         "the list — make another list for more")
            if q:
                units.check_qty(conn, l["sku"], q, f"Line {l['line']}")
            if l["line"] in nums:
                l["nums"] = nums[l["line"]]
            picked.append((l, round(q, units.QDEC)))
        if not any(q for _, q in picked):
            raise HTTPException(400, "Nothing picked — cancel the list instead")
        # Taken out of the way at once: a second click cannot post it twice.
        if conn.execute("UPDATE orh SET stat = 'POSTING' WHERE id = ? AND type = 'PK' AND stat = 'OPEN'",
                        (pkh_id,)).rowcount != 1:
            raise HTTPException(409, f"{h['num']} is being posted already")
        for l, q in picked:
            conn.execute("UPDATE orl SET qpk = ? WHERE id = ?", (q, l["id"]))
        conn.commit()
    finally:
        conn.close()

    if h["src_type"] == "MO":
        import mo
        try:
            dl = mo.issue_from_picking(h, picked, body.ddoc, body.note, request)
        except Exception:
            conn = get_conn()
            try:
                conn.execute("UPDATE orh SET stat = 'OPEN' WHERE id = ? AND type = 'PK'", (pkh_id,))
                conn.execute("UPDATE orl SET qpk = NULL WHERE orh = ?", (pkh_id,))
                conn.commit()
            finally:
                conn.close()
            raise
        return _finish(pkh_id, dl, picked)

    body_dl = sales.DeliveryIn(type="DC", customer=h["customer"], loc_id=h["loc"], ddoc=body.ddoc,
                               note=(body.note or "").strip() or f"Picking {h['num']}",
                               lines=[sales.DeliveryLineIn(orl=l["orl"], qty=q, bin=l["bin"], nums=l.get("nums")) for l, q in picked if q])
    tok = sales.FROM_PICKING.set(True)
    try:
        dl = sales.post_delivery(body_dl, request)
    except Exception:
        conn = get_conn()
        try:
            conn.execute("UPDATE orh SET stat = 'OPEN' WHERE id = ? AND type = 'PK'", (pkh_id,))
            conn.execute("UPDATE orl SET qpk = NULL WHERE orh = ?", (pkh_id,))
            conn.commit()
        finally:
            conn.close()
        raise
    finally:
        sales.FROM_PICKING.reset(tok)
    return _finish(pkh_id, dl, picked)


def _finish(pkh_id, dl, picked):
    conn = get_conn()
    try:
        trk = audit.track(conn, "orh", "id = ?", (pkh_id,)).start()
        conn.execute("UPDATE orh SET stat = 'DONE', mvh = ? WHERE id = ? AND type = 'PK'", (dl["id"], pkh_id))
        conn.commit()
        trk.done()
        out = picking_full(conn, pkh_id)
        out["delivery"] = {"id": dl["id"], "num": dl["num"]}
        out["short"] = [f"{l['sku']} {l['qty'] - q:g}" for l, q in picked if q < l["qty"] - 1e-9]
        return out
    finally:
        conn.close()


@router.post("/api/picking/{pkh_id}/cancel")
def picking_cancel(pkh_id: int, request: Request):
    conn = begin_write(get_conn())
    try:
        h = picking_full(conn, pkh_id)
        auth.check_loc(request, h["loc"])
        if h["stat"] != "OPEN":
            raise HTTPException(400, f"{h['num']} is {h['stat']} — only an open list can be cancelled")
        trk = audit.track(conn, "orh", "id = ?", (pkh_id,)).start()
        conn.execute("UPDATE orh SET stat = 'CANCELLED' WHERE id = ? AND type = 'PK'", (pkh_id,))
        conn.commit()
        trk.done()
        return picking_full(conn, pkh_id)
    finally:
        conn.close()


def mark_printed(conn, pkh_id):
    conn.execute("UPDATE orh SET dprt = COALESCE(dprt, ?) WHERE id = ? AND type = 'PK'", (audit.now(), pkh_id))
    conn.commit()
