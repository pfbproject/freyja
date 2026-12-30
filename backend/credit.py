"""Freyja — customer credit control, without accounting.

  * A traffic light on each customer: G green (no problem), O orange (be
    careful: a warning on quotes, orders, deliveries), R red (blocked: no
    order confirmed, no delivery). Only level 3 on sales changes it, with a
    reason; when and who are kept.
  * A "paid" tick on every invoice, customer and supplier (a credit note is
    "settled"): date, payment reference, who ticked it.
  * What each customer owes and what is overdue, and a CSV export of the
    invoices for the finance software.
The money itself is followed in the finance software — this only says who has
paid, so the warehouse and purchasing know.
"""
import csv
import io
from datetime import date, datetime, timezone
from typing import Optional

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel

import audit
import auth
from core import get_conn, Day, begin_write

router = APIRouter()

STATUS = ("G", "O", "R")


def status_of(conn, trd_id):
    r = conn.execute("SELECT t.code, t.name, COALESCE(t.cst, 'G') AS cst, t.cstr, t.cstd, u.code AS cstu_code, "
                     "c.name AS cst_name FROM trd t LEFT JOIN usr u ON u.id = t.cstu "
                     "LEFT JOIN cod c ON c.dom = 'trd.cst' AND c.code = COALESCE(t.cst, 'G') WHERE t.id = ?",
                     (trd_id,)).fetchone()
    return dict(r) if r else None


def check_not_blocked(conn, trd_id, what):
    """Red = blocked: refuse the action, saying why and who can lift it."""
    s = status_of(conn, trd_id)
    if s and s["cst"] == "R":
        raise HTTPException(400, f"{s['code']} — {s['name']} is blocked (red){': ' + s['cstr'] if s['cstr'] else ''}. "
                                 f"{what} is not possible until someone with level 3 on sales changes the status.")


# ═════════════════════════════ Customer status ═════════════════════════════

class StatusIn(BaseModel):
    cst: str
    reason: Optional[str] = None


@router.put("/api/third-parties/{code}/status")
def set_status(code: str, body: StatusIn, request: Request):
    cst = (body.cst or "").strip().upper()
    if cst not in STATUS:
        raise HTTPException(400, "Status is G (green), O (orange) or R (red)")
    if cst != "G" and not (body.reason or "").strip():
        raise HTTPException(400, "Give the reason for an orange or red status")
    conn = begin_write(get_conn())
    try:
        t = conn.execute("SELECT id FROM trd WHERE code = ?", (code,)).fetchone()
        if not t:
            raise HTTPException(404, f"Third party {code} not found")
        trk = audit.track(conn, "trd", "id = ?", (t["id"],)).start()
        conn.execute("UPDATE trd SET cst = ?, cstr = ?, cstd = ?, cstu = ? WHERE id = ?",
                     (cst, (body.reason or "").strip() or None,
                      datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M"), auth.me_id(request), t["id"]))
        conn.commit()
        trk.done()
        return status_of(conn, t["id"])
    finally:
        conn.close()


# ═════════════════════════════ Paid ═════════════════════════════

class PaidIn(BaseModel):
    paid: bool = True
    dpay: Optional[Day] = None
    pref: Optional[str] = None


@router.post("/api/invoices/{inh_id}/paid")
def mark_paid(inh_id: int, body: PaidIn, request: Request):
    conn = begin_write(get_conn())
    try:
        i = conn.execute("SELECT id, num, type, mst FROM inh WHERE id = ?", (inh_id,)).fetchone()
        if not i:
            raise HTTPException(404, "Invoice not found")
        # Customer documents belong to sales, supplier ones to purchasing.
        auth.require(request, "SAL" if i["type"] in ("CU", "CC") else "INV", 2,
                     "Ticking an invoice as paid")
        if body.paid and i["type"] == "SI" and i["mst"] == "B":
            raise HTTPException(400, f"{i['num']} is blocked by the three-way match — it can be paid once "
                                     "it is approved (Invoices > the invoice > Approve)")
        if body.paid and i["mst"] == "W":
            raise HTTPException(400, f"{i['num']} is an invoice to receive — post the supplier's invoice first")
        trk = audit.track(conn, "inh", "id = ?", (inh_id,)).start()
        if body.paid:
            conn.execute("UPDATE inh SET fpay = 1, dpay = ?, pref = ?, pusr = ? WHERE id = ?",
                         (body.dpay or date.today().isoformat(), (body.pref or "").strip() or None,
                          auth.me_id(request), inh_id))
        else:
            conn.execute("UPDATE inh SET fpay = 0, dpay = NULL, pref = NULL, pusr = NULL WHERE id = ?", (inh_id,))
        conn.commit()
        trk.done()
        r = conn.execute("SELECT i.id, i.num, i.fpay, i.dpay, i.pref, u.code AS pusr_code FROM inh i "
                         "LEFT JOIN usr u ON u.id = i.pusr WHERE i.id = ?", (inh_id,)).fetchone()
        return dict(r)
    finally:
        conn.close()


# ═════════════════════════════ What customers owe ═════════════════════════════

def _gross(conn, inh_id):
    import billing
    return billing.full(conn, inh_id)["total_gross"]


def owed_by(conn, trd_id=None):
    """Per customer: open invoices (not paid) minus open credit notes, and the
    part of it past its due date."""
    today = date.today().isoformat()
    sql = ("SELECT i.id, i.type, i.trd, i.ddue FROM inh i WHERE i.type IN ('CU','CC') AND i.fpay = 0")
    params = []
    if trd_id:
        sql += " AND i.trd = ?"; params.append(trd_id)
    out = {}
    for r in conn.execute(sql, params).fetchall():
        g = _gross(conn, r["id"])
        d = out.setdefault(r["trd"], {"owed": 0.0, "overdue": 0.0, "n_open": 0, "oldest_due": None})
        if r["type"] == "CU":
            d["owed"] += g
            d["n_open"] += 1
            if r["ddue"] and r["ddue"] < today:
                d["overdue"] += g
                d["oldest_due"] = min(d["oldest_due"] or r["ddue"], r["ddue"])
        else:
            d["owed"] -= g
    for d in out.values():
        d["owed"], d["overdue"] = round(d["owed"], 2), round(d["overdue"], 2)
    return out


@router.get("/api/receivables")
def receivables(all: bool = False):
    """The customers report: traffic light, what they owe, what is overdue."""
    conn = get_conn()
    try:
        owed = owed_by(conn)
        rows = []
        for t in conn.execute("SELECT t.id, t.code, t.name, COALESCE(t.cst, 'G') AS cst, t.cstr, t.cstd, "
                              "u.code AS cstu_code, t.pday, t.crlm, COALESCE(pt.name, t.pter) AS terms FROM trd t LEFT JOIN usr u ON u.id = t.cstu "
                              "LEFT JOIN cod pt ON pt.dom = 'trd.pter' AND pt.code = t.pter "
                              "WHERE instr(t.role, 'C') > 0 ORDER BY t.code"):
            o = owed.get(t["id"], {"owed": 0.0, "overdue": 0.0, "n_open": 0, "oldest_due": None})
            if not all and not o["owed"] and t["cst"] == "G":
                continue
            rows.append(dict(t) | o)
        order = {"R": 0, "O": 1, "G": 2}
        rows.sort(key=lambda r: (order[r["cst"]], -r["overdue"], -r["owed"]))
        return {"customers": rows, "total_owed": round(sum(r["owed"] for r in rows), 2),
                "total_overdue": round(sum(r["overdue"] for r in rows), 2)}
    finally:
        conn.close()


@router.get("/api/customers/{code}/credit")
def customer_credit(code: str):
    """Traffic light + what the customer owes — shown on quotes, orders, deliveries."""
    conn = get_conn()
    try:
        t = conn.execute("SELECT id FROM trd WHERE code = ?", (code,)).fetchone()
        if not t:
            raise HTTPException(404, f"Third party {code} not found")
        s = status_of(conn, t["id"])
        s.update(owed_by(conn, t["id"]).get(t["id"], {"owed": 0.0, "overdue": 0.0, "n_open": 0, "oldest_due": None}))
        return s
    finally:
        conn.close()


# ═════════════════════════════ Export for the finance software ═════════════════════════════

@router.get("/api/invoice-export")
def export_invoices(request: Request, side: str = "customer", dfrom: Optional[str] = None,
                    dto: Optional[str] = None, paid: Optional[str] = None):
    """CSV, one line per invoice / credit note: numbers, dates, third party,
    net, VAT per rate, total, paid or not. Separator ';' (opens in Excel in
    Ireland and France alike)."""
    import billing
    types = ("CU", "CC") if side == "customer" else ("SI", "CN", "CI")
    auth.require(request, "SAL" if side == "customer" else "INV", 1, "Exporting invoices")
    conn = get_conn()
    try:
        sql = (f"SELECT i.*, t.code AS trd_code, t.name AS trd_name, t.vatn FROM inh i JOIN trd t ON t.id = i.trd "
               f"WHERE i.type IN ({','.join('?' * len(types))})")
        params = list(types)
        if dfrom:
            sql += " AND i.ddoc >= ?"; params.append(dfrom)
        if dto:
            sql += " AND i.ddoc <= ?"; params.append(dto)
        if paid in ("0", "1"):
            sql += " AND i.fpay = ?"; params.append(int(paid))
        buf = io.StringIO()
        w = csv.writer(buf, delimiter=";")
        w.writerow(["number", "type", "their_ref", "date", "due", "third_party", "name", "vat_number", "currency",
                    "net", "vat", "vat_detail", "total", "paid", "paid_date", "payment_ref"])
        for r in conn.execute(sql + " ORDER BY i.ddoc, i.num", params).fetchall():
            if r["type"] in ("CU", "CC"):
                d = billing.full(conn, r["id"])
                net, vat, gross = d["total_net"], d["total_vat"], d["total_gross"]
                detail = " | ".join(f"{v['rate']:g}%: {v['base']:.2f} / {v['vat']:.2f}" for v in d["vat_lines"])
            else:
                vat = r["vat"] if "vat" in r.keys() else None          # 5.1: the VAT printed on their document
                net, gross, detail = r["amt"], (r["amt"] or 0) + (vat or 0), ""
            sign = -1 if r["type"] in ("CC", "CN") else 1
            f = lambda x: "" if x is None else f"{sign * x:.2f}"
            w.writerow([r["num"], r["type"], r["ref"] or "", r["ddoc"] or "", r["ddue"] or "", r["trd_code"],
                        r["trd_name"], r["vatn"] or "", r["cur"] or "", f(net), f(vat), detail, f(gross),
                        "yes" if r["fpay"] else "no", r["dpay"] or "", r["pref"] or ""])
        name = f"invoices-{side}-{date.today().isoformat()}.csv"
        return Response(buf.getvalue().encode("utf-8-sig"), media_type="text/csv",
                        headers={"Content-Disposition": f'attachment; filename="{name}"'})
    finally:
        conn.close()
