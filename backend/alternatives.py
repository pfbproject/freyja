"""Freyja — alternatives (cross-references).

Part B is an alternative to part A: B can be sold when A is asked for (an
equivalent from another brand, an aftermarket part). Unlike a replacement
(replacements.py) nothing is retired: A and B are both bought, stocked and
reordered on their own, and their stock is never added together.

  both ways (default)   B can go for A and A can go for B
  one way               only B for A (B fits A's job, not the reverse)

One row per pair (alt.a, alt.b). Where it shows:
  * Parts > Alternatives   the list, with what is available of each, here
  * sales                  a line asking more than is available offers the
                           alternatives in stock (the line is never switched
                           on its own)
  * lost sales             "alternative refused" is a reason of its own
"""
from typing import Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

import audit
import auth
from core import get_conn, resolve_sku

router = APIRouter()


def alternatives_of(conn, sku):
    """[(other sku, direction)] — direction 'both', or 'for' (the other can go
    for this one only), never the pairs where only this one goes for the other."""
    out = []
    for r in conn.execute("SELECT a, b, ftwo FROM alt WHERE a = ? OR b = ?", (sku, sku)):
        if r["a"] == sku:
            out.append((r["b"], "both" if r["ftwo"] else "for"))
        elif r["ftwo"]:
            out.append((r["a"], "both"))
    return out


def _available(conn, sku, loc_id=None):
    """Usable on hand less what open customer orders owe, per own warehouse."""
    sql = ("SELECT l.id AS loc_id, l.full AS loc_full, "
           "COALESCE((SELECT SUM(qty) FROM stk WHERE sku = ? AND loc = l.id AND sts = 'OK'), 0) AS onhand, "
           "COALESCE((SELECT qres FROM v_qres WHERE sku = ? AND loc = l.id), 0) AS reserved, "
           "COALESCE((SELECT qto FROM v_qto WHERE sku = ? AND loc = l.id), 0) AS onorder "
           "FROM loc l JOIN trd t ON t.id = l.trd WHERE instr(t.role, 'O') > 0 AND l.type IN ('WH','PL')")
    params = [sku, sku, sku]
    if loc_id:
        sql += " AND l.id = ?"
        params.append(loc_id)
    rows = []
    for r in conn.execute(sql + " ORDER BY l.full", params):
        d = dict(r)
        d["available"] = round(d["onhand"] - d["reserved"], 3)
        rows.append(d)
    return rows


def listing(conn, sku, loc_id=None):
    import pricing
    out = []
    for other, way in alternatives_of(conn, sku):
        p = conn.execute("SELECT sku, name, brd, uni FROM par WHERE sku = ?", (other,)).fetchone()
        r = conn.execute("SELECT note, cre, dcre, (SELECT code FROM usr WHERE id = alt.cre) AS cre_code FROM alt "
                         "WHERE (a = ? AND b = ?) OR (a = ? AND b = ?)", (sku, other, other, sku)).fetchone()
        rows = _available(conn, other, loc_id)
        d = {"sku": other, "name": p["name"], "brd": p["brd"], "uni": p["uni"], "way": way,
             "way_name": "both ways" if way == "both" else f"{other} can go for {sku}, not the reverse",
             "note": r["note"], "cre_code": r["cre_code"], "dcre": r["dcre"], "stock": rows,
             "available": round(sum(x["available"] for x in rows), 3)}
        if loc_id:
            try:
                d["price"] = pricing.list_price(conn, other)
            except Exception:
                d["price"] = None
        out.append(d)
    out.sort(key=lambda x: (-x["available"], x["sku"]))
    return out


@router.get("/api/parts/{sku}/alternatives")
def get_alternatives(sku: str, loc_id: Optional[int] = None):
    conn = get_conn()
    try:
        real = resolve_sku(conn, sku)
        if not real:
            raise HTTPException(404, f"Part {sku} not found")
        return {"sku": real, "alternatives": listing(conn, real, loc_id)}
    finally:
        conn.close()


class AltIn(BaseModel):
    sku: str                     # the alternative
    both: bool = True            # False: only it for this part
    note: Optional[str] = None


def create(conn, a, body: AltIn, user_id):
    """Checks and writes one pair (used by the screen and the import). Returns
    'new', 'update' or 'same'."""
    b = resolve_sku(conn, (body.sku or "").strip())
    if not b:
        raise HTTPException(404, f"Part {body.sku} not found — create it first")
    if b == a:
        raise HTTPException(400, "A part is not an alternative to itself")
    note = (body.note or "").strip() or None
    two = 1 if body.both else 0
    same = conn.execute("SELECT * FROM alt WHERE a = ? AND b = ?", (a, b)).fetchone()
    rev = conn.execute("SELECT * FROM alt WHERE a = ? AND b = ?", (b, a)).fetchone()
    if rev and not same:
        # the pair exists the other way round (a goes for b): b for a as well = both ways
        if rev["ftwo"] and (note is None or note == rev["note"]):
            return "same"
        conn.execute("UPDATE alt SET ftwo = 1, note = COALESCE(?, note) WHERE id = ?", (note, rev["id"]))
        return "update"
    if same:
        if same["ftwo"] == two and (note is None or note == same["note"]):
            return "same"
        conn.execute("UPDATE alt SET ftwo = ?, note = COALESCE(?, note) WHERE id = ?", (two, note, same["id"]))
        return "update"
    conn.execute("INSERT INTO alt (a, b, ftwo, note, cre, dcre) VALUES (?, ?, ?, ?, ?, ?)",
                 (a, b, two, note, user_id, audit.now()))
    return "new"


def _track(conn, sku):
    return audit.track(conn, "alt", "a = ? OR b = ?", (sku, sku))


@router.post("/api/parts/{sku}/alternatives", status_code=201)
def add_alternative(sku: str, body: AltIn, request: Request):
    conn = get_conn()
    try:
        a = resolve_sku(conn, sku)
        if not a:
            raise HTTPException(404, f"Part {sku} not found")
        trk = _track(conn, a).start()
        create(conn, a, body, auth.me_id(request))
        conn.commit()
        trk.done()
        return {"sku": a, "alternatives": listing(conn, a)}
    finally:
        conn.close()


@router.delete("/api/parts/{sku}/alternatives/{other}")
def remove_alternative(sku: str, other: str):
    """Removes the pair both ways (it was a mistake, or they no longer fit)."""
    conn = get_conn()
    try:
        a, b = resolve_sku(conn, sku), resolve_sku(conn, other)
        if not a or not b:
            raise HTTPException(404, "Part not found")
        trk = _track(conn, a).start()
        n = conn.execute("DELETE FROM alt WHERE (a = ? AND b = ?) OR (a = ? AND b = ?)", (a, b, b, a)).rowcount
        if not n:
            raise HTTPException(404, f"{b} is not an alternative to {a}")
        conn.commit()
        trk.done()
        return {"sku": a, "alternatives": listing(conn, a)}
    finally:
        conn.close()


def offers(conn, sku, loc_id, qty):
    """For a sales line: when the part cannot cover qty at loc, the
    alternatives that have something available there."""
    here = _available(conn, sku, loc_id)
    avail = here[0]["available"] if here else 0
    if avail >= qty - 1e-9:
        return []
    return [x for x in listing(conn, sku, loc_id) if x["available"] > 1e-9]
