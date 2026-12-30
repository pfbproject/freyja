"""Freyja — importing data from Excel (or CSV).

Six kinds of data: third parties, locations, parts, supplier prices, opening
stock, reorder rules. For each: a template to download (with a Help sheet),
then two steps with the same file —

  1. check   nothing is written: every line is read and checked with the same
             rules as the screens, and comes back as new / update / unchanged
             / error (with the reason)
  2. import  the valid lines are written in ONE transaction (all or nothing);
             lines in error are skipped and can be downloaded as an Excel file
             with an Error column, corrected and imported again

Rules:
  * a line is found by its key (part number, supplier + part...): there it is
    updated, otherwise created
  * an EMPTY cell leaves the value as it is (it never erases)
  * stock never changes directly: opening stock is posted as adjustment-in
    documents (AI), one per location, like a person would
  * everything written is in the change log, as the import's author
"""
import base64
import re
from datetime import date
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel

import audit
import auth
import currency
import numbering
import partyspec
import stock_moves
import units
import xlsx
from core import REORDER_LOC_TYPES, check_code, get_conn, resolve_sku, Day

router = APIRouter()

MAX_LINES = 100000
PREVIEW_LINES = 500


class RowError(Exception):
    pass


# ═════════════════════════════ Values ═════════════════════════════

def _txt(v):
    if v is None:
        return None
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    s = str(v).strip()
    return s or None


def _num(v, what, min_=None):
    if v is None or (isinstance(v, str) and not v.strip()):
        return None
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        n = float(v)
    else:
        s = str(v).strip().replace(" ", "").replace(" ", "")
        if "," in s and "." in s:            # 1.234,50 or 1,234.50: the last one is the decimal mark
            s = s.replace(".", "").replace(",", ".") if s.rfind(",") > s.rfind(".") else s.replace(",", "")
        else:
            s = s.replace(",", ".")
        try:
            n = float(s)
        except ValueError:
            raise RowError(f"{what}: '{v}' is not a number")
    if min_ is not None and n < min_:
        raise RowError(f"{what} cannot be below {min_:g}")
    return n


def _int(v, what, min_=None):
    n = _num(v, what, min_)
    if n is None:
        return None
    if not float(n).is_integer():
        raise RowError(f"{what}: a whole number, not {n:g}")
    return int(n)


YES, NO = {"y", "yes", "1", "true", "x", "o", "oui"}, {"n", "no", "0", "false", "non"}


def _bool(v, what):
    s = _txt(v)
    if s is None:
        return None
    if s.lower() in YES:
        return 1
    if s.lower() in NO:
        return 0
    raise RowError(f"{what}: Y or N, not '{s}'")


def _code(conn, dom, v, what):
    try:
        return check_code(conn, dom, _txt(v), what)
    except HTTPException as e:
        raise RowError(e.detail)


def _http(fn, *a):
    """Call a screen's own check and turn its refusal into a line error."""
    try:
        return fn(*a)
    except HTTPException as e:
        raise RowError(e.detail)


def _norm_header(h):
    return re.sub(r"[^a-z0-9%]", "", str(h or "").lower().replace("*", ""))


# ═════════════════════════════ The six kinds ═════════════════════════════
# cols: (code, label, required for a NEW record, help)

KINDS: Dict[str, Dict[str, Any]] = {}


def spec_cols(fields, skip=()):
    """Template columns for the fields of partyspec (the full third party)."""
    out = []
    for key, label, kind_, _, extra in fields:
        if key in skip:
            continue
        h = extra.get("help") or ""
        if kind_ in ("code", "docs"):
            h = (h + " — " if h else "") + f"code(s) of the list {extra['dom']} (Parameters > Codes)" + \
                (", separated by commas" if kind_ == "docs" else "")
        elif kind_ == "usr":
            h = "User code"
        elif kind_ == "trd":
            h = f"Code of a third party with role {extra.get('role', '')}"
        elif kind_ == "bool":
            h = (h + " — " if h else "") + "Y or N"
        elif kind_ == "date":
            h = "YYYY-MM-DD"
        elif kind_ == "iban":
            h = "Checked (IBAN checksum); spaces allowed"
        out.append((key, label, False, h or None))
    return out


def spec_values(conn, fields, r, skip=()):
    """{column: value} for the spec fields filled in on the line (empty = unchanged)."""
    new = {}
    for f in fields:
        if f[0] in skip:
            continue
        v = r.get(f[0])
        if _txt(v) is None:
            continue
        if f[2] == "bool":
            new[f[0]] = _bool(v, f[1])
        else:
            new[f[0]] = _http(partyspec.clean, conn, f, _txt(v) if f[2] not in ("num", "pct", "int") else v)
    return new


def kind(code, name, dom, table, cols, order, help_):
    def deco(cls):
        KINDS[code] = {"code": code, "name": name, "dom": dom, "table": table, "cols": cols, "order": order,
                       "help": help_, "impl": cls}
        return cls
    return deco


@kind("TRD", "Third parties", "TRD", "trd", [
    ("code", "Code", True, "The key. Fixed once created (it is part of every location code)."),
    ("name", "Name", True, None),
    ("roles", "Roles", True, "Letters: O own company, C customer, S supplier, M subcontractor, T carrier & "
                             "services, P prospect — e.g. CS"),
    ("email", "Email", False, None),
    ("lead", "Lead time (days)", False, "Supplier default lead time"),
    ("coef", "Landed cost coefficient", False, "Supplier: 1.15 = +15% freight, customs... on the purchase price"),
    ("minv", "Minimum order value", False, "Supplier, in its currency"),
    ("vreg", "VAT regime", False, "DOM, EU or EXP (empty = DOM)"),
    ("vatn", "VAT number", False, None),
    ("disc", "Customer discount %", False, "0 to 100"),
    ("pday", "Payment days", False, "Old style: 30 = the payment terms '30 days net' (created if missing) — "
                                    "or use the Payment terms column"),
    ("cmon", "Coefficient window (months)", False, "Supplier: months of receipts its coefficient is worked on"),
    ("fact", "Active", False, "Y or N (empty = Y for a new one)"),
    *spec_cols(partyspec.TRD_FIELDS),
], 1, "Import them first: locations, contacts, supplier prices and stock refer to them.")
class TrdKind:
    key = ("code",)
    FIELDS = ("name", "role", "mail", "lead", "coef", "minv", "vreg", "vatn", "disc", "pday", "cmon", "fact")

    def check(self, conn, r, ctx):
        from thirdparties import norm_role
        from core import check_pct
        code = _txt(r.get("code"))
        if not code:
            raise RowError("Code is empty")
        if len(code) > 20:
            raise RowError("A code is at most 20 characters")
        old = conn.execute("SELECT * FROM trd WHERE code = ?", (code,)).fetchone()
        new = {}
        if _txt(r.get("name")):
            new["name"] = _txt(r.get("name"))
        if _txt(r.get("roles")):
            new["role"] = _http(norm_role, _txt(r.get("roles")))
        if _txt(r.get("email")):
            new["mail"] = _txt(r.get("email"))
        pd = _int(r.get("pday"), "Payment days", 0)
        if pd is not None:
            new["pter"] = partyspec.ensure_term(conn, pd)
        for f, what in (("lead", "Lead time"), ("cmon", "Coefficient window")):
            v = _int(r.get(f), what, 0)
            if v is not None:
                new[f] = v
        for f, what in (("coef", "Coefficient"), ("minv", "Minimum order value")):
            v = _num(r.get(f), what, 0)
            if v is not None:
                new[f] = v
        if r.get("disc") is not None:
            new["disc"] = _http(check_pct, _num(r.get("disc"), "Discount"))
        if _txt(r.get("vreg")):
            new["vreg"] = _code(conn, "trd.vreg", r.get("vreg"), "VAT regime")
        if _txt(r.get("vatn")):
            new["vatn"] = _txt(r.get("vatn"))
        if r.get("fact") is not None:
            new["fact"] = _bool(r.get("fact"), "Active")
        new.update(spec_values(conn, partyspec.TRD_FIELDS, r))
        if not old:
            if "name" not in new:
                raise RowError("A new third party needs a name")
            if "role" not in new:
                raise RowError("A new third party needs its roles (e.g. C, S, CS)")
        # 5.1: the same company never twice — not with one already there, not twice in the file
        import lookalike
        if new.get("vatn"):
            hit = [f for f in lookalike.find(conn, None, new["vatn"], None, None, exclude=old["id"] if old else None, fuzzy=False)
                   if f["strong"]]
            if hit:
                raise RowError(f"VAT number {new['vatn']} is already on {hit[0]['code']} — {hit[0]['name']}")
            seen = ctx.setdefault("trd_vat", {})
            k = lookalike.norm_vat(new["vatn"])
            if k in seen and seen[k] != code:
                raise RowError(f"VAT number {new['vatn']} is also on {seen[k]} in this file")
            seen[k] = code
        if not old:
            same = [f for f in lookalike.find(conn, new["name"], None, None, None, fuzzy=False) if "same name" in f["why"]]
            if same:
                raise RowError(f"Looks like {same[0]['code']} — {same[0]['name']} (same name): put its code on the line to "
                               f"update it (and add the role), or give this one a different name")
        return code, old, new

    def apply(self, conn, key, old, new, ctx):
        if old:
            sets = ", ".join(f"{k} = ?" for k in new)
            conn.execute(f"UPDATE trd SET {sets} WHERE id = ?", (*new.values(), old["id"]))
        else:
            new.setdefault("fact", 1)
            cols = ["code"] + list(new)
            conn.execute(f"INSERT INTO trd ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                         (key, *new.values()))


@kind("LOC", "Locations", "TRD", "loc", [
    ("trd", "Third party", True, "Code of the third party the location belongs to"),
    ("code", "Location code", True, "Its code within the third party; full code = third party + location (12A + W1)"),
    ("name", "Name", False, "Empty = the code"),
    ("type", "Type", False, "WH warehouse, PL plant, ST ship-to, BT bill-to, SF ship-from, CS consignment... "
                            "(Parameters > Codes > Location types). Empty = WH for a new one"),
    ("cur", "Currency", False, "ISO code (EUR, GBP...) — must be set up in Parameters > General"),
    *spec_cols(partyspec.LOC_FIELDS),
], 2, "After the third parties. Addresses go on the locations: HO head office, BT bill-to, ST ship-to…")
class LocKind:
    key = ("trd", "code")

    def check(self, conn, r, ctx):
        from thirdparties import _check_loc_type
        tcode, lcode = _txt(r.get("trd")), _txt(r.get("code"))
        if not tcode or not lcode:
            raise RowError("Third party and location code are required")
        t = conn.execute("SELECT id FROM trd WHERE code = ?", (tcode,)).fetchone()
        if not t:
            raise RowError(f"Third party {tcode} not found — import it first")
        old = conn.execute("SELECT * FROM loc WHERE trd = ? AND code = ?", (t["id"], lcode)).fetchone()
        new = {}
        if _txt(r.get("name")):
            new["name"] = _txt(r.get("name"))
        if _txt(r.get("type")):
            ty = _txt(r.get("type")).upper()
            _http(_check_loc_type, conn, ty)
            new["type"] = ty
        if _txt(r.get("cur")):
            new["cur"] = _http(currency.check, conn, _txt(r.get("cur")))
        adr = spec_values(conn, partyspec.LOC_FIELDS, r)
        if not old:
            full = tcode + lcode
            other = conn.execute("SELECT 1 FROM loc WHERE full = ?", (full,)).fetchone()
            if other:
                raise RowError(f"Full code {full} is already used by another location")
            new = {"trd": t["id"], "code": lcode, "full": full, "name": new.get("name") or lcode,
                   "type": new.get("type") or "WH", "cur": new.get("cur")}
        new.update(adr)
        return f"{tcode}{lcode}", old, new

    def apply(self, conn, key, old, new, ctx):
        if old:
            sets = ", ".join(f"{k} = ?" for k in new)
            conn.execute(f"UPDATE loc SET {sets} WHERE id = ?", (*new.values(), old["id"]))
            lid = old["id"]
        else:
            lid = conn.execute(f"INSERT INTO loc ({', '.join(new)}) VALUES ({', '.join('?' * len(new))})",
                               tuple(new.values())).lastrowid
        if new.get("fdef"):
            from thirdparties import _default_of_type
            _default_of_type(conn, lid)


@kind("CTC", "Contacts", "TRD", "ctc", [
    ("trd", "Third party", True, "Code of the third party"),
    ("name", "Name", True, "With the third party, the key: the same name updates that contact"),
    *spec_cols(partyspec.CTC_FIELDS, skip=("name",)),
], 2, "After the third parties. GDPR: fill the basis (CT contract, LI legitimate interest, CO consent).")
class CtcKind:
    key = ("trd", "name")

    def check(self, conn, r, ctx):
        tcode, name = _txt(r.get("trd")), _txt(r.get("name"))
        if not tcode or not name:
            raise RowError("Third party and name are required")
        t = conn.execute("SELECT id FROM trd WHERE code = ?", (tcode,)).fetchone()
        if not t:
            raise RowError(f"Third party {tcode} not found — import it first")
        old = conn.execute("SELECT * FROM ctc WHERE trd = ? AND name = ? COLLATE NOCASE", (t["id"], name)).fetchone()
        new = spec_values(conn, partyspec.CTC_FIELDS, r, skip=("name",))
        if not old:
            new = {"trd": t["id"], "name": name, "fact": 1, **new}
        return f"{tcode} / {name}", old, new

    def apply(self, conn, key, old, new, ctx):
        if old:
            if new:
                conn.execute(f"UPDATE ctc SET {', '.join(k + ' = ?' for k in new)} WHERE id = ?",
                             (*new.values(), old["id"]))
            cid, trd = old["id"], old["trd"]
        else:
            cid = conn.execute(f"INSERT INTO ctc ({', '.join(new)}) VALUES ({', '.join('?' * len(new))})",
                               tuple(new.values())).lastrowid
            trd = new["trd"]
        if new.get("fdef"):
            conn.execute("UPDATE ctc SET fdef = 0 WHERE trd = ? AND id <> ?", (trd, cid))


@kind("PAR", "Parts", "PAR", "par", [
    ("sku", "Part number", True, "The key. Stored in capitals"),
    ("name", "Name", True, None),
    ("brd", "Brand", False, "A brand of Parameters > Codes > Brands (or tick 'create missing brands')"),
    ("ctg", "Category", False, None),
    ("des", "Description", False, None),
    ("sku2", "Second part number", False, "Customer or old number"),
    ("uni", "Unit", False, "Stock unit (u, kg, m, l...). Empty = u for a new part. Cannot change once the part "
                           "is on any document"),
    ("lvl", "ABC level", False, None),
    ("vcls", "VAT class", False, "Parameters > Codes > VAT classes (empty = STD)"),
    ("ptyp", "Part type", False, "B bought, M made, BM both (empty = B)"),
    ("lprc", "List price", False, "Fixed sales price in the base currency — beats every pricing rule. "
                                  "A change is dated today, the old price is kept"),
], 3, "The catalogue. Supplier prices, stock and rules need the parts first.")
class ParKind:
    key = ("sku",)

    def check(self, conn, r, ctx):
        from parts import _check_dsrc
        sku = (_txt(r.get("sku")) or "").upper()
        if not sku:
            raise RowError("Part number is empty")
        if len(sku) > 40:
            raise RowError("A part number is at most 40 characters")
        import pricing
        old = conn.execute("SELECT * FROM par WHERE sku = ?", (sku,)).fetchone()
        if old:
            old = dict(old)
            old["lprc"] = pricing.list_price(conn, sku)
        new = {}
        for f in ("name", "ctg", "des"):
            if _txt(r.get(f)):
                new[f] = _txt(r.get(f))
        if _txt(r.get("sku2")):
            new["sku2"] = _txt(r.get("sku2")).upper()
        if _txt(r.get("lvl")):
            new["lvl"] = _txt(r.get("lvl")).upper()
        if _txt(r.get("brd")):
            b = _txt(r.get("brd")).upper()
            if not conn.execute("SELECT 1 FROM cod WHERE dom = 'par.brd' AND code = ? AND fact = 1", (b,)).fetchone():
                if not ctx.get("create_brands"):
                    raise RowError(f"Unknown brand {b} — add it in Parameters > Codes, or tick 'create missing brands'")
                ctx.setdefault("new_brands", set()).add(b)
            new["brd"] = b
        if _txt(r.get("uni")):
            u = _http(units.unit_code, conn, _txt(r.get("uni")))
            if old and (old["uni"] or "") != u:
                used = units.used_on(conn, sku)
                if used:
                    raise RowError(f"Unit {old['uni']} -> {u}: {sku} already has {used}, its unit cannot change")
            new["uni"] = u
        if _txt(r.get("vcls")):
            new["vcls"] = _code(conn, "vat.cls", r.get("vcls"), "VAT class")
        if _txt(r.get("ptyp")):
            new["ptyp"] = _code(conn, "par.ptyp", r.get("ptyp"), "part type")
            new["dsrc"] = _http(_check_dsrc, new["ptyp"], None)
        if r.get("lprc") is not None:
            new["lprc"] = _num(r.get("lprc"), "List price", 0)
        if not old:
            if "name" not in new:
                raise RowError("A new part needs a name")
            new.setdefault("uni", "u" if conn.execute("SELECT 1 FROM cod WHERE dom = 'par.uni' AND code = 'u'")
                           .fetchone() else None)
        return sku, old, new

    def apply(self, conn, key, old, new, ctx):
        if new.get("brd") and new["brd"] in ctx.get("new_brands", ()):
            n = (conn.execute("SELECT MAX(sort) FROM cod WHERE dom = 'par.brd'").fetchone()[0] or 0) + 1
            conn.execute("INSERT OR IGNORE INTO cod (dom, code, name, sort, fact, flog) VALUES ('par.brd', ?, ?, ?, 1, 0)",
                         (new["brd"], new["brd"], n))
        import currency
        import pricing
        lprc = new.pop("lprc", None)
        if old:
            if new:
                sets = ", ".join(f"{k} = ?" for k in new)
                conn.execute(f"UPDATE par SET {sets} WHERE sku = ?", (*new.values(), key))
        else:
            cols = ["sku"] + list(new)
            conn.execute(f"INSERT INTO par ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                         (key, *new.values()))
        if lprc is not None:
            pricing.set_price(conn, "S", key, None, lprc, currency.base_code(conn))


@kind("PSU", "Supplier prices", "PSU", "psu", [
    ("sku", "Part number", True, None),
    ("supplier", "Supplier", True, "Supplier code (role S)"),
    ("ref", "Supplier reference", False, "The supplier's own part number"),
    ("price", "Price", False, "Per purchase unit when there is one (per BOX), else per stock unit"),
    ("cur", "Currency", False, "Empty = the supplier's ship-from currency for a new line"),
    ("lead", "Lead time (days)", False, "For this part; empty = the supplier's"),
    ("moq", "Minimum order qty", False, "In the purchase unit"),
    ("mult", "Order multiple", False, "In the purchase unit"),
    ("puni", "Purchase unit", False, "BOX, kg... when the supplier sells in another unit than the stock unit"),
    ("pfac", "Stock units in one purchase unit", False, "BOX of 12 = 12 (not needed between kg / g, m / cm...)"),
    ("fdef", "Default supplier", False, "Y = the one the reorder proposes (the first supplier of a part is the "
                                        "default anyway)"),
    ("dfrom", "Price valid from", False, "YYYY-MM-DD — a new price list from that day (empty = today); "
                                         "the previous price is kept as history"),
], 4, "After parts and suppliers. Re-import the supplier's price list every time it changes: only the changes "
      "are written.")
class PsuKind:
    key = ("sku", "supplier")

    def check(self, conn, r, ctx):
        from purchasing import _purchase_unit
        sku = resolve_sku(conn, _txt(r.get("sku")) or "")
        if not sku:
            raise RowError(f"Part {_txt(r.get('sku')) or '(empty)'} not found — import the parts first")
        scode = _txt(r.get("supplier"))
        if not scode:
            raise RowError("Supplier is empty")
        t = conn.execute("SELECT id, role FROM trd WHERE code = ?", (scode,)).fetchone()
        if not t:
            raise RowError(f"Supplier {scode} not found")
        if "S" not in (t["role"] or ""):
            raise RowError(f"{scode} is not a supplier (role S)")
        old = conn.execute("SELECT * FROM v_psu WHERE sku = ? AND trd = ?", (sku, t["id"])).fetchone()
        new = {}
        if _txt(r.get("dfrom")):
            d = _txt(r.get("dfrom"))[:10]
            try:
                date.fromisoformat(d)
            except ValueError:
                raise RowError(f"Price valid from {d}: a date as YYYY-MM-DD")
            new["dfrom"] = d
        if _txt(r.get("ref")):
            new["ref"] = _txt(r.get("ref"))
        for f, what in (("price", "Price"), ("moq", "Minimum order qty"), ("mult", "Order multiple")):
            v = _num(r.get(f), what, 0)
            if v is not None:
                new[f] = v
        if r.get("lead") is not None:
            new["lead"] = _int(r.get("lead"), "Lead time", 0)
        if _txt(r.get("cur")):
            new["cur"] = _http(currency.check, conn, _txt(r.get("cur")))
        if _txt(r.get("puni")) or r.get("pfac") is not None:
            puni = _txt(r.get("puni")) or (old["puni"] if old else None)
            pfac = _num(r.get("pfac"), "Stock units in one purchase unit", 0) if r.get("pfac") is not None \
                else (old["pfac"] if old else None)
            new["puni"], new["pfac"] = _http(_purchase_unit, conn, sku, puni, pfac)
        if r.get("fdef") is not None:
            new["fdef"] = _bool(r.get("fdef"), "Default supplier")
        if not old and "cur" not in new:
            sf = conn.execute("SELECT cur FROM loc WHERE trd = ? AND type = 'SF' AND cur IS NOT NULL LIMIT 1",
                              (t["id"],)).fetchone()
            new["cur"] = sf["cur"] if sf else None
        new["_trd"] = t["id"]
        return f"{sku} / {scode}", old, new

    def apply(self, conn, key, old, new, ctx):
        sku = key.split(" / ")[0]
        import pricing
        trd = new.pop("_trd")
        fdef = new.pop("fdef", None)
        price, cur, dfrom = new.pop("price", None), new.pop("cur", None), new.pop("dfrom", None)
        if price is not None or cur is not None or dfrom:
            pricing.set_price(conn, "P", sku, trd, price if price is not None else (old["price"] if old else None),
                              cur or (old["cur"] if old else None), dfrom)
        if old:
            if new:
                sets = ", ".join(f"{k} = ?" for k in new)
                conn.execute(f"UPDATE psu SET {sets} WHERE id = ?", (*new.values(), old["id"]))
            pid = old["id"]
        else:
            cols = ["sku", "trd"] + list(new)
            pid = conn.execute(f"INSERT INTO psu ({', '.join(cols)}, fdef) VALUES ({', '.join('?' * len(cols))}, 0)",
                               (sku, trd, *new.values())).lastrowid
        first = not conn.execute("SELECT 1 FROM psu WHERE sku = ? AND fdef = 1", (sku,)).fetchone()
        if fdef == 1 or first:
            conn.execute("UPDATE psu SET fdef = CASE WHEN id = ? THEN 1 ELSE 0 END WHERE sku = ?", (pid, sku))
        elif fdef == 0 and old and old["fdef"]:
            conn.execute("UPDATE psu SET fdef = 0 WHERE id = ?", (pid,))

    def diff_skip(self):
        return {"_trd", "dfrom"}


def _check_nums(conn, sku, qty, nums, dexp, ctx):
    """5.3 — the lot / serial numbers of an opening stock line, checked like a receipt would."""
    import tracking
    k = tracking.kind(conn, sku)
    if not k:
        raise RowError(f"{sku} is not tracked by lot or serial number — leave the numbers empty "
                       "(or set its tracking on Parts info first)")
    if dexp:
        dexp = dexp[:10]
        try:
            date.fromisoformat(dexp)
        except ValueError:
            raise RowError(f"Expiry {dexp}: a date as YYYY-MM-DD")
    try:
        given = tracking.parse(nums)
    except HTTPException as e:
        raise RowError(e.detail)
    if not given:
        return None, dexp
    if k == "S":
        ns = [g[0] for g in given]
        if any(g[1] not in (None, 1) for g in given):
            raise RowError("A serial number is one piece")
        if len(set(ns)) != len(ns):
            raise RowError("The same serial number twice")
        if len(ns) != round(qty):
            raise RowError(f"{len(ns)} serial number(s) for {qty:g} piece(s)")
        seen = ctx.setdefault("serials", {})
        for n in ns:
            if tracking.where_serial(conn, sku, n):
                raise RowError(f"Serial {n} is already in stock")
            if (sku, n) in seen:
                raise RowError(f"Serial {n} is already on another line of the file")
            seen[(sku, n)] = 1
    elif not (len(given) == 1 and given[0][1] is None):
        if any(g[1] is None for g in given):
            raise RowError("Several lots — give each its quantity (L1:30; L2:20)")
        if abs(sum(g[1] for g in given) - qty) > 1e-6:
            raise RowError(f"The lots add up to {sum(g[1] for g in given):g}, the line is {qty:g}")
    return nums, dexp


@kind("STK", "Opening stock", "MOV", None, [
    ("loc", "Location", True, "Full location code (12AW1)"),
    ("sku", "Part number", True, None),
    ("qty", "Qty", True, "In the stock unit; ADDED to what is there"),
    ("val", "Unit cost", True, "Landed unit cost, in the location currency"),
    ("bin", "Bin", False, None),
    ("sts", "Status", False, "OK usable (empty), DM damaged, QT quarantine, BL blocked"),
    ("own", "Owner", False, "Own company owning it, when the location is not an own company's (consignment)"),
    ("nums", "Lot / serial numbers", False, "Tracked parts (5.3): serials 'A1, A2, A3' (one per piece) · one lot 'L240115' · "
                                            "several lots with their quantity 'L1:30; L2:20' · empty = the document number"),
    ("dexp", "Expiry", False, "YYYY-MM-DD — lots with an expiry date (or per lot: 'L1:30@2027-01-31')"),
], 5, "Posted as adjustment-in documents (AI), one per location, dated today (or the date you choose) — never "
      "written straight into the stock. Every line ADDS to the stock already there: import it once.")
class StkKind:
    key = None       # every line adds

    def check(self, conn, r, ctx):
        lcode = _txt(r.get("loc"))
        loc = conn.execute("SELECT id, trd, full, cur FROM loc WHERE full = ?", (lcode or "",)).fetchone()
        if not loc:
            raise RowError(f"Location {lcode or '(empty)'} not found — use the full code (12AW1)")
        if ctx.get("locs") is not None and loc["id"] not in ctx["locs"]:
            raise RowError(f"You do not work on {loc['full']}")
        sku = resolve_sku(conn, _txt(r.get("sku")) or "")
        if not sku:
            raise RowError(f"Part {_txt(r.get('sku')) or '(empty)'} not found — import the parts first")
        qty = _num(r.get("qty"), "Qty")
        if qty is None or qty <= 0:
            raise RowError("Qty must be more than 0")
        _http(units.check_qty, conn, sku, qty, "Qty")
        val = _num(r.get("val"), "Unit cost", 0)
        if val is None:
            raise RowError("Unit cost is required")
        sts = _http(stock_moves.check_status, _txt(r.get("sts")))
        own = _http(stock_moves._owner, conn, _txt(r.get("own")), loc)
        have = conn.execute("SELECT COALESCE(SUM(qty), 0) FROM stk WHERE sku = ? AND loc = ? AND own = ?",
                            (sku, loc["id"], own["id"])).fetchone()[0]
        nums, dexp = _txt(r.get("nums")), _txt(r.get("dexp"))
        if nums or dexp:
            nums, dexp = _check_nums(conn, sku, qty, nums, dexp, ctx)
        new = {"loc": loc["id"], "loc_full": loc["full"], "own": own["id"], "sku": sku, "qty": round(qty, units.QDEC),
               "val": val, "bin": _txt(r.get("bin")), "sts": sts, "nums": nums, "dexp": dexp}
        note = f"adds to the {have:g} already there" if have else None
        return f"{loc['full']} / {sku}", None, dict(new, _note=note)

    def apply_all(self, conn, lines, ctx):
        """One AI document per location x owner, like a person posting them."""
        docs = []
        groups: Dict[tuple, list] = {}
        for new in lines:
            groups.setdefault((new["loc"], new["own"]), []).append(new)
        ddoc = ctx.get("ddoc") or date.today().isoformat()
        for (loc, own), ls in groups.items():
            num = numbering.next_number(conn, "AI")
            mvh = conn.execute("INSERT INTO mvh (num, type, trd, loc, ddoc, note, cre) VALUES (?, 'AI', ?, ?, ?, ?, ?)",
                               (num, own, loc, ddoc, ctx.get("note") or "Opening stock — Excel import",
                                audit.USER.get())).lastrowid
            for n, l in enumerate(ls, start=1):
                stock_moves.add_stock(conn, l["sku"], own, loc, l["qty"], l["val"], l["bin"], ddoc, l["sts"])
                ml = conn.execute("INSERT INTO mvl (mvh, line, sku, qty, val, bin, sts) VALUES (?, ?, ?, ?, ?, ?, ?)",
                                  (mvh, n, l["sku"], l["qty"], round(l["val"], 6), l["bin"],
                                   None if l["sts"] == stock_moves.USABLE else l["sts"])).lastrowid
                import tracking
                tracking.record(conn, ml, l.get("nums"), l.get("dexp"))
            docs.append(num)
        return docs


@kind("BOM", "Bills of materials", "MFG", None, [
    ("sku", "Part made", True, "A part of type M (made) or BM (bought and made)"),
    ("rev", "Revision", False, "A, B… — empty = A for a part with no bill of materials yet"),
    ("comp", "Component", True, None),
    ("qty", "Qty", True, "Per batch, in the component's stock unit"),
    ("batch", "Batch qty", False, "The quantities are for this many of the part (empty = 1)"),
    ("scrap", "Scrap %", False, "0 to 99"),
    ("fphan", "Phantom", False, "Y = a sub-assembly never made on its own"),
    ("fbfl", "Backflush", False, "Y = consumed when the part is made, not picked"),
    ("opr", "Operation", False, "The routing operation it is used at (10, 20…) — empty = the first / none"),
    ("note", "Note", False, None),
], 7, "One line per component. Each part / revision is created as a DRAFT (or a draft revision is replaced): "
      "check it, then release it in Manufacturing > Bills of materials. A released revision is never touched.")
class BomKind:
    key = None       # lines are grouped by part and revision

    def check(self, conn, r, ctx):
        sku = resolve_sku(conn, _txt(r.get("sku")) or "")
        if not sku:
            raise RowError(f"Part made {_txt(r.get('sku')) or '(empty)'} not found — import the parts first")
        p = conn.execute("SELECT ptyp FROM par WHERE sku = ?", (sku,)).fetchone()
        if (p["ptyp"] or "B").upper() not in ("M", "BM"):
            raise RowError(f"{sku} is a bought part — set its type to M or BM first")
        rev = (_txt(r.get("rev")) or "").upper()
        if not rev:
            if conn.execute("SELECT 1 FROM bom WHERE sku = ?", (sku,)).fetchone():
                raise RowError(f"{sku} already has a bill of materials — give the revision")
            rev = "A"
        old = conn.execute("SELECT stat FROM bom WHERE sku = ? AND rev = ?", (sku, rev)).fetchone()
        if old and old["stat"] != "DRAFT":
            raise RowError(f"{sku} rev {rev} is {old['stat'].lower()} — import into a new revision")
        comp = resolve_sku(conn, _txt(r.get("comp")) or "")
        if not comp:
            raise RowError(f"Component {_txt(r.get('comp')) or '(empty)'} not found")
        if comp == sku:
            raise RowError("A part cannot be one of its own components")
        qty = _num(r.get("qty"), "Qty")
        if qty is None or qty <= 0:
            raise RowError("Qty must be more than 0")
        scrap = _num(r.get("scrap"), "Scrap %", 0) or 0
        if scrap >= 100:
            raise RowError("Scrap is 0 to 99 %")
        batch = _num(r.get("batch"), "Batch qty", 0)
        new = {"sku": sku, "rev": rev, "comp": comp, "qty": round(qty, 6), "scrap": scrap,
               "batch": batch if batch else None,
               "fphan": _bool(r.get("fphan"), "Phantom") if r.get("fphan") is not None else 0,
               "fbfl": _bool(r.get("fbfl"), "Backflush") if r.get("fbfl") is not None else 0,
               "opr": _int(r.get("opr"), "Operation", 1),
               "note": _txt(r.get("note"))}
        return f"{sku} rev {rev} / {comp}", None, dict(new, _note="replaces the draft's lines" if old else None)

    def apply_all(self, conn, lines, ctx):
        """One draft per part and revision: created, or its lines replaced."""
        groups: Dict[tuple, list] = {}
        for new in lines:
            groups.setdefault((new["sku"], new["rev"]), []).append(new)
        docs = []
        for (sku, rev), ls in groups.items():
            b = conn.execute("SELECT id FROM bom WHERE sku = ? AND rev = ?", (sku, rev)).fetchone()
            batch = next((l["batch"] for l in ls if l["batch"]), None)
            if b:
                bid = b["id"]
                conn.execute("DELETE FROM bml WHERE bom = ?", (bid,))
                if batch:
                    conn.execute("UPDATE bom SET qty = ? WHERE id = ?", (batch, bid))
            else:
                bid = conn.execute("INSERT INTO bom (sku, rev, qty, note, cre, dcre) VALUES (?, ?, ?, ?, ?, ?)",
                                   (sku, rev, batch or 1, ctx.get("note") or "Excel import", audit.USER.get(),
                                    audit.now())).lastrowid
            for n, l in enumerate(ls, start=1):
                conn.execute("INSERT INTO bml (bom, line, sku, qty, scrap, fphan, fbfl, opr, note) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                             (bid, n * 10, l["comp"], l["qty"], l["scrap"], 1 if l["fphan"] else 0,
                              1 if l["fbfl"] else 0, l.get("opr"), l["note"]))
            docs.append(f"{sku} rev {rev}")
        return docs


# ═════════════════════════════ Manufacturing resources and routings (5.3) ═════════════════════════════

def _days_txt(v, what):
    s_ = _txt(v)
    if s_ is None:
        return None
    d = "".join(sorted(set(c for c in s_ if c in "1234567")))
    if not d:
        raise RowError(f"{what}: the working weekdays as digits, 1 = Monday … 7 = Sunday (e.g. 12345)")
    return d


def _grid_check(conn, table, r, nums, label):
    code = (_txt(r.get("code")) or "").upper()
    if not code:
        raise RowError("Code is empty")
    if len(code) > 20:
        raise RowError("A code is at most 20 characters")
    old = conn.execute(f"SELECT * FROM {table} WHERE code = ?", (code,)).fetchone()
    new = {}
    if _txt(r.get("name")):
        new["name"] = _txt(r.get("name"))
    elif not old:
        raise RowError(f"A new {label} needs a name")
    for f, what, lo, hi, integer in nums:
        v = (_int if integer else _num)(r.get(f), what, lo)
        if v is not None:
            if hi is not None and v > hi:
                raise RowError(f"{what}: {hi:g} at most")
            if f == "eff" and v <= 0:
                raise RowError("Efficiency: 1 to 200 %")
            new[f] = v
    if r.get("days") is not None:
        d = _days_txt(r.get("days"), "Working days")
        if d:
            new["days"] = d
    if r.get("fact") is not None:
        new["fact"] = _bool(r.get("fact"), "Active")
    if _txt(r.get("note")):
        new["note"] = _txt(r.get("note"))
    return code, (dict(old) if old else None), new


def _grid_apply(conn, table, code, old, new):
    if old:
        if new:
            conn.execute(f"UPDATE {table} SET {', '.join(k + ' = ?' for k in new)} WHERE id = ?", (*new.values(), old["id"]))
    else:
        cols = ["code"] + list(new)
        conn.execute(f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})", (code, *new.values()))


@kind("CCN", "Cost centres", "MFG", "ccn", [
    ("code", "Code", True, "Up to 20 characters (TURN-S, PAINT…)"),
    ("name", "Name", True, None),
    ("loc", "Plant", False, "Full code of the plant / warehouse it belongs to (empty = any)"),
    ("nmach", "Machines", False, "Machines or stations (default 1)"),
    ("hshift", "Hours a shift", False, "Default 8"),
    ("nshift", "Shifts a day", False, "Default 1"),
    ("days", "Working days", False, "1 = Monday … 7 = Sunday, e.g. 12345 (default)"),
    ("eff", "Efficiency %", False, "1 to 200 (default 100)"),
    ("rate", "Rate per hour", False, "Machine cost per hour, base currency"),
    ("frent", "Rented", False, "Y = rented equipment, available only during a rental"),
    ("fact", "Active", False, "N = kept for history, not offered"),
    ("note", "Note", False, None),
], 6, "Manufacturing (5.3). Import them before the routings. A line is found by its code: updated, or created.")
class CcnKind:
    key = ("code",)

    def check(self, conn, r, ctx):
        code, old, new = _grid_check(conn, "ccn", r, [
            ("nmach", "Machines", 0, None, True), ("hshift", "Hours a shift", 0, 24, False),
            ("nshift", "Shifts a day", 0, None, True), ("eff", "Efficiency %", 0, 200, False),
            ("rate", "Rate per hour", 0, None, False)], "cost centre")
        if _txt(r.get("loc")):
            l = conn.execute("SELECT id FROM loc WHERE full = ?", (_txt(r.get("loc")).upper(),)).fetchone()
            if not l:
                raise RowError(f"Plant {_txt(r.get('loc'))} not found — use the full location code (OWNW1)")
            new["loc"] = l["id"]
        if r.get("frent") is not None:
            new["frent"] = _bool(r.get("frent"), "Rented")
        return code, old, new

    def apply(self, conn, key, old, new, ctx):
        _grid_apply(conn, "ccn", key, old, new)


@kind("LAB", "Labour types", "MFG", "lab", [
    ("code", "Code", True, "Up to 20 characters (MACH, PAINT, ASSY…)"),
    ("name", "Name", True, None),
    ("rate", "Cost per hour", False, "Base currency"),
    ("srate", "Selling price per hour", False, "For the labour of a kit sold (base currency)"),
    ("npeop", "People", False, "How many (default 1)"),
    ("hday", "Hours a day", False, "Each (default 8)"),
    ("days", "Working days", False, "1 = Monday … 7 = Sunday, e.g. 12345 (default)"),
    ("eff", "Efficiency %", False, "1 to 200 (default 100)"),
    ("fact", "Active", False, "N = kept for history, not offered"),
    ("note", "Note", False, None),
], 6, "Manufacturing (5.3). Import them before the routings. A line is found by its code: updated, or created.")
class LabKind:
    key = ("code",)

    def check(self, conn, r, ctx):
        return _grid_check(conn, "lab", r, [
            ("rate", "Cost per hour", 0, None, False), ("srate", "Selling price per hour", 0, None, False),
            ("npeop", "People", 0, None, True), ("hday", "Hours a day", 0, 24, False),
            ("eff", "Efficiency %", 0, 200, False)], "labour type")

    def apply(self, conn, key, old, new, ctx):
        _grid_apply(conn, "lab", key, old, new)


@kind("RTG", "Routings", "MFG", None, [
    ("sku", "Part made", True, "A part of type M (made) or BM (bought and made)"),
    ("rev", "Revision", False, "A, B… — empty = A for a part with no routing yet"),
    ("opr", "Operation", True, "10, 20, 30… — repeat the line for each labour type of the operation"),
    ("name", "Name", False, "Cut, Weld, Paint… (on the first line of the operation)"),
    ("ccn", "Cost centre", False, "Its code (on the first line of the operation)"),
    ("setup", "Machine setup h", False, "Machine hours per order"),
    ("run", "Machine run h", False, "Machine hours per unit"),
    ("wait", "Wait days", False, "Queue / drying / move after it"),
    ("lab", "Labour type", False, "Its code — one labour type per line"),
    ("npeop", "People", False, "On it at the same time (default 1)"),
    ("lsetup", "Labour setup h", False, "Hours per order, each person"),
    ("lrun", "Labour run h", False, "Hours per unit, each person"),
    ("sub", "Subcontractor", False, "Code (role M or S): the operation is done outside — no machine, no labour of ours"),
    ("sprice", "Subcontract price", False, "Per unit, base currency"),
    ("slead", "Subcontract lead days", False, None),
    ("note", "Note", False, None),
], 7, "Manufacturing (5.3). After the parts, cost centres, labour types and subcontractors. Each part / revision is created "
      "as a DRAFT (or a draft revision's operations are replaced): check it, then release it in Manufacturing > Routings. "
      "A released revision is never touched.")
class RtgKind:
    key = None

    def check(self, conn, r, ctx):
        sku = resolve_sku(conn, _txt(r.get("sku")) or "")
        if not sku:
            raise RowError(f"Part made {_txt(r.get('sku')) or '(empty)'} not found — import the parts first")
        p = conn.execute("SELECT ptyp FROM par WHERE sku = ?", (sku,)).fetchone()
        if (p["ptyp"] or "B").upper() not in ("M", "BM"):
            raise RowError(f"{sku} is a bought part — set its type to M or BM first")
        rev = (_txt(r.get("rev")) or "").upper()
        if not rev:
            if conn.execute("SELECT 1 FROM rtg WHERE sku = ?", (sku,)).fetchone():
                raise RowError(f"{sku} already has a routing — give the revision")
            rev = "A"
        old = conn.execute("SELECT stat FROM rtg WHERE sku = ? AND rev = ?", (sku, rev)).fetchone()
        if old and old["stat"] != "DRAFT":
            raise RowError(f"{sku} rev {rev} is {old['stat'].lower()} — import into a new revision")
        opr = _int(r.get("opr"), "Operation", 1)
        if opr is None:
            raise RowError("Operation number is empty")
        new = {"sku": sku, "rev": rev, "opr": opr, "name": _txt(r.get("name")), "note": _txt(r.get("note")),
               "ccn": None, "sub": None, "lab": None}
        if _txt(r.get("ccn")):
            c = conn.execute("SELECT id FROM ccn WHERE code = ?", (_txt(r.get("ccn")).upper(),)).fetchone()
            if not c:
                raise RowError(f"Unknown cost centre {_txt(r.get('ccn'))} — import the cost centres first")
            new["ccn"] = c["id"]
        for f, what in (("setup", "Machine setup h"), ("run", "Machine run h"), ("wait", "Wait days"),
                        ("lsetup", "Labour setup h"), ("lrun", "Labour run h"), ("sprice", "Subcontract price")):
            new[f] = _num(r.get(f), what, 0)
        new["slead"] = _int(r.get("slead"), "Subcontract lead days", 0)
        new["npeop"] = _num(r.get("npeop"), "People", 0)
        if new["npeop"] == 0:
            raise RowError("People: above 0")
        if _txt(r.get("lab")):
            b = conn.execute("SELECT id FROM lab WHERE code = ?", (_txt(r.get("lab")).upper(),)).fetchone()
            if not b:
                raise RowError(f"Unknown labour type {_txt(r.get('lab'))} — import the labour types first")
            new["lab"] = b["id"]
        if _txt(r.get("sub")):
            t = conn.execute("SELECT id, role FROM trd WHERE code = ?", (_txt(r.get("sub")).upper(),)).fetchone()
            if not t or not any(x in (t["role"] or "") for x in "MS"):
                raise RowError(f"{_txt(r.get('sub'))} is not a subcontractor (role M) or supplier")
            if new["lab"]:
                raise RowError("A subcontracted operation has no labour of ours")
            if new["sprice"] is None:
                raise RowError("A subcontracted operation needs its price per unit (0 or more)")
            new["sub"] = t["id"]
        # the operation as a whole is checked across the file (name and cost centre once, labour per line)
        ops = ctx.setdefault("rtg_ops", {})
        k = (sku, rev, opr)
        first = k not in ops
        if first:
            if not new["name"] or not new["ccn"]:
                raise RowError(f"Operation {opr}: its first line needs the name and the cost centre")
            ops[k] = new
        else:
            o = ops[k]
            if new["sub"] or o["sub"]:
                if new["lab"]:
                    raise RowError(f"Operation {opr} is subcontracted — no labour of ours")
            if not new["lab"]:
                raise RowError(f"Operation {opr} is already on another line — a second line only adds a labour type")
        return (f"{sku} rev {rev} / op {opr}" + (" (labour)" if not first else ""), None,
                dict(new, _first=first, _note="replaces the draft's operations" if old else None))

    def apply_all(self, conn, lines, ctx):
        groups: Dict[tuple, Dict[int, dict]] = {}
        for l in lines:
            g = groups.setdefault((l["sku"], l["rev"]), {})
            if l["_first"]:
                g[l["opr"]] = dict(l, labs=[])
            if l["lab"] and l["opr"] in g:
                g[l["opr"]]["labs"].append((l["lab"], l["npeop"] or 1, l["lsetup"] or 0, l["lrun"] or 0))
        docs = []
        for (sku, rev), ops in groups.items():
            r = conn.execute("SELECT id FROM rtg WHERE sku = ? AND rev = ?", (sku, rev)).fetchone()
            if r:
                rid = r["id"]
                conn.execute("DELETE FROM rtl WHERE rto IN (SELECT id FROM rto WHERE rtg = ?)", (rid,))
                conn.execute("DELETE FROM rto WHERE rtg = ?", (rid,))
            else:
                rid = conn.execute("INSERT INTO rtg (sku, rev, note, cre, dcre) VALUES (?, ?, ?, ?, ?)",
                                   (sku, rev, ctx.get("note") or "Excel import", audit.USER.get(), audit.now())).lastrowid
            for opr in sorted(ops):
                o = ops[opr]
                sub = o["sub"]
                oid = conn.execute("INSERT INTO rto (rtg, opr, name, ccn, setup, run, wait, note, sub, sprice, slead) "
                                   "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                                   (rid, opr, o["name"], o["ccn"], 0 if sub else (o["setup"] or 0),
                                    0 if sub else (o["run"] or 0), o["wait"] or 0, o["note"],
                                    sub, o["sprice"] if sub else None, (o["slead"] or 0) if sub else None)).lastrowid
                conn.executemany("INSERT INTO rtl (rto, lab, npeop, setup, run) VALUES (?, ?, ?, ?, ?)",
                                 [(oid, *x) for x in ([] if sub else o["labs"])])
            docs.append(f"{sku} rev {rev}")
        return docs


@kind("RES", "Reorder rules", "RES", "res", [
    ("sku", "Part number", True, None),
    ("loc", "Location", True, "Full code of an own warehouse or plant (12AW1)"),
    ("res", "Rule", True, "11 / 12 safety stock · 21 / 22 safety stock + reorder qty · 31 / 32 MIN / MAX · "
                          "40 interval + reorder qty (Parameters > Codes > Reorder rules)"),
    ("par1", "Parameter 1", False, "11/12/21/22: safety stock · 31/32: MIN · 40: interval in days"),
    ("par2", "Parameter 2", False, "21/22/40: reorder qty · 31/32: MAX"),
    ("par3", "Parameter 3", False, None),
    ("par4", "Parameter 4", False, None),
], 6, "One line per part and location; a new line replaces that part's rule at that location.")
class ResKind:
    key = ("sku", "loc")

    def check(self, conn, r, ctx):
        sku = resolve_sku(conn, _txt(r.get("sku")) or "")
        if not sku:
            raise RowError(f"Part {_txt(r.get('sku')) or '(empty)'} not found")
        lcode = _txt(r.get("loc"))
        loc = conn.execute("SELECT l.id, l.type, t.role FROM loc l JOIN trd t ON t.id = l.trd WHERE l.full = ?",
                           (lcode or "",)).fetchone()
        if not loc:
            raise RowError(f"Location {lcode or '(empty)'} not found")
        if "O" not in (loc["role"] or "") or loc["type"] not in REORDER_LOC_TYPES:
            raise RowError(f"{lcode}: rules are only set on an own company's warehouse or plant")
        res = _int(r.get("res"), "Rule")
        if res is None:
            raise RowError("Rule is empty")
        if not conn.execute("SELECT 1 FROM cod WHERE dom = 'res.res' AND code = ? AND fact = 1", (str(res),)).fetchone():
            raise RowError(f"Unknown or inactive rule {res}")
        old = conn.execute("SELECT * FROM res WHERE sku = ? AND loc = ?", (sku, loc["id"])).fetchone()
        p = {f"par{i}": (_num(r.get(f"par{i}"), f"Parameter {i}", 0) if r.get(f"par{i}") is not None
                         else (old[f"par{i}"] if old and old["res"] == res else 0) or 0) for i in range(1, 5)}
        if res in (21, 22, 40) and p["par2"] <= 0:
            raise RowError("Reorder qty (parameter 2) must be more than 0")
        if res in (31, 32) and p["par2"] <= p["par1"]:
            raise RowError("MAX (parameter 2) must be more than MIN (parameter 1)")
        if res == 40 and p["par1"] <= 0:
            raise RowError("Interval in days (parameter 1) must be more than 0")
        return f"{sku} @ {lcode}", old, {"sku": sku, "loc": loc["id"], "res": res, **p}

    def apply(self, conn, key, old, new, ctx):
        conn.execute("INSERT INTO res (sku, loc, res, par1, par2, par3, par4) VALUES (?, ?, ?, ?, ?, ?, ?) "
                     "ON CONFLICT (sku, loc) DO UPDATE SET res = excluded.res, par1 = excluded.par1, "
                     "par2 = excluded.par2, par3 = excluded.par3, par4 = excluded.par4",
                     (new["sku"], new["loc"], new["res"], new["par1"], new["par2"], new["par3"], new["par4"]))


@kind("RPL", "Replacements", "PAR", "rpl", [
    ("old", "Part replaced", True, "The old part number"),
    ("new", "Replaced by", True, "The part number that replaces it (must exist: import the parts first)"),
    ("typ", "Type", False, "1 one-way (the new one can go for the old, not back) or 2 two-way "
                           "(interchangeable). Empty = 1"),
    ("dfrom", "Replaced since", False, "Date (empty = today)"),
    ("rsn", "Reason", False, "New design, supplier change..."),
], 7, "A manufacturer's replacement file (superseded parts). A part already replaced by another one: the old "
      "link is closed and kept in its history.")
class RplKind:
    key = ("old",)
    whole = True        # apply() needs the whole line, not only what changed

    def check(self, conn, r, ctx):
        import replacements
        old = resolve_sku(conn, _txt(r.get("old")) or "")
        if not old:
            raise RowError(f"Part {_txt(r.get('old')) or '(empty)'} not found")
        new = resolve_sku(conn, _txt(r.get("new")) or "")
        if not new:
            raise RowError(f"Part {_txt(r.get('new')) or '(empty)'} not found — import the parts first")
        if new == old:
            raise RowError("A part cannot replace itself")
        typ = _txt(r.get("typ")) or "1"
        typ = {"one-way": "1", "two-way": "2"}.get(typ.lower(), typ)
        if typ not in ("1", "2"):
            raise RowError("Type: 1 (one-way) or 2 (two-way)")
        # a loop, within the database or within this file
        planned = ctx.setdefault("rpl_plan", {})
        seen, cur = {old}, new
        for _ in range(60):
            if cur in seen:
                raise RowError(f"{new} leads back to {old} — that would loop")
            seen.add(cur)
            nxt = planned.get(cur)
            if nxt is None:
                f = replacements.forward(conn, cur)
                nxt = f[0][0] if f else None
            if not nxt:
                break
            cur = nxt
        planned[old] = new
        dfrom = r.get("dfrom")
        if dfrom is not None:
            try:
                dfrom = date.fromisoformat(str(dfrom)[:10]).isoformat()
            except ValueError:
                raise RowError("Replaced since: a date YYYY-MM-DD")
        act = replacements.active_of(conn, old)
        old_row = {"new": act["new"], "typ": act["typ"]} if act else None
        new_row = {"new": new, "typ": typ}
        if act and act["new"] == new and act["typ"] == typ:
            return old, old_row, new_row                       # same: unchanged
        return old, old_row, dict(new_row, dfrom=dfrom, rsn=_txt(r.get("rsn")))

    def apply(self, conn, key, old, new, ctx):
        import replacements
        replacements.create(conn, key, replacements.ReplacementIn(new=new["new"], typ=new["typ"],
                                                                  dfrom=new.get("dfrom"), rsn=new.get("rsn")),
                            audit.USER.get())

    def diff_skip(self):
        return {"dfrom", "rsn"}


@kind("CPR", "Sales prices", "SAL", None, [
    ("sku", "Part number", True, None),
    ("customer", "Customer", False, "Customer code — empty = the list price, for every customer"),
    ("qmin", "From qty", False, "Quantity break: the price from this quantity on (empty = any quantity)"),
    ("price", "Price", True, "Unit price excl. VAT, per stock unit"),
    ("cur", "Currency", False, "Empty = the base currency"),
    ("dfrom", "Valid from", False, "YYYY-MM-DD (empty = today for a change, always for a first price)"),
    ("dto", "Valid to", False, "YYYY-MM-DD (empty = open)"),
    ("note", "Note", False, None),
], 4, "Customer price lists and quantity breaks (5.3). One line per part, customer and quantity break. A price without "
      "a break and without an end date follows the history (the old one closes the day before); a break line with the "
      "same part, customer, quantity and start date is replaced.")
class CprKind:
    key = None

    def check(self, conn, r, ctx):
        import pricing
        sku = resolve_sku(conn, _txt(r.get("sku")) or "")
        if not sku:
            raise RowError(f"Part {_txt(r.get('sku')) or '(empty)'} not found — import the parts first")
        cid = _http(pricing._customer_id, conn, _txt(r.get("customer")))
        qmin = _num(r.get("qmin"), "From qty", 0)
        if qmin is not None and qmin <= 0:
            raise RowError("From qty has to be above zero")
        price = _num(r.get("price"), "Price", 0)
        if price is None:
            raise RowError("Price is required")
        cur = _http(currency.check, conn, _txt(r.get("cur"))) if _txt(r.get("cur")) else currency.base_code(conn)
        dd = {}
        for f, what in (("dfrom", "Valid from"), ("dto", "Valid to")):
            v = _txt(r.get(f))
            if v:
                v = v[:10]
                try:
                    date.fromisoformat(v)
                except ValueError:
                    raise RowError(f"{what} {v}: a date as YYYY-MM-DD")
            dd[f] = v
        if dd["dfrom"] and dd["dto"] and dd["dto"] < dd["dfrom"]:
            raise RowError("Valid to is before valid from")
        who = _txt(r.get("customer")) or "list price"
        cur_line = pricing.fixed_line(conn, "S", sku, cid) if qmin in (None, 1) else None
        note = f"replaces {cur_line['price']:g}" if cur_line and cur_line["price"] != price else None
        return (f"{sku} / {who}" + (f" / {qmin:g}+" if qmin else ""), None,
                {"sku": sku, "trd": cid, "qmin": qmin, "price": price, "cur": cur, **dd,
                 "note": _txt(r.get("note")), "_note": note})

    def apply_all(self, conn, lines, ctx):
        import pricing
        with audit.track(conn, "prc", "side = 'S' AND sku IS NOT NULL"):
            for l in lines:
                pricing.add_sales_price(conn, l["sku"], l["trd"], l["qmin"], l["price"], l["cur"],
                                        l["dfrom"], l["dto"], l["note"])
        return []


@kind("ALT", "Alternatives", "PAR", "alt", [
    ("a", "Part", True, "The part asked for"),
    ("b", "Alternative", True, "The part that can be sold instead (must exist: import the parts first)"),
    ("both", "Both ways", False, "Y = each can go for the other (empty = Y) · N = only the alternative for the part"),
    ("note", "Note", False, "Longer thread, needs an adapter…"),
], 8, "A cross-reference file (equivalents from other brands). Both parts stay active and are stocked on their own — "
      "for a part that is retired, use Replacements.")
class AltKind:
    key = ("a", "b")
    whole = True

    def check(self, conn, r, ctx):
        a = resolve_sku(conn, _txt(r.get("a")) or "")
        if not a:
            raise RowError(f"Part {_txt(r.get('a')) or '(empty)'} not found")
        b = resolve_sku(conn, _txt(r.get("b")) or "")
        if not b:
            raise RowError(f"Part {_txt(r.get('b')) or '(empty)'} not found — import the parts first")
        if a == b:
            raise RowError("A part is not an alternative to itself")
        both = _bool(r.get("both"), "Both ways")
        both = 1 if both is None else both
        note = _txt(r.get("note"))
        row = conn.execute("SELECT ftwo, note FROM alt WHERE a = ? AND b = ?", (a, b)).fetchone()
        rev = conn.execute("SELECT ftwo, note FROM alt WHERE a = ? AND b = ?", (b, a)).fetchone()
        if row:
            old = {"both": row["ftwo"], "note": row["note"]}
        elif rev and rev["ftwo"]:
            old = {"both": 1, "note": rev["note"]}             # already both ways, stored the other way round
        else:
            old = None
        new = {"both": 1 if (rev and not row) else both}
        if note is not None:
            new["note"] = note
        return f"{a} / {b}", old, new

    def apply(self, conn, key, old, new, ctx):
        import alternatives
        a, b = key.split(" / ")
        alternatives.create(conn, a, alternatives.AltIn(sku=b, both=bool(new["both"]), note=new.get("note")),
                            audit.USER.get())


@kind("SPC", "Specs of parts", "PAR", "psp", [
    ("sku", "Part number", True, "Must exist: import the parts first"),
    ("act", "Kind", True, "is = what the part is · one of / at most / at least = what it accepts from the other parts"),
    ("spec", "Spec", True, "Its code or its name (Parameters > Codes > Specs) — created there first"),
    ("val", "Value", True, "60 · DISC; RIM · a number alone for at most and at least"),
], 9, "One line per spec: a deep wheel IS rim depth 60, a mudguard accepts rim depth AT MOST 40. The specs already on a part "
      "that are not in the file stay.")
class SpcKind:
    key = ("sku", "act", "spec")
    whole = False
    ACTS = {"IS": "IS", "IN": "IN", "ONE OF": "IN", "MAX": "MAX", "AT MOST": "MAX", "MIN": "MIN", "AT LEAST": "MIN"}

    def check(self, conn, r, ctx):
        import partspecs
        sku = resolve_sku(conn, _txt(r.get("sku")) or "")
        if not sku:
            raise RowError(f"Part {_txt(r.get('sku')) or '(empty)'} not found — import the parts first")
        act = self.ACTS.get((_txt(r.get("act")) or "").upper())
        if not act:
            raise RowError("Kind is: is, one of, at most or at least")
        s = _txt(r.get("spec")) or ""
        c = conn.execute("SELECT code, name FROM cod WHERE dom = 'par.spc' AND (code = ? OR name = ? COLLATE NOCASE) ORDER BY code = ? DESC",
                         (s.upper(), s, s.upper())).fetchone()
        if not c:
            raise RowError(f"Spec {s or '(empty)'} is not in the list — add it in Parameters > Codes > Specs")
        val = partspecs.values(_txt(r.get("val")))
        if not val:
            raise RowError("The value is empty")
        if act in ("MAX", "MIN") and (len(val) > 1 or partspecs._num(val[0]) is None):
            raise RowError("At most and at least take one number, without the unit")
        if act in ("MAX", "MIN"):
            o = conn.execute("SELECT val FROM psp WHERE sku = ? AND act = ? AND spc = ?", (sku, "MIN" if act == "MAX" else "MAX", c["code"])).fetchone()
            other = float(o["val"]) if o else None
            if other is not None and (float(val[0]) < other if act == "MAX" else float(val[0]) > other):
                raise RowError(f"At least and at most contradict each other: the part has {other:g} on the other side")
        old = conn.execute("SELECT val FROM psp WHERE sku = ? AND act = ? AND spc = ?", (sku, act, c["code"])).fetchone()
        return f"{sku} / {act} / {c['code']}", {"val": old["val"]} if old else None, {"val": "; ".join(val)}

    def apply(self, conn, key, old, new, ctx):
        sku, act, spc = key.split(" / ")
        if old:
            conn.execute("UPDATE psp SET val = ? WHERE sku = ? AND act = ? AND spc = ?", (new["val"], sku, act, spc))
        else:
            n = (conn.execute("SELECT MAX(line) FROM psp WHERE sku = ?", (sku,)).fetchone()[0] or 0) + 10
            conn.execute("INSERT INTO psp (sku, line, act, spc, val) VALUES (?, ?, ?, ?, ?)", (sku, n, act, spc, new["val"]))


# ═════════════════════════════ Reading and checking a file ═════════════════════════════

def _map_headers(k, header):
    """Column index -> field code, from the header row (label or code, with or
    without the *, any case)."""
    names = {}
    for code, label, _, _ in k["cols"]:
        names[_norm_header(code)] = code
        names[_norm_header(label)] = code
    found, unknown = {}, []
    for i, h in enumerate(header):
        if h is None or str(h).strip() == "":
            continue
        c = names.get(_norm_header(h))
        if c and c not in found.values():
            found[i] = c
        else:
            unknown.append(str(h))
    return found, unknown


def _decode(body):
    try:
        data = base64.b64decode(body.content)
    except Exception:
        raise HTTPException(400, "The file could not be read")
    if len(data) > 30 * 1024 * 1024:
        raise HTTPException(400, "File too big (30 MB max) — split it")
    try:
        rows = xlsx.read(data, body.filename or "")
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception:
        raise HTTPException(400, "This is not an Excel (.xlsx) or CSV file the software can read")
    # the header is the first row that is not empty
    while rows and not any(v is not None and str(v).strip() for v in rows[0]):
        rows.pop(0)
    if not rows:
        raise HTTPException(400, "The file is empty")
    return rows


def _same(a, b):
    if a is None or a == "":
        return b is None or b == ""
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(a - b) < 1e-9
    return str(a) == str(b)


def check_file(conn, code, body, ctx):
    k = KINDS[code]
    impl = k["impl"]()
    rows = _decode(body)
    header, data = rows[0], rows[1:]
    colmap, unknown = _map_headers(k, header)
    have = set(colmap.values())
    missing = [label for c, label, req, _ in k["cols"] if req and c not in have and c not in ("name", "roles")]
    if missing:
        raise HTTPException(400, f"Column(s) missing: {', '.join(missing)} — download the template to see the "
                                 "expected columns")
    if len(data) > MAX_LINES:
        raise HTTPException(400, f"{len(data):,} lines — {MAX_LINES:,} at most per file, split it")
    out, seen = [], {}
    skip = getattr(impl, "diff_skip", lambda: set())() | {"_note"}
    for n, raw in enumerate(data, start=2):
        if not any(v is not None and str(v).strip() for v in raw):
            continue
        r = {colmap[i]: v for i, v in enumerate(raw) if i in colmap}
        # what the line is about, even when it is refused before its key is known
        firsts = [k["cols"][0][0]] + ([k["cols"][1][0]] if impl.key is None or len(impl.key) > 1 else [])
        line = {"row": n, "raw": raw, "key": " / ".join(_txt(r.get(c)) or "?" for c in firsts)}
        try:
            key, old, new = impl.check(conn, r, ctx)
            line["key"] = key
            if impl.key is not None:
                if key in seen:
                    raise RowError(f"{key} is already on line {seen[key]} of the file")
                seen[key] = n
            if impl.key is None:
                line["action"] = "add"
                line["detail"] = new.get("_note") or ""
            elif old is None:
                line["action"] = "new"
                line["detail"] = ""
            else:
                changes = {f: (old[f] if f in old.keys() else None, v) for f, v in new.items()
                           if f not in skip and not _same(old[f] if f in old.keys() else None, v)}
                if not changes:
                    line["action"] = "same"
                    line["detail"] = ""
                else:
                    line["action"] = "update"
                    line["detail"] = "; ".join(f"{audit.label(k['table'], f)}: {_show(a)} -> {_show(b)}"
                                               for f, (a, b) in changes.items())
            line["_old"], line["_new"] = old, new
        except RowError as e:
            line["action"], line["detail"], line["key"] = "error", str(e), line.get("key")
        out.append(line)
    return k, impl, out, unknown


def _show(v):
    if v is None or v == "":
        return "(empty)"
    if isinstance(v, float):
        return f"{v:.10g}"
    return str(v)


def _counts(lines):
    c = {"new": 0, "update": 0, "same": 0, "add": 0, "error": 0}
    for l in lines:
        c[l["action"]] += 1
    return c


# ═════════════════════════════ Routes ═════════════════════════════

class FileIn(BaseModel):
    filename: Optional[str] = None
    content: str                           # the file, base64
    create_brands: bool = False            # parts: create the brands not in the list yet
    ddoc: Optional[Day] = None             # opening stock: date of the documents
    note: Optional[str] = None             # opening stock: reason on the documents


def _kind(request, code):
    k = KINDS.get(code.upper())
    if not k:
        raise HTTPException(404, f"Unknown import {code}")
    if not auth.can(request, k["dom"], 2):
        raise HTTPException(403, f"Importing {k['name'].lower()} needs the {k['dom']} permission at level 2")
    return k


def _ctx(request, body):
    ddoc = None
    if body.ddoc:
        try:
            ddoc = date.fromisoformat(body.ddoc[:10]).isoformat()
        except ValueError:
            raise HTTPException(400, "Date: YYYY-MM-DD")
    return {"create_brands": body.create_brands, "ddoc": ddoc, "note": (body.note or "").strip() or None,
            "locs": auth.allowed_locs(auth.user_of(request))}


@router.get("/api/import/kinds")
def list_kinds(request: Request):
    return [{"code": k["code"], "name": k["name"], "dom": k["dom"], "order": k["order"], "help": k["help"],
             "allowed": auth.can(request, k["dom"], 2),
             "cols": [{"code": c, "label": l, "required": req, "help": h} for c, l, req, h in k["cols"]]}
            for k in sorted(KINDS.values(), key=lambda x: x["order"])]


@router.get("/api/import/{code}/template")
def template(code: str, request: Request):
    k = _kind(request, code)
    cols = [{"label": l + ("*" if req else ""), "type": "txt", "width": max(len(l) + 3, 14)} for _, l, req, _ in k["cols"]]
    helpc = [{"label": "Column", "type": "txt", "width": 32}, {"label": "Required", "type": "txt", "width": 12},
             {"label": "What to put in it", "type": "txt", "width": 100}]
    help_rows = [[l, "yes" if req else "", h or ""] for _, l, req, h in k["cols"]]
    help_rows += [["", "", ""], ["How it works", "", k["help"]],
                  ["", "", "A line is found by its key: there it is updated, otherwise created. An empty cell leaves "
                           "the value as it is — it never erases."],
                  ["", "", "Import the file in the software (Parameters > Import): it is checked first, nothing is "
                           "written until you confirm."]]
    data = xlsx.build_book([{"title": k["name"], "columns": cols, "rows": []},
                            {"title": "Help", "columns": helpc, "rows": help_rows, "filters": False}])
    return Response(content=data, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="import-{k["name"].lower().replace(" ", "-")}.xlsx"'})


@router.post("/api/import/{code}/check")
def check(code: str, body: FileIn, request: Request):
    k = _kind(request, code)
    conn = get_conn()
    try:
        ctx = _ctx(request, body)
        k, impl, lines, unknown = check_file(conn, k["code"], body, ctx)
    finally:
        conn.rollback()
        conn.close()
    counts = _counts(lines)
    errors = [l for l in lines if l["action"] == "error"]
    shown = [l for l in lines if l["action"] != "error"][:PREVIEW_LINES]
    strip = lambda l: {"row": l["row"], "action": l["action"], "key": l.get("key"), "detail": l["detail"]}
    return {"kind": k["code"], "name": k["name"], "counts": counts, "total": len(lines),
            "unknown_columns": unknown, "new_brands": sorted(ctx.get("new_brands", [])),
            "lines": [strip(l) for l in shown], "errors": [strip(l) for l in errors[:2000]],
            "more_errors": max(0, len(errors) - 2000)}


@router.post("/api/import/{code}/run")
def run(code: str, body: FileIn, request: Request):
    """Check again (the data may have changed since), then write every valid
    line in one transaction. Lines in error are skipped."""
    k = _kind(request, code)
    conn = get_conn()
    try:
        ctx = _ctx(request, body)
        k, impl, lines, _ = check_file(conn, k["code"], body, ctx)
        todo = [l for l in lines if l["action"] in ("new", "update", "add")]
        docs = []
        try:
            if impl.key is None:
                docs = impl.apply_all(conn, [l["_new"] for l in todo], ctx)
                conn.commit()
            else:
                # the whole table before / after: every field written is in the change log
                trk = audit.tracks(audit.track(conn, k["table"]),
                                   *([audit.track(conn, "cod", "dom = 'par.brd'")] if k["code"] == "PAR" else []),
                                   *([audit.track(conn, "prc", "side = 'S' AND sku IS NOT NULL")] if k["code"] == "PAR" else []),
                                   *([audit.track(conn, "prc", "side = 'P'")] if k["code"] == "PSU" else []))
                trk.start()
                for l in todo:
                    new = dict(l["_new"])
                    new.pop("_note", None)
                    if l["action"] == "update" and not getattr(impl, "whole", False):
                        # only the fields that change are written
                        skip = getattr(impl, "diff_skip", lambda: set())()
                        new = {f: v for f, v in new.items()
                               if f in skip or f == "fdef" or not _same(l["_old"][f] if f in l["_old"].keys() else None, v)}
                    impl.apply(conn, l["key"], l["_old"], new, ctx)
                conn.commit()
                trk.done()
        except HTTPException:
            conn.rollback()
            raise
        except Exception as e:
            conn.rollback()
            raise HTTPException(400, f"Nothing was imported — {e}")
    finally:
        conn.close()
    c = _counts(lines)
    return {"kind": k["code"], "created": c["new"], "updated": c["update"], "unchanged": c["same"],
            "added": c["add"], "skipped": c["error"], "documents": docs, "new_brands": sorted(ctx.get("new_brands", []))}


@router.post("/api/import/{code}/errors")
def error_file(code: str, body: FileIn, request: Request):
    """The lines in error, as they were in the file, with an Error column —
    correct them there and import that file again."""
    k = _kind(request, code)
    conn = get_conn()
    try:
        rows = _decode(body)
        k2, impl, lines, _ = check_file(conn, k["code"], body, _ctx(request, body))
    finally:
        conn.rollback()
        conn.close()
    header = [str(h) if h is not None else "" for h in rows[0]]
    width = len(header)
    cols = [{"label": h, "type": "txt"} for h in header] + [{"label": "Error", "type": "txt", "width": 60}]
    out = []
    for l in lines:
        if l["action"] == "error":
            raw = list(l["raw"]) + [None] * (width - len(l["raw"]))
            out.append(raw[:width] + [l["detail"]])
    data = xlsx.build_book([{"title": f"{k['name']} errors", "columns": cols, "rows": out}])
    return Response(content=data, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="import-{k["code"].lower()}-errors.xlsx"'})
