"""Freyja — document numbers.

The id of a document is a technical key nobody should ever see. The number is
what people say out loud, and every client wants their own format, so the
prefix, the date part and the width all live in the seq table rather than in
the code:  PO26-0001 (YY) or PO2609-0001 (YYMM). The counter starts again
whenever the date part changes.

Its own module because every document-creating module needs it and main.py
imports them, so it cannot live there without an import loop.
"""
from datetime import date

# Which documents get a number, and how they are numbered out of the box.
#   doc, name, prefix, date pattern, width
SEQ_SEEDS = [
    ("QO", "Quotation", "QO", "YY", 4),
    ("SO", "Sales order", "SO", "YY", 4),
    ("PO", "Purchase order", "PO", "YY", 4),
    ("MO", "Manufacturing order", "MO", "YY", 4),
    ("MI", "Material issue", "MI", "YY", 4),
    ("MR", "Production receipt", "MR", "YY", 4),
    ("RS", "Receipt from supplier", "RS", "YY", 4),
    ("RT", "Return to supplier", "RT", "YY", 4),
    ("DC", "Delivery to customer", "DL", "YY", 4),
    ("RC", "Return from customer", "RC", "YY", 4),
    ("AI", "Adjustment in", "AI", "YY", 4),
    ("AO", "Adjustment out", "AO", "YY", 4),
    ("TR", "Transfer", "TR", "YY", 4),
    ("OB", "Opening balance", "OB", "", 4),
    ("SI", "Supplier invoice", "SI", "YY", 4),
    ("EI", "Invoice to receive", "EI", "YY", 4),
    ("CI", "Cost invoice", "CI", "YY", 4),
    ("CU", "Customer invoice", "CU", "YY", 4),
    ("CN", "Credit note", "CN", "YY", 4),
    ("CC", "Customer credit note", "CC", "YY", 4),
    ("IC", "Stock count", "IC", "YY", 4),
    ("PK", "Picking list", "PK", "YY", 4),
    ("PR", "Project", "PR", "YY", 5),
    ("IV", "Intervention", "IV", "YY", 4),
    ("RN", "Equipment rental", "RN", "YY", 4),
    ("WJ", "Workshop job", "WJ", "YY", 4),
    ("WC", "Warranty claim", "WC", "YY", 4),
    ("JE", "Journal entry", "JE", "YY", 6),
    ("EX", "Accounting export", "EX", "YY", 4),
    # third party codes: customers and prospects / suppliers, subcontractors and carriers
    ("TC", "Customer code", "CU", "", 5),
    ("TS", "Supplier code", "SU", "", 5),
]


def _date_key(dpat: str) -> str:
    if dpat == "YY":
        return date.today().strftime("%y")
    if dpat == "YYMM":
        return date.today().strftime("%y%m")
    return ""


def next_number(conn, doc: str) -> str:
    """The next document number for this kind of document, formatted to the
    client's own pattern. The counter starts again whenever the date part
    changes, so PO26-0413 becomes PO27-0001 in January."""
    r = conn.execute("SELECT * FROM seq WHERE doc = ?", (doc,)).fetchone()
    if not r:
        conn.execute("INSERT INTO seq (doc, name, pref, dpat, wid) VALUES (?, ?, ?, 'YY', 4)",
                     (doc, doc, doc))
        r = conn.execute("SELECT * FROM seq WHERE doc = ?", (doc,)).fetchone()
    dkey = _date_key(r["dpat"])
    nxt = 1 if dkey != r["dkey"] else r["nxt"]
    num, nxt = _free(conn, doc, r, dkey, nxt)
    conn.execute("UPDATE seq SET dkey = ?, nxt = ? WHERE doc = ?", (dkey, nxt + 1, doc))
    return num


def _free(conn, doc, r, dkey, nxt):
    # A number already in use (someone wound the counter back in Parameters)
    # is skipped rather than blowing up the document being saved.
    table, col = {"QO": ("orh", "num"), "SO": ("orh", "num"), "PO": ("orh", "num"), "MO": ("orh", "num"),
                  "PK": ("orh", "num"),
                  "SI": ("inh", "num"), "EI": ("inh", "num"), "CI": ("inh", "num"), "CU": ("inh", "num"),
                  "CN": ("inh", "num"), "CC": ("inh", "num"), "IC": ("cnh", "num"),
                  "TC": ("trd", "code"), "TS": ("trd", "code"), "PR": ("prj", "num"), "WJ": ("wsj", "num"), "WC": ("wcl", "num")}.get(doc, ("mvh", "num"))
    for _ in range(1000):
        num = f"{r['pref']}{dkey}{r['sep']}{nxt:0{r['wid']}d}"
        if not conn.execute(f"SELECT 1 FROM {table} WHERE {col} = ?", (num,)).fetchone():
            break
        nxt += 1
    return num, nxt


def peek(conn, doc: str) -> str:
    """The number the next document would get — nothing is used up, so a
    form opened and never saved does not burn a number."""
    r = conn.execute("SELECT * FROM seq WHERE doc = ?", (doc,)).fetchone()
    if not r:
        return None
    dkey = _date_key(r["dpat"])
    return _free(conn, doc, r, dkey, 1 if dkey != r["dkey"] else r["nxt"])[0]


def _bootstrap_sequences(conn):
    for doc, name, pref, dpat, wid in SEQ_SEEDS:
        conn.execute("INSERT OR IGNORE INTO seq (doc, name, pref, dpat, wid) VALUES (?, ?, ?, ?, ?)",
                     (doc, name, pref, dpat, wid))


def _backfill_numbers(conn):
    """Documents created before numbering existed get one from their id, so
    nothing is left blank and the counter carries on above them."""
    for table, typecol in (("orh", "type"), ("mvh", "type"), ("inh", "type")):
        rows = conn.execute(f"SELECT id, {typecol} AS t FROM {table} WHERE num IS NULL ORDER BY id").fetchall()
        for r in rows:
            conn.execute(f"UPDATE {table} SET num = ? WHERE id = ?", (next_number(conn, r["t"]), r["id"]))


