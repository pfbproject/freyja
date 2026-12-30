"""Freyja — reports.

A report is a definition, not code: a data source, the columns to show, the
filters (some asked when the report is run), grouping with totals, and the
sort. The software turns it into one SQL query built only from whitelisted
names — nobody ever types SQL, which keeps the rule that users have no access
to the database, and keeps the permissions and the location restrictions.

    data source  = a fixed, named SELECT (SOURCES below) with its columns
    definition   = rpt.def (JSON): {cols, filters, group, aggs, sort, params}
    standard     = rpt.fstd = 1: shipped with the software, refreshed at every
                   start, read-only — copy it to adapt it

Permissions: RPT level 1 runs reports, 2 creates and edits their own, 3 edits
or deletes anyone's. On top of that, each source needs the level 1 of its own
area (stock -> PAR, sales -> SAL...), and a person tied to some locations only
sees rows of those locations.
"""
import json
import re
from datetime import date, timedelta
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel

import audit
import auth
import xlsx
from core import get_conn

router = APIRouter()

SCREEN_DEFAULT = 500          # lines shown on screen: cfg 'rpt.screen' (Parameters > General)
SCREEN_MAX = 20000            # a browser gets slow beyond this
EXCEL_MAX = 1048574           # an Excel sheet holds 1,048,576 rows: header + totals


def screen_limit(conn):
    r = conn.execute("SELECT val FROM cfg WHERE key = 'rpt.screen'").fetchone()
    try:
        n = int(r[0]) if r and r[0] else SCREEN_DEFAULT
    except ValueError:
        n = SCREEN_DEFAULT
    return max(1, min(n, SCREEN_MAX))


# ═════════════════════════════ Data sources ═════════════════════════════
# Column types: txt · qty (quantity) · amt (money) · num (other number) ·
# int (whole number) · dat (date) · dtm (date + time, UTC)

# Every stock effect of every movement, signed, with its value in the
# location currency: + into stock, - out. A transfer is an out at its source
# and an in at its destination. Landed cost corrections on the stock on hand
# (cva, no delivery) change the value, not the qty. Shared by "stock at a
# date" and the reconciliation, so the two can never disagree.
EFFECTS = """
    SELECT ml.sku,
           COALESCE(CASE WHEN m.type IN ('AI','AO','TR','OB','MI','MR') THEN m.trd END, h.own, m.trd) AS own,
           m.loc AS loc, m.ddoc,
           CASE WHEN m.type IN ('RS','RC','AI','OB','MR') THEN ml.qty ELSE -ml.qty END AS q,
           CASE WHEN m.type IN ('RS','RC','AI','OB','MR') THEN 1 ELSE -1 END * ml.qty * COALESCE(ml.val, 0) AS v
    FROM mvl ml JOIN mvh m ON m.id = ml.mvh
    LEFT JOIN orl o ON o.id = ml.orl LEFT JOIN orh h ON h.id = o.orh
    WHERE ml.fcan = 0
    UNION ALL
    SELECT ml.sku, m.trd, m.dest, m.ddoc, ml.qty, ml.qty * COALESCE(ml.val, 0) * COALESCE(m.rate, 1)
    FROM mvl ml JOIN mvh m ON m.id = ml.mvh AND m.type = 'TR'
    WHERE ml.fcan = 0
    UNION ALL
    SELECT r.sku, h.own, m.loc, c.ddoc, 0, c.amt
    FROM cva c JOIN mvl r ON r.id = c.rcv JOIN mvh m ON m.id = r.mvh
    JOIN orl o ON o.id = r.orl JOIN orh h ON h.id = o.orh
    WHERE c.dlv IS NULL AND COALESCE(c.note, '') NOT LIKE 'left the location%'
"""

PART_COLS = [("sku", "Part number", "txt"), ("name", "Part name", "txt"), ("brand", "Brand", "txt"),
             ("category", "Category", "txt"), ("abc", "ABC level", "txt"), ("unit", "Unit", "txt"),
             ("replaced_by", "Replaced by", "txt")]
PART_SQL = ("p.sku, p.name, p.brd AS brand, p.ctg AS category, p.lvl AS abc, p.uni AS unit, "
            "(SELECT new FROM rpl WHERE old = p.sku AND dend IS NULL) AS replaced_by")
PLACE_COLS = [("own", "Own company", "txt"), ("loc", "Location", "txt"), ("loc_name", "Location name", "txt"),
              ("cur", "Currency", "txt")]
PLACE_SQL = "o.code AS own, l.full AS loc, l.name AS loc_name, l.cur"


def _cols(*groups):
    out = []
    for g in groups:
        out += g
    return out


SOURCES: Dict[str, Dict[str, Any]] = {
    "STOCK": {
        "name": "Stock on hand", "dom": "PAR", "loc": "loc_id",
        "des": "One row per part x owner x location x bin x status, as it is now.",
        "sql": f"""SELECT {PART_SQL}, {PLACE_SQL}, s.loc AS loc_id, s.bin, s.sts AS status,
                          s.qty, s.val AS unit_cost, ROUND(s.qty * s.val, 2) AS value,
                          s.dti AS last_in, s.dto AS last_out,
                          CAST(julianday('now') - julianday(COALESCE(s.dti, s.dto)) AS INTEGER) AS age_days,
                          s.dcnt AS last_counted
                   FROM stk s JOIN par p ON p.sku = s.sku JOIN loc l ON l.id = s.loc JOIN trd o ON o.id = s.own
                   WHERE s.qty <> 0""",
        "cols": _cols(PART_COLS, PLACE_COLS, [
            ("bin", "Bin", "txt"), ("status", "Status", "txt"), ("qty", "Qty", "qty"),
            ("unit_cost", "Unit cost", "amt"), ("value", "Value", "amt"), ("last_in", "Last in", "dat"),
            ("last_out", "Last out", "dat"), ("age_days", "Days since last in", "int"),
            ("last_counted", "Last counted", "dtm")]),
    },
    "STOCK_AT": {
        "name": "Stock at a date", "dom": "PAR", "loc": "loc_id",
        "des": "Qty and value per part x owner x location at the end of a date, rebuilt from the movements "
               "(receipts, deliveries, returns, adjustments, transfers, landed cost corrections).",
        "params": [{"code": "at", "label": "At the end of", "type": "dat", "default": "today"}],
        "sql": f"""SELECT {PART_SQL}, {PLACE_SQL}, e.loc AS loc_id,
                          ROUND(SUM(e.q), 3) AS qty, ROUND(SUM(e.v), 2) AS value,
                          CASE WHEN ROUND(SUM(e.q), 3) <> 0 THEN ROUND(SUM(e.v) / SUM(e.q), 4) END AS unit_cost
                   FROM ({EFFECTS}) e JOIN par p ON p.sku = e.sku JOIN loc l ON l.id = e.loc
                   JOIN trd o ON o.id = e.own
                   WHERE e.ddoc <= :at
                   GROUP BY e.sku, e.own, e.loc
                   HAVING ROUND(SUM(e.q), 3) <> 0 OR ROUND(SUM(e.v), 2) <> 0""",
        "cols": _cols(PART_COLS, PLACE_COLS, [("qty", "Qty", "qty"), ("unit_cost", "Average unit cost", "amt"),
                                              ("value", "Value", "amt")]),
    },
    "RECON": {
        "name": "Stock reconciliation", "dom": "PAR", "loc": "loc_id",
        "des": "The stock table against the sum of all movements, per part x owner x location. Any difference "
               "means stock changed outside a movement — it should never happen.",
        "sql": f"""SELECT {PART_SQL}, {PLACE_SQL}, k.loc AS loc_id,
                          ROUND(k.bq, 3) AS book_qty, ROUND(k.mq, 3) AS moved_qty, ROUND(k.bq - k.mq, 3) AS qty_diff,
                          ROUND(k.bv, 2) AS book_value, ROUND(k.mv, 2) AS moved_value,
                          ROUND(k.bv - k.mv, 2) AS value_diff,
                          CASE WHEN ABS(k.bq - k.mq) > 0.0005 OR ABS(k.bv - k.mv) > 0.05 THEN 'DIFF' ELSE 'OK' END
                            AS result
                   FROM (SELECT sku, own, loc, SUM(bq) AS bq, SUM(bv) AS bv, SUM(mq) AS mq, SUM(mv) AS mv FROM (
                           SELECT sku, own, loc, qty AS bq, qty * val AS bv, 0 AS mq, 0 AS mv FROM stk
                           UNION ALL
                           SELECT sku, own, loc, 0, 0, q, v FROM ({EFFECTS}))
                         GROUP BY sku, own, loc) k
                   JOIN par p ON p.sku = k.sku JOIN loc l ON l.id = k.loc JOIN trd o ON o.id = k.own
                   WHERE ABS(k.bq) > 0.0005 OR ABS(k.mq) > 0.0005 OR ABS(k.bv) > 0.005 OR ABS(k.mv) > 0.005""",
        "cols": _cols(PART_COLS, PLACE_COLS, [
            ("book_qty", "Qty in stock", "qty"), ("moved_qty", "Qty from movements", "qty"),
            ("qty_diff", "Qty difference", "qty"), ("book_value", "Value in stock", "amt"),
            ("moved_value", "Value from movements", "amt"), ("value_diff", "Value difference", "amt"),
            ("result", "Result", "txt")]),
    },
    "MOVES": {
        "name": "Stock movements", "dom": "MOV", "loc": "loc_id",
        "des": "Every movement line (cancelled lines excluded). Qty signed: + into stock, - out; a transfer "
               "shows at its source (the destination is a column).",
        "sql": f"""SELECT m.ddoc AS date, substr(m.ddoc, 1, 7) AS month, m.type, m.num AS doc, {PART_SQL},
                          l.full AS loc, l.name AS loc_name, m.loc AS loc_id, d.full AS dest, ml.bin,
                          COALESCE(ml.sts, 'OK') AS status,
                          CASE WHEN m.type IN ('RS','RC','AI','OB','MR') THEN ml.qty ELSE -ml.qty END AS qty,
                          ml.val AS unit_cost,
                          ROUND(CASE WHEN m.type IN ('RS','RC','AI','OB','MR') THEN 1 ELSE -1 END * ml.qty
                                * COALESCE(ml.val, 0), 2) AS value,
                          t.code AS third_party, t.name AS third_party_name, oh.num AS order_num,
                          m.note, u.code AS created_by, m.dcre AS created_at,
                          (SELECT code FROM dep WHERE id = ml.dep) AS department
                   FROM mvl ml JOIN mvh m ON m.id = ml.mvh JOIN par p ON p.sku = ml.sku
                   JOIN loc l ON l.id = m.loc JOIN trd t ON t.id = m.trd LEFT JOIN loc d ON d.id = m.dest
                   LEFT JOIN orl ol ON ol.id = ml.orl LEFT JOIN orh oh ON oh.id = ol.orh
                   LEFT JOIN usr u ON u.id = m.cre
                   WHERE ml.fcan = 0""",
        "cols": _cols([("date", "Date", "dat"), ("month", "Month", "txt"), ("type", "Type", "txt"),
                       ("doc", "Document", "txt")], PART_COLS, [
            ("loc", "Location", "txt"), ("loc_name", "Location name", "txt"), ("dest", "To location", "txt"),
            ("bin", "Bin", "txt"), ("status", "Status", "txt"), ("qty", "Qty", "qty"),
            ("unit_cost", "Unit cost", "amt"), ("value", "Value", "amt"), ("third_party", "Third party", "txt"),
            ("third_party_name", "Third party name", "txt"), ("order_num", "Order", "txt"),
            ("note", "Note", "txt"), ("created_by", "Created by", "txt"), ("created_at", "Created at", "dtm"),
            ("department", "Department", "txt")]),
    },
    "PO_LINES": {
        "name": "Purchase order lines", "dom": "PO", "loc": "loc_id",
        "des": "Part lines of purchase orders with what is received and still expected.",
        "sql": f"""SELECT v.po_num AS po, v.line, v.stat AS status, t.code AS supplier, t.name AS supplier_name,
                          {PART_SQL}, l.full AS loc, v.loc AS loc_id, v.cur,
                          v.qty, v.qty_rcv AS received, v.qty_transit AS in_transit, v.qty_open AS still_expected,
                          v.price, ROUND(v.qty * v.price, 2) AS amount, ROUND(v.qty_open * v.price, 2) AS open_amount,
                          h.dcrea AS created, substr(h.dcrea, 1, 7) AS month, h.dsent AS sent, v.dexp AS expected,
                          v.dneed AS needed,
                          CASE WHEN v.qty_open > 0 AND v.dexp < date('now') AND v.fhold = 0
                               THEN CAST(julianday('now') - julianday(v.dexp) AS INTEGER) ELSE 0 END AS days_late,
                          CASE WHEN v.fhold = 1 THEN 'yes' ELSE '' END AS on_hold,
                          CASE WHEN v.fshrt = 1 THEN 'yes' ELSE '' END AS closed_short,
                          (SELECT d.code FROM orl x JOIN dep d ON d.id = x.dep WHERE x.id = v.id) AS department
                   FROM v_po_line v JOIN orh h ON h.id = v.po JOIN trd t ON t.id = v.trd
                   JOIN par p ON p.sku = v.sku JOIN loc l ON l.id = v.loc""",
        "cols": _cols([("po", "PO", "txt"), ("line", "Line", "int"), ("status", "Status", "txt"),
                       ("supplier", "Supplier", "txt"), ("supplier_name", "Supplier name", "txt")], PART_COLS, [
            ("loc", "Deliver to", "txt"), ("cur", "Currency", "txt"), ("qty", "Qty ordered", "qty"),
            ("received", "Received", "qty"), ("in_transit", "In transit", "qty"),
            ("still_expected", "Still expected", "qty"), ("price", "Unit price", "amt"),
            ("amount", "Amount", "amt"), ("open_amount", "Open amount", "amt"), ("created", "Created", "dat"),
            ("month", "Month created", "txt"), ("sent", "Sent", "dtm"), ("expected", "Expected", "dat"),
            ("needed", "Needed", "dat"), ("days_late", "Days late", "int"), ("on_hold", "On hold", "txt"),
            ("closed_short", "Closed short", "txt"), ("department", "Department", "txt")]),
    },
    "SO_LINES": {
        "name": "Sales order lines", "dom": "SAL", "loc": "loc_id",
        "des": "Part lines of sales orders: ordered, delivered, still to deliver, invoiced; amounts net of the "
               "line discount, before VAT; cost and margin on what was delivered.",
        "sql": f"""SELECT v.num AS so, v.line, v.stat AS status, t.code AS customer, t.name AS customer_name,
                          {PART_SQL}, l.full AS loc, v.loc AS loc_id, v.cur,
                          v.qty, v.qty_del AS delivered, v.qty_open AS to_deliver, v.qty_inv AS invoiced,
                          ROUND(v.price * (1 - COALESCE(v.disc, 0) / 100.0), 4) AS net_price,
                          ROUND(v.qty * v.price * (1 - COALESCE(v.disc, 0) / 100.0), 2) AS amount,
                          ROUND(v.qty_del * v.price * (1 - COALESCE(v.disc, 0) / 100.0), 2) AS delivered_amount,
                          ROUND(COALESCE(c.cost, 0), 2) AS delivered_cost,
                          ROUND(v.qty_del * v.price * (1 - COALESCE(v.disc, 0) / 100.0) - COALESCE(c.cost, 0), 2)
                            AS margin,
                          h.dcrea AS created, substr(h.dcrea, 1, 7) AS month, v.dexp AS promised,
                          (SELECT d.code FROM orl x JOIN dep d ON d.id = x.dep WHERE x.id = v.id) AS department
                   FROM v_so_line v JOIN orh h ON h.id = v.so JOIN trd t ON t.id = v.trd
                   JOIN par p ON p.sku = v.sku JOIN loc l ON l.id = v.loc
                   LEFT JOIN (SELECT ml.orl, SUM(CASE WHEN m.type = 'DC' THEN 1 ELSE -1 END * ml.qty
                                                 * COALESCE(ml.val, 0))
                                             + COALESCE(SUM((SELECT SUM(amt) FROM cva WHERE dlv = ml.id)), 0) AS cost
                              FROM mvl ml JOIN mvh m ON m.id = ml.mvh AND m.type IN ('DC','RC')
                              WHERE ml.fcan = 0 GROUP BY ml.orl) c ON c.orl = v.id""",
        "cols": _cols([("so", "Sales order", "txt"), ("line", "Line", "int"), ("status", "Status", "txt"),
                       ("customer", "Customer", "txt"), ("customer_name", "Customer name", "txt")], PART_COLS, [
            ("loc", "Ships from", "txt"), ("cur", "Currency", "txt"), ("qty", "Qty ordered", "qty"),
            ("delivered", "Delivered", "qty"), ("to_deliver", "To deliver", "qty"),
            ("invoiced", "Invoiced", "qty"), ("net_price", "Net unit price", "amt"), ("amount", "Amount", "amt"),
            ("delivered_amount", "Delivered amount", "amt"), ("delivered_cost", "Cost of delivered", "amt"),
            ("margin", "Margin on delivered", "amt"), ("created", "Created", "dat"),
            ("month", "Month created", "txt"), ("promised", "Promised", "dat"), ("department", "Department", "txt")]),
    },
    "INVOICES": {
        "name": "Invoices", "dom": "INV", "loc": None,
        "des": "Supplier invoices (SI), cost invoices (CI), supplier credit notes (CN), customer invoices (CU) "
               "and customer credit notes (CC). Net = sum of the lines, before VAT.",
        "sql": """SELECT i.num, i.type, i.ref, t.code AS third_party, t.name AS third_party_name, o.code AS own,
                         i.ddoc AS date, substr(i.ddoc, 1, 7) AS month, i.ddue AS due, i.cur,
                         ROUND(COALESCE((SELECT SUM(amt) FROM inl WHERE inh = i.id), 0), 2) AS net,
                         i.amt AS typed_total,
                         CASE WHEN i.fpay = 1 THEN 'yes' ELSE '' END AS paid, i.dpay AS paid_on,
                         CASE WHEN i.fpay = 0 AND i.ddue < date('now')
                              THEN CAST(julianday('now') - julianday(i.ddue) AS INTEGER) ELSE 0 END AS days_overdue,
                         (SELECT code FROM dep WHERE id = i.dep) AS department
                  FROM inh i JOIN trd t ON t.id = i.trd LEFT JOIN trd o ON o.id = i.own""",
        "cols": [("num", "Number", "txt"), ("type", "Type", "txt"), ("ref", "Their reference", "txt"),
                 ("third_party", "Third party", "txt"), ("third_party_name", "Third party name", "txt"),
                 ("own", "Own company", "txt"), ("date", "Date", "dat"), ("month", "Month", "txt"),
                 ("due", "Due", "dat"), ("cur", "Currency", "txt"), ("net", "Net amount", "amt"),
                 ("typed_total", "Total typed", "amt"), ("paid", "Paid", "txt"), ("paid_on", "Paid on", "dat"),
                 ("days_overdue", "Days overdue", "int"), ("department", "Department", "txt")],
    },
    "INVOICE_LINES": {
        "name": "Invoice lines", "dom": "INV", "loc": None,
        "des": "Every line of every invoice and credit note, with its department — the analytics by department "
               "for finance. Credit notes (CN, CC) are negative.",
        "sql": """SELECT i.num, i.type, t.code AS third_party, t.name AS third_party_name, o.code AS own,
                         i.ddoc AS date, substr(i.ddoc, 1, 7) AS month, i.cur, x.line,
                         COALESCE(x.sku, '') AS sku, COALESCE(p.name, x.txt, ct.name, '') AS description,
                         COALESCE(x.ltyp, CASE WHEN x.sku IS NOT NULL THEN 'P' ELSE 'F' END) AS line_type,
                         x.qty, x.price,
                         ROUND(CASE WHEN i.type IN ('CN','CC') THEN -1 ELSE 1 END * x.amt, 2) AS net,
                         x.vrat AS vat_rate, d.code AS department, d.name AS department_name,
                         CASE WHEN i.type IN ('CU','CC') THEN 'sales' ELSE 'purchase' END AS side
                  FROM inl x JOIN inh i ON i.id = x.inh JOIN trd t ON t.id = i.trd LEFT JOIN trd o ON o.id = i.own
                  LEFT JOIN par p ON p.sku = x.sku LEFT JOIN dep d ON d.id = x.dep
                  LEFT JOIN cod ct ON ct.dom = 'inl.ctype' AND ct.code = x.ctype""",
        "cols": [("num", "Number", "txt"), ("type", "Type", "txt"), ("side", "Sales / purchase", "txt"),
                 ("third_party", "Third party", "txt"), ("third_party_name", "Third party name", "txt"),
                 ("own", "Own company", "txt"), ("date", "Date", "dat"), ("month", "Month", "txt"),
                 ("cur", "Currency", "txt"), ("line", "Line", "int"), ("sku", "Part", "txt"),
                 ("description", "Description", "txt"), ("line_type", "Line type", "txt"), ("qty", "Qty", "qty"),
                 ("price", "Unit price", "amt"), ("net", "Net amount", "amt"), ("vat_rate", "VAT %", "num"),
                 ("department", "Department", "txt"), ("department_name", "Department name", "txt")],
    },
    "COUNT_LINES": {
        "name": "Stock count lines", "dom": "CNT", "loc": "loc_id",
        "des": "Lines of stock counts: book qty, counted qty (recount if any), variance in qty and value.",
        "sql": f"""SELECT h.num AS count, h.type, h.stat AS status, substr(h.dcut, 1, 10) AS cut_off,
                          {PART_SQL}, l.full AS loc, c.loc AS loc_id, c.bin, c.sts AS stock_status,
                          c.bqty AS book_qty, COALESCE(c.cqt2, c.cqt1) AS counted,
                          CASE WHEN COALESCE(c.cqt2, c.cqt1) IS NOT NULL
                               THEN ROUND(COALESCE(c.cqt2, c.cqt1) - c.bqty, 3) END AS variance,
                          c.val AS unit_cost,
                          CASE WHEN COALESCE(c.cqt2, c.cqt1) IS NOT NULL
                               THEN ROUND((COALESCE(c.cqt2, c.cqt1) - c.bqty) * COALESCE(c.val, 0), 2) END
                            AS variance_value,
                          c.rsn AS reason, CASE WHEN c.cqt2 IS NOT NULL THEN 'yes' ELSE '' END AS recounted,
                          u.code AS counted_by
                   FROM cnl c JOIN cnh h ON h.id = c.cnh JOIN par p ON p.sku = c.sku JOIN loc l ON l.id = c.loc
                   LEFT JOIN usr u ON u.id = c.ucnt""",
        "cols": _cols([("count", "Count", "txt"), ("type", "Type L/Q", "txt"), ("status", "Status", "txt"),
                       ("cut_off", "Cut-off", "dat")], PART_COLS, [
            ("loc", "Location", "txt"), ("bin", "Bin", "txt"), ("stock_status", "Stock status", "txt"),
            ("book_qty", "Book qty", "qty"), ("counted", "Counted", "qty"), ("variance", "Variance", "qty"),
            ("unit_cost", "Unit cost", "amt"), ("variance_value", "Variance value", "amt"),
            ("reason", "Reason", "txt"), ("recounted", "Recounted", "txt"), ("counted_by", "Counted by", "txt")]),
    },
    "LOG": {
        "name": "Change log", "dom": "LOG", "loc": None,
        "des": "Who changed what and when (Parameters > Admin).",
        "sql": """SELECT g.dcre AS changed_at, substr(g.dcre, 1, 10) AS date, u.code AS user, g.tbl AS "table",
                         g.rec AS record, g.fld AS field, g.lab AS label, g.old, g.new,
                         CASE g.act WHEN 'C' THEN 'created' WHEN 'D' THEN 'removed' ELSE 'changed' END AS action,
                         g.sku, g.tpy AS third_party
                  FROM log g LEFT JOIN usr u ON u.id = g.usr""",
        "cols": [("changed_at", "When", "dtm"), ("date", "Date", "dat"), ("user", "Who", "txt"),
                 ("table", "Table", "txt"), ("record", "Record", "txt"), ("field", "Field", "txt"),
                 ("label", "Label", "txt"), ("old", "Old", "txt"), ("new", "New", "txt"),
                 ("action", "Action", "txt"), ("sku", "Part", "txt"), ("third_party", "Third party", "txt")],
    },
}

NUMERIC = {"qty", "amt", "num", "int"}
AGGS = {"sum": "SUM", "avg": "AVG", "min": "MIN", "max": "MAX", "count": "COUNT"}
OPS = {"=", "<>", "<", "<=", ">", ">=", "like", "in", "empty", "notempty"}


def _colmap(src):
    return {c[0]: {"code": c[0], "label": c[1], "type": c[2]} for c in SOURCES[src]["cols"]}


def _q(ident):
    return '"' + ident.replace('"', '') + '"'


# ─── values typed in a filter: dates can be relative ───
_REL = re.compile(r"^\s*(today|som|soy|eom|eoy)\s*(?:([+-])\s*(\d+))?\s*$", re.I)


def resolve_value(v, typ):
    """'today', 'today-30', 'som' (start of month), 'soy' (start of year),
    'eom', 'eoy' for dates; numbers for numbers; text as it is."""
    if v is None:
        return None
    if typ in ("dat", "dtm"):
        s = str(v).strip()
        m = _REL.match(s)
        if m:
            t = date.today()
            base = {"today": t, "som": t.replace(day=1), "soy": t.replace(month=1, day=1),
                    "eom": (t.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1),
                    "eoy": t.replace(month=12, day=31)}[m.group(1).lower()]
            if m.group(3):
                n = int(m.group(3))
                base = base + timedelta(days=n if m.group(2) == "+" else -n)
            return base.isoformat()
        try:
            return date.fromisoformat(s[:10]).isoformat()
        except ValueError:
            raise HTTPException(400, f"'{s}' is not a date — use YYYY-MM-DD, today, today-30, som, soy")
    if typ in NUMERIC:
        try:
            return float(str(v).replace(",", "."))
        except ValueError:
            raise HTTPException(400, f"'{v}' is not a number")
    return str(v)


# ═════════════════════════════ The query builder ═════════════════════════════

class ReportDef(BaseModel):
    src: str
    cols: List[str] = []
    filters: List[Dict[str, Any]] = []     # {col, op, val, ask, label}
    group: List[str] = []
    aggs: Dict[str, str] = {}              # col -> sum / avg / min / max / count
    sort: List[Dict[str, str]] = []        # {col, dir}
    params: Dict[str, Any] = {}            # source parameters (at: today)


def check_def(d: ReportDef):
    """Refuse anything not in the whitelist, with a message a person can act on."""
    if d.src not in SOURCES:
        raise HTTPException(400, f"Unknown data source {d.src}")
    cm = _colmap(d.src)
    if not d.cols:
        raise HTTPException(400, "Pick at least one column")
    for c in d.cols + d.group + list(d.aggs) + [s.get("col") for s in d.sort] + [f.get("col") for f in d.filters]:
        if c not in cm:
            raise HTTPException(400, f"Unknown column {c} for {SOURCES[d.src]['name']}")
    for c, a in d.aggs.items():
        if a not in AGGS:
            raise HTTPException(400, f"Unknown total {a} — sum, avg, min, max or count")
        if a in ("sum", "avg") and cm[c]["type"] not in NUMERIC:
            raise HTTPException(400, f"{cm[c]['label']}: a {a} needs a number column")
    for f in d.filters:
        if f.get("op") not in OPS:
            raise HTTPException(400, f"Unknown filter operator {f.get('op')}")
    for s in d.sort:
        if (s.get("dir") or "asc").lower() not in ("asc", "desc"):
            raise HTTPException(400, "Sort is asc or desc")
    if d.group:
        for c in d.cols:
            if c not in d.group and c not in d.aggs:
                raise HTTPException(400, f"{cm[c]['label']}: grouped report — group by it or give it a total "
                                         "(sum, avg, min, max, count)")


def build(d: ReportDef, answers: Dict[str, Any], params: Dict[str, Any], locs: Optional[set], builds: bool = False):
    """(sql, bound values, output columns). answers: values typed at run time
    for the filters marked 'ask' (key = filter index as text)."""
    check_def(d)
    src = SOURCES[d.src]
    cm = _colmap(d.src)
    bind: Dict[str, Any] = {}
    for p in src.get("params", []):
        v = params.get(p["code"], d.params.get(p["code"], p.get("default")))
        bind[p["code"]] = resolve_value(v, p["type"])
    where = []
    for i, f in enumerate(d.filters):
        col, op = f["col"], f["op"]
        typ = cm[col]["type"]
        val = answers.get(str(i), f.get("val")) if f.get("ask") else f.get("val")
        c = _q(col)
        if op == "empty":
            where.append(f"({c} IS NULL OR {c} = '')"); continue
        if op == "notempty":
            where.append(f"({c} IS NOT NULL AND {c} <> '')"); continue
        if val is None or str(val).strip() == "":
            if f.get("ask"):
                continue                          # asked and left empty: that filter is not used
            raise HTTPException(400, f"Filter on {cm[col]['label']}: give a value")
        k = f"f{i}"
        if op == "in":
            vals = [resolve_value(x.strip(), typ) for x in str(val).split(",") if x.strip()]
            names = []
            for j, x in enumerate(vals):
                bind[f"{k}_{j}"] = x; names.append(f":{k}_{j}")
            where.append(f"{c} IN ({', '.join(names)})")
        elif op == "like":
            bind[k] = str(val).replace("*", "%")
            where.append(f"{c} LIKE :{k}")
        else:
            bind[k] = resolve_value(val, typ)
            if typ == "dtm" and op in ("<=", ">"):
                # a date typed against a date + time: include the whole day
                bind[k] = bind[k] + " 23:59:59"
            where.append(f"{c} {op} :{k}")
    if builds and "sku" in cm:                    # only what is configured (a bike), no other part
        where.append('"sku" IN (SELECT sku FROM par WHERE mdl IS NOT NULL OR sku IN (SELECT sku FROM opt))')
    if src.get("loc") and locs is not None:
        if not locs:
            where.append("1 = 0")
        else:
            ids = sorted(int(x) for x in locs)
            where.append(f"{_q(src['loc'])} IN ({', '.join(str(x) for x in ids)})")

    out, sel = [], []
    for c in d.cols:
        meta = dict(cm[c])
        if d.group and c not in d.group:
            a = d.aggs[c]
            expr = f"{AGGS[a]}({_q(c)})"
            if a == "sum":
                expr = f"ROUND(SUM({_q(c)}), {3 if meta['type'] == 'qty' else 2})"
            if a == "count":
                meta["type"] = "int"
            elif a == "avg":
                meta["type"] = "num" if meta["type"] == "int" else meta["type"]
            meta["agg"] = a
            meta["label"] = f"{meta['label']} ({a})"
            sel.append(f"{expr} AS {_q(c)}")
        else:
            sel.append(_q(c))
        out.append(meta)
    sql = f"SELECT {', '.join(sel)} FROM ({src['sql']}) s"
    if where:
        sql += " WHERE " + " AND ".join(where)
    if d.group:
        sql += " GROUP BY " + ", ".join(_q(g) for g in d.group)
    order = [f"{_q(s['col'])} {(s.get('dir') or 'asc').upper()}" for s in d.sort
             if not d.group or s["col"] in d.cols]
    if order:
        sql += " ORDER BY " + ", ".join(order)
    return sql, bind, out


def _totalled(c):
    """Adding it up means something (a qty, a value) — not a unit price, a line
    number, a number of days, an average."""
    return c["type"] in NUMERIC and c.get("agg") not in ("avg", "min", "max") and \
        c["code"] not in ("unit_cost", "price", "net_price", "line", "days_late", "days_overdue", "age_days")


def run_def(conn, d: ReportDef, answers, params, locs, totals=True, limit=SCREEN_DEFAULT, graph=None, builds=False):
    """Every line counts: the count, the totals and the graph are worked out on
    the whole result; only the first `limit` lines are returned."""
    sql, bind, cols = build(d, answers or {}, params or {}, locs, builds)
    count = conn.execute(f"SELECT COUNT(*) FROM ({sql})", bind).fetchone()[0]
    rows = [list(r) for r in conn.execute(f"{sql} LIMIT {int(limit)}", bind)]
    tot = None
    if totals and cols:
        sums = [f"ROUND(SUM({_q(c['code'])}), {3 if c['type'] == 'qty' else 2})" if _totalled(c) else "NULL"
                for c in cols]
        tot = list(conn.execute(f"SELECT {', '.join(sums)} FROM ({sql})", bind).fetchone())
        tot = [(v if v is not None else 0) if _totalled(c) else None for v, c in zip(tot, cols)]
    pts = None
    if graph:
        codes = [c["code"] for c in cols]
        x, y = graph.get("x"), graph.get("y")
        if x in codes and y in codes:
            pts = [[a, b] for a, b in conn.execute(
                f"SELECT {_q(x)}, ROUND(SUM({_q(y)}), 4) FROM ({sql}) GROUP BY {_q(x)} ORDER BY {_q(x)} LIMIT 61",
                bind)]
    return {"columns": cols, "rows": rows, "totals": tot, "count": count, "shown": len(rows),
            "more": count > len(rows), "graph": pts}


# ═════════════════════════════ Saved reports ═════════════════════════════

def _row(r, me=None):
    d = dict(r)
    d["def"] = json.loads(d["def"])
    d["src_name"] = SOURCES.get(d["src"], {}).get("name", d["src"])
    return d


def _allowed_source(request, src):
    s = SOURCES.get(src)
    if not s:
        raise HTTPException(400, f"Unknown data source {src}")
    if not auth.can(request, s["dom"], 1):
        raise HTTPException(403, f"{s['name']} needs the {s['dom']} permission")


def _load(conn, rid):
    r = conn.execute("SELECT r.*, u.code AS cre_code FROM rpt r LEFT JOIN usr u ON u.id = r.cre WHERE r.id = ?",
                     (rid,)).fetchone()
    if not r:
        raise HTTPException(404, "Report not found")
    return r


def _may_edit(request, r):
    if r["fstd"]:
        raise HTTPException(400, "A standard report cannot be changed — copy it and adapt the copy")
    me = auth.me_id(request)
    if r["cre"] != me and not auth.can(request, "RPT", 3):
        raise HTTPException(403, "Only its author (or level 3) can change this report")


@router.get("/api/reports/sources")
def list_sources(request: Request):
    return [{"code": k, "name": s["name"], "des": s["des"], "dom": s["dom"],
             "params": s.get("params", []), "allowed": auth.can(request, s["dom"], 1),
             "cols": [{"code": c[0], "label": c[1], "type": c[2]} for c in s["cols"]]}
            for k, s in SOURCES.items()]


@router.get("/api/reports")
def list_reports(request: Request):
    me = auth.me_id(request)
    conn = get_conn()
    try:
        rows = conn.execute("SELECT r.*, u.code AS cre_code FROM rpt r LEFT JOIN usr u ON u.id = r.cre "
                            "WHERE r.fstd = 1 OR r.fshr = 1 OR r.cre = ? ORDER BY r.fstd DESC, r.name",
                            (me,)).fetchall()
    finally:
        conn.close()
    out = []
    for r in rows:
        d = _row(r)
        s = SOURCES.get(d["src"])
        d["allowed"] = bool(s) and auth.can(request, s["dom"], 1)
        out.append(d)
    return out


class ReportIn(BaseModel):
    name: Optional[str] = None
    des: Optional[str] = None
    fshr: Optional[int] = None             # 1 = everyone sees it, 0 = only me
    definition: Optional[ReportDef] = None


@router.post("/api/reports", status_code=201)
def create_report(body: ReportIn, request: Request):
    if not (body.name or "").strip():
        raise HTTPException(400, "Give the report a name")
    if not body.definition:
        raise HTTPException(400, "The report has no definition")
    check_def(body.definition)
    _allowed_source(request, body.definition.src)
    conn = get_conn()
    try:
        name = body.name.strip()
        trk = audit.track(conn, "rpt", "name = ? AND fstd = 0", (name,)).start()
        c = conn.execute("INSERT INTO rpt (name, des, src, def, fstd, fshr, cre, dcre) "
                         "VALUES (?, ?, ?, ?, 0, ?, ?, datetime('now'))",
                         (name, (body.des or "").strip() or None, body.definition.src,
                          json.dumps(body.definition.dict()), 1 if body.fshr is None else (1 if body.fshr else 0),
                          auth.me_id(request)))
        conn.commit()
        trk.done()
        return _row(_load(conn, c.lastrowid))
    finally:
        conn.close()


@router.patch("/api/reports/{rid}")
def update_report(rid: int, body: ReportIn, request: Request):
    conn = get_conn()
    try:
        r = _load(conn, rid)
        _may_edit(request, r)
        sets, vals = [], []
        if body.name is not None:
            if not body.name.strip():
                raise HTTPException(400, "Give the report a name")
            sets.append("name = ?"); vals.append(body.name.strip())
        if body.des is not None:
            sets.append("des = ?"); vals.append(body.des.strip() or None)
        if body.fshr is not None:
            sets.append("fshr = ?"); vals.append(1 if body.fshr else 0)
        if body.definition is not None:
            check_def(body.definition)
            _allowed_source(request, body.definition.src)
            sets += ["src = ?", "def = ?"]; vals += [body.definition.src, json.dumps(body.definition.dict())]
        if sets:
            trk = audit.track(conn, "rpt", "id = ?", (rid,)).start()
            conn.execute(f"UPDATE rpt SET {', '.join(sets)} WHERE id = ?", (*vals, rid))
            conn.commit()
            trk.done()
        return _row(_load(conn, rid))
    finally:
        conn.close()


@router.post("/api/reports/{rid}/copy", status_code=201)
def copy_report(rid: int, request: Request):
    conn = get_conn()
    try:
        r = _load(conn, rid)
        _allowed_source(request, r["src"])
        name = f"{r['name']} (copy)"
        n = 2
        while conn.execute("SELECT 1 FROM rpt WHERE name = ? AND cre IS ?", (name, auth.me_id(request))).fetchone():
            name = f"{r['name']} (copy {n})"; n += 1
        trk = audit.track(conn, "rpt", "name = ? AND fstd = 0", (name,)).start()
        c = conn.execute("INSERT INTO rpt (name, des, src, def, fstd, fshr, cre, dcre) "
                         "VALUES (?, ?, ?, ?, 0, 0, ?, datetime('now'))",
                         (name, r["des"], r["src"], r["def"], auth.me_id(request)))
        conn.commit()
        trk.done()
        return _row(_load(conn, c.lastrowid))
    finally:
        conn.close()


@router.delete("/api/reports/{rid}")
def delete_report(rid: int, request: Request):
    conn = get_conn()
    try:
        r = _load(conn, rid)
        _may_edit(request, r)
        trk = audit.track(conn, "rpt", "id = ?", (rid,)).start()
        conn.execute("DELETE FROM rpt WHERE id = ?", (rid,))
        conn.commit()
        trk.done()
        return {"deleted": rid}
    finally:
        conn.close()


class RunIn(BaseModel):
    id: Optional[int] = None               # a saved report...
    definition: Optional[ReportDef] = None # ... or one being designed (not saved yet)
    answers: Dict[str, Any] = {}           # filter index -> value, for the filters asked at run time
    params: Dict[str, Any] = {}            # source parameters (at)
    totals: bool = True
    builds: bool = False                   # only the configured parts (bikes)
    graph: Optional[Dict[str, str]] = None # {x, y}: worked out on every line, not only those shown


def _resolve_run(conn, body: RunIn, request):
    name = "Report"
    if body.definition is not None:
        d = body.definition
    elif body.id:
        r = _load(conn, body.id)
        if not (r["fstd"] or r["fshr"] or r["cre"] == auth.me_id(request)):
            raise HTTPException(403, "This report is private to its author")
        d = ReportDef(**json.loads(r["def"]))
        name = r["name"]
    else:
        raise HTTPException(400, "Nothing to run")
    _allowed_source(request, d.src)
    return d, name


@router.post("/api/reports/run")
def run_report(body: RunIn, request: Request):
    conn = get_conn()
    try:
        d, name = _resolve_run(conn, body, request)
        res = run_def(conn, d, body.answers, body.params, auth.allowed_locs(auth.user_of(request)), body.totals,
                      screen_limit(conn), body.graph, body.builds)
        res["name"] = name
        return res
    finally:
        conn.close()


@router.post("/api/reports/xlsx")
def export_report(body: RunIn, request: Request):
    """The same result as Run, as an Excel file with EVERY line (the screen
    shows only the first ones): numbers stay numbers, dates are real dates,
    the header row is frozen with filters on."""
    conn = get_conn()
    try:
        d, name = _resolve_run(conn, body, request)
        res = run_def(conn, d, body.answers, body.params, auth.allowed_locs(auth.user_of(request)), body.totals,
                      EXCEL_MAX + 1, builds=body.builds)
    finally:
        conn.close()
    if res["count"] > EXCEL_MAX:
        raise HTTPException(400, f"{res['count']:,} lines — more than an Excel sheet holds ({EXCEL_MAX:,}). "
                                 "Narrow the filters or group the report.")
    data = xlsx.build(name, res["columns"], res["rows"], res["totals"])
    safe = re.sub(r"[^A-Za-z0-9 _-]+", "", name).strip().replace(" ", "-") or "report"
    fname = f"{safe}-{date.today().isoformat()}.xlsx"
    return Response(content=data, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="{fname}"'})


# ═════════════════════════════ Standard reports ═════════════════════════════
# Shipped with the software: refreshed at every start from this list (by code),
# so an improvement here reaches every database. Read-only; copy to adapt.

def _f(col, op, val=None, ask=False, label=None):
    return {"col": col, "op": op, "val": val, "ask": ask, "label": label}


STANDARD = [
    ("STD-VAL-AT", "Stock valuation at a date",
     "Qty and value of the stock at the end of a date, per part and location — rebuilt from the movements. "
     "For the year-end, the accountant, or any past date.",
     {"src": "STOCK_AT", "cols": ["own", "loc", "sku", "name", "brand", "unit", "qty", "unit_cost", "value"],
      "filters": [_f("loc", "like", None, True, "Location (* = wildcard, empty = all)")],
      "group": [], "aggs": {}, "sort": [{"col": "loc", "dir": "asc"}, {"col": "sku", "dir": "asc"}],
      "params": {"at": "today"}}),
    ("STD-VAL-LOC", "Stock value per location",
     "Total stock value per own company and location, as it is now.",
     {"src": "STOCK", "cols": ["own", "loc", "loc_name", "cur", "qty", "value"], "filters": [],
      "group": ["own", "loc", "loc_name", "cur"], "aggs": {"qty": "sum", "value": "sum"},
      "sort": [{"col": "own", "dir": "asc"}, {"col": "loc", "dir": "asc"}], "params": {}}),
    ("STD-DEP-MONTH", "Net invoiced by department and month",
     "Sales and purchase invoice lines (credit notes negative), net before VAT, per department and month — "
     "for the finance analytics. Lines with no department show empty.",
     {"src": "INVOICE_LINES", "cols": ["side", "department", "department_name", "month", "net"],
      "filters": [], "group": ["side", "department", "department_name", "month"], "aggs": {"net": "sum"},
      "sort": [{"col": "side", "dir": "desc"}, {"col": "department", "dir": "asc"}, {"col": "month", "dir": "asc"}],
      "params": {}}),
    ("STD-RECON", "Stock reconciliation check",
     "Parts whose stock does not match the sum of their movements (qty or value). Empty = all good.",
     {"src": "RECON", "cols": ["own", "loc", "sku", "name", "book_qty", "moved_qty", "qty_diff", "book_value",
                               "moved_value", "value_diff"],
      "filters": [_f("result", "=", "DIFF")], "group": [], "aggs": {},
      "sort": [{"col": "loc", "dir": "asc"}, {"col": "sku", "dir": "asc"}], "params": {}}),
    ("STD-DEAD", "Dead stock",
     "Stock with no receipt for N days (asked, 180 by default), most valuable first.",
     {"src": "STOCK", "cols": ["loc", "sku", "name", "brand", "bin", "qty", "value", "last_in", "last_out",
                               "age_days"],
      "filters": [_f("age_days", ">=", "180", True, "No receipt for at least (days)"),
                  _f("status", "=", "OK")],
      "group": [], "aggs": {}, "sort": [{"col": "value", "dir": "desc"}], "params": {}}),
    ("STD-PURCH-MONTH", "Purchases per supplier per month",
     "Value of the goods received (receipts minus returns) per supplier and month, in the location currency.",
     {"src": "MOVES", "cols": ["month", "third_party", "third_party_name", "qty", "value"],
      "filters": [_f("type", "in", "RS,RT"), _f("date", ">=", "soy", True, "From"),
                  _f("date", "<=", "today", True, "To")],
      "group": ["month", "third_party", "third_party_name"], "aggs": {"qty": "sum", "value": "sum"},
      "sort": [{"col": "month", "dir": "asc"}, {"col": "value", "dir": "desc"}], "params": {}}),
    ("STD-SALES-MONTH", "Sales per customer per month",
     "Sales order amounts (net, before VAT) and margin on what was delivered, per customer and month created.",
     {"src": "SO_LINES", "cols": ["month", "customer", "customer_name", "amount", "delivered_amount", "margin"],
      "filters": [_f("created", ">=", "soy", True, "From"), _f("created", "<=", "today", True, "To"),
                  _f("status", "<>", "CANCELLED")],
      "group": ["month", "customer", "customer_name"],
      "aggs": {"amount": "sum", "delivered_amount": "sum", "margin": "sum"},
      "sort": [{"col": "month", "dir": "asc"}, {"col": "amount", "dir": "desc"}], "params": {}}),
    ("STD-SALES-BRAND", "Sales per brand",
     "Sales order amounts and margin per brand over a period.",
     {"src": "SO_LINES", "cols": ["brand", "qty", "amount", "margin"],
      "filters": [_f("created", ">=", "soy", True, "From"), _f("created", "<=", "today", True, "To"),
                  _f("status", "<>", "CANCELLED")],
      "group": ["brand"], "aggs": {"qty": "sum", "amount": "sum", "margin": "sum"},
      "sort": [{"col": "amount", "dir": "desc"}], "params": {}}),
    ("STD-PO-LATE", "Late purchase order lines",
     "Lines still expected whose expected date has passed, the latest first.",
     {"src": "PO_LINES", "cols": ["supplier", "supplier_name", "po", "line", "sku", "name", "loc",
                                  "still_expected", "expected", "days_late"],
      "filters": [_f("days_late", ">", "0"), _f("supplier", "like", None, True, "Supplier (empty = all)")],
      "group": [], "aggs": {}, "sort": [{"col": "days_late", "dir": "desc"}], "params": {}}),
    ("STD-CNT-VAR", "Count variances",
     "Counted lines that differ from the book, biggest value first.",
     {"src": "COUNT_LINES", "cols": ["count", "cut_off", "loc", "bin", "sku", "name", "book_qty", "counted",
                                     "variance", "variance_value", "reason", "counted_by"],
      "filters": [_f("variance", "<>", "0"), _f("count", "like", None, True, "Count number (empty = all)")],
      "group": [], "aggs": {}, "sort": [{"col": "variance_value", "dir": "asc"}], "params": {}}),
    ("STD-PRICE-CHG", "Supplier price changes",
     "Every new or changed purchase price (price table), from the change log.",
     {"src": "LOG", "cols": ["changed_at", "user", "record", "old", "new"],
      "filters": [_f("table", "=", "prc"), _f("record", "like", "*purchase price*"),
                  _f("date", ">=", "today-90", True, "Since")],
      "group": [], "aggs": {}, "sort": [{"col": "changed_at", "dir": "desc"}], "params": {}}),
    ("STD-INV-OVERDUE", "Overdue customer invoices",
     "Customer invoices not paid after their due date.",
     {"src": "INVOICES", "cols": ["third_party", "third_party_name", "num", "date", "due", "cur", "net",
                                  "days_overdue"],
      "filters": [_f("type", "=", "CU"), _f("days_overdue", ">", "0")],
      "group": [], "aggs": {}, "sort": [{"col": "days_overdue", "dir": "desc"}], "params": {}}),
]


def seed_standard(conn):
    """Insert or refresh the standard reports (upgrade.run)."""
    for code, name, des, d in STANDARD:
        ReportDef(**d)                               # a broken definition fails loudly at start
        check_def(ReportDef(**d))
        conn.execute("INSERT INTO rpt (code, name, des, src, def, fstd, fshr, dcre) "
                     "VALUES (?, ?, ?, ?, ?, 1, 1, datetime('now')) "
                     "ON CONFLICT(code) DO UPDATE SET name = excluded.name, des = excluded.des, "
                     "src = excluded.src, def = excluded.def, fstd = 1, fshr = 1",
                     (code, name, des, d["src"], json.dumps(d)))
