"""Freyja — a small .xlsx writer (no extra package needed).

An .xlsx file is a zip of a few XML files. This writes one sheet: a bold
header row (frozen, with filters), numbers as numbers, dates as real Excel
dates, money with 2 decimals, and an optional bold totals row. Enough to open
straight in Excel and keep working on the data.
"""
import io
import zipfile
from datetime import date, datetime
from xml.sax.saxutils import escape

# style index in styles.xml (cellXfs order below)
S_TEXT, S_HEAD, S_QTY, S_AMT, S_INT, S_DATE, S_DTM, S_TOT_AMT, S_TOT_QTY, S_TOT_TXT = range(10)
STYLE_OF = {"txt": S_TEXT, "qty": S_QTY, "amt": S_AMT, "num": S_QTY, "int": S_INT, "dat": S_DATE, "dtm": S_DTM}
EPOCH = date(1899, 12, 30)


def _col(n):
    s = ""
    n += 1
    while n:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s


def _xml_text(v):
    # characters Excel refuses in XML
    s = "".join(ch for ch in str(v) if ch in "\t\n\r" or ord(ch) >= 32)
    return escape(s)


def _cell(ref, v, typ, style=None):
    if v is None or v == "":
        return f'<c r="{ref}" s="{style if style is not None else STYLE_OF.get(typ, S_TEXT)}"/>'
    st = style if style is not None else STYLE_OF.get(typ, S_TEXT)
    if typ in ("dat", "dtm") and isinstance(v, str):
        try:
            if typ == "dtm" and len(v) >= 16:
                d = datetime.fromisoformat(v.replace("T", " ")[:19])
                serial = (d - datetime(1899, 12, 30)).total_seconds() / 86400
            else:
                serial = (date.fromisoformat(v[:10]) - EPOCH).days
            return f'<c r="{ref}" s="{st}"><v>{serial}</v></c>'
        except ValueError:
            pass
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return f'<c r="{ref}" s="{st}"><v>{v}</v></c>'
    return f'<c r="{ref}" s="{S_TEXT if st in (S_QTY, S_AMT, S_INT, S_DATE, S_DTM) else st}" t="inlineStr">' \
           f'<is><t xml:space="preserve">{_xml_text(v)}</t></is></c>'


STYLES = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">
<numFmts count="3">
  <numFmt numFmtId="164" formatCode="#,##0.00"/>
  <numFmt numFmtId="165" formatCode="yyyy-mm-dd"/>
  <numFmt numFmtId="166" formatCode="yyyy-mm-dd hh:mm"/>
</numFmts>
<fonts count="2"><font><sz val="11"/><name val="Calibri"/></font><font><b/><sz val="11"/><name val="Calibri"/></font></fonts>
<fills count="3"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill>
  <fill><patternFill patternType="solid"><fgColor rgb="FFDDE8F0"/><bgColor indexed="64"/></patternFill></fill></fills>
<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>
<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>
<cellXfs count="10">
  <xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>
  <xf numFmtId="0" fontId="1" fillId="2" borderId="0" xfId="0" applyFont="1" applyFill="1"/>
  <xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>
  <xf numFmtId="164" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>
  <xf numFmtId="1" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>
  <xf numFmtId="165" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>
  <xf numFmtId="166" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>
  <xf numFmtId="164" fontId="1" fillId="2" borderId="0" xfId="0" applyNumberFormat="1" applyFont="1" applyFill="1"/>
  <xf numFmtId="0" fontId="1" fillId="2" borderId="0" xfId="0" applyFont="1" applyFill="1"/>
  <xf numFmtId="0" fontId="1" fillId="2" borderId="0" xfId="0" applyFont="1" applyFill="1"/>
</cellXfs>
<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>
</styleSheet>"""


def _sheet(columns, rows, totals=None, filters=True):
    n = len(columns)
    last = _col(max(n - 1, 0))
    out = ['<row r="1">' + "".join(_cell(f"{_col(i)}1", c["label"], "txt", S_HEAD)
                                   for i, c in enumerate(columns)) + "</row>"]
    for r_i, row in enumerate(rows, start=2):
        out.append(f'<row r="{r_i}">' + "".join(_cell(f"{_col(i)}{r_i}", v, columns[i]["type"])
                                                for i, v in enumerate(row)) + "</row>")
    if totals:
        r_i = len(rows) + 2
        cells = []
        for i, v in enumerate(totals):
            if i == 0 and v is None:
                cells.append(_cell(f"{_col(i)}{r_i}", "Total", "txt", S_TOT_TXT))
            elif v is None:
                cells.append(_cell(f"{_col(i)}{r_i}", None, "txt", S_TOT_TXT))
            else:
                cells.append(_cell(f"{_col(i)}{r_i}", v, columns[i]["type"],
                                   S_TOT_AMT if columns[i]["type"] == "amt" else S_TOT_QTY))
        out.append(f'<row r="{r_i}">' + "".join(cells) + "</row>")
    widths = []
    for i, c in enumerate(columns):
        w = c.get("width") or len(str(c["label"]))
        if not c.get("width"):
            for row in rows[:200]:
                v = row[i]
                w = max(w, 11 if c["type"] in ("dat",) else 16 if c["type"] == "dtm" else len(str(v)) if v is not None else 0)
        widths.append(min(max(w + 2, 8), 90))
    cols_xml = "<cols>" + "".join(f'<col min="{i + 1}" max="{i + 1}" width="{w}" customWidth="1"/>'
                                  for i, w in enumerate(widths)) + "</cols>"
    xml = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
           '<sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" '
           'state="frozen"/></sheetView></sheetViews>'
           + cols_xml + "<sheetData>" + "".join(out) + "</sheetData>"
           + (f'<autoFilter ref="A1:{last}{len(rows) + 1}"/>' if n and filters else "")
           + "</worksheet>")
    ref = f"$A$1:${last}${len(rows) + 1}" if n and filters else None
    return xml, ref


def _name(title):
    return _xml_text("".join(ch for ch in (title or "Sheet") if ch not in '[]:*?/\\')[:31] or "Sheet")


def build(title, columns, rows, totals=None):
    """columns: [{label, type}], rows: [[...]], totals: [...] or None. Returns the file bytes."""
    return build_book([{"title": title, "columns": columns, "rows": rows, "totals": totals}])


def build_book(sheets):
    """Several sheets: [{title, columns, rows, totals?, filters?}]."""
    names, xmls, defined = [], [], []
    for i, sh in enumerate(sheets):
        xml, ref = _sheet(sh["columns"], sh["rows"], sh.get("totals"), sh.get("filters", True))
        nm = _name(sh.get("title"))
        names.append(nm)
        xmls.append(xml)
        if ref:
            defined.append(f'<definedName name="_xlnm._FilterDatabase" localSheetId="{i}" hidden="1">'
                           f"'{nm}'!{ref}</definedName>")
    workbook = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
                'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets>'
                + "".join(f'<sheet name="{nm}" sheetId="{i + 1}" r:id="rId{i + 1}"/>' for i, nm in enumerate(names))
                + "</sheets>" + (f"<definedNames>{''.join(defined)}</definedNames>" if defined else "")
                + "</workbook>")
    k = len(sheets)
    files = {
        "[Content_Types].xml": '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/workbook.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
            + "".join(f'<Override PartName="/xl/worksheets/sheet{i + 1}.xml" '
                      'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
                      for i in range(k))
            + '<Override PartName="/xl/styles.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
            '</Types>',
        "_rels/.rels": '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
            'Target="xl/workbook.xml"/></Relationships>',
        "xl/_rels/workbook.xml.rels": '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            + "".join(f'<Relationship Id="rId{i + 1}" '
                      'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
                      f'Target="worksheets/sheet{i + 1}.xml"/>' for i in range(k))
            + f'<Relationship Id="rId{k + 1}" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" '
            'Target="styles.xml"/></Relationships>',
        "xl/workbook.xml": workbook,
        "xl/styles.xml": STYLES,
    }
    for i, x in enumerate(xmls):
        files[f"xl/worksheets/sheet{i + 1}.xml"] = x
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, v in files.items():
            z.writestr(name, v)
    return buf.getvalue()


# ═════════════════════════════ Reading ═════════════════════════════
# The first sheet of an .xlsx (as Excel, LibreOffice or Google Sheets save it)
# or a CSV file, as a list of rows of plain Python values: text, numbers, and
# dates as 'YYYY-MM-DD' when the cell is formatted as a date.

import re as _re
import xml.etree.ElementTree as _ET

_NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_RNS = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
_DATE_FMT_IDS = set(range(14, 23)) | {45, 46, 47}


def _col_index(ref):
    letters = "".join(ch for ch in ref if ch.isalpha())
    n = 0
    for ch in letters:
        n = n * 26 + (ord(ch.upper()) - 64)
    return n - 1


def read(data: bytes, filename: str = ""):
    """Rows of the first sheet (xlsx) or of the file (csv / txt)."""
    if data[:2] == b"PK":
        return _read_xlsx(data)
    if (filename or "").lower().endswith((".xls",)) and data[:4] == b"\xd0\xcf\x11\xe0":
        raise ValueError("This is an old .xls file — save it as .xlsx (Excel: File > Save as > Excel workbook) or CSV")
    return _read_csv(data)


def _read_csv(data: bytes):
    import csv
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            text = data.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    sample = text[:4096]
    delim = max((";", ",", "\t", "|"), key=lambda d: sample.count(d))
    rows = []
    for r in csv.reader(io.StringIO(text), delimiter=delim):
        rows.append([c if c.strip() != "" else None for c in r])
    return rows


def _read_xlsx(data: bytes):
    z = zipfile.ZipFile(io.BytesIO(data))
    names = set(z.namelist())
    shared = []
    if "xl/sharedStrings.xml" in names:
        root = _ET.fromstring(z.read("xl/sharedStrings.xml"))
        for si in root.iter(_NS + "si"):
            shared.append("".join(t.text or "" for t in si.iter(_NS + "t")))
    # which styles are dates
    date_styles = set()
    if "xl/styles.xml" in names:
        st = _ET.fromstring(z.read("xl/styles.xml"))
        custom = {}
        nf = st.find(_NS + "numFmts")
        if nf is not None:
            for f in nf:
                code = (f.get("formatCode") or "").lower()
                code = _re.sub(r'"[^"]*"|\[[^\]]*\]', "", code)
                custom[int(f.get("numFmtId"))] = any(ch in code for ch in "dy") and "h" not in code.replace("hh", "")
        xfs = st.find(_NS + "cellXfs")
        if xfs is not None:
            for i, xf in enumerate(xfs):
                fid = int(xf.get("numFmtId") or 0)
                if fid in _DATE_FMT_IDS or custom.get(fid):
                    date_styles.add(i)
    # the first sheet, as the workbook orders them
    sheet_path = "xl/worksheets/sheet1.xml"
    try:
        wb = _ET.fromstring(z.read("xl/workbook.xml"))
        first = wb.find(_NS + "sheets")[0]
        rid = first.get(_RNS + "id")
        rels = _ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))
        for rel in rels:
            if rel.get("Id") == rid:
                t = rel.get("Target").lstrip("/")
                sheet_path = t if t.startswith("xl/") else "xl/" + t
    except Exception:
        pass
    root = _ET.fromstring(z.read(sheet_path))
    rows = {}
    for row in root.iter(_NS + "row"):
        r_i = int(row.get("r")) - 1 if row.get("r") else len(rows)
        vals = {}
        for c in row.findall(_NS + "c"):
            ref = c.get("r")
            ci = _col_index(ref) if ref else len(vals)
            t = c.get("t")
            v = c.find(_NS + "v")
            if t == "inlineStr":
                val = "".join(x.text or "" for x in c.iter(_NS + "t"))
            elif v is None or v.text is None:
                val = None
            elif t == "s":
                val = shared[int(v.text)]
            elif t == "b":
                val = v.text == "1"
            elif t in ("str", "e"):
                val = v.text
            else:
                num = float(v.text)
                if int(c.get("s") or 0) in date_styles:
                    d = date(1899, 12, 30).toordinal() + int(num)
                    val = date.fromordinal(d).isoformat()
                else:
                    val = int(num) if num.is_integer() and abs(num) < 1e15 else num
            if isinstance(val, str) and val.strip() == "":
                val = None
            vals[ci] = val
        if vals:
            width = max(vals) + 1
            rows[r_i] = [vals.get(i) for i in range(width)]
    if not rows:
        return []
    return [rows.get(i, []) for i in range(max(rows) + 1)]
