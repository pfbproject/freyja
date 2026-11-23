"""Freyja — DDMRP buffers (reorder rules 60, 61, 62).

A buffer belongs to a part at a location: its reorder rule points to a buffer
profile (par1 = the profile number) and may carry a manual average daily usage
(par2, 0 = calculated) and a lead time typed by hand (par3, 0 = the supplier's).

    ADU      average daily usage, as set in Parameters > DDMRP:
               past     customer deliveries less returns over the last N days
               forward  open customer orders due within the next M days
               blended  a weighted mix of the two
             or the manual value; then x the demand adjustment factor (DAF)
             active that day for the part / location (seasonality, promotions)
    DLT      decoupled lead time: par3 when typed, else the default supplier's

  Rule 60 — standard DDMRP
    yellow = ADU x DLT
    red    = ADU x DLT x lead time factor x (1 + variability factor)
    green  = the largest of: ADU x DLT x lead time factor, the supplier's minimum
             order quantity, ADU x order cycle days (profile)
  Rule 61 — Poisson, for slow and lumpy parts where ADU x DLT is a fraction
    yellow = ADU x DLT (the mean lead time demand)
    red    = the Poisson quantity covering lead time demand at the profile's
             service level, less yellow: top of yellow = that quantity
    green  = as rule 60
  Rule 62 — Poisson, fixed lots: as 61, green = one lot (the supplier's
    multiple, else its minimum), and orders are whole lots

    TOR / TOY / TOG = top of red / yellow / green

Frozen zones: the zones are not recalculated on every screen. "Recalculate now"
(Parameters > DDMRP) writes a proposal per buffer (table ddq) showing old and
new; only the lines validated replace the current zones (table ddb, which keeps
every validated set with its dates — the history the charts draw). A buffer
never validated, or whose rule changed since, is calculated live and flagged.

Net flow position = on hand + in transit + on order + draft orders - qualified
demand (customer orders past due or due today, plus the spikes due within the
horizon; a spike is an order line of at least the spike threshold, a share of
the red zone). Order when the net flow position is at or below the top of
yellow: the quantity is the top of green less the net flow position (the reorder
rounds it to the supplier's minimum and multiple like every other rule).

Execution: the stock on hand is projected day by day over the lead time
(receipts at their expected date, consumption = the larger of the customer
orders due and ADU x days); the first day it falls to half the red zone or
below zero raises an on-hand alert."""
import math
from datetime import date, datetime, timedelta, timezone
from statistics import NormalDist
from typing import List, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

import audit
import units
from core import get_conn

router = APIRouter()

RULES = (60, 61, 62)
DEFAULTS = {"ddmrp.adu_days": 90, "ddmrp.spike_pct": 50, "ddmrp.horizon": 0,
            "ddmrp.adu_fwd_days": 30, "ddmrp.adu_blend": 50}
METHODS = ("PAST", "FWD", "BLEND")
PROFILE_SEEDS = [
    (1, "Purchased — short lead time, low variability", 70, 25, 0),
    (2, "Purchased — medium lead time, medium variability", 50, 50, 0),
    (3, "Purchased — long lead time, high variability", 30, 75, 0),
    (4, "Manufactured — short lead time, low variability", 70, 25, 0),
    (5, "Manufactured — medium lead time, medium variability", 50, 50, 0),
    (6, "Manufactured — long lead time, high variability", 30, 75, 0),
]
CODE_DES = {
    60: "par1 = buffer profile number (Parameters > DDMRP), par2 = ADU typed by hand (0 = calculated), "
        "par3 = lead time in days typed by hand (0 = from the supplier)",
    61: "As 60, red zone from a Poisson distribution at the profile's service level — slow, lumpy parts",
    62: "As 61, ordered in whole lots: green = one lot (supplier multiple, else minimum)",
}


def seed(conn):
    if not conn.execute("SELECT 1 FROM ddp LIMIT 1").fetchone():
        conn.executemany("INSERT INTO ddp (id, name, ltf, vf, occ) VALUES (?, ?, ?, ?, ?)", PROFILE_SEEDS)
    elif not conn.execute("SELECT 1 FROM ddp WHERE name LIKE 'Manufactured%'").fetchone():
        # 4.9: the manufactured profiles come with DDMRP for made parts (numbered after the user's own)
        conn.executemany("INSERT INTO ddp (name, ltf, vf, occ) VALUES (?, ?, ?, ?)", [p[1:] for p in PROFILE_SEEDS[3:]])
    for code, des in CODE_DES.items():
        conn.execute("UPDATE cod SET des = ? WHERE dom = 'res.res' AND code = ? AND "
                     "(des LIKE 'Stub%' OR des LIKE 'par1 = buffer%' OR des LIKE 'As 6%')", (des, str(code)))
    conn.commit()


def settings_of(conn) -> dict:
    out = dict(DEFAULTS)
    for k in DEFAULTS:
        r = conn.execute("SELECT val FROM cfg WHERE key = ?", (k,)).fetchone()
        if r and r[0] not in (None, ""):
            try:
                out[k] = float(r[0])
            except ValueError:
                pass
    m = conn.execute("SELECT val FROM cfg WHERE key = 'ddmrp.adu_method'").fetchone()
    return {"adu_days": int(out["ddmrp.adu_days"]), "spike_pct": out["ddmrp.spike_pct"],
            "horizon": int(out["ddmrp.horizon"]), "adu_method": m[0] if m and m[0] in METHODS else "PAST",
            "adu_fwd_days": int(out["ddmrp.adu_fwd_days"]), "adu_blend": out["ddmrp.adu_blend"]}


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def poisson_quantile(lam: float, level: float) -> float:
    """Smallest k with P(X <= k) >= level, X ~ Poisson(lam). Normal approximation
    beyond lam 200 (the exact sum underflows and the two agree there anyway)."""
    if lam <= 0:
        return 0.0
    level = min(max(level, 0.5), 0.9999)
    if lam > 200:
        return math.ceil(lam + NormalDist().inv_cdf(level) * math.sqrt(lam))
    p = math.exp(-lam)
    cdf, k = p, 0
    while cdf < level and k < 100000:
        k += 1
        p *= lam / k
        cdf += p
    return float(k)


# ═════════════════════════════ The calculation ═════════════════════════════

class Context:
    """Everything one run needs, read once: usage, lead times, profiles, demand lines, frozen zones."""

    def __init__(self, conn, today: Optional[date] = None):
        self.today = today or date.today()
        self.cfg = settings_of(conn)
        since = (self.today - timedelta(days=self.cfg["adu_days"])).isoformat()
        used = {}
        for r in conn.execute(
                "SELECT l.sku, h.loc, SUM(CASE WHEN h.type IN ('DC', 'MI') THEN l.qty ELSE -l.qty END) AS q "
                "FROM mvl l JOIN mvh h ON h.id = l.mvh WHERE h.type IN ('DC', 'RC', 'MI') AND l.fcan = 0 AND h.ddoc >= ? "
                "GROUP BY l.sku, h.loc", (since,)):
            used[(r["sku"], r["loc"])] = max(r["q"], 0) / self.cfg["adu_days"]
        # 5.2 — lost sales that were real demand, for the companies that count them
        import lostsales
        for k, q in lostsales.demand_usage(conn, since).items():
            used[k] = used.get(k, 0) + q / self.cfg["adu_days"]
        self.usage = used
        self.profiles = {r["id"]: dict(r) for r in conn.execute("SELECT id, name, ltf, vf, occ, sl FROM ddp")}
        self.supplier = {}                       # sku -> (lead days, moq, multiple) in stock units, default supplier first
        for p in conn.execute(
                "SELECT p.sku, COALESCE(p.lead, t.lead, 0) AS lead, p.moq, p.mult, p.puni, p.pfac, p.price "
                "FROM v_psu p JOIN trd t ON t.id = p.trd WHERE t.fact = 1 ORDER BY p.fdef DESC, t.name"):
            if p["sku"] in self.supplier:
                continue
            pk = units.pack_of(p["puni"], p["pfac"], p["price"], p["moq"], p["mult"])
            self.supplier[p["sku"]] = (p["lead"] or 0, pk["moq_su"] or 0, pk["mult_su"] or 0)
        self.brand_lead = {(r["brd"], None): r["lead"] for r in conn.execute(
            "SELECT c.code AS brd, COALESCE(t.lead, 0) AS lead FROM cod c JOIN trd t ON t.id = c.sdef "
            "WHERE c.dom = 'par.brd' AND t.fact = 1")}
        self.brand = {r["sku"]: r["brd"] for r in conn.execute("SELECT sku, brd FROM par WHERE brd IS NOT NULL AND brd <> ''")}
        self.demand = {}                         # (sku, loc) -> [(qty open, date needed or None)]
        for d in conn.execute("SELECT sku, loc, qty_open, dneed FROM v_so_line WHERE qty_open > 0"):
            self.demand.setdefault((d["sku"], d["loc"]), []).append((d["qty_open"], d["dneed"]))
        # dependent demand: components of open manufacturing orders not issued yet, needed on the order's start
        for d in conn.execute(
                "SELECT l.sku, l.loc, l.qty - COALESCE((SELECT SUM(ml.qty) FROM mvl ml JOIN mvh mh ON mh.id = ml.mvh "
                "AND mh.type = 'MI' WHERE ml.orl = l.id AND ml.fcan = 0), 0) AS q, o.mstart FROM orl l JOIN orh o ON o.id = l.orh "
                "WHERE o.type = 'MO' AND o.stat IN ('DRAFT','CONFIRMED','PARTIAL')"):
            if d["q"] > 1e-9:
                self.demand.setdefault((d["sku"], d["loc"]), []).append((d["q"], d["mstart"]))
        # made parts: the decoupled lead time is the manufacturing lead time + the longest unbuffered component path
        self.conn = conn
        self.ptyp = {r["sku"]: ((r["ptyp"] or "B").upper(), (r["dsrc"] or "B").upper())
                     for r in conn.execute("SELECT sku, ptyp, dsrc FROM par WHERE UPPER(COALESCE(ptyp, 'B')) IN ('M','BM')")}
        self.buffered = {(r["sku"], r["loc"]) for r in conn.execute(
            f"SELECT sku, loc FROM res WHERE res IN ({','.join(str(x) for x in RULES)})")}
        self._made_lead = {}
        self.daf = [dict(r) for r in conn.execute("SELECT sku, loc, dfrom, dto, fac FROM ddf")]
        self.frozen = {(r["sku"], r["loc"]): dict(r) for r in conn.execute("SELECT * FROM ddb WHERE dto IS NULL")}

    def is_made(self, sku):
        t = self.ptyp.get(sku)
        if not t:
            return False
        return t[0] == "M" or t[1] == "M" or sku not in self.supplier

    def made_lead(self, sku, loc, path=frozenset()):
        """(days, how): routing lead time (working days -> calendar) + the longest path through the components
        that are not buffered here. A buffered component decouples: its stock is there, it adds nothing."""
        key = (sku, loc)
        if key in self._made_lead:
            return self._made_lead[key]
        import manufacturing as mfg
        day = self.today.isoformat()
        b = mfg.applicable(self.conn, sku, day)
        rc = mfg.routing_cost(self.conn, sku, (b["qty"] if b and b["qty"] else 1), day) if b else None
        own = math.ceil((rc["days"] if rc else 0) * 7 / 5) if rc else 0
        longest, via = 0, None
        if b and sku not in path:
            for l in self.conn.execute("SELECT sku FROM bml WHERE bom = ?", (b["id"],)).fetchall():
                c = l["sku"]
                if (c, loc) in self.buffered:
                    continue
                d = self.made_lead(c, loc, path | {sku})[0] if self.is_made(c) else self.lead_of(c, loc)
                if d > longest:
                    longest, via = d, c
        out = (own + longest, f"made: {own} day(s) of routing" + (f" + {longest} via {via} (not buffered)" if via else ""))
        self._made_lead[key] = out
        return out

    def lead_of(self, sku, loc):
        if self.is_made(sku):
            return self.made_lead(sku, loc)[0]
        if sku in self.supplier and self.supplier[sku][0]:
            return self.supplier[sku][0]
        brd = self.brand.get(sku)
        return (self.brand_lead.get((brd, loc)) or self.brand_lead.get((brd, None)) or 0) if brd else 0

    def forward_usage(self, sku, loc):
        """Open customer orders due within the forward window (past due included), per day."""
        days = max(self.cfg["adu_fwd_days"], 1)
        limit = (self.today + timedelta(days=days)).isoformat()
        q = sum(qty for qty, when in self.demand.get((sku, loc), []) if not when or when[:10] <= limit)
        return q / days

    def daf_of(self, sku, loc, day: Optional[date] = None):
        """The demand adjustment factor that day: every matching line multiplies (part / location empty = all)."""
        d = (day or self.today).isoformat()
        f = 1.0
        for r in self.daf:
            if (r["sku"] in (None, "", sku)) and (r["loc"] in (None, loc)) and r["dfrom"] <= d <= r["dto"]:
                f *= r["fac"] / 100
        return f


def zones(ctx: Context, sku, loc, res, profile_no, adu_manual, lead_manual=0):
    """The zones of one buffer, calculated now. 'problem' says what is missing when they cannot be."""
    res = int(res or 60)
    prof = ctx.profiles.get(int(profile_no or 0))
    dlt = lead_manual if lead_manual and lead_manual > 0 else ctx.lead_of(sku, loc)
    past = ctx.usage.get((sku, loc), 0.0)
    fwd = ctx.forward_usage(sku, loc)
    method = ctx.cfg["adu_method"]
    calc = past if method == "PAST" else fwd if method == "FWD" else \
        past * (1 - ctx.cfg["adu_blend"] / 100) + fwd * ctx.cfg["adu_blend"] / 100
    manual = bool(adu_manual and adu_manual > 0)
    daf = ctx.daf_of(sku, loc)
    adu = (adu_manual if manual else calc) * daf
    _, moq, mult = ctx.supplier.get(sku, (0, 0, 0))
    out = {"sku": sku, "loc": loc, "res": res, "profile": int(profile_no or 0),
           "profile_name": prof["name"] if prof else None, "adu": round(adu, 4), "adu_manual": manual,
           "adu_past": round(past, 4), "adu_fwd": round(fwd, 4), "adu_method": "MANUAL" if manual else method,
           "daf": round(daf, 4), "dlt": dlt, "dlt_manual": bool(lead_manual and lead_manual > 0), "moq": moq,
           "lot": None, "sl": prof["sl"] if prof else None, "problem": None,
           "padu": adu_manual or 0, "plead": lead_manual or 0,
           "dlt_how": None if lead_manual and lead_manual > 0 else (ctx.made_lead(sku, loc)[1] if ctx.is_made(sku) else "supplier lead time")}
    if not prof:
        out["problem"] = f"Buffer profile {int(profile_no or 0)} does not exist (Parameters > DDMRP)"
    elif not dlt:
        out["problem"] = ("No lead time: a made part needs a released routing (or type the lead time on the rule)"
                          if ctx.is_made(sku) else "No lead time: set it on the supplier (or the part's supplier line)")
    elif adu <= 0:
        out["problem"] = ("No usage: no customer delivery or order in the window — type an ADU on the rule"
                          if daf > 0 else "Demand adjustment factor 0 % — no usage in this period")
    if out["problem"]:
        return out
    base = adu * dlt * prof["ltf"] / 100
    yellow = adu * dlt
    if res == 60:
        red = base * (1 + prof["vf"] / 100)
    else:
        red = max(poisson_quantile(yellow, (prof["sl"] or 95) / 100) - yellow, 0.0)
    green = max(base, moq, adu * (prof["occ"] or 0))
    if res == 62:
        lot = mult or moq
        if lot:
            out["lot"] = lot
            green = lot
    out.update(red=red, yellow=yellow, green=green)
    return out


def _frozen_or_live(ctx, sku, loc, res, profile_no, adu_manual, lead_manual):
    """The validated zones when they still match the rule, else the live ones (flagged)."""
    f = ctx.frozen.get((sku, loc))
    same = f and f["res"] == int(res or 60) and f["prof"] == int(profile_no or 0) and \
        (f["padu"] or 0) == (adu_manual or 0) and (f["plead"] or 0) == (lead_manual or 0)
    if same:
        prof = ctx.profiles.get(f["prof"])
        z = {"sku": sku, "loc": loc, "res": f["res"], "profile": f["prof"], "profile_name": prof["name"] if prof else None,
             "adu": f["adu"], "adu_manual": bool(f["padu"]), "adu_past": f["adu_past"], "adu_fwd": f["adu_fwd"],
             "adu_method": f["meth"], "daf": f["daf"], "dlt": f["dlt"], "dlt_manual": bool(f["plead"]),
             "moq": f["moq"] or 0, "lot": f["lot"], "sl": f["sl"], "problem": None,
             "red": f["red"], "yellow": f["yellow"], "green": f["green"],
             "status": "FROZEN", "validated": f["dfrom"],
             "dlt_how": "validated" if not f["plead"] else None}
        return z
    z = zones(ctx, sku, loc, res, profile_no, adu_manual, lead_manual)
    z["status"] = "CHANGED" if f else "LIVE"
    z["validated"] = f["dfrom"] if f else None
    return z


def buffer(ctx: Context, sku, loc, profile_no, adu_manual, stock, qit, qto, qdraft, lead_manual=0, res=60):
    """The zones and the position of one buffer. 'problem' says what is missing when it cannot be worked out."""
    out = _frozen_or_live(ctx, sku, loc, res, profile_no, adu_manual, lead_manual)
    out.update(stock=stock, qit=qit, qto=qto, qdraft=qdraft)
    if out["problem"]:
        return out
    red, yellow, green = out["red"], out["yellow"], out["green"]
    tor, toy, tog = red, red + yellow, red + yellow + green
    # qualified demand: past due and due today, plus the spikes within the horizon
    horizon = ctx.cfg["horizon"] or out["dlt"]
    limit = (ctx.today + timedelta(days=horizon)).isoformat()
    spike = tor * ctx.cfg["spike_pct"] / 100
    qd = 0.0
    for q, when in ctx.demand.get((sku, loc), []):
        w = (when or "")[:10]
        if not w or w <= ctx.today.isoformat():
            qd += q
        elif w <= limit and q >= spike:
            qd += q
    nfp = stock + qit + qto + qdraft - qd
    order = max(tog - nfp, 0) if nfp <= toy else 0
    if order and out.get("lot"):
        order = math.ceil(order / out["lot"] - 1e-9) * out["lot"]
    out.update(tor=tor, toy=toy, tog=tog, qd=qd, nfp=nfp,
               priority=round(nfp / tog * 100, 1) if tog else None,
               order=order, trigger=nfp <= toy,
               zone=("R" if stock <= tor else "Y" if stock <= toy else "G"))
    return out


def evaluate(ctx: Context, sku, loc, profile_no, adu_manual, stock, qit, qto, qdraft, lead_manual=0, res=60):
    """For the reorder list: (triggered, proposed qty, reason)."""
    b = buffer(ctx, sku, loc, profile_no, adu_manual, stock, qit, qto, qdraft, lead_manual, res)
    if b["problem"] or not b["trigger"]:
        return False, None, None
    z = lambda v: f"{v:,.1f}".rstrip("0").rstrip(".")
    lots = f" in lots of {z(b['lot'])}" if b.get("lot") else ""
    status = {"LIVE": " Zones not validated yet.", "CHANGED": " Rule changed since the zones were validated."}.get(b["status"], "")
    return True, b["order"], (
        f"DDMRP: net flow position {z(b['nfp'])} (on hand {z(stock)} + in transit {z(qit)} + on order {z(qto)} + draft {z(qdraft)} "
        f"− qualified demand {z(b['qd'])}) is at or below the top of yellow ({z(b['toy'])}) — order up to the top of green "
        f"({z(b['tog'])}){lots}, so {z(b['order'])}. ADU {b['adu']:g}, lead time {b['dlt']:g} days"
        f"{' (typed)' if b['dlt_manual'] else ''}.{status}")


def slim(b: dict) -> dict:
    """A buffer as the screens draw it: the figures rounded, nothing else."""
    keys = ("sku", "loc", "res", "profile", "profile_name", "adu", "adu_manual", "adu_past", "adu_fwd", "adu_method",
            "daf", "dlt", "dlt_manual", "dlt_how", "moq", "lot", "sl", "stock", "qit", "qto", "qdraft", "problem", "red", "yellow",
            "green", "tor", "toy", "tog", "qd", "nfp", "priority", "order", "trigger", "zone", "status", "validated", "alert")
    return {k: (round(b[k], 2) if isinstance(b.get(k), float) else b.get(k)) for k in keys if k in b}


# ═════════════════════════════ Reading positions ═════════════════════════════

def _rules(conn, sku=None, loc_ids=None):
    sql = ("SELECT r.sku, r.loc, r.res, r.par1, r.par2, r.par3, p.name, p.uni AS unit, l.full AS loc_full, l.name AS loc_name "
           "FROM res r JOIN par p ON p.sku = r.sku JOIN loc l ON l.id = r.loc WHERE r.res IN (60, 61, 62)")
    args = []
    if sku:
        sql += " AND r.sku = ?"
        args.append(sku)
    rows = conn.execute(sql + " ORDER BY r.sku, l.full", args).fetchall()
    return [r for r in rows if not loc_ids or r["loc"] in loc_ids]


def _positions(conn):
    stk = {(r["sku"], r["loc"]): r["q"] for r in conn.execute(
        "SELECT sku, loc, SUM(qty) AS q FROM stk WHERE sts = 'OK' GROUP BY sku, loc")}
    it = {(r["sku"], r["loc"]): r["q"] for r in conn.execute(
        "SELECT sku, loc, SUM(qty) AS q FROM stk WHERE sts = 'IT' GROUP BY sku, loc")}
    qto = {(r["sku"], r["loc"]): r for r in conn.execute("SELECT sku, loc, qto, qdraft FROM v_qto")}
    return stk, it, qto


def _scope(scope):
    if scope in ("ALL", "", None):
        return None
    try:
        return {int(t) for t in scope.split(",") if t.strip()}
    except ValueError:
        raise HTTPException(400, "scope must be 'ALL' or comma-separated location ids")


def all_buffers(conn, ctx, sku=None, loc_ids=None):
    stk, it, qto = _positions(conn)
    out = []
    for r in _rules(conn, sku, loc_ids):
        k = (r["sku"], r["loc"])
        q = qto.get(k)
        b = buffer(ctx, r["sku"], r["loc"], r["par1"], r["par2"], stk.get(k, 0) or 0, it.get(k, 0) or 0,
                   q["qto"] if q else 0, q["qdraft"] if q else 0, r["par3"], r["res"])
        out.append({**b, "name": r["name"], "unit": r["unit"], "loc_full": r["loc_full"], "loc_name": r["loc_name"]})
    return out


@router.get("/api/ddmrp/buffers")
def list_buffers(scope: str = "ALL", sku: Optional[str] = None):
    conn = get_conn()
    try:
        ctx = Context(conn)
        out = all_buffers(conn, ctx, sku, _scope(scope))
        if sku:
            for b in out:
                if not b["problem"]:
                    b["alert"] = projection(conn, ctx, b)
        out = [{**slim(b), "name": b["name"], "unit": b["unit"], "loc_full": b["loc_full"], "loc_name": b["loc_name"]}
               for b in out]
        out.sort(key=lambda b: (b["problem"] is None, b.get("priority") if b.get("priority") is not None else 0))
        return {"buffers": out, "settings": ctx.cfg}
    finally:
        conn.close()


# ═════════════════════════════ Execution: on-hand alerts ═════════════════════════════

def projection(conn, ctx, b, receipts=None):
    """Stock on hand day by day over the lead time: the first day it falls to half
    the red zone (R) or below zero (D), with the next receipt. None when it stays above."""
    days = int(math.ceil(b["dlt"] or 0)) or 1
    if receipts is None:
        receipts = conn.execute(
            "SELECT qty_open AS q, dexp FROM v_po_line WHERE sku = ? AND loc = ? AND qty_open > 0 AND fhold = 0",
            (b["sku"], b["loc"])).fetchall()
    today = ctx.today
    rcv = {}
    late = 0.0
    for r in receipts:
        d = (r["dexp"] or "")[:10]
        if not d or d < today.isoformat():
            late += r["q"]                      # overdue: not counted, flagged
            continue
        rcv[d] = rcv.get(d, 0) + r["q"]
    orders = sorted(((when or today.isoformat())[:10], q) for q, when in ctx.demand.get((b["sku"], b["loc"]), []))
    nxt = min(rcv) if rcv else None
    half = b["tor"] / 2
    stock, got, due = b["stock"], 0.0, 0.0
    for i in range(0, days + 1):
        d = (today + timedelta(days=i)).isoformat()
        got += rcv.get(d, 0)
        due = sum(q for w, q in orders if w <= d)
        used = max(due, b["adu"] * i)
        oh = stock + got - used
        level = "D" if oh < 0 else "R" if oh <= half else None
        if level:
            return {"level": level, "date": d, "days": i, "projected": round(oh, 2), "late": round(late, 2),
                    "next": nxt, "next_qty": round(rcv[nxt], 2) if nxt else None}
    return {"level": None, "late": round(late, 2), "next": nxt, "next_qty": round(rcv[nxt], 2) if nxt else None} \
        if late else None


@router.get("/api/ddmrp/alerts")
def list_alerts(scope: str = "ALL"):
    """The buffers whose stock on hand is projected to fall to half the red zone or
    below zero within the lead time — what to expedite — worst first."""
    conn = get_conn()
    try:
        ctx = Context(conn)
        out = []
        for b in all_buffers(conn, ctx, None, _scope(scope)):
            if b["problem"]:
                continue
            a = projection(conn, ctx, b)
            if a and a.get("level"):
                out.append({**slim(b), "alert": a, "name": b["name"], "loc_full": b["loc_full"], "loc_name": b["loc_name"]})
        out.sort(key=lambda b: (b["alert"]["level"] != "D", b["alert"]["days"], b["priority"] or 0))
        return {"alerts": out}
    finally:
        conn.close()


# ═════════════════════════════ History: on hand against the zones ═════════════════════════════

@router.get("/api/ddmrp/history")
def history(sku: str, loc: int, days: int = 180):
    """Stock on hand at the end of each day over the last `days`, worked back from
    today's stock through the movements, and the zones validated over that time."""
    days = max(14, min(days, 730))
    conn = get_conn()
    try:
        today = date.today()
        since = (today - timedelta(days=days)).isoformat()
        now_q = conn.execute("SELECT COALESCE(SUM(qty), 0) FROM stk WHERE sku = ? AND loc = ? AND sts <> 'IT'",
                             (sku, loc)).fetchone()[0]
        # signed movements per day at this location (in transit left out on both sides)
        net = {}
        for m in conn.execute(
                "SELECT h.ddoc, h.type, h.loc, h.dest, l.qty, COALESCE(l.sts, 'OK') AS sts, COALESCE(l.sts2, l.sts, 'OK') AS sts2 "
                "FROM mvl l JOIN mvh h ON h.id = l.mvh WHERE l.sku = ? AND l.fcan = 0 AND h.ddoc > ? "
                "AND (h.loc = ? OR h.dest = ?)", (sku, since, loc, loc)):
            d = m["ddoc"][:10]
            q = 0.0
            if m["type"] == "TR":
                if m["loc"] == loc and m["sts"] != "IT":
                    q -= m["qty"]
                if m["dest"] == loc and m["sts2"] != "IT":
                    q += m["qty"]
            elif m["loc"] == loc and m["sts"] != "IT":
                q = m["qty"] if m["type"] in ("RS", "RC", "AI", "OB", "MR") else -m["qty"]
            net[d] = net.get(d, 0) + q
        series, q = [], now_q
        for i in range(0, days + 1):
            d = (today - timedelta(days=i)).isoformat()
            series.append({"d": d, "q": round(q, 3)})
            q -= net.get(d, 0)                        # stock at the end of the day before
        series.reverse()
        zs = [dict(r) for r in conn.execute(
            "SELECT dfrom, dto, red, yellow, green, adu FROM ddb WHERE sku = ? AND loc = ? AND (dto IS NULL OR dto >= ?) "
            "ORDER BY dfrom", (sku, loc, since))]
        return {"series": series, "zones": zs}
    finally:
        conn.close()


# ═════════════════════════════ Recalculate now → validate ═════════════════════════════

Q_COLS = ("sku", "loc", "res", "prof", "padu", "plead", "adu", "adu_past", "adu_fwd", "meth", "daf", "dlt", "moq",
          "lot", "sl", "red", "yellow", "green", "problem")


def _proposals(conn):
    ctx_frozen = {(r["sku"], r["loc"]): dict(r) for r in conn.execute("SELECT * FROM ddb WHERE dto IS NULL")}
    out = []
    for r in conn.execute(
            "SELECT q.*, p.name, l.full AS loc_full, l.name AS loc_name, d.name AS profile_name FROM ddq q "
            "JOIN par p ON p.sku = q.sku JOIN loc l ON l.id = q.loc LEFT JOIN ddp d ON d.id = q.prof "
            "ORDER BY q.sku, l.full"):
        n = dict(r)
        o = ctx_frozen.get((r["sku"], r["loc"]))
        tog = lambda x: (x["red"] or 0) + (x["yellow"] or 0) + (x["green"] or 0)
        n["tog"] = tog(n) if not n["problem"] else None
        n["old"] = None
        if o:
            n["old"] = {k: o[k] for k in ("adu", "dlt", "red", "yellow", "green", "res", "prof", "dfrom")}
            n["old"]["tog"] = tog(o)
        n["change"] = round((n["tog"] / n["old"]["tog"] - 1) * 100, 1) \
            if n["tog"] is not None and n["old"] and n["old"]["tog"] else None
        for k in ("adu", "adu_past", "adu_fwd", "red", "yellow", "green", "tog"):
            if isinstance(n.get(k), float):
                n[k] = round(n[k], 2)
        out.append(n)
    run = conn.execute("SELECT MAX(run) FROM ddq").fetchone()[0]
    return {"run": run, "lines": out}


@router.get("/api/ddmrp/recalc")
def get_recalc():
    """The proposal waiting for validation, if any (it survives closing the screen)."""
    conn = get_conn()
    try:
        return _proposals(conn)
    finally:
        conn.close()


@router.post("/api/ddmrp/recalc")
def recalc():
    """Recalculate the zones of every DDMRP buffer into a proposal. Nothing current changes."""
    conn = get_conn()
    try:
        ctx = Context(conn)
        run = _now()
        conn.execute("DELETE FROM ddq")
        for r in _rules(conn):
            z = zones(ctx, r["sku"], r["loc"], r["res"], r["par1"], r["par2"], r["par3"])
            conn.execute(f"INSERT INTO ddq (run, {', '.join(Q_COLS)}) VALUES (?, {', '.join('?' * len(Q_COLS))})",
                         (run, z["sku"], z["loc"], z["res"], z["profile"], z["padu"], z["plead"], z["adu"],
                          z["adu_past"], z["adu_fwd"], z["adu_method"], z["daf"], z["dlt"], z["moq"], z["lot"], z["sl"],
                          z.get("red"), z.get("yellow"), z.get("green"), z["problem"]))
        conn.commit()
        return _proposals(conn)
    finally:
        conn.close()


class PickIn(BaseModel):
    ids: List[int]
    run: str


@router.post("/api/ddmrp/recalc/validate")
def validate(body: PickIn):
    """The lines ticked become the current zones; the previous ones are closed and kept as history."""
    conn = get_conn()
    try:
        run = conn.execute("SELECT MAX(run) FROM ddq").fetchone()[0]
        if not run or run != body.run:
            raise HTTPException(409, "This recalculation has been replaced by a newer one — reload it")
        rows = [conn.execute("SELECT * FROM ddq WHERE id = ?", (i,)).fetchone() for i in body.ids]
        rows = [r for r in rows if r]
        if any(r["problem"] for r in rows):
            raise HTTPException(400, "A line that cannot be calculated cannot be validated")
        now, who = _now(), audit.USER.get()
        for r in rows:
            conn.execute("UPDATE ddb SET dto = ? WHERE sku = ? AND loc = ? AND dto IS NULL", (now, r["sku"], r["loc"]))
            cols = [c for c in Q_COLS if c != "problem"]
            conn.execute(f"INSERT INTO ddb ({', '.join(cols)}, dfrom, usr) VALUES ({', '.join('?' * len(cols))}, ?, ?)",
                         (*[r[c] for c in cols], now, who))
            conn.execute("DELETE FROM ddq WHERE id = ?", (r["id"],))
        conn.commit()
        return {"validated": len(rows), **_proposals(conn)}
    finally:
        conn.close()


@router.post("/api/ddmrp/recalc/discard")
def discard(body: PickIn):
    """Drop the lines ticked (empty list = the whole proposal): the current zones stay."""
    conn = get_conn()
    try:
        if body.ids:
            conn.executemany("DELETE FROM ddq WHERE id = ?", [(i,) for i in body.ids])
        else:
            conn.execute("DELETE FROM ddq")
        conn.commit()
        return _proposals(conn)
    finally:
        conn.close()


# ═════════════════════════════ Parameters > DDMRP ═════════════════════════════

class ProfileIn(BaseModel):
    id: int
    name: str
    ltf: float
    vf: float
    occ: float = 0
    sl: float = 95


class DafIn(BaseModel):
    sku: Optional[str] = None
    loc: Optional[int] = None
    dfrom: str
    dto: str
    fac: float
    note: Optional[str] = None


class SetupIn(BaseModel):
    adu_days: int
    spike_pct: float
    horizon: int = 0
    adu_method: str = "PAST"
    adu_fwd_days: int = 30
    adu_blend: float = 50
    profiles: List[ProfileIn]
    daf: Optional[List[DafIn]] = None


def _all(conn):
    used = {r[0]: r[1] for r in conn.execute(
        "SELECT CAST(par1 AS INTEGER), COUNT(*) FROM res WHERE res IN (60, 61, 62) GROUP BY 1")}
    return [{**dict(r), "used": used.get(r["id"], 0)} for r in conn.execute("SELECT id, name, ltf, vf, occ, sl FROM ddp ORDER BY id")]


def _dafs(conn):
    return [dict(r) for r in conn.execute(
        "SELECT f.id, f.sku, f.loc, l.full AS loc_full, f.dfrom, f.dto, f.fac, f.note FROM ddf f "
        "LEFT JOIN loc l ON l.id = f.loc ORDER BY f.dfrom, f.sku")]


def _setup(conn):
    pend = conn.execute("SELECT COUNT(*), MAX(run) FROM ddq").fetchone()
    last = conn.execute("SELECT MAX(dfrom) FROM ddb").fetchone()[0]
    return {"settings": settings_of(conn), "profiles": _all(conn), "daf": _dafs(conn),
            "pending": pend[0], "pending_run": pend[1], "last_validated": last}


@router.get("/api/ddmrp/setup")
def get_setup():
    conn = get_conn()
    try:
        return _setup(conn)
    finally:
        conn.close()


@router.put("/api/ddmrp/setup")
def save_setup(body: SetupIn):
    if not 7 <= body.adu_days <= 730:
        raise HTTPException(400, "The usage window is between 7 and 730 days")
    if not 0 <= body.spike_pct <= 500 or body.horizon < 0:
        raise HTTPException(400, "Check the spike threshold and the horizon")
    if body.adu_method not in METHODS:
        raise HTTPException(400, "ADU method is PAST, FWD or BLEND")
    if not 1 <= body.adu_fwd_days <= 365 or not 0 <= body.adu_blend <= 100:
        raise HTTPException(400, "Forward window 1–365 days, blend 0–100 %")
    ids = [p.id for p in body.profiles]
    if len(set(ids)) != len(ids) or any(i < 1 for i in ids):
        raise HTTPException(400, "Profile numbers are 1, 2, 3… and each one once")
    for p in body.profiles:
        if not p.name.strip():
            raise HTTPException(400, f"Profile {p.id} needs a name")
        if not (0 < p.ltf <= 100) or not (0 <= p.vf <= 200) or p.occ < 0:
            raise HTTPException(400, f"Profile {p.id}: lead time factor is 1–100 %, variability 0–200 %, order cycle 0 or more days")
        if not 50 <= p.sl <= 99.99:
            raise HTTPException(400, f"Profile {p.id}: service level is 50–99.99 %")
    conn = get_conn()
    try:
        for f in body.daf or []:
            if f.sku and not conn.execute("SELECT 1 FROM par WHERE sku = ?", (f.sku,)).fetchone():
                raise HTTPException(400, f"Demand adjustment: part {f.sku} does not exist")
            if len(f.dfrom) != 10 or len(f.dto) != 10 or f.dto < f.dfrom:
                raise HTTPException(400, "Demand adjustment: give a from and a to date, to after from")
            if not 0 <= f.fac <= 1000:
                raise HTTPException(400, "Demand adjustment: the factor is 0–1000 % (100 = no change)")
        gone = {r["id"] for r in conn.execute("SELECT id FROM ddp")} - set(ids)
        for g in gone:
            n = conn.execute("SELECT COUNT(*) FROM res WHERE res IN (60, 61, 62) AND CAST(par1 AS INTEGER) = ?", (g,)).fetchone()[0]
            if n:
                raise HTTPException(400, f"Profile {g} is used by {n} reorder rule(s) — move them first")
        for k, v in (("ddmrp.adu_days", body.adu_days), ("ddmrp.spike_pct", body.spike_pct),
                     ("ddmrp.horizon", body.horizon), ("ddmrp.adu_method", body.adu_method),
                     ("ddmrp.adu_fwd_days", body.adu_fwd_days), ("ddmrp.adu_blend", body.adu_blend)):
            with audit.track(conn, "cfg", "key = ?", (k,)):
                conn.execute("INSERT INTO cfg (key, val) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET val = excluded.val",
                             (k, str(v)))
        with audit.track(conn, "ddp", "1 = 1", key=("id",)):
            conn.execute("DELETE FROM ddp")
            conn.executemany("INSERT INTO ddp (id, name, ltf, vf, occ, sl) VALUES (?, ?, ?, ?, ?, ?)",
                             [(p.id, p.name.strip(), p.ltf, p.vf, p.occ, p.sl) for p in body.profiles])
        if body.daf is not None:
            with audit.track(conn, "ddf", "1 = 1", key=("sku", "loc", "dfrom")):
                conn.execute("DELETE FROM ddf")
                conn.executemany("INSERT INTO ddf (sku, loc, dfrom, dto, fac, note) VALUES (?, ?, ?, ?, ?, ?)",
                                 [(f.sku or None, f.loc, f.dfrom, f.dto, f.fac, f.note) for f in body.daf])
        conn.commit()
        return _setup(conn)
    finally:
        conn.close()
