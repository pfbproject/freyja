"""Freyja — S&OP (sales and operations planning).

Once a month, per product family (the part category, par.ctg), the people who
sell, buy, make and pay look at the same figures and agree on a plan:

  history        12 months back: sold (deliveries − returns, units and value
                 at the order price in the base currency), made (production
                 receipts), bought (supplier receipts)
  orders         confirmed customer orders not delivered, by month needed
                 (overdue ones in the current month); open purchase and
                 manufacturing orders, by month expected
  demand plan    typed per month — no forecasting engine: the screen offers
                 to start it from the last 3 months, the same month last year
                 or the orders. The demand used is the plan, never less than
                 the orders already booked.
  supply plan    typed per month (what will be made or bought); empty = the
                 orders already open.
  inventory      projected from today's stock: + supply − demand, month by month
  financials     revenue (average selling price of the last 12 months), cost
                 (today's average cost), margin, inventory value
  rough-cut      the supply plan × the hours one unit of the family takes on
  capacity       each cost centre and labour type (the routings of its made
                 parts, weighted by what each sells, setup spread over the
                 batch of the bill of materials), against the calendar's hours

A scenario holds a full set of plans; one is the official plan (fbase), the
others are what-ifs that can be compared side by side. The decisions of each
review go into the decision log, with an owner and a due date.
"""
from datetime import date, timedelta
from typing import List, Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

import audit
import auth
import currency
import manufacturing as mfg
from core import get_conn, Day

router = APIRouter()

FAM = "COALESCE(p.ctg, '')"


def _ym(d: date) -> str:
    return d.strftime("%Y-%m")


def _add_months(ym: str, n: int) -> str:
    y, m = int(ym[:4]), int(ym[5:7]) - 1 + n
    return f"{y + m // 12:04d}-{m % 12 + 1:02d}"


def _month_days(ym):
    d = date(int(ym[:4]), int(ym[5:7]), 1)
    while _ym(d) == ym:
        yield d
        d += timedelta(days=1)


def _base_scenario(conn):
    r = conn.execute("SELECT id FROM sops WHERE fbase = 1").fetchone()
    if r:
        return r["id"]
    sid = conn.execute("INSERT INTO sops (name, note, fbase, dcre) VALUES ('Official plan', 'Created with the first review', 1, ?)",
                       (audit.now(),)).lastrowid
    conn.commit()
    return sid


def _loc_sql(alias, loc_id):
    return (f" AND {alias}.loc = {int(loc_id)}" if loc_id else "")


class Family:
    """Every figure of one family, month by month, for one scenario."""

    def __init__(self, conn, fam, sid, loc_id, past=12, future=12):
        self.conn, self.fam, self.sid, self.loc = conn, fam, sid, loc_id
        today = date.today()
        self.cur = _ym(today)
        self.months = [_add_months(self.cur, i) for i in range(-past, future)]
        self.first = self.months[0]
        self.parts = [dict(r) for r in conn.execute(
            f"SELECT p.sku, p.ptyp, p.name FROM par p WHERE {FAM} = ?", (fam,))]
        self.skus = [p["sku"] for p in self.parts]

    def _by_month(self, sql, args):
        out = {}
        for r in self.conn.execute(sql, args):
            o = out.setdefault(r["ym"], [0.0, 0.0, 0.0])
            o[0] += r["q"] or 0
            o[1] += r["v"] or 0
            o[2] += (r["c"] if "c" in r.keys() else 0) or 0
        return out

    def compute(self):
        c, fam, loc = self.conn, self.fam, self.loc
        start = self.first + "-01"
        rate = "COALESCE((SELECT rate FROM cur WHERE code = oh.cur), 1)"
        sales = self._by_month(
            f"""SELECT substr(h.ddoc, 1, 7) AS ym,
                       SUM(CASE WHEN h.type = 'DC' THEN l.qty ELSE -l.qty END) AS q,
                       SUM(CASE WHEN h.type = 'DC' THEN 1 ELSE -1 END * l.qty
                           * COALESCE(o.price * (1 - COALESCE(o.disc, 0) / 100.0), 0) * {rate}) AS v,
                       SUM(CASE WHEN h.type = 'DC' THEN 1 ELSE -1 END * l.qty * COALESCE(l.val, 0)) AS c
                FROM mvl l JOIN mvh h ON h.id = l.mvh AND h.type IN ('DC', 'RC') JOIN par p ON p.sku = l.sku
                LEFT JOIN orl o ON o.id = l.orl LEFT JOIN orh oh ON oh.id = o.orh
                WHERE l.fcan = 0 AND {FAM} = ? AND h.ddoc >= ?{_loc_sql('h', loc)} GROUP BY ym""", (fam, start))
        made = self._by_month(
            f"""SELECT substr(h.ddoc, 1, 7) AS ym, SUM(l.qty) AS q, 0 AS v FROM mvl l JOIN mvh h ON h.id = l.mvh AND h.type = 'MR'
                JOIN orh o ON o.id = h.mor AND o.sws IS NULL JOIN par p ON p.sku = l.sku WHERE l.fcan = 0 AND {FAM} = ? AND h.ddoc >= ?{_loc_sql('h', loc)} GROUP BY ym""",
            (fam, start))
        bought = self._by_month(
            f"""SELECT substr(h.ddoc, 1, 7) AS ym, SUM(CASE WHEN h.type = 'RS' THEN l.qty ELSE -l.qty END) AS q, 0 AS v
                FROM mvl l JOIN mvh h ON h.id = l.mvh AND h.type IN ('RS', 'RT') JOIN par p ON p.sku = l.sku
                WHERE l.fcan = 0 AND {FAM} = ? AND h.ddoc >= ?{_loc_sql('h', loc)} GROUP BY ym""", (fam, start))
        orders = {}
        for r in c.execute(
                f"""SELECT COALESCE(v.dneed, v.dexp) AS d, v.qty_open AS q,
                           v.qty_open * COALESCE(v.price * (1 - COALESCE(v.disc, 0) / 100.0), 0) * {rate} AS v
                    FROM v_so_line v JOIN par p ON p.sku = v.sku JOIN orh oh ON oh.id = v.so
                    WHERE v.qty_open > 0 AND {FAM} = ?{_loc_sql('v', loc)}""", (fam,)):
            ym = max((r["d"] or self.cur)[:7], self.cur)
            o = orders.setdefault(ym, [0.0, 0.0])
            o[0] += r["q"]
            o[1] += r["v"] or 0
        opensup = {}
        for r in c.execute(
                f"""SELECT COALESCE(v.dexp, v.dneed) AS d, v.qty_open + v.qty_draft AS q FROM v_po_line v JOIN par p ON p.sku = v.sku
                    WHERE (v.qty_open > 0 OR v.qty_draft > 0) AND {FAM} = ?{_loc_sql('v', loc)}""", (fam,)):
            ym = max((r["d"] or self.cur)[:7], self.cur)
            opensup[ym] = opensup.get(ym, 0) + r["q"]
        for r in c.execute(
                f"""SELECT o.mdue AS d, o.mqty - COALESCE((SELECT SUM(ml.qty) FROM mvl ml JOIN mvh mh ON mh.id = ml.mvh
                       AND mh.type = 'MR' WHERE mh.mor = o.id AND ml.sku = o.msku AND ml.fcan = 0), 0) AS q
                    FROM orh o JOIN par p ON p.sku = o.msku
                    WHERE o.type = 'MO' AND o.stat IN ('DRAFT','CONFIRMED','PARTIAL') AND {FAM} = ?{_loc_sql('o', loc)}""", (fam,)):
            if r["q"] > 0:
                ym = max((r["d"] or self.cur)[:7], self.cur)
                opensup[ym] = opensup.get(ym, 0) + r["q"]
        st = c.execute(f"""SELECT COALESCE(SUM(s.qty), 0) AS q, COALESCE(SUM(s.qty * s.val), 0) AS v FROM stk s
                           JOIN par p ON p.sku = s.sku WHERE {FAM} = ? AND s.sts IN ('OK', 'IT'){_loc_sql('s', loc)}""",
                       (fam,)).fetchone()
        plan = {r["ym"]: dict(r) for r in c.execute("SELECT ym, dem, sup, note FROM sopv WHERE sops = ? AND fam = ?",
                                                     (self.sid, fam))}
        # unit price and unit cost
        hq = sum(v[0] for k, v in sales.items() if k < self.cur and k >= _add_months(self.cur, -12))
        hv = sum(v[1] for k, v in sales.items() if k < self.cur and k >= _add_months(self.cur, -12))
        hc = sum(v[2] for k, v in sales.items() if k < self.cur and k >= _add_months(self.cur, -12))
        self.price = round(hv / hq, 4) if hq > 0 and hv > 0 else None
        self.unit_cost = round(st["v"] / st["q"], 4) if st["q"] > 0 else (round(hc / hq, 4) if hq > 0 and hc > 0 else None)
        self.stock_q, self.stock_v = round(st["q"], 3), round(st["v"], 2)
        self.sales_12 = round(hq, 3)

        rows, inv = [], st["q"]
        for ym in self.months:
            s = sales.get(ym, [0, 0, 0])
            p = plan.get(ym, {})
            o = orders.get(ym, [0, 0])
            r = {"ym": ym, "past": ym < self.cur, "current": ym == self.cur,
                 "sales_q": round(s[0], 3), "sales_v": round(s[1], 2), "cogs": round(s[2], 2),
                 "made_q": round(made.get(ym, [0])[0], 3), "bought_q": round(bought.get(ym, [0])[0], 3),
                 "orders_q": round(o[0], 3), "orders_v": round(o[1], 2), "open_sup": round(opensup.get(ym, 0), 3),
                 "dem": p.get("dem"), "sup": p.get("sup"), "note": p.get("note")}
            if ym >= self.cur:
                done_s = s[0] if ym == self.cur else 0                     # sold already this month
                done_m = (r["made_q"] + r["bought_q"]) if ym == self.cur else 0
                dem = max((r["dem"] - done_s) if r["dem"] is not None else 0, r["orders_q"], 0)
                sup = max(r["sup"] - done_m, 0) if r["sup"] is not None else r["open_sup"]
                inv = inv + sup - dem
                r["dem_used"], r["sup_used"] = round(dem, 3), round(sup, 3)
                r["inv_q"] = round(inv, 3)
                r["inv_v"] = round(inv * self.unit_cost, 2) if self.unit_cost is not None else None
                r["rev"] = round((dem + done_s) * self.price, 2) if self.price is not None else None
                r["cost"] = round((dem + done_s) * self.unit_cost, 2) if self.unit_cost is not None else None
                r["margin"] = round(r["rev"] - r["cost"], 2) if r["rev"] is not None and r["cost"] is not None else None
            rows.append(r)
        self.rows = rows
        return self

    def hours_per_unit(self):
        """{('ccn'|'lab', id): hours one unit of the family takes there} — routings of the made parts weighted
        by their sales of the last 12 months (equally when nothing sold), bought parts take none."""
        c, today = self.conn, date.today().isoformat()
        if not self.parts:
            return {}
        w = {r["sku"]: r["q"] for r in c.execute(
            f"""SELECT l.sku, SUM(CASE WHEN h.type = 'DC' THEN l.qty ELSE -l.qty END) AS q FROM mvl l
                JOIN mvh h ON h.id = l.mvh AND h.type IN ('DC','RC') JOIN par p ON p.sku = l.sku
                WHERE l.fcan = 0 AND {FAM} = ? AND h.ddoc >= ? GROUP BY l.sku""",
            (self.fam, (date.today() - timedelta(days=365)).isoformat()))}
        if not any((v or 0) > 0 for v in w.values()):
            w = {p["sku"]: 1 for p in self.parts}
        tot = sum(max(v or 0, 0) for v in w.values()) or 1
        out = {}
        for p in self.parts:
            share = max(w.get(p["sku"]) or 0, 0) / tot
            if not share or (p["ptyp"] or "B").upper() not in ("M", "BM"):
                continue
            rt = mfg.applicable(c, p["sku"], today, "rtg")
            if not rt:
                continue
            b = mfg.applicable(c, p["sku"], today)
            batch = (b["qty"] if b and b["qty"] else 1) or 1
            for o in c.execute("SELECT * FROM rto WHERE rtg = ? AND sub IS NULL", (rt["id"],)).fetchall():
                out[("ccn", o["ccn"])] = out.get(("ccn", o["ccn"]), 0) + share * (o["run"] + o["setup"] / batch)
                for l in c.execute("SELECT * FROM rtl WHERE rto = ?", (o["id"],)).fetchall():
                    out[("lab", l["lab"])] = out.get(("lab", l["lab"]), 0) + share * (l["run"] + l["setup"] / batch) * l["npeop"]
        return out


def _capacity(conn, months):
    """{('ccn'|'lab', id): [hours per month]} with code / name."""
    exc = mfg._exceptions(conn)
    out = {}
    for kind in ("ccn", "lab"):
        for r in conn.execute(f"SELECT * FROM {kind} WHERE fact = 1 ORDER BY code").fetchall():
            r = dict(r)
            out[(kind, r["id"])] = {"kind": kind, "id": r["id"], "code": r["code"], "name": r["name"],
                                    "cap": [round(sum(mfg.day_hours(r, kind, d, exc) for d in _month_days(ym)), 1)
                                            for ym in months]}
    return out


def families(conn, loc_id=None):
    since = (date.today() - timedelta(days=365)).isoformat()
    rows = conn.execute(
        f"""SELECT {FAM} AS fam, COUNT(*) AS nparts,
                   SUM(CASE WHEN UPPER(COALESCE(p.ptyp, 'B')) IN ('M','BM') THEN 1 ELSE 0 END) AS nmade,
                   (SELECT COALESCE(SUM(CASE WHEN h.type = 'DC' THEN l.qty ELSE -l.qty END), 0) FROM mvl l
                      JOIN mvh h ON h.id = l.mvh AND h.type IN ('DC','RC') JOIN par q ON q.sku = l.sku
                      WHERE l.fcan = 0 AND COALESCE(q.ctg, '') = {FAM} AND h.ddoc >= ?{_loc_sql('h', loc_id)}) AS sold12,
                   (SELECT COALESCE(SUM(v.qty_open), 0) FROM v_so_line v JOIN par q ON q.sku = v.sku
                      WHERE COALESCE(q.ctg, '') = {FAM} AND v.qty_open > 0{_loc_sql('v', loc_id)}) AS orders,
                   (SELECT COALESCE(SUM(s.qty), 0) FROM stk s JOIN par q ON q.sku = s.sku
                      WHERE COALESCE(q.ctg, '') = {FAM} AND s.sts = 'OK'{_loc_sql('s', loc_id)}) AS stock,
                   (SELECT COUNT(*) FROM sopv x WHERE x.fam = {FAM}) AS nplan
            FROM par p GROUP BY fam ORDER BY fam = '', fam""", (since,)).fetchall()
    return [dict(r) for r in rows if r["sold12"] or r["orders"] or r["stock"] or r["nplan"] or r["nmade"]]


def rccp(conn, sid, loc_id=None, future=12):
    """Rough-cut capacity: every family's supply plan × its hours per unit, per cost centre / labour type and month."""
    cur = _ym(date.today())
    months = [_add_months(cur, i) for i in range(future)]
    cap = _capacity(conn, months)
    res = {k: dict(v, load=[0.0] * future, fams={}) for k, v in cap.items()}
    for f in families(conn, loc_id):
        fam = Family(conn, f["fam"], sid, loc_id, past=0, future=future).compute()
        hpu = fam.hours_per_unit()
        for key, h in hpu.items():
            if key not in res:
                continue
            per = [round(r["sup_used"] * h, 2) for r in fam.rows]
            if not any(per):
                continue
            t = res[key]
            t["load"] = [round(a + b, 2) for a, b in zip(t["load"], per)]
            t["fams"][f["fam"]] = {"hpu": round(h, 4), "load": per}
    out = []
    for t in res.values():
        t["pct"] = [round(l / c * 100) if c else (999 if l else None) for l, c in zip(t["load"], t["cap"])]
        t["over"] = [i for i, (l, c) in enumerate(zip(t["load"], t["cap"])) if l > c + 1e-6]
        t["fams"] = [dict(v, fam=k) for k, v in sorted(t["fams"].items())]
        out.append(t)
    return {"months": months, "rows": sorted(out, key=lambda t: (t["kind"], t["code"]))}


# ═════════════════════════════ Endpoints ═════════════════════════════

def _sid(conn, sops):
    if sops:
        if not conn.execute("SELECT 1 FROM sops WHERE id = ?", (sops,)).fetchone():
            raise HTTPException(404, "Scenario not found")
        return sops
    return _base_scenario(conn)


@router.get("/api/sop/families")
def get_families(loc_id: Optional[int] = None):
    conn = get_conn()
    try:
        return families(conn, loc_id)
    finally:
        conn.close()


@router.get("/api/sop/review")
def review(fam: str = "", sops: Optional[int] = None, loc_id: Optional[int] = None, past: int = 12, future: int = 12):
    past, future = max(0, min(past, 24)), max(1, min(future, 24))
    conn = get_conn()
    try:
        sid = _sid(conn, sops)
        f = Family(conn, fam, sid, loc_id, past, future).compute()
        cap = _capacity(conn, [r["ym"] for r in f.rows if not r["past"]])
        rc = []
        for key, h in f.hours_per_unit().items():
            if key in cap:
                fut = [r for r in f.rows if not r["past"]]
                rc.append(dict(cap[key], hpu=round(h, 4), load=[round(r["sup_used"] * h, 2) for r in fut]))
        return {"fam": fam, "sops": sid, "cur": currency.base_code(conn), "current": f.cur,
                "parts": len(f.parts), "made": sum(1 for p in f.parts if (p["ptyp"] or "B").upper() in ("M", "BM")),
                "price": f.price, "unit_cost": f.unit_cost, "stock_q": f.stock_q, "stock_v": f.stock_v,
                "sales_12": f.sales_12, "rows": f.rows, "rccp": sorted(rc, key=lambda t: (t["kind"], t["code"])),
                "decisions": [dict(r) for r in conn.execute(
                    "SELECT d.*, u.code AS cre_code FROM sopd d LEFT JOIN usr u ON u.id = d.cre "
                    "WHERE (d.fam = ? OR d.fam IS NULL) ORDER BY d.stat <> 'OPEN', d.id DESC LIMIT 50", (fam,))]}
    finally:
        conn.close()


@router.get("/api/sop/rccp")
def get_rccp(sops: Optional[int] = None, loc_id: Optional[int] = None, future: int = 12):
    conn = get_conn()
    try:
        return dict(rccp(conn, _sid(conn, sops), loc_id, max(1, min(future, 24))), sops=_sid(conn, sops))
    finally:
        conn.close()


@router.get("/api/sop/compare")
def compare(ids: str, loc_id: Optional[int] = None, future: int = 12):
    """Scenarios side by side, every family together: demand, supply, revenue, margin, inventory value, overloads."""
    try:
        sids = [int(x) for x in ids.split(",") if x.strip()][:4]
    except ValueError:
        raise HTTPException(400, "ids: scenario ids separated by commas")
    conn = get_conn()
    try:
        sids = [s for s in sids if conn.execute("SELECT 1 FROM sops WHERE id = ?", (s,)).fetchone()]
        fams = families(conn, loc_id)
        out = []
        for sid in sids:
            s = conn.execute("SELECT id, name, fbase FROM sops WHERE id = ?", (sid,)).fetchone()
            if not s:
                continue
            tot = None
            for f in fams:
                fam = Family(conn, f["fam"], sid, loc_id, past=0, future=future).compute()
                if tot is None:
                    tot = {k: [0.0] * len(fam.rows) for k in ("dem", "sup", "rev", "margin", "inv_v")}
                    months = [r["ym"] for r in fam.rows]
                for i, r in enumerate(fam.rows):
                    tot["dem"][i] += r["dem_used"]
                    tot["sup"][i] += r["sup_used"]
                    tot["rev"][i] += r["rev"] or 0
                    tot["margin"][i] += r["margin"] or 0
                    tot["inv_v"][i] += r["inv_v"] or 0
            rc = rccp(conn, sid, loc_id, future)
            out.append({"id": s["id"], "name": s["name"], "fbase": s["fbase"],
                        "totals": {k: [round(x, 2) for x in v] for k, v in (tot or {}).items()},
                        "overloads": [{"code": t["code"], "kind": t["kind"], "months": [rc["months"][i] for i in t["over"]]}
                                      for t in rc["rows"] if t["over"]]})
        return {"months": rc["months"] if sids else [], "cur": currency.base_code(conn), "scenarios": out}
    finally:
        conn.close()


class PlanRow(BaseModel):
    ym: str
    dem: Optional[float] = None
    sup: Optional[float] = None
    note: Optional[str] = None


class PlanIn(BaseModel):
    sops: Optional[int] = None
    fam: str = ""
    rows: List[PlanRow]


@router.put("/api/sop/plan")
def save_plan(body: PlanIn):
    conn = get_conn()
    try:
        sid = _sid(conn, body.sops)
        for r in body.rows:
            if len(r.ym) != 7 or r.ym[4] != "-":
                raise HTTPException(400, f"Month {r.ym}: YYYY-MM")
            for v in (r.dem, r.sup):
                if v is not None and v < 0:
                    raise HTTPException(400, f"{r.ym}: a plan cannot be negative")
        trk = audit.track(conn, "sopv", "sops = ? AND fam = ?", (sid, body.fam)).start()
        for r in body.rows:
            note = (r.note or "").strip() or None
            if r.dem is None and r.sup is None and not note:
                conn.execute("DELETE FROM sopv WHERE sops = ? AND fam = ? AND ym = ?", (sid, body.fam, r.ym))
            else:
                conn.execute("INSERT INTO sopv (sops, fam, ym, dem, sup, note) VALUES (?, ?, ?, ?, ?, ?) "
                             "ON CONFLICT (sops, fam, ym) DO UPDATE SET dem = excluded.dem, sup = excluded.sup, note = excluded.note",
                             (sid, body.fam, r.ym, r.dem, r.sup, note))
        conn.commit()
        trk.done()
        return {"ok": True, "sops": sid}
    finally:
        conn.close()


@router.get("/api/sop/scenarios")
def list_scenarios():
    conn = get_conn()
    try:
        _base_scenario(conn)
        return [dict(r) for r in conn.execute(
            "SELECT s.*, u.code AS cre_code, (SELECT COUNT(*) FROM sopv v WHERE v.sops = s.id) AS ncells "
            "FROM sops s LEFT JOIN usr u ON u.id = s.cre ORDER BY s.fbase DESC, s.name")]
    finally:
        conn.close()


class ScnIn(BaseModel):
    name: Optional[str] = None
    note: Optional[str] = None
    copy_from: Optional[int] = None
    fbase: Optional[bool] = None


@router.post("/api/sop/scenarios", status_code=201)
def new_scenario(body: ScnIn, request: Request):
    name = (body.name or "").strip()
    if not name:
        raise HTTPException(400, "Give the scenario a name")
    conn = get_conn()
    try:
        if conn.execute("SELECT 1 FROM sops WHERE name = ?", (name,)).fetchone():
            raise HTTPException(400, f"A scenario is already called {name}")
        src = body.copy_from or _base_scenario(conn)
        trk = audit.track(conn, "sops", "name = ?", (name,)).start()
        sid = conn.execute("INSERT INTO sops (name, note, src, cre, dcre) VALUES (?, ?, ?, ?, ?)",
                           (name, (body.note or "").strip() or None, src, auth.me_id(request), audit.now())).lastrowid
        conn.execute("INSERT INTO sopv (sops, fam, ym, dem, sup, note) SELECT ?, fam, ym, dem, sup, note FROM sopv WHERE sops = ?",
                     (sid, src))
        conn.commit()
        trk.done()
        return dict(conn.execute("SELECT * FROM sops WHERE id = ?", (sid,)).fetchone())
    finally:
        conn.close()


@router.patch("/api/sop/scenarios/{sid}")
def edit_scenario(sid: int, body: ScnIn, request: Request):
    conn = get_conn()
    try:
        s = conn.execute("SELECT * FROM sops WHERE id = ?", (sid,)).fetchone()
        if not s:
            raise HTTPException(404, "Scenario not found")
        if body.fbase and not auth.can(request, "SOP", 3):
            raise HTTPException(403, "Choosing the official plan needs S&OP level 3")
        trk = audit.track(conn, "sops").start()
        if body.name is not None:
            name = body.name.strip()
            if not name:
                raise HTTPException(400, "Give the scenario a name")
            if conn.execute("SELECT 1 FROM sops WHERE name = ? AND id <> ?", (name, sid)).fetchone():
                raise HTTPException(400, f"A scenario is already called {name}")
            conn.execute("UPDATE sops SET name = ? WHERE id = ?", (name, sid))
        if body.note is not None:
            conn.execute("UPDATE sops SET note = ? WHERE id = ?", (body.note.strip() or None, sid))
        if body.fbase:
            conn.execute("UPDATE sops SET fbase = CASE WHEN id = ? THEN 1 ELSE 0 END", (sid,))
        conn.commit()
        trk.done()
        return dict(conn.execute("SELECT * FROM sops WHERE id = ?", (sid,)).fetchone())
    finally:
        conn.close()


@router.delete("/api/sop/scenarios/{sid}")
def delete_scenario(sid: int):
    conn = get_conn()
    try:
        s = conn.execute("SELECT * FROM sops WHERE id = ?", (sid,)).fetchone()
        if not s:
            raise HTTPException(404, "Scenario not found")
        if s["fbase"]:
            raise HTTPException(400, "The official plan cannot be deleted — make another scenario official first")
        trk = audit.tracks(audit.track(conn, "sops", "id = ?", (sid,)), audit.track(conn, "sopv", "sops = ?", (sid,))).start()
        conn.execute("UPDATE sopd SET sops = NULL WHERE sops = ?", (sid,))
        conn.execute("UPDATE sops SET src = NULL WHERE src = ?", (sid,))
        conn.execute("DELETE FROM sopv WHERE sops = ?", (sid,))
        conn.execute("DELETE FROM sops WHERE id = ?", (sid,))
        conn.commit()
        trk.done()
        return {"ok": True}
    finally:
        conn.close()


@router.get("/api/sop/decisions")
def list_decisions(stat: Optional[str] = None, fam: Optional[str] = None):
    conn = get_conn()
    try:
        sql = ("SELECT d.*, u.code AS cre_code, s.name AS scn_name FROM sopd d LEFT JOIN usr u ON u.id = d.cre "
               "LEFT JOIN sops s ON s.id = d.sops WHERE 1 = 1")
        args = []
        if stat and stat != "ALL":
            sql += " AND d.stat = ?"; args.append(stat)
        if fam is not None:
            sql += " AND (d.fam = ? OR d.fam IS NULL)"; args.append(fam)
        return [dict(r) for r in conn.execute(sql + " ORDER BY d.stat <> 'OPEN', d.due IS NULL, d.due, d.id DESC", args)]
    finally:
        conn.close()


class DecIn(BaseModel):
    ym: Optional[str] = None
    sops: Optional[int] = None
    fam: Optional[str] = None
    txt: Optional[str] = None
    owner: Optional[str] = None
    due: Optional[Day] = None
    stat: Optional[str] = None


@router.post("/api/sop/decisions", status_code=201)
def add_decision(body: DecIn, request: Request):
    txt = (body.txt or "").strip()
    if not txt:
        raise HTTPException(400, "Write the decision")
    conn = get_conn()
    try:
        trk = audit.track(conn, "sopd").start()
        did = conn.execute("INSERT INTO sopd (ym, sops, fam, txt, owner, due, cre, dcre) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                           (body.ym or _ym(date.today()), body.sops, body.fam, txt, (body.owner or "").strip() or None,
                            body.due or None, auth.me_id(request), audit.now())).lastrowid
        conn.commit()
        trk.done()
        return dict(conn.execute("SELECT * FROM sopd WHERE id = ?", (did,)).fetchone())
    finally:
        conn.close()


@router.patch("/api/sop/decisions/{did}")
def edit_decision(did: int, body: DecIn):
    conn = get_conn()
    try:
        d = conn.execute("SELECT * FROM sopd WHERE id = ?", (did,)).fetchone()
        if not d:
            raise HTTPException(404, "Decision not found")
        if body.stat and body.stat not in ("OPEN", "DONE", "DROPPED"):
            raise HTTPException(400, "Status is OPEN, DONE or DROPPED")
        with audit.track(conn, "sopd", "id = ?", (did,)):
            for col in ("txt", "owner", "due"):
                v = getattr(body, col)
                if v is not None:
                    conn.execute(f"UPDATE sopd SET {col} = ? WHERE id = ?", (v.strip() or None, did))
            if body.stat:
                conn.execute("UPDATE sopd SET stat = ?, dclo = ? WHERE id = ?",
                             (body.stat, None if body.stat == "OPEN" else audit.now(), did))
            conn.commit()
        return dict(conn.execute("SELECT * FROM sopd WHERE id = ?", (did,)).fetchone())
    finally:
        conn.close()
