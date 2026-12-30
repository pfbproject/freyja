"""Freyja — the full record of a third party, described once.

Every field beyond the basics lives in the lists below: its column, its label,
its kind, the tab it shows on. The upgrade adds the columns from here, the API
checks values from here, the screen draws itself from here and the Excel import
reads its template from here — so a new field is one line, not five changes.

Kinds
  text / long      free text (long = several lines)
  int / num / pct  numbers (pct = 0..100)
  mail             an email address
  iban / bic       bank details, checked (IBAN checksum)
  code             one code of a code list (Parameters > Codes), dom = the list
  cur              a currency (Parameters > General > Currencies)
  usr              a user (salesperson)
  trd              another third party with a role (e.g. the default carrier)
  date             YYYY-MM-DD
  bool             0 / 1
  docs             several document codes, e.g. "PO,CU" (contacts: what they receive)
"""
import re
from calendar import monthrange
from datetime import date, timedelta

from fastapi import HTTPException

# ─────────────────────────── third party (trd) ───────────────────────────
#  key, label, kind, tab, extra
#  tabs: ID identity · PAY payment · SAL sales · PUR purchasing · EIN e-invoicing
#        OWN own company (documents) · NOTE notes
TRD_FIELDS = [
    ("lnam", "Legal name", "text", "ID", {"help": "As registered — printed on documents when set"}),
    ("lfrm", "Legal form", "code", "ID", {"dom": "trd.lfrm"}),
    ("creg", "Company number", "text", "ID", {"help": "CRO (IE), SIREN / SIRET (FR), BCE / KBO (BE)…"}),
    ("ctry", "Country", "code", "ID", {"dom": "ctry"}),
    ("lang", "Language", "code", "ID", {"dom": "lang", "help": "Documents are printed and emailed in it"}),
    ("phon", "Phone", "text", "ID", {}),
    ("web", "Website", "text", "ID", {}),
    ("eori", "EORI number", "text", "ID", {"help": "Customs, outside the EU"}),
    ("seg", "Segment", "code", "ID", {"dom": "trd.seg"}),

    ("pmet", "Payment method", "code", "PAY", {"dom": "trd.pmet"}),
    ("pter", "Payment terms", "code", "PAY", {"dom": "trd.pter", "help": "Works out the due date of invoices"}),
    ("escd", "Early payment discount %", "pct", "PAY", {}),
    ("crlm", "Credit limit", "num", "PAY", {"help": "Customer, in their currency — shown next to the status"}),
    ("iban", "IBAN", "iban", "PAY", {}),
    ("bic", "BIC", "bic", "PAY", {}),
    ("bank", "Bank", "text", "PAY", {}),

    ("slsp", "Salesperson", "usr", "SAL", {}),
    ("dcur", "Default currency", "cur", "SAL", {"help": "Proposed on new documents"}),
    ("scar", "Default carrier", "trd", "SAL", {"role": "T"}),

    ("acct", "Our account no. with them", "text", "PUR", {"help": "Printed on purchase orders"}),
    ("inco", "Incoterm", "code", "PUR", {"dom": "trd.inco"}),
    ("incp", "Incoterm place", "text", "PUR", {}),
    ("pcar", "Carrier we use", "trd", "PUR", {"role": "T"}),
    ("elead", "Emergency lead time (days)", "int", "PUR", {"help": "Emergency orders (a customer waiting) — empty = the "
                                                                  "normal lead time"}),
    ("esur", "Emergency surcharge %", "pct", "PUR", {"help": "Added to the price on emergency orders"}),

    ("einv", "Invoices sent by", "code", "EIN", {"dom": "trd.einv"}),
    ("peid", "Peppol ID", "text", "EIN", {"help": "Belgium: e.g. 0208:0123456789"}),
    ("erou", "Routing code (FR)", "text", "EIN", {"help": "French e-invoicing: their routing / service code"}),
    ("epdp", "E-invoicing platform", "text", "EIN", {"help": "French reform: the platform (PDP) they use"}),

    ("capi", "Share capital", "text", "OWN", {"help": "Own company — legal mention on documents"}),
    ("lpen", "Late payment mention", "long", "OWN", {"help": "Own company — printed on invoices (penalties, fixed fee…)"}),
    ("flsd", "Lost sales count as demand", "bool", "OWN", {"help": "Own company — lost sales (reasons numbered 1) "
                                                                   "are added to the usage (DDMRP ADU) of its warehouses"}),

    ("note", "Notes", "long", "NOTE", {}),
]
# Fields of the third party that existed before this list (their own columns and
# API fields) but are shown in the tabs too: (key, label, kind, tab, extra, after)
CORE_FIELDS = [
    ("vatn", "VAT number", "text", "ID", {"help": "Required for EU reverse charge"}, "creg"),
    ("vreg", "VAT regime", "code", "ID", {"dom": "trd.vreg", "help": "Proposed from the country: same as ours = "
                                           "domestic, EU = reverse charge, elsewhere = export"}, "ctry"),
    ("disc", "Discount %", "pct", "SAL", {"help": "Put on every sales line"}, None),
    ("lead", "Lead time (days)", "int", "PUR", {"help": "Default for new purchase orders"}, None),
    ("coef", "Landed cost coefficient", "num", "PUR", {"help": "1.08 = +8% freight, customs… on the price"}, "lead"),
    ("minv", "Minimum order value", "num", "PUR", {"help": "In their currency — empty = none"}, "coef"),
    ("cmon", "Coefficient window (months)", "int", "PUR", {"help": "Empty = the general setting"}, "minv"),
]

EU = {"AT", "BE", "BG", "HR", "CY", "CZ", "DK", "EE", "FI", "FR", "DE", "GR", "HU", "IE", "IT", "LV", "LT", "LU",
      "MT", "NL", "PL", "PT", "RO", "SK", "SI", "ES", "SE"}


def propose_vreg(conn, ctry):
    """VAT regime a third party in this country should have, seen from our own
    company's country: DOM same country, EU another EU country, EXP elsewhere.
    None when we cannot tell (no country on either side)."""
    if not ctry:
        return None
    r = conn.execute("SELECT ctry FROM trd WHERE instr(role, 'O') > 0 AND ctry IS NOT NULL ORDER BY id LIMIT 1").fetchone()
    ours = r[0] if r else None
    if not ours:
        return None
    if ctry == ours:
        return "DOM"
    return "EU" if ctry in EU and ours in EU else "EXP"


def ensure_term(conn, days: int) -> str:
    """The payment terms code for 'n days net', created if missing (N30…)."""
    days = int(days)
    r = conn.execute("SELECT code FROM cod WHERE dom = 'trd.pter' AND num = ? AND UPPER(COALESCE(ref, 'NET')) = 'NET' "
                     "ORDER BY code LIMIT 1", (days,)).fetchone()
    if r:
        return r[0]
    code = f"N{days}"
    conn.execute("INSERT OR IGNORE INTO cod (dom, code, name, sort, flog, num, ref) VALUES ('trd.pter', ?, ?, ?, 0, ?, 'NET')",
                 (code, f"{days} days net" if days else "On receipt", 50 + days, days))
    return code


TRD_TABS = [("ID", "Identity"), ("PAY", "Payment"), ("SAL", "Sales"), ("PUR", "Purchasing"),
            ("EIN", "E-invoicing"), ("OWN", "Own company"), ("NOTE", "Notes")]

# ─────────────────────────── location address (loc) ───────────────────────────
LOC_FIELDS = [
    ("adr1", "Address", "text", "ADR", {}),
    ("adr2", "Address 2", "text", "ADR", {}),
    ("zip", "Postcode", "text", "ADR", {}),
    ("city", "City", "text", "ADR", {}),
    ("ctry", "Country", "code", "ADR", {"dom": "ctry"}),
    ("phon", "Phone", "text", "ADR", {}),
    ("dins", "Delivery instructions", "long", "ADR", {"help": "Opening hours, access, call before delivery…"}),
    ("fdef", "Default of its type", "bool", "ADR", {"help": "The ship-to / bill-to… used when none is picked"}),
]

# ─────────────────────────── contacts (ctc) ───────────────────────────
CTC_FIELDS = [
    ("name", "Name", "text", "C", {"req": True}),
    ("job", "Job title", "text", "C", {}),
    ("role", "Role", "code", "C", {"dom": "ctc.role"}),
    ("mail", "Email", "mail", "C", {}),
    ("phon", "Phone", "text", "C", {}),
    ("mobi", "Mobile", "text", "C", {}),
    ("lang", "Language", "code", "C", {"dom": "lang"}),
    ("docs", "Receives", "docs", "C", {"dom": "ctc.doc", "help": "The documents emailed to this person"}),
    ("fdef", "Main contact", "bool", "C", {}),
    ("fact", "Active", "bool", "C", {}),
    ("gbas", "GDPR basis", "code", "C", {"dom": "ctc.gbas"}),
    ("dlst", "Last contact", "date", "C", {"help": "When data can be removed is judged from it"}),
    ("note", "Notes", "long", "C", {}),
]

SQL_TYPE = {"text": "TEXT", "long": "TEXT", "mail": "TEXT", "iban": "TEXT", "bic": "TEXT", "code": "TEXT",
            "cur": "TEXT", "date": "TEXT", "docs": "TEXT", "int": "INTEGER", "usr": "INTEGER", "trd": "INTEGER",
            "num": "REAL", "pct": "REAL", "bool": "INTEGER"}


def upgrade_columns():
    """(table, column, ddl) for upgrade.UPGRADE_COLUMNS."""
    out = [("trd", k, SQL_TYPE[kind]) for k, _, kind, _, _ in TRD_FIELDS]
    out += [("loc", k, SQL_TYPE[kind]) for k, _, kind, _, _ in LOC_FIELDS]
    out.append(("trd", "logo", "TEXT"))          # own company: image (data URI), Parameters > Documents
    return out


# ─────────────────────────── code lists ───────────────────────────
# Domains (cod.dom rows): dom, name, description, sort
CODE_DOMAINS = [
    ("ctry", "Countries", "ISO country codes — third parties and addresses", 40),
    ("lang", "Languages", "Languages documents can be printed in", 41),
    ("trd.lfrm", "Legal forms", "Ltd, SAS, SRL… (Text = country)", 42),
    ("trd.seg", "Segments", "How customers / suppliers are grouped", 43),
    ("trd.pmet", "Payment methods", "Transfer, direct debit, card…", 44),
    ("trd.pter", "Payment terms", "Number = days · Text = rule NET (date + days), EOMA (date + days, then end "
                                  "of month), EOMB (end of month, then + days), ADV (in advance)", 45),
    ("trd.inco", "Incoterms", "Incoterms 2020", 46),
    ("trd.einv", "Invoice channels", "How invoices reach the customer", 47),
    ("ctc.role", "Contact roles", "Buyer, accounts, logistics…", 48),
    ("ctc.doc", "Documents sent", "Documents a contact can receive by email", 49),
    ("ctc.gbas", "GDPR bases", "Why a contact's personal data is kept", 50),
    ("par.spc", "Specs", "What parts are compared on (Parts > Specs): rim depth, brake, axle… Put the unit in the name", 51),
]

# Codes: dom, code, name, description, sort, num, ref
CODE_SEEDS = [
    *[("par.spc", c, n, None, i, None, None) for i, (c, n) in enumerate([
        ("DIAM", "Diameter (mm)"), ("WIDTH", "Width (mm)"), ("LENGTH", "Length (mm)"), ("WEIGHT", "Weight (kg)")], start=1)],
    *[("ctry", c, n, None, i, None, None) for i, (c, n) in enumerate([
        ("IE", "Ireland"), ("FR", "France"), ("BE", "Belgium"), ("GB", "United Kingdom"), ("NL", "Netherlands"),
        ("LU", "Luxembourg"), ("DE", "Germany"), ("ES", "Spain"), ("PT", "Portugal"), ("IT", "Italy"),
        ("CH", "Switzerland"), ("AT", "Austria"), ("DK", "Denmark"), ("SE", "Sweden"), ("NO", "Norway"),
        ("FI", "Finland"), ("PL", "Poland"), ("CZ", "Czechia"), ("GR", "Greece"), ("US", "United States"),
        ("CA", "Canada"), ("CN", "China"), ("JP", "Japan"), ("IN", "India"), ("TR", "Türkiye"),
        ("MA", "Morocco"), ("AE", "United Arab Emirates"), ("AU", "Australia"), ("ZA", "South Africa"),
        ("BR", "Brazil")], start=1)],
    *[("lang", c, n, None, i, None, None) for i, (c, n) in enumerate([
        ("EN", "English"), ("FR", "Français"), ("NL", "Nederlands"), ("DE", "Deutsch"),
        ("ES", "Español"), ("IT", "Italiano")], start=1)],
    *[("trd.lfrm", c, n, None, i, None, cty) for i, (c, n, cty) in enumerate([
        ("LTD", "Private company limited by shares (Ltd)", "IE"), ("DAC", "Designated activity company (DAC)", "IE"),
        ("PLC", "Public limited company (PLC)", "IE"), ("ST", "Sole trader", "IE"),
        ("SARL", "SARL", "FR"), ("SAS", "SAS", "FR"), ("SASU", "SASU", "FR"), ("SA", "SA", "FR"),
        ("EURL", "EURL", "FR"), ("EI", "Entreprise individuelle", "FR"),
        ("SRL", "SRL / BV", "BE"), ("SANV", "SA / NV", "BE")], start=1)],
    ("trd.seg", "TRADE", "Trade", "Garages, dealers, resellers", 1, None, None),
    ("trd.seg", "END", "End user", "Businesses using the parts themselves", 2, None, None),
    ("trd.seg", "RETAIL", "Retail", "Private customers", 3, None, None),
    ("trd.seg", "KEY", "Key account", None, 4, None, None),
    ("trd.pmet", "TR", "Bank transfer", None, 1, None, None),
    ("trd.pmet", "DD", "Direct debit (SEPA)", None, 2, None, None),
    ("trd.pmet", "CARD", "Card", None, 3, None, None),
    ("trd.pmet", "CHQ", "Cheque", None, 4, None, None),
    ("trd.pmet", "CASH", "Cash", None, 5, None, None),
    ("trd.pmet", "LCR", "LCR (lettre de change relevé)", "France", 6, None, None),
    ("trd.pter", "ADV", "Payment in advance", None, 1, 0, "ADV"),
    ("trd.pter", "REC", "On receipt", None, 2, 0, "NET"),
    ("trd.pter", "N15", "15 days net", None, 3, 15, "NET"),
    ("trd.pter", "N30", "30 days net", None, 4, 30, "NET"),
    ("trd.pter", "N45", "45 days net", None, 5, 45, "NET"),
    ("trd.pter", "N60", "60 days net", None, 6, 60, "NET"),
    ("trd.pter", "M30", "30 days end of month", "Date + 30 days, then the end of that month", 7, 30, "EOMA"),
    ("trd.pter", "M45", "45 days end of month", "Date + 45 days, then the end of that month (max. in France)",
     8, 45, "EOMA"),
    ("trd.pter", "EM30", "End of month + 30 days", "The end of the month, then 30 days", 9, 30, "EOMB"),
    *[("trd.inco", c, n, None, i, None, None) for i, (c, n) in enumerate([
        ("EXW", "Ex Works"), ("FCA", "Free Carrier"), ("CPT", "Carriage Paid To"),
        ("CIP", "Carriage and Insurance Paid To"), ("DAP", "Delivered at Place"),
        ("DPU", "Delivered at Place Unloaded"), ("DDP", "Delivered Duty Paid"), ("FAS", "Free Alongside Ship"),
        ("FOB", "Free on Board"), ("CFR", "Cost and Freight"), ("CIF", "Cost, Insurance and Freight")], start=1)],
    ("trd.einv", "PDF", "PDF by email", None, 1, None, None),
    ("trd.einv", "PEPPOL", "Peppol e-invoice", "Belgium: B2B invoices since 2026", 2, None, None),
    ("trd.einv", "PDP", "French e-invoicing platform", "French reform", 3, None, None),
    ("trd.einv", "PAPER", "Paper by post", None, 4, None, None),
    ("ctc.role", "BUY", "Buyer", None, 1, None, None),
    ("ctc.role", "ACC", "Accounts", None, 2, None, None),
    ("ctc.role", "LOG", "Logistics", None, 3, None, None),
    ("ctc.role", "SAL", "Sales", None, 4, None, None),
    ("ctc.role", "TEC", "Technical", None, 5, None, None),
    ("ctc.role", "MGT", "Management", None, 6, None, None),
    ("ctc.doc", "PO", "Purchase orders", None, 1, None, None),
    ("ctc.doc", "EI", "Invoices to receive", None, 2, None, None),
    ("ctc.doc", "QO", "Quotations", None, 3, None, None),
    ("ctc.doc", "SO", "Order confirmations", None, 4, None, None),
    ("ctc.doc", "DL", "Delivery notes", None, 5, None, None),
    ("ctc.doc", "CU", "Invoices and credit notes", None, 6, None, None),
    ("ctc.doc", "RM", "Payment reminders", None, 7, None, None),
    ("ctc.gbas", "CT", "Contract", "Needed to deal with their company", 1, None, None),
    ("ctc.gbas", "LI", "Legitimate interest", "Prospects, existing business relationship", 2, None, None),
    ("ctc.gbas", "CO", "Consent", "They agreed (e.g. newsletter)", 3, None, None),
    ("loc.type", "HO", "Head office", "Registered address — printed on documents", 0, None, None),
]

PTER_RULES = ("NET", "EOMA", "EOMB", "ADV")


# ─────────────────────────── checking values ───────────────────────────

def _iban_ok(v: str) -> bool:
    s = v.replace(" ", "").upper()
    if not re.fullmatch(r"[A-Z]{2}\d{2}[A-Z0-9]{10,30}", s):
        return False
    num = "".join(str(int(ch, 36)) for ch in s[4:] + s[:4])
    return int(num) % 97 == 1


def clean(conn, field, value, where=""):
    """Check and normalise one value against its field spec. Empty -> None."""
    key, label, kind, _, extra = field
    what = f"{where}{label}"
    if value is None or (isinstance(value, str) and not value.strip()):
        if extra.get("req"):
            raise HTTPException(400, f"{what} is required")
        return None
    if kind in ("text", "long"):
        return str(value).strip()
    if kind == "mail":
        v = str(value).strip()
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", v):
            raise HTTPException(400, f"{what}: '{v}' is not an email address")
        return v
    if kind == "iban":
        v = str(value).replace(" ", "").upper()
        if not _iban_ok(v):
            raise HTTPException(400, f"{what}: '{value}' is not a valid IBAN (checksum)")
        return v
    if kind == "bic":
        v = str(value).replace(" ", "").upper()
        if not re.fullmatch(r"[A-Z]{6}[A-Z0-9]{2}([A-Z0-9]{3})?", v):
            raise HTTPException(400, f"{what}: '{value}' is not a BIC (8 or 11 characters)")
        return v
    if kind in ("int", "num", "pct"):
        try:
            v = float(str(value).replace(",", "."))
        except ValueError:
            raise HTTPException(400, f"{what}: a number")
        if kind == "pct" and not 0 <= v <= 100:
            raise HTTPException(400, f"{what}: between 0 and 100")
        if v < 0:
            raise HTTPException(400, f"{what}: 0 or more")
        return int(v) if kind == "int" else v
    if kind == "bool":
        return 1 if str(value).strip().lower() in ("1", "true", "yes", "y", "x", "on") else 0
    if kind == "date":
        try:
            return date.fromisoformat(str(value).strip()[:10]).isoformat()
        except ValueError:
            raise HTTPException(400, f"{what}: a date YYYY-MM-DD")
    if kind == "code":
        v = str(value).strip().upper()
        if not conn.execute("SELECT 1 FROM cod WHERE dom = ? AND code = ? AND fact = 1", (extra["dom"], v)).fetchone():
            raise HTTPException(400, f"{what}: unknown code '{v}' (Parameters > Codes, list {extra['dom']})")
        return v
    if kind == "docs":
        codes = [c.strip().upper() for c in re.split(r"[,;\s]+", str(value)) if c.strip()]
        for c in codes:
            if not conn.execute("SELECT 1 FROM cod WHERE dom = ? AND code = ? AND fact = 1", (extra["dom"], c)).fetchone():
                raise HTTPException(400, f"{what}: unknown document '{c}'")
        return ",".join(dict.fromkeys(codes)) or None
    if kind == "cur":
        v = str(value).strip().upper()
        if not conn.execute("SELECT 1 FROM cur WHERE code = ?", (v,)).fetchone():
            raise HTTPException(400, f"{what}: unknown currency '{v}'")
        return v
    if kind == "usr":
        r = conn.execute("SELECT id FROM usr WHERE (code = ? COLLATE NOCASE OR id = ?) AND COALESCE(fprf, 0) = 0",
                         (str(value).strip(), value if isinstance(value, int) else -1)).fetchone()
        if not r:
            raise HTTPException(400, f"{what}: unknown user '{value}'")
        return r["id"]
    if kind == "trd":
        r = conn.execute("SELECT id, role FROM trd WHERE code = ? OR id = ?",
                         (str(value).strip(), value if isinstance(value, int) else -1)).fetchone()
        if not r:
            raise HTTPException(400, f"{what}: unknown third party '{value}'")
        if extra.get("role") and extra["role"] not in (r["role"] or ""):
            raise HTTPException(400, f"{what}: '{value}' does not have the right role")
        return r["id"]
    return value


def field(fields, key):
    return next((f for f in fields if f[0] == key), None)


def spec_json(conn, fields):
    """The field list for the screen, with the choices of each list filled in."""
    out = []
    for key, label, kind, tab, extra in fields:
        d = {"key": key, "label": label, "kind": kind, "tab": tab, "help": extra.get("help")}
        if kind in ("code", "docs"):
            d["options"] = [dict(r) for r in conn.execute(
                "SELECT code, name FROM cod WHERE dom = ? AND fact = 1 ORDER BY sort, code", (extra["dom"],))]
        elif kind == "cur":
            d["options"] = [{"code": r[0], "name": r[1]} for r in conn.execute("SELECT code, name FROM cur ORDER BY code")]
        elif kind == "usr":
            d["options"] = [{"code": r[0], "name": r[1]} for r in conn.execute(
                "SELECT id, code || ' — ' || COALESCE(name, '') || ' ' || COALESCE(surn, '') FROM usr "
                "WHERE COALESCE(fprf, 0) = 0 ORDER BY code")]
        elif kind == "trd":
            d["options"] = [{"code": r[0], "name": r[1]} for r in conn.execute(
                "SELECT id, code || ' — ' || name FROM trd WHERE instr(role, ?) > 0 AND fact = 1 ORDER BY name",
                (extra.get("role", ""),))]
        out.append(d)
    return out


# ─────────────────────────── payment terms -> due date ───────────────────────────

def _eom(d: date) -> date:
    return d.replace(day=monthrange(d.year, d.month)[1])


def due_date(conn, trd_id, ddoc) -> date:
    """Due date of an invoice dated ddoc for this third party: its payment
    terms code (rule + days) when set, else its payment days, else 30 days."""
    d = ddoc if isinstance(ddoc, date) else date.fromisoformat(str(ddoc)[:10])
    t = conn.execute("SELECT pter, pday FROM trd WHERE id = ?", (trd_id,)).fetchone()
    if t and t["pter"]:
        c = conn.execute("SELECT num, ref FROM cod WHERE dom = 'trd.pter' AND code = ?", (t["pter"],)).fetchone()
        if c:
            n, rule = int(c["num"] or 0), (c["ref"] or "NET").upper()
            if rule == "ADV":
                return d
            if rule == "EOMA":
                return _eom(d + timedelta(days=n))
            if rule == "EOMB":
                return _eom(d) + timedelta(days=n)
            return d + timedelta(days=n)
    return d + timedelta(days=t["pday"] if t and t["pday"] is not None else 30)
