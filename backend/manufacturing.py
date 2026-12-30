"""Freyja — manufacturing: bills of materials.

A bill of materials (bom + bml) says what one made part is built from: its
components, how many per batch (bom.qty), the scrap %, whether a component is a
phantom (a sub-assembly never made on its own: its own BOM is used in place) or
backflushed (consumed when the part is reported made instead of being picked —
screws, glue; off by default, the storeman picks the raw material).

Revisions and validity
  A part has revisions A, B, C… Each is DRAFT (being written, editable),
  RELEASED (in use, read-only except its validity and note) or OBSOLETE.
  The revision that applies on a day = the RELEASED one valid that day whose
  validity starts latest. So a revision B dated 3–17 November overrides the open
  revision A, and A applies again on the 18th without anyone switching back.
  Two released revisions cannot start the same day and overlap: the software
  could not tell which one applies.

Explosion
  explode() walks the tree from a part and a quantity: every component with the
  quantity needed (scrap included), level by level, through the made parts (and
  the parts both bought and made whose default source is M) and the phantoms.
  It also rolls the material cost up: a bought component at its landed cost
  (purchase price x supplier coefficient), a made one at the cost of its own
  components. Labour comes with the routings.

The part made must be of type M (made) or BM (bought and made).
"""
import re
from datetime import date
from typing import List, Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

import audit
import auth
import currency
import pricing
from core import get_conn, Day, check_day

router = APIRouter()

MADE_TYPES = ("M", "BM", "K")       # K kit: its content is a bill of materials, its labour a routing


def _today():
    return date.today().isoformat()


def _part(conn, sku):
    p = conn.execute("SELECT sku, name, uni, ptyp, dsrc, kmake FROM par WHERE sku = ? COLLATE NOCASE",
                     ((sku or "").strip(),)).fetchone()
    if not p:
        raise HTTPException(404, f"Part {sku} not found")
    return p


def _is_made(p) -> bool:
    """Exploded through: a made part, or a part bought and made whose default source is M."""
    t = (p["ptyp"] or "B").upper()
    return t == "M" or (t == "BM" and (p["dsrc"] or "B").upper() == "M") or (t == "K" and "kmake" in p.keys() and bool(p["kmake"]))


def applicable(conn, sku, day=None, table="bom"):
    """The released revision (bill of materials, or routing with table='rtg') of a part
    that applies on a day (None when there is none)."""
    d = day or _today()
    return conn.execute(
        f"SELECT * FROM {table} WHERE sku = ? AND stat = 'RELEASED' AND (dfrom IS NULL OR dfrom <= ?) "
        "AND (dto IS NULL OR dto >= ?) ORDER BY dfrom IS NULL, dfrom DESC, id DESC LIMIT 1", (sku, d, d)).fetchone()


def _lines(conn, bom_id):
    return conn.execute(
        "SELECT l.*, p.name, p.uni, p.ptyp, p.dsrc FROM bml l JOIN par p ON p.sku = l.sku "
        "WHERE l.bom = ? ORDER BY l.line", (bom_id,)).fetchall()


def _unit_cost(conn, sku, cur):
    """Landed cost of a bought part per stock unit, in the base currency (None when unknown)."""
    b = pricing.bases(conn, sku, None, cur)
    return b["LC"] if b["LC"] is not None else b["PP"]


def explode(conn, sku, qty=1.0, day=None, bom_id=None):
    """The whole tree under a part for a quantity: rows in walking order with their
    level, the quantity needed and the material cost; and the total cost."""
    d = day or _today()
    cur = currency.base_code(conn)
    top = _part(conn, sku)
    head = conn.execute("SELECT * FROM bom WHERE id = ?", (bom_id,)).fetchone() if bom_id else applicable(conn, top["sku"], d)
    if not head or head["sku"] != top["sku"]:
        raise HTTPException(404, f"{top['sku']} has no released bill of materials valid on {d}")
    rows, problems = [], []
    costs = {}
    conv = {"machine": 0.0, "labour": 0.0}

    def convert(sku, need, row=None):
        """Machine and labour cost of making `need` of a part (its routing that day)."""
        rc = routing_cost(conn, sku, need, d)
        if not rc:
            problems.append(f"{sku} has no released routing valid on {d} — its labour and machine time are missing")
            return 0.0
        conv["machine"] += rc["machine"]
        conv["labour"] += rc["labour"]
        if row is not None:
            row["conv"] = round(rc["machine"] + rc["labour"], 4)
        return rc["machine"] + rc["labour"]

    def walk(b, need_parent, level, path):
        """Rows for the lines of BOM b, needed for need_parent of its part; returns their cost
        (materials, and the labour and machine time of the made components)."""
        total = 0.0
        known = True
        for l in _lines(conn, b["id"]):
            need = need_parent / b["qty"] * l["qty"] * (1 + (l["scrap"] or 0) / 100)
            row = {"level": level, "sku": l["sku"], "name": l["name"], "unit": l["uni"], "qty_per": l["qty"],
                   "per": b["qty"], "scrap": l["scrap"], "qty": round(need, 6), "phantom": bool(l["fphan"]),
                   "backflush": bool(l["fbfl"]), "parent": b["sku"], "rev": None, "made": False,
                   "unit_cost": None, "cost": None}
            rows.append(row)
            if l["sku"] in path:
                raise HTTPException(400, "Loop in the bills of materials: " + " → ".join([*path, l["sku"]]))
            child = applicable(conn, l["sku"], d) if (l["fphan"] or _is_made(l)) else None
            if l["fphan"] and not child:
                problems.append(f"{l['sku']} is a phantom but has no released bill of materials valid on {d}")
            if child:
                row["made"], row["rev"] = True, child["rev"]
                c = walk(child, need, level + 1, path + [l["sku"]])
                if c is not None and not l["fphan"]:
                    c += convert(l["sku"], need, row)
                if c is not None:
                    row["cost"] = round(c, 4)
                    row["unit_cost"] = round(c / need, 4) if need else None
            else:
                if _is_made(l):
                    problems.append(f"{l['sku']} is made but has no released bill of materials valid on {d}")
                if l["sku"] not in costs:
                    costs[l["sku"]] = _unit_cost(conn, l["sku"], cur)
                u = costs[l["sku"]]
                if u is not None:
                    row["unit_cost"], row["cost"] = round(u, 4), round(u * need, 4)
            if row["cost"] is None:
                known = False
                if not row["made"]:
                    problems.append(f"{l['sku']}: no purchase price — its cost is missing")
            else:
                total += row["cost"]
        return total if known else None

    total = walk(head, float(qty), 1, [top["sku"]])
    material = None if total is None else total - conv["machine"] - conv["labour"]   # made components' time out
    top_rc = routing_cost(conn, top["sku"], float(qty), d)
    if not top_rc:
        problems.append(f"{top['sku']} has no released routing valid on {d} — its labour and machine time are missing")
    m_all = conv["machine"] + (top_rc["machine"] if top_rc else 0)
    l_all = conv["labour"] + (top_rc["labour"] if top_rc else 0)
    full = None if total is None else total + (top_rc["machine"] + top_rc["labour"] if top_rc else 0)
    r = lambda v: round(v, 4) if v is not None else None
    return {"sku": top["sku"], "name": top["name"], "unit": top["uni"], "qty": qty, "date": d,
            "bom": head["id"], "rev": head["rev"], "rows": rows, "cur": cur,
            "routing": top_rc,
            "material_cost": r(material), "machine_cost": r(m_all), "labour_cost": r(l_all), "total_cost": r(full),
            "unit_material_cost": r(material / qty) if material is not None and qty else None,
            "unit_cost": r(full / qty) if full is not None and qty else None,
            "problems": list(dict.fromkeys(problems))}


# ═════════════════════════════ Reading ═════════════════════════════

def bom_full(conn, bom_id):
    h = conn.execute("SELECT b.*, p.name, p.uni, p.ptyp, u.code AS cre_code, r.code AS rel_code FROM bom b "
                     "JOIN par p ON p.sku = b.sku LEFT JOIN usr u ON u.id = b.cre LEFT JOIN usr r ON r.id = b.urel "
                     "WHERE b.id = ?", (bom_id,)).fetchone()
    if not h:
        raise HTTPException(404, "Bill of materials not found")
    out = dict(h)
    out["lines"] = [dict(l) | {"made": _is_made(l), "has_bom": bool(applicable(conn, l["sku"]))}
                    for l in _lines(conn, bom_id)]
    a = applicable(conn, h["sku"])
    out["applies_today"] = bool(a and a["id"] == h["id"])
    return out


def _revisions(conn, sku):
    a = applicable(conn, sku)
    return [dict(r) | {"applies_today": bool(a and a["id"] == r["id"])} for r in conn.execute(
        "SELECT b.id, b.rev, b.stat, b.dfrom, b.dto, b.qty, b.note, b.drel, "
        "(SELECT COUNT(*) FROM bml WHERE bom = b.id) AS nlines FROM bom b WHERE b.sku = ? ORDER BY b.rev", (sku,))]


@router.get("/api/boms")
def list_boms(sku: Optional[str] = None, q: Optional[str] = None, stat: Optional[str] = None, limit: int = 200):
    """With sku: that part's revisions. Otherwise the parts that have a BOM (q = part number or name, * wildcard)."""
    conn = get_conn()
    try:
        if sku:
            p = _part(conn, sku)
            return {"part": dict(p), "revisions": _revisions(conn, p["sku"])}
        sql = ("SELECT b.sku, p.name, COUNT(*) AS nrev, SUM(b.stat = 'RELEASED') AS nrel, "
               "SUM(b.stat = 'DRAFT') AS ndraft FROM bom b JOIN par p ON p.sku = b.sku WHERE 1 = 1")
        args = []
        if q:
            like = q.strip().replace("*", "%")
            like = like if "%" in like else f"%{like}%"
            sql += " AND (b.sku LIKE ? OR p.name LIKE ?)"
            args += [like, like]
        if stat:
            sql += " AND b.stat = ?"
            args.append(stat)
        rows = conn.execute(sql + " GROUP BY b.sku, p.name ORDER BY b.sku LIMIT ?", (*args, limit)).fetchall()
        out = []
        for r in rows:
            a = applicable(conn, r["sku"])
            out.append(dict(r) | {"rev_today": a["rev"] if a else None})
        return {"parts": out}
    finally:
        conn.close()


@router.get("/api/boms/explode")
def get_explosion(sku: str, qty: float = 1, day: Optional[str] = None, bom: Optional[int] = None):
    if qty <= 0:
        raise HTTPException(400, "The quantity has to be above zero")
    conn = get_conn()
    try:
        return explode(conn, sku, qty, day, bom)
    finally:
        conn.close()


def _kind(r):
    k = ("phantom, " if r["phantom"] else "") + (f"made, rev {r['rev']}" if r["made"] else "bought")
    return k + (" · backflush" if r["backflush"] else "")


@router.get("/api/boms/explode/xlsx")
def explosion_xlsx(sku: str, qty: float = 1, day: Optional[str] = None, bom: Optional[int] = None):
    """The full tree in Excel — every sub-BOM opened under its made part, indented by level —
    then the cost summary on a second sheet. Numbers stay numbers."""
    import re
    from fastapi.responses import Response
    import xlsx
    if qty <= 0:
        raise HTTPException(400, "The quantity has to be above zero")
    conn = get_conn()
    try:
        d = explode(conn, sku, qty, day, bom)
    finally:
        conn.close()
    cols = [{"label": "Level", "type": "int"}, {"label": "Component", "type": "txt", "width": 28},
            {"label": "Name", "type": "txt", "width": 34}, {"label": "Parent", "type": "txt"},
            {"label": "Qty per", "type": "qty"}, {"label": "Per", "type": "qty"}, {"label": "Scrap %", "type": "qty"},
            {"label": "Needed", "type": "qty"}, {"label": "Unit", "type": "txt"}, {"label": "Kind", "type": "txt", "width": 24},
            {"label": f"Unit cost ({d['cur']})", "type": "amt"}, {"label": f"Cost ({d['cur']})", "type": "amt"},
            {"label": "of which making", "type": "amt"}]
    rows = [[r["level"], "    " * (r["level"] - 1) + r["sku"], r["name"], r["parent"], r["qty_per"], r["per"],
             r["scrap"] or None, r["qty"], r["unit"], _kind(r), r["unit_cost"], r["cost"], r.get("conv")] for r in d["rows"]]
    summary = [["Part", f"{d['sku']} {d['name']}"], ["BOM revision", d["rev"]], ["Quantity", d["qty"]], ["Unit", d["unit"]],
               ["On", d["date"]], ["Currency", d["cur"]], ["Materials", d["material_cost"]], ["Machine time", d["machine_cost"]],
               ["Labour", d["labour_cost"]], ["Total", d["total_cost"]], ["Per unit", d["unit_cost"]]] + \
              [["Problem", x] for x in d["problems"]]
    data = xlsx.build_book([
        {"title": "BOM", "columns": cols, "rows": rows},
        {"title": "Summary", "columns": [{"label": "Bill of materials", "type": "txt", "width": 22},
                                         {"label": " ", "type": "amt", "width": 40}], "rows": summary, "filters": False}])
    safe = re.sub(r"[^A-Za-z0-9_-]+", "", d["sku"]) or "bom"
    return Response(content=data, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="BOM-{safe}-rev{d["rev"]}.xlsx"'})


@router.get("/api/boms/{bom_id}")
def get_bom(bom_id: int):
    conn = get_conn()
    try:
        return bom_full(conn, bom_id)
    finally:
        conn.close()


@router.get("/api/parts/{sku}/where-used")
def where_used(sku: str, levels: int = 9):
    """Every bill of materials using the part, then the parts using those, up to `levels`."""
    conn = get_conn()
    try:
        p = _part(conn, sku)
        out, seen = [], set()

        def up(s, level, path):
            for r in conn.execute(
                    "SELECT b.id, b.sku, b.rev, b.stat, b.dfrom, b.dto, b.qty AS per, l.qty, l.scrap, l.fphan, "
                    "p.name FROM bml l JOIN bom b ON b.id = l.bom JOIN par p ON p.sku = b.sku "
                    "WHERE l.sku = ? ORDER BY b.sku, b.rev", (s,)):
                a = applicable(conn, r["sku"])
                out.append(dict(r) | {"level": level, "component": s, "applies_today": bool(a and a["id"] == r["id"])})
                key = r["sku"]
                if level < levels and key not in path and key not in seen:
                    seen.add(key)
                    up(key, level + 1, path | {key})

        up(p["sku"], 1, {p["sku"]})
        return {"sku": p["sku"], "name": p["name"], "rows": out}
    finally:
        conn.close()


# ═════════════════════════════ Writing ═════════════════════════════

def _next_rev(conn, sku, table="bom"):
    revs = [r[0] for r in conn.execute(f"SELECT rev FROM {table} WHERE sku = ?", (sku,))]
    letters = [r for r in revs if re.fullmatch(r"[A-Z]", r)]
    if not revs:
        return "A"
    if letters:
        m = max(letters)
        if m < "Z":
            return chr(ord(m) + 1)
    n = 1
    while f"R{n}" in revs:
        n += 1
    return f"R{n}"


def _check_rev(conn, sku, rev, table="bom"):
    rev = (rev or "").strip().upper() or _next_rev(conn, sku, table)
    if len(rev) > 10:
        raise HTTPException(400, "A revision is at most 10 characters")
    if conn.execute(f"SELECT 1 FROM {table} WHERE sku = ? AND rev = ?", (sku, rev)).fetchone():
        raise HTTPException(409, f"{sku} already has a revision {rev}")
    return rev


def _check_dates(dfrom, dto):
    for v in (dfrom, dto):
        if v:
            try:
                date.fromisoformat(v)
            except ValueError:
                raise HTTPException(400, f"{v}: a date as YYYY-MM-DD")
    if dfrom and dto and dto < dfrom:
        raise HTTPException(400, "Valid to is before valid from")


def _check_overlap(conn, b, dfrom, dto, table="bom"):
    """Two released revisions starting the same day and overlapping: nobody could tell which applies."""
    for o in conn.execute(f"SELECT rev, dfrom, dto FROM {table} WHERE sku = ? AND stat = 'RELEASED' AND id <> ?",
                          (b["sku"], b["id"])):
        if (o["dfrom"] or "") == (dfrom or "") and (o["dto"] or "9999") >= (dfrom or "") and (dto or "9999") >= (o["dfrom"] or ""):
            raise HTTPException(400, f"Revision {o['rev']} is released with the same start "
                                     f"({o['dfrom'] or 'always'}) — give this one its own validity, or make "
                                     f"{o['rev']} obsolete first")


class BomIn(BaseModel):
    sku: Optional[str] = None          # create: the part made
    rev: Optional[str] = None          # create / copy: empty = next letter
    dfrom: Optional[Day] = None
    dto: Optional[Day] = None
    qty: Optional[float] = None
    note: Optional[str] = None
    clear: List[str] = []              # dfrom / dto / note to empty


@router.post("/api/boms", status_code=201)
def create_bom(body: BomIn, request: Request):
    conn = get_conn()
    try:
        p = _part(conn, body.sku)
        if (p["ptyp"] or "B").upper() not in MADE_TYPES:
            raise HTTPException(400, f"{p['sku']} is a bought part — set its type to Made (or Bought and made) "
                                     "in Parts info first")
        rev = _check_rev(conn, p["sku"], body.rev)
        _check_dates(body.dfrom, body.dto)
        if body.qty is not None and body.qty <= 0:
            raise HTTPException(400, "The batch quantity has to be above zero")
        with audit.track(conn, "bom", "sku = ?", (p["sku"],)):
            bid = conn.execute("INSERT INTO bom (sku, rev, dfrom, dto, qty, note, cre, dcre) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                               (p["sku"], rev, body.dfrom or None, body.dto or None, body.qty or 1,
                                (body.note or "").strip() or None, auth.me_id(request), audit.now())).lastrowid
            conn.commit()
        return bom_full(conn, bid)
    finally:
        conn.close()


def _bom(conn, bom_id):
    b = conn.execute("SELECT * FROM bom WHERE id = ?", (bom_id,)).fetchone()
    if not b:
        raise HTTPException(404, "Bill of materials not found")
    return b


@router.patch("/api/boms/{bom_id}")
def update_bom(bom_id: int, body: BomIn):
    """Draft: everything. Released: only the validity and the note (to extend or end a revision)."""
    conn = get_conn()
    try:
        b = _bom(conn, bom_id)
        if b["stat"] == "OBSOLETE":
            raise HTTPException(400, f"Revision {b['rev']} is obsolete — copy it to a new revision")
        dfrom = None if "dfrom" in body.clear else (body.dfrom if body.dfrom is not None else b["dfrom"])
        dto = None if "dto" in body.clear else (body.dto if body.dto is not None else b["dto"])
        dfrom, dto = dfrom or None, dto or None
        _check_dates(dfrom, dto)
        if b["stat"] == "RELEASED":
            if body.qty is not None and body.qty != b["qty"]:
                raise HTTPException(400, f"Revision {b['rev']} is released — the batch quantity cannot change")
            _check_overlap(conn, b, dfrom, dto)
        sets, vals = ["dfrom = ?", "dto = ?"], [dfrom, dto]
        if body.qty is not None:
            if body.qty <= 0:
                raise HTTPException(400, "The batch quantity has to be above zero")
            sets.append("qty = ?"); vals.append(body.qty)
        if body.note is not None or "note" in body.clear:
            sets.append("note = ?"); vals.append(None if "note" in body.clear else (body.note.strip() or None))
        if body.rev and body.rev.strip().upper() != b["rev"]:
            if b["stat"] != "DRAFT":
                raise HTTPException(400, "Only a draft revision can be renamed")
            sets.append("rev = ?"); vals.append(_check_rev(conn, b["sku"], body.rev))
        with audit.track(conn, "bom", "id = ?", (bom_id,)):
            conn.execute(f"UPDATE bom SET {', '.join(sets)} WHERE id = ?", (*vals, bom_id))
            conn.commit()
        return bom_full(conn, bom_id)
    finally:
        conn.close()


class LineIn(BaseModel):
    sku: str
    qty: float
    scrap: float = 0
    fphan: int = 0
    fbfl: int = 0
    opr: Optional[int] = None
    note: Optional[str] = None


@router.put("/api/boms/{bom_id}/lines")
def save_lines(bom_id: int, lines: List[LineIn]):
    """The whole grid of a draft revision at once, numbered 10, 20, 30… in the order given."""
    conn = get_conn()
    try:
        b = _bom(conn, bom_id)
        if b["stat"] != "DRAFT":
            raise HTTPException(400, f"Revision {b['rev']} is {b['stat'].lower()} — only a draft is edited "
                                     "(copy it to a new revision)")
        rows = []
        for n, l in enumerate(lines, start=1):
            p = _part(conn, l.sku)
            if p["sku"] == b["sku"]:
                raise HTTPException(400, f"Line {n}: a part cannot be one of its own components")
            if l.qty is None or l.qty <= 0:
                raise HTTPException(400, f"Line {n} ({p['sku']}): the quantity has to be above zero")
            if not 0 <= (l.scrap or 0) < 100:
                raise HTTPException(400, f"Line {n} ({p['sku']}): scrap is 0 to 99 %")
            if l.fphan and (p["ptyp"] or "B").upper() not in MADE_TYPES:
                raise HTTPException(400, f"Line {n} ({p['sku']}): only a made part can be a phantom")
            rows.append((bom_id, n * 10, p["sku"], round(l.qty, 6), l.scrap or 0, 1 if l.fphan else 0,
                         1 if l.fbfl else 0, l.opr, (l.note or "").strip() or None))
        with audit.track(conn, "bml", "bom = ?", (bom_id,), key=("line",)):
            conn.execute("DELETE FROM bml WHERE bom = ?", (bom_id,))
            conn.executemany("INSERT INTO bml (bom, line, sku, qty, scrap, fphan, fbfl, opr, note) "
                             "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", rows)
            conn.commit()
        return bom_full(conn, bom_id)
    finally:
        conn.close()


@router.post("/api/boms/{bom_id}/copy", status_code=201)
def copy_bom(bom_id: int, body: BomIn, request: Request):
    """A new draft from this revision: the next revision of the same part, or (sku given) the first of another part."""
    conn = get_conn()
    try:
        b = _bom(conn, bom_id)
        target = _part(conn, body.sku)["sku"] if body.sku else b["sku"]
        if target != b["sku"]:
            p = _part(conn, target)
            if (p["ptyp"] or "B").upper() not in MADE_TYPES:
                raise HTTPException(400, f"{target} is a bought part — set its type to Made first")
            if any(l["sku"] == target for l in _lines(conn, bom_id)):
                raise HTTPException(400, f"{target} is one of the components — it cannot be built from itself")
        rev = _check_rev(conn, target, body.rev)
        _check_dates(body.dfrom, body.dto)
        with audit.track(conn, "bom", "sku = ?", (target,)):
            nid = conn.execute(
                "INSERT INTO bom (sku, rev, dfrom, dto, qty, note, cre, dcre) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (target, rev, body.dfrom or None, body.dto or None, b["qty"],
                 (body.note or "").strip() or f"Copied from {b['sku']} rev {b['rev']}", auth.me_id(request),
                 audit.now())).lastrowid
            conn.execute("INSERT INTO bml (bom, line, sku, qty, scrap, fphan, fbfl, opr, note) "
                         "SELECT ?, line, sku, qty, scrap, fphan, fbfl, opr, note FROM bml WHERE bom = ?", (nid, bom_id))
            conn.commit()
        return bom_full(conn, nid)
    finally:
        conn.close()


class ActionIn(BaseModel):
    action: str                        # release / obsolete / draft


@router.post("/api/boms/{bom_id}/action")
def bom_action(bom_id: int, body: ActionIn, request: Request):
    conn = get_conn()
    try:
        b = _bom(conn, bom_id)
        act = (body.action or "").lower()
        if act == "release":
            if b["stat"] != "DRAFT":
                raise HTTPException(400, f"Revision {b['rev']} is {b['stat'].lower()}")
            lines = _lines(conn, bom_id)
            if not lines:
                raise HTTPException(400, "A bill of materials needs at least one component")
            _check_overlap(conn, b, b["dfrom"], b["dto"])
            # The tree must close: no loop through the revisions that would apply.
            day = b["dfrom"] if b["dfrom"] and b["dfrom"] > _today() else _today()
            ex = explode(conn, b["sku"], b["qty"], day, bom_id)
            sets = "stat = 'RELEASED', drel = ?, urel = ?"
            vals = [audit.now(), auth.me_id(request)]
            warn = [x for x in ex["problems"] if "phantom" in x]
            if warn:
                raise HTTPException(400, warn[0])
        elif act == "obsolete":
            if b["stat"] != "RELEASED":
                raise HTTPException(400, "Only a released revision is made obsolete")
            sets, vals = "stat = 'OBSOLETE'", []
        elif act == "draft":
            if b["stat"] == "DRAFT":
                raise HTTPException(400, f"Revision {b['rev']} is a draft already")
            sets, vals = "stat = 'DRAFT', drel = NULL, urel = NULL", []
        else:
            raise HTTPException(400, "Action is release, obsolete or draft")
        with audit.track(conn, "bom", "id = ?", (bom_id,)):
            conn.execute(f"UPDATE bom SET {sets} WHERE id = ?", (*vals, bom_id))
            conn.commit()
        return bom_full(conn, bom_id)
    finally:
        conn.close()


@router.delete("/api/boms/{bom_id}")
def delete_bom(bom_id: int):
    conn = get_conn()
    try:
        b = _bom(conn, bom_id)
        if b["stat"] != "DRAFT":
            raise HTTPException(400, f"Revision {b['rev']} is {b['stat'].lower()} — make it obsolete instead")
        with audit.track(conn, "bom", "id = ?", (bom_id,)), audit.track(conn, "bml", "bom = ?", (bom_id,)):
            conn.execute("DELETE FROM bml WHERE bom = ?", (bom_id,))
            conn.execute("DELETE FROM bom WHERE id = ?", (bom_id,))
            conn.commit()
        return {"deleted": bom_id}
    finally:
        conn.close()


# ═════════════════════════════ Cost centres, labour, calendar ═════════════════════════════

WEEKDAYS = "1234567"


def _days(v):
    v = "".join(sorted(set(c for c in (v or "") if c in WEEKDAYS)))
    if not v:
        raise HTTPException(400, "Working days: at least one day, 1 = Monday … 7 = Sunday (e.g. 12345)")
    return v


class CcnIn(BaseModel):
    id: Optional[int] = None
    code: str
    name: str
    loc: Optional[str] = None          # full location code
    nmach: int = 1
    hshift: float = 8
    nshift: int = 1
    days: str = "12345"
    eff: float = 100
    rate: float = 0
    fact: int = 1
    note: Optional[str] = None
    frent: int = 0                     # rented equipment: available only while a rental runs


class LabIn(BaseModel):
    id: Optional[int] = None
    code: str
    name: str
    rate: float = 0
    srate: Optional[float] = None      # selling price per hour (labour of a kit sold)
    npeop: int = 1
    hday: float = 8
    days: str = "12345"
    eff: float = 100
    fact: int = 1
    note: Optional[str] = None


class CalIn(BaseModel):
    dfrom: str
    dto: Optional[Day] = None
    ccn: Optional[str] = None          # cost centre code (empty = every one)
    lab: Optional[str] = None          # labour type code (empty = every one)
    hours: float = 0
    note: Optional[str] = None


def _resources(conn):
    ccn = [dict(r) for r in conn.execute(
        "SELECT c.*, l.full AS loc_full, (SELECT COUNT(*) FROM rto WHERE ccn = c.id) AS used FROM ccn c "
        "LEFT JOIN loc l ON l.id = c.loc ORDER BY c.code")]
    lab = [dict(r) for r in conn.execute(
        "SELECT b.*, (SELECT COUNT(*) FROM rtl WHERE lab = b.id) AS used FROM lab b ORDER BY b.code")]
    cal = [dict(r) for r in conn.execute(
        "SELECT m.*, c.code AS ccn_code, b.code AS lab_code FROM cal m LEFT JOIN ccn c ON c.id = m.ccn "
        "LEFT JOIN lab b ON b.id = m.lab ORDER BY m.dfrom DESC, m.id")]
    for c in ccn:
        c["day_hours"] = round(c["nmach"] * c["hshift"] * c["nshift"] * c["eff"] / 100, 2)
    for b in lab:
        b["day_hours"] = round(b["npeop"] * b["hday"] * b["eff"] / 100, 2)
    return {"ccn": ccn, "lab": lab, "cal": cal, "cur": currency.base_code(conn)}


@router.get("/api/mfg/resources")
def get_resources():
    conn = get_conn()
    try:
        return _resources(conn)
    finally:
        conn.close()


def _save_grid(conn, table, rows, cols, label):
    """Insert / update the grid rows; rows left out are deleted when nothing uses them."""
    keep = []
    seen = set()
    for n, r in enumerate(rows, start=1):
        code = (r["code"] or "").strip().upper()
        if not code or not (r["name"] or "").strip():
            raise HTTPException(400, f"{label} {n}: a code and a name")
        if len(code) > 20:
            raise HTTPException(400, f"{label} {code}: a code is at most 20 characters")
        if code in seen:
            raise HTTPException(400, f"{label} {code} is twice in the list")
        seen.add(code)
        r = dict(r, code=code, name=r["name"].strip())
        vals = [r[c] for c in cols]
        if r.get("id") and conn.execute(f"SELECT 1 FROM {table} WHERE id = ?", (r["id"],)).fetchone():
            conn.execute(f"UPDATE {table} SET {', '.join(c + ' = ?' for c in cols)} WHERE id = ?", (*vals, r["id"]))
            keep.append(r["id"])
        else:
            if conn.execute(f"SELECT 1 FROM {table} WHERE code = ?", (code,)).fetchone():
                raise HTTPException(400, f"{label} {code} already exists")
            keep.append(conn.execute(f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                                     vals).lastrowid)
    used_col = {"ccn": ("rto", "ccn"), "lab": ("rtl", "lab")}[table]
    for (i, code) in conn.execute(f"SELECT id, code FROM {table} WHERE id NOT IN ({','.join('?' * len(keep)) or 'NULL'})",
                                  keep).fetchall():
        if conn.execute(f"SELECT 1 FROM {used_col[0]} WHERE {used_col[1]} = ?", (i,)).fetchone() or (
                table == "lab" and conn.execute("SELECT 1 FROM orl WHERE lab = ?", (i,)).fetchone()):
            raise HTTPException(400, f"{label} {code} is used by routings — set it inactive instead")
        conn.execute(f"DELETE FROM cal WHERE {table} = ?", (i,))
        conn.execute(f"DELETE FROM {table} WHERE id = ?", (i,))


@router.put("/api/mfg/cost-centres")
def save_cost_centres(rows: List[CcnIn]):
    conn = get_conn()
    try:
        out = []
        for r in rows:
            loc = None
            if (r.loc or "").strip():
                l = conn.execute("SELECT id FROM loc WHERE full = ?", (r.loc.strip().upper(),)).fetchone()
                if not l:
                    raise HTTPException(400, f"Cost centre {r.code}: unknown location {r.loc}")
                loc = l["id"]
            if r.nmach < 0 or r.nshift < 0 or not 0 <= r.hshift <= 24 or r.rate < 0 or not 0 < r.eff <= 200:
                raise HTTPException(400, f"Cost centre {r.code}: machines and shifts 0 or more, hours 0–24, "
                                         "rate 0 or more, efficiency 1–200 %")
            out.append({"id": r.id, "code": r.code, "name": r.name, "loc": loc, "nmach": r.nmach, "hshift": r.hshift,
                        "nshift": r.nshift, "days": _days(r.days), "eff": r.eff, "rate": r.rate,
                        "fact": 1 if r.fact else 0, "note": (r.note or "").strip() or None, "frent": 1 if r.frent else 0})
        with audit.track(conn, "ccn", key=("code",)):
            _save_grid(conn, "ccn", out, ["code", "name", "loc", "nmach", "hshift", "nshift", "days", "eff", "rate",
                                         "fact", "note", "frent"], "Cost centre")
            conn.commit()
        return _resources(conn)
    finally:
        conn.close()


@router.put("/api/mfg/labour")
def save_labour(rows: List[LabIn]):
    conn = get_conn()
    try:
        out = []
        for r in rows:
            if r.npeop < 0 or not 0 <= r.hday <= 24 or r.rate < 0 or not 0 < r.eff <= 200 or (r.srate or 0) < 0:
                raise HTTPException(400, f"Labour {r.code}: people 0 or more, hours 0–24, rate 0 or more, "
                                         "efficiency 1–200 %")
            out.append({"id": r.id, "code": r.code, "name": r.name, "rate": r.rate, "srate": r.srate,
                        "npeop": r.npeop, "hday": r.hday,
                        "days": _days(r.days), "eff": r.eff, "fact": 1 if r.fact else 0,
                        "note": (r.note or "").strip() or None})
        with audit.track(conn, "lab", key=("code",)):
            _save_grid(conn, "lab", out, ["code", "name", "rate", "srate", "npeop", "hday", "days", "eff", "fact", "note"],
                       "Labour type")
            conn.commit()
        return _resources(conn)
    finally:
        conn.close()


@router.put("/api/mfg/calendar")
def save_calendar(rows: List[CalIn]):
    """The exceptions as a whole: bank holidays, shutdowns, overtime days."""
    conn = get_conn()
    try:
        vals = []
        for n, r in enumerate(rows, start=1):
            dto = r.dto or r.dfrom
            _check_dates(r.dfrom, dto)
            if not r.dfrom:
                raise HTTPException(400, f"Calendar line {n}: a from date")
            if not 0 <= r.hours <= 24:
                raise HTTPException(400, f"Calendar line {n}: 0 to 24 hours")
            ids = []
            for t, code in (("ccn", r.ccn), ("lab", r.lab)):
                if (code or "").strip():
                    x = conn.execute(f"SELECT id FROM {t} WHERE code = ?", (code.strip().upper(),)).fetchone()
                    if not x:
                        raise HTTPException(400, f"Calendar line {n}: unknown {'cost centre' if t == 'ccn' else 'labour type'} {code}")
                    ids.append(x["id"])
                else:
                    ids.append(None)
            vals.append((r.dfrom, dto, ids[0], ids[1], r.hours, (r.note or "").strip() or None))
        with audit.track(conn, "cal", key=("dfrom", "ccn", "lab")):
            conn.execute("DELETE FROM cal")
            conn.executemany("INSERT INTO cal (dfrom, dto, ccn, lab, hours, note) VALUES (?, ?, ?, ?, ?, ?)", vals)
            conn.commit()
        return _resources(conn)
    finally:
        conn.close()


def _exceptions(conn):
    """The calendar exceptions, plus one entry per equipment rental (rnt): a rented cost centre
    only has hours on the days a rental covers it (see day_hours)."""
    exc = [dict(r) for r in conn.execute("SELECT * FROM cal")]
    exc += [{"dfrom": r["dfrom"], "dto": r["dret"] or r["dto"], "ccn": r["ccn"], "lab": None, "hours": r["hday"],
             "rnt": r["id"]} for r in conn.execute(
        "SELECT id, ccn, dfrom, dto, dret, hday FROM rnt WHERE stat <> 'CANCELLED'")]
    return exc


def day_hours(res, kind, d: date, exc, rentals: bool = True) -> float:
    """Hours available that day on a cost centre (kind 'ccn') or a labour type ('lab').
    A rented cost centre (frent) has the rental's hours a day on the days a rental covers, every day of
    the week (it is paid by the day), none otherwise — rentals=False ignores that (scheduling: an order
    is planned on the normal working days, and the rental report says when no rental covers it)."""
    ds = d.isoformat()
    if kind == "ccn" and rentals and res.get("frent"):
        if str(d.isoweekday()) not in (res.get("days") or "1234567"):
            return 0.0                             # the rental counts its working days only
        return sum(e["hours"] for e in exc if e.get("rnt") and e["ccn"] == res["id"] and e["dfrom"] <= ds <= e["dto"]) \
            * res["nmach"] * res["eff"] / 100
    hit = None
    for e in exc:
        if e.get("rnt"):
            continue
        if e["dfrom"] <= ds <= e["dto"]:
            mine = e["ccn"] == res["id"] if kind == "ccn" else e["lab"] == res["id"]
            plant = e["ccn"] is None and e["lab"] is None
            if mine:
                hit = e
                break
            if plant and hit is None:
                hit = e
    if kind == "ccn":
        per = hit["hours"] if hit else (res["hshift"] if str(d.isoweekday()) in res["days"] else 0)
        return per * res["nshift"] * res["nmach"] * res["eff"] / 100
    per = hit["hours"] if hit else (res["hday"] if str(d.isoweekday()) in res["days"] else 0)
    return per * res["npeop"] * res["eff"] / 100


@router.get("/api/mfg/capacity")
def capacity(start: Optional[str] = None, weeks: int = 8):
    """Hours available per week, per cost centre and per labour type (the load comes with the orders)."""
    from datetime import timedelta
    weeks = max(1, min(weeks, 78))
    d0 = date.fromisoformat(check_day(start)) if start else date.today()
    d0 = d0 - timedelta(days=d0.weekday())                  # Monday
    conn = get_conn()
    try:
        exc = _exceptions(conn)
        out = {"weeks": [(d0 + timedelta(weeks=i)).isoformat() for i in range(weeks)], "ccn": [], "lab": []}
        for kind, table in (("ccn", "ccn"), ("lab", "lab")):
            for res in conn.execute(f"SELECT * FROM {table} WHERE fact = 1 ORDER BY code").fetchall():
                res = dict(res)
                hrs = [round(sum(day_hours(res, kind, d0 + timedelta(weeks=w, days=k), exc) for k in range(7)), 1)
                       for w in range(weeks)]
                out[kind].append({"code": res["code"], "name": res["name"], "hours": hrs})
        return out
    finally:
        conn.close()


# ═════════════════════════════ Routings ═════════════════════════════

def _ops(conn, rtg_id):
    ops = []
    for o in conn.execute("SELECT o.*, c.code AS ccn_code, c.name AS ccn_name, c.rate AS ccn_rate, "
                          "t.code AS sub_code, t.name AS sub_name FROM rto o "
                          "JOIN ccn c ON c.id = o.ccn LEFT JOIN trd t ON t.id = o.sub WHERE o.rtg = ? ORDER BY o.opr",
                          (rtg_id,)).fetchall():
        d = dict(o)
        d["labour"] = [dict(r) for r in conn.execute(
            "SELECT r.*, b.code AS lab_code, b.name AS lab_name, b.rate AS lab_rate FROM rtl r JOIN lab b ON b.id = r.lab "
            "WHERE r.rto = ? ORDER BY r.id", (o["id"],))]
        ops.append(d)
    return ops


def routing_cost(conn, sku, qty, day=None, rtg_id=None):
    """Machine and labour cost (base currency) and lead time (working days) of making qty of a part."""
    r = conn.execute("SELECT * FROM rtg WHERE id = ?", (rtg_id,)).fetchone() if rtg_id else applicable(conn, sku, day, "rtg")
    if not r:
        return None
    out = {"rtg": r["id"], "rev": r["rev"], "ops": [], "machine": 0.0, "labour": 0.0, "days": 0.0}
    out["subcontract"] = 0.0
    for o in _ops(conn, r["id"]):
        if o["sub"]:
            # subcontracted: the subcontractor's price and lead time, no machine or labour of ours
            sc = (o["sprice"] or 0) * qty
            days = (o["slead"] or 0) + o["wait"]
            out["ops"].append({"opr": o["opr"], "name": o["name"], "ccn": o["ccn_code"], "machine_hours": 0,
                               "machine_cost": round(sc, 4), "labour_hours": 0, "labour_cost": 0, "days": round(days, 2),
                               "sub": o["sub_code"], "subcontract": round(sc, 4)})
            out["machine"] += sc            # the conversion cost of the operation, in the machine bucket
            out["subcontract"] += sc
            out["days"] += days
            continue
        mh = o["setup"] + o["run"] * qty
        c = conn.execute("SELECT hshift, nshift, eff FROM ccn WHERE id = ?", (o["ccn"],)).fetchone()
        per_day = (c["hshift"] * c["nshift"] * c["eff"] / 100) if c else 0
        lab_h, lab_c = 0.0, 0.0
        for l in o["labour"]:
            h = (l["setup"] + l["run"] * qty) * l["npeop"]
            lab_h += h
            lab_c += h * l["lab_rate"]
        days = (mh / per_day if per_day else 0) + o["wait"]
        out["ops"].append({"opr": o["opr"], "name": o["name"], "ccn": o["ccn_code"], "machine_hours": round(mh, 3),
                           "machine_cost": round(mh * o["ccn_rate"], 4), "labour_hours": round(lab_h, 3),
                           "labour_cost": round(lab_c, 4), "days": round(days, 2)})
        out["machine"] += mh * o["ccn_rate"]
        out["labour"] += lab_c
        out["days"] += days
    out["machine"], out["labour"], out["days"] = round(out["machine"], 4), round(out["labour"], 4), round(out["days"], 2)
    out["subcontract"] = round(out["subcontract"], 4)
    return out


def unit_cost(conn, sku, day=None):
    """Standard cost of one unit of a made part (base currency): materials + labour + machine,
    at its BOM batch quantity. None when it has no released BOM. The pricing base MC."""
    b = applicable(conn, sku, day)
    if not b:
        return None
    try:
        ex = explode(conn, sku, b["qty"], day)
    except HTTPException:
        return None
    return ex["unit_cost"]


def routing_full(conn, rtg_id):
    h = conn.execute("SELECT r.*, p.name, p.uni, p.ptyp, u.code AS rel_code FROM rtg r JOIN par p ON p.sku = r.sku "
                     "LEFT JOIN usr u ON u.id = r.urel WHERE r.id = ?", (rtg_id,)).fetchone()
    if not h:
        raise HTTPException(404, "Routing not found")
    out = dict(h)
    out["ops"] = _ops(conn, rtg_id)
    a = applicable(conn, h["sku"], None, "rtg")
    out["applies_today"] = bool(a and a["id"] == h["id"])
    return out


@router.get("/api/routings")
def list_routings(sku: Optional[str] = None, q: Optional[str] = None, limit: int = 200):
    conn = get_conn()
    try:
        if sku:
            p = _part(conn, sku)
            a = applicable(conn, p["sku"], None, "rtg")
            revs = [dict(r) | {"applies_today": bool(a and a["id"] == r["id"])} for r in conn.execute(
                "SELECT r.id, r.rev, r.stat, r.dfrom, r.dto, r.note, r.drel, (SELECT COUNT(*) FROM rto WHERE rtg = r.id) AS nops "
                "FROM rtg r WHERE r.sku = ? ORDER BY r.rev", (p["sku"],))]
            return {"part": dict(p), "revisions": revs}
        sql = ("SELECT r.sku, p.name, COUNT(*) AS nrev, SUM(r.stat = 'DRAFT') AS ndraft FROM rtg r "
               "JOIN par p ON p.sku = r.sku WHERE 1 = 1")
        args = []
        if q:
            like = q.strip().replace("*", "%")
            like = like if "%" in like else f"%{like}%"
            sql += " AND (r.sku LIKE ? OR p.name LIKE ?)"
            args += [like, like]
        rows = conn.execute(sql + " GROUP BY r.sku, p.name ORDER BY r.sku LIMIT ?", (*args, limit)).fetchall()
        out = []
        for r in rows:
            a = applicable(conn, r["sku"], None, "rtg")
            out.append(dict(r) | {"rev_today": a["rev"] if a else None})
        return {"parts": out}
    finally:
        conn.close()


@router.get("/api/routings/cost")
def get_routing_cost(sku: str, qty: float = 1, day: Optional[str] = None, rtg: Optional[int] = None):
    if qty <= 0:
        raise HTTPException(400, "The quantity has to be above zero")
    conn = get_conn()
    try:
        r = routing_cost(conn, _part(conn, sku)["sku"], qty, day, rtg)
        if not r:
            raise HTTPException(404, f"{sku} has no released routing valid then")
        return r | {"cur": currency.base_code(conn), "qty": qty}
    finally:
        conn.close()


@router.get("/api/routings/{rtg_id}")
def get_routing(rtg_id: int):
    conn = get_conn()
    try:
        return routing_full(conn, rtg_id)
    finally:
        conn.close()


def _rtg(conn, rtg_id):
    r = conn.execute("SELECT * FROM rtg WHERE id = ?", (rtg_id,)).fetchone()
    if not r:
        raise HTTPException(404, "Routing not found")
    return r


class RtgIn(BaseModel):
    sku: Optional[str] = None
    rev: Optional[str] = None
    dfrom: Optional[Day] = None
    dto: Optional[Day] = None
    note: Optional[str] = None
    clear: List[str] = []


@router.post("/api/routings", status_code=201)
def create_routing(body: RtgIn, request: Request):
    conn = get_conn()
    try:
        p = _part(conn, body.sku)
        if (p["ptyp"] or "B").upper() not in MADE_TYPES:
            raise HTTPException(400, f"{p['sku']} is a bought part — set its type to Made (or Bought and made) first")
        rev = _check_rev(conn, p["sku"], body.rev, "rtg")
        _check_dates(body.dfrom, body.dto)
        with audit.track(conn, "rtg", "sku = ?", (p["sku"],)):
            rid = conn.execute("INSERT INTO rtg (sku, rev, dfrom, dto, note, cre, dcre) VALUES (?, ?, ?, ?, ?, ?, ?)",
                               (p["sku"], rev, body.dfrom or None, body.dto or None, (body.note or "").strip() or None,
                                auth.me_id(request), audit.now())).lastrowid
            conn.commit()
        return routing_full(conn, rid)
    finally:
        conn.close()


@router.patch("/api/routings/{rtg_id}")
def update_routing(rtg_id: int, body: RtgIn):
    conn = get_conn()
    try:
        r = _rtg(conn, rtg_id)
        if r["stat"] == "OBSOLETE":
            raise HTTPException(400, f"Revision {r['rev']} is obsolete — copy it to a new revision")
        dfrom = None if "dfrom" in body.clear else (body.dfrom if body.dfrom is not None else r["dfrom"])
        dto = None if "dto" in body.clear else (body.dto if body.dto is not None else r["dto"])
        dfrom, dto = dfrom or None, dto or None
        _check_dates(dfrom, dto)
        if r["stat"] == "RELEASED":
            _check_overlap(conn, r, dfrom, dto, "rtg")
        sets, vals = ["dfrom = ?", "dto = ?"], [dfrom, dto]
        if body.note is not None or "note" in body.clear:
            sets.append("note = ?"); vals.append(None if "note" in body.clear else (body.note.strip() or None))
        if body.rev and body.rev.strip().upper() != r["rev"]:
            if r["stat"] != "DRAFT":
                raise HTTPException(400, "Only a draft revision can be renamed")
            sets.append("rev = ?"); vals.append(_check_rev(conn, r["sku"], body.rev, "rtg"))
        with audit.track(conn, "rtg", "id = ?", (rtg_id,)):
            conn.execute(f"UPDATE rtg SET {', '.join(sets)} WHERE id = ?", (*vals, rtg_id))
            conn.commit()
        return routing_full(conn, rtg_id)
    finally:
        conn.close()


class OpLabIn(BaseModel):
    lab: str                           # labour type code
    npeop: float = 1
    setup: float = 0
    run: float = 0


class OpIn(BaseModel):
    opr: Optional[int] = None          # empty = 10, 20, 30… in the order given
    name: str
    ccn: str                           # cost centre code
    setup: float = 0
    run: float = 0
    wait: float = 0
    note: Optional[str] = None
    labour: List[OpLabIn] = []
    sub: Optional[str] = None          # subcontractor code: the operation is done outside
    sprice: Optional[float] = None     # its price per unit (base currency)
    slead: Optional[int] = None        # its lead time, days


@router.put("/api/routings/{rtg_id}/ops")
def save_ops(rtg_id: int, ops: List[OpIn]):
    """The operations of a draft routing, with their labour, all at once."""
    conn = get_conn()
    try:
        r = _rtg(conn, rtg_id)
        if r["stat"] != "DRAFT":
            raise HTTPException(400, f"Revision {r['rev']} is {r['stat'].lower()} — only a draft is edited "
                                     "(copy it to a new revision)")
        rows, seen = [], set()
        for n, o in enumerate(ops, start=1):
            opr = o.opr or n * 10
            if opr in seen:
                raise HTTPException(400, f"Operation {opr} is twice in the routing")
            seen.add(opr)
            if not (o.name or "").strip():
                raise HTTPException(400, f"Operation {opr}: a name (Cut, Weld, Paint…)")
            c = conn.execute("SELECT id FROM ccn WHERE code = ?", ((o.ccn or "").strip().upper(),)).fetchone()
            if not c:
                raise HTTPException(400, f"Operation {opr}: unknown cost centre {o.ccn}")
            if min(o.setup, o.run, o.wait) < 0:
                raise HTTPException(400, f"Operation {opr}: times cannot be negative")
            labs = []
            for l in o.labour:
                b = conn.execute("SELECT id FROM lab WHERE code = ?", ((l.lab or "").strip().upper(),)).fetchone()
                if not b:
                    raise HTTPException(400, f"Operation {opr}: unknown labour type {l.lab}")
                if l.npeop <= 0 or min(l.setup, l.run) < 0:
                    raise HTTPException(400, f"Operation {opr}, {l.lab}: people above 0, times 0 or more")
                labs.append((b["id"], l.npeop, l.setup, l.run))
            sub = None
            if (o.sub or "").strip():
                t = conn.execute("SELECT id, role FROM trd WHERE code = ?", (o.sub.strip().upper(),)).fetchone()
                if not t or not any(x in (t["role"] or "") for x in "MS"):
                    raise HTTPException(400, f"Operation {opr}: {o.sub} is not a subcontractor (role M) or supplier")
                if labs:
                    raise HTTPException(400, f"Operation {opr}: a subcontracted operation has no labour of ours")
                if o.sprice is None or o.sprice < 0 or (o.slead or 0) < 0:
                    raise HTTPException(400, f"Operation {opr}: the subcontract price per unit (0 or more) and lead time")
                sub = (t["id"], o.sprice, o.slead or 0)
            rows.append((opr, o.name.strip(), c["id"], 0 if sub else o.setup, 0 if sub else o.run, o.wait,
                         (o.note or "").strip() or None, labs, sub))
        with audit.track(conn, "rto", "rtg = ?", (rtg_id,), key=("opr",)), \
                audit.track(conn, "rtl", "rto IN (SELECT id FROM rto WHERE rtg = ?)", (rtg_id,)):
            conn.execute("DELETE FROM rtl WHERE rto IN (SELECT id FROM rto WHERE rtg = ?)", (rtg_id,))
            conn.execute("DELETE FROM rto WHERE rtg = ?", (rtg_id,))
            for opr, name, ccn, setup, run, wait, note, labs, sub in sorted(rows, key=lambda r: r[0]):
                oid = conn.execute("INSERT INTO rto (rtg, opr, name, ccn, setup, run, wait, note, sub, sprice, slead) "
                                   "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                                   (rtg_id, opr, name, ccn, setup, run, wait, note, *(sub or (None, None, None)))).lastrowid
                conn.executemany("INSERT INTO rtl (rto, lab, npeop, setup, run) VALUES (?, ?, ?, ?, ?)",
                                 [(oid, *l) for l in labs])
            conn.commit()
        return routing_full(conn, rtg_id)
    finally:
        conn.close()


@router.post("/api/routings/{rtg_id}/copy", status_code=201)
def copy_routing(rtg_id: int, body: RtgIn, request: Request):
    conn = get_conn()
    try:
        r = _rtg(conn, rtg_id)
        target = _part(conn, body.sku)["sku"] if body.sku else r["sku"]
        if target != r["sku"] and (_part(conn, target)["ptyp"] or "B").upper() not in MADE_TYPES:
            raise HTTPException(400, f"{target} is a bought part — set its type to Made first")
        rev = _check_rev(conn, target, body.rev, "rtg")
        _check_dates(body.dfrom, body.dto)
        with audit.track(conn, "rtg", "sku = ?", (target,)):
            nid = conn.execute("INSERT INTO rtg (sku, rev, dfrom, dto, note, cre, dcre) VALUES (?, ?, ?, ?, ?, ?, ?)",
                               (target, rev, body.dfrom or None, body.dto or None,
                                (body.note or "").strip() or f"Copied from {r['sku']} rev {r['rev']}",
                                auth.me_id(request), audit.now())).lastrowid
            for o in conn.execute("SELECT * FROM rto WHERE rtg = ? ORDER BY opr", (rtg_id,)).fetchall():
                oid = conn.execute("INSERT INTO rto (rtg, opr, name, ccn, setup, run, wait, note, sub, sprice, slead) "
                                   "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                                   (nid, o["opr"], o["name"], o["ccn"], o["setup"], o["run"], o["wait"], o["note"],
                                    o["sub"], o["sprice"], o["slead"])).lastrowid
                conn.execute("INSERT INTO rtl (rto, lab, npeop, setup, run) SELECT ?, lab, npeop, setup, run FROM rtl "
                             "WHERE rto = ?", (oid, o["id"]))
            conn.commit()
        return routing_full(conn, nid)
    finally:
        conn.close()


@router.post("/api/routings/{rtg_id}/action")
def routing_action(rtg_id: int, body: ActionIn, request: Request):
    conn = get_conn()
    try:
        r = _rtg(conn, rtg_id)
        act = (body.action or "").lower()
        if act == "release":
            if r["stat"] != "DRAFT":
                raise HTTPException(400, f"Revision {r['rev']} is {r['stat'].lower()}")
            if not conn.execute("SELECT 1 FROM rto WHERE rtg = ?", (rtg_id,)).fetchone():
                raise HTTPException(400, "A routing needs at least one operation")
            _check_overlap(conn, r, r["dfrom"], r["dto"], "rtg")
            sets, vals = "stat = 'RELEASED', drel = ?, urel = ?", [audit.now(), auth.me_id(request)]
        elif act == "obsolete":
            if r["stat"] != "RELEASED":
                raise HTTPException(400, "Only a released revision is made obsolete")
            sets, vals = "stat = 'OBSOLETE'", []
        elif act == "draft":
            if r["stat"] == "DRAFT":
                raise HTTPException(400, f"Revision {r['rev']} is a draft already")
            sets, vals = "stat = 'DRAFT', drel = NULL, urel = NULL", []
        else:
            raise HTTPException(400, "Action is release, obsolete or draft")
        with audit.track(conn, "rtg", "id = ?", (rtg_id,)):
            conn.execute(f"UPDATE rtg SET {sets} WHERE id = ?", (*vals, rtg_id))
            conn.commit()
        return routing_full(conn, rtg_id)
    finally:
        conn.close()


@router.delete("/api/routings/{rtg_id}")
def delete_routing(rtg_id: int):
    conn = get_conn()
    try:
        r = _rtg(conn, rtg_id)
        if r["stat"] != "DRAFT":
            raise HTTPException(400, f"Revision {r['rev']} is {r['stat'].lower()} — make it obsolete instead")
        with audit.track(conn, "rtg", "id = ?", (rtg_id,)):
            conn.execute("DELETE FROM rtl WHERE rto IN (SELECT id FROM rto WHERE rtg = ?)", (rtg_id,))
            conn.execute("DELETE FROM rto WHERE rtg = ?", (rtg_id,))
            conn.execute("DELETE FROM rtg WHERE id = ?", (rtg_id,))
            conn.commit()
        return {"deleted": rtg_id}
    finally:
        conn.close()
