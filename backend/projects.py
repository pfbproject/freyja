"""Freyja — projects: a job followed in money.

A project (prj, numbered PR26-00001) is carried by LINES: sales order and
quotation lines, purchase order lines (orl.prj) and manufacturing orders
(orh.prj) — never by an order header, so one order can serve several projects.
Everything below is in the base currency.

  Budget      what the project's confirmed sales order lines sell
  Pipeline    its quotation and draft order lines, not won yet
  Estimate    the cost expected for the whole project, typed when it opens
  Actual      what has been consumed so far
  Committed   what is ordered / planned and not consumed yet
  Forecast    actual + whatever is bigger: what is still committed, or what
              is left of the estimate — the cost it will probably end at
  Margin      budget - forecast

Each cost is counted ONCE, where it is consumed (rule agreed 4.9):
  * a manufacturing order of the project: its actual costs as they are booked
    (components issued, machine and labour reported); its planned cost not
    reached yet is committed while it is open; a component made by another
    MO of the project (multi-level BOM: the frame of the bike) is counted on
    the MO that made it, not again on the one that consumes it; a draft MO
    is not committed yet (like a draft PO), only noted with its planned cost;
  * a purchase order line of the project:
      - a service (part type S): actual when received, committed while open;
      - a fee (subcontracting, transport…): committed while the PO is sent,
        actual once goods have arrived on it (partial / closed);
      - a stock part: committed while open — once received it is stock, and
        it counts when it leaves for the project (below), never twice;
        a part that a manufacturing order of the project consumes is not
        counted on the PO at all: the MO counts what it uses, the rest of
        the batch (minimum order) is stock;
  * a delivery on a sales order line of the project: the value of what left,
    at its average cost — except a part made for the project by one of its
    manufacturing orders, already counted there;
  * the labour of a kit sold on the project: committed until the order is
    closed, then actual (hours x the labour type's cost rate).
"""
from datetime import date
from typing import Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

import audit
import auth
import currency
import numbering
from core import get_conn, Day, begin_write

router = APIRouter()

LIVE_SO = ("CONFIRMED", "PARTIAL", "CLOSED")


def _r(x):
    return round(x or 0, 2)


def find(conn, num, must_be_open=False):
    """A project by its number (PR26-00001), or by id."""
    if num is None or str(num).strip() == "":
        return None
    v = str(num).strip().upper()
    p = conn.execute("SELECT * FROM prj WHERE num = ? OR CAST(id AS TEXT) = ?", (v, v)).fetchone()
    if not p:
        raise HTTPException(404, f"Project {num} not found")
    if must_be_open and p["stat"] != "OPEN":
        raise HTTPException(400, f"Project {p['num']} is {p['stat'].lower()} — no new line on it")
    return p


def check_for_order(conn, num, customer_id=None):
    """The project id a line can be put on (open; the order's customer when the project has one)."""
    p = find(conn, num, must_be_open=True)
    if not p:
        return None
    if customer_id and p["trd"] and p["trd"] != customer_id:
        c = conn.execute("SELECT code FROM trd WHERE id = ?", (p["trd"],)).fetchone()
        raise HTTPException(400, f"Project {p['num']} is for customer {c['code'] if c else '?'} — not this one")
    return p["id"]


def _base(conn, amount, cur):
    return currency.to_base(conn, amount or 0, cur) or 0


def figures(conn, prj_id, detail=False):
    p = conn.execute("SELECT * FROM prj WHERE id = ?", (prj_id,)).fetchone()
    rows = []          # detail: one row per document line that counts

    def add(kind, doc, line, what, budget=0, actual=0, committed=0, pipeline=0, invoiced=0, note=None, ref=None, ordered=0):
        rows.append({"kind": kind, "doc": doc, "line": line, "what": what, "budget": _r(budget), "actual": _r(actual),
                     "committed": _r(committed), "pipeline": _r(pipeline), "invoiced": _r(invoiced), "note": note, "ordered": _r(ordered),
                     "ref": ref})

    # ── sales: budget, pipeline, invoiced, deliveries ──
    made_here = {r[0] for r in conn.execute(
        "SELECT DISTINCT msku FROM orh WHERE type = 'MO' AND prj = ? AND stat <> 'CANCELLED'", (prj_id,))}
    for l in conn.execute(
            "SELECT l.*, h.num, h.type AS htype, h.stat AS hstat, h.cur, h.id AS hid, p.name AS pname, p.ptyp, "
            "v.qty_del, b.rate AS lab_rate "
            "FROM orl l JOIN orh h ON h.id = l.orh AND h.type IN ('SO','QO') LEFT JOIN par p ON p.sku = l.sku "
            "LEFT JOIN v_so_line v ON v.id = l.id LEFT JOIN lab b ON b.id = l.lab "
            "WHERE l.prj = ? AND l.ltyp IN ('P','F') ORDER BY h.id, l.line", (prj_id,)).fetchall():
        what = f"{l['sku']} {l['pname'] or ''}".strip() if l["ltyp"] == "P" else (l["txt"] or l["fee"] or "fee")
        qty = l["qty"]
        if l["ltyp"] == "P" and l["fshrt"]:
            qty = l["qty_del"] or 0
        amount = _base(conn, qty * (l["price"] or 0) * (1 - (l["disc"] or 0) / 100), l["cur"])
        ref = {"type": l["htype"], "id": l["hid"]}
        if l["hstat"] in ("CANCELLED", "REJECTED", "EXPIRED"):
            continue
        live = l["htype"] == "SO" and l["hstat"] in LIVE_SO
        if not live:
            if l["htype"] == "QO" and l["hstat"] == "ACCEPTED":
                continue                       # its order carries it now
            add("Sale", l["num"], l["line"], what, pipeline=amount,
                note="quotation" if l["htype"] == "QO" else "draft order", ref=ref)
            continue
        inv = conn.execute(
            "SELECT COALESCE(SUM(CASE WHEN i.type = 'CU' THEN x.amt ELSE -x.amt END), 0), MAX(i.cur) FROM inl x "
            "JOIN inh i ON i.id = x.inh AND i.type IN ('CU','CC') WHERE x.orl = ?", (l["id"],)).fetchone()
        add("Sale", l["num"], l["line"], what, budget=amount, invoiced=_base(conn, inv[0], inv[1] or l["cur"]), ref=ref)
        if l["ltyp"] == "F" and l["lab"]:
            cost = l["qty"] * (l["lab_rate"] or 0)
            if l["hstat"] == "CLOSED":
                add("Kit labour", l["num"], l["line"], what, actual=cost, ref=ref)
            else:
                add("Kit labour", l["num"], l["line"], what, committed=cost, note="until the order is closed", ref=ref)
        if l["ltyp"] == "P":
            mv = conn.execute(
                "SELECT COALESCE(SUM(CASE WHEN m.type = 'DC' THEN 1 ELSE -1 END * ml.qty * COALESCE(ml.val, 0)), 0), "
                "MAX(lo.cur) FROM mvl ml JOIN mvh m ON m.id = ml.mvh AND m.type IN ('DC','RC') "
                "JOIN loc lo ON lo.id = m.loc WHERE ml.orl = ? AND ml.fcan = 0", (l["id"],)).fetchone()
            if mv[0]:
                if l["sku"] in made_here:
                    add("Delivered", l["num"], l["line"], what, note="made by a project MO — counted there", ref=ref)
                else:
                    add("Intervention" if (l["ptyp"] or "").upper() == "S" else "Delivered", l["num"], l["line"], what,
                        actual=_base(conn, mv[0], mv[1]), ref=ref)

    # ── purchases ──
    # Parts a project MO consumes: bought in a batch (minimum order), the MO counts what it uses, the rest is stock.
    used_by_mo, bom_left = set(), {}        # bom_left: per part, what the project MOs need (BOM) and not yet allocated
    for r in conn.execute(
            "SELECT l.sku, SUM(l.qty) AS q, GROUP_CONCAT(DISTINCT h.num) AS mos FROM orl l "
            "JOIN orh h ON h.id = l.orh AND h.type = 'MO' AND h.prj = ? AND h.stat <> 'CANCELLED' "
            "GROUP BY l.sku", (prj_id,)):
        used_by_mo.add(r["sku"]); bom_left[r["sku"]] = [r["q"] or 0, r["mos"]]
    for l in conn.execute(
            "SELECT l.*, h.num, h.stat AS hstat, h.cur, h.id AS hid, p.name AS pname, p.ptyp, "
            "COALESCE(v.qty_rcv, 0) AS qty_rcv, COALESCE(v.qty_open, 0) AS qty_open "
            "FROM orl l JOIN orh h ON h.id = l.orh AND h.type = 'PO' LEFT JOIN par p ON p.sku = l.sku "
            "LEFT JOIN v_po_line v ON v.id = l.id WHERE l.prj = ? AND l.ltyp IN ('P','F') ORDER BY h.id, l.line",
            (prj_id,)).fetchall():
        if l["hstat"] == "CANCELLED":
            continue
        ref = {"type": "PO", "id": l["hid"]}
        what = f"{l['sku']} {l['pname'] or ''}".strip() if l["ltyp"] == "P" else (l["txt"] or l["fee"] or "fee")
        price = l["price"] or 0
        if l["hstat"] == "DRAFT":
            add("Purchase", l["num"], l["line"], what, note=f"draft PO — {_r(_base(conn, l['qty'] * price, l['cur'])):g} "
                                                             "not committed yet", ref=ref)
            continue
        if l["ltyp"] == "F":
            amt = _base(conn, l["qty"] * price, l["cur"])
            if l["hstat"] in ("PARTIAL", "CLOSED"):
                add("Purchase", l["num"], l["line"], what, actual=amt, ref=ref)
            else:
                add("Purchase", l["num"], l["line"], what, committed=amt, ref=ref)
        elif (l["ptyp"] or "").upper() == "S":
            add("Service", l["num"], l["line"], what, actual=_base(conn, l["qty_rcv"] * price, l["cur"]),
                committed=_base(conn, l["qty_open"] * price, l["cur"]), ref=ref)
        elif l["sku"] in used_by_mo:
            need, mos = bom_left[l["sku"]]
            use = min(need, l["qty"])
            bom_left[l["sku"]][0] = need - use
            add("Purchase", l["num"], l["line"], what, ordered=_base(conn, l["qty"] * price, l["cur"]),
                note=f"Global PO — according to the BOM of {mos}, {use:g} of {l['qty']:g} will be charged to the project "
                     f"(about {_r(_base(conn, use * price, l['cur'])):g} at the PO price), counted in the MO; "
                     "the rest stays in stock", ref=ref)
        else:
            add("Purchase", l["num"], l["line"], what, committed=_base(conn, l["qty_open"] * price, l["cur"]),
                note="received into stock — counted when it is used" if l["qty_rcv"] else None, ref=ref)

    # ── manufacturing ──
    # Multi-level: a sub-assembly made by a project MO (e.g. the frame) and consumed by another project MO
    # (the bike) is counted ONCE, on the MO that made it — the consuming MO leaves it out of its actual and
    # planned cost. A sub-MO linked to its parent (mpar) covers that parent first; an MO of the project not
    # linked to any parent covers whichever project MO uses its part, up to the quantity it makes (what
    # came from ordinary stock still counts on the consuming MO).
    import mo as mo_mod
    mos = conn.execute("SELECT id, num, stat, msku, mqty, mpar FROM orh WHERE type = 'MO' AND prj = ? "
                       "AND stat <> 'CANCELLED' ORDER BY id", (prj_id,)).fetchall()
    full = {h["id"]: mo_mod.mo_full(conn, h["id"]) for h in mos}
    ids = {h["id"] for h in mos}

    def unit_plan(h):
        c = full[h["id"]]["cost"]["plan"]
        return (c["total"] or 0) / h["mqty"] if h["mqty"] else 0

    linked = {}                    # (parent id, sku) -> [qty, planned unit cost, MO numbers]
    pool = {}                      # sku -> [qty, planned unit cost, MO numbers] (sub-assemblies not linked)
    for h in mos:
        key = (h["mpar"], h["msku"]) if h["mpar"] in ids else None
        x = (linked.setdefault(key, [0.0, 0.0, []]) if key else pool.setdefault(h["msku"], [0.0, 0.0, []]))
        tot_q = x[0] + h["mqty"]
        x[1] = (x[1] * x[0] + unit_plan(h) * h["mqty"]) / tot_q if tot_q else 0
        x[0] = tot_q; x[2].append(h["num"])
    for h in mos:
        f = full[h["id"]]
        c = f["cost"]
        act = c["actual"]["total"] or 0
        plan = c["plan"]["total"] or 0
        out_act = out_plan = 0.0
        notes = []
        for comp in f["components"]:
            if comp["sku"] == h["msku"]:
                continue
            need, got = comp["qty"], []
            for x in (linked.get((h["id"], comp["sku"])), pool.get(comp["sku"])):
                if not x or x[0] <= 0 or need <= 0:
                    continue
                cover = min(need, x[0])
                x[0] -= cover; need -= cover
                out_plan += cover * x[1]
                got.append((cover, x[2]))
            if not got:
                continue
            covered = sum(q for q, _ in got)
            iq, iv = comp["issued"] or 0, comp["issued_value"] or 0
            out_act += iv * min(iq, covered) / iq if iq else 0
            notes.append(f"{covered:g} x {comp['sku']} made by {', '.join(n for _, ns in got for n in ns)} — counted there")
        act, plan = max(act - out_act, 0), max(plan - out_plan, 0)
        ref = {"type": "MO", "id": h["id"]}
        what = f"{h['mqty']:g} x {h['msku']}"
        if h["mpar"] in ids:
            what += f" (sub-MO of {next(m['num'] for m in mos if m['id'] == h['mpar'])})"
        if h["stat"] == "DRAFT":
            notes.insert(0, f"draft MO — {_r(plan):g} planned, not committed yet" if plan else "not released yet — no planned cost")
            add("Manufacturing", h["num"], None, what, note="; ".join(notes), ref=ref)
            continue
        com = 0 if h["stat"] == "CLOSED" else max(plan - act, 0)
        add("Manufacturing", h["num"], None, what, actual=act, committed=com, note="; ".join(notes) or None, ref=ref)

    tot = {k: _r(sum(r[k] for r in rows)) for k in ("budget", "actual", "committed", "pipeline", "invoiced")}
    est = p["est"]
    if est is not None:
        forecast = tot["actual"] + max(tot["committed"], est - tot["actual"])
    else:
        forecast = tot["actual"] + tot["committed"]
    tot.update({
        "estimate": est, "forecast": _r(forecast),
        "margin": _r(tot["budget"] - forecast),
        "margin_pct": round((tot["budget"] - forecast) / tot["budget"] * 100, 1) if tot["budget"] else None,
        "est_margin": _r(tot["budget"] - est) if est is not None else None,
        "est_margin_pct": round((tot["budget"] - est) / tot["budget"] * 100, 1) if est is not None and tot["budget"] else None,
        "to_invoice": _r(tot["budget"] - tot["invoiced"]),
        "drift": _r(forecast - est) if est is not None else None,          # > 0: over the estimate
        "spent_pct": round(tot["actual"] / forecast * 100, 1) if forecast else None,
    })
    out = {"totals": tot}
    if detail:
        out["rows"] = rows
    return out


def _full(conn, prj_id, detail=True):
    p = conn.execute("SELECT p.*, t.code AS trd_code, t.name AS trd_name, u.code AS cre_code FROM prj p "
                     "LEFT JOIN trd t ON t.id = p.trd LEFT JOIN usr u ON u.id = p.cre WHERE p.id = ?", (prj_id,)).fetchone()
    if not p:
        raise HTTPException(404, "Project not found")
    return dict(p) | figures(conn, prj_id, detail) | {"cur": currency.base_code(conn)}


@router.get("/api/projects")
def list_projects(stat: Optional[str] = None, q: Optional[str] = None, customer: Optional[str] = None):
    conn = get_conn()
    try:
        sql = ("SELECT p.id FROM prj p LEFT JOIN trd t ON t.id = p.trd WHERE 1 = 1")
        args = []
        if stat:
            sql += " AND p.stat = ?"; args.append(stat.upper())
        if customer:
            sql += " AND t.code = ?"; args.append(customer.strip().upper())
        if q:
            sql += " AND (p.num LIKE ? OR p.name LIKE ?)"; args += [f"%{q}%", f"%{q}%"]
        ids = [r[0] for r in conn.execute(sql + " ORDER BY p.id DESC LIMIT 300", args)]
        return {"cur": currency.base_code(conn), "projects": [_full(conn, i, detail=False) for i in ids]}
    finally:
        conn.close()


class PrjIn(BaseModel):
    name: Optional[str] = None
    customer: Optional[str] = None     # third party code; '' = none
    est: Optional[float] = None
    dstart: Optional[Day] = None
    dend: Optional[Day] = None
    note: Optional[str] = None
    stat: Optional[str] = None         # PATCH: OPEN / CLOSED / CANCELLED
    clear: list = []                   # PATCH: est / dstart / dend / note / customer to empty


def _customer(conn, code):
    if not (code or "").strip():
        return None
    t = conn.execute("SELECT id, role FROM trd WHERE code = ? COLLATE NOCASE", (code.strip(),)).fetchone()
    if not t:
        raise HTTPException(404, f"Customer {code} not found")
    if "C" not in (t["role"] or "") and "P" not in (t["role"] or ""):
        raise HTTPException(400, f"{code} is not a customer")
    return t["id"]


@router.post("/api/projects", status_code=201)
def create_project(body: PrjIn, request: Request):
    if not (body.name or "").strip():
        raise HTTPException(400, "A project needs a name")
    if body.est is not None and body.est < 0:
        raise HTTPException(400, "An estimate cannot be negative")
    conn = begin_write(get_conn())
    try:
        with audit.track(conn, "prj", key=("num",)):
            pid = conn.execute(
                "INSERT INTO prj (num, name, trd, est, dstart, dend, note, cre, dcre) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (numbering.next_number(conn, "PR"), body.name.strip(), _customer(conn, body.customer), body.est,
                 body.dstart or None, body.dend or None, (body.note or "").strip() or None, auth.me_id(request),
                 auth.now())).lastrowid
            conn.commit()
        return _full(conn, pid)
    finally:
        conn.close()


@router.get("/api/projects/{num}")
def get_project(num: str):
    conn = get_conn()
    try:
        return _full(conn, find(conn, num)["id"])
    finally:
        conn.close()


@router.get("/api/projects/{num}/xlsx")
def project_xlsx(num: str):
    """The project in Excel: sheet 1 the figures, sheet 2 every line that counts (numbers stay numbers)."""
    import re
    from fastapi.responses import Response
    import xlsx
    conn = get_conn()
    try:
        d = _full(conn, find(conn, num)["id"])
    finally:
        conn.close()
    t = d["totals"]
    txt, amt = {"type": "txt"}, {"type": "amt"}
    head = [
        ["Project", d["num"] + " — " + d["name"]], ["Status", d["stat"]],
        ["Customer", ((d.get("trd_code") or "") + " " + (d.get("trd_name") or "")).strip()],
        ["Start", d.get("dstart")], ["End", d.get("dend")], ["Currency", d["cur"]], [None, None],
    ]
    kp = [("Budget (confirmed sales lines)", t["budget"]), ("Pipeline (quotations, draft orders)", t["pipeline"]),
          ("Estimated cost", t["estimate"]), ("Actual cost", t["actual"]), ("Committed", t["committed"]),
          ("Forecast cost", t["forecast"]), ("Forecast margin", t["margin"]), ("Invoiced", t["invoiced"]),
          ("Still to invoice", t["to_invoice"])]
    sum_rows = [[a, b] for a, b in head] + [[a, b] for a, b in kp]
    sum_rows = [[a, b] for a, b in sum_rows]
    # one column of text, one of amounts — dates and text sit in the first block as text
    cols1 = [{"label": "Project", "type": "txt", "width": 38}, {"label": " ", "type": "amt", "width": 40}]
    for r in sum_rows[:6]:
        r[1] = "" if r[1] is None else r[1]
    lines = d.get("rows") or []
    cols2 = [{"label": "What", "type": "txt"}, {"label": "Document", "type": "txt"}, {"label": "Line", "type": "int"},
             {"label": "Description", "type": "txt"}, {"label": "Budget", "type": "amt"}, {"label": "Actual", "type": "amt"},
             {"label": "Committed", "type": "amt"}, {"label": "Pipeline", "type": "amt"},
             {"label": "Ordered (info, not counted)", "type": "amt"}, {"label": "Invoiced", "type": "amt"},
             {"label": "Note", "type": "txt", "width": 70}]
    rows2 = [[r["kind"], r["doc"], r["line"], r["what"], r["budget"], r["actual"], r["committed"], r["pipeline"],
              r["ordered"], r["invoiced"], r["note"] or ""] for r in lines]
    tot2 = [None, None, None, None] + [round(sum(r[i] or 0 for r in rows2), 2) for i in range(4, 10)] + [None]
    data = xlsx.build_book([{"title": "Figures", "columns": cols1, "rows": [[a, b] for a, b in sum_rows], "filters": False},
                            {"title": "Lines", "columns": cols2, "rows": rows2, "totals": tot2}])
    safe = re.sub(r"[^A-Za-z0-9_-]+", "", d["num"]) or "project"
    return Response(content=data, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="{safe}-{date.today().isoformat()}.xlsx"'})


@router.patch("/api/projects/{num}")
def update_project(num: str, body: PrjIn):
    conn = begin_write(get_conn())
    try:
        p = find(conn, num)
        sets, vals = [], []
        if body.name is not None:
            if not body.name.strip():
                raise HTTPException(400, "A project needs a name")
            sets.append("name = ?"); vals.append(body.name.strip())
        if body.customer is not None or "customer" in body.clear:
            sets.append("trd = ?"); vals.append(None if "customer" in body.clear else _customer(conn, body.customer))
        for f in ("est", "dstart", "dend", "note"):
            v = getattr(body, f)
            if f in body.clear:
                sets.append(f"{f} = NULL")
            elif v is not None:
                if f == "est" and v < 0:
                    raise HTTPException(400, "An estimate cannot be negative")
                sets.append(f"{f} = ?"); vals.append(v.strip() if isinstance(v, str) else v)
        if body.stat is not None:
            st = body.stat.upper()
            if st not in ("OPEN", "CLOSED", "CANCELLED"):
                raise HTTPException(400, "A project is OPEN, CLOSED or CANCELLED")
            sets.append("stat = ?"); vals.append(st)
            sets.append("dclo = ?"); vals.append(auth.now() if st != "OPEN" else None)
        if sets:
            with audit.track(conn, "prj", "id = ?", (p["id"],), key=("num",)):
                conn.execute(f"UPDATE prj SET {', '.join(sets)} WHERE id = ?", (*vals, p["id"]))
                conn.commit()
        return _full(conn, p["id"])
    finally:
        conn.close()
