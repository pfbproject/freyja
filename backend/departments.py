"""Freyja — departments (Parameters > Departments).

A flat list per own company (own empty = shared by all): Parts, Workshop,
Manufacturing… Every document header and line carries one, for the analytics
and the finance exports. Nobody has to type it:

  * a user has a home department (usr.dep);
  * a header takes its creator's (an MO made for a sales line: that line's; a
    sub-MO: its parent's; a picking list: its order's);
  * a line takes its header's (a picking line: its sales line's);
  * a movement line takes the one of the order line it moves, an invoice line
    the one of its order / movement line.

That is done by the database itself (triggers in schema.sql), so a document
made by any program gets one. People change it on a header — "apply to the
lines" carries it to the lines that still had the old one — or on one line.

Per own company, a department can be made required (trd.dreq): an order is
then not confirmed / sent / released without one on the header and every line.
"""
from typing import List, Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

import audit
from core import get_conn

router = APIRouter()

# Documents with a department: header table -> (line table, line -> header column, label)
HEADS = {"orh": ("orl", "orh", "order"), "mvh": ("mvl", "mvh", "movement"), "inh": ("inl", "inh", "invoice"),
         "rnt": (None, None, "rental")}
LINES = {"orl": "orh", "mvl": "mvh", "inl": "inh"}


def resolve(conn, code, own_id=None):
    """The id of an active department by its code, usable for this own company (None for '')."""
    c = (code or "").strip().upper()
    if not c:
        return None
    rows = conn.execute("SELECT id, own FROM dep WHERE code = ? AND fact = 1 AND (own IS NULL OR own = ?) "
                        "ORDER BY own IS NULL", (c, own_id or -1)).fetchall()
    if not rows:
        raise HTTPException(400, f"Unknown or inactive department {c}" + (" for this company" if own_id else ""))
    return rows[0]["id"]


def _own_of(conn, table, row_id):
    if table == "orh":
        r = conn.execute("SELECT own FROM orh WHERE id = ?", (row_id,)).fetchone()
    elif table == "mvh":
        r = conn.execute("SELECT COALESCE((SELECT own FROM orh WHERE id = mvh.mor), "
                         "(SELECT trd FROM loc WHERE id = mvh.loc)) FROM mvh WHERE id = ?", (row_id,)).fetchone()
    elif table == "inh":
        r = conn.execute("SELECT COALESCE(own, (SELECT own FROM orh WHERE id = inh.orh)) FROM inh WHERE id = ?",
                         (row_id,)).fetchone()
    elif table == "rnt":
        r = conn.execute("SELECT own FROM rnt WHERE id = ?", (row_id,)).fetchone()
    else:
        r = None
    return r[0] if r else None


def required(conn, own_id) -> bool:
    r = conn.execute("SELECT dreq FROM trd WHERE id = ?", (own_id,)).fetchone() if own_id else None
    return bool(r and r["dreq"])


def check_order(conn, orh_id, what):
    """Before an order is confirmed / sent / released: its company requires departments -> header and
    every part / fee line must have one."""
    h = conn.execute("SELECT id, num, own, dep FROM orh WHERE id = ?", (orh_id,)).fetchone()
    if not h or not required(conn, h["own"]):
        return
    if not h["dep"]:
        raise HTTPException(400, f"{what}: a department is required on {h['num']} — pick one on the header")
    miss = [r["line"] for r in conn.execute("SELECT line FROM orl WHERE orh = ? AND dep IS NULL AND ltyp IN ('P','F','K') "
                                            "ORDER BY line", (orh_id,))]
    if miss:
        raise HTTPException(400, f"{what}: a department is required on every line — missing on line(s) "
                                 + ", ".join(str(x) for x in miss[:12]))


# ═════════════════════════════ The list ═════════════════════════════

def _list(conn):
    deps = [dict(r) for r in conn.execute(
        "SELECT d.*, t.code AS own_code, "
        "(SELECT COUNT(*) FROM usr WHERE dep = d.id) + (SELECT COUNT(*) FROM orh WHERE dep = d.id) "
        "+ (SELECT COUNT(*) FROM mvh WHERE dep = d.id) + (SELECT COUNT(*) FROM inh WHERE dep = d.id) AS used "
        "FROM dep d LEFT JOIN trd t ON t.id = d.own ORDER BY t.code IS NOT NULL, t.code, d.code")]
    comps = [dict(r) for r in conn.execute(
        "SELECT id, code, name, dreq FROM trd WHERE role LIKE '%O%' ORDER BY code")]
    return {"deps": deps, "companies": comps}


@router.get("/api/departments")
def list_departments():
    conn = get_conn()
    try:
        return _list(conn)
    finally:
        conn.close()


class DepIn(BaseModel):
    id: Optional[int] = None
    own: Optional[str] = None          # own company code; empty = every company
    code: str
    name: str
    fact: int = 1
    note: Optional[str] = None


class CompIn(BaseModel):
    code: str
    dreq: int = 0


class DepsIn(BaseModel):
    deps: List[DepIn]
    companies: List[CompIn] = []


@router.put("/api/departments")
def save_departments(body: DepsIn):
    """The whole list at once. A department left out is deleted when nothing uses it — else set it inactive."""
    conn = get_conn()
    try:
        seen, keep = set(), []
        with audit.track(conn, "dep", key=("code",)):
            for n, d in enumerate(body.deps, start=1):
                code = (d.code or "").strip().upper()
                if not code or not (d.name or "").strip():
                    raise HTTPException(400, f"Department {n}: a code and a name")
                if len(code) > 20:
                    raise HTTPException(400, f"Department {code}: a code is at most 20 characters")
                own = None
                if (d.own or "").strip():
                    o = conn.execute("SELECT id, role FROM trd WHERE code = ? COLLATE NOCASE", (d.own.strip(),)).fetchone()
                    if not o or "O" not in (o["role"] or ""):
                        raise HTTPException(400, f"Department {code}: {d.own} is not one of your own companies")
                    own = o["id"]
                if (own, code) in seen or (None, code) in seen or (own is None and any(c == code for _, c in seen)):
                    raise HTTPException(400, f"Department {code} is twice in the list")
                seen.add((own, code))
                vals = (own, code, d.name.strip(), 1 if d.fact else 0, (d.note or "").strip() or None)
                if d.id and conn.execute("SELECT 1 FROM dep WHERE id = ?", (d.id,)).fetchone():
                    conn.execute("UPDATE dep SET own = ?, code = ?, name = ?, fact = ?, note = ? WHERE id = ?", (*vals, d.id))
                    keep.append(d.id)
                else:
                    keep.append(conn.execute("INSERT INTO dep (own, code, name, fact, note) VALUES (?, ?, ?, ?, ?)",
                                             vals).lastrowid)
            gone = conn.execute(f"SELECT id, code FROM dep WHERE id NOT IN ({','.join('?' * len(keep))})", keep).fetchall() \
                if keep else conn.execute("SELECT id, code FROM dep").fetchall()
            for r in gone:
                used = any(conn.execute(f"SELECT 1 FROM {t} WHERE dep = ? LIMIT 1", (r["id"],)).fetchone()
                           for t in ("usr", "orh", "orl", "mvh", "mvl", "inh", "inl", "rnt"))
                if used:
                    raise HTTPException(400, f"Department {r['code']} is used — set it inactive instead")
                conn.execute("DELETE FROM dep WHERE id = ?", (r["id"],))
        with audit.track(conn, "trd", "role LIKE '%O%'", key=("code",)):
            for c in body.companies:
                conn.execute("UPDATE trd SET dreq = ? WHERE code = ? COLLATE NOCASE AND role LIKE '%O%'",
                             (1 if c.dreq else 0, c.code.strip()))
        conn.commit()
        return _list(conn)
    finally:
        conn.close()


# ═════════════════════════════ Changing it on a document ═════════════════════════════

class AssignIn(BaseModel):
    doc: str                           # orh / mvh / inh / rnt (header) or orl / mvl / inl (one line)
    id: int
    dep: Optional[str] = None          # department code; '' = none
    lines: bool = True                 # header: the lines that had the header's old department follow


@router.post("/api/departments/assign")
def assign(body: AssignIn, request: Request):
    import auth
    conn = get_conn()
    try:
        t = body.doc
        if t in HEADS:
            own = _own_of(conn, t, body.id)
            lt, fk, label = HEADS[t]
        elif t in LINES:
            head = conn.execute(f"SELECT {LINES[t]} FROM {t} WHERE id = ?", (body.id,)).fetchone()
            if not head:
                raise HTTPException(404, "Line not found")
            own = _own_of(conn, LINES[t], head[0])
            label = "line"
        else:
            raise HTTPException(400, "doc is orh, mvh, inh, rnt, orl, mvl or inl")
        dom = {"orh": "SAL", "orl": "SAL", "mvh": "MOV", "mvl": "MOV", "inh": "INV", "inl": "INV", "rnt": "MFG"}[t]
        if t in ("orh", "orl"):
            typ = conn.execute("SELECT type FROM orh WHERE id = ?",
                               (body.id if t == "orh" else conn.execute("SELECT orh FROM orl WHERE id = ?",
                                                                        (body.id,)).fetchone()[0],)).fetchone()
            dom = {"PO": "PO", "MO": "MFG", "PK": "DEL"}.get(typ["type"] if typ else "", "SAL")
        if not auth.can(request, dom, 2):
            raise HTTPException(403, "Changing the department needs level 2 on this kind of document")
        row = conn.execute(f"SELECT dep FROM {t} WHERE id = ?", (body.id,)).fetchone()
        if not row:
            raise HTTPException(404, f"{label.capitalize()} not found")
        new = resolve(conn, body.dep, own)
        if new is None and required(conn, own):
            raise HTTPException(400, "A department is required for this company")
        old = row["dep"]
        with audit.track(conn, t, "id = ?", (body.id,)):
            conn.execute(f"UPDATE {t} SET dep = ? WHERE id = ?", (new, body.id))
        n = 0
        if t in HEADS and body.lines and HEADS[t][0]:
            lt, fk, _ = HEADS[t]
            with audit.track(conn, lt, f"{fk} = ?", (body.id,)):
                n = conn.execute(f"UPDATE {lt} SET dep = ? WHERE {fk} = ? AND (dep IS NULL OR dep IS ?)",
                                 (new, body.id, old)).rowcount
        conn.commit()
        code = conn.execute("SELECT code FROM dep WHERE id = ?", (new,)).fetchone() if new else None
        return {"dep": new, "dep_code": code["code"] if code else None, "lines": n}
    finally:
        conn.close()


@router.get("/api/departments/for")
def deps_for(own: Optional[str] = None):
    """The active departments a document of this own company can take (pickers)."""
    conn = get_conn()
    try:
        oid = None
        if own:
            o = conn.execute("SELECT id FROM trd WHERE code = ? COLLATE NOCASE OR CAST(id AS TEXT) = ?", (own, own)).fetchone()
            oid = o["id"] if o else None
        return [dict(r) for r in conn.execute(
            "SELECT id, code, name, own FROM dep WHERE fact = 1 AND (own IS NULL OR own = ?) ORDER BY code", (oid or -1,))]
    finally:
        conn.close()
