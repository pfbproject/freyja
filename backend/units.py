"""Freyja — units of measure.

Two kinds of units:
  * Standard units (STD below): a dimension and a factor to the base unit of
    that dimension. Fixed in the code, because they are the truth:
    1 kg = 1000 g, 1 m = 100 cm, 1 l = 1000 ml. Between two standard units of
    the same dimension the conversion is automatic.
  * Pack units (BOX, REEL, PACK... anything not in STD): their size depends on
    the part, so the factor is typed on the part x supplier line.

Stock, movements, average cost, reorder and QTO always stay in the part's own
unit (the stock unit). A supplier can sell in another unit (psu.puni, factor
psu.pfac = stock units in one purchase unit, price per purchase unit): the
conversion happens at the edge — reorder proposal, PO, printed PO — and the
factor is frozen on the PO line (orl.puni / pfac / pprc).

A unit is a data code in cod (dom 'par.uni'); its Number is how many decimals
a quantity in that unit may carry: 0 for things you count (u, pcs, box), 2 for
things you measure (kg, m, l). Every quantity typed anywhere goes through
check_qty, so 2.5 filters can never be received, ordered or delivered.
"""
from fastapi import HTTPException

# Most decimals any quantity can carry (kg to the gram, m to the millimetre).
# The database CHECKs (stk, orl, mvl, cnl, inl) hold the same limit, and a
# unit's own number of decimals (cod.num) can be 0 to QDEC.
QDEC = 3

# What an existing unit most likely means, for the first bootstrap.
WHOLE = {"u", "un", "unit", "units", "pc", "pcs", "piece", "pieces", "ea", "each", "box", "set",
         "pair", "kit", "roll", "bag", "pal", "pallet", "carton", "ctn"}


NAMES = {"u": "Unit", "pc": "Piece", "pcs": "Pieces", "ea": "Each", "box": "Box", "kg": "Kilogram",
         "g": "Gram", "m": "Metre", "l": "Litre", "set": "Set", "pair": "Pair", "kit": "Kit"}


def bootstrap(conn):
    """Turn the free-text units already on the parts into codes, once."""
    have = {r[0].lower() for r in conn.execute("SELECT code FROM cod WHERE dom = 'par.uni'")}
    n = len(have)
    for (u,) in conn.execute("SELECT DISTINCT uni FROM par WHERE uni IS NOT NULL AND TRIM(uni) <> ''").fetchall():
        u = u.strip()
        if u.lower() in have:
            continue
        n += 1
        conn.execute("INSERT OR IGNORE INTO cod (dom, code, name, des, sort, flog, num) VALUES "
                     "('par.uni', ?, ?, NULL, ?, 0, ?)", (u, NAMES.get(u.lower(), u), n,
                                                          0 if u.lower() in WHOLE else 2))
        have.add(u.lower())
    for code, name, dec in (("u", "Unit", 0), ("kg", "Kilogram", 3), ("m", "Metre", 2), ("l", "Litre", 2),
                            ("g", "Gram", 0), ("cm", "Centimetre", 0), ("ml", "Millilitre", 0),
                            ("BOX", "Box", 0), ("PACK", "Pack", 0), ("REEL", "Reel", 0)):
        if code.lower() not in have:
            n += 1
            conn.execute("INSERT OR IGNORE INTO cod (dom, code, name, des, sort, flog, num) VALUES "
                         "('par.uni', ?, ?, NULL, ?, 0, ?)", (code, name, n, dec))
            have.add(code.lower())


# code (lower case) -> (dimension, factor to the base unit of the dimension)
#   C count (base: one piece) · W weight (kg) · L length (m) · V volume (l) · A area (m2)
STD = {
    "u": ("C", 1), "un": ("C", 1), "unit": ("C", 1), "units": ("C", 1), "pc": ("C", 1), "pcs": ("C", 1),
    "piece": ("C", 1), "pieces": ("C", 1), "ea": ("C", 1), "each": ("C", 1), "pair": ("C", 2), "dz": ("C", 12),
    "mg": ("W", 0.000001), "g": ("W", 0.001), "kg": ("W", 1), "t": ("W", 1000),
    "lb": ("W", 0.45359237), "oz": ("W", 0.028349523125),
    "mm": ("L", 0.001), "cm": ("L", 0.01), "m": ("L", 1), "km": ("L", 1000),
    "in": ("L", 0.0254), "ft": ("L", 0.3048),
    "ml": ("V", 0.001), "cl": ("V", 0.01), "l": ("V", 1), "m3": ("V", 1000), "gal": ("V", 3.785411784),
    "cm2": ("A", 0.0001), "m2": ("A", 1),
}
DIM_NAMES = {"C": "count", "W": "weight", "L": "length", "V": "volume", "A": "area"}


def std(code):
    """(dimension, factor) of a standard unit, or None for a pack unit."""
    return STD.get((code or "").strip().lower())


def factor(from_u, to_u):
    """How many to_u in one from_u, when the software knows it (same unit, or
    two standard units of the same dimension). None = a pack: typed per part."""
    if not from_u or not to_u:
        return None
    if from_u.strip().lower() == to_u.strip().lower():
        return 1.0
    a, b = std(from_u), std(to_u)
    if a and b and a[0] == b[0]:
        return a[1] / b[1]
    return None


def whole(puni):
    """Bought in whole units? Packs and counted units yes (2 boxes, not 2.5);
    weight / length / volume no (2.5 kg is fine)."""
    s = std(puni)
    return not s or s[0] == "C"


def pack_of(puni, pfac, price=None, moq=None, mult=None):
    """A supplier's way of selling, turned into stock units:
    price per stock unit, minimum and multiple in stock units. moq / mult are
    typed in the purchase unit; bought by the box = whole boxes at least."""
    fac = (pfac or 1.0) if puni else 1.0
    m = mult if mult else (1.0 if puni and whole(puni) else None)
    return {
        "puni": puni or None, "pfac": fac,
        "price_su": (price / fac) if price is not None else None,
        "moq_su": round(moq * fac, 6) if moq else None,
        "mult_su": round(m * fac, 6) if m else None,
    }


def pack_label(puni, pfac, suni):
    """'BOX of 12 u' — how the supplier sells it, in words."""
    if not puni:
        return None
    return f"{puni} of {pfac:g} {suni or ''}".strip()


def in_pack(qty, puni, pfac, suni):
    """'= 2 BOX of 12 u' under a quantity in stock units; flags a part box."""
    if not puni or not pfac or qty is None:
        return None
    n = qty / pfac
    txt = f"= {n:g} {puni} of {pfac:g} {suni or ''}".rstrip()
    if whole(puni) and abs(n - round(n)) > 1e-9:
        txt += " — not a whole number of " + puni
    return txt


def unit_code(conn, raw):
    """The unit as stored in the list (case-insensitive match), or a 400."""
    u = (raw or "").strip()
    if not u:
        return None
    r = conn.execute("SELECT code FROM cod WHERE dom = 'par.uni' AND code = ? COLLATE NOCASE AND fact = 1",
                     (u,)).fetchone()
    if not r:
        raise HTTPException(400, f"Unit '{u}' is not in the list — add it in Parameters > Codes > Units")
    return r[0]


def decimals(conn, uni):
    if not uni:
        return 2
    r = conn.execute("SELECT num FROM cod WHERE dom = 'par.uni' AND code = ? COLLATE NOCASE", (uni,)).fetchone()
    return 2 if not r or r[0] is None else max(0, min(QDEC, int(r[0])))


def check_decimals(num):
    """The Number of a unit code = its decimals: a whole number, 0 to QDEC."""
    if num is None:
        return None
    if num != int(num) or not 0 <= num <= QDEC:
        raise HTTPException(400, f"A unit's decimals must be a whole number from 0 to {QDEC}")
    return int(num)


def used_on(conn, sku):
    """Where the part already appears in its stock unit, or None: any order,
    movement, count or stock line was written in that unit, so changing the
    unit would silently change what those quantities mean."""
    for sql, what in (("SELECT 1 FROM mvl WHERE sku = ? LIMIT 1", "stock movements"),
                      ("SELECT 1 FROM stk WHERE sku = ? AND qty <> 0 LIMIT 1", "stock"),
                      ("SELECT 1 FROM orl WHERE sku = ? LIMIT 1", "order lines (purchase, quote or sales)"),
                      ("SELECT 1 FROM cnl WHERE sku = ? LIMIT 1", "stock count lines")):
        if conn.execute(sql, (sku,)).fetchone():
            return what
    return None


def check_qty(conn, sku, qty, what=None):
    """Refuse a quantity with more decimals than the part's unit allows."""
    if qty is None or not sku:
        return qty
    r = conn.execute("SELECT uni FROM par WHERE sku = ?", (sku,)).fetchone()
    uni = r[0] if r else None
    dec = decimals(conn, uni)
    if abs(round(qty, dec) - qty) > 1e-9:
        where = f"{what}: " if what else ""
        if dec == 0:
            raise HTTPException(400, f"{where}{sku} is counted in whole {uni or 'units'} — {qty:g} is not possible")
        raise HTTPException(400, f"{where}{sku}: at most {dec} decimals in {uni} ({qty:g})")
    return qty


def round_up(conn, sku, qty):
    """A proposal rounded up to what the unit allows (reorder)."""
    import math
    r = conn.execute("SELECT uni FROM par WHERE sku = ?", (sku,)).fetchone()
    dec = decimals(conn, r[0] if r else None)
    f = 10 ** dec
    return math.ceil(qty * f - 1e-9) / f
