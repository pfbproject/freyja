"""Freyja — part replacements ("replaced by", superseded).

Part A is replaced by part B: A is not deleted, it stops being bought and
points to B. Nothing jumps on its own — opening A shows A (its stock, its
history) with "Replaced by B" and a link; B shows "Replaces A".

  one-way (1)   B can be delivered for A, not the other way (B is better)
  two-way (2)   A and B are interchangeable

A chain A -> B -> C always leads to the current part (C). A replacement is
never erased: undoing it (typed by mistake) closes it (dend) and it stays in
the history, and every change is in the change log.

What it changes elsewhere:
  * reorder     never proposes buying a replaced part. Two-way all along the
                chain: its stock, on order and customer orders count on the
                current part. One-way: only what its own stock cannot cover
                of its customer orders moves to the current part.
  * sales       a line for A is kept as the customer asked; the screen offers
                the current part (switch or not)
  * search      a replaced part is marked "replaced by B"
  * reports     every part column set has "Replaced by"
"""
from datetime import date
from typing import Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

import audit
import auth
from core import get_conn, resolve_sku, Day

router = APIRouter()

TYPES = {"1": "one-way", "2": "two-way"}


def active_of(conn, sku):
    return conn.execute("SELECT r.*, u.code AS cre_code, p.name AS new_name FROM rpl r "
                        "LEFT JOIN usr u ON u.id = r.cre JOIN par p ON p.sku = r.new "
                        "WHERE r.old = ? AND r.dend IS NULL", (sku,)).fetchone()


def forward(conn, sku, limit=50):
    """[(sku, typ of the link that leads to it)] from sku to the current part."""
    out, seen, cur = [], {sku}, sku
    for _ in range(limit):
        r = conn.execute("SELECT new, typ FROM rpl WHERE old = ? AND dend IS NULL", (cur,)).fetchone()
        if not r or r["new"] in seen:
            break
        out.append((r["new"], r["typ"]))
        seen.add(r["new"])
        cur = r["new"]
    return out


def current_map(conn):
    """{replaced sku: (current sku, True when every link on the way is two-way)}."""
    links = {r["old"]: (r["new"], r["typ"]) for r in conn.execute("SELECT old, new, typ FROM rpl WHERE dend IS NULL")}
    out = {}
    for old in links:
        cur, two, seen = old, True, {old}
        while cur in links and links[cur][0] not in seen:
            nxt, typ = links[cur]
            two = two and typ == "2"
            seen.add(nxt)
            cur = nxt
        if cur != old:
            out[old] = (cur, two)
    return out


def _row(conn, r):
    d = dict(r)
    d["typ_name"] = TYPES.get(d["typ"], d["typ"])
    for k, col in (("cre_code", "cre"), ("end_code", "uend")):
        if k not in d and d.get(col):
            u = conn.execute("SELECT code FROM usr WHERE id = ?", (d[col],)).fetchone()
            d[k] = u[0] if u else None
    return d


@router.get("/api/parts/{sku}/replacements")
def replacements_of(sku: str):
    conn = get_conn()
    try:
        real = resolve_sku(conn, sku)
        if not real:
            raise HTTPException(404, f"Part {sku} not found")
        act = active_of(conn, real)
        chain = forward(conn, real)
        names = {r["sku"]: r["name"] for r in conn.execute(
            f"SELECT sku, name FROM par WHERE sku IN ({','.join('?' * (len(chain) + 1))})",
            [real] + [c[0] for c in chain])}
        replaces = [_row(conn, r) for r in conn.execute(
            "SELECT r.*, p.name AS old_name, u.code AS cre_code FROM rpl r JOIN par p ON p.sku = r.old "
            "LEFT JOIN usr u ON u.id = r.cre WHERE r.new = ? AND r.dend IS NULL ORDER BY r.dfrom", (real,))]
        history = [_row(conn, r) for r in conn.execute(
            "SELECT r.*, a.name AS old_name, b.name AS new_name, u.code AS cre_code, e.code AS end_code "
            "FROM rpl r JOIN par a ON a.sku = r.old JOIN par b ON b.sku = r.new "
            "LEFT JOIN usr u ON u.id = r.cre LEFT JOIN usr e ON e.id = r.uend "
            "WHERE r.old = ? OR r.new = ? ORDER BY r.id DESC", (real, real))]
        rule = conn.execute("SELECT COUNT(*) FROM res WHERE sku = ?", (real,)).fetchone()[0]
        return {"sku": real,
                "replaced_by": _row(conn, act) if act else None,
                "current": chain[-1][0] if chain else real,
                "current_name": names.get(chain[-1][0]) if chain else None,
                "chain": [{"sku": real, "name": names.get(real), "typ": None}] +
                         [{"sku": s, "name": names.get(s), "typ": t, "typ_name": TYPES.get(t)} for s, t in chain],
                "replaces": replaces, "history": history,
                "rules_unused": rule if act else 0}
    finally:
        conn.close()


class ReplacementIn(BaseModel):
    new: str
    typ: str = "1"
    dfrom: Optional[Day] = None
    rsn: Optional[str] = None


def create(conn, old, body: ReplacementIn, user_id):
    """Checks and writes one replacement (used by the screen and the import)."""
    new = resolve_sku(conn, (body.new or "").strip())
    if not new:
        raise HTTPException(404, f"Part {body.new} not found — create it first")
    if new == old:
        raise HTTPException(400, "A part cannot replace itself")
    typ = str(body.typ or "1").strip()
    if typ not in TYPES:
        raise HTTPException(400, "Type is 1 (one-way) or 2 (two-way)")
    # No loop: B (or what replaces B) must not lead back to A.
    if old in [s for s, _ in forward(conn, new)]:
        raise HTTPException(400, f"{new} is already replaced (directly or down the chain) by {old} — that would loop")
    try:
        dfrom = date.fromisoformat((body.dfrom or date.today().isoformat())[:10]).isoformat()
    except ValueError:
        raise HTTPException(400, "Date: YYYY-MM-DD")
    act = active_of(conn, old)
    if act and act["new"] == new and act["typ"] == typ:
        return False
    if act:                                       # replaced by another one now: the old link is closed, kept
        conn.execute("UPDATE rpl SET dend = ?, uend = ? WHERE id = ?", (audit.now(), user_id, act["id"]))
    conn.execute("INSERT INTO rpl (old, new, typ, dfrom, rsn, cre, dcre) VALUES (?, ?, ?, ?, ?, ?, ?)",
                 (old, new, typ, dfrom, (body.rsn or "").strip() or None, user_id, audit.now()))
    return True


@router.post("/api/parts/{sku}/replacements", status_code=201)
def add_replacement(sku: str, body: ReplacementIn, request: Request):
    conn = get_conn()
    try:
        old = resolve_sku(conn, sku)
        if not old:
            raise HTTPException(404, f"Part {sku} not found")
        trk = audit.track(conn, "rpl", "old = ?", (old,)).start()
        create(conn, old, body, auth.me_id(request))
        conn.commit()
        trk.done()
    finally:
        conn.close()
    return replacements_of(old)


class UndoIn(BaseModel):
    rsn: Optional[str] = None


@router.post("/api/parts/{sku}/replacements/undo")
def undo_replacement(sku: str, body: UndoIn, request: Request):
    """Typed by mistake: the replacement is closed, not erased."""
    conn = get_conn()
    try:
        old = resolve_sku(conn, sku)
        act = active_of(conn, old) if old else None
        if not act:
            raise HTTPException(400, f"{sku} is not replaced")
        trk = audit.track(conn, "rpl", "id = ?", (act["id"],)).start()
        note = (body.rsn or "").strip()
        conn.execute("UPDATE rpl SET dend = ?, uend = ?, rsn = CASE WHEN ? <> '' THEN "
                     "COALESCE(rsn || ' — ', '') || 'undone: ' || ? ELSE rsn END WHERE id = ?",
                     (audit.now(), auth.me_id(request), note, note, act["id"]))
        conn.commit()
        trk.done()
    finally:
        conn.close()
    return replacements_of(old)


# ─── reorder: the replaced parts' figures moved to their current part ───

def fold_for_reorder(conn, stk, it, qto, dem):
    """Mutates the reorder's dictionaries, keyed (sku, loc):
    two-way chains -> stock, in transit, on order and demand of the replaced
    part are added to the current part; one-way -> only the demand its own
    stock (+ in transit + on order) cannot cover. The replaced part itself is
    then left out: the reorder never proposes buying it."""
    cmap = current_map(conn)
    if not cmap:
        return cmap
    locs = {k[1] for d in (stk, it, qto, dem) for k in d}
    for old, (cur, two) in cmap.items():
        for loc in locs:
            ko, kc = (old, loc), (cur, loc)
            s_o = stk.get(ko)
            q_o = qto.get(ko)
            d_o = dem.get(ko)
            if two:
                if s_o:
                    c = stk.setdefault(kc, {"qty": 0, "val": s_o["val"], "last_in": None})
                    c["qty"] = round(c["qty"] + s_o["qty"], 3)
                if it.get(ko):
                    it[kc] = round(it.get(kc, 0) + it[ko], 3)
                if q_o:
                    c = qto.setdefault(kc, {"qto": 0, "qdraft": 0, "dnext": None})
                    c["qto"] = round((c["qto"] or 0) + (q_o["qto"] or 0), 3)
                    c["qdraft"] = round((c["qdraft"] or 0) + (q_o["qdraft"] or 0), 3)
                    if q_o["dnext"] and (not c["dnext"] or q_o["dnext"] < c["dnext"]):
                        c["dnext"] = q_o["dnext"]
                if d_o:
                    c = dem.setdefault(kc, {"qty": 0.0, "orders": [], "dfirst": None})
                    c["qty"] = round(c["qty"] + d_o["qty"], 3)
                    c["orders"] += [f"{n} ({old})" for n in d_o["orders"] if n not in c["orders"]]
                    if d_o["dfirst"] and (not c["dfirst"] or d_o["dfirst"] < c["dfirst"]):
                        c["dfirst"] = d_o["dfirst"]
            elif d_o:
                cover = (s_o["qty"] if s_o else 0) + it.get(ko, 0) + ((q_o["qto"] or 0) + (q_o["qdraft"] or 0) if q_o else 0)
                left = round(d_o["qty"] - cover, 3)
                if left > 1e-9:
                    c = dem.setdefault(kc, {"qty": 0.0, "orders": [], "dfirst": None})
                    c["qty"] = round(c["qty"] + left, 3)
                    c["orders"] += [f"{n} ({old})" for n in d_o["orders"]]
                    if d_o["dfirst"] and (not c["dfirst"] or d_o["dfirst"] < c["dfirst"]):
                        c["dfirst"] = d_o["dfirst"]
            for d in (stk, it, qto, dem):
                d.pop(ko, None)
    return cmap
