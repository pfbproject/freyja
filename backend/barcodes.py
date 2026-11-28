"""Freyja — barcodes: scanning and labels.

Scanners: any USB or Bluetooth barcode scanner works. It "types" the code and
presses Enter, like a keyboard, so nothing is installed. The screens have a
scan box (receipts, picking, counts, sales counter, part lookup) that sends
what was scanned to /api/scan, which says what it is:

  - a part: by its own part number (the labels Freyja prints), by one of its
    barcodes (the manufacturer's EAN / UPC / own code, table pbc), or by its
    second part number;
  - a bin: the labels Freyja prints for bins carry "BIN:" + the bin code.

Labels: Code 128 (reads on every scanner), drawn here as SVG — no add-on, no
font. Two formats: an A4 sheet of 3 x 8 stickers (70 x 37 mm, the most common
sheet) or one label per page for small label printers (57 x 32 mm). The page
opens in the browser and prints from there.
"""
import html
from typing import List, Optional

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

import audit
from core import get_conn

router = APIRouter()
BIN_PREFIX = "BIN:"

# ─── Code 128 (set B: every printable ASCII character) ───
# Bar/space widths of the 107 symbols, in modules (ISO/IEC 15417).
_C128 = [
    "212222", "222122", "222221", "121223", "121322", "131222", "122213", "122312", "132212", "221213",
    "221312", "231212", "112232", "122132", "122231", "113222", "123122", "123221", "223211", "221132",
    "221231", "213212", "223112", "312131", "311222", "321122", "321221", "312212", "322112", "322211",
    "212123", "212321", "232121", "111323", "131123", "131321", "112313", "132113", "132311", "211313",
    "231113", "231311", "112133", "112331", "132131", "113123", "113321", "133121", "313121", "211331",
    "231131", "213113", "213311", "213131", "311123", "311321", "331121", "312113", "312311", "332111",
    "314111", "221411", "431111", "111224", "111422", "121124", "121421", "141122", "141221", "112214",
    "112412", "122114", "122411", "142112", "142211", "241211", "221114", "413111", "241112", "134111",
    "111242", "121142", "121241", "114212", "124112", "124211", "411212", "421112", "421211", "212141",
    "214121", "412121", "111143", "111341", "131141", "114113", "114311", "411113", "411311", "113141",
    "114131", "311141", "411131", "211412", "211214", "211232", "2331112",
]
_START_B, _STOP = 104, 106


def code128_widths(text: str) -> List[int]:
    """The alternating bar/space widths of `text` in Code 128 set B (with its check digit)."""
    if not text or any(not (32 <= ord(ch) <= 126) for ch in text):
        raise ValueError("Code 128 labels take letters, digits and ordinary signs only")
    codes = [_START_B] + [ord(ch) - 32 for ch in text]
    check = (codes[0] + sum(i * c for i, c in enumerate(codes[1:], start=1))) % 103
    codes += [check, _STOP]
    return [int(w) for c in codes for w in _C128[c]]


def code128_svg(text: str, height: float = 40, module: float = 1.0) -> str:
    """An SVG of the barcode: black bars on white, with the quiet zones (10 modules)."""
    widths = code128_widths(text)
    quiet = 10 * module
    x, bars = quiet, []
    for i, w in enumerate(widths):
        if i % 2 == 0:
            bars.append(f'<rect x="{x:.2f}" y="0" width="{w * module:.2f}" height="{height}"/>')
        x += w * module
    total = x + quiet
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {total:.2f} {height}" '
            f'preserveAspectRatio="none" class="bc">{"".join(bars)}</svg>')


# ─── What was scanned? ───

def resolve(conn, code: str) -> dict:
    code = (code or "").strip()
    if not code:
        raise HTTPException(400, "Nothing was scanned")
    if code.upper().startswith(BIN_PREFIX):
        return {"kind": "bin", "bin": code[len(BIN_PREFIX):].strip(), "code": code}
    up = code.upper()
    r = conn.execute("SELECT sku, name FROM par WHERE sku = ?", (up,)).fetchone()
    via = "sku"
    if not r:
        r = conn.execute("SELECT p.sku, p.name FROM pbc b JOIN par p ON p.sku = b.sku WHERE b.code = ?",
                         (code,)).fetchone()
        via = "barcode"
    if not r:
        r = conn.execute("SELECT sku, name FROM par WHERE sku2 = ? OR UPPER(sku2) = ?", (code, up)).fetchone()
        via = "sku2"
    if not r:
        raise HTTPException(404, f"Unknown barcode: {code}. Add it to the part (Parts > Parts info > Barcodes).")
    return {"kind": "part", "sku": r["sku"], "name": r["name"], "via": via, "code": code}


@router.get("/api/scan")
def scan(code: str = Query(...)):
    conn = get_conn()
    try:
        return resolve(conn, code)
    finally:
        conn.close()


# ─── A part's barcodes ───

class BarcodeIn(BaseModel):
    code: str
    kind: Optional[str] = "EAN"


@router.get("/api/parts/{sku}/barcodes")
def list_barcodes(sku: str):
    conn = get_conn()
    try:
        return [dict(r) for r in conn.execute(
            "SELECT code, kind, dcre FROM pbc WHERE sku = ? ORDER BY dcre", (sku.upper(),))]
    finally:
        conn.close()


@router.post("/api/parts/{sku}/barcodes")
def add_barcode(sku: str, body: BarcodeIn):
    sku = sku.upper()
    code = (body.code or "").strip()
    if not code:
        raise HTTPException(400, "Scan or type the barcode")
    if code.upper().startswith(BIN_PREFIX):
        raise HTTPException(400, f"{BIN_PREFIX} is kept for bin labels")
    conn = get_conn()
    try:
        if not conn.execute("SELECT 1 FROM par WHERE sku = ?", (sku,)).fetchone():
            raise HTTPException(404, f"Part {sku} not found")
        other = conn.execute("SELECT sku FROM pbc WHERE code = ?", (code,)).fetchone()
        if other:
            raise HTTPException(409, f"{code} already belongs to part {other['sku']}")
        if conn.execute("SELECT 1 FROM par WHERE sku = ?", (code.upper(),)).fetchone() and code.upper() != sku:
            raise HTTPException(409, f"{code} is the part number of another part")
        trk = audit.track(conn, "pbc", key=["code"]).start()
        conn.execute("INSERT INTO pbc (code, sku, kind) VALUES (?, ?, ?)",
                     (code, sku, (body.kind or "EAN").upper()[:5]))
        trk.done()
        conn.commit()
    finally:
        conn.close()
    return list_barcodes(sku)


@router.delete("/api/parts/{sku}/barcodes/{code}")
def delete_barcode(sku: str, code: str):
    conn = get_conn()
    try:
        trk = audit.track(conn, "pbc", key=["code"]).start()
        n = conn.execute("DELETE FROM pbc WHERE sku = ? AND code = ?", (sku.upper(), code)).rowcount
        trk.done()
        conn.commit()
    finally:
        conn.close()
    if not n:
        raise HTTPException(404, "Barcode not found")
    return list_barcodes(sku)


# ─── Labels ───

LABEL_CSS = {
    # A4, 3 x 8 stickers of 70 x 37 mm (Avery L7160-like), no margins between them
    "a4": """@page { size: A4; margin: 0; }
      body { margin: 0; }
      .sheet { display: grid; grid-template-columns: repeat(3, 70mm); grid-auto-rows: 37mm;
               width: 210mm; padding: 0; }
      .lbl { width: 70mm; height: 37mm; padding: 3mm 5mm; }""",
    # one label per page, 57 x 32 mm (small thermal label printers)
    "roll": """@page { size: 57mm 32mm; margin: 0; }
      body { margin: 0; }
      .lbl { width: 57mm; height: 32mm; padding: 2mm 3mm; page-break-after: always; }""",
}


def _label(top: str, sub: str, payload: str, human: str) -> str:
    e = html.escape
    return (f'<div class="lbl"><div class="t">{e(top)}</div><div class="s">{e(sub)}</div>'
            f'{code128_svg(payload)}<div class="h">{e(human)}</div></div>')


def _page(labels: List[str], fmt: str, title: str) -> HTMLResponse:
    fmt = fmt if fmt in LABEL_CSS else "a4"
    body = "".join(labels) if fmt == "roll" else f'<div class="sheet">{"".join(labels)}</div>'
    return HTMLResponse(f"""<!DOCTYPE html><html><head><meta charset="utf-8"><title>{html.escape(title)}</title>
<style>
  * {{ box-sizing: border-box; }}
  body {{ font-family: Arial, Helvetica, sans-serif; color: #000; }}
  {LABEL_CSS[fmt]}
  .lbl {{ display: flex; flex-direction: column; overflow: hidden; }}
  .lbl .t {{ font-weight: bold; font-size: 12pt; line-height: 1.1; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }}
  .lbl .s {{ font-size: 8pt; line-height: 1.15; height: 2.3em; overflow: hidden; }}
  .lbl .bc {{ width: 100%; flex: 1; min-height: 8mm; margin-top: 1mm; }}
  .lbl .h {{ font-family: monospace; font-size: 8pt; text-align: center; }}
  @media screen {{ body {{ background: #ddd; padding: 10px; }} .sheet, .lbl {{ background: #fff; }}
                   .lbl {{ outline: 1px dashed #bbb; margin: 0 auto 6px; }} .sheet .lbl {{ margin: 0; }}
                   .bar {{ font: 14px Arial; margin: 0 0 10px; }} }}
  @media print {{ .bar {{ display: none; }} }}
</style></head><body>
<div class="bar">{len(labels)} label(s) — <button onclick="print()">Print</button></div>
{body}</body></html>""")


def _many(v: Optional[str]) -> List[str]:
    return [x.strip() for x in (v or "").replace(";", ",").split(",") if x.strip()]


@router.get("/print/labels/parts")
def part_labels(skus: str = Query(...), copies: int = 1, fmt: str = "a4"):
    copies = max(1, min(int(copies or 1), 500))
    conn = get_conn()
    try:
        labels = []
        for sku in _many(skus):
            r = conn.execute("SELECT p.sku, p.name, b.name AS brand FROM par p "
                             "LEFT JOIN cod b ON b.dom = 'par.brd' AND b.code = p.brd WHERE p.sku = ?",
                             (sku.upper(),)).fetchone()
            if not r:
                raise HTTPException(404, f"Part {sku} not found")
            try:
                one = _label(r["sku"], " · ".join(x for x in (r["name"], r["brand"]) if x), r["sku"], r["sku"])
            except ValueError as e:
                raise HTTPException(400, f"{sku}: {e}")
            labels += [one] * copies
    finally:
        conn.close()
    return _page(labels, fmt, "Part labels")


@router.get("/print/labels/bins")
def bin_labels(bins: str = Query(...), loc: Optional[int] = None, copies: int = 1, fmt: str = "a4"):
    copies = max(1, min(int(copies or 1), 50))
    where = ""
    if loc:
        conn = get_conn()
        try:
            r = conn.execute("SELECT l.name, l.code FROM loc l WHERE l.id = ?", (loc,)).fetchone()
            where = (r["name"] or r["code"]) if r else ""
        finally:
            conn.close()
    labels = []
    for b in _many(bins):
        try:
            labels += [_label(b, f"Bin{' · ' + where if where else ''}", BIN_PREFIX + b, BIN_PREFIX + b)] * copies
        except ValueError as e:
            raise HTTPException(400, f"{b}: {e}")
    return _page(labels, fmt, "Bin labels")


@router.get("/api/labels/bins")
def known_bins(loc: Optional[int] = None):
    """The bins in use (stock rows), for the bin-label screen."""
    conn = get_conn()
    try:
        sql = "SELECT DISTINCT bin FROM stk WHERE bin IS NOT NULL AND bin <> ''"
        args = []
        if loc:
            sql += " AND loc = ?"
            args.append(loc)
        return [r["bin"] for r in conn.execute(sql + " ORDER BY bin", args)]
    finally:
        conn.close()
