"""Freyja — part options (1.1): one model, the choices a customer can make.

A made part (the model, e.g. TITRACK) gets options: Size, Colour, Wheels… An
option is only a parameter; what makes it real is the parts behind each of its
choices, which change the model's bill of materials:

  A  add          Colour = Red   -> + PAINT-RED (the painting is a part)
  R  instead of   Wheels = Zipp  -> WHEEL-ZIPP instead of WHEEL-STD
  X  leave out    Pedals = None  -> without PEDAL-STD

A change can be tied to a second choice (wth = 'SIZE=L'): a frame bought
already painted is one part per size and colour.

Two choices can exclude each other (nogo = 'WHL=ZIPP'): asked together, they are refused.
So are choices whose parts do not fit each other (partspecs.py): that needs no rule here.

What is sold is a build: a part of its own with its own released bill of
materials and routing, numbered model - size + counter: TITRACK-M001, TITRACK-M002.
The size is the choice of the option ticked "in the part number" (opt.fsku); with
none ticked it is TITRACK-001. So its stock, its average cost, its manufacturing
orders and MRP are those of that build and never mixed with another one. The same
choices give the same build again, as long as they still give the same bill of
materials and routing; else a new one is made and the old one stays as it was sold.

A quotation only keeps the choices (orl.opts, the line stays on the model); the
build is made when the quotation is accepted, or on a sales order line. Nobody
gets a part number for having looked.

  par.mdl    the model a build comes from
  par.opts   its choices, [{"o": "SIZE", "on": "Size", "v": "L", "vn": "Large", "p": 0}, …]:
             a shop or a report reads the size here, never in the part number
  par.optp   what its choices add to the price, base currency

Price of a build: its own price if it has one; else the model's fixed price plus
its options; else (rules on cost) its own cost, which holds its parts already.
"""
import json
import re
from typing import Dict, List, Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

import audit
import auth
import manufacturing as mfg
import partspecs
import pricing
import units
from core import begin_write, get_conn, resolve_sku

router = APIRouter()

HEX = re.compile(r"^#[0-9A-Fa-f]{6}$")
PIC = re.compile(r"^[0-9a-f]{20}\.(png|webp|jpg)$")
CODE = re.compile(r"^[A-Z0-9][A-Z0-9_.]{0,11}$")
ACTS = ("A", "R", "X")
MAX_SKU = 40


# ═════════════════════════════ Reading ═════════════════════════════

def has_options(conn, sku) -> bool:
    return conn.execute("SELECT 1 FROM opt WHERE sku = ? LIMIT 1", (sku,)).fetchone() is not None


def needs_choices(conn, sku) -> bool:
    """The model cannot be sold or made as such: something has to be chosen."""
    return conn.execute("SELECT 1 FROM opt WHERE sku = ? AND freq = 1 LIMIT 1", (sku,)).fetchone() is not None


def options_of(conn, sku):
    out = []
    for o in conn.execute("SELECT * FROM opt WHERE sku = ? ORDER BY sort, id", (sku,)).fetchall():
        d = {"code": o["code"], "name": o["name"], "required": bool(o["freq"]), "group": o["grp"], "in_sku": bool(o["fsku"]), "in_name": bool(o["fname"]),
             "swap": bool(o["fswp"]), "minutes": o["wmin"], "values": []}
        for v in conn.execute("SELECT * FROM opv WHERE opt = ? ORDER BY sort, id", (o["id"],)).fetchall():
            lines = [dict(l) for l in conn.execute(
                "SELECT l.act, l.sku, l.old, l.qty, l.opr, l.wth, p.name, q.name AS old_name FROM opl l "
                "LEFT JOIN par p ON p.sku = l.sku LEFT JOIN par q ON q.sku = l.old WHERE l.opv = ? ORDER BY l.line", (v["id"],))]
            d["values"].append({"code": v["code"], "name": v["name"], "price": v["price"] or 0, "default": bool(v["fdef"]),
                                "active": bool(v["fact"]), "lines": lines, "not_with": (v["nogo"] or "").split(",") if v["nogo"] else [],
                                "note": v["note"], "weeks": v["wks"], "swatch": v["swa"], "pictures": json.loads(v["pics"] or "[]"),
                                "moves": json.loads(v["moves"] or "[]")})
        out.append(d)
    return out


def _model(conn, sku):
    real = resolve_sku(conn, sku)
    if not real:
        raise HTTPException(404, f"Part {sku} not found")
    return conn.execute("SELECT * FROM par WHERE sku = ?", (real,)).fetchone()


def _builds(conn, sku):
    return [{"sku": r["sku"], "name": r["name"], "opts": json.loads(r["opts"] or "[]"), "onhand": r["onhand"]}
            for r in conn.execute("SELECT p.sku, p.name, p.opts, COALESCE((SELECT SUM(qty) FROM stk WHERE sku = p.sku), 0) AS onhand "
                                  "FROM par p WHERE p.mdl = ? ORDER BY p.sku", (sku,))]


def full(conn, p):
    import currency
    bom = mfg.applicable(conn, p["sku"])
    return {"sku": p["sku"], "name": p["name"], "ptyp": p["ptyp"] or "B", "model": p["mdl"],
            "web": {"on": bool(p["fweb"]), "weeks": p["wwks"], "picture": p["wpic"]},
            "choices": json.loads(p["opts"] or "[]"), "cur": currency.base_code(conn),
            "bom_rev": bom["rev"] if bom else None,
            "bom": [{"sku": l["sku"], "name": l["name"], "qty": l["qty"]} for l in mfg._lines(conn, bom["id"])] if bom else [],
            "options": options_of(conn, p["sku"]), "builds": _builds(conn, p["sku"])}


@router.get("/api/parts/{sku}/options")
def get_options(sku: str):
    conn = get_conn()
    try:
        return full(conn, _model(conn, sku))
    finally:
        conn.close()


# ═════════════════════════════ Saving ═════════════════════════════

class ChangeIn(BaseModel):
    act: str = "A"                   # A add · R instead of · X leave out
    sku: Optional[str] = None        # A / R: the part that comes in
    old: Optional[str] = None        # R / X: the part of the model's bill of materials it touches
    qty: Optional[float] = None      # A: per piece made (empty = 1). R: empty = the quantity it replaces
    opr: Optional[int] = None        # operation it is used at
    wth: Optional[str] = None        # only together with another choice: 'SIZE=L'


class PictureIn(BaseModel):
    file: str                        # as POST /api/website/pictures returned it
    z: int = 1                       # layer: a higher one lies on top
    wth: Optional[str] = None        # only together with another choice: 'BAR=DROP'


class MoveIn(BaseModel):
    """This choice shifts the layers first..last of the picture: a longer stem carries the handlebar further."""
    first: int
    last: int
    x: float = 0                     # % of the picture's width, to the right
    y: float = 0                     # % of its height, down


class ValueIn(BaseModel):
    code: str
    name: Optional[str] = None
    price: float = 0                 # added to the model's price, base currency (can be negative)
    default: bool = False
    active: bool = True
    lines: List[ChangeIn] = []
    not_with: List[str] = []         # choices of other options it does not go with: ['WHL=ZIPP']
    note: Optional[str] = None
    weeks: Optional[int] = None
    swatch: Optional[str] = None
    pictures: List[PictureIn] = []
    moves: List[MoveIn] = []


class OptionIn(BaseModel):
    code: str
    name: Optional[str] = None
    required: bool = True
    group: Optional[str] = None      # heading it is shown under
    in_sku: bool = False             # its choice goes into the build's part number
    in_name: bool = False            # … and this one into its name
    swap: bool = False               # can be changed on a finished build (swaps.py)
    minutes: Optional[int] = None    # … and how long it takes
    values: List[ValueIn] = []


def _code(v, what):
    c = (v or "").strip().upper().replace(" ", "_")
    if not CODE.match(c):
        raise HTTPException(400, f"{what} {v or '(empty)'}: a code is 1 to 12 letters, digits, _ or .")
    return c


def _clean(conn, p, options):
    """The grid checked and normalised. Every message says where the problem is."""
    opts, seen = [], set()
    for o in options:
        oc = _code(o.code, "Option")
        if oc in seen:
            raise HTTPException(400, f"Option {oc} is there twice")
        seen.add(oc)
        vals, vseen = [], set()
        for v in o.values:
            vc = _code(v.code, f"{oc}: choice")
            if vc in vseen:
                raise HTTPException(400, f"{oc}: choice {vc} is there twice")
            vseen.add(vc)
            vals.append((vc, v))
        if not vals:
            raise HTTPException(400, f"Option {oc} has no choice yet")
        if sum(1 for _c, v in vals if v.default) > 1:
            raise HTTPException(400, f"{oc}: only one choice can be the default")
        if o.minutes is not None and not 0 <= o.minutes <= 600:
            raise HTTPException(400, f"{oc}: the minutes to change it are 0 to 600")
        opts.append((oc, o, vals))
    if sum(1 for _c, o, _v in opts if o.in_sku) > 1:
        raise HTTPException(400, "Only one option goes into the part number")
    known = {f"{oc}={vc}": oc for oc, _o, vals in opts for vc, _v in vals}

    def other(ref, oc, at, what):
        w = (ref or "").strip().upper().replace(" ", "")
        if not w:
            return None
        if w not in known:
            raise HTTPException(400, f"{at}: '{what}' {w} is not a choice of this part")
        if known[w] == oc:
            raise HTTPException(400, f"{at}: '{what}' has to be a choice of another option")
        return w

    out = []
    for oc, o, vals in opts:
        cv = []
        for vc, v in vals:
            lines = []
            for l in v.lines:
                at = f"{oc} = {vc}"
                act = (l.act or "A").upper()
                if act not in ACTS:
                    raise HTTPException(400, f"{at}: a change is A (add), R (instead of) or X (leave out)")
                new = old = None
                if act in ("A", "R"):
                    new = resolve_sku(conn, l.sku or "")
                    if not new:
                        raise HTTPException(400, f"{at}: part {l.sku or '(empty)'} not found — create it first")
                    q = conn.execute("SELECT mdl FROM par WHERE sku = ?", (new,)).fetchone()
                    if new == p["sku"] or q["mdl"] == p["sku"]:
                        raise HTTPException(400, f"{at}: {new} cannot be a component of itself")
                if act in ("R", "X"):
                    old = resolve_sku(conn, l.old or "")
                    if not old:
                        raise HTTPException(400, f"{at}: say which component it {'replaces' if act == 'R' else 'leaves out'}")
                qty = l.qty
                if act == "X":
                    qty = None
                elif qty is None:
                    qty = 1.0 if act == "A" else None
                if qty is not None:
                    if qty <= 0:
                        raise HTTPException(400, f"{at}: the quantity of {new} has to be above zero")
                    qty = round(qty, 6)
                wth = other(l.wth, oc, at, "only with")
                lines.append((act, new, old, qty, l.opr, wth))
            at = f"{oc} = {vc}"
            nogo = list(dict.fromkeys(x for x in (other(n, oc, at, "does not go with") for n in v.not_with) if x))
            if v.weeks is not None and not 0 <= v.weeks <= 104:
                raise HTTPException(400, f"{at}: the extra weeks are 0 to 104")
            if v.swatch and not HEX.match(v.swatch):
                raise HTTPException(400, f"{at}: the colour dot is like #c9281e")
            pics = []
            for q in v.pictures:
                if not PIC.match(q.file):
                    raise HTTPException(400, f"{at}: {q.file} is not a picture of the website")
                pics.append({"file": q.file, "z": max(0, min(99, q.z)), "wth": other(q.wth, oc, at, "only with")})
            moves = []
            for q in v.moves:
                if not (0 <= q.first <= q.last <= 99 and abs(q.x) <= 50 and abs(q.y) <= 50):
                    raise HTTPException(400, f"{at}: a move goes from a layer to the same or a higher one (0 to 99), by at most 50 %")
                if q.x or q.y:
                    moves.append({"first": q.first, "last": q.last, "x": round(q.x, 3), "y": round(q.y, 3)})
            cv.append({"moves": json.dumps(moves) if moves else None, "nogo": ",".join(nogo) or None, "note": (v.note or "").strip()[:80] or None, "wks": v.weeks or None,
                       "swa": v.swatch or None, "pics": json.dumps(pics) if pics else None, "code": vc, "name": (v.name or "").strip() or vc, "price": round(v.price or 0, 4),
                       "fdef": 1 if v.default else 0, "fact": 1 if v.active else 0, "lines": lines})
        out.append({"code": oc, "name": (o.name or "").strip() or oc.capitalize(), "freq": 1 if o.required else 0,
                    "grp": (o.group or "").strip()[:40] or None, "fsku": 1 if o.in_sku else 0, "fname": 1 if o.in_name else 0,
                    "fswp": 1 if o.swap else 0, "wmin": (o.minutes or None) if o.swap else None, "values": cv})
    start = {f"{o['code']}={v['code']}": v for o in out for v in o["values"] if v["fdef"]}
    for k, v in start.items():
        for n in (v["nogo"] or "").split(","):
            if n in start:
                raise HTTPException(400, f"The default choices do not go together: {k} and {n}")
    return out


def _track(conn, sku):
    return audit.tracks(
        audit.track(conn, "opt", "sku = ?", (sku,)),
        audit.track(conn, "opv", "opt IN (SELECT id FROM opt WHERE sku = ?)", (sku,)),
        audit.track(conn, "opl", "opv IN (SELECT v.id FROM opv v JOIN opt o ON o.id = v.opt WHERE o.sku = ?)", (sku,),
                    key=("opv", "line")))


def _write(conn, sku, grid):
    """Options and choices are kept by code (their history follows them); their part changes are rewritten."""
    keep = {}
    old = {r["code"]: r["id"] for r in conn.execute("SELECT id, code FROM opt WHERE sku = ?", (sku,))}
    for n, o in enumerate(grid, start=1):
        oid = old.pop(o["code"], None)
        if oid:
            conn.execute("UPDATE opt SET name = ?, freq = ?, sort = ?, grp = ?, fsku = ?, fname = ?, fswp = ?, wmin = ? WHERE id = ?",
                         (o["name"], o["freq"], n * 10, o["grp"], o["fsku"], o["fname"], o["fswp"], o["wmin"], oid))
        else:
            oid = conn.execute("INSERT INTO opt (sku, code, name, freq, sort, grp, fsku, fname, fswp, wmin) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                               (sku, o["code"], o["name"], o["freq"], n * 10, o["grp"], o["fsku"], o["fname"], o["fswp"], o["wmin"])).lastrowid
        keep[oid] = o
    for oid in old.values():
        wipe_option(conn, oid)
    for oid, o in keep.items():
        have = {r["code"]: r["id"] for r in conn.execute("SELECT id, code FROM opv WHERE opt = ?", (oid,))}
        for n, v in enumerate(o["values"], start=1):
            vid = have.pop(v["code"], None)
            if vid:
                conn.execute("UPDATE opv SET name = ?, price = ?, fdef = ?, fact = ?, sort = ? WHERE id = ?",
                             (v["name"], v["price"], v["fdef"], v["fact"], n * 10, vid))
                conn.execute("DELETE FROM opl WHERE opv = ?", (vid,))
            else:
                vid = conn.execute("INSERT INTO opv (opt, code, name, price, fdef, fact, sort) VALUES (?, ?, ?, ?, ?, ?, ?)",
                                   (oid, v["code"], v["name"], v["price"], v["fdef"], v["fact"], n * 10)).lastrowid
            conn.execute("UPDATE opv SET nogo = ?, note = ?, wks = ?, swa = ?, pics = ?, moves = ? WHERE id = ?",
                         (v["nogo"], v["note"], v["wks"], v["swa"], v["pics"], v["moves"], vid))
            conn.executemany("INSERT INTO opl (opv, line, act, sku, old, qty, opr, wth) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                             [(vid, i * 10, *l) for i, l in enumerate(v["lines"], start=1)])
        for vid in have.values():
            conn.execute("DELETE FROM opl WHERE opv = ?", (vid,))
            conn.execute("DELETE FROM opv WHERE id = ?", (vid,))


def wipe_option(conn, oid):
    conn.execute("DELETE FROM opl WHERE opv IN (SELECT id FROM opv WHERE opt = ?)", (oid,))
    conn.execute("DELETE FROM opv WHERE opt = ?", (oid,))
    conn.execute("DELETE FROM opt WHERE id = ?", (oid,))


def wipe(conn, sku):
    for r in conn.execute("SELECT id FROM opt WHERE sku = ?", (sku,)).fetchall():
        wipe_option(conn, r["id"])


def _check_model(p):
    if p["mdl"]:
        raise HTTPException(400, f"{p['sku']} is a build of {p['mdl']} — its options are set on {p['mdl']}")
    t = (p["ptyp"] or "B").upper()
    if t not in mfg.MADE_TYPES or (t == "K" and not p["kmake"]):
        raise HTTPException(400, f"{p['sku']} is not a made part — set its type to Made in Parts info first: "
                                 "the options change what it is made of")


@router.put("/api/parts/{sku}/options")
def save_options(sku: str, options: List[OptionIn]):
    """The whole grid at once. Orders and builds already made are not touched."""
    conn = begin_write(get_conn())
    try:
        p = _model(conn, sku)
        if options:
            _check_model(p)
        grid = _clean(conn, p, options)
        trk = _track(conn, p["sku"]).start()
        _write(conn, p["sku"], grid)
        conn.commit()
        trk.done()
        return full(conn, p)
    finally:
        conn.close()


class CopyIn(BaseModel):
    source: str                      # the part to copy the options from


@router.post("/api/parts/{sku}/options/copy")
def copy_options(sku: str, body: CopyIn):
    """The options of another model, on a model that has none yet (then adapt them)."""
    conn = begin_write(get_conn())
    try:
        p, src = _model(conn, sku), _model(conn, body.source)
        _check_model(p)
        if has_options(conn, p["sku"]):
            raise HTTPException(400, f"{p['sku']} has options already — copying is for a part that has none")
        opts = options_of(conn, src["sku"])
        if not opts:
            raise HTTPException(400, f"{src['sku']} has no options to copy")
        grid = _clean(conn, p, [OptionIn(**o) for o in opts])
        trk = _track(conn, p["sku"]).start()
        _write(conn, p["sku"], grid)
        conn.commit()
        trk.done()
        return full(conn, p)
    finally:
        conn.close()


# ═════════════════════════════ A build ═════════════════════════════

def resolve(conn, p, choices: Dict[str, Optional[str]]):
    """Choices {'SIZE': 'L'} checked against the options: the chosen ones, what they
    add to the price, and the bill of materials they give (its batch and lines)."""
    asked = {(k or "").strip().upper(): (v or "").strip().upper() for k, v in (choices or {}).items()}
    opts = options_of(conn, p["sku"])
    if not opts:
        raise HTTPException(400, f"{p['sku']} has no options")
    chosen, picked, todo = [], set(), []
    for o in opts:
        v = asked.pop(o["code"], "")
        if not v:
            if o["required"]:
                raise HTTPException(400, f"{p['sku']}: choose the {o['name'].lower()} "
                                         f"({', '.join(x['code'] for x in o['values'] if x['active'])})")
            continue
        x = next((x for x in o["values"] if x["code"] == v), None)
        if not x or not x["active"]:
            raise HTTPException(400, f"{p['sku']}: {v} is not a choice of {o['name']} "
                                     f"({', '.join(x['code'] for x in o['values'] if x['active'])})")
        chosen.append({"o": o["code"], "on": o["name"], "v": x["code"], "vn": x["name"], "p": x["price"]})
        picked.add(f"{o['code']}={x['code']}")
        todo += [(f"{o['name']} {x['name']}", l) for l in x["lines"]]
    if asked:
        raise HTTPException(400, f"{p['sku']} has no option {', '.join(sorted(asked))}")
    label = {f"{c['o']}={c['v']}": f"{c['on']} {c['vn']}" for c in chosen}
    for o in opts:
        for x in o["values"]:
            me = f"{o['code']}={x['code']}"
            clash = next((n for n in x["not_with"] if me in picked and n in picked), None)
            if clash:
                raise HTTPException(400, f"{p['sku']}: {label[me]} does not go with {label[clash]}")
    todo = [(at, l) for at, l in todo if not l["wth"] or l["wth"] in picked]

    bom = mfg.applicable(conn, p["sku"])
    batch = bom["qty"] if bom else 1.0
    lines = [{"sku": l["sku"], "qty": l["qty"], "scrap": l["scrap"], "fphan": l["fphan"], "fbfl": l["fbfl"], "opr": l["opr"],
              "note": l["note"]} for l in mfg._lines(conn, bom["id"])] if bom else []
    base = list(lines)                               # a choice changes the model's components, never another choice's
    for at, l in todo:
        if l["act"] == "A":
            continue
        hit = [b for b in base if b["sku"] == l["old"]]
        if not hit:
            again = any(x["sku"] == l["old"] for x in (mfg._lines(conn, bom["id"]) if bom else []))
            raise HTTPException(400, f"{at}: {l['old']} " + ("is already changed by another choice" if again else
                                     f"is not in the bill of materials of {p['sku']}"))
        for b in hit:
            base.remove(b)
            i = next(n for n, x in enumerate(lines) if x is b)
            if l["act"] == "X":
                lines.pop(i)
            else:
                lines[i] = {**b, "sku": l["sku"], "qty": l["qty"] * batch if l["qty"] is not None else b["qty"],
                            "opr": l["opr"] or b["opr"], "fphan": 0}
    for _at, l in todo:
        if l["act"] == "A":
            lines.append({"sku": l["sku"], "qty": l["qty"] * batch, "scrap": 0, "fphan": 0, "fbfl": 0, "opr": l["opr"], "note": None})
    if not lines:
        raise HTTPException(400, f"{p['sku']} with these choices has no component — give it a released bill of materials, "
                                 "or parts on its choices")
    bad = partspecs.problems(conn, [p["sku"]] + [l["sku"] for l in lines])
    if bad:
        raise HTTPException(400, f"{p['sku']}: " + " · ".join(bad[:3]))
    return {"choices": chosen, "extra": round(sum(c["p"] or 0 for c in chosen), 4), "batch": batch, "lines": lines}


# ───────── the specs behind the choices ─────────

def fit_parts(conn, sku, opts=None):
    """Every part a build of this model can hold, with its specs and when it is there: "on" = the choice that
    brings it (None = always), "with" = and this other choice too, "off" = the choices that take it out."""
    bom = mfg.applicable(conn, sku)
    base = {s: {"sku": s, "on": None, "with": None, "off": []} for s in [sku] + ([l["sku"] for l in mfg._lines(conn, bom["id"])] if bom else [])}
    more = {}
    for o in opts if opts is not None else options_of(conn, sku):
        for v in o["values"]:
            on = f"{o['code']}={v['code']}"
            for l in v["lines"]:
                if l["act"] != "A" and l["old"] in base and v["active"]:
                    base[l["old"]]["off"].append([on, l["wth"]])
                if l["act"] != "X" and v["active"]:
                    more[l["sku"], on, l["wth"]] = {"sku": l["sku"], "on": on, "with": l["wth"], "off": []}
    out = [*base.values(), *more.values()]
    sp = partspecs.load(conn, [q["sku"] for q in out])
    return [{**q, **sp[q["sku"]]} for q in out if q["sku"] in sp]


def there(q, picked):
    """Is this part of fit_parts() in the build with these choices ({'SIZE=L', …})?"""
    return (not q["on"] or q["on"] in picked) and (not q["with"] or q["with"] in picked) and \
        not any(on in picked and (not w or w in picked) for on, w in q["off"])


def gaps(conn, sku, picked=None, opts=None):
    """Specs a limit asks for and nobody filled in: allowed, but said. picked = the choices of one build ({'WHL=DT', …});
    without it, every choice offered. A spec counts as forgotten when the other choices of the same option have it, or
    when no part of the model has it at all. A mudguard's limit is not a gap on a bike sold without mudguards."""
    opts = opts if opts is not None else options_of(conn, sku)
    parts, nm, out = fit_parts(conn, sku, opts), None, []
    now = [q for q in parts if picked is None or there(q, picked)]
    for act, spec in dict.fromkeys((a if a == "IN" else "NUM", s) for q in now for a, s, _w in q["needs"]):
        nm = nm or partspecs.names(conn)
        asks = {q["sku"] for q in now if any(s == spec for _a, s, _w in q["needs"])}
        # text where a number is asked ("deep") cannot be compared: as good as empty
        has = [q for q in parts if spec in q["is"] and (act == "IN" or any(partspecs._num(x) is not None for x in q["is"][spec]))]
        if not [q for q in has if asks - {q["sku"]}]:
            out.append(f"{partspecs.low(nm[spec])}: {', '.join(sorted(asks))} has a limit on it, but no part says what it is")
            continue
        for o in opts:
            mine = {q["on"] for q in has if (q["on"] or "").startswith(o["code"] + "=")}
            swaps = any(l["old"] in {q["sku"] for q in has if not q["on"]} for v in o["values"] for l in v["lines"] if l["act"] == "R")
            if not mine and not swaps:
                continue
            for v in o["values"]:
                on = f"{o['code']}={v['code']}"
                brings = {l["sku"] for l in v["lines"] if l["act"] != "X"}
                if v["active"] and brings and on not in mine and not brings & asks and (picked is None or on in picked):
                    out.append(f"{partspecs.low(nm[spec])} is not filled in on {', '.join(sorted(brings))} ({say(o['name'], v['name'])})")
    return list(dict.fromkeys(out))


def fit_of(conn, sku, choices):
    """For a quotation still open: {"bad": why it can no longer be made, "gaps": what could not be checked}."""
    bad = None
    try:
        resolve(conn, _model(conn, sku), choices)
    except HTTPException as x:
        bad = str(x.detail)
    return {"bad": bad, "gaps": gaps(conn, sku, {f"{o}={v}" for o, v in choices.items() if v})}


def goes_with(conn, bike, sku):
    """A part sold for a bike on the same document (a spare wheel): what does not fit, in words. bike = its order line."""
    try:
        if bike["opts"]:
            held = [l["sku"] for l in resolve(conn, _model(conn, bike["sku"]), json.loads(bike["opts"]))["lines"]]
        else:
            b = mfg.applicable(conn, bike["sku"])
            held = [l["sku"] for l in mfg._lines(conn, b["id"])] if b else []
    except HTTPException:
        return None                                  # the bike itself cannot be made any more: its own line says so
    held = [bike["sku"], *held]
    was = set(partspecs.problems(conn, held))
    return " · ".join([p for p in partspecs.problems(conn, [*held, sku]) if p not in was][:3]) or None


def _bom_sig(batch, lines):
    return sorted((l["sku"], round(l["qty"] / batch, 6), l["scrap"] or 0, l["fphan"], l["fbfl"], l["opr"] or 0) for l in lines)


def _rtg_sig(conn, sku):
    r = mfg.applicable(conn, sku, table="rtg")
    if not r:
        return []
    out = []
    for o in conn.execute("SELECT * FROM rto WHERE rtg = ? ORDER BY opr", (r["id"],)).fetchall():
        labs = [tuple(x) for x in conn.execute("SELECT lab, npeop, setup, run FROM rtl WHERE rto = ? ORDER BY lab, id", (o["id"],))]
        out.append((o["opr"], o["name"], o["ccn"], o["setup"], o["run"], o["wait"], o["sub"], o["sprice"], o["slead"], labs))
    return out


def find(conn, p, r):
    """The build that already is exactly this one (same choices, same components, same routing), or None."""
    key = [(c["o"], c["v"]) for c in r["choices"]]
    want, rtg = _bom_sig(r["batch"], r["lines"]), _rtg_sig(conn, p["sku"])
    for b in conn.execute("SELECT sku, opts FROM par WHERE mdl = ? ORDER BY rowid DESC", (p["sku"],)).fetchall():
        if [(c["o"], c["v"]) for c in json.loads(b["opts"] or "[]")] != key:
            continue
        bom = mfg.applicable(conn, b["sku"])
        if bom and _bom_sig(bom["qty"], mfg._lines(conn, bom["id"])) == want and _rtg_sig(conn, b["sku"]) == rtg:
            return b["sku"]
    return None


def _new_sku(conn, p, r):
    """TITRACK-M001: the model, the choice of the option that goes in the number, a counter of its own."""
    o = conn.execute("SELECT code FROM opt WHERE sku = ? AND fsku = 1", (p["sku"],)).fetchone()
    part = next((c["v"] for c in r["choices"] if o and c["o"] == o["code"]), "")
    if part[-1:].isdigit():
        part += "-"                                  # size 54: TITRACK-54-001, never TITRACK-54001
    root = f"{p['sku']}-{part}"
    last = 0
    for x in conn.execute("SELECT sku FROM par WHERE substr(sku, 1, ?) = ? COLLATE NOCASE", (len(root), root)):
        tail = x["sku"][len(root):]
        if tail.isdigit():
            last = max(last, int(tail))
    sku = f"{root}{last + 1:03d}"
    if len(sku) > MAX_SKU:
        raise HTTPException(400, f"{sku} is over {MAX_SKU} characters — give the model a shorter part number")
    return sku


def say(option, value) -> str:
    """Colour Red, Saddle Black. With sixteen options, "Black" alone says nothing; "Pedals Flat pedals" says it twice."""
    return value if option.lower() in value.lower() else f"{option} {value}"


def label_of(r) -> str:
    """The whole configuration, every choice said once."""
    return " / ".join(say(c["on"], c["vn"]) for c in r["choices"])


# ═════════════════════════════ The picture of a configuration ═════════════════════════════
# The same see-through images the website stacks (freyja-block.html, paint()). A picture is kept as a list of
# layers, [{"f": file, "x": %, "y": %}, …], back to front. The files are named by their content and never change
# or go away, so a kept list shows the same bike for ever.

def picture(conn, model_sku, choices):
    """The layers for these choices ({'COL': 'RED', …}), or [] when the model has no picture."""
    m = conn.execute("SELECT wpic FROM par WHERE sku = ?", (model_sku,)).fetchone()
    if not m:
        return []
    layers, moves = [{"f": m["wpic"], "z": 0}] if m["wpic"] else [], []
    for r in conn.execute("SELECT o.code AS o, v.code AS v, v.pics, v.moves FROM opt o JOIN opv v ON v.opt = o.id WHERE o.sku = ? "
                          "ORDER BY o.sort, o.id", (model_sku,)):
        if choices.get(r["o"]) != r["v"]:
            continue
        for q in json.loads(r["pics"] or "[]"):
            o, _, v = (q.get("wth") or "").partition("=")
            if not o or choices.get(o) == v:
                layers.append({"f": q["file"], "z": q["z"]})
        moves += json.loads(r["moves"] or "[]")
    layers.sort(key=lambda q: q["z"])
    return [{"f": q["f"], **{k: round(sum(m[k] for m in moves if m["first"] <= q["z"] <= m["last"]), 3) for k in "xy"}} for q in layers]


def picture_of(conn, sku, opts=None):
    """Of an order line: a model with its choices (quotation), or a build, which knows its own."""
    if opts:
        return picture(conn, sku, json.loads(opts))
    p = conn.execute("SELECT mdl, opts FROM par WHERE sku = ?", (sku,)).fetchone()
    return picture(conn, p["mdl"], {c["o"]: c["v"] for c in json.loads(p["opts"] or "[]")}) if p and p["mdl"] else []


def freeze_pictures(conn, doc_id):
    """The document goes out: its lines keep the picture the customer sees, whatever is redrawn later."""
    for l in conn.execute("SELECT id, sku, opts FROM orl WHERE orh = ? AND ltyp = 'P' AND pic IS NULL AND sku IS NOT NULL", (doc_id,)).fetchall():
        conn.execute("UPDATE orl SET pic = ? WHERE id = ?", (json.dumps(picture_of(conn, l["sku"], l["opts"])), l["id"]))


def name_of(conn, p, r) -> str:
    """The build's name stays short, "Hollin G1 Medium, Harbour blue": the size, and the options ticked "in the
    name". The rest is its description."""
    show = [o["code"] for o in conn.execute("SELECT code FROM opt WHERE sku = ? AND (fsku = 1 OR fname = 1) ORDER BY fsku DESC, sort, id",
                                            (p["sku"],))]
    got = {c["o"]: c["vn"] for c in r["choices"]}
    short = ", ".join(got[c] for c in show if c in got)
    return f"{p['name']} {short}" if short else p["name"]


def rename_builds(conn):
    """Builds made before their name was shortened carried the whole configuration in it (once, at startup)."""
    for b in conn.execute("SELECT b.sku, b.name, b.opts, m.sku AS msku, m.name AS mname FROM par b JOIN par m ON m.sku = b.mdl "
                          "WHERE b.name LIKE '%' || ' — ' || '%'").fetchall():
        ch = json.loads(b["opts"] or "[]")
        old = [" / ".join(f"{c['on']} {c['vn']}" for c in ch), " / ".join(c["vn"] for c in ch)]
        if b["name"] in [f"{b['mname']} — {x}" for x in old]:           # untouched by hand
            r = {"choices": ch}
            conn.execute("UPDATE par SET name = ?, des = ? WHERE sku = ?",
                         (name_of(conn, {"sku": b["msku"], "name": b["mname"]}, r), label_of(r), b["sku"]))


def cost_of(conn, model_sku, choices, cur, qty=1):
    """What one of these would cost to make (components, machine, labour), or None when something is not known:
    the margin of a quotation line whose build does not exist yet."""
    import currency
    base = currency.base_code(conn)
    try:
        p = _model(conn, model_sku)
        r = resolve(conn, p, choices)
        total = 0.0
        for l in r["lines"]:
            b = pricing.bases(conn, l["sku"], None, base)
            c = next((b[k] for k in ("LC", "PP", "MC") if b[k] is not None), None)
            if c is None:
                return None
            total += c * l["qty"] * (1 + (l["scrap"] or 0) / 100) / r["batch"]
        rtg = mfg.applicable(conn, p["sku"], table="rtg")
        if rtg:
            rc = mfg.routing_cost(conn, p["sku"], qty, None, rtg["id"])
            total += ((rc["machine"] or 0) + (rc["labour"] or 0)) / (qty or 1)
    except HTTPException:
        return None                                  # a choice that no longer exists
    return pricing._conv(conn, total, base, cur)[0]


def for_quote(conn, model_sku, choices, loc_id, cur, customer_id, qty):
    """A quotation line on a model: (choices to keep, their names, the price proposed). The build is
    tried to price it, then undone: a quotation leaves no part behind."""
    p = _model(conn, model_sku)
    r = resolve(conn, p, choices)
    conn.execute("SAVEPOINT quote_try")
    try:
        b = build(conn, p["sku"], choices, None)
        price = pricing.price_for(conn, b, loc_id, cur, customer_id, qty=qty, quote=True)["price"]
    finally:
        conn.execute("ROLLBACK TO quote_try")
        conn.execute("RELEASE quote_try")
    return json.dumps({c["o"]: c["v"] for c in r["choices"]}), label_of(r), price


COPIED = ("ctg", "brd", "uni", "lvl", "vcls", "afam", "ptyp", "dsrc", "trk", "kprt", "kprc", "kmake")


def build(conn, model_sku, choices, user_id):
    """The part to put on the order for these choices: the existing build, or a new
    one. Writes on the caller's transaction and never commits."""
    p = _model(conn, model_sku)
    r = resolve(conn, p, choices)
    name, des = name_of(conn, p, r), label_of(r) or p["des"]
    opts = json.dumps(r["choices"], ensure_ascii=False)
    sku = find(conn, p, r)
    if sku:                                          # its option names and prices are today's; orders keep theirs
        conn.execute("UPDATE par SET opts = ?, optp = ?, name = ?, des = ? WHERE sku = ?", (opts, r["extra"], name, des, sku))
        return sku
    sku = _new_sku(conn, p, r)
    conn.execute(f"INSERT INTO par (sku, name, des, mdl, opts, optp, {', '.join(COPIED)}) "
                 f"VALUES (?, ?, ?, ?, ?, ?, {', '.join('?' * len(COPIED))})",
                 (sku, name, des, p["sku"], opts, r["extra"], *[p[c] for c in COPIED]))
    now = audit.now()
    bid = conn.execute("INSERT INTO bom (sku, rev, stat, qty, note, cre, dcre, drel, urel) VALUES (?, 'A', 'RELEASED', ?, ?, ?, ?, ?, ?)",
                       (sku, r["batch"], f"Made from the options of {p['sku']}", user_id, now, now, user_id)).lastrowid
    conn.executemany("INSERT INTO bml (bom, line, sku, qty, scrap, fphan, fbfl, opr, note) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                     [(bid, n * 10, l["sku"], round(l["qty"], 6), l["scrap"] or 0, l["fphan"], l["fbfl"], l["opr"], l["note"])
                      for n, l in enumerate(r["lines"], start=1)])
    rtg = mfg.applicable(conn, p["sku"], table="rtg")
    if rtg:
        nid = conn.execute("INSERT INTO rtg (sku, rev, stat, note, cre, dcre, drel, urel) VALUES (?, 'A', 'RELEASED', ?, ?, ?, ?, ?)",
                           (sku, f"Copied from {p['sku']} rev {rtg['rev']}", user_id, now, now, user_id)).lastrowid
        for o in conn.execute("SELECT * FROM rto WHERE rtg = ? ORDER BY opr", (rtg["id"],)).fetchall():
            oid = conn.execute("INSERT INTO rto (rtg, opr, name, ccn, setup, run, wait, note, sub, sprice, slead) "
                               "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                               (nid, o["opr"], o["name"], o["ccn"], o["setup"], o["run"], o["wait"], o["note"],
                                o["sub"], o["sprice"], o["slead"])).lastrowid
            conn.execute("INSERT INTO rtl (rto, lab, npeop, setup, run) SELECT ?, lab, npeop, setup, run FROM rtl WHERE rto = ?",
                         (oid, o["id"]))
    mfg.explode(conn, sku, r["batch"], None, bid)    # refuses a loop
    audit.write(conn, "par", sku, "*", None, f"build of {p['sku']}: " + ", ".join(f"{c['on']} {c['vn']}" for c in r["choices"]),
                "C", sku)
    return sku


# ═════════════════════════════ Preview (nothing is written) ═════════════════════════════

class ConfigureIn(BaseModel):
    choices: Dict[str, Optional[str]] = {}
    loc_id: Optional[int] = None
    customer: Optional[str] = None
    qty: float = 1
    quote: bool = False


@router.get("/api/models")
def models():
    """The parts sold with choices (they have options): what the configured line of a sale offers."""
    conn = get_conn()
    try:
        out = []
        for p in conn.execute("SELECT sku, name FROM par WHERE sku IN (SELECT sku FROM opt) ORDER BY name, sku").fetchall():
            first = {o["code"]: next((v["code"] for v in o["values"] if v["default"] and v["active"]), "") for o in options_of(conn, p["sku"])}
            out.append({"sku": p["sku"], "name": p["name"], "pic": picture(conn, p["sku"], first)})
        return out
    finally:
        conn.close()


@router.post("/api/parts/{sku}/configure")
def configure(sku: str, body: ConfigureIn):
    """What these choices give: components, price, the build it is or would be. It is
    tried on a transaction that is always undone, so the screen (and a web shop)
    see exactly what the order would get."""
    conn = begin_write(get_conn())
    try:
        import currency
        import swaps
        p = _model(conn, sku)
        r = resolve(conn, p, body.choices)
        known = find(conn, p, r)
        b = known or build(conn, p["sku"], body.choices, None)
        cur = currency.base_code(conn)
        if body.loc_id:
            l = conn.execute("SELECT cur FROM loc WHERE id = ?", (body.loc_id,)).fetchone()
            cur = (l["cur"] if l else None) or cur
        c = conn.execute("SELECT id FROM trd WHERE code = ?", (body.customer.strip(),)).fetchone() if body.customer else None
        pr = pricing.price_for(conn, b, body.loc_id, cur, c["id"] if c else None, qty=body.qty, quote=body.quote)
        names = {x["sku"]: x for x in conn.execute("SELECT sku, name, uni FROM par WHERE sku IN (%s)" %
                                                   ",".join("?" * len(r["lines"])), [x["sku"] for x in r["lines"]])}
        return {"model": p["sku"], "sku": b, "ready": swaps.ready(conn, p["sku"], b, body.loc_id), "exists": bool(known), "choices": r["choices"], "cur": cur,
                "price": pr["price"], "source": pr["source"], "notes": pr["notes"], "floor": pr["floor"],
                "pic": picture(conn, p["sku"], {c["o"]: c["v"] for c in r["choices"]}),
                "gaps": gaps(conn, p["sku"], {f"{c['o']}={c['v']}" for c in r["choices"]}),
                "lines": [{"sku": x["sku"], "name": names[x["sku"]]["name"], "uni": names[x["sku"]]["uni"],
                           "qty": round(x["qty"] / r["batch"], units.QDEC)} for x in r["lines"]]}
    finally:
        conn.rollback()
        conn.close()


# ═════════════════════════════ On the website ═════════════════════════════

class WebIn(BaseModel):
    on: bool = False
    weeks: Optional[int] = None
    picture: Optional[str] = None


@router.put("/api/parts/{sku}/website")
def save_web(sku: str, body: WebIn):
    """Ticked = sold on the website. Only a part ticked here is ever published; its components never are."""
    conn = begin_write(get_conn())
    try:
        p = _model(conn, sku)
        if body.on and p["mdl"]:
            raise HTTPException(400, f"{p['sku']} is a build — put its model {p['mdl']} on the website")
        if body.weeks is not None and not 0 <= body.weeks <= 104:
            raise HTTPException(400, "The weeks to deliver are 0 to 104")
        if body.picture and not PIC.match(body.picture):
            raise HTTPException(400, "That is not a picture of the website")
        with audit.track(conn, "par", "sku = ?", (p["sku"],)):
            conn.execute("UPDATE par SET fweb = ?, wwks = ?, wpic = ? WHERE sku = ?",
                         (1 if body.on else 0, body.weeks, body.picture or None, p["sku"]))
            conn.commit()
        return full(conn, _model(conn, p["sku"]))
    finally:
        conn.close()
