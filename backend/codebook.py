"""Freyja — the codebook (cod): code lists and their codes."""
import sqlite3
from datetime import date, datetime
from pathlib import Path
from typing import List, Optional

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel

import audit
import auth
import currency
import landed
import numbering
import units
from core import (ROOT, DB_PATH, FRONTEND_DIR, APP_VERSION, get_conn, backup_db, wildcard_to_sql,
                  integrity_to_http, check_code as _check_code, check_pct as _check_pct, resolve_sku,
                  REORDER_LOC_TYPES)

router = APIRouter()


# ═════════════════════════════ Codebook ═════════════════════════════

@router.get("/api/codes/{dom}")
def list_codes(dom: str, include_inactive: bool = False):
    """Code list of one domain (e.g. 'loc.type', 'res.res'), in display order.
    Labels come from the cod table, so editing them there changes the app."""
    conn = get_conn()
    try:
        sql = "SELECT code, name, des, sort, fact, flog, num, ref FROM cod WHERE dom = ?"
        if not include_inactive:
            sql += " AND fact = 1"
        rows = [dict(r) for r in conn.execute(sql + " ORDER BY sort, code", (dom,)).fetchall()]
        if dom == "par.brd":                       # brands carry their suppliers, shown by code
            codes = {r["id"]: r["code"] for r in conn.execute("SELECT id, code FROM trd")}
            for r in rows:
                b = conn.execute("SELECT sdef, ssec FROM cod WHERE dom = 'par.brd' AND code = ?", (r["code"],)).fetchone()
                r["sdef"] = codes.get(b["sdef"]) if b["sdef"] else None
                r["ssec"] = ", ".join(codes[int(x)] for x in (b["ssec"] or "").split(",")
                                      if x.strip().isdigit() and int(x) in codes) or None
        return rows
    finally:
        conn.close()



@router.get("/api/units")
def list_units():
    """The units of the list, each with what the software knows about it:
    a standard unit has a dimension and a fixed factor (1 kg = 1000 g), a pack
    unit (BOX, REEL...) has none — its size is typed per part x supplier."""
    conn = get_conn()
    try:
        out = []
        for r in conn.execute("SELECT code, name, num FROM cod WHERE dom = 'par.uni' AND fact = 1 ORDER BY sort, code"):
            s = units.std(r["code"])
            out.append({"code": r["code"], "name": r["name"], "dec": r["num"],
                        "dim": s[0] if s else None, "dim_name": units.DIM_NAMES.get(s[0]) if s else "pack",
                        "base": s[1] if s else None})
        return out
    finally:
        conn.close()


@router.get("/api/code-domains")
def code_domains():
    """The code lists the software holds, with how many codes each one has.
    The names come from cod itself (dom 'cod.dom'), so the codebook describes
    itself and a new list only has to be declared in one place."""
    conn = get_conn()
    try:
        labels = {r["code"]: dict(r) for r in conn.execute(
            "SELECT code, name, des, sort FROM cod WHERE dom = 'cod.dom'")}
        out = []
        for r in conn.execute(
                "SELECT dom, COUNT(*) AS n, SUM(flog) AS nlog FROM cod "
                "WHERE dom <> 'cod.dom' GROUP BY dom"):
            lab = labels.get(r["dom"], {})
            out.append({"dom": r["dom"],
                        "name": lab.get("name", r["dom"]),
                        "des": lab.get("des"),
                        "sort": lab.get("sort", 999),
                        "n": r["n"],
                        "flog": 1 if r["nlog"] else 0})   # a list the software acts on
        return sorted(out, key=lambda d: (d["sort"], d["dom"]))
    finally:
        conn.close()


class CodeIn(BaseModel):
    dom: Optional[str] = None
    code: Optional[str] = None
    name: Optional[str] = None
    des: Optional[str] = None
    sort: Optional[int] = None
    fact: Optional[int] = None
    num: Optional[float] = None
    ref: Optional[str] = None
    clear: List[str] = []              # attributes to empty: num / ref
    sdef: Optional[str] = None         # brands: default supplier code ('' = none)
    ssec: Optional[str] = None         # brands: other supplier codes, separated by ','




# Lists whose codes keep the case they are typed in (units: kg, m, u).
CODE_KEEP_CASE = {"par.uni"}


@router.post("/api/codes", status_code=201)
def create_code(body: CodeIn):
    """Add a code to a data list. Logic lists are fixed by the software."""
    dom = (body.dom or "").strip()
    code = (body.code or "").strip()
    if dom not in CODE_KEEP_CASE:
        code = code.upper()
    if not dom or not code:
        raise HTTPException(400, "A domain and a code are required")
    if len(code) > 20:
        raise HTTPException(400, "A code is at most 20 characters")
    conn = get_conn()
    try:
        known = conn.execute("SELECT MAX(flog) AS flog, COUNT(*) AS n FROM cod WHERE dom = ?", (dom,)).fetchone()
        trk = audit.track(conn, "cod", "dom = ? AND code = ?", (dom, code)).start()
        if not known["n"]:
            raise HTTPException(404, f"Unknown code list {dom}")
        if known["flog"]:
            raise HTTPException(400, f"{dom} is a list the software acts on — codes cannot be added")
        if conn.execute("SELECT 1 FROM cod WHERE dom = ? AND code = ?", (dom, code)).fetchone():
            raise HTTPException(409, f"{code} already exists in {dom}")
        num = units.check_decimals(body.num) if dom == "par.uni" else body.num
        sort = body.sort
        if sort is None:
            sort = (conn.execute("SELECT MAX(sort) FROM cod WHERE dom = ?", (dom,)).fetchone()[0] or 0) + 1
        conn.execute("INSERT INTO cod (dom, code, name, des, sort, fact, flog, num, ref) "
                     "VALUES (?, ?, ?, ?, ?, 1, 0, ?, ?)",
                     (dom, code, (body.name or "").strip() or code, (body.des or "").strip() or None, sort,
                      num, (body.ref or "").strip() or None))
        conn.commit()
        trk.done()
        return dict(conn.execute("SELECT code, name, des, sort, fact, flog, num, ref FROM cod "
                                 "WHERE dom = ? AND code = ?", (dom, code)).fetchone())
    finally:
        conn.close()


@router.patch("/api/codes/{dom}/{code}")
def update_code(dom: str, code: str, body: CodeIn):
    """Labels, order and the active flag are editable on every list, logic ones
    included — that is the point of the codebook. The code value itself is only
    editable on a data list, and only while nothing uses it."""
    conn = get_conn()
    try:
        row = conn.execute("SELECT flog FROM cod WHERE dom = ? AND code = ?", (dom, code)).fetchone()
        trk = audit.track(conn, "cod", "dom = ? AND code = ?", (dom, code)).start()
        if not row:
            raise HTTPException(404, f"{code} not found in {dom}")
        sets, vals = [], []
        new_code = (body.code or "").strip()
        if dom not in CODE_KEEP_CASE:
            new_code = new_code.upper()
        if new_code and new_code != code:
            if row["flog"]:
                raise HTTPException(400, "A logic code's value is fixed by the software — the label is editable")
            used = _code_usage(conn, dom, code)
            if used:
                raise HTTPException(400, f"{code} is used by {used} — retire it instead of renaming it")
            if conn.execute("SELECT 1 FROM cod WHERE dom = ? AND code = ?", (dom, new_code)).fetchone():
                raise HTTPException(409, f"{new_code} already exists in {dom}")
            sets.append("code = ?"); vals.append(new_code)
        if body.name is not None:
            if not body.name.strip():
                raise HTTPException(400, "A code needs a name")
            sets.append("name = ?"); vals.append(body.name.strip())
        if body.des is not None:
            sets.append("des = ?"); vals.append(body.des.strip() or None)
        if body.sort is not None:
            sets.append("sort = ?"); vals.append(body.sort)
        if body.fact is not None:
            sets.append("fact = ?"); vals.append(1 if body.fact else 0)
        if body.num is not None:
            sets.append("num = ?")
            vals.append(units.check_decimals(body.num) if dom == "par.uni" else body.num)
        if body.ref is not None:
            sets.append("ref = ?"); vals.append(body.ref.strip() or None)
        for f in body.clear:
            if f in ("num", "ref"):
                sets.append(f"{f} = NULL")
        if dom == "par.brd" and (body.sdef is not None or body.ssec is not None):
            import thirdparties
            cur = conn.execute("SELECT sdef, ssec FROM cod WHERE dom = 'par.brd' AND code = ?", (code,)).fetchone()
            d = (thirdparties.check_brand_suppliers(conn, [body.sdef]) or [None])[0] if body.sdef is not None \
                else cur["sdef"]
            others = thirdparties.check_brand_suppliers(conn, body.ssec.split(",")) if body.ssec is not None \
                else thirdparties._ids(cur["ssec"])
            others = [x for x in dict.fromkeys(others) if x != d]
            sets.append("sdef = ?"); vals.append(d)
            sets.append("ssec = ?"); vals.append(",".join(str(x) for x in others) or None)
        if sets:
            conn.execute(f"UPDATE cod SET {', '.join(sets)} WHERE dom = ? AND code = ?", (*vals, dom, code))
            conn.commit()
            trk.done()
        final = new_code or code
        conn.close()
        conn = None
        return next(r for r in list_codes(dom, True) if r["code"] == final)
    finally:
        if conn:
            conn.close()


# Where each data list is actually used, so a code in use is never pulled away
# from the rows that point at it.
CODE_USAGE = {
    "loc.type": ("loc", "type", "location(s)"),
    "inl.ctype": ("inl", "ctype", "invoice line(s)"),
    "par.brd": ("par", "brd", "part(s)"),
    "par.uni": ("par", "uni", "part(s)"),
    "par.spc": ("psp", "spc", "part spec(s)"),
    "vat.cls": ("par", "vcls", "part(s)"),
    "orl.fee": ("orl", "fee", "order line(s)"),
}


def _code_usage(conn, dom: str, code: str):
    spec = CODE_USAGE.get(dom)
    if not spec:
        return None
    table, col, label = spec
    n = conn.execute(f"SELECT COUNT(*) FROM {table} WHERE {col} = ?", (code,)).fetchone()[0]
    return f"{n} {label}" if n else None


@router.delete("/api/codes/{dom}/{code}")
def delete_code(dom: str, code: str):
    conn = get_conn()
    try:
        row = conn.execute("SELECT flog FROM cod WHERE dom = ? AND code = ?", (dom, code)).fetchone()
        trk = audit.track(conn, "cod", "dom = ? AND code = ?", (dom, code)).start()
        if not row:
            raise HTTPException(404, f"{code} not found in {dom}")
        if row["flog"]:
            raise HTTPException(400, "A logic code cannot be deleted — untick Active to retire it")
        used = _code_usage(conn, dom, code)
        if used:
            raise HTTPException(400, f"{code} is used by {used} — untick Active to retire it instead")
        conn.execute("DELETE FROM cod WHERE dom = ? AND code = ?", (dom, code))
        conn.commit()
        trk.done()
        return {"deleted": code, "dom": dom}
    finally:
        conn.close()
