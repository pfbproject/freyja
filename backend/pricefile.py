"""Freyja — manufacturer price files.

A supplier sends its price list in its own layout. The columns are mapped once
(their header -> our field) and the layout is kept for that supplier (pfm), so
the next file goes straight through. Same two steps as every import:

  1. check   nothing is written. Every line comes back as
               new        a first price from this supplier
               up / down  the price changes (with the %)
               same       nothing changes
               held       the price moves more than the tolerance (± %): it is
                          only written when you say so — a typo in their file,
                          or a real jump worth a look before it lands
               create     a part we do not have yet (only when "create new
                          parts" is ticked), else an error line
               error      with the reason
  2. import  the new / up / down / create lines (and the held ones you accept)
             are written in one transaction, from the date of the price list;
             the previous price is closed the day before, so history stays.
             Errors (and held lines left out) come back as an Excel file with
             a Reason column.

A part is found by our part number, by this supplier's reference (Parts >
Suppliers), by the number without spaces / dashes / dots, then by its
secondary number. A "Replaced by" column links the old part to the new one
(one-way replacement, replacements.py) when both are known — the new part may
come from the same file.
"""
import base64
import json
import re
from datetime import date
from typing import Dict, Optional

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel

import audit
import auth
import currency
import xlsx
from core import get_conn, resolve_sku, Day

router = APIRouter()

TOLP = 20.0               # default tolerance, %
MAX_LINES = 200000

# our field, label, required, help, header names that usually mean it
FIELDS = [
    ("sku", "Part number", True, "Their part number, or ours", ("part number", "part no", "partno", "part", "article",
                                                                "article number", "item", "item number", "reference",
                                                                "ref", "sku", "material", "pn", "p/n", "référence",
                                                                "code article", "artikelnummer")),
    ("price", "Purchase price", True, "Our buying price, per their selling unit", ("price", "net price", "dealer price",
                                                                                    "purchase price", "cost", "net",
                                                                                    "prix", "prix net", "unit price",
                                                                                    "dealer net")),
    ("name", "Description", False, "Used to create a new part", ("description", "designation", "désignation", "name",
                                                                 "libellé", "text", "bezeichnung")),
    ("ref", "Their reference", False, "Kept on the part's supplier line (when it is not the part number column)",
     ("supplier ref", "supplier reference", "vendor part", "their ref")),
    ("cur", "Currency", False, "EUR, GBP… (empty = the layout's currency)", ("currency", "cur", "devise", "ccy")),
    ("list", "List price", False, "Our sales list price — written only when you tick it", ("list price", "retail",
                                                                                          "retail price", "rrp",
                                                                                          "prix public", "msrp")),
    ("new", "Replaced by", False, "The part that supersedes it", ("replaced by", "superseded by", "supersession",
                                                                   "new part", "replacement", "remplacé par")),
    ("moq", "Minimum order qty", False, None, ("moq", "min qty", "minimum order", "minimum")),
    ("mult", "Order multiple", False, None, ("pack", "pack qty", "multiple", "order multiple", "pack size")),
]
FIELD_CODES = [f[0] for f in FIELDS]


def _norm(h):
    return re.sub(r"\s+", " ", str(h or "").strip().lower().replace("*", "").replace("_", " "))


def _flat(s):
    return re.sub(r"[\s\-./]", "", str(s or "")).upper()


def _supplier(conn, code):
    t = conn.execute("SELECT * FROM trd WHERE code = ? COLLATE NOCASE", ((code or "").strip(),)).fetchone()
    if not t or "S" not in (t["role"] or ""):
        raise HTTPException(400, f"Supplier {code or '(empty)'} not found")
    return t


def _rows(body):
    try:
        data = base64.b64decode(body.content)
    except Exception:
        raise HTTPException(400, "The file could not be read")
    if len(data) > 40 * 1024 * 1024:
        raise HTTPException(400, "File too big (40 MB max) — split it")
    try:
        rows = xlsx.read(data, body.filename or "")
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception:
        raise HTTPException(400, "This is not an Excel (.xlsx) or CSV file the software can read")
    hrow = max(1, body.hrow or 1)
    if len(rows) < hrow:
        raise HTTPException(400, f"The file has no row {hrow}")
    return rows[hrow - 1], rows[hrow:], hrow


def _guess(header, saved=None):
    """{field: header} — the saved layout where its headers are still there, else by the usual names."""
    names = {_norm(h): h for h in header if h is not None and str(h).strip()}
    out = {}
    for code, _, _, _, usual in FIELDS:
        if saved and saved.get(code) and _norm(saved[code]) in names:
            out[code] = names[_norm(saved[code])]
            continue
        for u in usual:
            if u in names and names[u] not in out.values():
                out[code] = names[u]
                break
    return out


def _layout(conn, trd_id):
    r = conn.execute("SELECT * FROM pfm WHERE trd = ?", (trd_id,)).fetchone()
    if not r:
        return None
    d = dict(r)
    d["map"] = json.loads(r["map"] or "{}")
    return d


class FileIn(BaseModel):
    supplier: str
    filename: Optional[str] = None
    content: str                         # base64
    hrow: int = 1                        # the row of the headers
    map: Optional[Dict[str, str]] = None  # {field: their header}; empty = the saved layout / a guess
    cur: Optional[str] = None            # the file's currency when it has no column for it
    dfrom: Optional[Day] = None          # the price list is valid from (empty = today)
    tolp: Optional[float] = None         # held over ± this % (empty = the layout's, else 20)
    fnew: Optional[bool] = None          # create the parts we do not have
    accept_held: bool = False            # import: write the held lines too
    list_prices: bool = False            # import: write the list prices of the file
    save_layout: bool = True


def _settings(conn, s, body):
    lay = _layout(conn, s["id"]) or {}
    tolp = body.tolp if body.tolp is not None else (lay.get("tolp") if lay.get("tolp") is not None else TOLP)
    if tolp < 0:
        raise HTTPException(400, "The tolerance is a % above 0")
    fnew = body.fnew if body.fnew is not None else bool(lay.get("fnew"))
    cur = (body.cur or lay.get("cur") or "").strip().upper() or None
    if cur:
        cur = currency.check(conn, cur)
    try:
        dfrom = date.fromisoformat((body.dfrom or date.today().isoformat())[:10]).isoformat()
    except ValueError:
        raise HTTPException(400, "Valid from: YYYY-MM-DD")
    return lay, tolp, fnew, cur, dfrom


def _find(conn, raw, sid):
    """(our part, how it was found) — by our number, this supplier's reference, the flat number, the secondary number."""
    sku = resolve_sku(conn, raw)
    if sku:
        return sku, None
    r = conn.execute("SELECT sku FROM psu WHERE trd = ? AND ref = ? COLLATE NOCASE ORDER BY fdef DESC LIMIT 1",
                     (sid, raw)).fetchone()
    if r:
        return r["sku"], f"their ref {raw}"
    flat = _flat(raw)
    if flat:
        r = conn.execute("SELECT sku FROM psu WHERE trd = ? AND REPLACE(REPLACE(REPLACE(REPLACE(UPPER(ref), '-', ''), ' ', ''),"
                         " '.', ''), '/', '') = ? LIMIT 1", (sid, flat)).fetchone()
        if r:
            return r["sku"], f"their ref {raw}"
        r = conn.execute("SELECT sku FROM par WHERE REPLACE(REPLACE(REPLACE(REPLACE(UPPER(sku), '-', ''), ' ', ''), '.', ''),"
                         " '/', '') = ? ORDER BY sku LIMIT 1", (flat,)).fetchone()
        if r:
            return r["sku"], f"read as {r['sku']}"
    r = conn.execute("SELECT sku FROM par WHERE sku2 = ? COLLATE NOCASE ORDER BY sku LIMIT 1", (raw,)).fetchone()
    if r:
        return r["sku"], f"secondary number of {r['sku']}"
    return None, None


def check_file(conn, body):
    from importer import RowError, _num, _txt
    s = _supplier(conn, body.supplier)
    lay, tolp, fnew, cur, dfrom = _settings(conn, s, body)
    header, data, hrow = _rows(body)
    m = {k: v for k, v in (body.map or {}).items() if v} or _guess(header, lay.get("map"))
    unknown = [k for k in m if k not in FIELD_CODES]
    if unknown:
        raise HTTPException(400, f"Unknown field(s): {', '.join(unknown)}")
    idx = {}
    names = {_norm(h): i for i, h in enumerate(header) if h is not None}
    for f, h in m.items():
        if _norm(h) not in names:
            raise HTTPException(400, f"Column '{h}' is not in row {hrow} of the file")
        idx[f] = names[_norm(h)]
    missing = [label for code, label, req, _, _ in FIELDS if req and code not in idx]
    if missing:
        raise HTTPException(400, f"Map the column(s): {', '.join(missing)}")
    if len(data) > MAX_LINES:
        raise HTTPException(400, f"{len(data):,} lines — {MAX_LINES:,} at most per file, split it")
    sup_cur = conn.execute("SELECT cur FROM loc WHERE trd = ? AND type = 'SF' AND cur IS NOT NULL LIMIT 1",
                           (s["id"],)).fetchone()
    out, seen, creating = [], {}, {}
    for n, raw in enumerate(data, start=hrow + 1):
        if not any(v is not None and str(v).strip() for v in raw):
            continue
        get = lambda f: raw[idx[f]] if f in idx and idx[f] < len(raw) else None
        their = _txt(get("sku")) or ""
        line = {"row": n, "raw": raw, "their": their, "sku": None, "action": None, "old": None, "new": None,
                "pct": None, "cur": None, "detail": ""}
        try:
            if not their:
                raise RowError("Part number is empty")
            price = _num(get("price"), "Price", 0)
            if price is None:
                raise RowError("Price is empty")
            lcur = _txt(get("cur"))
            if lcur:
                try:
                    lcur = currency.check(conn, lcur.upper())
                except HTTPException as e:
                    raise RowError(e.detail)
            sku, how = _find(conn, their, s["id"])
            key = sku or _flat(their)
            if key in seen:
                raise RowError(f"{their} is already on row {seen[key]} of the file")
            seen[key] = n
            old = conn.execute("SELECT * FROM v_psu WHERE sku = ? AND trd = ?", (sku, s["id"])).fetchone() if sku else None
            lcur = lcur or cur or (old["cur"] if old and old["cur"] else None) or (sup_cur["cur"] if sup_cur else None)
            line.update({"sku": sku, "new": price, "cur": lcur, "detail": how or ""})
            line["_v"] = {"ref": _txt(get("ref")) or (their if sku and their.upper() != sku else None),
                          "name": _txt(get("name")), "list": _num(get("list"), "List price", 0),
                          "moq": _num(get("moq"), "Minimum order qty", 0), "mult": _num(get("mult"), "Order multiple", 0),
                          "repl": (_txt(get("new")) or "").strip() or None}
            if not sku:
                if not fnew:
                    raise RowError(f"{their} is not one of our parts (tick 'create the new parts' to add it)")
                if not line["_v"]["name"]:
                    raise RowError(f"{their} is new: a description is needed to create it")
                new_sku = their.strip().upper()
                creating[_flat(new_sku)] = new_sku
                line.update({"sku": new_sku, "action": "create", "detail": "new part"})
            elif not old or old["price"] is None:
                line["action"] = "new"
            else:
                line["old"] = old["price"]
                if lcur and old["cur"] and lcur != old["cur"]:
                    line["action"] = "update"
                    line["detail"] = f"currency {old['cur']} -> {lcur}"
                elif abs(old["price"] - price) < 1e-9:
                    line["action"] = "same"
                else:
                    pct = (price - old["price"]) / old["price"] * 100 if old["price"] else None
                    line["pct"] = round(pct, 1) if pct is not None else None
                    line["action"] = "up" if price > old["price"] else "down"
                    if pct is None or abs(pct) > tolp + 1e-9:
                        line["action"] = "held"
                        line["detail"] = (f"{'+' if price > old['price'] else ''}{line['pct']}% — over ± {tolp:g}%"
                                          if pct is not None else "was 0")
                        line["dir"] = "up" if price > old["price"] else "down"
        except RowError as e:
            line["action"], line["detail"] = "error", str(e)
        out.append(line)
    # "Replaced by": the new part must be ours, or created by this file
    for line in out:
        r = line.get("_v", {}).get("repl") if line["action"] != "error" else None
        if not r:
            continue
        new, _ = _find(conn, r, s["id"])
        if not new and _flat(r) in creating:
            new = creating[_flat(r)]
        if not new:
            line["note"] = f"replaced by {r}: not one of our parts — not linked"
        elif new == line["sku"]:
            line["note"] = None
        else:
            line["_repl"] = new
            line["note"] = f"replaced by {new}"
            if line["action"] == "same":
                line["action"] = "update"
    return s, lay, {"tolp": tolp, "fnew": fnew, "cur": cur, "dfrom": dfrom, "hrow": hrow, "map": m}, out, header


def _counts(lines):
    c = {k: 0 for k in ("new", "up", "down", "update", "same", "held", "create", "error")}
    for l in lines:
        c[l["action"]] += 1
    return c


def _strip(l):
    return {k: l.get(k) for k in ("row", "their", "sku", "action", "old", "new", "pct", "cur", "detail", "note")}


def _need(request, body):
    if not auth.can(request, "PSU", 2):
        raise HTTPException(403, "Price files need the Part suppliers permission (PSU) at level 2")
    if body.fnew and not auth.can(request, "PAR", 2):
        raise HTTPException(403, "Creating parts needs the Parts permission (PAR) at level 2")


# ═════════════════════════════ Routes ═════════════════════════════

@router.get("/api/price-files/fields")
def fields():
    return [{"code": c, "label": l, "required": r, "help": h} for c, l, r, h, _ in FIELDS]


@router.get("/api/price-files/layout/{supplier}")
def get_layout(supplier: str):
    conn = get_conn()
    try:
        s = _supplier(conn, supplier)
        lay = _layout(conn, s["id"])
        return {"supplier": s["code"], "name": s["name"], "layout": lay}
    finally:
        conn.close()


class HeadIn(BaseModel):
    supplier: str
    filename: Optional[str] = None
    content: str
    hrow: int = 1


@router.post("/api/price-files/headers")
def headers(body: HeadIn):
    """The file's headers, a few lines, and the mapping proposed (the saved layout, else a guess)."""
    conn = get_conn()
    try:
        s = _supplier(conn, body.supplier)
        header, data, hrow = _rows(body)
        lay = _layout(conn, s["id"])
        cols = [str(h) for h in header if h is not None and str(h).strip()]
        sample = [[None if v is None else str(v) for v in r] for r in data[:5]]
        return {"columns": cols, "header": [None if h is None else str(h) for h in header], "sample": sample,
                "lines": len(data), "map": _guess(header, lay["map"] if lay else None), "saved": bool(lay),
                "layout": lay}
    finally:
        conn.close()


@router.post("/api/price-files/check")
def check(body: FileIn, request: Request):
    _need(request, body)
    conn = get_conn()
    try:
        s, lay, st, lines, _ = check_file(conn, body)
    finally:
        conn.rollback()
        conn.close()
    shown = [l for l in lines if l["action"] not in ("error", "same")]
    return {"supplier": s["code"], "settings": st, "counts": _counts(lines), "total": len(lines),
            "lines": [_strip(l) for l in shown[:1000]], "more": max(0, len(shown) - 1000),
            "errors": [_strip(l) for l in lines if l["action"] == "error"][:2000]}


@router.post("/api/price-files/run")
def run(body: FileIn, request: Request):
    """Check again, then write in one go. Errors are skipped; held lines only with accept_held."""
    import pricing
    import replacements
    _need(request, body)
    conn = get_conn()
    try:
        s, lay, st, lines, _ = check_file(conn, body)
        todo = [l for l in lines if l["action"] in ("new", "up", "down", "update", "create")
                or (l["action"] == "held" and body.accept_held)]
        uid = auth.me_id(request)
        new_parts = [l["sku"] for l in todo if l["action"] == "create"]
        trk = audit.tracks(audit.track(conn, "par", f"sku IN ({','.join('?' * len(new_parts)) or 'NULL'})", new_parts),
                           audit.track(conn, "rpl", "1 = 1"),
                           audit.track(conn, "prc", "side = 'P' AND trd = ?", (s["id"],)),
                           audit.track(conn, "psu", "trd = ?", (s["id"],)),
                           audit.track(conn, "pfm", "trd = ?", (s["id"],)),
                           *([audit.track(conn, "prc", "side = 'S' AND trd IS NULL AND sku IS NOT NULL")]
                             if body.list_prices else [])).start()
        created = linked = 0
        skipped = []
        try:
            for l in todo:
                v, sku = l["_v"], l["sku"]
                if l["action"] == "create":
                    conn.execute("INSERT INTO par (sku, name, uni) VALUES (?, ?, 'u')", (sku, v["name"]))
                    created += 1
                ps = conn.execute("SELECT id FROM psu WHERE sku = ? AND trd = ?", (sku, s["id"])).fetchone()
                sets = {k: v[k] for k in ("ref", "moq", "mult") if v.get(k) is not None}
                if ps:
                    if sets:
                        conn.execute(f"UPDATE psu SET {', '.join(f'{k} = ?' for k in sets)} WHERE id = ?",
                                     (*sets.values(), ps["id"]))
                else:
                    first = not conn.execute("SELECT 1 FROM psu WHERE sku = ? AND fdef = 1", (sku,)).fetchone()
                    cols = ["sku", "trd", "fdef"] + list(sets)
                    conn.execute(f"INSERT INTO psu ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                                 (sku, s["id"], 1 if first else 0, *sets.values()))
                pricing.set_price(conn, "P", sku, s["id"], l["new"], l["cur"], st["dfrom"],
                                  note=f"price file {body.filename or ''}".strip())
                if body.list_prices and v.get("list") is not None:
                    pricing.set_price(conn, "S", sku, None, v["list"], currency.base_code(conn), st["dfrom"])
            for l in todo + [x for x in lines if x["action"] == "same" and x.get("_repl")]:
                if l.get("_repl"):
                    try:
                        if replacements.create(conn, l["sku"], replacements.ReplacementIn(
                                new=l["_repl"], typ="1", dfrom=st["dfrom"], rsn=f"price file {s['code']}"), uid):
                            linked += 1
                    except HTTPException as e:          # a loop: the price is written, the link is not
                        skipped.append(f"{l['sku']} -> {l['_repl']}: {e.detail}")
            if body.save_layout:
                conn.execute("INSERT INTO pfm (trd, map, hrow, cur, tolp, fnew, upd) VALUES (?, ?, ?, ?, ?, ?, ?) "
                             "ON CONFLICT(trd) DO UPDATE SET map = excluded.map, hrow = excluded.hrow, cur = excluded.cur, "
                             "tolp = excluded.tolp, fnew = excluded.fnew, upd = excluded.upd",
                             (s["id"], json.dumps(st["map"]), st["hrow"], st["cur"], st["tolp"], 1 if st["fnew"] else 0,
                              audit.now()))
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
    return {"supplier": s["code"], "written": len(todo), "created": created, "replacements": linked,
            "links_skipped": skipped,
            "same": c["same"], "errors": c["error"], "held_left": 0 if body.accept_held else c["held"],
            "dfrom": st["dfrom"]}


@router.post("/api/price-files/errors")
def error_file(body: FileIn, request: Request):
    """The lines in error — and the held ones not imported — as they were in their file, with a Reason column."""
    _need(request, body)
    conn = get_conn()
    try:
        s, lay, st, lines, header = check_file(conn, body)
    finally:
        conn.rollback()
        conn.close()
    head = [str(h) if h is not None else "" for h in header]
    width = len(head)
    cols = [{"label": h, "type": "txt"} for h in head] + [{"label": "Reason", "type": "txt", "width": 60}]
    out = []
    for l in lines:
        if l["action"] == "error" or (l["action"] == "held" and not body.accept_held):
            raw = list(l["raw"]) + [None] * (width - len(l["raw"]))
            out.append(raw[:width] + [("Held: " if l["action"] == "held" else "") + l["detail"]])
    data = xlsx.build_book([{"title": f"{s['code']} price file", "columns": cols, "rows": out}])
    return Response(content=data, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="price-file-{s["code"].lower()}-errors.xlsx"'})
