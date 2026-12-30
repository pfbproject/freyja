"""Freyja — MRP (material requirements planning) with bill of materials explosion.

A run, per location (each plant / warehouse plans on its own stock — no
transfers between them), over a horizon of weeks, worked out on the fly and
never stored: the proposals are only proposals until they are firmed into
planned manufacturing orders and draft POs.

  Gross requirements   confirmed customer orders not delivered (need date),
                       components of open manufacturing orders not issued yet
                       (start date), and the components of what MRP itself
                       plans to make (start date of that planned order).
  Scheduled receipts   open and draft purchase orders (expected date), open
                       manufacturing orders (due date), stock in transit.
  On hand              usable stock.

The parts are planned level by level (low-level code: a part is planned after
every part it goes into), so that what a planned order consumes is known
before its components are netted. For each part / location, day by day: on
hand + receipts − requirements. When it goes below zero:
  - a scheduled receipt due later is pulled in first (message: EXPEDITE),
  - for the rest a planned order is proposed — lot for lot, grouped per week
    (or per day), rounded to the supplier's minimum / multiple for a bought
    part, due on the day of the shortage. Its start: due − supplier lead time
    (bought), or the routing scheduled backward from the due day over the cost
    centres' working days (made: the same dates an MO would get). A start
    already past is flagged LATE.
A made part's planned order is exploded with the bill of materials valid on
its start (phantoms opened up, scrap included) into requirements for its
components, on its start.

Parts with an active restocking rule at the location (min / max, DDMRP...)
are left to Stock reordering by default: their requirements show, nothing is
proposed for them (include_rules=1 plans them too).
"""
import math
from datetime import date, timedelta
from typing import Optional

from fastapi import APIRouter, HTTPException, Request

import auth
import manufacturing as mfg
import purchasing
import units
from core import REORDER_LOC_TYPES, get_conn

router = APIRouter()

MADE = ("M", "BM")


def low_level_codes(conn):
    """{sku: deepest level it is found at in the released bills of materials} (0 = top, never a component)."""
    edges = {}
    for r in conn.execute("SELECT b.sku AS parent, l.sku AS comp FROM bml l JOIN bom b ON b.id = l.bom "
                          "WHERE b.stat = 'RELEASED'"):
        edges.setdefault(r["parent"], set()).add(r["comp"])
    llc = {}
    changed, n = True, 0
    while changed and n < 60:                 # a loop cannot be released; the bound is a safety net
        changed, n = False, n + 1
        for p, comps in edges.items():
            lp = llc.get(p, 0)
            for c in comps:
                if llc.get(c, 0) < lp + 1:
                    llc[c] = lp + 1
                    changed = True
    return llc


def _d(s, today):
    if not s:
        return today
    d = date.fromisoformat(s[:10])
    return max(d, today)


class _Run:
    def __init__(self, conn, loc_ids, weeks, lot, include_rules):
        self.conn, self.today = conn, date.today()
        self.end = self.today + timedelta(weeks=weeks)
        self.weeks, self.lot, self.include_rules = weeks, lot, include_rules
        self.loc_ids = loc_ids
        self.gross, self.recv = {}, {}            # (sku, loc) -> [{date, qty, src...}]
        self.onhand = {}
        self.planned, self.messages = [], []
        self.parts = {}
        self.info = {}
        self.llc = low_level_codes(conn)
        self.ruled = set()
        import reorder
        for r in conn.execute(f"SELECT sku, loc FROM res WHERE res IN ({','.join('?' * len(reorder.ACTIVE_RULE_CODES))})",
                              list(reorder.ACTIVE_RULE_CODES)):
            self.ruled.add((r["sku"], r["loc"]))
        self.locs = {r["id"]: dict(r) for r in conn.execute(
            f"SELECT id, full, name FROM loc WHERE id IN ({','.join('?' * len(loc_ids))})", loc_ids)}

    # ── inputs ──
    def part(self, sku):
        if sku not in self.info:
            p = self.conn.execute("SELECT sku, name, uni, ptyp, brd, kmake FROM par WHERE sku = ?", (sku,)).fetchone()
            self.info[sku] = dict(p) if p else {"sku": sku, "name": "?", "uni": None, "ptyp": "B", "brd": None, "kmake": 0}
        return self.info[sku]

    def add(self, book, sku, loc, d, qty, src):
        if loc not in self.locs or qty <= 1e-9:
            return
        book.setdefault((sku, loc), []).append(dict(src, date=d, qty=round(qty, units.QDEC)))

    def load(self):
        c, t = self.conn, self.today
        for r in c.execute("SELECT sku, loc, SUM(qty) AS q FROM stk WHERE sts = 'OK' GROUP BY sku, loc"):
            if r["loc"] in self.locs:
                self.onhand[(r["sku"], r["loc"])] = r["q"] or 0
        for r in c.execute("SELECT v.sku, v.loc, v.qty_open, v.dneed, v.dexp, v.num, v.line FROM v_so_line v WHERE v.qty_open > 0"):
            self.add(self.gross, r["sku"], r["loc"], _d(r["dneed"] or r["dexp"], t), r["qty_open"],
                     {"type": "SO", "num": r["num"], "ref": f"{r['num']} / {r['line']}", "past": bool((r["dneed"] or r["dexp"] or "9") < t.isoformat())})
        for r in c.execute("SELECT l.id, l.sku, l.loc, l.qty, o.num, o.msku, o.mstart FROM orl l JOIN orh o ON o.id = l.orh "
                           "WHERE o.type = 'MO' AND o.stat IN ('DRAFT','CONFIRMED','PARTIAL')"):
            issued = c.execute("SELECT COALESCE(SUM(ml.qty), 0) FROM mvl ml JOIN mvh mh ON mh.id = ml.mvh AND mh.type = 'MI' "
                               "WHERE ml.orl = ? AND ml.fcan = 0", (r["id"],)).fetchone()[0]
            self.add(self.gross, r["sku"], r["loc"], _d(r["mstart"], t), r["qty"] - issued,
                     {"type": "MO", "num": r["num"], "ref": f"{r['num']} ({r['msku']})"})
        for r in c.execute("SELECT sku, loc, po_num, line, qty_open, qty_draft, dexp, dneed, stat FROM v_po_line "
                           "WHERE qty_open > 0 OR qty_draft > 0"):
            q = r["qty_open"] or r["qty_draft"]
            self.add(self.recv, r["sku"], r["loc"], _d(r["dexp"] or r["dneed"], t), q,
                     {"type": "PO", "num": r["po_num"], "ref": f"{r['po_num']} / {r['line']}" + (" (draft)" if r["qty_draft"] else ""),
                      "orig": r["dexp"] or r["dneed"]})
        for r in c.execute("SELECT o.num, o.msku, o.loc, o.mdue, o.stat, o.mqty - COALESCE((SELECT SUM(ml.qty) FROM mvl ml "
                           "JOIN mvh mh ON mh.id = ml.mvh AND mh.type = 'MR' WHERE mh.mor = o.id AND ml.sku = o.msku AND ml.fcan = 0), 0) AS qleft "
                           "FROM orh o WHERE o.type = 'MO' AND o.stat IN ('DRAFT','CONFIRMED','PARTIAL')"):
            self.add(self.recv, r["msku"], r["loc"], _d(r["mdue"], t), r["qleft"],
                     {"type": "MO", "num": r["num"], "ref": r["num"] + (" (planned)" if r["stat"] == "DRAFT" else ""),
                      "orig": r["mdue"]})
        for r in c.execute("SELECT sku, loc, SUM(qty) AS q FROM stk WHERE sts = 'IT' GROUP BY sku, loc HAVING SUM(qty) > 0"):
            self.add(self.recv, r["sku"], r["loc"], t, r["q"], {"type": "IT", "num": None, "ref": "in transit", "orig": None})

    # ── how a part is replenished ──
    def source(self, sku):
        p = self.part(sku)
        ptyp = (p["ptyp"] or "B").upper()
        sup = self.conn.execute(
            "SELECT t.code, t.name, p.moq, p.mult, p.puni, p.pfac, COALESCE(p.lead, t.lead, 0) AS lead FROM v_psu p "
            "JOIN trd t ON t.id = p.trd WHERE p.sku = ? AND t.fact = 1 ORDER BY p.fdef DESC, t.name LIMIT 1", (sku,)).fetchone()
        if not sup and p["brd"]:
            sup = self.conn.execute(
                "SELECT t.code, t.name, NULL AS moq, NULL AS mult, NULL AS puni, NULL AS pfac, COALESCE(t.lead, 0) AS lead "
                "FROM cod c JOIN trd t ON t.id = c.sdef WHERE c.dom = 'par.brd' AND c.code = ? AND t.fact = 1", (p["brd"],)).fetchone()
        make = ptyp == "M" or (ptyp == "BM" and not sup) or (ptyp == "K" and bool(p.get("kmake")))
        return make, (dict(sup) if sup else None)

    def lot_qty(self, sku, need, sup, make):
        q = units.round_up(self.conn, sku, need)
        if not make and sup:
            pk = units.pack_of(sup["puni"], sup["pfac"], None, sup["moq"], sup["mult"])
            q, _ = purchasing.round_order_qty(q, pk["moq_su"], pk["mult_su"])
        return q

    def start_of(self, sku, qty, due, make, sup):
        """(start date, lead note) of an order due on `due`."""
        if not make:
            lead = int(sup["lead"] or 0) if sup else 0
            return due - timedelta(days=lead), f"{lead} days supplier lead time"
        r = mfg.applicable(self.conn, sku, due.isoformat(), "rtg")
        if not r:
            return due, "no routing — made on the day"
        import mo
        ops = [dict(o) for o in self.conn.execute("SELECT * FROM rto WHERE rtg = ? ORDER BY opr", (r["id"],))]
        s, _ = mo.schedule(self.conn, ops, qty, due.isoformat(), None)
        return date.fromisoformat(s), f"routing rev {r['rev']}"

    # ── netting ──
    def net(self, key):
        sku, loc = key
        t = self.today
        reqs = sorted((g for g in self.gross.get(key, []) if g["date"] <= self.end), key=lambda g: g["date"])
        recs = sorted((r for r in self.recv.get(key, []) if r["date"] <= self.end), key=lambda r: r["date"])
        recs = [dict(r, left=r["qty"]) for r in recs]
        make, sup = self.source(sku)
        ruled = key in self.ruled and not self.include_rules
        p = self.part(sku)
        oh = self.onhand.get(key, 0)
        events = sorted({g["date"] for g in reqs} | {r["date"] for r in recs})
        proj, used = oh, set()
        plan_rows = []

        def receive_on(d):
            nonlocal proj
            for r in recs:
                if r["date"] == d and id(r) not in used:
                    proj += r["left"]
                    used.add(id(r))

        i = 0
        while i < len(events):
            d = events[i]
            receive_on(d)
            day_req = [g for g in reqs if g["date"] == d]
            proj -= sum(g["qty"] for g in day_req)
            if proj < -1e-9 and ruled and not any(m["type"] == "RULE" and m["sku"] == sku and m["loc_id"] == loc
                                                  for m in self.messages):
                self.messages.append({"type": "RULE", "sku": sku, "loc_id": loc,
                                      "text": f"{sku} goes short ({proj:g}) on {d.isoformat()} — it has a restocking rule here, "
                                              "so it is left to Stock reordering (tick \"also parts with a restocking rule\" to plan it)"})
            if proj < -1e-9 and not ruled:
                # 1. pull in what is already on order for later
                for r in recs:
                    if proj >= -1e-9:
                        break
                    if r["date"] > d and id(r) not in used:
                        proj += r["left"]
                        used.add(id(r))
                        self.messages.append({"type": "EXPEDITE", "sku": sku, "loc_id": loc, "num": r["num"], "ref": r["ref"],
                                              "from": r["date"].isoformat(), "to": d.isoformat(), "qty": r["left"],
                                              "text": f"Bring {r['ref']} forward from {r['date'].isoformat()} to {d.isoformat()} "
                                                      f"({r['left']:g} {p['uni'] or ''})"})
                if proj < -1e-9:
                    # 2. plan: lot for lot, the shortages of the period in one order
                    end = d if self.lot == "day" else d + timedelta(days=6 - d.weekday())
                    low, pp = proj, proj
                    for d2 in events[i + 1:]:
                        if d2 > end:
                            break
                        pp += sum(r["left"] for r in recs if r["date"] == d2 and id(r) not in used)
                        pp -= sum(g["qty"] for g in reqs if g["date"] == d2)
                        low = min(low, pp)
                    need = round(-low, units.QDEC)
                    qty = self.lot_qty(sku, need, sup, make)
                    start, how = self.start_of(sku, qty, d, make, sup)
                    pegs = [{"type": g["type"], "ref": g["ref"], "date": g["date"].isoformat(), "qty": g["qty"]}
                            for g in reqs if d <= g["date"] <= end]
                    po = {"key": f"{sku}|{loc}|{d.isoformat()}", "sku": sku, "name": p["name"], "uni": p["uni"],
                          "loc_id": loc, "loc_full": self.locs[loc]["full"], "action": "MAKE" if make else "BUY",
                          "ptyp": p["ptyp"], "supplier": sup["code"] if sup and not make else None,
                          "supplier_name": sup["name"] if sup and not make else None,
                          "suppliers_ok": bool(sup), "qty": qty, "need": need, "due": d.isoformat(),
                          "start": start.isoformat(), "late": start < t, "how": how, "llc": self.llc.get(sku, 0),
                          "pegging": pegs}
                    if make:
                        b = mfg.applicable(self.conn, sku, max(start, t).isoformat())
                        po["bom_ok"] = bool(b)
                        if b:
                            import mo
                            for comp in mo.components(self.conn, b["id"], qty, max(start, t).isoformat()):
                                self.add(self.gross, comp["sku"], loc, max(start, t), comp["qty"],
                                         {"type": "PLN", "num": None, "ref": f"planned {sku} × {qty:g} due {d.isoformat()}"})
                        else:
                            self.messages.append({"type": "NOBOM", "sku": sku, "loc_id": loc,
                                                  "text": f"{sku} is made but has no released bill of materials — its components are not planned"})
                    elif not sup:
                        self.messages.append({"type": "NOSUP", "sku": sku, "loc_id": loc,
                                              "text": f"{sku} has no supplier — add one in Parts > Suppliers"})
                    if po["late"]:
                        self.messages.append({"type": "LATE", "sku": sku, "loc_id": loc,
                                              "text": f"{sku}: should have started {start.isoformat()} ({how}) to be there "
                                                      f"{d.isoformat()} — start it now and expedite"})
                    self.planned.append(po)
                    plan_rows.append(po)
                    proj += qty
            i += 1
        # receipts no requirement in the horizon needs
        if not ruled and recs:
            spare = proj
            for r in sorted(recs, key=lambda r: r["date"], reverse=True):
                if spare - r["left"] >= -1e-9 and r["type"] in ("PO", "MO") and r["left"] > 1e-9 and not reqs:
                    self.messages.append({"type": "EXCESS", "sku": sku, "loc_id": loc, "num": r["num"], "ref": r["ref"],
                                          "text": f"{r['ref']}: nothing in the horizon needs it — postpone or cancel?"})
                    spare -= r["left"]
        self.parts[f"{sku}|{loc}"] = self.timeline(key, oh, reqs, recs, plan_rows, ruled, make, sup)

    def timeline(self, key, oh, reqs, recs, plans, ruled, make, sup):
        n = self.weeks + 1
        d0 = self.today - timedelta(days=self.today.weekday())
        wk = lambda d: min(max((d - d0).days // 7, 0), n - 1)
        g, r, pl = [0.0] * n, [0.0] * n, [0.0] * n
        for x in reqs:
            g[wk(x["date"])] += x["qty"]
        for x in recs:
            r[wk(x["date"])] += x["qty"]
        for x in plans:
            pl[wk(date.fromisoformat(x["due"]))] += x["qty"]
        proj, p = [], oh
        for w in range(n):
            p += r[w] + pl[w] - g[w]
            proj.append(round(p, 3))
        p = self.part(key[0])
        return {"sku": key[0], "name": p["name"], "uni": p["uni"], "loc_id": key[1], "loc_full": self.locs[key[1]]["full"],
                "llc": self.llc.get(key[0], 0), "onhand": oh, "ruled": ruled, "make": make,
                "supplier": sup["code"] if sup else None,
                "weeks": [(d0 + timedelta(weeks=w)).isoformat() for w in range(n)],
                "gross": [round(x, 3) for x in g], "receipts": [round(x, 3) for x in r], "planned": [round(x, 3) for x in pl],
                "projected": proj,
                "requirements": [{"type": x["type"], "ref": x["ref"], "date": x["date"].isoformat(), "qty": x["qty"]} for x in reqs],
                "scheduled": [{"type": x["type"], "ref": x["ref"], "date": x["date"].isoformat(), "qty": x["qty"]} for x in recs]}

    def go(self):
        self.load()
        done = set()
        level = 0
        top = max([0] + list(self.llc.values()))
        while level <= top:
            keys = [k for k in list(self.gross.keys()) + list(self.recv.keys())
                    if k not in done and self.llc.get(k[0], 0) == level]
            for k in sorted(set(keys)):
                done.add(k)
                self.net(k)
            level += 1
        return self


@router.get("/api/mrp")
def run_mrp(request: Request, loc_id: Optional[int] = None, weeks: int = 13, lot: str = "week", include_rules: bool = False):
    weeks = max(1, min(weeks, 52))
    if lot not in ("week", "day"):
        raise HTTPException(400, "lot is week or day")
    conn = get_conn()
    try:
        own = [r["id"] for r in conn.execute(
            "SELECT l.id FROM loc l JOIN trd t ON t.id = l.trd "
            f"WHERE instr(t.role, 'O') > 0 AND l.type IN ({','.join('?' * len(REORDER_LOC_TYPES))})", REORDER_LOC_TYPES)]
        mine = auth.allowed_locs(auth.user_of(request))
        locs = [l for l in own if (mine is None or l in mine) and (not loc_id or l == loc_id)]
        if not locs:
            raise HTTPException(400, "No location of yours to plan")
        r = _Run(conn, locs, weeks, lot, include_rules).go()
        order = {"LATE": 0, "EXPEDITE": 1, "NOBOM": 2, "NOSUP": 3, "RULE": 4, "EXCESS": 5}
        return {"today": r.today.isoformat(), "end": r.end.isoformat(), "weeks": weeks, "lot": lot,
                "planned": sorted(r.planned, key=lambda p: (p["start"], p["llc"], p["sku"])),
                "messages": sorted(r.messages, key=lambda m: (order.get(m["type"], 9), m["sku"])),
                "parts": r.parts}
    finally:
        conn.close()
