"""Freyja — capacity planning (load vs capacity).

Capacity: the hours a cost centre (all its machines, shifts, efficiency) or a
labour type (all its people) has each day, from the working calendar —
manufacturing.day_hours, exactly what Cost centres & labour shows.

Load: what the manufacturing orders still have to do. For each operation of
an order that is planned, released or in progress:
  machine hours left  = setup (if nothing reported on it yet) + run x quantity
                        not reported good yet on that operation
  labour hours left   = the same with each labour line (x its people)
spread evenly over the working days of its cost centre between the
operation's planned start and end. An operation that should already be
finished (end before today) is not spread: its hours are LATE, shown apart —
they still have to be done and will land on the coming days.

Firm load = released and in progress orders; planned load = planned orders
(they can still move). Both count against the capacity.
"""
from datetime import date, timedelta
from typing import Optional

from fastapi import APIRouter, Request

import auth
import manufacturing as mfg
from core import get_conn, check_day

router = APIRouter()


def _workdays(res, kind, d1: date, d2: date, exc):
    out, d = [], d1
    while d <= d2:
        if mfg.day_hours(res, kind, d, exc) > 0:
            out.append(d)
        d += timedelta(days=1)
    return out


def op_left(conn, mo, op):
    """(machine hours left, {lab id: hours left}) of one operation of an order."""
    r = conn.execute("SELECT COUNT(*) AS n, COALESCE(SUM(qgood), 0) AS good FROM mcf WHERE mop = ? AND fcan = 0",
                     (op["id"],)).fetchone()
    if op["sub"]:
        return 0.0, {}                          # done by a subcontractor: no load here
    left = max((mo["mqty"] or 0) - r["good"], 0)
    started = r["n"] > 0
    if left <= 1e-9:
        return 0.0, {}
    mh = (0 if started else op["setup"]) + op["run"] * left
    lab = {}
    for m in conn.execute("SELECT * FROM mol WHERE mop = ?", (op["id"],)).fetchall():
        lab[m["lab"]] = lab.get(m["lab"], 0) + ((0 if started else m["setup"]) + m["run"] * left) * m["npeop"]
    return mh, lab


def load(conn, d0: date, weeks: int, loc_id=None, mine=None):
    """Weekly capacity and load per cost centre and per labour type, with the orders behind each figure."""
    exc = mfg._exceptions(conn)
    today = date.today()
    end = d0 + timedelta(weeks=weeks) - timedelta(days=1)
    res = {"ccn": {}, "lab": {}}
    for kind in ("ccn", "lab"):
        for r in conn.execute(f"SELECT * FROM {kind} WHERE fact = 1 ORDER BY code").fetchall():
            r = dict(r)
            cap = [round(sum(mfg.day_hours(r, kind, d0 + timedelta(weeks=w, days=k), exc) for k in range(7)), 2)
                   for w in range(weeks)]
            res[kind][r["id"]] = {"id": r["id"], "code": r["code"], "name": r["name"], "cap": cap,
                                  "firm": [0.0] * weeks, "planned": [0.0] * weeks, "late": 0.0, "after": 0.0,
                                  "orders": {}, "_row": r}

    def add(kind, rid, mo, op, hours_by_day, late_hours):
        t = res[kind].get(rid)
        if not t:
            return
        key = (mo["id"], op["opr"])
        o = t["orders"].get(key)
        if not o:
            o = t["orders"][key] = {"id": mo["id"], "num": mo["num"], "stat": mo["stat"], "msku": mo["msku"],
                                    "mqty": mo["mqty"], "opr": op["opr"], "op_name": op["name"], "dstart": op["dstart"],
                                    "dend": op["dend"], "mdue": mo["mdue"], "so_num": mo["so_num"],
                                    "hours": [0.0] * weeks, "late": 0.0, "after": 0.0}
        bucket = "planned" if mo["stat"] == "DRAFT" else "firm"
        if late_hours:
            t["late"] += late_hours
            o["late"] += late_hours
        for d, h in hours_by_day:
            w = (d - d0).days // 7
            if w < 0:              # before the window, not late (cannot happen: spread starts today at the earliest)
                continue
            if w >= weeks:
                t["after"] += h
                o["after"] += h
                continue
            t[bucket][w] += h
            o["hours"][w] += h

    sql = ("SELECT o.id, o.num, o.stat, o.msku, o.mqty, o.mdue, o.loc, s.num AS so_num FROM orh o "
           "LEFT JOIN orh s ON s.id = o.src WHERE o.type = 'MO' AND o.stat IN ('DRAFT','CONFIRMED','PARTIAL')")
    args = []
    if loc_id:
        sql += " AND o.loc = ?"; args.append(loc_id)
    if mine is not None:
        sql += f" AND o.loc IN ({','.join(str(int(x)) for x in mine) or 'NULL'})"
    for mo in conn.execute(sql, args).fetchall():
        for op in conn.execute("SELECT * FROM mop WHERE orh = ? ORDER BY opr", (mo["id"],)).fetchall():
            mh, lab = op_left(conn, mo, op)
            if mh <= 1e-9 and not any(v > 1e-9 for v in lab.values()):
                continue
            ds = date.fromisoformat(op["dstart"]) if op["dstart"] else today
            de = date.fromisoformat(op["dend"]) if op["dend"] else ds
            ccn = res["ccn"].get(op["ccn"])
            if de < today:
                add("ccn", op["ccn"], mo, op, [], mh)
                for lid, h in lab.items():
                    add("lab", lid, mo, op, [], h)
                continue
            days = _workdays(ccn["_row"], "ccn", max(ds, today), de, exc) if ccn else []
            days = days or [max(ds, today)]
            add("ccn", op["ccn"], mo, op, [(d, mh / len(days)) for d in days], 0)
            for lid, h in lab.items():
                add("lab", lid, mo, op, [(d, h / len(days)) for d in days], 0)

    out = {"weeks": [(d0 + timedelta(weeks=i)).isoformat() for i in range(weeks)], "start": d0.isoformat(),
           "end": end.isoformat(), "today": today.isoformat()}
    for kind in ("ccn", "lab"):
        rows = []
        for t in res[kind].values():
            t.pop("_row")
            load_w = [round(t["firm"][w] + t["planned"][w], 2) for w in range(weeks)]
            t["firm"] = [round(x, 2) for x in t["firm"]]
            t["planned"] = [round(x, 2) for x in t["planned"]]
            t["load"] = load_w
            t["pct"] = [round(load_w[w] / t["cap"][w] * 100) if t["cap"][w] else (None if not load_w[w] else 999)
                        for w in range(weeks)]
            t["late"] = round(t["late"], 2)
            t["after"] = round(t["after"], 2)
            t["total_cap"] = round(sum(t["cap"]), 2)
            t["total_load"] = round(sum(load_w), 2)
            t["over"] = [w for w in range(weeks) if t["cap"][w] and load_w[w] > t["cap"][w] + 1e-6
                         or (not t["cap"][w] and load_w[w] > 1e-6)]
            orders = []
            for o in t["orders"].values():
                o["hours"] = [round(h, 2) for h in o["hours"]]
                o["late"] = round(o["late"], 2)
                o["after"] = round(o["after"], 2)
                orders.append(o)
            t["orders"] = sorted(orders, key=lambda o: (o["dstart"] or "", o["num"], o["opr"]))
            rows.append(t)
        out[kind] = rows
    return out


@router.get("/api/mfg/load")
def get_load(request: Request, start: Optional[str] = None, weeks: int = 12, loc_id: Optional[int] = None):
    weeks = max(1, min(weeks, 52))
    d0 = date.fromisoformat(check_day(start)) if start else date.today()
    d0 = d0 - timedelta(days=d0.weekday())                  # Monday
    conn = get_conn()
    try:
        return load(conn, d0, weeks, loc_id, auth.allowed_locs(auth.user_of(request)))
    finally:
        conn.close()
