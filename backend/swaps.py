"""Freyja — finished builds in stock, and parts swaps (1.1).

A finished build (a bike) that nobody ordered can be sold as it is, or become
the one a customer wants when only a few parts differ: the wheels, the saddle.

  In stock      GET /api/models/{sku}/stock: the finished builds of a model that
                are free. Free = usable stock, less every sales order line not
                delivered yet (a draft order counts), less what open
                manufacturing orders still have to take.
  Swap          a manufacturing order (orh MO) whose first component is a
                finished build (sws, its serial number swn). It makes ONE piece
                of another build of the same model. The parts that come off are
                in swr. Allowed when every option that differs is ticked "can
                be changed on a finished one" (opt.fswp, opt.wmin minutes) and
                the bills of materials differ by nothing else.
  Done          one step: the build and the new parts go out (MI), the new
                reference comes in with the SAME serial number together with the
                parts taken off (MR), and the order is closed.
  Cost          build + new parts + labour - parts taken off, at what they are
                worth in stock that day. Nothing is left as a variance. The
                sale price is never touched.
"""
import json
from typing import Dict, Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

import audit
import auth
import currency
import departments
import manufacturing as mfg
import mo
import numbering
import partopts
import pricing
import stock_moves
import tracking
import units
from core import Day, begin_write, get_conn

router = APIRouter()

EPS = 1e-9


# ═════════════════════════════ What is free ═════════════════════════════

def free(conn, sku, loc):
    """Usable stock of ours nobody is waiting for. Below zero: more is promised than there is."""
    r = conn.execute(
        """SELECT COALESCE((SELECT SUM(s.qty) FROM stk s JOIN loc l ON l.id = s.loc AND l.trd = s.own
                            WHERE s.sku = :s AND s.loc = :l AND s.sts = 'OK'), 0)
                - COALESCE((SELECT SUM(qty_open) FROM v_so_line WHERE sku = :s AND loc = :l), 0)
                - COALESCE((SELECT SUM(l.qty) FROM orl l JOIN orh h ON h.id = l.orh AND h.type = 'SO' AND h.stat = 'DRAFT'
                            WHERE l.sku = :s AND l.loc = :l AND l.ltyp = 'P'), 0)
                - COALESCE((SELECT SUM(MAX(l.qty - COALESCE((SELECT SUM(m.qty) FROM mvl m JOIN mvh x ON x.id = m.mvh AND x.type = 'MI'
                                                             WHERE m.orl = l.id AND m.fcan = 0), 0), 0))
                            FROM orl l JOIN orh h ON h.id = l.orh AND h.type = 'MO' AND h.stat IN ('DRAFT','CONFIRMED','PARTIAL')
                            WHERE l.sku = :s AND l.loc = :l), 0)""", {"s": sku, "l": loc}).fetchone()[0]
    return round(r, units.QDEC)


def serials(conn, sku, loc):
    """The serial numbers in stock there that no open swap has taken, oldest first."""
    if tracking.kind(conn, sku) != "S":
        return []
    taken = {r[0] for r in conn.execute("SELECT swn FROM orh WHERE type = 'MO' AND sws = ? AND loc = ? AND swn IS NOT NULL "
                                        "AND stat IN ('DRAFT','CONFIRMED','PARTIAL')", (sku, loc))}
    bal = tracking.balances(conn, sku, loc)
    return sorted((n for n in bal if n and n not in taken), key=lambda n: (bal[n]["dfirst"] or "", n))


def finished(conn, model, loc=None, locs=None):
    """The finished builds of a model somebody can have today, one row per build and warehouse."""
    out = []
    for r in conn.execute(
            """SELECT DISTINCT p.sku, p.name, p.des, p.opts, s.loc, l.full AS loc_full, l.name AS loc_name FROM par p
               JOIN stk s ON s.sku = p.sku AND s.qty > 0 AND s.sts = 'OK' JOIN loc l ON l.id = s.loc AND l.trd = s.own
               WHERE p.mdl = ? ORDER BY p.sku, l.full""", (model,)).fetchall():
        if (loc and r["loc"] != loc) or (locs is not None and r["loc"] not in locs):
            continue
        q = free(conn, r["sku"], r["loc"])
        if q >= 1 - EPS:
            out.append(dict(r) | {"free": q, "nums": serials(conn, r["sku"], r["loc"])[:20], "opts": json.loads(r["opts"] or "[]")})
    return out


# ═════════════════════════════ What a swap changes ═════════════════════════════

def _holds(conn, sku):
    """{part: qty} in one piece of a build, or None when a phantom hides its parts."""
    b = mfg.applicable(conn, sku)
    if not b:
        return None
    out = {}
    for l in conn.execute("SELECT sku, qty, fphan FROM bml WHERE bom = ?", (b["id"],)):
        if l["fphan"]:
            return None
        out[l["sku"]] = round(out.get(l["sku"], 0) + l["qty"] / b["qty"], 6)
    return out


def compare(conn, options, a, b):
    """From the finished build a to the build b (rows with sku and opts): what changes, the parts off and on and the
    minutes. None when it is not only a matter of swappable options."""
    ca, cb = ({c["o"]: c for c in x["opts"]} for x in (a, b))
    diff = [k for k in dict.fromkeys([*ca, *cb]) if (ca.get(k) or {}).get("v") != (cb.get(k) or {}).get("v")]
    ok = {o["code"]: o for o in options if o["swap"]}
    if any(k not in ok for k in diff):
        return None
    ha, hb = _holds(conn, a["sku"]), _holds(conn, b["sku"])
    if ha is None or hb is None:
        return None
    off = {s: round(q - hb.get(s, 0), units.QDEC) for s, q in ha.items() if q - hb.get(s, 0) > 1e-6}
    on = {s: round(q - ha.get(s, 0), units.QDEC) for s, q in hb.items() if q - ha.get(s, 0) > 1e-6}
    if not off and not on:
        return None
    # a part that changed for another reason (a newer bill of materials) is not something to swap on the stand
    known = {x for o in ok.values() for v in o["values"] for l in v["lines"] for x in (l["sku"], l["old"]) if x}
    if any(s not in known for s in [*off, *on]):
        return None
    return {"changes": [{"o": k, "on": ok[k]["name"], "from": (ca.get(k) or {}).get("vn"), "to": (cb.get(k) or {}).get("vn")} for k in diff],
            "off": off, "on": on, "mins": sum(ok[k]["minutes"] or 0 for k in diff)}


def ready(conn, model, sku, loc, options=None):
    """For the build `sku` at a warehouse: the same one ready now, and the finished ones a swap would turn into it.
    Those with every part there come first, then the fewest changes, then the shortest job."""
    want = conn.execute("SELECT sku, opts FROM par WHERE sku = ?", (sku,)).fetchone()
    want = {"sku": want["sku"], "opts": json.loads(want["opts"] or "[]")}
    options = options if options is not None else partopts.options_of(conn, model)
    key = lambda x: {(c["o"], c["v"]) for c in x["opts"]}
    same, swaps = [], []                              # no warehouse given: any of ours
    for f in finished(conn, model, loc):
        if key(f) == key(want):
            same.append(f)
            continue
        d = compare(conn, options, f, want)
        if d:
            miss = [s for s, q in d["on"].items() if not stock_moves.is_service(conn, s) and free(conn, s, f["loc"]) < q - EPS]
            swaps.append(f | d | {"missing": miss})
    swaps.sort(key=lambda x: (bool(x["missing"]), len(x["changes"]), x["mins"], x["sku"]))
    for x in same + swaps[:3]:
        x["pic"] = partopts.picture_of(conn, x["sku"])
    return {"same": same, "swaps": swaps[:3]}


@router.get("/api/models/{sku}/stock")
def model_stock(sku: str, request: Request, loc_id: Optional[int] = None):
    """The finished builds of a model that are free, with their picture and serial numbers."""
    conn = get_conn()
    try:
        m = partopts._model(conn, sku)
        rows = finished(conn, m["sku"], loc_id, auth.allowed_locs(auth.user_of(request)))
        for r in rows:
            r["pic"] = partopts.picture_of(conn, r["sku"])
        return rows
    finally:
        conn.close()


def for_line(conn, ln):
    """The swaps proposed on a sales order line: only when its build is neither in stock (line["stocked"]) nor being made."""
    p = conn.execute("SELECT mdl FROM par WHERE sku = ?", (ln["sku"],)).fetchone()
    if not p["mdl"] or ln["qty_open"] <= EPS:
        return []
    ln["stocked"] = free(conn, ln["sku"], ln["loc"]) >= -EPS
    if ln["stocked"] or not ln["made"] or ln["kit"] or sum(m["mqty"] for m in ln["mos"]) >= ln["qty_open"] - EPS:
        return []
    return ready(conn, p["mdl"], ln["sku"], ln["loc"])["swaps"]


# ═════════════════════════════ The job ═════════════════════════════

def _worth(conn, sku, own, loc):
    """What one is worth in our stock there: the average cost, else what we would pay or make it for, else nothing."""
    _q, avg = stock_moves.avg_cost(conn, sku, own, loc)
    if avg:
        return avg
    b = pricing.bases(conn, sku, None, currency.base_code(conn))
    return next((b[k] for k in ("LC", "PP", "MC") if b[k] is not None), 0) or 0


def _labour(conn, sku):
    """Whose hour it is: the first labour type of the build's routing, else the first labour type there is."""
    r = mfg.applicable(conn, sku, table="rtg")
    x = conn.execute("SELECT b.id, b.code, b.rate FROM rto o JOIN rtl t ON t.rto = o.id JOIN lab b ON b.id = t.lab "
                     "WHERE o.rtg = ? ORDER BY o.opr, t.id LIMIT 1", (r["id"],)).fetchone() if r else None
    return x or conn.execute("SELECT id, code, rate FROM lab WHERE fact = 1 ORDER BY id LIMIT 1").fetchone()


class SwapIn(BaseModel):
    so_line: Optional[int] = None      # the sales order line it is for (its id) …
    model: Optional[str] = None        # … or for our own stock: the model, the choices wanted and the warehouse
    choices: Optional[Dict[str, Optional[str]]] = None
    loc_id: Optional[int] = None
    sku: str                           # the finished build to take
    qty: int = 1                       # several at once: one order each, every one has its own serial number
    num: Optional[str] = None          # its serial number (empty = the oldest)
    due: Optional[Day] = None


@router.post("/api/swaps", status_code=201)
def create_swap(body: SwapIn, request: Request):
    conn = begin_write(get_conn())
    try:
        if not 1 <= body.qty <= 50 or (body.num and body.qty > 1):
            raise HTTPException(400, "1 to 50 at once; a serial number is chosen for one")
        s = None
        if not body.so_line:
            if not body.model or not body.loc_id:
                raise HTTPException(400, "Say for which order line it is, or the model, the choices and the warehouse")
            loc = mo._plant(conn, body.loc_id)
            want = partopts._model(conn, partopts.build(conn, body.model, body.choices or {}, auth.me_id(request)))
        else:
            s = _so_line(conn, body)
            loc, want = mo._plant(conn, s["loc"]), partopts._model(conn, s["sku"])
        auth.check_loc(request, loc["id"])
        src = partopts._model(conn, body.sku)
        ids = [_one(conn, s, loc, want, src, body, auth.me_id(request)) for _ in range(body.qty)]
        conn.commit()
        return mo.mo_full(conn, ids[0]) | {"all": [conn.execute("SELECT num FROM orh WHERE id = ?", (i,)).fetchone()[0] for i in ids]}
    finally:
        conn.close()


def _so_line(conn, body):
    s = conn.execute("SELECT l.*, h.stat AS so_stat, h.trd AS customer, h.num AS so_num, v.qty_open FROM orl l "
                     "JOIN orh h ON h.id = l.orh AND h.type = 'SO' JOIN v_so_line v ON v.id = l.id WHERE l.id = ?",
                     (body.so_line,)).fetchone()
    if not s:
        raise HTTPException(404, "Sales order line not found")
    if s["so_stat"] not in mo.OPEN:
        raise HTTPException(400, f"{s['so_num']} is not confirmed")
    made = conn.execute("SELECT COALESCE(SUM(mqty), 0) FROM orh WHERE type = 'MO' AND morl = ? AND stat <> 'CANCELLED'", (s["id"],)).fetchone()[0]
    if made + body.qty > s["qty_open"] + EPS:
        raise HTTPException(400, f"Line {s['line']} of {s['so_num']} is being made already" if made else
                                 f"Line {s['line']} of {s['so_num']} needs {s['qty_open']:g}, not {body.qty}")
    return s


def _one(conn, s, loc, want, src, body, me):
    if not want["mdl"] or want["mdl"] != src["mdl"]:
        raise HTTPException(400, f"{src['sku']} and {want['sku']} are not two builds of the same model")
    if free(conn, src["sku"], loc["id"]) < 1 - EPS:
        raise HTTPException(400, f"No {src['sku']} is free at {loc['full']}: it is on an order")
    d = compare(conn, partopts.options_of(conn, want["mdl"]), *({"sku": p["sku"], "opts": json.loads(p["opts"] or "[]")} for p in (src, want)))
    if not d:
        raise HTTPException(400, f"{src['sku']} cannot become {want['sku']} by changing parts")
    nums = serials(conn, src["sku"], loc["id"])
    num = (body.num or "").strip() or (nums[0] if nums else None)
    if num and num not in nums:
        raise HTTPException(400, f"{src['sku']} {num} is not in stock at {loc['full']}, or another swap has it")
    lab = _labour(conn, want["sku"])
    own, day = loc["trd"], mo._today()
    off = {k: q for k, q in d["off"].items() if not stock_moves.is_service(conn, k)}
    comp = [(src["sku"], 1.0), *sorted(d["on"].items())]
    back = {k: _worth(conn, k, own, loc["id"]) for k in off}
    pmat = sum(q * _worth(conn, k, own, loc["id"]) for k, q in comp[1:]) + (stock_moves.avg_cost(conn, src["sku"], own, loc["id"])[1] or 0)
    no = numbering.next_number(conn, "MO")
    mid = conn.execute(
        "INSERT INTO orh (num, type, stat, trd, own, loc, src, cre, msku, mqty, mbom, morl, prj, dsent, mstart, mdue, sws, swn, swm, pmat, pmach, plab) "
        "VALUES (?, 'MO', 'CONFIRMED', ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?)",
        (no, s["customer"] if s else own, own, loc["id"], s["orh"] if s else None, me, want["sku"], mfg.applicable(conn, want["sku"])["id"],
         s["id"] if s else None, s["prj"] if s else None,
         audit.now(), day, max(body.due or (s and (s["dneed"] or s["dexp"])) or day, day), src["sku"], num, d["mins"],
         round(pmat - sum(q * back[k] for k, q in off.items()), 4), round(d["mins"] / 60 * lab["rate"], 4) if lab else 0)).lastrowid
    conn.executemany("INSERT INTO orl (orh, line, ltyp, sku, loc, qty) VALUES (?, ?, 'P', ?, ?, ?)",
                     [(mid, n * 10, k, loc["id"], q) for n, (k, q) in enumerate(comp, start=1)])
    conn.executemany("INSERT INTO swr (orh, sku, qty, val) VALUES (?, ?, ?, ?)", [(mid, k, q, round(back[k], 6)) for k, q in sorted(off.items())])
    departments.check_order(conn, mid, "Making the swap")
    return mid


def detail(conn, h):
    """What the order screen and the mechanic's sheet show of a swap (None: an ordinary order)."""
    if not h["sws"]:
        return None
    a, b = (conn.execute("SELECT sku, name, des, opts FROM par WHERE sku = ?", (x,)).fetchone() for x in (h["sws"], h["msku"]))
    ca, cb = ({c["o"]: c for c in json.loads(x["opts"] or "[]")} for x in (a, b))
    return {"sku": a["sku"], "name": a["name"], "conf": a["des"], "num": h["swn"], "mins": h["swm"],
            "changes": [{"on": (cb.get(k) or ca[k])["on"], "from": (ca.get(k) or {}).get("vn"), "to": (cb.get(k) or {}).get("vn")}
                        for k in dict.fromkeys([*ca, *cb]) if (ca.get(k) or {}).get("v") != (cb.get(k) or {}).get("v")],
            "off": [dict(r) for r in conn.execute("SELECT r.sku, p.name, p.uni, r.qty, r.val FROM swr r JOIN par p ON p.sku = r.sku "
                                                  "WHERE r.orh = ? ORDER BY r.id", (h["id"],))]}


class DoneIn(BaseModel):
    minutes: Optional[float] = None    # what it took (empty = as planned)
    note: Optional[str] = None


@router.post("/api/mo/{mo_id}/swap-done")
def swap_done(mo_id: int, body: DoneIn, request: Request):
    """The mechanic has finished: parts out, the build back in under its new reference, the old parts back on the shelf, order closed."""
    conn = begin_write(get_conn())
    try:
        h = mo._mo(conn, mo_id)
        auth.check_loc(request, h["loc"])
        if not h["sws"]:
            raise HTTPException(400, f"{h['num']} is not a parts swap")
        if h["stat"] not in mo.OPEN:
            raise HTTPException(400, f"{h['num']} is {h['stat'].lower()}")
        mins = body.minutes if body.minutes is not None else (h["swm"] or 0)
        if not 0 <= mins <= 6000:
            raise HTTPException(400, "The minutes are 0 to 6000")
        full, me, day = mo.mo_full(conn, mo_id), auth.me_id(request), mo._today()
        if any(c["in_picking"] > 0 for c in full["components"]):
            raise HTTPException(400, "The picking list is still open: validate it first")
        todo = [(c["id"], c["to_issue"], None) for c in full["components"] if c["to_issue"] > 0]
        if todo and full["fpick"]:
            raise HTTPException(400, "This plant uses picking: make the picking list and validate it first")
        with audit.track(conn, "orh", "id = ?", (mo_id,)):
            if todo:
                mo._issue(conn, h, todo, day, f"Parts swap {h['num']}", me)
            lab = _labour(conn, h["msku"])
            work = mins / 60 * lab["rate"] if lab else 0
            f = conn.execute("INSERT INTO mcf (orh, ddoc, qgood, usr, dcre, note) VALUES (?, ?, 1, ?, ?, ?)",
                             (mo_id, day, me, audit.now(), (body.note or "").strip() or None)).lastrowid
            if lab and mins:
                conn.execute("INSERT INTO mcl (mcf, lab, hours, cost) VALUES (?, ?, ?, ?)", (f, lab["id"], round(mins / 60, 4), round(work, 4)))
            spent = conn.execute("SELECT COALESCE(SUM(l.qty * COALESCE(l.val, 0)), 0) FROM mvl l JOIN mvh m ON m.id = l.mvh AND m.type = 'MI' "
                                 "WHERE m.mor = ? AND l.fcan = 0", (mo_id,)).fetchone()[0] + round(work, 4)
            off = [dict(r) | {"val": _worth(conn, r["sku"], h["own"], h["loc"])}
                   for r in conn.execute("SELECT id, sku, qty FROM swr WHERE orh = ? ORDER BY id", (mo_id,)).fetchall()]
            back = sum(r["qty"] * r["val"] for r in off)
            if back > spent > 0 or (back and spent <= 0):      # a build with no cost yet cannot give back more than went in
                for r in off:
                    r["val"] *= max(spent, 0) / back
                back = max(spent, 0)
            old = conn.execute("SELECT n.num FROM mvn n JOIN mvl l ON l.id = n.mvl JOIN mvh m ON m.id = l.mvh AND m.type = 'MI' "
                               "WHERE m.mor = ? AND l.sku = ? AND l.fcan = 0 AND n.num <> ''", (mo_id, h["sws"])).fetchone()
            num = numbering.next_number(conn, "MR")
            rid = conn.execute("INSERT INTO mvh (num, type, trd, loc, ddoc, note, cre, mor) VALUES (?, 'MR', ?, ?, ?, ?, ?, ?)",
                               (num, h["own"], h["loc"], day, f"Parts swap {h['num']}", me, mo_id)).lastrowid
            for n, (sku, qty, val, nums) in enumerate([(h["msku"], 1.0, spent - back, old["num"] if old else None),
                                                       *((r["sku"], r["qty"], r["val"], None) for r in off)], start=1):
                stock_moves.add_stock(conn, sku, h["own"], h["loc"], qty, val, None, day)
                ml = conn.execute("INSERT INTO mvl (mvh, line, sku, qty, val) VALUES (?, ?, ?, ?, ?)", (rid, n, sku, qty, round(val, 6))).lastrowid
                tracking.record(conn, ml, nums)
            conn.executemany("UPDATE swr SET val = ? WHERE id = ?", [(round(r["val"], 6), r["id"]) for r in off])
            conn.execute("UPDATE mcf SET mvh = ? WHERE id = ?", (rid, f))
            conn.execute("UPDATE orh SET stat = 'CLOSED', mvar = 0, mvst = 0, mclo = ? WHERE id = ?", (audit.now(), mo_id))
            conn.commit()
        return mo.mo_full(conn, mo_id) | {"posted": num}
    finally:
        conn.close()


def undo_issue(conn, h):
    """Cancelling a swap whose parts are already out: they go back where they were, at the cost they left at."""
    for l in conn.execute("SELECT l.*, m.loc FROM mvl l JOIN mvh m ON m.id = l.mvh AND m.type = 'MI' WHERE m.mor = ? AND l.fcan = 0", (h["id"],)).fetchall():
        stock_moves.add_stock(conn, l["sku"], h["own"], l["loc"], l["qty"], l["val"] or 0, l["bin"], mo._today())
        conn.execute("UPDATE mvl SET fcan = 1 WHERE id = ?", (l["id"],))
