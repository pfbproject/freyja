"""Freyja — documents and attachments.

Files live next to the database (data/files), in the structure people know:

    third/<third party code>/        bank details, certificates, contracts…
    parts/<part number>/              safety sheets, drawings, photos…
    purchase/<PO number>/             the PO, its invoice to receive, what the supplier sent
    sales/<order number>/             quotation, order, delivery notes, invoices…
    archive/<year>/<document type>/   a copy of every document issued, never deleted
                                      nor overwritten (legal archiving)

Folders are named by code, never by name: a name changes, a code does not.
Every file is listed in att (what it belongs to, who added it, when), so the
software can show, protect and find it; the disk is only where the bytes are.
Access goes through the ERP permissions of the area: third parties TRD, parts
PAR, purchase PO, sales SAL — 1 to see, 2 to add, 3 to delete.
"""
import base64
import hashlib
import mimetypes
import re
import threading
from datetime import datetime
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel

import audit
import auth
from core import DB_PATH, get_conn

router = APIRouter()

FILES_DIR = DB_PATH.parent / "files"
AREAS = {"TRD": ("third", "TRD", "Third party"), "PAR": ("parts", "PAR", "Part"),
         "PUR": ("purchase", "PO", "Purchase order"), "SAL": ("sales", "SAL", "Sales document")}
MAX_BYTES = 25 * 1024 * 1024
ARCHIVE = "archive"


def _safe(part: str) -> str:
    """A code as a folder / file name on any system (no slashes, no dots only)."""
    s = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", str(part)).strip().rstrip(".")
    return s or "_"


def folder(area: str, key: str) -> Path:
    return FILES_DIR / AREAS[area][0] / _safe(key)


def ensure_folder(area: str, key: str) -> Path:
    p = folder(area, key)
    p.mkdir(parents=True, exist_ok=True)
    return p


def _unique(p: Path) -> Path:
    """name.pdf -> name (2).pdf … never overwrite a file already there."""
    if not p.exists():
        return p
    n = 2
    while True:
        q = p.with_name(f"{p.stem} ({n}){p.suffix}")
        if not q.exists():
            return q
        n += 1


def store(conn, area, key, filename, data: bytes, kind="UPL", dtyp=None, num=None, usr=None, note=None):
    """Write a file in its folder and list it. Returns the att id."""
    if len(data) > MAX_BYTES:
        raise HTTPException(400, f"{filename}: too big (25 MB at most)")
    target = _unique(ensure_folder(area, key) / _safe(filename))
    target.write_bytes(data)
    rel = target.relative_to(FILES_DIR).as_posix()
    return conn.execute(
        "INSERT INTO att (area, akey, path, name, size, mime, kind, dtyp, num, sha, usr, dcre, note) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (area, key, rel, target.name, len(data), mimetypes.guess_type(target.name)[0] or "application/octet-stream",
         kind, dtyp, num, hashlib.sha256(data).hexdigest(), usr, audit.now(), note)).lastrowid


def archive(conn, dtyp, num, filename, data: bytes, usr=None):
    """The legal copy: archive/<year>/<type>/, listed as ARC — never deletable."""
    year = datetime.now().strftime("%Y")
    target = _unique(FILES_DIR / ARCHIVE / year / _safe(dtyp) / _safe(filename))
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    rel = target.relative_to(FILES_DIR).as_posix()
    conn.execute("INSERT INTO att (area, akey, path, name, size, mime, kind, dtyp, num, sha, usr, dcre) "
                 "VALUES ('ARC', ?, ?, ?, ?, ?, 'ARC', ?, ?, ?, ?, ?)",
                 (num, rel, target.name, len(data), mimetypes.guess_type(target.name)[0] or "application/pdf",
                  dtyp, num, hashlib.sha256(data).hexdigest(), usr, audit.now()))


def bootstrap(conn):
    """Every third party has its folder (created with it from now on)."""
    try:
        for (code,) in conn.execute("SELECT code FROM trd"):
            ensure_folder("TRD", code)
    except OSError as e:
        print(f"[files] could not create the third party folders: {e}")


# ═════════════════════════════ API ═════════════════════════════

def _check(request, area, lvl, what):
    if area not in AREAS:
        raise HTTPException(404, f"Unknown area {area}")
    auth.require(request, AREAS[area][1], lvl, what)


def _exists(conn, area, key):
    sql = {"TRD": "SELECT 1 FROM trd WHERE code = ?", "PAR": "SELECT 1 FROM par WHERE sku = ?",
           "PUR": "SELECT 1 FROM orh WHERE num = ? AND type = 'PO'",
           "SAL": "SELECT 1 FROM orh WHERE num = ? AND type IN ('QO','SO')"}[area]
    if not conn.execute(sql, (key,)).fetchone():
        raise HTTPException(404, f"{AREAS[area][2]} {key} not found")


@router.get("/api/files/{att_id}/open")
def open_file(att_id: int, request: Request, download: int = 0):
    conn = get_conn()
    try:
        a = _att(conn, att_id)
    finally:
        conn.close()
    area = a["area"] if a["area"] != "ARC" else {"PO": "PUR", "EI": "PUR"}.get(a["dtyp"], "SAL")
    _check(request, area, 1, "Opening a document")
    p = FILES_DIR / a["path"]
    if not p.exists():
        raise HTTPException(410, f"{a['name']} is listed but its file is missing on the server")
    return FileResponse(p, media_type=a["mime"], filename=a["name"],
                        content_disposition_type="attachment" if download else "inline")


# ═════════════════════════════ Email draft (.eml) ═════════════════════════════
# The server cannot open anybody's mail program, so the document is handed over as
# a draft: an .eml file (recipient, subject, text, the PDF attached) that opens in
# Outlook, Apple Mail or Thunderbird ready to read and send. X-Unsent marks it as
# a draft, not a received message.

MAIL_DOC = {"PO": "PO", "QO": "QO", "SO": "SO", "DC": "DL", "CU": "CU", "CC": "CU"}
MAIL_TITLE = {"PO": "Purchase order", "QO": "Quotation", "SO": "Order confirmation", "DC": "Delivery note",
              "CU": "Invoice", "CC": "Credit note"}


DEFAULT_SUBJECT = "%document% %number% — %company%"
DEFAULT_BODY = "Hello %contact%,\n\nPlease find attached %document% %number%.\n\nKind regards,\n%company%\n"


def _fill(text, tags):
    """%tag% -> its value; an unknown tag is left as typed. Tidies 'Hello ,' when there is no contact."""
    out = re.sub(r"%(\w+)%", lambda m: str(tags.get(m.group(1).lower(), m.group(0))), text)
    return re.sub(r"[ \t]+([,.;])", r"\1", out)


def _party_name(conn, trd):
    r = conn.execute("SELECT name FROM trd WHERE id = ?", (trd,)).fetchone() if trd else None
    return r["name"] if r else ""


def _mail_own_lang(conn, dtyp, num, trd):
    """Our company that issued the document (else the first own company) and the language of the recipient."""
    own = None
    if dtyp in ("PO", "QO", "SO"):
        own = conn.execute("SELECT t.* FROM orh h JOIN trd t ON t.id = h.own WHERE h.num = ?", (num,)).fetchone()
    elif dtyp in ("CU", "CC"):
        own = conn.execute("SELECT t.* FROM inh h JOIN trd t ON t.id = h.own WHERE h.num = ?", (num,)).fetchone()
    if not own:
        own = conn.execute("SELECT * FROM trd WHERE instr(role, 'O') > 0 ORDER BY id LIMIT 1").fetchone()
    lang = None
    if trd:
        r = conn.execute("SELECT lang FROM trd WHERE id = ?", (trd,)).fetchone()
        lang = (r["lang"] or None) if r else None
    return own, lang


def _mail_amounts(conn, dtyp, num):
    """(amount, due date) of a document for the email tags; empty when it has none."""
    import billing, currency, printing, purchasing, sales
    try:
        if dtyp == "PO":
            d = purchasing._po_full(conn, conn.execute("SELECT id FROM orh WHERE num = ?", (num,)).fetchone()["id"])
            amt, due = d["total"], None
        elif dtyp in ("QO", "SO"):
            d = sales._full(conn, conn.execute("SELECT id FROM orh WHERE num = ?", (num,)).fetchone()["id"])
            amt, due = d["total_gross"], d.get("dval") if dtyp == "QO" else None
        elif dtyp in ("CU", "CC"):
            d = billing.full(conn, conn.execute("SELECT id FROM inh WHERE num = ?", (num,)).fetchone()["id"])
            amt, due = d["total_gross"], d.get("ddue")
        else:
            return "", ""
        sym = currency.symbol_of(conn, d.get("cur"))
        nice = "" if not due else f"{due[8:10]}/{due[5:7]}/{due[:4]}"
        return (printing.money(sym, amt) if amt is not None else ""), nice
    except Exception:
        return "", ""


def _mail_party(conn, dtyp, num):
    """The third party a stored document is for."""
    if dtyp in ("PO", "QO", "SO"):
        r = conn.execute("SELECT trd FROM orh WHERE num = ?", (num,)).fetchone()
    elif dtyp in ("CU", "CC"):
        r = conn.execute("SELECT trd FROM inh WHERE num = ?", (num,)).fetchone()
    else:
        r = conn.execute("SELECT trd FROM mvh WHERE num = ?", (num,)).fetchone()
    return r["trd"] if r and r["trd"] else None


def compose(conn, att_id: int, request: Request):
    """What a document's e-mail holds: recipients, subject, text and the PDF.
    Used for the .eml draft and for sending it straight away (mail.py)."""
    import printing
    import thirdparties
    a = _att(conn, att_id)
    if a["kind"] != "DOC" or a["dtyp"] not in MAIL_DOC:
        raise HTTPException(400, "Only the documents the software issued (order, delivery note, invoice…) can be emailed")
    _check(request, a["area"], 1, "Emailing a document")
    p = FILES_DIR / a["path"]
    if not p.exists():
        raise HTTPException(410, f"{a['name']} is listed but its file is missing on the server")
    trd = _mail_party(conn, a["dtyp"], a["num"])
    to = thirdparties.main_contact_for(conn, trd, MAIL_DOC[a["dtyp"]]) if trd else []
    own, lang = _mail_own_lang(conn, a["dtyp"], a["num"], trd)
    s = printing.doc_settings(conn, "DL" if a["dtyp"] == "DC" else a["dtyp"], own["id"] if own else None, lang)
    tags = {"contact": to[0]["name"] if to else "", "number": a["num"] or "",
            "document": MAIL_TITLE[a["dtyp"]], "company": own["name"] if own else "",
            "party": _party_name(conn, trd), "date": datetime.now().strftime("%d/%m/%Y")}
    tags["amount"], tags["due"] = _mail_amounts(conn, a["dtyp"], a["num"])
    return {"att": a, "to": to, "subject": _fill(s["msub"] or DEFAULT_SUBJECT, tags),
            "body": _fill(s["mbod"] or DEFAULT_BODY, tags), "file": p, "own": own, "trd": trd}


@router.get("/api/files/{att_id}/eml")
def email_draft(att_id: int, request: Request):
    from email.message import EmailMessage
    from email.utils import formataddr
    conn = get_conn()
    try:
        m = compose(conn, att_id, request)
        a = m["att"]
        msg = EmailMessage()
        msg["X-Unsent"] = "1"
        if m["to"]:
            msg["To"] = ", ".join(formataddr((t["name"], t["mail"])) for t in m["to"])
        msg["Subject"] = m["subject"]
        msg.set_content(m["body"])
        mt, _, st = (a["mime"] or "application/octet-stream").partition("/")
        msg.add_attachment(m["file"].read_bytes(), maintype=mt, subtype=st or "octet-stream", filename=a["name"])
        out = msg.as_bytes()
    finally:
        conn.close()
    return Response(out, media_type="message/rfc822",
                    headers={"Content-Disposition": f'attachment; filename="{_safe(a["num"] or "document")}.eml"'})


@router.get("/api/files/{area}/{key}")
def list_files(area: str, key: str, request: Request):
    area = area.upper()
    _check(request, area, 1, "Seeing the documents")
    conn = get_conn()
    try:
        rows = conn.execute("""SELECT a.id, a.name, a.size, a.mime, a.kind, a.dtyp, a.num, a.dcre, a.note,
                                      u.code AS usr_code
                               FROM att a LEFT JOIN usr u ON u.id = a.usr
                               WHERE a.area = ? AND a.akey = ? ORDER BY a.id DESC""", (area, key)).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


# ═════════════════════════════ Part picture (5.3) ═════════════════════════════
# No picture field: the picture of a part is an image filed in its Documents
# folder and named by its part number (P100.jpg, p100.PNG…). The most recent
# one wins. Thumbnail on Parts info; the webshop will read the same file.

IMAGE_EXT = (".jpg", ".jpeg", ".png", ".gif", ".webp")


def picture_of(conn, sku):
    """The att row of the part's picture, or None."""
    rows = conn.execute("""SELECT * FROM att WHERE area = 'PAR' AND akey = ? ORDER BY id DESC""", (sku,)).fetchall()
    for r in rows:
        stem, ext = Path(r["name"]).stem, Path(r["name"]).suffix.lower()
        stem = re.sub(r" \(\d+\)$", "", stem)           # P100 (2).jpg: a second upload of the same name
        if ext in IMAGE_EXT and stem.upper() == _safe(sku).upper() and (FILES_DIR / r["path"]).exists():
            return r
    return None


@router.get("/api/parts/{sku}/picture")
def part_picture(sku: str, request: Request):
    _check(request, "PAR", 1, "Seeing the part picture")
    conn = get_conn()
    try:
        r = conn.execute("SELECT sku FROM par WHERE sku = ?", (sku.upper(),)).fetchone() or \
            conn.execute("SELECT sku FROM par WHERE sku = ?", (sku,)).fetchone()
        a = picture_of(conn, r["sku"]) if r else None
    finally:
        conn.close()
    if not a:
        raise HTTPException(404, f"No picture for {sku}: file an image named {sku}.jpg (or .png) in its Documents")
    return FileResponse(FILES_DIR / a["path"], media_type=a["mime"], filename=a["name"],
                        content_disposition_type="inline", headers={"Cache-Control": "no-cache"})


class FileIn(BaseModel):
    filename: str
    content: str            # base64
    note: Optional[str] = None


@router.post("/api/files/{area}/{key}", status_code=201)
def upload(area: str, key: str, body: FileIn, request: Request):
    area = area.upper()
    _check(request, area, 2, "Adding a document")
    try:
        data = base64.b64decode(body.content.split(",", 1)[-1])
    except Exception:
        raise HTTPException(400, "The file could not be read")
    if not data:
        raise HTTPException(400, "The file is empty")
    conn = get_conn()
    try:
        _exists(conn, area, key)
        trk = audit.track(conn, "att", "area = ? AND akey = ?", (area, key)).start()
        store(conn, area, key, body.filename, data, usr=auth.me_id(request), note=(body.note or "").strip() or None)
        conn.commit()
        trk.done()
    finally:
        conn.close()
    return list_files(area, key, request)


def _att(conn, att_id):
    r = conn.execute("SELECT * FROM att WHERE id = ?", (att_id,)).fetchone()
    if not r:
        raise HTTPException(404, "Document not found")
    return r


@router.delete("/api/files/{att_id}")
def delete_file(att_id: int, request: Request):
    conn = get_conn()
    try:
        a = _att(conn, att_id)
        if a["area"] == "ARC":
            raise HTTPException(400, "An archived document is kept by law — it cannot be deleted")
        _check(request, a["area"], 3, "Deleting a document")
        trk = audit.track(conn, "att", "id = ?", (att_id,)).start()
        conn.execute("DELETE FROM att WHERE id = ?", (att_id,))
        conn.commit()
        trk.done()
        try:
            (FILES_DIR / a["path"]).unlink(missing_ok=True)
        except OSError:
            pass
        return {"deleted": att_id, "name": a["name"]}
    finally:
        conn.close()


# ═════════════════════════════ Documents the software issues ═════════════════════════════
# The official moments (PO sent, order confirmed, delivery posted, invoice and
# credit note made) store the PDF in the document's folder and in the archive.
# It runs after the answer is sent, so nobody waits for it.

def queue(request, kind, doc_id):
    """Mark a document as issued during this request: its PDF is stored once the
    request has succeeded (main.py), so a refused action stores nothing."""
    if request is None:
        return
    lst = getattr(request.state, "issue", None)
    if lst is None:
        lst = request.state.issue = []
    lst.append((kind, doc_id, auth.me_id(request)))


def issued(kind: str, doc_id: int, usr=None, background=True, arch=True):
    if background:
        threading.Thread(target=_issue, args=(kind, doc_id, usr, arch), daemon=True).start()
        return None
    return _issue(kind, doc_id, usr, arch)


def _issue(kind, doc_id, usr, arch=True):
    import pdf
    import printing
    try:
        conn = get_conn()
        try:
            if kind == "PO":
                r = conn.execute("SELECT num FROM orh WHERE id = ?", (doc_id,)).fetchone()
                targets, dtyp, num = [("PUR", r["num"])], "PO", r["num"]
                html = printing.print_po(doc_id).body.decode()
            elif kind in ("QO", "SO"):
                r = conn.execute("SELECT num, type FROM orh WHERE id = ?", (doc_id,)).fetchone()
                targets, dtyp, num = [("SAL", r["num"])], r["type"], r["num"]
                html = printing.print_sale(doc_id).body.decode()
            elif kind == "DL":
                r = conn.execute("SELECT num, type FROM mvh WHERE id = ?", (doc_id,)).fetchone()
                sos = [x[0] for x in conn.execute(
                    "SELECT DISTINCT h.num FROM mvl l JOIN orl o ON o.id = l.orl JOIN orh h ON h.id = o.orh "
                    "WHERE l.mvh = ?", (doc_id,))]
                targets, dtyp, num = [("SAL", s) for s in sos], r["type"], r["num"]
                html = printing.print_move(doc_id).body.decode()
            elif kind == "INV":
                r = conn.execute("SELECT num, type FROM inh WHERE id = ?", (doc_id,)).fetchone()
                sos = [x[0] for x in conn.execute(
                    "SELECT DISTINCT h.num FROM inl x JOIN orl o ON o.id = x.orl JOIN orh h ON h.id = o.orh "
                    "WHERE x.inh = ? AND h.num IS NOT NULL", (doc_id,))]
                if not sos:
                    sos = [x[0] for x in conn.execute("SELECT h.num FROM inh i JOIN orh h ON h.id = i.orh "
                                                      "WHERE i.id = ? AND h.num IS NOT NULL", (doc_id,))]
                targets, dtyp, num = [("SAL", s) for s in sos], r["type"], r["num"]
                html = printing.print_invoice(doc_id).body.decode()
            elif kind == "EI":
                r = conn.execute("SELECT num FROM inh WHERE id = ?", (doc_id,)).fetchone()
                pos = [x[0] for x in conn.execute(
                    "SELECT DISTINCT h.num FROM inl x JOIN mvl ml ON ml.id = x.mvl JOIN orl o ON o.id = ml.orl "
                    "JOIN orh h ON h.id = o.orh WHERE x.inh = ?", (doc_id,))]
                targets, dtyp, num = [("PUR", p) for p in pos], "EI", r["num"]
                html = printing.print_expected(doc_id).body.decode()
            else:
                return None
            data, ext = pdf.render(html)
            name = f"{num}.{ext}"
            for area, key in targets:
                store(conn, area, key, name, data, kind="DOC", dtyp=dtyp, num=num, usr=usr)
            if arch and kind != "EI":              # an invoice to receive is not an issued document
                archive(conn, dtyp, num, name, data, usr)
            conn.commit()
            return name
        finally:
            conn.close()
    except Exception as e:                         # a failed PDF must never break the business action
        print(f"[files] could not store the PDF of {kind} {doc_id}: {e}")
        return None


class PdfIn(BaseModel):
    kind: str          # PO, QO, SO, DL, INV, EI
    id: int


@router.post("/api/files/pdf")
def make_pdf(body: PdfIn, request: Request):
    """The PDF button: a new stored version of the document now."""
    kind = body.kind.upper()
    dom = {"PO": "PO", "EI": "INV", "QO": "SAL", "SO": "SAL", "DL": "DEL", "INV": "SAL"}.get(kind)
    if not dom:
        raise HTTPException(400, f"Unknown document {kind}")
    auth.require(request, dom, 1, "Storing a PDF")
    name = issued(kind, body.id, auth.me_id(request), background=False, arch=False)
    if not name:
        raise HTTPException(500, "The PDF could not be made — see the server log")
    return {"stored": name}
