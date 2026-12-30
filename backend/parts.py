"""Freyja — parts, their reorder rules, their stock."""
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
import partopts
import pricing
import units
from core import (ROOT, DB_PATH, FRONTEND_DIR, APP_VERSION, get_conn, backup_db, wildcard_to_sql,
                  integrity_to_http, check_code as _check_code, check_pct as _check_pct, resolve_sku,
                  REORDER_LOC_TYPES)

router = APIRouter()


# ═════════════════════════════ Parts ═════════════════════════════

# lprc: the part's own sales price (prc side S, FIX, every customer) valid today.
PART_COLS = ("sku, name, brd AS brand, des AS description, uni AS unit, "
             "sku2, lvl AS level, ctg AS category, vcls, afam, ptyp, dsrc, trk, kprt, kprc, kmake, mdl, opts, wmon, "
             "(SELECT x.price FROM prc x WHERE x.side = 'S' AND x.base = 'FIX' AND x.sku = par.sku AND x.trd IS NULL "
             " AND (x.dfrom IS NULL OR x.dfrom <= date('now')) AND (x.dto IS NULL OR x.dto >= date('now')) "
             " ORDER BY x.dfrom IS NULL, x.dfrom DESC, x.id DESC LIMIT 1) AS lprc")


@router.get("/api/parts/search")
def search_parts(
    sku: Optional[str] = Query(None),
    name: Optional[str] = Query(None),
    secsku: Optional[str] = Query(None),
    brand: Optional[str] = Query(None),
    limit: int = Query(100, ge=1, le=500),  # hardcoded for now; will move to the users table
    q: Optional[str] = Query(None),         # type-ahead: SKU, name, 2nd part number or brand at once
    made: bool = Query(False),              # type-ahead: only parts that are made (M, BM, K)
):
    """Look up parts by SKU, Name, 2nd Part Number, or Brand (wildcard '*'
    supported; plain text with no '*' is treated as a contains-search).
    Returns up to `limit` rows plus the true total match count."""
    if q is not None:
        return _typeahead(q, made, min(limit, 50))
    if sku:
        col, pattern = "sku", wildcard_to_sql(sku)
    elif name:
        col, pattern = "name", wildcard_to_sql(name)
    elif secsku:
        col, pattern = "sku2", wildcard_to_sql(secsku)
    elif brand:
        col, pattern = "brd", wildcard_to_sql(brand)
    else:
        raise HTTPException(400, "Provide sku, name, secsku, or brand to search on")

    conn = get_conn()
    try:
        total = conn.execute(
            f"SELECT COUNT(*) AS n FROM par WHERE {col} LIKE ? COLLATE NOCASE", (pattern,)
        ).fetchone()["n"]
        rows = conn.execute(
            f"SELECT sku, name, brd AS brand, des AS description, sku2, "
            f"(SELECT new FROM rpl WHERE old = par.sku AND dend IS NULL) AS replaced_by "
            f"FROM par WHERE {col} LIKE ? COLLATE NOCASE ORDER BY {col} LIMIT ?",
            (pattern, limit),
        ).fetchall()
        return {"total": total, "results": [dict(r) for r in rows]}
    finally:
        conn.close()




def _typeahead(q, made, limit):
    """The part fields' suggestions: what the typed text is found in (SKU, name, 2nd part number, brand),
    the SKUs starting with it first. '*' works as everywhere else."""
    text = q.strip()
    if not text:
        return {"total": 0, "results": []}
    pat = wildcard_to_sql(text)
    start = text.replace("*", "") + "%"
    where = "(sku LIKE ? OR name LIKE ? OR sku2 LIKE ? OR brd LIKE ?)"
    args = [pat, pat, pat, pat]
    if made:
        where += " AND UPPER(COALESCE(ptyp, 'B')) IN ('M', 'BM', 'K')"
    conn = get_conn()
    try:
        total = conn.execute(f"SELECT COUNT(*) FROM par WHERE {where}", args).fetchone()[0]
        rows = conn.execute(
            f"SELECT sku, name, brd AS brand, sku2, uni AS unit, ptyp FROM par WHERE {where} "
            "ORDER BY CASE WHEN sku = ? COLLATE NOCASE THEN 0 WHEN sku LIKE ? THEN 1 WHEN name LIKE ? THEN 2 ELSE 3 END, sku "
            "LIMIT ?", (*args, text, start, start, limit)).fetchall()
        return {"total": total, "results": [dict(r) for r in rows]}
    finally:
        conn.close()


@router.get("/api/parts/{sku}")
def get_part(sku: str):
    conn = get_conn()
    try:
        sku = resolve_sku(conn, sku) or sku
        row = conn.execute(f"SELECT {PART_COLS} FROM par WHERE sku = ?", (sku,)).fetchone()
        if not row:
            raise HTTPException(404, f"Part {sku} not found")
        return dict(row)
    finally:
        conn.close()


class PartUpdate(BaseModel):
    level: Optional[str] = None
    name: Optional[str] = None
    ctg: Optional[str] = None
    brd: Optional[str] = None
    des: Optional[str] = None
    sku2: Optional[str] = None
    uni: Optional[str] = None
    vcls: Optional[str] = None       # VAT class
    afam: Optional[str] = None       # account family (cod acc.fam); empty = the default of its part type
    ptyp: Optional[str] = None       # B bought / M made / BM both
    dsrc: Optional[str] = None       # BM: default source B / M
    trk: Optional[str] = None        # L lot / S serial number / '' none
    kprt: Optional[str] = None       # kit: printed K / KC / C
    kprc: Optional[str] = None       # kit: priced FLAT / SUM
    kmake: Optional[int] = None      # kit: made (a manufacturing order) instead of exploded on the order
    lprc: Optional[float] = None     # fixed list price
    wmon: Optional[int] = None       # warranty in months (0 = none)
    clear: List[str] = []            # fields to empty: lprc, wmon


class PartIn(PartUpdate):
    sku: str


# Part numbers are worked in capitals, so they are stored in capitals: that
# also makes them unique whatever case someone types.
def _norm_sku(sku: str) -> str:
    return (sku or "").strip().upper()


PART_EDITABLE = ("name", "ctg", "brd", "des", "sku2", "uni")



def _kit_fields(conn, ptyp, body, sku=None):
    """kprt / kprc / kmake: only a kit has them. A sales kit is never in stock."""
    if (ptyp or "").upper() != "K":
        return None, None, 0
    kprt = (body.kprt or "K").strip().upper()
    kprc = (body.kprc or "FLAT").strip().upper()
    if kprt not in ("K", "KC", "C"):
        raise HTTPException(400, "Kit printing is K (kit line), KC (kit and components) or C (components only)")
    if kprc not in ("FLAT", "SUM"):
        raise HTTPException(400, "Kit pricing is FLAT (flat rate) or SUM (sum of its lines)")
    kmake = 1 if body.kmake else 0
    if sku and not kmake and conn.execute("SELECT 1 FROM stk WHERE sku = ? AND qty <> 0", (sku,)).fetchone():
        raise HTTPException(400, f"{sku} has stock — a kit sold as its components is never in stock "
                                 "(tick 'made' if it is built and stocked)")
    return kprt, kprc, kmake


def _check_service(conn, ptyp, sku):
    if (ptyp or "").upper() == "S" and sku and conn.execute(
            "SELECT 1 FROM stk WHERE sku = ? AND qty <> 0", (sku,)).fetchone():
        raise HTTPException(400, f"{sku} has stock — a service is never in stock")


def _check_dsrc(ptyp, dsrc):
    if (ptyp or "").upper() != "BM":
        return None
    d = (dsrc or "B").strip().upper()
    if d not in ("B", "M"):
        raise HTTPException(400, "Default source is B (buy) or M (make)")
    return d



def _check_months(n):
    if not 0 <= n <= 1200:
        raise HTTPException(400, "The warranty is 0 to 1200 months (0 = none)")
    return n


def _check_brand(conn, brd):
    brd = (brd or "").strip().upper()
    if brd and not conn.execute("SELECT 1 FROM cod WHERE dom = 'par.brd' AND code = ? AND fact = 1",
                                (brd,)).fetchone():
        raise HTTPException(400, f"Unknown brand {brd} — add it in Parameters > Codes first")
    return brd or None


@router.post("/api/parts", status_code=201)
def create_part(body: PartIn):
    sku = _norm_sku(body.sku)
    if not sku:
        raise HTTPException(400, "A part number is required")
    if len(sku) > 40:
        raise HTTPException(400, "A part number is at most 40 characters")
    if not (body.name or "").strip():
        raise HTTPException(400, "A part name is required")
    conn = get_conn()
    try:
        if conn.execute("SELECT sku FROM par WHERE sku = ? COLLATE NOCASE", (sku,)).fetchone():
            raise HTTPException(409, f"Part {sku} already exists")
        with audit.track(conn, "par", "sku = ?", (sku,)):
            conn.execute(
                "INSERT INTO par (sku, name, ctg, brd, des, sku2, uni, lvl, vcls, ptyp, dsrc, trk, kprt, kprc, kmake) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (sku, body.name.strip(), (body.ctg or "").strip() or None, _check_brand(conn, body.brd),
                 (body.des or "").strip() or None, (body.sku2 or "").strip().upper() or None,
                 units.unit_code(conn, body.uni), (body.level or "").strip().upper() or None,
                 _check_code(conn, "vat.cls", body.vcls, "VAT class"),
                 _check_code(conn, "par.ptyp", body.ptyp, "part type"),
                 _check_dsrc(body.ptyp, body.dsrc), _check_code(conn, "par.trk", body.trk, "tracking"),
                 *_kit_fields(conn, body.ptyp, body)))
            if (body.afam or "").strip():
                conn.execute("UPDATE par SET afam = ? WHERE sku = ?", (_check_code(conn, "acc.fam", body.afam, "account family"), sku))
            if body.wmon is not None:
                conn.execute("UPDATE par SET wmon = ? WHERE sku = ?", (_check_months(body.wmon), sku))
            if body.lprc is not None:
                if body.lprc < 0:
                    raise HTTPException(400, "A list price cannot be negative")
                pricing.set_price(conn, "S", sku, None, body.lprc, currency.base_code(conn))
            conn.commit()
        return dict(conn.execute(f"SELECT {PART_COLS} FROM par WHERE sku = ?", (sku,)).fetchone())
    finally:
        conn.close()


@router.patch("/api/parts/{sku}")
def update_part(sku: str, body: PartUpdate):
    conn = get_conn()
    try:
        sku = resolve_sku(conn, sku) or sku
        if not conn.execute("SELECT 1 FROM par WHERE sku = ?", (sku,)).fetchone():
            raise HTTPException(404, f"Part {sku} not found")
        sets, vals = [], []
        if body.level is not None:
            sets.append("lvl = ?"); vals.append(body.level.strip().upper() or None)
        for f in PART_EDITABLE:
            v = getattr(body, f)
            if v is None:
                continue
            if f == "brd":
                sets.append("brd = ?"); vals.append(_check_brand(conn, v))
            elif f == "name":
                if not v.strip():
                    raise HTTPException(400, "A part name is required")
                sets.append("name = ?"); vals.append(v.strip())
            elif f == "sku2":
                sets.append("sku2 = ?"); vals.append(v.strip().upper() or None)
            elif f == "uni":
                new = units.unit_code(conn, v)
                old = conn.execute("SELECT uni FROM par WHERE sku = ?", (sku,)).fetchone()["uni"]
                if (new or "") != (old or ""):
                    # 100 u must never silently become 100 kg: once the part is on
                    # any document (order, movement, count), its stock unit is fixed.
                    used = units.used_on(conn, sku)
                    if used:
                        raise HTTPException(400, f"{sku} already has {used} in {old or 'its unit'} — "
                                                 "its stock unit cannot change any more")
                sets.append("uni = ?"); vals.append(new)
            else:
                sets.append(f"{f} = ?"); vals.append(v.strip() or None)
        if body.vcls is not None:
            sets.append("vcls = ?"); vals.append(_check_code(conn, "vat.cls", body.vcls, "VAT class"))
        if body.afam is not None:
            sets.append("afam = ?"); vals.append(_check_code(conn, "acc.fam", body.afam, "account family") if body.afam.strip() else None)
        if body.ptyp is not None:
            ptyp = _check_code(conn, "par.ptyp", body.ptyp, "part type")
            _check_service(conn, ptyp, sku)
            sets.append("ptyp = ?"); vals.append(ptyp)
            # The default source only means something for a part that is both.
            sets.append("dsrc = ?"); vals.append(_check_dsrc(ptyp, body.dsrc))
        if body.ptyp is not None or body.kprt is not None or body.kprc is not None or body.kmake is not None:
            cur = conn.execute("SELECT ptyp, kprt, kprc, kmake FROM par WHERE sku = ?", (sku,)).fetchone()
            t = ptyp if body.ptyp is not None else cur["ptyp"]
            merged = PartUpdate(kprt=body.kprt if body.kprt is not None else cur["kprt"],
                                kprc=body.kprc if body.kprc is not None else cur["kprc"],
                                kmake=body.kmake if body.kmake is not None else cur["kmake"])
            for c, v in zip(("kprt", "kprc", "kmake"), _kit_fields(conn, t, merged, sku)):
                sets.append(f"{c} = ?"); vals.append(v)
        if body.trk is not None:
            new_trk = _check_code(conn, "par.trk", body.trk, "tracking")
            if new_trk == "S" and conn.execute("SELECT 1 FROM stk WHERE sku = ? AND qty <> ROUND(qty)", (sku,)).fetchone():
                raise HTTPException(400, "Serial numbers are one per piece — this part has stock in fractions")
            sets.append("trk = ?"); vals.append(new_trk)
        if body.wmon is not None or "wmon" in body.clear:
            sets.append("wmon = ?"); vals.append(None if "wmon" in body.clear else _check_months(body.wmon))
        if body.lprc is not None or "lprc" in body.clear:
            if body.lprc is not None and body.lprc < 0:
                raise HTTPException(400, "A list price cannot be negative")
            # The list price is a line of the price table: a change is dated, the old price is kept.
            with audit.track(conn, "prc", "side = 'S' AND sku = ? AND trd IS NULL", (sku,)):
                pricing.set_price(conn, "S", sku, None, None if "lprc" in body.clear else body.lprc,
                                  currency.base_code(conn))
                conn.commit()
        if sets:
            with audit.track(conn, "par", "sku = ?", (sku,)):
                conn.execute(f"UPDATE par SET {', '.join(sets)} WHERE sku = ?", (*vals, sku))
                conn.commit()
        return dict(conn.execute(f"SELECT {PART_COLS} FROM par WHERE sku = ?", (sku,)).fetchone())
    finally:
        conn.close()


@router.delete("/api/parts/{sku}")
def delete_part(sku: str):
    """Only while the part has no history at all. Anything else would leave
    stock or documents pointing at nothing."""
    conn = get_conn()
    try:
        sku = resolve_sku(conn, sku) or sku
        if not conn.execute("SELECT 1 FROM par WHERE sku = ?", (sku,)).fetchone():
            raise HTTPException(404, f"Part {sku} not found")
        used = []
        n = conn.execute("SELECT COUNT(*) FROM rpl WHERE old = ? OR new = ?", (sku, sku)).fetchone()[0]
        if n:
            used.append(f"{n} replacement(s)")
        n = conn.execute("SELECT COUNT(*) FROM lsl WHERE sku = ?", (sku,)).fetchone()[0]
        if n:
            used.append(f"{n} lost sale(s)")
        n = conn.execute("SELECT (SELECT COUNT(*) FROM bom WHERE sku = ?) + (SELECT COUNT(*) FROM bml WHERE sku = ?)",
                         (sku, sku)).fetchone()[0]
        if n:
            used.append(f"{n} bill(s) of materials")
        n = conn.execute("SELECT (SELECT COUNT(*) FROM opl WHERE sku = ? OR old = ?) + (SELECT COUNT(*) FROM par WHERE mdl = ?)",
                         (sku, sku, sku)).fetchone()[0]
        if n:
            used.append(f"{n} option part(s) or build(s)")
        n = conn.execute("SELECT (SELECT COUNT(*) FROM wsl WHERE ? IN (sku, osku)) + (SELECT COUNT(*) FROM bfe WHERE ? IN (sku, part))", (sku, sku)).fetchone()[0]
        if n:
            used.append(f"{n} workshop line(s)")
        n = conn.execute("SELECT COUNT(*) FROM rtg WHERE sku = ?", (sku,)).fetchone()[0]
        if n:
            used.append(f"{n} routing(s)")
        n = conn.execute("SELECT COUNT(*) FROM orh WHERE type = 'MO' AND msku = ?", (sku,)).fetchone()[0]
        if n:
            used.append(f"{n} manufacturing order(s)")
        for table, label in (("stk", "stock row(s)"), ("mvl", "movement line(s)"),
                             ("orl", "order line(s)"), ("inl", "invoice line(s)")):
            n = conn.execute(f"SELECT COUNT(*) FROM {table} WHERE sku = ?", (sku,)).fetchone()[0]
            if n:
                used.append(f"{n} {label}")
        if used:
            raise HTTPException(400, f"{sku} has {', '.join(used)} — it cannot be deleted")
        with audit.track(conn, "par", "sku = ?", (sku,)), audit.track(conn, "psu", "sku = ?", (sku,)), \
                audit.track(conn, "res", "sku = ?", (sku,)), audit.track(conn, "prc", "sku = ?", (sku,)), \
                audit.track(conn, "alt", "a = ? OR b = ?", (sku, sku)), \
                audit.track(conn, "psp", "sku = ?", (sku,), key=("sku", "act", "spc")):
            for table in ("res", "psu", "prc", "psp"):
                conn.execute(f"DELETE FROM {table} WHERE sku = ?", (sku,))
            conn.execute("DELETE FROM alt WHERE a = ? OR b = ?", (sku, sku))
            partopts.wipe(conn, sku)
            conn.execute("DELETE FROM par WHERE sku = ?", (sku,))
            conn.commit()
        return {"deleted": sku}
    finally:
        conn.close()


# ═════════════════════════════ Reorder rules per part (res) ═════════════════════════════

# What par1 / par2 mean for each active rule — used for validation messages.
RULE_PAR_NAMES = {
    11: ("safety stock", None), 12: ("safety stock", None),
    21: ("safety stock", "reorder qty"), 22: ("safety stock", "reorder qty"),
    31: ("MIN", "MAX"), 32: ("MIN", "MAX"),
    40: ("interval (days)", "reorder qty"),
    60: ("buffer profile", "ADU"),
}


def _rules_of(conn, sku: str):
    """One row per own stock location (warehouse / plant), with its rule if any."""
    rows = conn.execute(
        f"""SELECT l.id AS loc_id, l.full AS loc_full, l.name AS loc_name, t.name AS own_name,
                   r.res, r.par1, r.par2, r.par3, r.par4, r.par5, r.par6, r.par7, r.par8, c.name AS rule_name
            FROM loc l JOIN trd t ON t.id = l.trd
            LEFT JOIN res r ON r.loc = l.id AND r.sku = ?
            LEFT JOIN cod c ON c.dom = 'res.res' AND c.code = CAST(r.res AS TEXT)
            WHERE instr(t.role, 'O') > 0 AND l.type IN ({','.join('?' * len(REORDER_LOC_TYPES))})
            ORDER BY t.code, l.full""", (sku, *REORDER_LOC_TYPES)).fetchall()
    return [dict(r) for r in rows]


@router.get("/api/parts/{sku}/rules")
def list_part_rules(sku: str):
    conn = get_conn()
    try:
        if not conn.execute("SELECT 1 FROM par WHERE sku = ?", (sku,)).fetchone():
            raise HTTPException(404, f"Part {sku} not found")
        return _rules_of(conn, sku)
    finally:
        conn.close()


class RuleIn(BaseModel):
    res: int
    par1: float = 0
    par2: float = 0
    par3: float = 0
    par4: float = 0
    par5: float = 0
    par6: float = 0
    par7: float = 0
    par8: float = 0


@router.put("/api/parts/{sku}/rules/{loc_id}")
def set_part_rule(sku: str, loc_id: int, body: RuleIn):
    """Create or replace the reorder rule of a part at one location."""
    pars = [body.par1, body.par2, body.par3, body.par4, body.par5, body.par6, body.par7, body.par8]
    if any(p < 0 for p in pars):
        raise HTTPException(400, "Parameters cannot be negative")
    p1, p2 = body.par1, body.par2
    if body.res in (21, 22, 40) and p2 <= 0:
        raise HTTPException(400, "Reorder qty (par2) must be more than 0")
    if body.res in (31, 32) and p2 <= p1:
        raise HTTPException(400, "MAX (par2) must be more than MIN (par1)")
    if body.res in (60, 61, 62):
        conn0 = get_conn()
        try:
            if p1 != int(p1) or not conn0.execute("SELECT 1 FROM ddp WHERE id = ?", (int(p1),)).fetchone():
                raise HTTPException(400, "Buffer profile: type the number of a profile from Parameters > DDMRP")
        finally:
            conn0.close()
    if body.res == 40 and p1 <= 0:
        raise HTTPException(400, "Interval in days (par1) must be more than 0")
    conn = get_conn()
    try:
        if not conn.execute("SELECT 1 FROM par WHERE sku = ?", (sku,)).fetchone():
            raise HTTPException(404, f"Part {sku} not found")
        ok = conn.execute("SELECT 1 FROM cod WHERE dom = 'res.res' AND code = ? AND fact = 1",
                          (str(body.res),)).fetchone()
        if not ok:
            raise HTTPException(400, f"Unknown or inactive rule code {body.res}")
        if not any(r["loc_id"] == loc_id for r in _rules_of(conn, sku)):
            raise HTTPException(400, "Rules can only be set on an own company's warehouse or plant")
        with audit.track(conn, "res", "sku = ? AND loc = ?", (sku, loc_id)):
            conn.execute(
                "INSERT INTO res (sku, loc, res, par1, par2, par3, par4, par5, par6, par7, par8) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT (sku, loc) DO UPDATE SET res = excluded.res, par1 = excluded.par1, par2 = excluded.par2, "
                "par3 = excluded.par3, par4 = excluded.par4, par5 = excluded.par5, par6 = excluded.par6, "
                "par7 = excluded.par7, par8 = excluded.par8",
                (sku, loc_id, body.res, *pars))
            conn.commit()
        return _rules_of(conn, sku)
    finally:
        conn.close()


@router.delete("/api/parts/{sku}/rules/{loc_id}")
def delete_part_rule(sku: str, loc_id: int):
    conn = get_conn()
    try:
        with audit.track(conn, "res", "sku = ? AND loc = ?", (sku, loc_id)):
            conn.execute("DELETE FROM res WHERE sku = ? AND loc = ?", (sku, loc_id))
            conn.commit()
        return _rules_of(conn, sku)
    finally:
        conn.close()


# ═════════════════════════════ Stock ═════════════════════════════

@router.get("/api/stock/{sku}")
def get_stock(sku: str):
    """Stock rows (one per bin) for a part, with owner and location.
    tval (total value) is computed here, never stored. `holder` is the third
    party the location belongs to — differs from the owner for stock sitting
    at a supplier / customer (consignment, deported stock)."""
    conn = get_conn()
    try:
        if not conn.execute("SELECT 1 FROM par WHERE sku = ?", (sku,)).fetchone():
            raise HTTPException(404, f"Part {sku} not found")
        rows = conn.execute(
            """
            SELECT
                o.code AS own_code, o.name AS own_name,
                l.id AS loc_id, l.code AS loc_code, l.full AS loc_full, l.name AS loc_name,
                l.type AS loc_type, h.code AS holder_code, h.name AS holder_name,
                l.cur AS currency,
                s.qty, s.val, (s.qty * s.val) AS tval, s.bin, s.dti, s.dto, s.sts,
                -- Age is measured from dti (date this batch was received);
                -- falls back to dto only if dti was never set.
                COALESCE(s.dti, s.dto) AS last_activity,
                CAST(julianday('now') - julianday(COALESCE(s.dti, s.dto)) AS INTEGER) AS age_days
            FROM stk s
            JOIN trd o ON o.id = s.own
            JOIN loc l ON l.id = s.loc
            JOIN trd h ON h.id = l.trd
            WHERE s.sku = ?
            ORDER BY o.code, l.full
            """,
            (sku,),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()
