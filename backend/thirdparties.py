"""Freyja — third parties, their locations, the suppliers of a brand."""
import sqlite3
from datetime import date, datetime
from pathlib import Path
from typing import List, Optional

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict
from core import begin_write

import lookalike
import partyspec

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


# ═════════════════════════════ Brand suppliers ═════════════════════════════


def _ids(txt):
    return [int(x) for x in (txt or "").split(",") if x.strip().isdigit()]


def brand_suppliers_of(conn, brd):
    """(default supplier id or None, [other supplier ids]) of a brand code."""
    r = conn.execute("SELECT sdef, ssec FROM cod WHERE dom = 'par.brd' AND code = ?", (brd,)).fetchone()
    return (r["sdef"], _ids(r["ssec"])) if r else (None, [])


def _save_brand(conn, brd, sdef, others):
    others = [x for x in dict.fromkeys(others) if x != sdef]
    with audit.track(conn, "cod", "dom = 'par.brd' AND code = ?", (brd,)):
        conn.execute("UPDATE cod SET sdef = ?, ssec = ? WHERE dom = 'par.brd' AND code = ?",
                     (sdef, ",".join(str(x) for x in others) or None, brd))


def check_brand_suppliers(conn, codes: List[str]) -> List[int]:
    """Third party codes -> ids, each one an existing supplier (role S)."""
    out = []
    for c in codes:
        c = c.strip()
        if not c:
            continue
        t = conn.execute("SELECT id, role FROM trd WHERE code = ?", (c,)).fetchone()
        if not t:
            raise HTTPException(400, f"Unknown third party {c}")
        if "S" not in (t["role"] or ""):
            raise HTTPException(400, f"{c} is not a supplier — tick the Supplier role first")
        out.append(t["id"])
    return out


@router.get("/api/third-parties/{code}/brands")
def list_brand_suppliers(code: str):
    """The brands one supplier carries — the grid on the third party screen."""
    conn = get_conn()
    try:
        t = conn.execute("SELECT id FROM trd WHERE code = ?", (code,)).fetchone()
        if not t:
            raise HTTPException(404, f"Third party {code} not found")
        out = []
        for c in conn.execute("SELECT code, name, sdef, ssec FROM cod WHERE dom = 'par.brd' ORDER BY sort, code"):
            if c["sdef"] == t["id"] or t["id"] in _ids(c["ssec"]):
                out.append({"brd": c["code"], "brd_name": c["name"], "fdef": 1 if c["sdef"] == t["id"] else 0})
        return out
    finally:
        conn.close()


@router.get("/api/brands/{brd}/suppliers")
def list_suppliers_of_brand(brd: str):
    """The other way round: who sells this brand, the default first."""
    conn = get_conn()
    try:
        d, others = brand_suppliers_of(conn, brd.upper())
        out = []
        for i, fdef in [(d, 1)] * (d is not None) + [(x, 0) for x in others]:
            t = conn.execute("SELECT code, name, fact FROM trd WHERE id = ?", (i,)).fetchone()
            if t:
                out.append({"fdef": fdef, "trd_code": t["code"], "trd_name": t["name"], "fact": t["fact"]})
        return out
    finally:
        conn.close()


class BrandSupplierIn(BaseModel):
    brd: str = ""
    fdef: int = 0


@router.post("/api/third-parties/{code}/brands", status_code=201)
def add_brand_supplier(code: str, body: BrandSupplierIn):
    """This supplier carries a brand: as its default supplier, or as another one."""
    conn = begin_write(get_conn())
    try:
        if not conn.execute("SELECT 1 FROM trd WHERE code = ?", (code,)).fetchone():
            raise HTTPException(404, f"Third party {code} not found")
        [tid] = check_brand_suppliers(conn, [code])
        brd = (body.brd or "").strip().upper()
        if not conn.execute("SELECT 1 FROM cod WHERE dom = 'par.brd' AND code = ?", (brd,)).fetchone():
            raise HTTPException(400, f"Unknown brand {brd}")
        d, others = brand_suppliers_of(conn, brd)
        if d == tid or tid in others:
            raise HTTPException(409, f"{code} is already listed for {brd}")
        if body.fdef:
            _save_brand(conn, brd, tid, ([d] if d else []) + others)     # the old default stays as another supplier
        else:
            _save_brand(conn, brd, d, others + [tid])
        conn.commit()
        return list_brand_suppliers(code)
    finally:
        conn.close()


@router.patch("/api/third-parties/{code}/brands/{brd}")
def update_brand_supplier(code: str, brd: str, body: BrandSupplierIn):
    """Make this supplier the brand's default (fdef 1), or just another supplier (fdef 0)."""
    conn = begin_write(get_conn())
    try:
        [tid] = check_brand_suppliers(conn, [code])
        brd = brd.upper()
        d, others = brand_suppliers_of(conn, brd)
        if d != tid and tid not in others:
            raise HTTPException(404, f"{code} is not listed for {brd}")
        if body.fdef and d != tid:
            _save_brand(conn, brd, tid, ([d] if d else []) + others)
        elif not body.fdef and d == tid:
            _save_brand(conn, brd, None, [tid] + others)
        conn.commit()
        return list_brand_suppliers(code)
    finally:
        conn.close()


@router.delete("/api/third-parties/{code}/brands/{brd}")
def delete_brand_supplier(code: str, brd: str):
    conn = begin_write(get_conn())
    try:
        t = conn.execute("SELECT id FROM trd WHERE code = ?", (code,)).fetchone()
        if not t:
            raise HTTPException(404, f"Third party {code} not found")
        brd = brd.upper()
        d, others = brand_suppliers_of(conn, brd)
        _save_brand(conn, brd, None if d == t["id"] else d, [x for x in others if x != t["id"]])
        conn.commit()
        return list_brand_suppliers(code)
    finally:
        conn.close()


def resolve_supplier(conn, sku: str, loc_id=None):
    """Who we buy this part from, without storing the answer anywhere:
      1. a supplier set on the part itself — someone decided it for this part
      2. else the brand's default supplier (on the brand code)
    Returns the row with 'source' saying where the answer came from, so the
    screen can show 'from brand ACME' rather than a supplier out of nowhere."""
    r = conn.execute(
        "SELECT t.id, t.code, t.name FROM psu p JOIN trd t ON t.id = p.trd "
        "WHERE p.sku = ? AND t.fact = 1 ORDER BY p.fdef DESC, p.id LIMIT 1", (sku,)).fetchone()
    if r:
        return {"id": r["id"], "code": r["code"], "name": r["name"], "source": "part", "brd": None}
    par = conn.execute("SELECT brd FROM par WHERE sku = ?", (sku,)).fetchone()
    brd = par["brd"] if par else None
    if not brd:
        return None
    r = conn.execute(
        "SELECT t.id, t.code, t.name FROM cod c JOIN trd t ON t.id = c.sdef "
        "WHERE c.dom = 'par.brd' AND c.code = ? AND t.fact = 1", (brd,)).fetchone()
    if r:
        return {"id": r["id"], "code": r["code"], "name": r["name"], "source": "brand", "brd": brd}
    return None


@router.get("/api/parts/{sku}/supplier")
def part_supplier(sku: str, loc_id: Optional[int] = None):
    """The supplier the part would actually be ordered from right now."""
    conn = get_conn()
    try:
        return resolve_supplier(conn, sku.upper(), loc_id) or {"source": "none"}
    finally:
        conn.close()



# ═════════════════════════════ Third parties + locations ═════════════════════════════

# Role letters, in the order they are stored (cod dom 'trd.role'):
# O own company · C customer · S supplier · M subcontractor · T carrier & services · P prospect
ROLE_ORDER = "OCSMTP"
TRD_COLS = ("id, code, name, role, lead, mail, coef, minv, fact, vreg, vatn, disc, cmon, pday, "
            "COALESCE(cst, 'G') AS cst, cstr, cstd, " + ", ".join(f[0] for f in partyspec.TRD_FIELDS) +
            ", logo IS NOT NULL AS has_logo, (SELECT m.code FROM trd m WHERE m.id = trd.mrg) AS mrg_code")
LOC_COLS = "id, code, full, name, type, cur, fpick, " + ", ".join(f[0] for f in partyspec.LOC_FIELDS)
CTC_COLS = "id, " + ", ".join(f[0] for f in partyspec.CTC_FIELDS)


def norm_role(value: Optional[str]) -> str:
    """'sc', 'S,C', 'CS' -> 'CS'. Refuses unknown letters and an empty result."""
    letters = {ch for ch in (value or "").upper() if ch.isalpha()}
    unknown = letters - set(ROLE_ORDER)
    if unknown:
        raise HTTPException(400, f"Unknown role letter(s) {''.join(sorted(unknown))} — allowed: {ROLE_ORDER}")
    role = "".join(ch for ch in ROLE_ORDER if ch in letters)
    if not role:
        raise HTTPException(400, "A third party needs at least one role")
    return role


def _load_third_party(conn, code: str):
    trd = conn.execute(f"SELECT {TRD_COLS} FROM trd WHERE code = ?", (code,)).fetchone()
    if not trd:
        raise HTTPException(404, f"Third party {code} not found")
    locs = conn.execute(f"SELECT {LOC_COLS} FROM loc WHERE trd = ? ORDER BY code", (trd["id"],)).fetchall()
    ctcs = conn.execute(f"SELECT {CTC_COLS} FROM ctc WHERE trd = ? ORDER BY fdef DESC, fact DESC, name",
                        (trd["id"],)).fetchall()
    return {**dict(trd), "locations": [dict(l) for l in locs], "contacts": [dict(c) for c in ctcs]}


# ───────── codes: customers CU-00001, suppliers SU-00001 (Parameters > General > Document numbers)

def counter_for(role: str):
    """Which counter gives the code: none for an own company (free code),
    customers and prospects share one (a prospect keeps its code when it
    becomes a customer), suppliers, subcontractors and carriers the other."""
    role = role or ""
    if "O" in role:
        return None
    if "C" in role or "P" in role:
        return "TC"
    if any(r in role for r in "SMT"):
        return "TS"
    return None


@router.get("/api/third-parties/next-code")
def next_code(role: str = ""):
    """The code a new third party with these roles would get — shown on the
    form, handed out only when it is saved (an abandoned form uses nothing)."""
    conn = get_conn()
    try:
        c = counter_for(norm_role(role)) if role else None
        return {"counter": c, "code": numbering.peek(conn, c) if c else None}
    finally:
        conn.close()


def extra_values(conn, fields, data: dict, where=""):
    """{column: clean value} for the spec fields present in data (the rest of
    the body), refusing names nobody knows so a typo never passes silently."""
    out = {}
    for k, v in (data or {}).items():
        f = partyspec.field(fields, k)
        if not f:
            raise HTTPException(400, f"{where}unknown field '{k}'")
        out[k] = partyspec.clean(conn, f, v, where)
    return out


def _default_of_type(conn, loc_id):
    """One default location per type and third party: ticking one unticks the others."""
    r = conn.execute("SELECT trd, type FROM loc WHERE id = ?", (loc_id,)).fetchone()
    conn.execute("UPDATE loc SET fdef = 0 WHERE trd = ? AND type = ? AND id <> ?", (r["trd"], r["type"], loc_id))


@router.get("/api/third-party-fields")
def third_party_fields():
    """What the third party screen draws: the fields, their tab, their choices."""
    conn = get_conn()
    try:
        trd = partyspec.spec_json(conn, partyspec.TRD_FIELDS)
        # the basics that live in their own columns, placed in their tab
        for key, label, kind, tab, extra, after in partyspec.CORE_FIELDS:
            f = partyspec.spec_json(conn, [(key, label, kind, tab, extra)])[0]
            f["core"] = True
            pos = next((i + 1 for i, x in enumerate(trd) if x["key"] == after), None)
            if pos is None:
                pos = next((i for i, x in enumerate(trd) if x["tab"] == tab), len(trd))
            trd.insert(pos, f)
        return {"tabs": [{"code": c, "name": n} for c, n in partyspec.TRD_TABS],
                "trd": trd,
                "loc": partyspec.spec_json(conn, partyspec.LOC_FIELDS),
                "ctc": partyspec.spec_json(conn, partyspec.CTC_FIELDS)}
    finally:
        conn.close()


def _check_loc_type(conn, loc_type: str):
    ok = conn.execute(
        "SELECT 1 FROM cod WHERE dom = 'loc.type' AND code = ? AND fact = 1", (loc_type,)
    ).fetchone()
    if not ok:
        raise HTTPException(400, f"Unknown or inactive location type '{loc_type}'")


@router.get("/api/third-parties")
def list_third_parties(role: Optional[str] = Query(None, description="one role letter: O, C, S, M, T or P"),
                       include_inactive: bool = False):
    """Active third parties by default: an inactive one stays in its old documents
    but must not turn up in a picker for a new one."""
    conn = get_conn()
    try:
        sql, params = f"SELECT {TRD_COLS} FROM trd WHERE 1 = 1", []
        if not include_inactive:
            sql += " AND fact = 1"
        if role:
            role = role.upper()
            if len(role) != 1 or role not in ROLE_ORDER:
                raise HTTPException(400, f"Unknown role {role} — use one of {ROLE_ORDER}")
            sql += " AND instr(role, ?) > 0"
            params.append(role)
        return [dict(r) for r in conn.execute(sql + " ORDER BY name", params).fetchall()]
    finally:
        conn.close()


@router.get("/api/third-parties/search")
def search_third_parties(q: str = Query(...)):
    """Find third parties by code or name (wildcard '*' supported)."""
    pattern = wildcard_to_sql(q)
    conn = get_conn()
    try:
        rows = conn.execute(
            f"SELECT {TRD_COLS} FROM trd WHERE code LIKE ? COLLATE NOCASE OR name LIKE ? COLLATE NOCASE "
            "ORDER BY name LIMIT 50",
            (pattern, pattern),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


@router.get("/api/third-parties/lookalikes")
def lookalikes(name: Optional[str] = None, vatn: Optional[str] = None, mail: Optional[str] = None,
               iban: Optional[str] = None, exclude: Optional[str] = None):
    """Third parties that look like the one being typed (5.1): similar name, same VAT number, email domain, IBAN."""
    conn = get_conn()
    try:
        ex = conn.execute("SELECT id FROM trd WHERE code = ?", (exclude,)).fetchone() if exclude else None
        return lookalike.find(conn, name, vatn, mail, iban, exclude=ex["id"] if ex else None)
    finally:
        conn.close()


def check_duplicates(conn, name, vatn, mail, iban, exclude=None, confirmed=False):
    """On save: the same VAT number is refused; the same name / email domain / IBAN needs a confirmation."""
    found = lookalike.find(conn, name, vatn, mail, iban, exclude=exclude, fuzzy=False)
    strong = [f for f in found if f["strong"]]
    if strong:
        f = strong[0]
        raise HTTPException(409, f"VAT number {vatn} is already on {f['code']} — {f['name']} ({_roles_txt(f['role'])}). "
                                 f"Open it and tick the role you need instead of creating it twice.")
    if found and not confirmed:
        raise HTTPException(409, "LOOKALIKE: this looks like " + "; ".join(
            f"{f['code']} — {f['name']} ({_roles_txt(f['role'])}{', inactive' if not f['fact'] else ''}: {', '.join(f['why'])})"
            for f in found[:5]) + ". Open it and tick the role you need — or confirm it is another company.")


ROLE_NAMES = {"O": "own company", "C": "customer", "S": "supplier", "M": "subcontractor", "T": "carrier", "P": "prospect"}


def _roles_txt(role):
    return ", ".join(ROLE_NAMES.get(c, c) for c in role or "")


@router.get("/api/third-parties/{code}")
def get_third_party(code: str):
    conn = get_conn()
    try:
        return _load_third_party(conn, code)
    finally:
        conn.close()


class LocationIn(BaseModel):
    model_config = ConfigDict(extra="allow")      # + the address fields (partyspec.LOC_FIELDS)
    code: str
    name: str
    type: str = "WH"
    cur: Optional[str] = None


class ThirdPartyCreate(BaseModel):
    model_config = ConfigDict(extra="allow")      # + every field of partyspec.TRD_FIELDS
    code: Optional[str] = None     # empty = from the counter of its roles
    name: str
    role: str = ""
    lead: Optional[int] = None
    mail: Optional[str] = None
    coef: Optional[float] = None
    minv: Optional[float] = None
    vreg: Optional[str] = None
    vatn: Optional[str] = None
    disc: Optional[float] = None
    cmon: Optional[int] = None
    pday: Optional[int] = None
    locations: List[LocationIn] = []
    not_duplicate: bool = False    # 5.1: confirmed — another company despite the same name / email domain / IBAN


@router.post("/api/third-parties", status_code=201)
def create_third_party(body: ThirdPartyCreate):
    """Create a third party with its locations in one go. The code is locked
    forever once created — it's part of every location's full code."""
    code, name = (body.code or "").strip(), body.name.strip()
    if not name:
        raise HTTPException(400, "Name is required")
    role = norm_role(body.role)
    counter = counter_for(role)
    if not code and not counter:
        raise HTTPException(400, "Code is required (an own company has no counter: type its code)")
    lcodes = [l.code.strip() for l in body.locations]
    if any(not c for c in lcodes):
        raise HTTPException(400, "Every location needs a code")
    if len(lcodes) != len(set(lcodes)):
        raise HTTPException(400, "Duplicate location codes")

    conn = begin_write(get_conn())
    try:
        ex = body.model_extra or {}
        check_duplicates(conn, name, body.vatn, body.mail, ex.get("iban"), confirmed=body.not_duplicate)
        if not code:
            code = numbering.next_number(conn, counter)     # handed out now, at save
        trk = audit.party(conn, code).start()
        if conn.execute("SELECT 1 FROM trd WHERE code = ?", (code,)).fetchone():
            raise HTTPException(409, f"Third party code {code} already exists")
        for l in body.locations:
            _check_loc_type(conn, l.type)
        more = extra_values(conn, partyspec.TRD_FIELDS, body.model_extra)
        if body.pday is not None and "pter" not in more:
            more["pter"] = partyspec.ensure_term(conn, body.pday)       # payment days -> payment terms
        body.pday = None
        try:
            cur = conn.execute(
                "INSERT INTO trd (code, name, role, lead, mail, coef, minv, vreg, vatn, disc, cmon, pday) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (code, name, role, body.lead, (body.mail or "").strip() or None, body.coef, body.minv,
                 _check_code(conn, "trd.vreg", body.vreg, "VAT regime"), (body.vatn or "").strip() or None,
                 _check_pct(body.disc), body.cmon, body.pday),
            )
            trd_id = cur.lastrowid
            if more:
                conn.execute(f"UPDATE trd SET {', '.join(k + ' = ?' for k in more)} WHERE id = ?",
                             (*more.values(), trd_id))
            if more.get("ctry") and not body.vreg and "O" not in role:
                v = partyspec.propose_vreg(conn, more["ctry"])
                if v:
                    conn.execute("UPDATE trd SET vreg = ? WHERE id = ?", (v, trd_id))
            for l in body.locations:
                adr = extra_values(conn, partyspec.LOC_FIELDS, l.model_extra, f"Location {l.code}: ")
                lid = conn.execute(
                    "INSERT INTO loc (trd, code, full, name, type, cur) VALUES (?, ?, ?, ?, ?, ?)",
                    (trd_id, l.code.strip(), code + l.code.strip(), l.name.strip() or l.code.strip(),
                     l.type, currency.check(conn, l.cur, f"Location {l.code}: currency")),
                ).lastrowid
                if adr:
                    conn.execute(f"UPDATE loc SET {', '.join(k + ' = ?' for k in adr)} WHERE id = ?", (*adr.values(), lid))
                    if adr.get("fdef"):
                        _default_of_type(conn, lid)
            conn.commit()
            trk.done()
        except sqlite3.IntegrityError as e:
            conn.rollback()
            raise integrity_to_http(e)
        try:
            import files
            files.ensure_folder("TRD", code)        # its documents folder, named by its code
        except OSError:
            pass
        return _load_third_party(conn, code)
    finally:
        conn.close()


class ThirdPartyUpdate(BaseModel):
    model_config = ConfigDict(extra="allow")      # + every field of partyspec.TRD_FIELDS
    name: Optional[str] = None
    role: Optional[str] = None
    lead: Optional[int] = None
    mail: Optional[str] = None
    coef: Optional[float] = None
    minv: Optional[float] = None
    fact: Optional[int] = None      # 1 active · 0 blocked for new documents
    vreg: Optional[str] = None      # VAT regime DOM / EU / EXP
    vatn: Optional[str] = None      # VAT number
    disc: Optional[float] = None    # customer default discount %
    cmon: Optional[int] = None      # supplier coefficient window, months
    pday: Optional[int] = None      # customer payment terms, days
    clear: List[str] = []           # fields to set back to empty (lead / mail / coef / minv / vatn / disc / cmon)


@router.patch("/api/third-parties/{code}")
def update_third_party(code: str, body: ThirdPartyUpdate):
    """Edit name, roles, lead time, email, coefficient. The code never changes."""
    conn = begin_write(get_conn())
    try:
        current = _load_third_party(conn, code)
        trk = audit.party(conn, code).start()
        sets, vals = [], []
        if body.name is not None:
            if not body.name.strip():
                raise HTTPException(400, "Name is required")
            sets.append("name = ?"); vals.append(body.name.strip())
        if body.role is not None:
            role = norm_role(body.role)
            sets.append("role = ?"); vals.append(role)
            if "O" in current["role"] and "O" not in role:
                owned = conn.execute("SELECT COUNT(*) FROM stk WHERE own = ?", (current["id"],)).fetchone()[0]
                if owned:
                    raise HTTPException(400, f"Still owns {owned} stock rows — cannot remove the own-company role (O)")
        if (body.vatn or "").strip():              # 5.1: a VAT number belongs to one third party
            check_duplicates(conn, None, body.vatn, None, None, exclude=current["id"], confirmed=True)
        if body.pday is not None:                  # payment days -> payment terms (N30…)
            sets.append("pter = ?"); vals.append(partyspec.ensure_term(conn, body.pday))
            body.pday = None
        for f in ("lead", "mail", "coef", "minv", "vatn", "cmon", "pday"):
            v = getattr(body, f)
            if v is not None:
                sets.append(f"{f} = ?"); vals.append(v.strip() or None if isinstance(v, str) else v)
        if body.disc is not None:
            sets.append("disc = ?"); vals.append(_check_pct(body.disc))
        if body.vreg is not None:
            sets.append("vreg = ?"); vals.append(_check_code(conn, "trd.vreg", body.vreg, "VAT regime"))
        more = extra_values(conn, partyspec.TRD_FIELDS, body.model_extra)
        for k, v in more.items():
            sets.append(f"{k} = ?"); vals.append(v)
        if more.get("ctry") and body.vreg is None and "O" not in current["role"]:
            v = partyspec.propose_vreg(conn, more["ctry"])     # the country decides the VAT regime
            if v:
                sets.append("vreg = ?"); vals.append(v)
        for f in body.clear:
            if f in ("lead", "mail", "coef", "minv", "vatn", "disc", "cmon", "pday") or partyspec.field(partyspec.TRD_FIELDS, f):
                sets.append(f"{f} = NULL")
        if body.fact is not None:
            sets.append("fact = ?"); vals.append(1 if body.fact else 0)
        if sets:
            conn.execute(f"UPDATE trd SET {', '.join(sets)} WHERE id = ?", (*vals, current["id"]))
            conn.commit()
            trk.done()
        return _load_third_party(conn, code)
    finally:
        conn.close()


@router.post("/api/third-parties/{code}/locations", status_code=201)
def add_location(code: str, body: LocationIn):
    lcode = body.code.strip()
    if not lcode:
        raise HTTPException(400, "Location code is required")
    conn = begin_write(get_conn())
    try:
        trd = _load_third_party(conn, code)
        _check_loc_type(conn, body.type)
        adr = extra_values(conn, partyspec.LOC_FIELDS, body.model_extra, f"Location {lcode}: ")
        try:
            lid = conn.execute(
                "INSERT INTO loc (trd, code, full, name, type, cur) VALUES (?, ?, ?, ?, ?, ?)",
                (trd["id"], lcode, code + lcode, body.name.strip() or lcode, body.type,
                 currency.check(conn, body.cur)),
            ).lastrowid
            if adr:
                conn.execute(f"UPDATE loc SET {', '.join(k + ' = ?' for k in adr)} WHERE id = ?", (*adr.values(), lid))
                if adr.get("fdef"):
                    _default_of_type(conn, lid)
            conn.commit()
        except sqlite3.IntegrityError as e:
            raise integrity_to_http(e)
        return _load_third_party(conn, code)
    finally:
        conn.close()


# What would stop a third party from being deleted (checked in this order).
TRD_USED_BY = [
    ("psu", "SELECT COUNT(*) FROM psu WHERE trd = ?", "part-supplier links"),
    ("prc", "SELECT COUNT(*) FROM prc WHERE trd = ?", "prices"),
    ("cod", "SELECT COUNT(*) FROM cod WHERE dom = 'par.brd' AND (sdef = ? OR ',' || COALESCE(ssec, '') || ',' LIKE '%,' || ? || ',%')", "brands"),
    ("orh", "SELECT COUNT(*) FROM orh WHERE trd = ? OR own = ?", "orders"),
    ("mvh", "SELECT COUNT(*) FROM mvh WHERE trd = ?", "stock movements"),
    ("inh", "SELECT COUNT(*) FROM inh WHERE trd = ?", "invoices"),
    ("stk", "SELECT COUNT(*) FROM stk WHERE own = ?", "stock rows"),
    ("loc", "SELECT COUNT(*) FROM stk s JOIN loc l ON l.id = s.loc WHERE l.trd = ?", "stock at its locations"),
    ("orl", "SELECT COUNT(*) FROM orl o JOIN loc l ON l.id = o.loc WHERE l.trd = ?", "order lines to its locations"),
    ("res", "SELECT COUNT(*) FROM res r JOIN loc l ON l.id = r.loc WHERE l.trd = ?", "reorder rules at its locations"),
]


@router.delete("/api/third-parties/{code}")
def delete_third_party(code: str):
    """Delete a third party and its locations — only while nothing references it.
    Once it has been used, set it inactive instead (fact = 0): its history stays
    readable and it disappears from the pickers for new documents."""
    conn = begin_write(get_conn())
    try:
        t = _load_third_party(conn, code)
        trk = audit.party(conn, code).start()
        used = []
        for _, sql, label in TRD_USED_BY:
            n = conn.execute(sql, (t["id"],) * sql.count("?")).fetchone()[0]
            if n:
                used.append(f"{n} {label}")
        if used:
            raise HTTPException(400, f"{code} is used by {', '.join(used)} — set it inactive instead of deleting it")
        for (lid,) in conn.execute("SELECT id FROM loc WHERE trd = ?", (t["id"],)).fetchall():
            auth.drop_location(conn, lid)
        conn.execute("DELETE FROM loc WHERE trd = ?", (t["id"],))
        conn.execute("DELETE FROM ctc WHERE trd = ?", (t["id"],))
        conn.execute("DELETE FROM trd WHERE id = ?", (t["id"],))
        conn.commit()
        trk.done()
        return {"deleted": code}
    finally:
        conn.close()


class LocationUpdate(BaseModel):
    model_config = ConfigDict(extra="allow")      # + the address fields (partyspec.LOC_FIELDS)
    name: Optional[str] = None
    type: Optional[str] = None
    cur: Optional[str] = None
    fpick: Optional[bool] = None        # own warehouse / plant delivers through picking lists


@router.patch("/api/third-parties/{code}/locations/{lcode}")
def update_location(code: str, lcode: str, body: LocationUpdate):
    """Edit a location's name, type or currency. Its code is not editable."""
    conn = begin_write(get_conn())
    try:
        trd = _load_third_party(conn, code)
        trk = audit.party(conn, code).start()
        loc = next((l for l in trd["locations"] if l["code"] == lcode), None)
        if not loc:
            raise HTTPException(404, f"Location {lcode} not found for {code}")
        if body.name is not None and body.name.strip():
            conn.execute("UPDATE loc SET name = ? WHERE id = ?", (body.name.strip(), loc["id"]))
        if body.type is not None:
            _check_loc_type(conn, body.type)
            conn.execute("UPDATE loc SET type = ? WHERE id = ?", (body.type, loc["id"]))
        if body.cur is not None:
            conn.execute("UPDATE loc SET cur = ? WHERE id = ?", (currency.check(conn, body.cur), loc["id"]))
        adr = extra_values(conn, partyspec.LOC_FIELDS, body.model_extra, f"Location {lcode}: ")
        if adr:
            conn.execute(f"UPDATE loc SET {', '.join(k + ' = ?' for k in adr)} WHERE id = ?", (*adr.values(), loc["id"]))
            if adr.get("fdef"):
                _default_of_type(conn, loc["id"])
        if body.fpick is not None:
            if body.fpick:
                from core import REORDER_LOC_TYPES
                if "O" not in (trd["role"] or ""):
                    raise HTTPException(400, "Picking is for the warehouses of your own companies")
                typ = conn.execute("SELECT type FROM loc WHERE id = ?", (loc["id"],)).fetchone()["type"]
                if typ not in REORDER_LOC_TYPES:
                    raise HTTPException(400, "Picking is for a warehouse or a plant")
            elif conn.execute("SELECT 1 FROM orh WHERE type = 'PK' AND loc = ? AND stat IN ('OPEN','POSTING')", (loc["id"],)).fetchone():
                raise HTTPException(400, f"{loc['full']} has open picking lists — finish or cancel them first")
            conn.execute("UPDATE loc SET fpick = ? WHERE id = ?", (1 if body.fpick else 0, loc["id"]))
        conn.commit()
        trk.done()
        return _load_third_party(conn, code)
    finally:
        conn.close()



@router.get("/api/locations-tree")
def locations_tree(request: Request):
    """Own companies with their stock locations nested underneath — powers
    the Stock Reordering location picker. Only the locations the signed-in
    person is attached to."""
    conn = get_conn()
    ok = auth.allowed_locs(auth.user_of(request))
    try:
        rows = conn.execute(
            "SELECT t.code AS trd_code, t.name AS trd_name, l.id, l.code, l.full, l.name "
            "FROM trd t JOIN loc l ON l.trd = t.id "
            f"WHERE instr(t.role, 'O') > 0 AND t.fact = 1 AND l.type IN ({','.join('?' * len(REORDER_LOC_TYPES))}) "
            "ORDER BY t.code, l.full",
            REORDER_LOC_TYPES,
        ).fetchall()
        tree: dict = {}
        for r in rows:
            if ok is not None and r["id"] not in ok:
                continue
            entry = tree.setdefault(r["trd_code"], {"code": r["trd_code"], "name": r["trd_name"], "locations": []})
            entry["locations"].append({"id": r["id"], "code": r["code"], "full": r["full"], "name": r["name"]})
        return list(tree.values())
    finally:
        conn.close()


# ═════════════════════════════ Contacts ═════════════════════════════

class ContactIn(BaseModel):
    model_config = ConfigDict(extra="allow")      # every field of partyspec.CTC_FIELDS


def _contact_values(conn, data, partial):
    vals = extra_values(conn, partyspec.CTC_FIELDS, data, "Contact: ")
    if not partial and not vals.get("name"):
        raise HTTPException(400, "Contact: Name is required")
    if "name" in vals and not vals["name"]:
        raise HTTPException(400, "Contact: Name is required")
    for k in ("fdef", "fact"):
        if k in vals and vals[k] is None:
            vals[k] = 0
    return vals


def _one_main(conn, trd_id, ctc_id):
    conn.execute("UPDATE ctc SET fdef = 0 WHERE trd = ? AND id <> ?", (trd_id, ctc_id))


@router.post("/api/third-parties/{code}/contacts", status_code=201)
def add_contact(code: str, body: ContactIn):
    conn = begin_write(get_conn())
    try:
        t = _load_third_party(conn, code)
        trk = audit.party(conn, code).start()
        vals = _contact_values(conn, body.model_extra, partial=False)
        vals.setdefault("fact", 1)
        cid = conn.execute(f"INSERT INTO ctc (trd, {', '.join(vals)}) VALUES (?, {', '.join('?' * len(vals))})",
                           (t["id"], *vals.values())).lastrowid
        if vals.get("fdef"):
            _one_main(conn, t["id"], cid)
        conn.commit()
        trk.done()
        return _load_third_party(conn, code)
    finally:
        conn.close()


def _contact(conn, ctc_id):
    r = conn.execute("SELECT c.id, c.trd, t.code FROM ctc c JOIN trd t ON t.id = c.trd WHERE c.id = ?", (ctc_id,)).fetchone()
    if not r:
        raise HTTPException(404, "Contact not found")
    return r


@router.patch("/api/contacts/{ctc_id}")
def update_contact(ctc_id: int, body: ContactIn):
    conn = begin_write(get_conn())
    try:
        r = _contact(conn, ctc_id)
        trk = audit.party(conn, r["code"]).start()
        vals = _contact_values(conn, body.model_extra, partial=True)
        if vals:
            conn.execute(f"UPDATE ctc SET {', '.join(k + ' = ?' for k in vals)} WHERE id = ?", (*vals.values(), ctc_id))
            if vals.get("fdef"):
                _one_main(conn, r["trd"], ctc_id)
            conn.commit()
            trk.done()
        return _load_third_party(conn, r["code"])
    finally:
        conn.close()


@router.delete("/api/contacts/{ctc_id}")
def delete_contact(ctc_id: int):
    """GDPR erasure too: the person's data is removed, nothing else points at it."""
    conn = begin_write(get_conn())
    try:
        r = _contact(conn, ctc_id)
        trk = audit.party(conn, r["code"]).start()
        conn.execute("DELETE FROM ctc WHERE id = ?", (ctc_id,))
        conn.commit()
        trk.done()
        return _load_third_party(conn, r["code"])
    finally:
        conn.close()


@router.get("/api/contacts/{ctc_id}/export")
def export_contact(ctc_id: int):
    """GDPR: everything held about one person, readable."""
    conn = get_conn()
    try:
        r = _contact(conn, ctc_id)
        c = dict(conn.execute(f"SELECT {CTC_COLS} FROM ctc WHERE id = ?", (ctc_id,)).fetchone())
        t = conn.execute("SELECT code, name FROM trd WHERE id = ?", (r["trd"],)).fetchone()
        out = {"company": f"{t['code']} — {t['name']}"}
        for key, label, kind, _, extra in partyspec.CTC_FIELDS:
            v = c.get(key)
            if kind == "code" and v:
                n = conn.execute("SELECT name FROM cod WHERE dom = ? AND code = ?", (extra["dom"], v)).fetchone()
                v = f"{v} — {n[0]}" if n else v
            if kind == "bool":
                v = "yes" if v else "no"
            out[label] = v
        out["Exported at (UTC)"] = audit.now()
        return out
    finally:
        conn.close()


def main_contact_for(conn, trd_id, doc: str):
    """Who gets a document by email: the active contacts who receive it, else
    the main contact, else the third party's own email."""
    rows = conn.execute("SELECT name, mail, docs, fdef FROM ctc WHERE trd = ? AND fact = 1 AND mail IS NOT NULL "
                        "ORDER BY fdef DESC, name", (trd_id,)).fetchall()
    got = [r for r in rows if doc in (r["docs"] or "").split(",")]
    if got:
        return [dict(name=r["name"], mail=r["mail"]) for r in got]
    if rows and rows[0]["fdef"]:
        return [dict(name=rows[0]["name"], mail=rows[0]["mail"])]
    t = conn.execute("SELECT name, mail FROM trd WHERE id = ?", (trd_id,)).fetchone()
    return [dict(name=t["name"], mail=t["mail"])] if t and t["mail"] else []
