"""Freyja — printable documents.

One template for every document the software prints: purchase order,
quotation, sales order, delivery note, customer return. Each opens as a page
in the browser; Print > Save as PDF gives the file. Printing is always
possible and never required.

A draft purchase order prints as a CHECK COPY: a watermark across the page,
no order number in the title and a footer saying it is not valid for
ordering — so it can be checked without sending it and undoing it.
"""
import base64
from datetime import date
from html import escape

from typing import List, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from fastapi.responses import HTMLResponse

import audit
import currency
import kits
import purchasing
import sales

router = APIRouter()
_get_conn = None


def init(get_conn):
    global _get_conn
    _get_conn = get_conn


def e(v):
    return escape("" if v is None else str(v))


def money(sym, v, dec=2):
    if v is None:
        return ""
    return f"{'-' if v < 0 else ''}{sym}{abs(v):,.{dec}f}"


STYLE = """
 body { font-family: Arial, sans-serif; color:#1c2b3a; margin: 32px; font-size: 13px; position: relative; }
 h1 { color:#c1560e; margin: 0 0 4px; font-size: 24px; }
 .top { display:flex; justify-content:space-between; gap: 24px; margin-bottom: 22px; }
 .box { border:1px solid #bbb; padding: 10px 12px; min-width: 240px; line-height: 1.5; }
 table { width:100%; border-collapse: collapse; }
 th, td { border:1px solid #999; padding:6px 8px; text-align:left; vertical-align: top; }
 th { background:#dde8f0; } .n { text-align:right; white-space:nowrap; }
 .tot td { font-weight:bold; } .sub td { color:#445; }
 .txt td { font-style: italic; background: #fafafa; }
 .totals { margin-top: 14px; margin-left: auto; width: 45%; }
 .notes { margin-top: 18px; white-space: pre-wrap; }
 .sign { margin-top: 40px; display: flex; gap: 40px; }
 .sign div { flex: 1; border-top: 1px solid #555; padding-top: 6px; height: 60px; }
 .foot { margin-top: 28px; font-size: 11px; color: #667; }
 .bar { margin-bottom: 16px; } @media print { .bar { display:none; } body { margin: 12mm; } }
 .wm { position: fixed; top: 38%; left: 0; right: 0; text-align: center; transform: rotate(-24deg);
       font-size: 76px; font-weight: bold; color: rgba(190, 20, 20, 0.16); pointer-events: none; z-index: 9; }
 .pic { position: relative; margin: 2px auto; break-inside: avoid; }
 .pic img { position: absolute; inset: 0; width: 100%; } .pic img:first-child { position: static; display: block; }
 .check { color:#b00; font-weight:bold; font-size:16px; margin-bottom:12px; border: 2px solid #b00; padding: 6px 10px; }
"""


def page(title, body, watermark=None, check=None, footer=None):
    wm = f'<div class="wm">{e(watermark)}</div>' if watermark else ""
    ck = f'<div class="check">{e(check)}</div>' if check else ""
    ft = f'<div class="foot">{footer}</div>' if footer else ""
    return HTMLResponse(f"""<!DOCTYPE html><html><head><meta charset="utf-8"><title>{e(title)}</title>
<style>{STYLE}</style></head><body>
<div class="bar"><button onclick="window.print()">Print / Save as PDF</button></div>
{wm}{ck}{body}{ft}</body></html>""")


# ═════════════════════════════ Documents program ═════════════════════════════
# Each printout is framed the same way: the logo and the legal identity of our
# company, the title (standard, or the one set in Parameters > Documents, in the
# recipient's language), a text above the lines, the terms after them and a
# footer with the legal mentions. Standard titles exist in English and French.

DOC_TYPES = [("PO", "Purchase order"), ("EI", "Invoice to receive"), ("QO", "Quotation"), ("PL", "Price list"),
             ("SO", "Sales order"), ("DL", "Delivery note"), ("IV", "Intervention report"), ("RC", "Customer return"),
             ("PK", "Picking list"), ("MI", "Material issue"), ("CU", "Invoice"), ("CC", "Credit note")]
STD_TITLES = {
    "FR": {"PL": "Liste de prix", "PO": "Bon de commande", "EI": "Facture à recevoir", "QO": "Devis", "SO": "Confirmation de commande",
           "DL": "Bon de livraison", "IV": "Rapport d'intervention", "RC": "Retour client", "PK": "Liste de préparation", "MI": "Bon de sortie matière", "CU": "Facture",
           "CC": "Avoir"},
    "NL": {"PO": "Bestelbon", "QO": "Offerte", "SO": "Orderbevestiging", "DL": "Leveringsbon", "IV": "Interventierapport", "CU": "Factuur",
           "CC": "Creditnota"},
}


def _trd_row(conn, code_or_id):
    if code_or_id is None:
        return None
    return conn.execute("SELECT * FROM trd WHERE code = ? OR id = ?",
                        (str(code_or_id), code_or_id if isinstance(code_or_id, int) else -1)).fetchone()


def address_of(conn, trd_id, types=("HO",)):
    """The address of a third party: its default location of the first type
    that has one, else any location of those types with an address."""
    for t in types:
        r = conn.execute("""SELECT * FROM loc WHERE trd = ? AND type = ? AND COALESCE(adr1, city, zip) IS NOT NULL
                            ORDER BY COALESCE(fdef, 0) DESC, code LIMIT 1""", (trd_id, t)).fetchone()
        if r:
            return r
    return None


def addr_lines(conn, loc):
    if not loc:
        return []
    ctry = None
    if loc["ctry"]:
        c = conn.execute("SELECT name FROM cod WHERE dom = 'ctry' AND code = ?", (loc["ctry"],)).fetchone()
        ctry = c[0] if c else loc["ctry"]
    city = " ".join(x for x in (loc["zip"], loc["city"]) if x)
    return [x for x in (loc["adr1"], loc["adr2"], city, ctry) if x]


def doc_settings(conn, dtyp, own_id, lang):
    """Title / head / foot / term: the most specific row wins, field by field
    (company + language, company, language, all)."""
    out = {"titl": None, "head": None, "foot": None, "term": None, "msub": None, "mbod": None}
    rows = conn.execute("""SELECT * FROM dcs WHERE dtyp = ? AND (own IS NULL OR own = ?) AND (lang IS NULL OR lang = ?)
                           ORDER BY (own IS NOT NULL) + (lang IS NOT NULL) * 2 DESC""",
                        (dtyp, own_id or -1, lang or "")).fetchall()
    for k in out:
        out[k] = next((r[k] for r in rows if r[k]), None)
    return out


class Frame:
    """Everything around the lines of one printed document."""

    def __init__(self, conn, dtyp, own, party, std_title, num=None, party_types=("BT", "HO")):
        self.own = _trd_row(conn, own)
        self.party = _trd_row(conn, party)
        self.lang = (self.party["lang"] if self.party and self.party["lang"] else None)
        s = doc_settings(conn, dtyp, self.own["id"] if self.own else None, self.lang)
        base = s["titl"] or STD_TITLES.get(self.lang or "", {}).get(dtyp) or std_title
        self.title = f"{base} {num}" if num else base
        self.head, self.term, self.foot = s["head"], s["term"], s["foot"]
        self.dtyp = dtyp
        o = self.own
        self.own_addr = addr_lines(conn, address_of(conn, o["id"], ("HO", "WH", "PL"))) if o else []
        self.party_addr = addr_lines(conn, address_of(conn, self.party["id"], party_types)) if self.party else []
        self.legal = self._legal(conn) if o else ""

    def _legal(self, conn):
        o = self.own
        form = None
        if o["lfrm"]:
            r = conn.execute("SELECT name FROM cod WHERE dom = 'trd.lfrm' AND code = ?", (o["lfrm"],)).fetchone()
            form = r[0] if r else o["lfrm"]
        bits = [o["lnam"] or o["name"], form, f"capital {o['capi']}" if o["capi"] else None,
                f"company no. {o['creg']}" if o["creg"] else None, f"VAT {o['vatn']}" if o["vatn"] else None]
        if self.dtyp in ("QO", "SO", "CU", "CC") and o["iban"]:
            bits.append(f"IBAN {o['iban']}" + (f" · BIC {o['bic']}" if o["bic"] else ""))
        return " — ".join(e(b) for b in bits if b)

    def header(self):
        """Logo, title and our company, for the left of the top block."""
        o = self.own
        logo = f'<img src="{e(o["logo"])}" style="max-height:70px; max-width:240px; display:block; margin-bottom:8px;">' \
            if o and o["logo"] else ""
        who = ""
        if o:
            who = f"<div><b>{e(o['lnam'] or o['name'])}</b></div>" + \
                  "".join(f"<div>{e(x)}</div>" for x in self.own_addr) + \
                  (f"<div>{e(o['phon'])}</div>" if o["phon"] else "") + \
                  (f"<div>VAT {e(o['vatn'])}</div>" if o["vatn"] else "")
        return f"{logo}<h1>{e(self.title)}</h1>{who}"

    def party_box(self, label, extra=""):
        p = self.party
        if not p:
            return ""
        lines = "".join(f"<br>{e(x)}" for x in self.party_addr)
        vat = f"<br>VAT no. {e(p['vatn'])}" if p["vatn"] else ""
        return (f'<div class="box"><b>{e(label)}</b><br>{e(p["lnam"] or p["name"])} ({e(p["code"])}){lines}'
                f'{vat}{extra}</div>')

    def above(self):
        return f'<div class="notes" style="margin:0 0 12px;">{e(self.head)}</div>' if self.head else ""

    def below(self, invoice=False):
        o = self.own
        out = ""
        if invoice and o and o["lpen"]:
            out += f'<div class="notes" style="font-size:11px;">{e(o["lpen"])}</div>'
        if self.term:
            out += f'<div class="notes" style="font-size:11px;">{e(self.term)}</div>'
        return out

    def footer(self, text=""):
        bits = [x for x in (text, e(self.foot) if self.foot else "", self.legal) if x]
        return "<br>".join(bits)


# ───────── Parameters > Documents ─────────

@router.get("/api/doc-settings")
def get_doc_settings(own: Optional[str] = None, lang: Optional[str] = None):
    """The settings of every document for one company (empty = all companies)
    and one language (empty = all languages), with the standard title."""
    conn = _get_conn()
    try:
        o = _trd_row(conn, own) if own else None
        if own and not o:
            raise HTTPException(404, f"Third party {own} not found")
        lang = (lang or "").upper() or None
        out = []
        for dtyp, name in DOC_TYPES:
            r = conn.execute("SELECT titl, head, foot, term, msub, mbod FROM dcs WHERE dtyp = ? AND own IS ? AND lang IS ?",
                             (dtyp, o["id"] if o else None, lang)).fetchone()
            out.append({"dtyp": dtyp, "name": name, "std": STD_TITLES.get(lang or "", {}).get(dtyp, name),
                        **(dict(r) if r else {"titl": None, "head": None, "foot": None, "term": None, "msub": None, "mbod": None})})
        owns = [dict(r) for r in conn.execute(
            "SELECT code, name, logo IS NOT NULL AS has_logo FROM trd WHERE instr(role, 'O') > 0 ORDER BY name")]
        langs = [dict(r) for r in conn.execute("SELECT code, name FROM cod WHERE dom = 'lang' AND fact = 1 ORDER BY sort")]
        return {"docs": out, "owns": owns, "langs": langs, "logo": o["logo"] if o else None}
    finally:
        conn.close()


class DocRowIn(BaseModel):
    dtyp: str
    titl: Optional[str] = None
    head: Optional[str] = None
    foot: Optional[str] = None
    term: Optional[str] = None
    msub: Optional[str] = None
    mbod: Optional[str] = None


class DocSettingsIn(BaseModel):
    own: Optional[str] = None
    lang: Optional[str] = None
    rows: List[DocRowIn] = []


@router.put("/api/doc-settings")
def save_doc_settings(body: DocSettingsIn):
    conn = _get_conn()
    try:
        o = _trd_row(conn, body.own) if body.own else None
        if body.own and (not o or "O" not in (o["role"] or "")):
            raise HTTPException(400, "Pick one of your own companies (or all of them)")
        lang = (body.lang or "").upper() or None
        if lang and not conn.execute("SELECT 1 FROM cod WHERE dom = 'lang' AND code = ?", (lang,)).fetchone():
            raise HTTPException(400, f"Unknown language {lang}")
        own_id = o["id"] if o else None
        trk = audit.track(conn, "dcs", "own IS ? AND lang IS ?", (own_id, lang)).start()
        known = {d for d, _ in DOC_TYPES}
        for r in body.rows:
            if r.dtyp not in known:
                raise HTTPException(400, f"Unknown document {r.dtyp}")
            old = conn.execute("SELECT titl, head, foot, term, msub, mbod FROM dcs WHERE dtyp = ? AND own IS ? AND lang IS ?",
                               (r.dtyp, own_id, lang)).fetchone()
            cur = dict(old) if old else {}
            for k in ("titl", "head", "foot", "term", "msub", "mbod"):     # only what the screen sent
                if k in r.model_fields_set:
                    cur[k] = (getattr(r, k) or "").strip() or None
            vals = [cur.get(k) for k in ("titl", "head", "foot", "term", "msub", "mbod")]
            conn.execute("DELETE FROM dcs WHERE dtyp = ? AND own IS ? AND lang IS ?", (r.dtyp, own_id, lang))
            if any(vals):
                conn.execute("INSERT INTO dcs (dtyp, own, lang, titl, head, foot, term, msub, mbod) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                             (r.dtyp, own_id, lang, *vals))
        conn.commit()
        trk.done()
    finally:
        conn.close()
    return get_doc_settings(body.own, body.lang)


class LogoIn(BaseModel):
    data: str          # data:image/png;base64,...


@router.put("/api/third-parties/{code}/logo")
def set_logo(code: str, body: LogoIn):
    """Own company logo, kept in the database (so a backup has it)."""
    if not body.data.startswith(("data:image/png;base64,", "data:image/jpeg;base64,", "data:image/svg+xml;base64,",
                                 "data:image/webp;base64,")):
        raise HTTPException(400, "A PNG, JPEG, WEBP or SVG image")
    if len(body.data) > 700_000:
        raise HTTPException(400, "The logo is too big — keep it under 500 KB")
    conn = _get_conn()
    try:
        o = _trd_row(conn, code)
        if not o or "O" not in (o["role"] or ""):
            raise HTTPException(400, "A logo is for one of your own companies")
        trk = audit.party(conn, code).start()
        conn.execute("UPDATE trd SET logo = ? WHERE id = ?", (body.data, o["id"]))
        conn.commit()
        trk.done()
        return {"ok": True}
    finally:
        conn.close()


@router.delete("/api/third-parties/{code}/logo")
def delete_logo(code: str):
    conn = _get_conn()
    try:
        trk = audit.party(conn, code).start()
        conn.execute("UPDATE trd SET logo = NULL WHERE code = ?", (code,))
        conn.commit()
        trk.done()
        return {"ok": True}
    finally:
        conn.close()


def vat_block(sym, d):
    rows = "".join(
        f'<tr class="sub"><td>VAT {v["rate"]:g}% on {money(sym, v["base"])}</td><td class=n>{money(sym, v["vat"])}</td></tr>'
        for v in d["vat_lines"])
    return (f'<table class="totals"><tr><td>Total excl. VAT</td><td class=n>{money(sym, d["total_net"])}</td></tr>'
            f'{rows}<tr class="tot"><td>Total incl. VAT</td><td class=n>{money(sym, d["total_gross"])}</td></tr></table>')


# ═════════════════════════════ Purchase order ═════════════════════════════

def _code_name(conn, dom, code):
    if not code:
        return None
    r = conn.execute("SELECT name FROM cod WHERE dom = ? AND code = ?", (dom, code)).fetchone()
    return r[0] if r else code


def _addr_block(conn, loc_id):
    """A delivery address for a purchase order: the location's name and
    address, its phone and its delivery instructions (v3, 5.3)."""
    l = conn.execute("""SELECT l.*, t.name AS tname, t.lnam AS tlnam FROM loc l JOIN trd t ON t.id = l.trd
                        WHERE l.id = ?""", (loc_id,)).fetchone()
    if not l:
        return None
    return {"id": l["id"], "full": l["full"], "name": l["name"], "who": l["tlnam"] or l["tname"],
            "lines": addr_lines(conn, l), "phon": l["phon"], "dins": l["dins"]}


def po_print_data(conn, po_id):
    """Everything the printed purchase order shows around its lines (v3, 5.3):
    who to deliver to (one box, or one per warehouse when the lines go to
    several), who to invoice, the supplier's contact for orders, our buyer and
    the terms: payment terms and method, Incoterm, carrier."""
    h = purchasing._po_full(conn, po_id)
    sup = _trd_row(conn, h["supplier"])
    locs, seen = [], set()
    for l in h["lines"]:
        if l["ltyp"] == "P" and l.get("loc") and l["loc"] not in seen and not (l["fshrt"] and not l["qty_rcv"]):
            seen.add(l["loc"])
            locs.append(_addr_block(conn, l["loc"]))
    if not locs:
        # a subcontracting order (fee lines only): the parts come back to the plant of the MO
        for l in h["lines"]:
            if l.get("mop"):
                r = conn.execute("SELECT m.loc FROM mop p JOIN orh m ON m.id = p.orh WHERE p.id = ?", (l["mop"],)).fetchone()
                if r and r["loc"] not in seen:
                    seen.add(r["loc"])
                    locs.append(_addr_block(conn, r["loc"]))
    own = _trd_row(conn, h["own_code"])
    bill = address_of(conn, own["id"], ("BT", "HO", "WH")) if own else None
    ctc = None
    if sup:
        ctc = conn.execute("""SELECT name, mail, phon FROM ctc WHERE trd = ? AND fact = 1
                              ORDER BY (instr(',' || COALESCE(docs, '') || ',', ',PO,') > 0) DESC, fdef DESC, id
                              LIMIT 1""", (sup["id"],)).fetchone()
    buyer = conn.execute("""SELECT u.name, u.surn, u.mail FROM orh h JOIN usr u ON u.id = h.cre
                            WHERE h.id = ?""", (po_id,)).fetchone()
    terms = {}
    if sup:
        terms["Payment terms"] = _code_name(conn, "trd.pter", sup["pter"])
        terms["Payment method"] = _code_name(conn, "trd.pmet", sup["pmet"])
        if sup["inco"]:
            terms["Incoterm"] = f"{sup['inco']} {_code_name(conn, 'trd.inco', sup['inco'])}" \
                + (f", {sup['incp']}" if sup["incp"] else "")
        if sup["pcar"]:
            c = conn.execute("SELECT name FROM trd WHERE id = ?", (sup["pcar"],)).fetchone()
            terms["Carrier"] = c[0] if c else None
    return {"h": h, "sup": sup, "locs": locs, "own": own,
            "bill": addr_lines(conn, bill), "ctc": dict(ctc) if ctc else None,
            "buyer": dict(buyer) if buyer else None,
            "terms": {k: v for k, v in terms.items() if v}}


@router.get("/print/po/{po_id}")
def print_po(po_id: int):
    conn = _get_conn()
    try:
        d = po_print_data(conn, po_id)
        h = d["h"]
        sym = currency.symbol_of(conn, h["cur"])
        draft = h["stat"] == "DRAFT"
        fr = Frame(conn, "PO", h["own_code"], h["supplier"], "Purchase order",
                   None if draft else (h.get("num") or h["id"]), party_types=("HO", "SF", "BT"))
        sup = fr.party
    finally:
        conn.close()
    locs = d["locs"]
    several = len(locs) > 1
    cols = 9 if several else 8

    def row(l):
        if l["ltyp"] == "T":
            return f'<tr class="txt"><td></td><td colspan={cols - 1}>{e(l["name"])}</td></tr>'
        if l["ltyp"] == "F":
            return (f"<tr><td>{l['line']}</td><td></td><td></td><td>{e(l['name'])}</td>"
                    + ("<td></td>" if several else "") +
                    f"<td class=n>{l['qty']:g}</td><td class=n>{money(sym, l['price'] or 0)}</td>"
                    f"<td class=n>{money(sym, l['amt'])}</td><td></td></tr>")
        if l.get("puni") and l.get("pfac"):
            # The supplier's unit: 2 BOX at 25.00, with what that is for us under it.
            n = l["qty_eff"] / l["pfac"]
            qty = (f"{n:g} {e(l['puni'])}<br><small>({l['qty_eff']:g} {e(l['uni'] or '')}, "
                   f"{e(l['puni'])} of {l['pfac']:g})</small>")
            unit = money(sym, l["pprc"] if l.get("pprc") is not None else (l["price"] or 0) * l["pfac"], 4) \
                + f" / {e(l['puni'])}"
        else:
            qty = f"{l['qty_eff']:g} {e(l['uni'])}"
            unit = money(sym, l['price'] or 0, 4)
        to = f"<td>{e(l['loc_full'])}</td>" if several else ""
        return (f"<tr><td>{l['line']}</td><td>{e(l['sku'])}</td><td>{e(l['supplier_ref'])}</td><td>{e(l['name'])}</td>"
                f"{to}<td class=n>{qty}</td>"
                f"<td class=n>{unit}</td><td class=n>{money(sym, l['amt'])}</td><td>{e(l['dexp'])}</td></tr>")
    rows = "".join(row(l) for l in h["lines"] if not (l["fshrt"] and not l["qty_rcv"]))
    if draft:
        fr.title += " — CHECK COPY"
    ctc, buyer = d["ctc"], d["buyer"]
    extra = (f"<br><b>Attn.</b> {e(ctc['name'])}" + (f" · {e(ctc['mail'])}" if ctc.get('mail') else "")
             if ctc else (f"<br>{e(h['supplier_mail'])}" if h.get('supplier_mail') else "")) + \
        (f"<br><b>Our account no.</b> {e(sup['acct'])}" if sup and sup['acct'] else "") + \
        f"<br><b>Date</b> {e((h['dsent'] or h['dcrea'] or '')[:10])} &nbsp; <b>Currency</b> {e(h['cur'])}" + \
        (f"<br><b>Emergency order</b>" if h.get("otyp") == "E" else "")

    def loc_box(b, label):
        if not b:
            return ""
        lines = "".join(f"<br>{e(x)}" for x in b["lines"]) or "<br><i>no address on this location</i>"
        return (f'<div class="box"><b>{e(label)}</b><br>{e(b["who"])} — {e(b["name"])} ({e(b["full"])}){lines}'
                + (f"<br>Tel. {e(b['phon'])}" if b["phon"] else "")
                + (f'<br><small><b>Delivery:</b> {e(b["dins"])}</small>' if b["dins"] else "") + "</div>")
    bill = ""
    if d["bill"] or d["own"]:
        o = d["own"]
        bill = (f'<div class="box"><b>Invoice to</b><br>{e(o["lnam"] or o["name"])}'
                + "".join(f"<br>{e(x)}" for x in d["bill"])
                + (f"<br>VAT {e(o['vatn'])}" if o["vatn"] else "")
                + f"<br>Quote our order no. on your invoice</div>")
    if several:
        deliver = "".join(loc_box(b, f"Deliver to {b['full']}") for b in locs)
    else:
        deliver = loc_box(locs[0], "Deliver to") if locs else ""
    terms = d["terms"]
    tline = " &nbsp;·&nbsp; ".join(f"<b>{e(k)}</b> {e(v)}" for k, v in terms.items())
    who = ""
    if buyer:
        who = f"<b>Buyer</b> {e(' '.join(x for x in (buyer['name'], buyer['surn']) if x))}" + \
            (f" · {e(buyer['mail'])}" if buyer.get("mail") else "")
    infos = " &nbsp;·&nbsp; ".join(x for x in (tline, who) if x)
    th_to = "<th>Deliver to</th>" if several else ""
    body = f"""<div class="top">
 <div>{fr.header()}</div>
 {fr.party_box("Supplier", extra)}
</div>
<div class="top" style="flex-wrap:wrap; justify-content:flex-start;">{deliver}{bill}</div>
{f'<div style="margin:0 0 12px;">{infos}</div>' if infos else ''}
{fr.above()}
<table><thead><tr><th>#</th><th>Our ref</th><th>Your ref</th><th>Description</th>{th_to}
<th class=n>Qty</th><th class=n>Unit price</th><th class=n>Amount</th><th>Delivery date</th></tr></thead>
<tbody>{rows}<tr class="tot"><td colspan={cols - 2} class=n>Total excl. VAT</td><td class=n>{money(sym, h['total'])}</td><td></td></tr></tbody></table>
{f'<div class="notes">{e(h["note"])}</div>' if h.get("note") and not draft else ''}
{fr.below()}"""
    if draft:
        return page(f"CHECK COPY — {h['supplier_name']}", body, watermark="CHECK COPY — NOT AN ORDER",
                    check="CHECK COPY — this is not a purchase order. Do not send it to the supplier.",
                    footer=fr.footer(f"Draft {e(h.get('num') or '')} printed for checking only — not valid for ordering."))
    return page(f"{h.get('num') or h['id']} — {h['supplier_name']}", body, footer=fr.footer())


# ═════════════════════════════ Customer price list (5.3) ═════════════════════════════

@router.get("/print/price-list/{customer}")
def print_price_list(customer: str, day: Optional[str] = None):
    import pricing
    conn = _get_conn()
    try:
        d = pricing._price_list(conn, customer, day)
        own = conn.execute("SELECT code FROM trd WHERE instr(role, 'O') > 0 ORDER BY id LIMIT 1").fetchone()
        fr = Frame(conn, "PL", own["code"] if own else None, customer, "Price list")
        syms = {}
        for p in d["parts"]:
            for st in p["steps"]:
                if st["cur"] not in syms:
                    syms[st["cur"]] = currency.symbol_of(conn, st["cur"])
    finally:
        conn.close()
    rows = ""
    for p in d["parts"]:
        steps = p["steps"]
        for i, st in enumerate(steps):
            q = f"{st['qmin']:g}+" if len(steps) > 1 or st["qmin"] > 1 else "any"
            rows += (f"<tr><td>{e(p['sku']) if i == 0 else ''}</td><td>{e(p['name']) if i == 0 else ''}</td>"
                     f"<td class=n>{q} {e(p['uni'] or '') if q != 'any' else ''}</td>"
                     f"<td class=n>{money(syms[st['cur']], st['price'])}</td><td>{e(st['cur'])}</td>"
                     f"<td>{e(st['dto'] or '')}</td></tr>")
    disc = f"<br><b>Your discount</b> {d['disc']:g}% on top of these prices" if d.get("disc") else ""
    body = f"""<div class="top">
 <div>{fr.header()}</div>
 {fr.party_box("Customer", f"<br><b>Valid on</b> {e(d['day'])}{disc}")}
</div>
{fr.above()}
<table><thead><tr><th>Part</th><th>Description</th><th class=n>From qty</th><th class=n>Unit price excl. VAT</th>
<th>Currency</th><th>Until</th></tr></thead>
<tbody>{rows or '<tr><td colspan=6><i>No price written for this customer yet.</i></td></tr>'}</tbody></table>
{fr.below()}"""
    return page(f"Price list — {d['customer']}", body, footer=fr.footer())


# ═════════════════════════════ Quotation / sales order ═════════════════════════════

def _kit_row(sym, kind, x):
    """A kit printed as one line with its price, or a component listed under it without price."""
    if kind == "kit":
        k, qty, amount, vat = x
        unit = amount / qty if qty else 0
        return (f'<tr class="kit"><td>{k["line"]}</td><td>{e(k["sku"])}</td><td><b>{e(k["name"] or k["sku"])}</b></td>'
                f'<td class=n>{qty:g} {e(k["uni"] or "")}</td><td class=n>{money(sym, unit)}</td><td class=n></td>'
                f'<td class=n>{e(vat)}</td><td class=n>{money(sym, amount)}</td></tr>')
    l = x[0]
    name = l.get("part_name") or l.get("txt") or l.get("fee_name") or ""
    q = f'{l["qty"]:g} {e(l.get("uni") or "")}' if l["ltyp"] == "P" else f'{l["qty"]:g}'
    return (f'<tr class="comp"><td></td><td style="color:#555;">{e(l.get("sku") or "")}</td>'
            f'<td style="color:#555;padding-left:14px;">&#8627; {e(name)}</td><td class=n style="color:#555;">{q}</td>'
            f'<td colspan=4></td></tr>')


def picture_html(layers, width):
    """The picture of a configuration (partopts.picture), its files inside the page: a stored document needs nothing else."""
    import website
    out = []
    for q in layers or []:
        p = website.PICS / q["f"]
        if not p.is_file():
            return ""                                  # rather none than a bike with a wheel missing
        kind = {"jpg": "jpeg"}.get(p.suffix[1:], p.suffix[1:])
        out.append(f'<img alt="" style="transform:translate({q["x"]}%,{q["y"]}%)" src="data:image/{kind};base64,'
                   f'{base64.b64encode(p.read_bytes()).decode()}">')
    return f'<div class="pic" style="width:{width}px">{"".join(out)}</div>' if out else ""


@router.get("/print/sale/{doc_id}")
def print_sale(doc_id: int):
    conn = _get_conn()
    try:
        d = sales._full(conn, doc_id)
        sym = currency.symbol_of(conn, d["cur"])
        if d["type"] not in ("QO", "SO"):
            raise HTTPException(404, "Not a quotation or a sales order")
        quote = d["type"] == "QO"
        fr = Frame(conn, d["type"], d["own_code"], d["trd_code"], "Quotation" if quote else "Sales order", d["num"])
        kinfo = kits.info_for_order(conn, doc_id)
    finally:
        conn.close()
    rows = []
    for kind, *x in kits.print_plan(d["lines"], kinfo):
        if kind != "line":
            rows.append(_kit_row(sym, kind, x))
            continue
        l = x[0]
        if l["ltyp"] == "T":
            rows.append(f'<tr class="txt"><td></td><td colspan=7>{e(l["txt"])}</td></tr>')
            continue
        if l["ltyp"] == "D":
            label = l["txt"] or "Discount"
            rows.append(f'<tr><td>{l["line"]}</td><td colspan=6>{e(label)}</td>'
                        f'<td class=n>{money(sym, l["amount"])}</td></tr>')
            continue
        ref = e(l["sku"]) if l["ltyp"] == "P" else ""
        name = e(l["part_name"]) + (f'<br><small>{e(l["conf"])}</small>' if l.get("conf") else "") if l["ltyp"] == "P" else e(l["txt"] or l["fee_name"])
        qty = f'{l["qty"]:g} {e(l["uni"] or "")}' if l["ltyp"] == "P" else f'{l["qty"]:g}'
        rows.append(
            f'<tr><td>{l["line"]}</td><td>{ref}</td><td>{name}</td><td class=n>{qty}</td>'
            f'<td class=n>{money(sym, l["price"] or 0)}</td><td class=n>{(str(round(l["disc"], 2)).rstrip("0").rstrip(".") + "%") if l["disc"] else ""}</td>'
            f'<td class=n>{(l["vrat"] or 0):g}%</td><td class=n>{money(sym, l["amount"])}</td></tr>')
        img = picture_html(l.get("pic"), 420 if quote else 260)
        if img:
            rows.append(f'<tr><td></td><td colspan=7>{img}</td></tr>')
    vat_note = {"EU": "Reverse charge — VAT to be accounted for by the customer.",
                "EXP": "Export outside the EU — zero-rated."}.get(d["vreg"], "")
    extra = (f"<br>{e(d.get('trd_mail'))}" if d.get('trd_mail') else "") + \
        (f"<br><b>Your ref</b> {e(d['cref'])}" if d.get('cref') else "") + f"<br><b>Currency</b> {e(d['cur'])}"
    body = f"""<div class="top">
 <div>{fr.header()}
  <div style="margin-top:8px;"><b>Date</b> {e(d['dcrea'])}
  {f" &nbsp; <b>Valid until</b> {e(d['dval'])}" if quote and d.get('dval') else ''}
  {f" &nbsp; <b>From quotation</b> {e(d['src_num'])}" if d.get('src_num') else ''}</div></div>
 {fr.party_box("Customer", extra)}
</div>
{fr.above()}
<table><thead><tr><th>#</th><th>Ref</th><th>Description</th><th class=n>Qty</th><th class=n>Unit price</th>
<th class=n>Disc.</th><th class=n>VAT</th><th class=n>Amount</th></tr></thead>
<tbody>{''.join(rows) or '<tr><td colspan=8>No lines.</td></tr>'}</tbody></table>
{vat_block(sym, d)}
{f'<div class="notes">{e(vat_note)}</div>' if vat_note else ''}
{f'<div class="notes">{e(d["note"])}</div>' if d.get("note") else ''}
{fr.below()}"""
    return page(f"{d['num']} — {d['trd_name']}", body,
                footer=fr.footer("Prices excluding VAT unless stated. " + ("This quotation is valid until the date above." if quote else "")))


# ═════════════════════════════ Delivery note / customer return ═════════════════════════════

@router.get("/print/move/{mvh_id}")
def print_move(mvh_id: int, prices: int = 0):
    conn = _get_conn()
    try:
        t = conn.execute("SELECT type FROM mvh WHERE id = ?", (mvh_id,)).fetchone()
    finally:
        conn.close()
    if t and t["type"] == "MI":
        return _print_issue(mvh_id)        # a production picking posts a material issue, not a delivery
    d = sales.get_delivery(mvh_id)
    conn = _get_conn()
    try:
        own = conn.execute("SELECT o.code, o.name, l.cur FROM loc l JOIN trd o ON o.id = l.trd WHERE l.id = ?",
                           (d["loc"],)).fetchone()
        sym = currency.symbol_of(conn, own["cur"] if own else None)
        ret = d["type"] == "RC"
        itv = bool(d.get("fitv"))
        fr = Frame(conn, "RC" if ret else ("IV" if itv else "DL"), own["code"] if own else None, d["trd_code"],
                   "Customer return" if ret else ("Intervention report" if itv else "Delivery note"), d["num"],
                   party_types=("ST", "HO", "BT"))
    finally:
        conn.close()
    if itv:
        return _print_intervention(d, fr, sym, bool(prices))
    show = bool(prices) and not ret
    head = "<th>#</th><th>Order</th><th>Ref</th><th>Description</th><th class=n>Qty</th>" + \
        ("<th class=n>Unit price</th><th class=n>Amount</th>" if show else "")
    rows = "".join(
        f"<tr><td>{l['line']}</td><td>{e(l['so_num'])}</td><td>{e(l['sku'])}</td><td>{e(l['part_name'])}</td>"
        f"<td class=n>{l['qty']:g} {e(l['uni'] or '')}</td>"
        + (f"<td class=n>{money(sym, l['price'] or 0)}</td><td class=n>{money(sym, l['amount'])}</td>" if show else "")
        + "</tr>" for l in d["lines"] if not l["fcan"])
    body = f"""<div class="top">
 <div>{fr.header()}
  <div style="margin-top:8px;"><b>Date</b> {e(d['ddoc'])} &nbsp; <b>{'Received at' if ret else 'Shipped from'}</b>
  {e(d['loc_full'])} — {e(d['loc_name'])}</div></div>
 {fr.party_box("Customer")}
</div>
{fr.above()}
<table><thead><tr>{head}</tr></thead><tbody>{rows}</tbody></table>
{f'<div class="notes"><b>{"Reason" if ret else "Note"}:</b> {e(d["note"])}</div>' if d.get("note") else ''}
<div class="sign"><div>{'Returned by (customer)' if ret else 'Received by (name, signature, date)'}</div>
<div>{'Received by (our staff)' if ret else 'Delivered by'}</div></div>
{fr.below()}"""
    return page(f"{d['num']} — {d['trd_name']}", body, footer=fr.footer())


def _print_issue(mvh_id):
    """MATERIAL ISSUE: the components taken out of stock for a manufacturing order —
    printed when a production picking is done (internal document, no prices)."""
    conn = _get_conn()
    try:
        h = conn.execute(
            "SELECT h.*, l.full AS loc_full, l.name AS loc_name, o.num AS mo_num, o.msku, o.mqty, p.name AS mpart, "
            "u.code AS cre_code FROM mvh h JOIN loc l ON l.id = h.loc LEFT JOIN orh o ON o.id = h.mor "
            "LEFT JOIN par p ON p.sku = o.msku LEFT JOIN usr u ON u.id = h.cre WHERE h.id = ? AND h.type = 'MI'",
            (mvh_id,)).fetchone()
        if not h:
            raise HTTPException(404, "Material issue not found")
        lines = conn.execute(
            "SELECT m.line, m.sku, m.qty, m.bin, m.fcan, p.name, p.uni, ol.line AS mo_line FROM mvl m "
            "JOIN par p ON p.sku = m.sku LEFT JOIN orl ol ON ol.id = m.orl WHERE m.mvh = ? ORDER BY m.line",
            (mvh_id,)).fetchall()
        own = conn.execute("SELECT own FROM orh WHERE id = ?", (h["mor"],)).fetchone() if h["mor"] else None
        s = doc_settings(conn, "MI", own[0] if own else None, None)       # internal: our language
    finally:
        conn.close()
    title = f"{s['titl'] or 'Material issue'} {h['num']}"
    rows = "".join(
        f"<tr><td>{l['line']}</td><td><b>{e(l['bin'] or '—')}</b></td><td>{e(l['sku'])}</td><td>{e(l['name'])}</td>"
        f"<td class=n>{l['qty']:g} {e(l['uni'] or '')}</td><td class=n>{'' if l['mo_line'] is None else l['mo_line']}</td></tr>"
        for l in lines if not l["fcan"]) or "<tr><td colspan=6>No lines.</td></tr>"
    body = f"""<div class="top">
 <div><h1>{e(title)}</h1>
  <div style="margin-top:8px;"><b>Date</b> {e(h['ddoc'])} &nbsp; <b>From</b> {e(h['loc_full'])} — {e(h['loc_name'])}</div>
  <div><b>Posted by</b> {e(h['cre_code'] or '')}</div></div>
 <div class="box"><b>Manufacturing order</b><br>{e(h['mo_num'] or '')}<br>{(h['mqty'] or 0):g} x {e(h['msku'] or '')} {e(h['mpart'] or '')}</div>
</div>
<table><thead><tr><th>#</th><th>Bin</th><th>Ref</th><th>Description</th><th class=n>Qty issued</th><th class=n>MO line</th></tr></thead>
<tbody>{rows}</tbody></table>
{f'<div class="notes">{e(h["note"])}</div>' if h["note"] else ''}
<div class="sign"><div>Handed over by (picker)</div><div>Received by (workshop)</div></div>"""
    return page(f"{h['num']} — {h['mo_num'] or ''}", body)


def _print_intervention(d, fr, sym, show):
    """INTERVENTION REPORT: the services done for the customer — who, when, the
    hours worked, the work done — signed by the customer as the proof."""
    head = "<th>#</th><th>Order</th><th>Ref</th><th>Service</th><th class=n>Qty</th><th class=n>Hours worked</th>" + \
        ("<th class=n>Unit price</th><th class=n>Amount</th>" if show else "")
    live = [l for l in d["lines"] if not l["fcan"]]
    rows = "".join(
        f"<tr><td>{l['line']}</td><td>{e(l['so_num'])}</td><td>{e(l['sku'])}</td><td>{e(l['part_name'])}</td>"
        f"<td class=n>{l['qty']:g} {e(l['uni'] or '')}</td><td class=n>{'' if l.get('hrs') is None else format(l['hrs'], 'g')}</td>"
        + (f"<td class=n>{money(sym, l['price'] or 0)}</td><td class=n>{money(sym, l['amount'])}</td>" if show else "")
        + "</tr>" for l in live)
    hours = sum(l.get("hrs") or 0 for l in live)
    who = " — ".join(x for x in (d.get("tech"), d.get("lab_name")) if x)
    body = f"""<div class="top">
 <div>{fr.header()}
  <div style="margin-top:8px;"><b>Date</b> {e(d['ddoc'])} &nbsp; <b>From</b> {e(d['loc_full'])} — {e(d['loc_name'])}</div>
  {f'<div style="margin-top:4px;"><b>Technician</b> {e(who)}</div>' if who else ''}
  {f'<div style="margin-top:4px;"><b>Hours worked</b> {hours:g}</div>' if hours else ''}</div>
 {fr.party_box("Customer")}
</div>
{fr.above()}
<table><thead><tr>{head}</tr></thead><tbody>{rows}</tbody></table>
<div class="notes" style="min-height:70px;"><b>Work done:</b> {e(d.get("note") or "")}</div>
<div class="sign"><div>Customer — work accepted (name, signature, date)</div>
<div>Technician (signature)</div></div>
{fr.below()}"""
    return page(f"{d['num']} — {d['trd_name']}", body, footer=fr.footer())


# ═════════════════════════════ Picking list ═════════════════════════════

def _local(utc_text):
    """A UTC stamp from the database, in the local time of the machine."""
    from datetime import datetime, timezone
    if not utc_text:
        return ""
    try:
        d = datetime.fromisoformat(utc_text[:19]).replace(tzinfo=timezone.utc).astimezone()
        return d.strftime("%Y-%m-%d %H:%M")
    except ValueError:
        return utc_text[:16]


@router.get("/print/expected/{inh_id}")
def print_expected(inh_id: int):
    """INVOICE TO RECEIVE: what we expect the supplier to invoice for goods
    received, at the PO prices (or as corrected). Named so it can never be taken
    for an invoice — ours or theirs — and it can be sent to the supplier."""
    import invoicing
    conn = _get_conn()
    try:
        d = invoicing._invoice_full(conn, inh_id)
        if d["mst"] != "W":
            raise HTTPException(400, f"{d['num']} is not an invoice to receive")
        sym = currency.symbol_of(conn, d["cur"])
        fr = Frame(conn, "EI", d.get("own_code"), d["trd_code"], "Invoice to receive", d["num"],
                   party_types=("HO", "BT", "SF"))
    finally:
        conn.close()
    rows = "".join(
        f"<tr><td>{l['line']}</td><td>{e(l['doc_num'])}/{l['doc_line']}</td><td>{e(l['po_num'] or '')}</td>"
        f"<td>{e(l['sku'])}</td><td>{e(l['name'])}</td><td class=n>{l['qty']:g} {e(l['uni'] or '')}</td>"
        f"<td class=n>{money(sym, l['price'] or 0, 4)}</td><td class=n>{money(sym, l['amt'])}</td></tr>"
        for l in d["lines"])
    body = f"""<div class="top">
 <div>{fr.header()}
  <div style="margin-top:6px;"><b>Prepared</b> {e(d['ddoc'] or '')} &nbsp; <b>Currency</b> {e(d['cur'] or '')}</div></div>
 {fr.party_box("Supplier")}
</div>
{fr.above()}
<table><thead><tr><th>#</th><th>Our receipt</th><th>Our PO</th><th>Ref</th><th>Description</th>
<th class=n>Qty received</th><th class=n>Unit price</th><th class=n>Amount</th></tr></thead>
<tbody>{rows}<tr class="tot"><td colspan=7 class=n>Total expected excl. VAT</td><td class=n>{money(sym, d['amt'])}</td></tr></tbody></table>
<div class="notes">This is <b>not an invoice</b>. It is what we expect to be invoiced for the goods received above,
at the prices of our purchase orders. Please quote our receipt and PO numbers on your invoice.
{('<br>' + e(d['note'])) if d.get('note') else ''}</div>
{fr.below()}"""
    return page(f"{d['num']} — invoice to receive — {d['trd_name']}", body, watermark="NOT AN INVOICE",
                footer=fr.footer(f"Invoice to receive {e(d['num'])} — expected amount, not a request for payment."))


@router.get("/print/picking/{pkh_id}")
def print_picking(pkh_id: int):
    """What to take, bin by bin in walking order, with a box for what was
    actually picked. The first print is recorded."""
    import picking
    conn = _get_conn()
    try:
        h = picking.picking_full(conn, pkh_id)
        if h["stat"] == "OPEN":
            picking.mark_printed(conn, pkh_id)
        own = conn.execute("SELECT own FROM orh WHERE id = ?", (h["so_id"],)).fetchone()
        s = doc_settings(conn, "PK", own[0] if own else None, None)     # internal: our language
        title = f"{s['titl'] or 'Picking list'} {h['num']}"
    finally:
        conn.close()
    mo = h.get("src_type") == "MO"
    box = (f"<b>Production</b><br>{e(h['msku'])}" if mo else
           f"<b>Customer</b><br>{e(h['customer_name'])} ({e(h['customer'])})")
    notes = ("Write what you actually took in <b>Picked</b> — anything short stays to issue. Then "
             "\"Picking done\" in the software issues the components to the manufacturing order." if mo else
             "Write what you actually took in <b>Picked</b> — anything short stays on the order. Then "
             "\"Picking done\" in the software posts the delivery and prints the delivery note.")
    rows = "".join(
        f"<tr><td><b>{e(l['bin'] or '—')}</b></td><td>{e(l['sku'])}</td><td>{e(l['name'])}"
        f"{('<div style=font-size:11px>Take: ' + e(l['suggest']) + '</div>') if l.get('suggest') else ''}</td>"
        f"<td class=n><b>{l['qty']:g}</b> {e(l['uni'] or '')}</td><td class=n>{l['so_line']}</td>"
        f"<td style='width:90px;border:1px solid #333;'>{'' if l['qpk'] is None else format(l['qpk'], 'g')}</td></tr>"
        for l in h["lines"])
    body = f"""<div class="top">
 <div><h1>{e(title)}</h1>
  <div style="margin-top:8px;"><b>Order</b> {e(h['so_num'])}{' — ' + e(h['cref']) if h.get('cref') else ''}
  &nbsp; <b>Warehouse</b> {e(h['loc_full'])} — {e(h['loc_name'])}</div>
  <div><b>Made</b> {e(_local(h['dcre']))} by {e(h['cre_code'] or '')}
  {' &nbsp; <b>Promised</b> ' + e(h['promised']) if h.get('promised') else ''}</div></div>
 <div class="box">{box}</div>
</div>
<table><thead><tr><th>Bin</th><th>Ref</th><th>Description</th><th class=n>To pick</th><th class=n>Order line</th>
<th>Picked</th></tr></thead><tbody>{rows}</tbody></table>
<div class="notes">{notes}</div>
<div class="sign"><div>Picked by (name, date)</div><div>Checked by</div></div>"""
    return page(f"{h['num']} — {h['msku'] if mo else h['customer_name']}", body,
                watermark=None if h["stat"] == "OPEN" else h["stat"])


# ═════════════════════════════ Parts swap: the mechanic's sheet ═════════════════════════════

@router.get("/print/swap/{mo_id}")
def print_swap(mo_id: int):
    """One page for the workshop: which one, what comes off, what goes on, how long. No prices."""
    import mo
    import picking
    conn = _get_conn()
    try:
        d = mo.mo_full(conn, mo_id)
        w = d["swap"]
        if not w:
            raise HTTPException(400, f"{d['num']} is not a parts swap")
        live = d["stat"] in mo.OPEN

        def bins(sku):
            have = picking._free_bins(conn, sku, d["own"], d["loc"]) if live else []
            return ", ".join(b or "no bin" for b, _q in have[:3]) or ("not in stock" if live else "")
        on = [dict(c, bin=bins(c["sku"])) for c in d["components"] if c["sku"] != w["sku"]]
        where = bins(w["sku"])
        title = f"Parts swap {d['num']}"
    finally:
        conn.close()
    tick = "<td style='width:46px;border:1px solid #333;'></td>"

    def table(name, last, rows):
        return (f"<h3 style='margin:18px 0 4px;'>{name}</h3><table><thead><tr><th>Done</th><th>Ref</th><th>Description</th><th class=n>Qty</th>"
                f"<th>{last}</th></tr></thead><tbody>" + "".join(
                    f"<tr>{tick}<td><b>{e(s)}</b></td><td>{e(n)}</td><td class=n>{q:g} {e(u or '')}</td><td>{e(x)}</td></tr>" for s, n, q, u, x in rows)
                + ("" if rows else "<tr><td colspan=5>Nothing.</td></tr>") + "</tbody></table>")
    what = "".join(f"<li><b>{e(c['on'])}</b>: {e(c['from'] or 'none')} → <b>{e(c['to'] or 'none')}</b></li>" for c in w["changes"])
    body = f"""<div class="top">
 <div><h1>{e(title)}</h1>
  <div style="margin-top:8px;font-size:17px;"><b>Serial number</b> &nbsp; <b style="font-size:22px;">{e(w['num'] or 'none')}</b></div>
  <div style="margin-top:6px;"><b>Take</b> {e(w['sku'])} — {e(w['name'])}{' (' + e(where) + ')' if where else ''}</div>
  <div><b>It becomes</b> {e(d['msku'])} — {e(d['part_name'])}, same serial number</div>
  <div style="margin-top:6px;"><b>Time</b> {w['mins'] or 0} minutes &nbsp; <b>Due</b> {e(d['mdue'] or '')} &nbsp; <b>Workshop</b> {e(d['loc_full'])} — {e(d['loc_name'])}</div></div>
 <div class="box"><b>For</b><br>{e(d['so_num'] or 'stock')}{f" line {d['so_line']}<br>{e(d['trd_name'] or '')}" if d['so_num'] else ''}</div>
</div>
<ul style="margin:12px 0 0 18px;">{what}</ul>
{table('Take off', 'Then', [(r['sku'], r['name'], r['qty'], r['uni'], 'back into stock') for r in w['off']])}
{table('Put on', 'Bin', [(c['sku'], c['name'], c['qty'], c['uni'], c['bin']) for c in on])}
<div class="notes"><b>When it is finished</b>, press "Swap done" on {e(d['num'])}: the old parts go back into stock and the new reference comes in.</div>
<div class="sign"><div>Minutes it took, remarks</div><div>Done by (name, date)</div></div>"""
    return page(f"{d['num']} — {d['msku']}", body, watermark=None if live else d["stat"])


# ═════════════════════════════ Workshop report and passport ═════════════════════════════

@router.get("/print/workshop/{job_id}")
def print_workshop(job_id: int):
    """For the customer: what was wrong, what was done, what is under warranty and what they pay. Our costs are never on it.
    Before the job is done it is the sheet that goes with the bike."""
    import workshop
    conn = _get_conn()
    try:
        d = workshop.full(conn, job_id)
        own = conn.execute("SELECT code FROM trd WHERE id = ?", (d["own"],)).fetchone()
        live = d["stat"] in workshop.LIVE
        fr = Frame(conn, "DL", own["code"], d["trd_code"], "Workshop", d["num"], party_types=("HO", "BT"))
        sym = currency.symbol_of(conn, d["cur"])
    finally:
        conn.close()
    pays = {"W": "Under warranty", "G": "Free of charge"}

    def row(l):
        name = l["part_name"] if l["kind"] == "P" else (l["txt"] or l["lab_name"] or "Labour")
        nums = " ".join(x for x in (f"old {l['onum']}" if l["onum"] else "", f"new {l['nnum']}" if l["nnum"] else "") if x)
        qty = f"{l['qty']:g} {e(l['uni'] or '')}" if l["kind"] == "P" else f"{l['qty']:g} min"
        return (f"<tr><td>{e(l['sku'] or '')}</td><td>{e(name)}{'<div style=font-size:11px>Serial number: ' + e(nums) + '</div>' if nums else ''}</td>"
                f"<td class=n>{qty}</td><td class=n>{money(sym, l['amount']) if l['payer'] == 'C' else pays[l['payer']]}</td></tr>")
    bike = f"{e(d['part_name'])} ({e(d['sku'])})" if d["sku"] else e(d["bike"] or "")
    body = f"""<div class="top"><div>{fr.header()}
  <div style="margin-top:8px;"><b>Bike</b> {bike} {'&nbsp; <b>Serial number</b> ' + e(d['snum']) if d['snum'] else ''}</div>
  <div><b>{'Planned' if live else 'Finished'}</b> {e((d['dplan'] if live else d['ddone']) or '')} &nbsp; <b>Mechanic</b> {e(d['mech_name'] or '')}</div></div>
 {fr.party_box("Customer")}</div>
<div class="notes"><b>Asked:</b> {e(d['fault'] or '')}</div>
<table><thead><tr><th>Ref</th><th>Description</th><th class=n>Qty</th><th class=n>Excl. VAT</th></tr></thead>
<tbody>{''.join(row(l) for l in d['lines']) or '<tr><td colspan=4>&nbsp;</td></tr>'}
<tr><td colspan=3 class=n><b>To pay, excl. VAT</b></td><td class=n><b>{money(sym, d['totals']['customer'])}</b></td></tr></tbody></table>
<div class="notes" style="min-height:70px;"><b>Work done:</b> {e(d['work'] or '')}</div>
<div class="sign"><div>Customer (signature, date)</div><div>Mechanic</div></div>
{fr.below()}"""
    return page(f"{d['num']} — {d['trd_name']}", body, footer=fr.footer(), watermark="CANCELLED" if d["stat"] == "CANCELLED" else None)


@router.get("/print/passport")
def print_passport(sku: str, num: str):
    """The bike's papers: its number, what is on it with the serial numbers, and until when each part is covered."""
    import bikes
    conn = _get_conn()
    try:
        d = bikes.passport(conn, sku, num)
    finally:
        conn.close()
    rows = "".join(f"<tr><td>{e(x['sku'])}</td><td>{e(x['name'])}</td><td class=n>{x['qty']:g}</td><td><b>{e(x['num'] or '')}</b></td>"
                   f"<td>{e(x['warranty']['until'] or '')}</td></tr>" for x in d["parts"])
    hist = "".join(f"<tr><td>{e(h['day'] or '')}</td><td>{e(h['doc'])}</td><td>{e(h['what'])}</td></tr>" for h in d["history"])
    body = f"""<div class="top"><div><h1>Bike passport</h1>
  <div style="margin-top:8px;font-size:17px;"><b>Serial number</b> &nbsp; <b style="font-size:22px;">{e(d['num'])}</b></div>
  <div style="margin-top:6px;">{e(d['sku'])} — {e(d['name'])}</div><div style="color:#555;font-size:12px;">{e(d['des'] or '')}</div></div>
 <div class="box"><b>Delivered</b> {e(d['sold']['ddoc'] if d['sold'] else 'not yet')}<br>{e(d['sold']['name'] if d['sold'] else '')}<br><b>Warranty</b> {e(d['warranty']['why'])}</div></div>
<h3 style="margin:18px 0 4px;">On the bike</h3>
<table><thead><tr><th>Ref</th><th>Part</th><th class=n>Qty</th><th>Serial number</th><th>Warranty until</th></tr></thead><tbody>{rows}</tbody></table>
<h3 style="margin:18px 0 4px;">History</h3>
<table><thead><tr><th>Day</th><th>Document</th><th></th></tr></thead><tbody>{hist}</tbody></table>"""
    return page(f"{d['num']} — {d['name']}", body)


# ═════════════════════════════ Bill of materials (full tree) ═════════════════════════════

SHADE = ' style="background:#f3f6f9;font-weight:600"'


def _bom_html(sku, qty, day, bom):
    import manufacturing as mfg
    conn = _get_conn()
    try:
        d = mfg.explode(conn, sku, qty, day, bom)
    finally:
        conn.close()
    m = lambda v: "—" if v is None else format(v, ",.2f")
    rows = "".join(
        f"<tr{SHADE if r['made'] and not r['phantom'] else ''}>"
        f"<td class=n>{r['level']}</td><td style='padding-left:{6 + (r['level'] - 1) * 18}px'>{'└ ' if r['level'] > 1 else ''}"
        f"{e(r['sku'])}</td><td>{e(r['name'])}</td><td class=n>{r['qty_per']:g}{' / ' + format(r['per'], 'g') if r['per'] != 1 else ''}</td>"
        f"<td class=n>{format(r['scrap'], 'g') if r['scrap'] else ''}</td><td class=n><b>{r['qty']:g}</b> {e(r['unit'] or '')}</td>"
        f"<td style='font-size:11px'>{e(mfg._kind(r))}</td><td class=n>{m(r['unit_cost'])}</td><td class=n>{m(r['cost'])}</td></tr>"
        for r in d["rows"]) or "<tr><td colspan=9>No component.</td></tr>"
    levels = max((r["level"] for r in d["rows"]), default=1)
    subs = sorted({r["sku"] for r in d["rows"] if r["made"] and not r["phantom"]})
    body = f"""<div class="top">
 <div><h1>Bill of materials {e(d['sku'])}</h1><div style="font-size:16px;"><b>{e(d['name'])}</b></div>
  <div style="margin-top:8px;"><b>Revision</b> {e(d['rev'])} &nbsp; <b>For</b> {d['qty']:g} {e(d['unit'] or '')}
  &nbsp; <b>On</b> {e(d['date'])}{' &nbsp; <b>Routing</b> rev ' + e(d['routing']['rev']) if d.get('routing') else ''}</div>
  <div>{levels} level{'s' if levels > 1 else ''}{' — sub-BOMs: ' + e(', '.join(subs)) if subs else ''}</div></div>
 <div class="box">Amounts in {e(d['cur'])}<br>Printed {date.today().isoformat()}</div>
</div>
<table style="font-size:12px;"><thead><tr><th class=n>Lvl</th><th>Component</th><th>Description</th><th class=n>Qty per</th>
<th class=n>Scrap %</th><th class=n>Needed</th><th>Kind</th><th class=n>Unit cost</th><th class=n>Cost</th></tr></thead>
<tbody>{rows}</tbody></table>
<table style="max-width:360px;margin:12px 0 0 auto;font-size:12px;">
<tr><td>Materials</td><td class=n>{m(d['material_cost'])}</td></tr><tr><td>Machine time</td><td class=n>{m(d['machine_cost'])}</td></tr>
<tr><td>Labour</td><td class=n>{m(d['labour_cost'])}</td></tr>
<tr class=tot><td>Total for {d['qty']:g} {e(d['unit'] or '')}</td><td class=n>{m(d['total_cost'])}</td></tr>
<tr><td><b>Per unit</b></td><td class=n><b>{m(d['unit_cost'])}</b></td></tr></table>
{('<div class="notes">' + '<br>'.join(e(x) for x in d['problems']) + '</div>') if d['problems'] else ''}
<div class="notes" style="font-size:11px;color:#556;">Shaded rows are made parts: their own bill of materials is opened just below them (indented). Bought components at landed cost; made ones at their own materials, machine time and labour.</div>"""
    return d, page(f"BOM {d['sku']} rev {d['rev']}", body)


@router.get("/print/bom")
def print_bom(sku: str, qty: float = 1, day: Optional[str] = None, bom: Optional[int] = None):
    if qty <= 0:
        raise HTTPException(400, "The quantity has to be above zero")
    return _bom_html(sku, qty, day, bom)[1]


@router.get("/api/boms/explode/pdf")
def bom_pdf(sku: str, qty: float = 1, day: Optional[str] = None, bom: Optional[int] = None):
    """The same page as /print/bom, printed to a PDF file by the server."""
    import re
    import pdf
    from fastapi.responses import Response
    if qty <= 0:
        raise HTTPException(400, "The quantity has to be above zero")
    d, html = _bom_html(sku, qty, day, bom)
    data, ext = pdf.render(html.body.decode("utf-8"))
    safe = re.sub(r"[^A-Za-z0-9_-]+", "", d["sku"]) or "bom"
    return Response(content=data, media_type="application/pdf" if ext == "pdf" else "text/html",
                    headers={"Content-Disposition": f'attachment; filename="BOM-{safe}-rev{d["rev"]}.{ext}"'})


# ═════════════════════════════ Equipment rental follow-up ═════════════════════════════

@router.get("/print/rental/{num}")
def print_rental(num: str):
    """The rental on one page: booked vs kept, the cost, who used it and how it was shared — the proof
    behind the cost each MO carries."""
    import rental
    conn = _get_conn()
    try:
        d = rental._full(conn, rental._find(conn, num))
        rsn = conn.execute("SELECT name FROM cod WHERE dom = 'rnt.rsn' AND code = ?", (d["reason"],)).fetchone() \
            if d.get("reason") else None
    finally:
        conn.close()
    m = lambda v: "—" if v is None else format(v, ",.2f")
    rows = "".join(
        f"<tr><td>{e(u['num'])}</td><td>{e(u['msku'] or '')}</td><td class=n>{u['hours']:g}</td><td class=n>{u['share']:g}%</td>"
        f"<td class=n>{m(u['base'])}</td><td class=n>{m(u['ext'])}</td><td class=n>{m(u['fee'])}</td>"
        f"<td class=n><b>{m(u['total'])}</b></td><td class=n>{m(u['mach'])}</td><td class=n>{m(u['adj'])}</td></tr>"
        for u in d["usage"]) or "<tr><td colspan=10>Nothing reported on it.</td></tr>"
    lines = "".join(
        f"<tr><td>{e(l['po'])} / {l['line']}</td><td>{e(l['fee'])}</td><td>{e(l['txt'] or '')}</td>"
        f"<td class=n>{l['qty']:g}</td><td class=n>{m(l['amount'])}</td><td>{e(l['mo_num'] or '')}</td></tr>"
        for l in d["lines"])
    state = {"BOOKED": "Booked", "RETURNED": "Returned — to settle", "SETTLED": "Settled", "CANCELLED": "Cancelled"}[d["stat"]]
    why = ""
    if d["extra_days"]:
        who = {"MO": f"charged to {d.get('reason_mo') or '?'}", "ALL": "shared by hours", "SUP": "claimed from the rental company"}
        why = (f"<div class='notes'><b>Kept {d['extra_days']} day(s) longer than booked</b> — reason: "
               f"{e(rsn['name'] if rsn else (d.get('reason') or 'not given yet'))} ({who.get(d.get('reason_rule'), '')})"
               + (f"<br>Proposed: {e(d['proposal']['why'])}" if d.get("proposal") and d["stat"] != "SETTLED" else "")
               + (f"<br>{e(d['xnote'])}" if d.get("xnote") else "") + "</div>")
    body = f"""<div class="top">
 <div><h1>Equipment rental {e(d['num'])}</h1><div style="font-size:16px;"><b>{e(d['ccn_code'])} {e(d['ccn_name'])}</b>
  from {e(d['sup_code'])} {e(d['sup_name'])}</div>
  <div style="margin-top:8px;"><b>Status</b> {state} &nbsp; <b>PO</b> {e(d.get('po_num') or '')} &nbsp; <b>Plant</b> {e(d['loc_full'])}
  {(' &nbsp; <b>Department</b> ' + e(d['dep_code'])) if d.get('dep_code') else ''}</div>
  <div><b>Booked</b> {e(d['dfrom'])} → {e(d['dbook'])} ({d['booked_days']} days) &nbsp; <b>Kept</b>
  {e(d['dfrom'])} → {e(d.get('dret') or d['dto'])} ({d.get('kept_days') or d['current_days']} days) &nbsp;
  {d['hday']:g} h a day at {m(d['drate'])} a day</div></div>
 <div class="box">Amounts in {e(d['cur'])}<br>Printed {date.today().isoformat()}</div>
</div>
<table style="max-width:520px;margin-bottom:14px;font-size:12px;">
<tr><td>Booked days</td><td class=n>{m(d['base'])}</td></tr><tr><td>Extra days</td><td class=n>{m(d['ext'])}</td></tr>
<tr><td>Incident fees</td><td class=n>{m(d['fees_total'])}</td></tr><tr class=tot><td>Total</td><td class=n>{m(d['total'])}</td></tr>
<tr><td>Hours available / used</td><td class=n>{d['hours_avail']:g} / {d['hours_used']:g}
 ({'—' if d['utilisation'] is None else format(d['utilisation'], 'g') + ' %'})</td></tr>
<tr><td>Idle (paid, not used)</td><td class=n>{d['idle_hours']:g} h — {m(d['idle_cost'])}</td></tr>
<tr><td>Real cost per hour used (planned {m(d['planned_per_hour'])})</td><td class=n>{m(d['per_hour'])}</td></tr>
{f"<tr><td>Claimed from the rental company</td><td class=n>{m(d['to_claim'])}</td></tr>" if d['to_claim'] else ''}
{f"<tr><td>Not charged to any MO</td><td class=n>{m(d['unallocated'])}</td></tr>" if d['unallocated'] else ''}
</table>
{why}
<h3 style="margin:14px 0 4px;">Who used it and what they carry{'' if d['stat'] == 'SETTLED' else ' (preview — not settled yet)'}</h3>
<table style="font-size:12px;"><thead><tr><th>MO</th><th>Part</th><th class=n>Hours</th><th class=n>Share</th>
<th class=n>Booked days</th><th class=n>Extra days</th><th class=n>Fees</th><th class=n>Total</th>
<th class=n>Already on the MO</th><th class=n>Correction</th></tr></thead><tbody>{rows}</tbody></table>
<h3 style="margin:14px 0 4px;">What the rental company invoices (PO lines)</h3>
<table style="font-size:12px;"><thead><tr><th>PO / line</th><th>Fee</th><th>Description</th><th class=n>Qty</th>
<th class=n>Amount</th><th>Charged to</th></tr></thead><tbody>{lines}</tbody></table>
<div class="notes" style="font-size:11px;color:#556;">Booked days are shared by the hours each MO used; extra days by the
reason of the extension; incident fees go to the MO where they happened. "Already on the MO" is what its reports booked
at the planned rate; the correction brings each MO to its share.</div>"""
    return page(f"{d['num']} — {d['ccn_code']}", body, watermark=None if d["stat"] != "CANCELLED" else "CANCELLED")


# ═════════════════════════════ Project sheet ═════════════════════════════

@router.get("/print/project/{num}")
def print_project(num: str):
    """The project on one page for a meeting: figures, then every line that counts."""
    import projects
    conn = _get_conn()
    try:
        d = projects._full(conn, projects.find(conn, num)["id"])
    finally:
        conn.close()
    t, cur = d["totals"], d["cur"]
    m = lambda v: "—" if v is None else format(v, ",.2f")
    n = lambda v: format(v, ",.2f") if v else ""
    kpis = [("Budget", t["budget"], f"+ {m(t['pipeline'])} not won yet" if t["pipeline"] else ""),
            ("Estimated cost", t["estimate"], f"margin {m(t['est_margin'])}" if t["est_margin"] is not None else "not set"),
            ("Actual", t["actual"], ""), ("Committed", t["committed"], "ordered / planned, not used yet"),
            ("Forecast cost", t["forecast"], f"{m(t['drift'])} over the estimate" if (t["drift"] or 0) > 0.005 else ""),
            ("Forecast margin", t["margin"], f"{t['margin_pct']}%" if t["margin_pct"] is not None else ""),
            ("Invoiced", t["invoiced"], f"{m(t['to_invoice'])} still to invoice")]
    kp = "".join(f"<td><div style='font-size:11px;color:#556'>{e(k)}</div><b style='font-size:16px'>{m(v)}</b>"
                 f"<div style='font-size:11px;color:#556'>{e(s)}</div></td>" for k, v, s in kpis)
    rows = "".join(
        f"<tr><td>{e(r['kind'])}</td><td>{e(r['doc'])}</td><td class=n>{r['line'] if r['line'] is not None else ''}</td>"
        f"<td>{e(r['what'])}</td><td class=n>{n(r['budget'])}</td><td class=n>{n(r['actual'])}</td>"
        f"<td class=n>{n(r['committed'])}</td><td class=n>{n(r['pipeline'])}</td><td class=n style='color:#667'>{n(r['ordered'])}</td>"
        f"<td class=n>{n(r['invoiced'])}</td><td style='font-size:11px'>{e(r['note'] or '')}</td></tr>"
        for r in d.get("rows") or []) or "<tr><td colspan=11>Nothing on this project yet.</td></tr>"
    body = f"""<div class="top">
 <div><h1>Project {e(d['num'])}</h1><div style="font-size:16px;"><b>{e(d['name'])}</b></div>
  <div style="margin-top:8px;"><b>Status</b> {e(d['stat'])}
  {' &nbsp; <b>Customer</b> ' + e(d['trd_code']) + ' ' + e(d.get('trd_name') or '') if d.get('trd_code') else ''}</div>
  <div>{'<b>Start</b> ' + e(d['dstart']) if d.get('dstart') else ''} {' &nbsp; <b>End</b> ' + e(d['dend']) if d.get('dend') else ''}</div>
  {('<div style="margin-top:6px;">' + e(d['note']) + '</div>') if d.get('note') else ''}</div>
 <div class="box">Amounts in {e(cur)}<br>Printed {date.today().isoformat()}</div>
</div>
<table style="margin-bottom:18px;"><tr>{kp}</tr></table>
<table style="font-size:12px;"><thead><tr><th>What</th><th>Document</th><th class=n>Line</th><th>Description</th><th class=n>Budget</th>
<th class=n>Actual</th><th class=n>Committed</th><th class=n>Pipeline</th><th class=n>Ordered (info)</th><th class=n>Invoiced</th><th>Note</th></tr></thead>
<tbody>{rows}</tbody>
<tfoot><tr class=tot><td colspan=4>Total</td><td class=n>{n(t['budget'])}</td><td class=n>{n(t['actual'])}</td><td class=n>{n(t['committed'])}</td>
<td class=n>{n(t['pipeline'])}</td><td></td><td class=n>{n(t['invoiced'])}</td><td></td></tr></tfoot></table>
<div class="notes" style="font-size:11px;color:#556;">Each cost is counted once, where it is consumed. Forecast = actual + the bigger of
what is still committed and what is left of the estimate. “Ordered (info)” is a global purchase order: the manufacturing order
counts what it uses, the rest stays in stock — not in the totals.</div>"""
    return page(f"{d['num']} — {d['name']}", body)


# ═════════════════════════════ Customer invoice / credit note ═════════════════════════════

@router.get("/print/invoice/{inh_id}")
def print_invoice(inh_id: int):
    import billing
    conn = _get_conn()
    try:
        d = billing.full(conn, inh_id)
        sym = currency.symbol_of(conn, d["cur"])
        credit = d["type"] == "CC"
        fr = Frame(conn, d["type"], d["own_code"], d["trd_code"], "Credit note" if credit else "Invoice", d["num"])
        pay = []
        c = fr.party
        if c and c["pmet"]:
            r = conn.execute("SELECT name FROM cod WHERE dom = 'trd.pmet' AND code = ?", (c["pmet"],)).fetchone()
            pay.append(r[0] if r else c["pmet"])
        if c and c["pter"]:
            r = conn.execute("SELECT name FROM cod WHERE dom = 'trd.pter' AND code = ?", (c["pter"],)).fetchone()
            pay.append(r[0] if r else c["pter"])
        if c and c["escd"]:
            pay.append(f"{c['escd']:g}% discount for early payment")
        kinfo = {}
        for so_id in {l["so_id"] for l in d["lines"] if l.get("kit")}:
            kinfo.update(kits.info_for_order(conn, so_id))
    finally:
        conn.close()
    rows = []
    multi = "," in (d.get("dl_nums") or "") or "," in (d.get("so_num") or "")
    several = lambda l: (f' <span style="color:#777;">· {e(l["dl_num"] or l["so_num"] or "")}</span>'
                         if multi and (l.get("dl_num") or l.get("so_num")) else "")
    for kind, *x in kits.print_plan(d["lines"], kinfo):
        if kind != "line":
            rows.append(_kit_row(sym, kind, x))
            continue
        l = x[0]
        if l["ltyp"] == "D":
            rows.append(f'<tr><td>{l["line"]}</td><td colspan=6>{e(l["txt"] or "Discount")}</td>'
                        f'<td class=n>{money(sym, l["amount"])}</td></tr>')
            continue
        disc = (str(round(l["disc"], 2)).rstrip("0").rstrip(".") + "%") if l["disc"] else ""
        rows.append(
            f'<tr><td>{l["line"]}</td><td>{e(l["sku"] or "")}</td><td>{e(l["txt"])}{several(l)}</td>'
            f'<td class=n>{l["qty"]:g} {e(l["uni"] or "")}</td><td class=n>{money(sym, l["price"] or 0)}</td>'
            f'<td class=n>{disc}</td><td class=n>{(l["vrat"] or 0):g}%</td><td class=n>{money(sym, l["amount"])}</td></tr>')
    vat_note = {"EU": "Reverse charge — VAT to be accounted for by the customer (Article 196, Directive 2006/112/EC).",
                "EXP": "Export outside the EU — zero-rated."}.get(d["vreg"], "")
    refs = []
    if d.get("so_num"):
        refs.append(f"<b>Order{'s' if ',' in d['so_num'] else ''}</b> {e(d['so_num'])}")
    if d.get("dl_nums"):
        refs.append(f"<b>Deliver{'ies' if ',' in d['dl_nums'] else 'y'}</b> {e(d['dl_nums'])}")
    if d.get("ref"):
        refs.append(f"<b>Your ref</b> {e(d['ref'])}")
    if d.get("src_num"):
        refs.append(f"<b>Cancels invoice</b> {e(d['src_num'])}")
    if d.get("rmv_num"):
        refs.append(f"<b>Return</b> {e(d['rmv_num'])}")
    body = f"""<div class="top">
 <div>{fr.header()}
  <div style="margin-top:8px;"><b>Date</b> {e(d['ddoc'])}{f" &nbsp; <b>Due</b> {e(d['ddue'])}" if d.get('ddue') else ''}</div>
  <div style="margin-top:4px;">{' &nbsp; '.join(refs)}</div>
  {f'<div style="margin-top:4px;"><b>Payment</b> {e(" · ".join(pay))}</div>' if pay and not credit else ''}</div>
 {fr.party_box("Customer", f"<br><b>Currency</b> {e(d['cur'])}")}
</div>
{fr.above()}
<table><thead><tr><th>#</th><th>Ref</th><th>Description</th><th class=n>Qty</th><th class=n>Unit price</th>
<th class=n>Disc.</th><th class=n>VAT</th><th class=n>Amount</th></tr></thead>
<tbody>{''.join(rows)}</tbody></table>
{vat_block(sym, d)}
{f'<div class="notes">{e(vat_note)}</div>' if vat_note else ''}
{f'<div class="notes">{e(d["note"])}</div>' if d.get("note") else ''}
{fr.below(invoice=not credit)}"""
    return page(f"{d['num']} — {d['trd_name']}", body,
                footer=fr.footer("Amount credited to your account." if credit else
                                 f"Payment due by {e(d.get('ddue') or '')}. Prices excluding VAT unless stated."))
