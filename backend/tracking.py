"""Freyja — serial and lot numbers (traceability).

A part is tracked by LOT (a batch: many pieces share one number, maybe an
expiry date) or by SERIAL (one number per piece) — par.trk 'L' / 'S'; empty =
not tracked. Stock itself stays in stk; the numbers are a sub-ledger of the
movement lines: mvn (movement line, number, quantity, expiry). The quantity of
a number at a location is the sum of its movement lines that are not
cancelled — in-types add, out-types take away, a transfer takes it from the
location and adds it at the destination — so a cancelled line takes its
numbers back by itself.

Every place that writes a movement line calls record() right after:
  - numbers typed: checked (a serial is one piece and only in stock once; a
    lot / serial taken out has to be there; the quantities add up to the line)
  - none typed, coming in: a LOT gets the document number (RS26-0012), the
    SERIALS get the document number + a counter (MR26-0003-001...)
  - none typed, going out: the oldest first (earliest expiry, then the first
    received) — what the picking list suggests. Stock older than the
    tracking has no number ('' = untracked) and goes last.

Typing: "A1, A2, A3" (serials) · "L240115" or "L1:30; L2:20" (lots, with the
quantity) · "L1:30@2027-01-31" (with an expiry).
"""
import re
from typing import List, Optional, Tuple

from fastapi import APIRouter, HTTPException

import units
from core import get_conn

router = APIRouter()

IN_TYPES = ("RS", "RC", "AI", "OB", "MR")
OUT_TYPES = ("DC", "RT", "AO", "MI")

SIGN = (f"(CASE WHEN h.type IN ({','.join(repr(t) for t in IN_TYPES)}) AND h.loc = :loc THEN 1 "
        f"WHEN h.type IN ({','.join(repr(t) for t in OUT_TYPES)}) AND h.loc = :loc THEN -1 "
        "WHEN h.type = 'TR' THEN (CASE WHEN h.dest = :loc THEN 1 ELSE 0 END) - (CASE WHEN h.loc = :loc THEN 1 ELSE 0 END) "
        "ELSE 0 END)")


def kind(conn, sku) -> str:
    r = conn.execute("SELECT trk FROM par WHERE sku = ?", (sku,)).fetchone()
    return ((r["trk"] if r else None) or "").upper()


def parse(text) -> List[Tuple[str, Optional[float], Optional[str]]]:
    """'A1, A2' / 'L1:30; L2:20@2027-01-31' -> [(num, qty or None, expiry or None)]."""
    out = []
    for tok in re.split(r"[,;\n]+", text or ""):
        tok = tok.strip()
        if not tok:
            continue
        dexp = None
        if "@" in tok:
            tok, dexp = (x.strip() for x in tok.split("@", 1))
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", dexp):
                raise HTTPException(400, f"Expiry {dexp}: a date YYYY-MM-DD")
        qty = None
        if ":" in tok:
            tok, q = (x.strip() for x in tok.split(":", 1))
            try:
                qty = float(q)
            except ValueError:
                raise HTTPException(400, f"{tok}: the quantity after ':' is not a number")
            if qty <= 0:
                raise HTTPException(400, f"{tok}: quantity above 0")
        if len(tok) > 40:
            raise HTTPException(400, f"Number {tok[:20]}…: 40 characters at most")
        out.append((tok, qty, dexp))
    return out


def balances(conn, sku, loc, exclude_mvl=None):
    """{num: {qty, dexp, dfirst}} of a part at a location (numbers with something left)."""
    rows = conn.execute(
        f"""SELECT n.num, SUM({SIGN} * n.qty) AS q, MAX(n.dexp) AS dexp, MIN(h.ddoc) AS dfirst
            FROM mvn n JOIN mvl l ON l.id = n.mvl JOIN mvh h ON h.id = l.mvh
            WHERE l.sku = :sku AND l.fcan = 0 AND (h.loc = :loc OR h.dest = :loc) AND l.id IS NOT :ex
            GROUP BY n.num""", {"sku": sku, "loc": loc, "ex": exclude_mvl}).fetchall()
    return {r["num"]: {"qty": round(r["q"], units.QDEC), "dexp": r["dexp"], "dfirst": r["dfirst"]}
            for r in rows if r["q"] > 1e-9}


def where_serial(conn, sku, num):
    """Locations where a serial number is in stock now."""
    locs = conn.execute("SELECT DISTINCT h.loc FROM mvn n JOIN mvl l ON l.id = n.mvl JOIN mvh h ON h.id = l.mvh "
                        "WHERE l.sku = ? AND n.num = ? UNION SELECT DISTINCT h.dest FROM mvn n JOIN mvl l ON l.id = n.mvl "
                        "JOIN mvh h ON h.id = l.mvh WHERE l.sku = ? AND n.num = ? AND h.dest IS NOT NULL",
                        (sku, num, sku, num)).fetchall()
    return [r[0] for r in locs if r[0] and balances(conn, sku, r[0]).get(num, {}).get("qty", 0) > 1e-9]


def suggest(conn, sku, loc, qty, exclude_mvl=None):
    """The numbers to take out, oldest first: [(num, qty)] — '' for stock without a number."""
    bal = balances(conn, sku, loc, exclude_mvl)
    order = sorted(((k, v) for k, v in bal.items() if k), key=lambda kv: (kv[1]["dexp"] or "9999", kv[1]["dfirst"] or "", kv[0]))
    out, left = [], qty
    for num, b in order:
        if left <= 1e-9:
            break
        take = round(min(left, b["qty"]), units.QDEC)
        out.append((num, take))
        left = round(left - take, units.QDEC)
    if left > 1e-9:
        out.append(("", left))
    return out


def record(conn, mvl_id, text=None, dexp=None):
    """The numbers of a movement line just written (see the module doc). Nothing for a part not tracked."""
    l = conn.execute("SELECT l.*, h.type, h.loc, h.dest, h.num AS doc FROM mvl l JOIN mvh h ON h.id = l.mvh WHERE l.id = ?",
                     (mvl_id,)).fetchone()
    k = kind(conn, l["sku"])
    if not k:
        if text and text.strip():
            raise HTTPException(400, f"{l['sku']} is not tracked by lot or serial number — leave its numbers empty")
        return []
    qty, where = l["qty"], f"{l['sku']} line {l['line']}"
    out_dir = l["type"] in OUT_TYPES or l["type"] == "TR"          # a transfer takes numbers that are there
    if l["src"]:                                  # an arrival from transit: the numbers of the receipt line it brings in
        rows = conn.execute("SELECT num, qty, dexp FROM mvn WHERE mvl = ?", (l["src"],)).fetchall()
        tot = sum(r["qty"] for r in rows) or 1
        for r in rows:
            conn.execute("INSERT INTO mvn (mvl, num, qty, dexp) VALUES (?, ?, ?, ?)",
                         (mvl_id, r["num"], round(r["qty"] * qty / tot, units.QDEC), r["dexp"]))
        return rows
    given = parse(text)
    rows = []
    if given:
        if k == "S":
            nums = [g[0] for g in given]
            if any(g[1] not in (None, 1) for g in given):
                raise HTTPException(400, f"{where}: a serial number is one piece")
            if len(set(nums)) != len(nums):
                raise HTTPException(400, f"{where}: the same serial number twice")
            if len(nums) != round(qty):
                raise HTTPException(400, f"{where}: {len(nums)} serial number(s) for {qty:g} piece(s)")
            rows = [(n, 1.0, g[2] or dexp) for n, g in zip(nums, given)]
        else:
            if len(given) == 1 and given[0][1] is None:
                rows = [(given[0][0], qty, given[0][2] or dexp)]
            else:
                if any(g[1] is None for g in given):
                    raise HTTPException(400, f"{where}: several lots — give each its quantity (L1:30; L2:20)")
                if abs(sum(g[1] for g in given) - qty) > 1e-6:
                    raise HTTPException(400, f"{where}: the lots add up to {sum(g[1] for g in given):g}, the line is {qty:g}")
                rows = [(g[0], g[1], g[2] or dexp) for g in given]
        if out_dir:
            bal = balances(conn, l["sku"], l["loc"], mvl_id)
            for num, q, _ in rows:
                have = bal.get(num, {}).get("qty", 0)
                if q > have + 1e-9:
                    raise HTTPException(400, f"{where}: {num} — only {have:g} at this location")
        elif k == "S" and l["type"] != "TR":
            for num, _, _ in rows:
                if where_serial(conn, l["sku"], num):
                    raise HTTPException(400, f"{where}: serial {num} is already in stock")
    else:
        if out_dir:
            rows = [(n, q, None) for n, q in suggest(conn, l["sku"], l["loc"], qty, mvl_id)]
        elif k == "S":
            n = round(qty)
            base = l["doc"]
            used = {r[0] for r in conn.execute("SELECT num FROM mvn WHERE num LIKE ?", (base + "-%",))}
            i, rows = 0, []
            while len(rows) < n:
                i += 1
                s = f"{base}-{i:03d}"
                if s not in used:
                    rows.append((s, 1.0, dexp))
        else:
            rows = [(l["doc"], qty, dexp)]
    for num, q, dx in rows:
        conn.execute("INSERT INTO mvn (mvl, num, qty, dexp) VALUES (?, ?, ?, ?)", (mvl_id, num, round(q, units.QDEC), dx))
    return rows


def nums_of(conn, mvl_id):
    return [dict(r) for r in conn.execute("SELECT num, qty, dexp FROM mvn WHERE mvl = ? ORDER BY num", (mvl_id,))]


# ═════════════════════════════ Reading ═════════════════════════════

@router.get("/api/parts/{sku}/lots")
def part_lots(sku: str, loc_id: Optional[int] = None):
    """What is in stock, number by number, per location."""
    conn = get_conn()
    try:
        p = conn.execute("SELECT sku, name, trk, uni FROM par WHERE sku = ?", (sku,)).fetchone()
        if not p:
            raise HTTPException(404, f"Part {sku} not found")
        locs = [r["loc"] for r in conn.execute("SELECT DISTINCT loc FROM stk WHERE sku = ? AND qty > 0", (sku,))]
        if loc_id:
            locs = [x for x in locs if x == loc_id]
        out = []
        for loc in locs:
            lf = conn.execute("SELECT full, name FROM loc WHERE id = ?", (loc,)).fetchone()
            total = conn.execute("SELECT COALESCE(SUM(qty), 0) FROM stk WHERE sku = ? AND loc = ?", (sku, loc)).fetchone()[0]
            bal = balances(conn, sku, loc)
            numbered = sum(v["qty"] for k, v in bal.items() if k)
            for num, b in sorted(bal.items(), key=lambda kv: (kv[1]["dexp"] or "9999", kv[1]["dfirst"] or "", kv[0])):
                if num:
                    out.append({"loc_id": loc, "loc_full": lf["full"], "num": num, "qty": b["qty"], "dexp": b["dexp"],
                                "dfirst": b["dfirst"]})
            rest = round(total - numbered, units.QDEC)
            if rest > 1e-9:
                out.append({"loc_id": loc, "loc_full": lf["full"], "num": "", "qty": rest, "dexp": None, "dfirst": None})
        return {"sku": p["sku"], "name": p["name"], "trk": p["trk"] or "", "uni": p["uni"], "rows": out}
    finally:
        conn.close()


def _moves(conn, sku, num):
    return [dict(r) for r in conn.execute(
        """SELECT h.id AS mvh, h.num AS doc, h.type, h.ddoc, h.mor, l.id AS mvl, n.qty, n.dexp,
                  lf.full AS loc_full, df.full AS dest_full, t.code AS trd_code, t.name AS trd_name, l.fcan,
                  mo.num AS mo_num, mo.msku AS mo_sku
           FROM mvn n JOIN mvl l ON l.id = n.mvl JOIN mvh h ON h.id = l.mvh JOIN loc lf ON lf.id = h.loc
           LEFT JOIN loc df ON df.id = h.dest JOIN trd t ON t.id = h.trd LEFT JOIN orh mo ON mo.id = h.mor
           WHERE l.sku = ? AND n.num = ? ORDER BY h.ddoc, h.id""", (sku, num))]


@router.get("/api/trace")
def trace(sku: str, num: str, depth: int = 4):
    """A lot / serial: every movement, what it went into (forward: the orders that consumed it, what they made,
    who received that) and what it was made from (backward: the components issued to the order that made it)."""
    depth = max(1, min(depth, 8))
    conn = get_conn()
    try:
        def node(s, n, d, seen, forward):
            key = (s, n, forward)
            if key in seen:
                return None
            seen.add(key)
            mv = _moves(conn, s, n)
            out = {"sku": s, "num": n, "moves": mv, "links": []}
            if d <= 0:
                return out
            mos = sorted({m["mor"] for m in mv if m["mor"] and not m["fcan"] and m["type"] == ("MI" if forward else "MR")})
            for mo in mos:
                other = "MR" if forward else "MI"
                for r in conn.execute(
                        "SELECT DISTINCT l.sku, n.num FROM mvn n JOIN mvl l ON l.id = n.mvl JOIN mvh h ON h.id = l.mvh "
                        "WHERE h.mor = ? AND h.type = ? AND l.fcan = 0 AND n.num <> ''", (mo, other)):
                    sub = node(r["sku"], r["num"], d - 1, seen, forward)
                    if sub:
                        sub["via"] = conn.execute("SELECT num FROM orh WHERE id = ?", (mo,)).fetchone()[0]
                        out["links"].append(sub)
            return out
        p = conn.execute("SELECT name, trk FROM par WHERE sku = ?", (sku,)).fetchone()
        if not p:
            raise HTTPException(404, f"Part {sku} not found")
        fwd = node(sku, num, depth, set(), True)
        back = node(sku, num, depth, set(), False)
        if not fwd["moves"]:
            raise HTTPException(404, f"No movement of {sku} {num}")
        return {"sku": sku, "name": p["name"], "trk": p["trk"], "num": num, "moves": fwd["moves"],
                "forward": fwd["links"], "backward": back["links"]}
    finally:
        conn.close()


@router.get("/api/trace/search")
def trace_search(q: str, limit: int = 50):
    """Lots / serials whose number contains q (with their part)."""
    q = (q or "").strip()
    if len(q) < 2:
        raise HTTPException(400, "At least 2 characters")
    conn = get_conn()
    try:
        return [dict(r) for r in conn.execute(
            "SELECT l.sku, n.num, p.name, MIN(h.ddoc) AS dfirst, COUNT(*) AS nmoves FROM mvn n JOIN mvl l ON l.id = n.mvl "
            "JOIN mvh h ON h.id = l.mvh JOIN par p ON p.sku = l.sku WHERE n.num LIKE ? AND n.num <> '' "
            "GROUP BY l.sku, n.num ORDER BY dfirst DESC LIMIT ?", (f"%{q}%", limit))]
    finally:
        conn.close()
