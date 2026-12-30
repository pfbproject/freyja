"""Freyja — a list of parts pasted or uploaded into a document.

The customer's email with 40 part numbers, a supplier's Excel, a kit list:
pasted (from Excel, an email, a PDF) or uploaded (xlsx / csv), then

  1. check   nothing is written: each line is read and checked — the part
             found (its number, its number typed another way, its secondary
             number), replaced parts proposed as their successor, the unit's
             decimals, kits flagged, duplicates merged — with what is available
             in the warehouse for a sale
  2. add     the lines kept become lines of the quotation, sales order or
             purchase order with the same rules as one typed by hand (a kit is
             exploded, a price left empty is proposed). For a bill of
             materials the checked lines go into the editor, saved as usual.

Columns are recognised by their header (part / sku / ref, qty / quantity,
price, date / need, text); with no header line: part, quantity, price.
"""
import base64
import re
from typing import List, Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

import kits
import replacements
import stock_moves
import units
import xlsx
from core import get_conn, resolve_sku, Day

router = APIRouter()

MAX_LINES = 2000
TARGETS = ("QO", "SO", "PO", "BOM")

HEADERS = {
    "sku": ("sku", "part", "part number", "part no", "partno", "pn", "p/n", "ref", "reference", "référence",
            "article", "code", "item", "item number", "material", "numéro", "piece", "pièce"),
    "qty": ("qty", "quantity", "qte", "qté", "quantité", "quantite", "qt", "q", "nb", "number", "pcs"),
    "price": ("price", "unit price", "prix", "prix unitaire", "pu", "net price"),
    "dneed": ("date", "need", "need date", "needed", "delivery date", "date besoin", "required"),
    "txt": ("text", "description", "designation", "désignation", "name", "libellé", "comment", "note"),
}


def _norm(h):
    return re.sub(r"\s+", " ", str(h or "").strip().lower().replace("_", " ").replace(".", ""))


def _num(v):
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip().replace(" ", "").replace(" ", "")
    if not s:
        return None
    # 1.234,5 / 1,234.5 / 2,5
    if "," in s and "." in s:
        s = s.replace(".", "").replace(",", ".") if s.rfind(",") > s.rfind(".") else s.replace(",", "")
    elif "," in s:
        s = s.replace(",", ".")
    s = re.sub(r"[^0-9.\-]", "", s)
    try:
        return float(s)
    except ValueError:
        return "bad"


_DATE_RES = (
    (re.compile(r"^(\d{4})-(\d{1,2})-(\d{1,2})"), "ymd"),
    (re.compile(r"^(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{4})$"), "dmy"),
    (re.compile(r"^(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{2})$"), "dmy2"),
)


def _date(v):
    """A need date in any usual form (15/10/2026, 15-10-26, 2026-10-15, an Excel
    date) -> ISO, or None. Day first: 03/04/2026 is the 3rd of April."""
    import datetime as _dt
    if v is None or v == "":
        return None
    if isinstance(v, (_dt.date, _dt.datetime)):
        return v.strftime("%Y-%m-%d")
    t = str(v).strip()
    for rx, kind in _DATE_RES:
        m = rx.match(t)
        if not m:
            continue
        a, b, c = (int(x) for x in m.groups())
        y, mo, d = (a, b, c) if kind == "ymd" else (c if kind == "dmy" else 2000 + c, b, a)
        try:
            return _dt.date(y, mo, d).isoformat()
        except ValueError:
            return None
    return None


def _rows_from_text(text):
    rows = []
    lines = [l for l in (text or "").replace("\r", "").split("\n") if l.strip()]
    sample = "\n".join(lines[:20])
    delim = max(("\t", ";", "|"), key=lambda d: sample.count(d))
    if not sample.count(delim):
        delim = None
    for l in lines:
        if delim:
            cells = [c.strip() for c in l.split(delim)]
        else:
            # "1R1808 4" / "1R-1808, 4" / "4 x 1R1808": split on commas, then spaces
            cells = [c.strip() for c in re.split(r",\s+|\s{2,}|\s+(?=\d+(?:[.,]\d+)?\s*$)", l.strip()) if c.strip()]
            m = re.match(r"^\s*(\d+(?:[.,]\d+)?)\s*[x×]\s*(\S+)\s*$", l, re.I)
            if m:
                cells = [m.group(2), m.group(1)]
        rows.append(cells)
    return rows


def _columns(rows):
    """{field: index} from a header line, or the default part / qty / price order."""
    if rows:
        found = {}
        for i, h in enumerate(rows[0]):
            n = _norm(h)
            for f, names in HEADERS.items():
                if n in names and f not in found:
                    found[f] = i
                    break
        if "sku" in found:
            return found, rows[1:]
    return {"sku": 0, "qty": 1, "extra": 2}, rows


def _find(conn, raw):
    """The part for a typed number: exact, another case, without spaces / dashes /
    dots, then its secondary (customer / supplier) number."""
    sku = resolve_sku(conn, raw)
    if sku:
        return sku, None
    flat = re.sub(r"[\s\-./]", "", raw).upper()
    if flat:
        r = conn.execute("SELECT sku FROM par WHERE REPLACE(REPLACE(REPLACE(UPPER(sku), '-', ''), ' ', ''), '.', '') = ? "
                         "ORDER BY sku LIMIT 1", (flat,)).fetchone()
        if r:
            return r["sku"], f"read as {r['sku']}"
    r = conn.execute("SELECT sku FROM par WHERE sku2 = ? COLLATE NOCASE ORDER BY sku LIMIT 1", (raw.strip(),)).fetchone()
    if r:
        return r["sku"], f"secondary number of {r['sku']}"
    return None, None


def check(conn, rows, target, loc_id=None, merge=True):
    if target not in TARGETS:
        raise HTTPException(400, "The list goes into a QO, SO, PO or BOM")
    cols, data = _columns(rows)
    get = lambda r, f: (r[cols[f]] if f in cols and cols[f] < len(r) else None)
    out = []
    for n, r in enumerate(data, start=1):
        if not any(str(c or "").strip() for c in r):
            continue
        if len(out) >= MAX_LINES:
            raise HTTPException(400, f"At most {MAX_LINES} lines at a time — split the list")
        raw = str(get(r, "sku") or "").strip()
        line = {"n": n, "input": raw, "sku": None, "name": None, "uni": None, "qty": None, "price": None,
                "dneed": None, "status": "ok", "msg": [], "kit": False, "replaced_from": None}
        q = _num(get(r, "qty"))
        # Price and need date: by their header, or (no header) whatever the
        # cells after the quantity look like — a date is a need date, a number a price.
        pr, dr = get(r, "price"), get(r, "dneed")
        if "extra" in cols:
            pr = dr = None
            for c in r[cols["extra"]:]:
                if c in (None, ""):
                    continue
                if dr is None and _date(c):
                    dr = c
                elif pr is None:
                    pr = c
        if pr not in (None, "") and dr in (None, "") and _date(pr):
            pr, dr = None, pr                       # a date typed in the price column
            line["msg"].append("the date is taken as the need date")
        line["price_raw"] = "" if pr is None else str(pr)
        line["dneed_raw"] = "" if dr is None else str(dr)
        p = _num(pr)
        line["dneed"] = _date(dr)
        if dr not in (None, "") and not line["dneed"]:
            line["msg"].append(f"date '{dr}' not understood — ignored")
        if not raw:
            line.update(status="error", msg=["no part number"])
            out.append(line)
            continue
        sku, note = _find(conn, raw)
        if not sku:
            line.update(status="error", msg=["unknown part number"])
            out.append(line)
            continue
        if note:
            line["msg"].append(note)
        chain = replacements.forward(conn, sku)
        if chain:
            line["replaced_from"] = sku
            sku = chain[-1][0]
            line["status"] = "replaced"
            line["msg"].append(f"{line['replaced_from']} is replaced by {sku}")
        part = conn.execute("SELECT sku, name, uni, ptyp, kmake FROM par WHERE sku = ?", (sku,)).fetchone()
        line.update(sku=sku, name=part["name"], uni=part["uni"])
        if q == "bad" or (q is not None and q <= 0):
            line["status"] = "error"
            line["msg"].append(f"quantity '{get(r, 'qty')}' is not a number above zero")
            out.append(line)
            continue
        line["qty"] = q if q is not None else 1.0
        if q is None:
            line["msg"].append("no quantity: 1")
        try:
            units.check_qty(conn, sku, line["qty"])
        except HTTPException as e:
            up = units.round_up(conn, sku, line["qty"])
            line["msg"].append(f"{e.detail} — rounded up to {up:g}")
            line["qty"] = up
        if p == "bad":
            line["msg"].append(f"price '{pr}' ignored")
        elif p is not None:
            line["price"] = p
        if kits.is_kit(part):
            if target == "BOM":
                line["status"] = "error"
                line["msg"].append("a kit cannot be a component")
            elif kits.is_sales_kit(part):
                line["kit"] = True
                line["msg"].append("kit: added with its components" if target != "PO" else "kit: bought as its components")
        out.append(line)
    if merge:
        merged, seen = [], {}
        for l in out:
            key = (l["sku"], l["price"], l["dneed"]) if l["sku"] and l["status"] != "error" else None
            if key and key in seen:
                m = seen[key]
                m["qty"] = round(m["qty"] + l["qty"], units.QDEC)
                m["msg"].append(f"merged with line {l['n']}")
                continue
            if key:
                seen[key] = l
            merged.append(l)
        out = merged
    if target in ("QO", "SO") and loc_id:
        for l in out:
            if l["sku"] and not l["kit"] and not stock_moves.is_service(conn, l["sku"]):
                r = conn.execute(
                    "SELECT COALESCE((SELECT SUM(qty) FROM stk WHERE sku = ? AND loc = ? AND sts = 'OK'), 0) - "
                    "COALESCE((SELECT qres FROM v_qres WHERE sku = ? AND loc = ?), 0)",
                    (l["sku"], loc_id, l["sku"], loc_id)).fetchone()
                l["available"] = round(r[0], 3)
                l["short"] = l["available"] < l["qty"] - 1e-9
    for l in out:
        l["msg"] = "; ".join(l["msg"])
    counts = {k: sum(1 for l in out if l["status"] == k) for k in ("ok", "replaced", "error")}
    counts["short"] = sum(1 for l in out if l.get("short"))
    return {"lines": out, "counts": counts, "columns": [c for c in sorted(cols, key=cols.get) if c != "extra"]}


class ListIn(BaseModel):
    target: str                       # QO / SO / PO / BOM
    text: Optional[str] = None        # pasted
    filename: Optional[str] = None    # or uploaded: xlsx / csv, base64
    content: Optional[str] = None
    loc_id: Optional[int] = None      # sales: availability in that warehouse
    merge: bool = True


@router.post("/api/lists/check")
def check_list(body: ListIn):
    if body.content:
        try:
            data = base64.b64decode(body.content)
            rows = xlsx.read(data, body.filename or "")
        except ValueError as e:
            raise HTTPException(400, str(e))
        except Exception:
            raise HTTPException(400, "The file could not be read — xlsx or csv")
        rows = [["" if c is None else c for c in r] for r in rows]
    else:
        rows = _rows_from_text(body.text)
    if not rows:
        raise HTTPException(400, "The list is empty")
    conn = get_conn()
    try:
        return check(conn, rows, (body.target or "").upper(), body.loc_id, body.merge)
    finally:
        conn.close()


class BulkLine(BaseModel):
    sku: str
    qty: float
    price: Optional[float] = None
    dneed: Optional[Day] = None


class BulkIn(BaseModel):
    lines: List[BulkLine]
    loc_id: Optional[int] = None
    prj: Optional[str] = None         # every line on this project


def _bulk(lines, add_one):
    """Add the checked lines one by one with the screen's own rules; a line
    refused is reported, the others stay."""
    if not lines:
        raise HTTPException(400, "No line to add")
    errors, last = [], None
    for n, l in enumerate(lines, start=1):
        try:
            last = add_one(l)
        except HTTPException as e:
            errors.append({"n": n, "sku": l.sku, "detail": e.detail})
    return last, errors


@router.post("/api/sales/{doc_id}/lines/bulk")
def bulk_sales(doc_id: int, body: BulkIn, request: Request):
    import sales
    last, errors = _bulk(body.lines, lambda l: sales.add_line(doc_id, sales.SaleLineIn(
        sku=l.sku, qty=l.qty, price=l.price, dneed=l.dneed, loc_id=body.loc_id, prj=body.prj or None), request))
    doc = sales.get_sale(doc_id)
    return {"doc": doc, "added": len(body.lines) - len(errors), "errors": errors}


@router.post("/api/purchase-orders/{po_id}/lines/bulk")
def bulk_po(po_id: int, body: BulkIn):
    import purchasing
    loc = body.loc_id
    if not loc:
        raise HTTPException(400, "Pick the delivery location")
    last, errors = _bulk(body.lines, lambda l: purchasing.add_po_line(po_id, purchasing.POLineIn(
        sku=l.sku, qty=l.qty, price=l.price, dneed=l.dneed, loc_id=loc, prj=body.prj or None)))
    return {"doc": purchasing.get_po(po_id),
            "added": len(body.lines) - len(errors), "errors": errors}
