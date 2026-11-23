"""Freyja — reading the change log (Parameters > Admin, and the
History tabs of a part and a third party). Writing it is audit.py's job."""
from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

import audit
from audit_labels import TABLES
from core import get_conn

router = APIRouter()

COLS = """l.id, l.dcre, u.code AS usr, l.tbl, l.rec, l.fld, l.lab, l.old, l.new, l.act, l.sku, l.tpy"""


@router.get("/api/log")
def list_log(dfrom: Optional[str] = None, dto: Optional[str] = None, usr: Optional[str] = None,
             tbl: Optional[str] = None, rec: Optional[str] = None, fld: Optional[str] = None,
             sku: Optional[str] = None, tpy: Optional[str] = None, limit: int = 500, offset: int = 0):
    """Newest first. dfrom / dto are dates (YYYY-MM-DD, both included, in UTC);
    rec and fld accept * as a wildcard."""
    sql = f"SELECT {COLS} FROM log l LEFT JOIN usr u ON u.id = l.usr WHERE 1 = 1"
    p = []
    if dfrom:
        sql += " AND l.dcre >= ?"; p.append(dfrom[:10])
    if dto:
        sql += " AND l.dcre < date(?, '+1 day')"; p.append(dto[:10])
    if usr:
        sql += " AND u.code = ? COLLATE NOCASE"; p.append(usr.strip())
    if tbl:
        sql += " AND l.tbl = ?"; p.append(tbl.strip().lower())
    for col, v in (("rec", rec), ("fld", fld)):
        if v and v.strip():
            v = v.strip()
            if "*" in v:
                sql += f" AND l.{col} LIKE ? ESCAPE '\\'"
                p.append(v.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_").replace("*", "%"))
            else:
                sql += f" AND l.{col} = ? COLLATE NOCASE"; p.append(v)
    if sku:
        sql += " AND l.sku = ? COLLATE NOCASE"; p.append(sku.strip())
    if tpy:
        sql += " AND l.tpy = ? COLLATE NOCASE"; p.append(tpy.strip())
    limit = max(1, min(limit, 5000))
    sql += " ORDER BY l.id DESC LIMIT ? OFFSET ?"
    p += [limit + 1, max(0, offset)]
    conn = get_conn()
    try:
        rows = [dict(r) for r in conn.execute(sql, p)]
    finally:
        conn.close()
    more = len(rows) > limit
    rows = rows[:limit]
    for r in rows:
        r["tbl_name"] = TABLES.get(r["tbl"], r["tbl"])
    return {"lines": rows, "more": more}


@router.get("/api/log/tables")
def log_tables():
    """The tables the log holds lines for, with their names."""
    conn = get_conn()
    try:
        have = [r[0] for r in conn.execute("SELECT DISTINCT tbl FROM log ORDER BY tbl")]
    finally:
        conn.close()
    return [{"code": t, "name": TABLES.get(t, t)} for t in have]


class LogSettingsIn(BaseModel):
    days: Optional[int] = None          # empty = keep forever


@router.get("/api/log/settings")
def get_log_settings():
    conn = get_conn()
    try:
        r = conn.execute("SELECT val FROM cfg WHERE key = 'log.days'").fetchone()
        n = conn.execute("SELECT COUNT(*), MIN(dcre) FROM log").fetchone()
    finally:
        conn.close()
    days = int(r[0]) if r and r[0] not in (None, "") else None
    return {"days": days, "lines": n[0], "oldest": n[1]}


@router.put("/api/log/settings")
def save_log_settings(body: LogSettingsIn):
    if body.days is not None and not 1 <= body.days <= 36500:
        raise HTTPException(400, "Keep the log between 1 and 36500 days — or leave it empty to keep it forever")
    conn = get_conn()
    try:
        with audit.track(conn, "cfg", "key = 'log.days'"):
            conn.execute("INSERT INTO cfg (key, val) VALUES ('log.days', ?) "
                         "ON CONFLICT(key) DO UPDATE SET val = excluded.val",
                         ("" if body.days is None else str(body.days),))
            conn.commit()
        removed = audit.purge(conn)
    finally:
        conn.close()
    out = get_log_settings()
    out["removed"] = removed
    return out
