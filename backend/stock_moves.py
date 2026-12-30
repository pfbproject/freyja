"""Freyja — stock movements: adjustments and transfers, and the
stock history of a part.

Every change to stock goes through a movement document (mvh + mvl), so stock
can be audited and explained line by line:
  RS receipt supplier (purchasing.py) · AI adjustment in · AO adjustment out ·
  TR transfer (location -> location and / or bin -> bin, same owner).

Valuation (weighted average cost, per part x location x owner, all bins):
  AI  : at the current average cost of the part there, or a cost entered when
        there is none yet.
  AO  : leaves at the current average cost (the average does not change).
  TR  : leaves the source at its average cost and enters the destination at
        that cost (x exchange rate when the currencies differ); the destination
        average is recalculated.
"""
from datetime import date
from typing import List, Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel
from core import Day, begin_write

import tracking
import units
import auth
import numbering

router = APIRouter()
_get_conn = None


def init(get_conn):
    global _get_conn
    _get_conn = get_conn


def conn_():
    return _get_conn()


# ═════════════════════════════ Stock helpers (shared with purchasing) ═════════════════════════════

def avg_cost(conn, sku: str, own: int, loc: int):
    """(qty, average unit cost) of a part at a location for an owner, all bins."""
    r = conn.execute("SELECT COALESCE(SUM(qty), 0) AS q, COALESCE(SUM(qty * val), 0) AS v "
                     "FROM stk WHERE sku = ? AND own = ? AND loc = ?", (sku, own, loc)).fetchone()
    if r["q"] > 0:
        return r["q"], r["v"] / r["q"]
    last = conn.execute("SELECT val FROM stk WHERE sku = ? AND own = ? AND loc = ? ORDER BY id LIMIT 1",
                        (sku, own, loc)).fetchone()
    return r["q"], (last["val"] if last else None)


# Stock statuses (cod dom 'stk.sts'). Only usable stock is sold, picked,
# counted as available or by the reorder; the others are on the books (they
# carry a value) but set apart. In transit is paid, on its way, not here yet.
USABLE, DAMAGED, QUARANTINE, BLOCKED, TRANSIT = "OK", "DM", "QT", "BL", "IT"
STATUSES = (USABLE, DAMAGED, QUARANTINE, BLOCKED, TRANSIT)
STATUS_NAMES = {USABLE: "usable", DAMAGED: "damaged", QUARANTINE: "quarantine", BLOCKED: "blocked",
                TRANSIT: "in transit"}
DAMAGED_BIN = "DAMAGED"       # before 3.9 damaged goods sat in this bin; kept for old documents


def check_status(sts, allow_transit=False):
    sts = (sts or USABLE).strip().upper()
    if sts not in STATUSES or (sts == TRANSIT and not allow_transit):
        ok = [s for s in STATUSES if allow_transit or s != TRANSIT]
        raise HTTPException(400, f"Stock status must be one of {', '.join(ok)}"
                                 + ("" if allow_transit else " (in transit comes only from a supplier invoice)"))
    return sts


def _where(sts):
    return "" if sts == USABLE else f" ({STATUS_NAMES.get(sts, sts)})"


def is_service(conn, sku) -> bool:
    """A service (part type S): received and delivered like a part — the
    movement is the proof it was done — but never in stock."""
    r = conn.execute("SELECT ptyp FROM par WHERE sku = ?", (sku,)).fetchone()
    return bool(r) and (r[0] or "").upper() == "S"


def add_stock(conn, sku: str, own: int, loc: int, qty: float, unit_cost: float,
              bin_: Optional[str], ddoc: str, sts: str = USABLE):
    """Add qty to the bin / status row and recalculate the weighted average
    cost over everything of this part at this location for this owner (every
    bin and status: one value pool)."""
    if is_service(conn, sku):
        return unit_cost
    tot = conn.execute("SELECT COALESCE(SUM(qty), 0) AS q, COALESCE(SUM(qty * val), 0) AS v "
                       "FROM stk WHERE sku = ? AND own = ? AND loc = ?", (sku, own, loc)).fetchone()
    old_q, old_v = tot["q"], tot["v"]
    new_val = unit_cost if old_q <= 0 else (old_v + qty * unit_cost) / (old_q + qty)
    row = conn.execute("SELECT id FROM stk WHERE sku = ? AND own = ? AND loc = ? AND bin IS ? AND sts = ? "
                       "ORDER BY id LIMIT 1", (sku, own, loc, bin_, sts)).fetchone()
    if row:
        conn.execute("UPDATE stk SET qty = ROUND(qty + ?, 3), dti = ? WHERE id = ?", (qty, ddoc, row["id"]))
    else:
        conn.execute("INSERT INTO stk (sku, own, loc, qty, val, bin, dti, sts) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                     (sku, own, loc, qty, new_val, bin_, ddoc, sts))
    conn.execute("UPDATE stk SET val = ? WHERE sku = ? AND own = ? AND loc = ?", (round(new_val, 6), sku, own, loc))
    return new_val


def remove_stock(conn, sku: str, own: int, loc: int, qty: float, bin_: Optional[str], ddoc: str, where: str,
                 sts: str = USABLE):
    """Take qty out of one bin / status; refuses to go below zero. Returns the
    unit cost it leaves at (the current average, unchanged by the removal)."""
    if is_service(conn, sku):
        return 0.0
    row = conn.execute("SELECT id, qty, val FROM stk WHERE sku = ? AND own = ? AND loc = ? AND bin IS ? AND sts = ? "
                       "ORDER BY id LIMIT 1", (sku, own, loc, bin_, sts)).fetchone()
    have = row["qty"] if row else 0
    if qty > have + 1e-9:
        raise HTTPException(400, f"{where}: only {have:g} in bin {bin_ or '(no bin)'}{_where(sts)}")
    conn.execute("UPDATE stk SET qty = ROUND(qty - ?, 3), dto = ? WHERE id = ?", (qty, ddoc, row["id"]))
    return row["val"]


def remove_spread(conn, sku: str, own: int, loc: int, qty: float, bin_, ddoc: str, where: str,
                  sts: str = USABLE):
    """Take qty out of a location. With a bin named, out of that bin; without
    one, out of whichever bins hold stock in that status, oldest row first — a
    picker should not have to know where it is. Returns the weighted average
    cost of what actually left, and the bins it came from.

    Shared on purpose: deliveries need it today, issuing components to a
    manufacturing order will need exactly the same thing.
    """
    if is_service(conn, sku):
        return 0.0, [(bin_, qty)]
    if bin_:
        return remove_stock(conn, sku, own, loc, qty, bin_, ddoc, where, sts), [(bin_, qty)]
    rows = conn.execute("SELECT id, qty, val, bin FROM stk WHERE sku = ? AND own = ? AND loc = ? "
                        "AND qty > 0 AND sts = ? ORDER BY id", (sku, own, loc, sts)).fetchall()
    have = sum(r["qty"] for r in rows)
    if qty > have + 1e-9:
        raise HTTPException(400, f"{where}: only {have:g} in stock{_where(sts)}")
    left, value, taken = qty, 0.0, []
    for r in rows:
        if left <= 1e-9:
            break
        take = min(left, r["qty"])
        conn.execute("UPDATE stk SET qty = ROUND(qty - ?, 3), dto = ? WHERE id = ?", (take, ddoc, r["id"]))
        value += take * (r["val"] or 0)
        taken.append((r["bin"], round(take, units.QDEC)))
        left = round(left - take, 6)
    return (round(value / qty, 6) if qty else 0), taken


def change_status(conn, sku: str, own: int, loc: int, qty: float, sts_from: str, bin_from, sts_to: str,
                  bin_to, ddoc: str, where: str):
    """Move stock from one status / bin to another at the same location: the
    value pool is the same, so the average cost does not move."""
    unit, taken = remove_spread(conn, sku, own, loc, qty, bin_from, ddoc, where, sts_from)
    row = conn.execute("SELECT id FROM stk WHERE sku = ? AND own = ? AND loc = ? AND bin IS ? AND sts = ? "
                       "ORDER BY id LIMIT 1", (sku, own, loc, bin_to, sts_to)).fetchone()
    if row:
        conn.execute("UPDATE stk SET qty = ROUND(qty + ?, 3), dti = ? WHERE id = ?", (qty, ddoc, row["id"]))
    else:
        val = conn.execute("SELECT val FROM stk WHERE sku = ? AND own = ? AND loc = ? LIMIT 1",
                           (sku, own, loc)).fetchone()["val"]
        conn.execute("INSERT INTO stk (sku, own, loc, qty, val, bin, dti, sts) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                     (sku, own, loc, qty, val, bin_to, ddoc, sts_to))
    return unit, taken


def remove_valued(conn, sku: str, own: int, loc: int, qty: float, unit_cost: float,
                  bin_: Optional[str], ddoc: str, where: str, sts: str = USABLE):
    """Reverse a valued entry (cancelled receipt line, return to supplier): take
    qty out of the bin AND take its value out of the average, so the average goes
    back to what it was when nothing else happened in between. Without a bin,
    out of whichever bins hold it in that status."""
    if is_service(conn, sku):
        return unit_cost
    rows = conn.execute("SELECT id, qty FROM stk WHERE sku = ? AND own = ? AND loc = ? AND sts = ? "
                        + ("AND bin IS ? " if bin_ else "AND qty > 0 ") + "ORDER BY bin IS NOT NULL, id",
                        (sku, own, loc, sts, bin_) if bin_ else (sku, own, loc, sts)).fetchall()
    have = sum(r["qty"] for r in rows)
    if qty > have + 1e-9:
        raise HTTPException(400, f"{where}: only {have:g} left{' in bin ' + bin_ if bin_ else ''}{_where(sts)} — "
                                 "the goods have already moved or been used")
    tot = conn.execute("SELECT COALESCE(SUM(qty), 0) AS q, COALESCE(SUM(qty * val), 0) AS v "
                       "FROM stk WHERE sku = ? AND own = ? AND loc = ?", (sku, own, loc)).fetchone()
    left_q = tot["q"] - qty
    left_v = tot["v"] - qty * unit_cost
    left = qty
    for r in rows:
        if left <= 1e-9:
            break
        take = min(left, r["qty"])
        conn.execute("UPDATE stk SET qty = ROUND(qty - ?, 3), dto = ? WHERE id = ?", (take, ddoc, r["id"]))
        left = round(left - take, 6)
    if left_q > 0:
        conn.execute("UPDATE stk SET val = ? WHERE sku = ? AND own = ? AND loc = ?",
                     (round(max(left_v / left_q, 0), 6), sku, own, loc))
    return unit_cost


# ═════════════════════════════ Movements ═════════════════════════════

MOVE_TYPES = ("AI", "AO", "TR")


def resolve_sku(conn, sku: str):
    """Exact part number, else the same one typed in another case (1r1808 -> 1R1808)."""
    sku = (sku or "").strip()
    r = conn.execute("SELECT sku FROM par WHERE sku = ?", (sku,)).fetchone() or \
        conn.execute("SELECT sku FROM par WHERE sku = ? COLLATE NOCASE ORDER BY sku LIMIT 1", (sku,)).fetchone()
    return r["sku"] if r else None


def _loc(conn, loc_id: int):
    l = conn.execute("SELECT l.id, l.full, l.name, l.cur, l.type, l.trd, t.role FROM loc l "
                     "JOIN trd t ON t.id = l.trd WHERE l.id = ?", (loc_id,)).fetchone()
    if not l:
        raise HTTPException(404, f"Location {loc_id} not found")
    return l


def _owner(conn, own_code: Optional[str], loc):
    """Owner of the stock: given explicitly, else the location's own company."""
    if own_code:
        t = conn.execute("SELECT id, code, role FROM trd WHERE code = ?", (own_code,)).fetchone()
        if not t:
            raise HTTPException(404, f"Third party {own_code} not found")
    else:
        t = conn.execute("SELECT id, code, role FROM trd WHERE id = ?", (loc["trd"],)).fetchone()
    if "O" not in t["role"]:
        raise HTTPException(400, f"{t['code']} is not an own company — stock is always owned by one "
                                 "(for stock held at a customer / supplier location, give the owner)")
    return t


class MoveLineIn(BaseModel):
    sku: str
    qty: float
    bin: Optional[str] = None     # AI: into this bin · AO / TR: out of this bin
    bin2: Optional[str] = None    # TR: into this bin at the destination
    val: Optional[float] = None   # AI: unit cost when the part has no cost at this location yet
    sts: Optional[str] = None     # stock status: AI into · AO / TR out of (default OK usable)
    sts2: Optional[str] = None    # TR: status at the destination (default: the same) — a change of status
    nums: Optional[str] = None    # serial / lot numbers of a tracked part (tracking.py) — empty: worked out


class MoveIn(BaseModel):
    type: str
    loc_id: int
    dest_id: Optional[int] = None
    own: Optional[str] = None     # owner code, when the location is not an own company's
    ddoc: Optional[Day] = None
    note: Optional[str] = None
    rate: Optional[float] = None  # TR between currencies: 1 source currency = ? destination currency
    lines: List[MoveLineIn]


@router.post("/api/movements", status_code=201)
def post_movement(body: MoveIn, request: Request):
    if body.type not in MOVE_TYPES:
        raise HTTPException(400, f"Type must be one of {', '.join(MOVE_TYPES)}")
    lines = [l for l in body.lines if l.sku and l.sku.strip()]
    if not lines:
        raise HTTPException(400, "Add at least one line")
    note = (body.note or "").strip() or None
    if body.type in ("AI", "AO") and not note:
        raise HTTPException(400, "A reason is required for an adjustment")
    ddoc = body.ddoc or date.today().isoformat()
    conn = begin_write(conn_())
    try:
        loc = _loc(conn, body.loc_id)
        auth.check_loc(request, loc["id"], loc["full"])
        own = _owner(conn, body.own, loc)
        dest, rate = None, 1.0
        if body.type == "TR":
            if not body.dest_id:
                raise HTTPException(400, "Pick the destination location")
            dest = _loc(conn, body.dest_id)
            auth.check_loc(request, dest["id"], dest["full"])
            if loc["cur"] and dest["cur"] and loc["cur"] != dest["cur"]:
                if not body.rate or body.rate <= 0:
                    raise HTTPException(400, f"{loc['full']} is in {loc['cur']}, {dest['full']} in {dest['cur']}: "
                                             f"enter the exchange rate (1 {loc['cur']} = ? {dest['cur']})")
                rate = body.rate

        c = conn.execute("INSERT INTO mvh (num, type, trd, loc, dest, ddoc, note, rate, cre) "
                         "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                         (numbering.next_number(conn, body.type), body.type, own["id"], loc["id"],
                          dest["id"] if dest else None, ddoc, note,
                          rate if rate != 1.0 else None, auth.me_id(request)))
        mvh_id = c.lastrowid
        for n, l in enumerate(lines, start=1):
            sku = resolve_sku(conn, l.sku)
            if not sku:
                raise HTTPException(404, f"Line {n}: part {l.sku.strip()} not found")
            qty = round(l.qty or 0, units.QDEC)
            if qty <= 0:
                raise HTTPException(400, f"Line {n} ({sku}): quantity must be more than 0")
            bin_ = (l.bin or "").strip() or None
            bin2 = (l.bin2 or "").strip() or None
            where = f"Line {n} ({sku})"
            units.check_qty(conn, sku, l.qty, f"Line {n}")
            # Lost in transit can be written off (AO); everything else about
            # transit goes through the supplier invoice and the arrival.
            sts = check_status(l.sts, allow_transit=body.type == "AO")
            sts2 = check_status(l.sts2 or sts) if body.type == "TR" else None

            if body.type == "AI":
                _, current = avg_cost(conn, sku, own["id"], loc["id"])
                unit = l.val if l.val is not None else current
                if unit is None:
                    raise HTTPException(400, f"{where}: no cost for this part at {loc['full']} yet — enter a unit cost")
                if unit < 0:
                    raise HTTPException(400, f"{where}: unit cost cannot be negative")
                add_stock(conn, sku, own["id"], loc["id"], qty, unit, bin_, ddoc, sts)
            elif body.type == "AO":
                unit, _ = remove_spread(conn, sku, own["id"], loc["id"], qty, bin_, ddoc, where, sts)
            else:  # TR
                if dest["id"] == loc["id"] and bin_ == bin2 and sts == sts2:
                    raise HTTPException(400, f"{where}: same location, bin and status — nothing to move")
                if dest["id"] == loc["id"]:
                    unit, _ = change_status(conn, sku, own["id"], loc["id"], qty, sts, bin_, sts2, bin2, ddoc, where)
                else:
                    unit, _ = remove_spread(conn, sku, own["id"], loc["id"], qty, bin_, ddoc, where, sts)
                    add_stock(conn, sku, own["id"], dest["id"], qty, unit * rate, bin2, ddoc, sts2)

            ml = conn.execute("INSERT INTO mvl (mvh, line, sku, qty, val, bin, bin2, sts, sts2) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                              (mvh_id, n, sku, qty, round(unit, 6), bin_, bin2 if body.type == "TR" else None,
                               None if sts == USABLE else sts, sts2 if body.type == "TR" and sts2 != sts else None)).lastrowid
            tracking.record(conn, ml, l.nums)
        conn.commit()
        return _movement_full(conn, mvh_id)
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _movement_full(conn, mvh_id: int):
    h = conn.execute(
        """SELECT m.id, m.num, m.type, m.ddoc, m.note, m.rate, t.code AS trd_code, t.name AS trd_name,
                  l.full AS loc_full, l.name AS loc_name, l.cur,
                  d.full AS dest_full, d.name AS dest_name, d.cur AS dest_cur, c.name AS type_name
           FROM mvh m JOIN trd t ON t.id = m.trd JOIN loc l ON l.id = m.loc
           LEFT JOIN loc d ON d.id = m.dest
           LEFT JOIN cod c ON c.dom = 'mvh.type' AND c.code = m.type
           WHERE m.id = ?""", (mvh_id,)).fetchone()
    if not h:
        raise HTTPException(404, f"Movement {mvh_id} not found")
    lines = conn.execute(
        """SELECT ml.id, ml.line, ml.sku, p.name, ml.qty, ml.val, ml.bin, ml.bin2, ml.fcan, ml.sts, ml.sts2,
                  o.orh AS po, (SELECT num FROM orh WHERE id = o.orh) AS po_num, o.line AS po_line
           FROM mvl ml JOIN par p ON p.sku = ml.sku LEFT JOIN orl o ON o.id = ml.orl
           WHERE ml.mvh = ? ORDER BY ml.line""", (mvh_id,)).fetchall()
    d = dict(h)
    d["lines"] = [dict(r) | {"nums": ", ".join((n["num"] or "no number") + (f":{n['qty']:g}" if n["qty"] != 1 else "")
                                               for n in tracking.nums_of(conn, r["id"]))} for r in lines]
    d["total"] = round(sum(r["qty"] * (r["val"] or 0) for r in lines if not r["fcan"]), 2)
    return d


@router.get("/api/movements")
def list_movements(type: Optional[str] = None, limit: int = 50):
    conn = conn_()
    try:
        sql = """SELECT m.id, m.num, m.type, m.ddoc, m.note, t.name AS trd_name, l.full AS loc_full, l.name AS loc_name,
                        l.cur, d.full AS dest_full, d.name AS dest_name, COUNT(ml.id) AS nlines,
                        ROUND(SUM(CASE WHEN ml.fcan = 0 THEN ml.qty * COALESCE(ml.val, 0) ELSE 0 END), 2) AS total,
                        c.name AS type_name
                 FROM mvh m JOIN trd t ON t.id = m.trd JOIN loc l ON l.id = m.loc
                 LEFT JOIN loc d ON d.id = m.dest LEFT JOIN mvl ml ON ml.mvh = m.id
                 LEFT JOIN cod c ON c.dom = 'mvh.type' AND c.code = m.type"""
        params = []
        if type:
            sql += " WHERE m.type = ?"; params.append(type)
        sql += " GROUP BY m.id ORDER BY m.id DESC LIMIT ?"; params.append(limit)
        return [dict(r) for r in conn.execute(sql, params).fetchall()]
    finally:
        conn.close()


@router.get("/api/movements/{mvh_id}")
def get_movement(mvh_id: int):
    conn = conn_()
    try:
        return _movement_full(conn, mvh_id)
    finally:
        conn.close()


@router.get("/api/parts/{sku}/movements")
def part_movements(sku: str, limit: int = 200):
    """Stock history of a part, one row per location affected: a transfer shows
    as an out-row at the source and an in-row at the destination. Signed qty:
    + into stock, - out of stock."""
    conn = conn_()
    try:
        sku = resolve_sku(conn, sku)
        if not sku:
            raise HTTPException(404, "Part not found")
        rows = conn.execute(
            """SELECT * FROM (
                 SELECT m.id AS doc, m.num, m.type, m.ddoc, m.note, ml.line,
                        CASE WHEN m.type IN ('RS','RC','AI','OB','MR') THEN ml.qty ELSE -ml.qty END AS qty,
                        ml.val, ml.bin, l.full AS loc_full, l.name AS loc_name, l.cur,
                        t.name AS trd_name, o.orh AS po,
                        CASE WHEN m.type = 'TR' THEN d.full END AS other_loc
                 FROM mvl ml JOIN mvh m ON m.id = ml.mvh JOIN loc l ON l.id = m.loc JOIN trd t ON t.id = m.trd
                 LEFT JOIN loc d ON d.id = m.dest LEFT JOIN orl o ON o.id = ml.orl
                 WHERE ml.sku = ? AND ml.fcan = 0
                 UNION ALL
                 SELECT m.id, m.num, m.type, m.ddoc, m.note, ml.line, ml.qty, ml.val * COALESCE(m.rate, 1), ml.bin2,
                        d.full, d.name, d.cur, t.name, NULL, l.full
                 FROM mvl ml JOIN mvh m ON m.id = ml.mvh AND m.type = 'TR'
                 JOIN loc l ON l.id = m.loc JOIN loc d ON d.id = m.dest JOIN trd t ON t.id = m.trd
                 WHERE ml.sku = ? AND ml.fcan = 0
               ) ORDER BY ddoc DESC, doc DESC, qty
               LIMIT ?""", (sku, sku, limit)).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


@router.get("/api/locations")
def list_locations(request: Request):
    """Every location with its third party — for movement pickers (transfers can
    go to consignment / subcontractor locations, not only own warehouses).
    Cut down to the locations the signed-in person is attached to."""
    conn = conn_()
    try:
        rows = conn.execute(
            """SELECT l.id, l.full, l.name, l.type, l.cur, t.code AS trd_code, t.name AS trd_name,
                      CASE WHEN instr(t.role, 'O') > 0 THEN 1 ELSE 0 END AS fown
               FROM loc l JOIN trd t ON t.id = l.trd
               ORDER BY fown DESC, l.full""").fetchall()
        ok = auth.allowed_locs(auth.user_of(request))
        return [dict(r) for r in rows if ok is None or r["id"] in ok]
    finally:
        conn.close()
