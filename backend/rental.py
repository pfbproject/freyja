"""Freyja — equipment rentals (Manufacturing > Equipment rentals).

A piece of equipment rented to finish a job (a press, a jig, a crane…) is a cost
centre ticked "rented" (ccn.frent): it only has hours while a rental runs, so the
capacity board shows where work is planned on it with no rental booked.

  Book       a rental RN26-0001: which equipment, from whom, from / to, the usable
             hours a day and the day rate -> a draft PO with one fee line RNT
             (the days); the PO is sent like any other.
  Use        operators report their hours on the equipment's operations as on any
             cost centre (at its planned rate: day rate / hours a day).
  Extend     kept longer: +n days on the same PO (a new RNT line).
  Incident   damage, over-usage: a fee line RNX on the same PO, charged to the MO
             where it happened.
  Return     the last day it was kept; kept beyond the booking adds the days.
  Settle     once back: the cost is shared over the MOs that used it (rna) —
               * the booked days by the hours each MO used,
               * the extra days by the REASON of the extension (cod rnt.rsn,
                 Text = MO / ALL / SUP): one MO pays (rework, material late,
                 customer change), all share by hours (absence, other), or the
                 rental company is claimed (equipment problem: nobody's MO),
               * each incident fee to its MO;
             each MO's actual cost is corrected by the difference with what its
             reports already booked (a closed MO: onto the stock it made, as its
             close variance). The reason is proposed (an absence in the labour
             calendar during the rental, else the MO that ran past the booking),
             a person confirms it.

Amounts are in the base currency.
"""
from datetime import date, timedelta
from typing import Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

import audit
import auth
import currency
import numbering
from core import get_conn, Day, begin_write

router = APIRouter()

OPEN_MO = ("DRAFT", "CONFIRMED", "PARTIAL")


def _today():
    return date.today().isoformat()


def _d(s):
    return date.fromisoformat(s)


# Rental days are counted on the equipment's working days (ccn.days, e.g. 12345 = Monday to Friday):
# 3 days from a Thursday end on the Monday. A rental company that charges every calendar day: 1234567.

def _wd(d, wdays):
    return str(d.isoweekday()) in (wdays or "1234567")


def _days(a, b, wdays="1234567"):
    """Working days from a to b, both included."""
    da, db = _d(a), _d(b)
    n = 0
    while da <= db:
        n += _wd(da, wdays)
        da += timedelta(days=1)
    return n


def _add_wdays(start, n, wdays, include_start=True):
    """The n-th working day counting from start (included), or after it (include_start=False)."""
    d = _d(start) if include_start else _d(start) + timedelta(days=1)
    k = 0
    for _ in range(3700):
        if _wd(d, wdays):
            k += 1
            if k >= n:
                return d.isoformat()
        d += timedelta(days=1)
    raise HTTPException(400, "The equipment has no working day — set its working days in Cost centres & labour")


def _r(x, n=2):
    return round(x or 0, n)


def _get(conn, rid):
    r = conn.execute(
        "SELECT r.*, c.code AS ccn_code, c.name AS ccn_name, c.nmach, c.eff, c.rate AS ccn_rate, c.days AS ccn_days, "
        "c.loc AS ccn_loc, t.code AS sup_code, "
        "t.name AS sup_name, l.full AS loc_full, o.num AS po_num, o.stat AS po_stat, o.cur AS po_cur, "
        "m.num AS xmo_num, u.code AS cre_code, v.code AS uset_code, d.code AS dep_code "
        "FROM rnt r JOIN ccn c ON c.id = r.ccn JOIN trd t ON t.id = r.sup JOIN loc l ON l.id = r.loc "
        "LEFT JOIN orh o ON o.id = r.po LEFT JOIN orh m ON m.id = r.xmo LEFT JOIN usr u ON u.id = r.cre "
        "LEFT JOIN usr v ON v.id = r.uset LEFT JOIN dep d ON d.id = r.dep WHERE r.id = ?", (rid,)).fetchone()
    if not r:
        raise HTTPException(404, "Rental not found")
    return r


def _find(conn, num_or_id):
    v = str(num_or_id).strip().upper()
    r = conn.execute("SELECT id FROM rnt WHERE num = ? OR CAST(id AS TEXT) = ?", (v, v)).fetchone()
    if not r:
        raise HTTPException(404, f"Rental {num_or_id} not found")
    return _get(conn, r["id"])


def _reason(conn, code):
    c = conn.execute("SELECT code, name, ref FROM cod WHERE dom = 'rnt.rsn' AND code = ? AND fact = 1", (code,)).fetchone()
    if not c:
        raise HTTPException(400, f"Unknown extension reason {code} (Parameters > Codes > Rental extension reasons)")
    return c


def _mo_by_num(conn, num):
    m = conn.execute("SELECT id, num, stat, loc FROM orh WHERE type = 'MO' AND num = ?", ((num or "").strip().upper(),)).fetchone()
    if not m:
        raise HTTPException(404, f"Manufacturing order {num} not found")
    return m


# ═════════════════════════════ The figures ═════════════════════════════

def _po_lines(conn, r):
    """The PO lines that pay for the rental: RNT (days) and RNX (incident fees), in base currency."""
    out = []
    for l in conn.execute(
            "SELECT l.*, h.num AS po_num, h.cur, h.stat AS po_stat, m.num AS rmo_num FROM orl l JOIN orh h ON h.id = l.orh "
            "LEFT JOIN orh m ON m.id = l.rmo WHERE l.rnt = ? AND h.stat <> 'CANCELLED' ORDER BY h.id, l.line",
            (r["id"],)).fetchall():
        amt = currency.to_base(conn, (l["qty"] or 0) * (l["price"] or 0), l["cur"]) or 0
        out.append({"po": l["po_num"], "line": l["line"], "fee": l["fee"], "qty": l["qty"], "price": l["price"],
                    "cur": l["cur"], "amount": _r(amt), "txt": l["txt"], "mo": l["rmo"], "mo_num": l["rmo_num"]})
    return out


def _usage(conn, r, end):
    """Machine hours reported on the equipment between the first day and `end`, per MO."""
    rows = conn.execute(
        "SELECT f.orh, o.num, o.msku, o.mqty, o.stat, SUM(f.mh) AS mh, SUM(f.mcost) AS mcost, MAX(f.ddoc) AS dlast, "
        "MIN(f.ddoc) AS dfirst FROM mcf f JOIN mop p ON p.id = f.mop JOIN orh o ON o.id = f.orh "
        "WHERE p.ccn = ? AND f.fcan = 0 AND f.ddoc BETWEEN ? AND ? GROUP BY f.orh ORDER BY MIN(f.ddoc), f.orh",
        (r["ccn"], r["dfrom"], end)).fetchall()
    return [dict(x) for x in rows]


def _absences(conn, a, b):
    """Labour calendar exceptions (or plant closures) cutting hours between a and b."""
    out = []
    for e in conn.execute(
            "SELECT m.*, l.code AS lab_code, l.name AS lab_name, l.hday FROM cal m LEFT JOIN lab l ON l.id = m.lab "
            "WHERE m.ccn IS NULL AND m.dfrom <= ? AND m.dto >= ? ORDER BY m.dfrom", (b, a)).fetchall():
        if e["lab"] is None or (e["hday"] is not None and e["hours"] < e["hday"]):
            who = f"{e['lab_code']} {e['lab_name']}" if e["lab"] else "the whole plant"
            out.append(f"{who}: {e['hours']:g} h a day from {e['dfrom']} to {e['dto']}" + (f" ({e['note']})" if e["note"] else ""))
    return out


def figures(conn, r, reason=None, mo_num=None):
    """Booked vs kept, the cost, who used it, the proposed reason and the split (preview, or the settled one)."""
    r = dict(r)
    today = _today()
    # hours count from the first day to the return (still here past the booking: up to today)
    end = r["dret"] or (max(r["dto"], today) if r["stat"] == "BOOKED" else r["dto"])
    wd = r["ccn_days"]
    booked = _days(r["dfrom"], r["dbook"], wd)
    current = _days(r["dfrom"], r["dto"], wd)
    kept = _days(r["dfrom"], r["dret"], wd) if r["dret"] else None
    lines = _po_lines(conn, r)
    rent = sum(l["amount"] for l in lines if l["fee"] == "RNT")
    rent_days = sum(l["qty"] or 0 for l in lines if l["fee"] == "RNT")
    base = rent * min(booked, rent_days) / rent_days if rent_days else 0
    ext = rent - base
    fees = [l for l in lines if l["fee"] == "RNX"]
    hours_avail = (kept or current) * r["hday"] * (r["nmach"] or 1) * (r["eff"] or 100) / 100
    use = _usage(conn, r, max(end, r["dfrom"]))
    used = sum(u["mh"] or 0 for u in use)

    # the reason of the extension: proposed, or the one chosen
    prop = None
    if current > booked or (kept and kept > booked):
        abs_ = _absences(conn, r["dfrom"], r["dbook"])
        late = [u for u in use if (u["dlast"] or "") > r["dbook"]]
        if abs_:
            prop = {"reason": "ABS", "mo": None, "why": "Absence in the labour calendar during the rental: " + "; ".join(abs_)}
        elif late:
            u = max(late, key=lambda u: (u["dlast"], u["mh"] or 0))
            prop = {"reason": "MO", "mo": u["num"],
                    "why": f"{u['num']} was still reporting on {u['dlast']}, after the booked end {r['dbook']}"}
        else:
            prop = {"reason": "OTH", "mo": None, "why": "Nothing in the reports or the calendar explains it"}
    rsn = reason or r["xrsn"] or (prop["reason"] if prop else None)
    rule = None
    if rsn:
        c = conn.execute("SELECT ref, name FROM cod WHERE dom = 'rnt.rsn' AND code = ?", (rsn,)).fetchone()
        rule = (c["ref"] if c else "ALL") or "ALL"
    xmo = None
    if rule == "MO":
        num = mo_num or r.get("xmo_num") or (prop["mo"] if prop and prop["reason"] == rsn else None)
        xmo = num.upper() if num else None

    # the split
    alloc = {u["orh"]: {"mo": u["orh"], "num": u["num"], "msku": u["msku"], "stat": u["stat"], "hours": _r(u["mh"], 3),
                        "share": round((u["mh"] or 0) / used * 100, 1) if used else 0, "base": 0.0, "ext": 0.0, "fee": 0.0,
                        "mach": _r(u["mcost"]), "dfirst": u["dfirst"], "dlast": u["dlast"]} for u in use}

    def row(mo_id, num):
        if mo_id not in alloc:
            m = conn.execute("SELECT msku, stat FROM orh WHERE id = ?", (mo_id,)).fetchone()
            alloc[mo_id] = {"mo": mo_id, "num": num, "msku": m["msku"] if m else None, "stat": m["stat"] if m else None,
                            "hours": 0, "share": 0, "base": 0.0, "ext": 0.0, "fee": 0.0, "mach": 0.0, "dfirst": None, "dlast": None}
        return alloc[mo_id]

    unallocated, to_claim = 0.0, 0.0
    for u in use:
        if used:
            alloc[u["orh"]]["base"] += base * (u["mh"] or 0) / used
    if not used:
        unallocated += base
    if ext:
        if rule == "SUP":
            to_claim += ext
        elif rule == "MO" and xmo:
            m = conn.execute("SELECT id FROM orh WHERE type = 'MO' AND num = ?", (xmo,)).fetchone()
            if m:
                row(m["id"], xmo)["ext"] += ext
            else:
                unallocated += ext
        elif used:
            for u in use:
                alloc[u["orh"]]["ext"] += ext * (u["mh"] or 0) / used
        else:
            unallocated += ext
    for f in fees:
        if f["mo"]:
            row(f["mo"], f["mo_num"])["fee"] += f["amount"]
        else:
            unallocated += f["amount"]
    settled = {a["mo"]: dict(a) for a in conn.execute("SELECT * FROM rna WHERE rnt = ?", (r["id"],))} \
        if r["stat"] == "SETTLED" else None
    split = []
    for a in alloc.values():
        if settled is not None and a["mo"] in settled:
            s = settled[a["mo"]]
            a.update(base=s["base"], ext=s["ext"], fee=s["fee"], mach=s["mach"], hours=s["hours"])
        a["total"] = _r(a["base"] + a["ext"] + a["fee"])
        a["adj"] = _r(a["total"] - a["mach"])
        for k in ("base", "ext", "fee"):
            a[k] = _r(a[k])
        split.append(a)
    total = rent + sum(f["amount"] for f in fees)
    out = {
        "booked_days": booked, "current_days": current, "kept_days": kept, "extra_days": max(current - booked, 0),
        "invoiced_days": rent_days, "rent": _r(rent), "base": _r(base), "ext": _r(ext),
        "fees": fees, "fees_total": _r(sum(f["amount"] for f in fees)), "total": _r(total),
        "hours_avail": _r(hours_avail, 1), "hours_used": _r(used, 2),
        "utilisation": round(used / hours_avail * 100, 1) if hours_avail else None,
        "idle_hours": _r(max(hours_avail - used, 0), 1),
        "idle_cost": _r(rent * max(hours_avail - used, 0) / hours_avail) if hours_avail else 0,
        "per_hour": _r(total / used) if used else None,
        "planned_per_hour": _r(r["drate"] / r["hday"]) if r["hday"] else None,
        "usage": split, "proposal": prop, "reason": rsn, "reason_rule": rule, "reason_mo": xmo,
        "unallocated": _r(unallocated), "to_claim": _r(to_claim), "lines": lines,
    }
    out["alerts"] = alerts(conn, r) if r["stat"] in ("BOOKED", "RETURNED") else []
    return out


def alerts(conn, r):
    """What needs a decision on a running rental."""
    today = _today()
    out = []
    if r["stat"] == "BOOKED":
        left = []
        for o in conn.execute(
                "SELECT p.id, p.opr, p.name, p.dstart, p.dend, o.id AS mo, o.num, o.mqty, o.stat FROM mop p "
                "JOIN orh o ON o.id = p.orh WHERE p.ccn = ? AND o.type = 'MO' AND o.stat IN ('DRAFT','CONFIRMED','PARTIAL')",
                (r["ccn"],)).fetchall():
            good = conn.execute("SELECT COALESCE(SUM(qgood), 0) FROM mcf WHERE mop = ? AND fcan = 0", (o["id"],)).fetchone()[0]
            if good < (o["mqty"] or 0) - 1e-9:
                left.append(o)
        late = [o for o in left if (o["dend"] or "") > r["dto"]]
        if today > r["dto"]:
            out.append({"level": "err", "text": f"Booked until {r['dto']} — still here? Every day kept is invoiced: "
                                                 "extend it or record the return."})
        elif left and _days(today, r["dto"]) <= 2:
            out.append({"level": "warn", "text": f"Ends {r['dto']} and {len(left)} operation(s) still to do on it: "
                                                  + ", ".join(f"{o['num']} op {o['opr']}" for o in left[:6])
                                                  + " — extend, or rush them."})
        if late:
            out.append({"level": "warn", "text": "Planned to finish after the rental ends: "
                                                  + ", ".join(f"{o['num']} op {o['opr']} (ends {o['dend']})" for o in late[:6])
                                                  + " — this will extend the rental."})
        if _d(today) >= _d(r["dfrom"]) + timedelta(days=2):
            since = (min(_d(today), _d(r["dto"])) - timedelta(days=1)).isoformat()
            busy = conn.execute("SELECT 1 FROM mcf f JOIN mop p ON p.id = f.mop WHERE p.ccn = ? AND f.fcan = 0 "
                                "AND f.ddoc >= ?", (r["ccn"], since)).fetchone()
            if not busy and today <= r["dto"]:
                out.append({"level": "warn", "text": f"Nothing reported on it since {since} — return it early?"})
    elif r["stat"] == "RETURNED":
        out.append({"level": "info", "text": "Back — check the supplier's invoice, then settle the cost over the MOs."})
    return out


def uncovered(conn):
    """Operations of open MOs planned on a rented equipment on days no rental covers."""
    out = []
    import manufacturing as mfg
    exc = mfg._exceptions(conn)
    for c in conn.execute("SELECT * FROM ccn WHERE frent = 1 AND fact = 1").fetchall():
        c = dict(c)
        for o in conn.execute(
                "SELECT p.opr, p.name, p.dstart, p.dend, o.id AS mo, o.num, o.stat FROM mop p JOIN orh o ON o.id = p.orh "
                "WHERE p.ccn = ? AND o.type = 'MO' AND o.stat IN ('DRAFT','CONFIRMED','PARTIAL') AND p.dstart IS NOT NULL "
                "ORDER BY p.dstart", (c["id"],)).fetchall():
            d, e = _d(o["dstart"]), _d(o["dend"] or o["dstart"])
            if e < date.today():
                continue
            miss = []
            while d <= e:
                if mfg.day_hours(c, "ccn", d, exc) <= 0:
                    miss.append(d.isoformat())
                d += timedelta(days=1)
            if miss:
                out.append({"ccn": c["code"], "ccn_name": c["name"], "mo": o["mo"], "num": o["num"], "stat": o["stat"],
                            "opr": o["opr"], "op_name": o["name"], "dstart": o["dstart"], "dend": o["dend"],
                            "days": len(miss), "first": miss[0], "last": miss[-1]})
    return out


def _full(conn, r, reason=None, mo_num=None):
    return dict(r) | figures(conn, r, reason, mo_num) | {"cur": currency.base_code(conn)}


# ═════════════════════════════ Reading ═════════════════════════════

@router.get("/api/rentals")
def list_rentals(stat: Optional[str] = None, ccn: Optional[str] = None, limit: int = 200):
    conn = get_conn()
    try:
        sql, args = "SELECT r.id FROM rnt r JOIN ccn c ON c.id = r.ccn WHERE 1 = 1", []
        if stat == "OPEN":
            sql += " AND r.stat IN ('BOOKED','RETURNED')"
        elif stat and stat != "ALL":
            sql += " AND r.stat = ?"; args.append(stat)
        if ccn:
            sql += " AND c.code = ?"; args.append(ccn.strip().upper())
        out = []
        for (i,) in conn.execute(sql + " ORDER BY r.dfrom DESC, r.id DESC LIMIT ?", (*args, limit)).fetchall():
            r = _get(conn, i)
            f = figures(conn, r)
            out.append({k: r[k] for k in ("id", "num", "stat", "ccn_code", "ccn_name", "sup_code", "sup_name", "dfrom", "dto",
                                          "dbook", "dret", "hday", "drate", "po", "po_num", "loc_full", "xrsn", "dep_code")}
                       | {k: f[k] for k in ("booked_days", "current_days", "kept_days", "extra_days", "total", "hours_avail",
                                            "hours_used", "utilisation", "alerts")}
                       | {"mos": len([u for u in f["usage"] if u["hours"]])})
        return {"rentals": out, "uncovered": uncovered(conn), "cur": currency.base_code(conn),
                "equipment": [dict(c) for c in conn.execute(
                    "SELECT c.id, c.code, c.name, c.rate, c.loc, c.days, l.full AS loc_full FROM ccn c "
                    "LEFT JOIN loc l ON l.id = c.loc WHERE c.frent = 1 AND c.fact = 1 ORDER BY c.code")]}
    finally:
        conn.close()


@router.get("/api/rentals/reasons")
def reasons_stats(months: int = 12):
    """Extra days and their cost by reason, over the settled rentals of the last months: where the money goes."""
    since = (date.today() - timedelta(days=30 * max(1, min(months, 60)))).isoformat()
    conn = get_conn()
    try:
        out = {}
        for r in conn.execute("SELECT id FROM rnt WHERE stat = 'SETTLED' AND dfrom >= ?", (since,)).fetchall():
            x = _get(conn, r["id"])
            f = figures(conn, x)
            if not f["extra_days"]:
                continue
            k = x["xrsn"] or "?"
            o = out.setdefault(k, {"reason": k, "rentals": 0, "days": 0, "cost": 0.0})
            o["rentals"] += 1; o["days"] += f["extra_days"]; o["cost"] += f["ext"]
        names = {c["code"]: c["name"] for c in conn.execute("SELECT code, name FROM cod WHERE dom = 'rnt.rsn'")}
        rows = sorted(out.values(), key=lambda o: -o["days"])
        tot = sum(o["days"] for o in rows)
        for o in rows:
            o["name"] = names.get(o["reason"], o["reason"])
            o["cost"] = _r(o["cost"])
            o["pct"] = round(o["days"] / tot * 100) if tot else 0
        return {"since": since, "reasons": rows, "days": tot, "cur": currency.base_code(conn)}
    finally:
        conn.close()


@router.get("/api/rentals/{num}")
def get_rental(num: str, reason: Optional[str] = None, mo: Optional[str] = None):
    """The rental follow-up. reason / mo: preview the split with another extension reason before settling."""
    conn = get_conn()
    try:
        return _full(conn, _find(conn, num), reason, mo)
    finally:
        conn.close()


# ═════════════════════════════ Booking and the PO ═════════════════════════════

class RentalIn(BaseModel):
    ccn: str                           # the rented equipment (cost centre code, ticked rented)
    supplier: str                      # third party code
    dfrom: str
    days: int
    hday: float = 8
    drate: float                       # price per day, base currency
    loc_id: Optional[int] = None       # the plant (empty = the equipment's)
    note: Optional[str] = None


def _add_line(conn, r, fee, qty, price_base, txt, rmo=None):
    """A fee line on the rental's PO (in the PO's currency). A closed PO opens again."""
    po = conn.execute("SELECT * FROM orh WHERE id = ?", (r["po"],)).fetchone()
    if not po or po["stat"] == "CANCELLED":
        raise HTTPException(400, f"The PO of {r['num']} is cancelled — no line can go on it")
    rate = currency.rate_between(conn, currency.base_code(conn), po["cur"]) or 1.0
    line = (conn.execute("SELECT MAX(line) FROM orl WHERE orh = ?", (po["id"],)).fetchone()[0] or 0) + 1
    conn.execute("INSERT INTO orl (orh, line, ltyp, loc, qty, price, fee, txt, dexp, dneed, rnt, rmo) "
                 "VALUES (?, ?, 'F', ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                 (po["id"], line, r["loc"], qty, round(price_base * rate, 4), fee, txt, r["dfrom"], r["dfrom"], r["id"], rmo))
    if po["stat"] == "CLOSED":
        conn.execute("UPDATE orh SET stat = 'PARTIAL' WHERE id = ?", (po["id"],))
    return line


@router.post("/api/rentals", status_code=201)
def book_rental(body: RentalIn, request: Request):
    import purchasing
    conn = begin_write(get_conn())
    try:
        c = conn.execute("SELECT * FROM ccn WHERE code = ? COLLATE NOCASE", (body.ccn.strip(),)).fetchone()
        if not c:
            raise HTTPException(404, f"Cost centre {body.ccn} not found")
        if not c["frent"]:
            raise HTTPException(400, f"{c['code']} is not rented equipment — tick 'Rented' on it in Cost centres & labour")
        s = conn.execute("SELECT id, code, role FROM trd WHERE code = ? COLLATE NOCASE", (body.supplier.strip(),)).fetchone()
        if not s or "S" not in (s["role"] or ""):
            raise HTTPException(400, f"{body.supplier} is not a supplier")
        if body.days < 1 or body.hday <= 0 or body.hday > 24 or body.drate < 0:
            raise HTTPException(400, "At least 1 day, 0–24 hours a day, a day rate of 0 or more")
        try:
            _d(body.dfrom)
        except ValueError:
            raise HTTPException(400, "A start date like 2026-10-12")
        if not _wd(_d(body.dfrom), c["days"]):
            raise HTTPException(400, f"{body.dfrom} is not a working day of {c['code']} (working days {c['days']}) — "
                                     "start on one, or change its working days in Cost centres & labour")
        dto = _add_wdays(body.dfrom, body.days, c["days"])
        clash = conn.execute("SELECT num, dfrom, COALESCE(dret, dto) AS dend FROM rnt WHERE ccn = ? AND stat <> 'CANCELLED' "
                             "AND dfrom <= ? AND COALESCE(dret, dto) >= ?", (c["id"], dto, body.dfrom)).fetchone()
        if clash:
            raise HTTPException(400, f"{c['code']} is already rented then ({clash['num']}, {clash['dfrom']} → {clash['dend']})")
        loc_id = body.loc_id or c["loc"]
        if not loc_id:
            raise HTTPException(400, "Pick the plant it is for")
        loc = conn.execute("SELECT l.id, l.trd, l.cur FROM loc l WHERE l.id = ?", (loc_id,)).fetchone()
        if not loc:
            raise HTTPException(404, "Plant not found")
        auth.check_loc(request, loc["id"])
        me = auth.me_id(request)
        num = numbering.next_number(conn, "RN")
        rid = conn.execute(
            "INSERT INTO rnt (num, own, loc, ccn, sup, dfrom, dto, dbook, hday, drate, note, cre) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (num, loc["trd"], loc["id"], c["id"], s["id"], body.dfrom, dto, dto, body.hday, body.drate,
             (body.note or "").strip() or None, me)).lastrowid
        cur = purchasing._po_currency(conn, s["id"], None, loc["cur"])
        po_num = numbering.next_number(conn, "PO")
        po = conn.execute("INSERT INTO orh (num, type, stat, trd, own, cur, dcrea, cre, note) VALUES (?, 'PO', 'DRAFT', ?, ?, ?, ?, ?, ?)",
                          (po_num, s["id"], loc["trd"], cur, _today(), me, f"Equipment rental {num} — {c['code']} {c['name']}")).lastrowid
        conn.execute("UPDATE rnt SET po = ? WHERE id = ?", (po, rid))
        # the planned cost per hour of the equipment follows the rate (what the reports book meanwhile)
        conn.execute("UPDATE ccn SET rate = ? WHERE id = ?", (round(body.drate / body.hday, 4), c["id"]))
        r = _get(conn, rid)
        _add_line(conn, r, "RNT", body.days, body.drate, f"{num} — rental of {c['code']} {c['name']}, {body.dfrom} → {dto} "
                                                        f"({body.days} day{'s' if body.days > 1 else ''})")
        conn.commit()
        return _full(conn, _get(conn, rid))
    finally:
        conn.close()


class ExtendIn(BaseModel):
    days: int
    note: Optional[str] = None


@router.post("/api/rentals/{num}/extend")
def extend_rental(num: str, body: ExtendIn):
    conn = begin_write(get_conn())
    try:
        r = _find(conn, num)
        if r["stat"] != "BOOKED":
            raise HTTPException(400, f"{r['num']} is {r['stat'].lower()} — it cannot be extended")
        if body.days < 1:
            raise HTTPException(400, "At least 1 day")
        dto = _add_wdays(r["dto"], body.days, r["ccn_days"], include_start=False)
        clash = conn.execute("SELECT num FROM rnt WHERE ccn = ? AND id <> ? AND stat <> 'CANCELLED' AND dfrom <= ? "
                             "AND COALESCE(dret, dto) > ?", (r["ccn"], r["id"], dto, r["dto"])).fetchone()
        if clash:
            raise HTTPException(400, f"{r['ccn_code']} is rented again from {clash['num']} — it cannot be kept that long")
        with audit.track(conn, "rnt", "id = ?", (r["id"],), key=("num",)):
            conn.execute("UPDATE rnt SET dto = ? WHERE id = ?", (dto, r["id"]))
            _add_line(conn, r, "RNT", body.days, r["drate"],
                      f"{r['num']} — kept {body.days} more day{'s' if body.days > 1 else ''}, until {dto}"
                      + (f" ({body.note.strip()})" if (body.note or "").strip() else ""))
            conn.commit()
        return _full(conn, _get(conn, r["id"]))
    finally:
        conn.close()


class FeeIn(BaseModel):
    mo: str                            # the MO it is charged to (number)
    amount: float                      # base currency
    txt: str


@router.post("/api/rentals/{num}/fee")
def add_fee(num: str, body: FeeIn):
    """Damage, over-usage… a fee line RNX on the rental's PO, charged to the MO where it happened."""
    conn = begin_write(get_conn())
    try:
        r = _find(conn, num)
        if r["stat"] in ("SETTLED", "CANCELLED"):
            raise HTTPException(400, f"{r['num']} is {r['stat'].lower()}")
        if body.amount <= 0 or not (body.txt or "").strip():
            raise HTTPException(400, "An amount above zero and what it is for")
        m = _mo_by_num(conn, body.mo)
        _add_line(conn, r, "RNX", 1, body.amount, f"{r['num']} — {body.txt.strip()} ({m['num']})", m["id"])
        conn.commit()
        return _full(conn, _get(conn, r["id"]))
    finally:
        conn.close()


class ReturnIn(BaseModel):
    dret: Optional[Day] = None         # the last day it was kept (empty = today)


@router.post("/api/rentals/{num}/return")
def return_rental(num: str, body: ReturnIn):
    """Back to the rental company. Kept beyond the booking: the extra days go on the PO (they will be invoiced)."""
    conn = begin_write(get_conn())
    try:
        r = _find(conn, num)
        if r["stat"] != "BOOKED":
            raise HTTPException(400, f"{r['num']} is {r['stat'].lower()}")
        dret = body.dret or _today()
        if dret < r["dfrom"]:
            raise HTTPException(400, "It cannot go back before it arrived")
        wd = r["ccn_days"]
        extra = _days(r["dto"], dret, wd) - _wd(_d(r["dto"]), wd) if dret > r["dto"] else 0
        # back before the end of an extension: the days added and not used come off the PO (the booked
        # days are paid whatever happens) — the last extension lines first
        keep_to = max(dret, r["dbook"])
        surplus = _days(keep_to, r["dto"], wd) - _wd(_d(keep_to), wd) if r["dto"] > keep_to else 0
        with audit.track(conn, "rnt", "id = ?", (r["id"],), key=("num",)):
            if surplus > 0:
                ext = conn.execute("SELECT l.id, l.qty FROM orl l JOIN orh h ON h.id = l.orh WHERE l.rnt = ? AND l.fee = 'RNT' "
                                   "AND h.stat <> 'CANCELLED' ORDER BY l.id DESC", (r["id"],)).fetchall()[:-1]   # never the booking
                for l in ext:
                    if surplus <= 0:
                        break
                    cut = min(surplus, int(l["qty"]))
                    if cut >= l["qty"]:
                        conn.execute("DELETE FROM orl WHERE id = ?", (l["id"],))
                    else:
                        conn.execute("UPDATE orl SET qty = ? WHERE id = ?", (l["qty"] - cut, l["id"]))
                    surplus -= cut
                conn.execute("UPDATE rnt SET dto = ? WHERE id = ?", (max(dret, r["dbook"]), r["id"]))
            if extra > 0:
                _add_line(conn, r, "RNT", extra, r["drate"],
                          f"{r['num']} — kept {extra} more day{'s' if extra > 1 else ''}, returned {dret}")
                conn.execute("UPDATE rnt SET dto = ? WHERE id = ?", (dret, r["id"]))
            conn.execute("UPDATE rnt SET stat = 'RETURNED', dret = ? WHERE id = ?", (dret, r["id"]))
            conn.commit()
        return _full(conn, _get(conn, r["id"]))
    finally:
        conn.close()


class SettleIn(BaseModel):
    reason: Optional[str] = None       # why it was kept longer (cod rnt.rsn); required when it was
    mo: Optional[str] = None           # the MO that pays the extra days (reasons with rule MO)
    note: Optional[str] = None


@router.post("/api/rentals/{num}/settle")
def settle_rental(num: str, body: SettleIn, request: Request):
    import mo as mo_mod
    conn = begin_write(get_conn())
    try:
        r = _find(conn, num)
        if r["stat"] != "RETURNED":
            raise HTTPException(400, f"{r['num']} is {r['stat'].lower()} — record the return first")
        f0 = figures(conn, r)
        reason, xmo = None, None
        if f0["extra_days"]:
            if not body.reason:
                raise HTTPException(400, f"Kept {f0['extra_days']} day(s) longer than booked — say why "
                                         "(it decides who pays them)")
            c = _reason(conn, body.reason.strip().upper())
            reason = c["code"]
            if (c["ref"] or "ALL") == "MO":
                if not body.mo:
                    raise HTTPException(400, f"{c['name']}: which MO caused it?")
                xmo = _mo_by_num(conn, body.mo)
        f = figures(conn, r, reason, xmo["num"] if xmo else None)
        rows = [a for a in f["usage"] if a["total"] or a["mach"]]
        with audit.track(conn, "rnt", "id = ?", (r["id"],), key=("num",)):
            conn.execute("DELETE FROM rna WHERE rnt = ?", (r["id"],))
            for a in rows:
                h = conn.execute("SELECT * FROM orh WHERE id = ?", (a["mo"],)).fetchone()
                post = "WIP"                    # open MO: in its machine cost, settled at its close
                if h["stat"] == "CLOSED" and abs(a["adj"]) > 1e-6:
                    # already closed: the correction goes where its close variance went (the stock, else a variance)
                    onstk = mo_mod._revalue(conn, h["msku"], h["own"], h["loc"], a["adj"])
                    post = "STK" if abs(onstk - a["adj"]) < 0.01 else "VAR"
                conn.execute("INSERT INTO rna (rnt, mo, hours, base, ext, fee, mach, adj, post) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                             (r["id"], a["mo"], a["hours"], a["base"], a["ext"], a["fee"], a["mach"], a["adj"], post))
            conn.execute("UPDATE rnt SET stat = 'SETTLED', xrsn = ?, xmo = ?, xnote = ?, dset = ?, uset = ? WHERE id = ?",
                         (reason, xmo["id"] if xmo else None, (body.note or "").strip() or None, auth.now(),
                          auth.me_id(request), r["id"]))
            conn.commit()
        return _full(conn, _get(conn, r["id"]))
    finally:
        conn.close()


@router.post("/api/rentals/{num}/cancel")
def cancel_rental(num: str):
    """Not needed after all: before anything was reported on it. Its draft PO goes with it."""
    conn = begin_write(get_conn())
    try:
        r = _find(conn, num)
        if r["stat"] != "BOOKED":
            raise HTTPException(400, f"{r['num']} is {r['stat'].lower()}")
        if _usage(conn, r, r["dto"]):
            raise HTTPException(400, "Hours are reported on it — record its return instead")
        with audit.track(conn, "rnt", "id = ?", (r["id"],), key=("num",)):
            conn.execute("UPDATE rnt SET stat = 'CANCELLED' WHERE id = ?", (r["id"],))
            po = conn.execute("SELECT id, stat FROM orh WHERE id = ?", (r["po"],)).fetchone()
            if po and po["stat"] == "DRAFT":
                conn.execute("UPDATE orh SET stat = 'CANCELLED' WHERE id = ?", (po["id"],))
            conn.commit()
        return _full(conn, _get(conn, r["id"]))
    finally:
        conn.close()


def mo_rentals(conn, mo_id):
    """For the MO screen: the rentals whose cost it carries (settled), with the correction made."""
    return [dict(x) for x in conn.execute(
        "SELECT a.*, r.num, c.code AS ccn_code FROM rna a JOIN rnt r ON r.id = a.rnt JOIN ccn c ON c.id = r.ccn "
        "WHERE a.mo = ? ORDER BY r.id", (mo_id,))]
