"""Freyja — prices (the one price table, prc) and VAT.

prc holds every price, sales (side S) and purchase (side P), with validity dates:

Sales price of a part on a quotation / order line — the most specific sales
line valid that day wins:
  one part (sku)          beats any line on criteria
  one customer (trd)      beats a line for every customer
  then each filled criterion (brand, category, ABC level, part type) counts one,
  a tie goes to the older line.
The line gives either a fixed price (FIX: the part's list price, a customer
price) or base x coefficient, where the base is one of
        PP  purchase price of the default supplier
        LC  landed cost = purchase price x supplier coefficient
        WAP weighted average cost of the stock in the warehouse
        MC  manufacturing cost: the standard cost of a made part (bill of materials +
            routing: materials at landed cost, labour and machine hours at their rates)
No line, or no base value: no price is proposed, the user types it.

Quantity breaks (5.3): a sales line can carry a minimum quantity (qmin) — the
price from that quantity on. It only applies when the line asks at least that
much; among lines just as specific, the highest break reached wins. A part's
list price with breaks (1+: 10.00, 10+: 9.00, 50+: 8.00), one customer's own
prices with breaks, or a rule (brand X from 10: PP x 1.3) all work the same way.
Fixed prices written by set_price (list, supplier) are the lines without a break.
Then the customer's default discount % goes on the line (trd.disc).

Purchase price of a part from a supplier: the FIX line (side P, sku, trd) valid
that day, per the supplier line's purchase unit — read through view v_psu,
written with set_price (a new price closes the old one the day before).

VAT on a line = the part's VAT class (par.vcls, default STD) under the
customer's regime (trd.vreg): DOM charges the class rate, EU (reverse charge)
and EXP charge 0%. The rate is frozen on the line when it is created.
"""
from datetime import date, timedelta
from typing import List, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from core import Day

import audit
import currency
import stock_moves

router = APIRouter()
_get_conn = None

BASES = ("PP", "LC", "WAP", "MC")          # what base x coef can stand on; FIX is a typed price


def init(get_conn):
    global _get_conn
    _get_conn = get_conn


def conn_():
    return _get_conn()


# ═════════════════════════════ VAT ═════════════════════════════

def vat_rate(conn, cls: Optional[str]):
    r = conn.execute("SELECT num FROM cod WHERE dom = 'vat.cls' AND code = ?", (cls or "STD",)).fetchone()
    return float(r[0]) if r and r[0] is not None else 0.0


def vat_for(conn, vreg: Optional[str], cls: Optional[str]):
    """(class, rate %) for a line of this class sold under this regime."""
    cls = cls or "STD"
    if (vreg or "DOM") in ("EU", "EXP"):
        return cls, 0.0
    return cls, vat_rate(conn, cls)


# ═════════════════════════════ Price ═════════════════════════════

def _default_supplier(conn, sku):
    return conn.execute(
        # Price per STOCK unit: a supplier selling by the box of 12 at 24.00 is 2.00 a piece.
        "SELECT p.price / (CASE WHEN p.puni IS NOT NULL AND p.pfac > 0 THEN p.pfac ELSE 1 END) AS price, "
        "p.cur, COALESCE(t.coef, 1) AS coef, t.code, t.name FROM v_psu p "
        "JOIN trd t ON t.id = p.trd WHERE p.sku = ? AND p.price IS NOT NULL "
        "ORDER BY p.fdef DESC, p.id LIMIT 1", (sku,)).fetchone()


def _conv(conn, amount, src, dst):
    if amount is None:
        return None, None
    if not src or not dst or src == dst:
        return amount, None
    rate = currency.rate_between(conn, src, dst)
    if rate is None:
        return None, f"no exchange rate {src} -> {dst}"
    return amount * rate, None


def bases(conn, sku, loc_id, cur):
    """Every base value of a part, in the document currency (None when unknown)."""
    out = {"PP": None, "LC": None, "WAP": None, "MC": None, "notes": []}
    # A made part: its standard cost (materials + labour + machine, base currency) is the MC base.
    import manufacturing
    mc = manufacturing.unit_cost(conn, sku) if conn.execute(
        "SELECT 1 FROM bom WHERE sku = ? AND stat = 'RELEASED'", (sku,)).fetchone() else None
    if mc is not None:
        v, err = _conv(conn, mc, currency.base_code(conn), cur)
        out["MC"] = round(v, 4) if v is not None else None
    s = _default_supplier(conn, sku)
    if s:
        pp, err = _conv(conn, s["price"], s["cur"], cur)
        if err:
            out["notes"].append(err)
        if pp is not None:
            out["PP"] = round(pp, 4)
            out["LC"] = round(pp * s["coef"], 4)
        out["supplier"] = s["code"]
    if loc_id:
        own = conn.execute("SELECT trd FROM loc WHERE id = ?", (loc_id,)).fetchone()
        if own:
            _, wap = stock_moves.avg_cost(conn, sku, own[0], loc_id)
            loc_cur = conn.execute("SELECT cur FROM loc WHERE id = ?", (loc_id,)).fetchone()[0]
            if wap:
                w, err = _conv(conn, wap, loc_cur, cur)
                out["WAP"] = round(w, 4) if w is not None else None
    return out


# ═════════════════════════════ The price lines ═════════════════════════════

def _today(day=None) -> str:
    return (day or date.today()).isoformat() if not isinstance(day, str) else day


def fixed_line(conn, side, sku, trd=None, day=None):
    """The FIX line of one part (and supplier / customer, None = every customer) valid that day."""
    d = _today(day)
    return conn.execute(
        "SELECT * FROM prc WHERE side = ? AND base = 'FIX' AND sku = ? AND trd IS ? AND qmin IS NULL "
        "AND (dfrom IS NULL OR dfrom <= ?) AND (dto IS NULL OR dto >= ?) "
        "ORDER BY dfrom IS NULL, dfrom DESC, id DESC LIMIT 1", (side, sku, trd, d, d)).fetchone()


def set_price(conn, side, sku, trd, price, cur, dfrom=None, note=None):
    """A part's fixed price (side P: from a supplier, per its purchase unit; side S:
    its list price, trd None, or a customer's price) from a day on (default today).
    The line valid then is closed the day before, so the history stays; a line
    starting that same day is simply replaced. price None = no price from that day."""
    d = _today(dfrom)
    cur_line = fixed_line(conn, side, sku, trd, d)
    if cur_line and price is not None and cur_line["price"] == price and (cur_line["cur"] or None) == (cur or None):
        return                                             # nothing changes
    conn.execute("DELETE FROM prc WHERE side = ? AND base = 'FIX' AND sku = ? AND trd IS ? AND qmin IS NULL AND dfrom = ?",
                 (side, sku, trd, d))
    prev = (date.fromisoformat(d) - timedelta(days=1)).isoformat()
    conn.execute("UPDATE prc SET dto = ? WHERE side = ? AND base = 'FIX' AND sku = ? AND trd IS ? AND qmin IS NULL "
                 "AND (dfrom IS NULL OR dfrom < ?) AND (dto IS NULL OR dto >= ?)", (prev, side, sku, trd, d, d))
    if price is None:
        return
    nxt = conn.execute("SELECT MIN(dfrom) FROM prc WHERE side = ? AND base = 'FIX' AND sku = ? AND trd IS ? "
                       "AND qmin IS NULL AND dfrom > ?",
                       (side, sku, trd, d)).fetchone()[0]
    dto = (date.fromisoformat(nxt) - timedelta(days=1)).isoformat() if nxt else None
    conn.execute("INSERT INTO prc (side, sku, trd, base, price, cur, dfrom, dto, note) VALUES (?, ?, ?, 'FIX', ?, ?, ?, ?, ?)",
                 (side, sku, trd, price, cur or None, None if dfrom is None and not _has_lines(conn, side, sku, trd) else d,
                  dto, note))


def _has_lines(conn, side, sku, trd):
    """A first price ever is valid from always (dfrom empty); later ones get their date."""
    return conn.execute("SELECT 1 FROM prc WHERE side = ? AND base = 'FIX' AND sku = ? AND trd IS ? AND qmin IS NULL",
                        (side, sku, trd)).fetchone() is not None


def list_price(conn, sku, day=None):
    """The part's own sales price (FIX, every customer) valid that day, or None."""
    r = fixed_line(conn, "S", sku, None, day)
    return r["price"] if r else None


def match_rule(conn, part, customer_id=None, day=None, qty=None):
    """The sales line that applies to this part (and customer) that day and for
    that quantity — the most specific; between lines just as specific, the
    highest quantity break reached (5.3). No quantity = 1."""
    d = _today(day)
    q = qty if qty and qty > 0 else 1.0
    best, best_score = None, (-1, 0)
    # A part bought and made (BM) answers to rules written for BM, and to the
    # rules of its default source (B or M).
    ptyp = (part["ptyp"] or "B").upper()
    types = {ptyp} | ({(part["dsrc"] or "B").upper()} if ptyp == "BM" else set())
    for r in conn.execute("SELECT * FROM prc WHERE side = 'S' AND (dfrom IS NULL OR dfrom <= ?) "
                          "AND (dto IS NULL OR dto >= ?) AND (trd IS NULL OR trd = ?) "
                          "AND (qmin IS NULL OR qmin <= ?) ORDER BY id",
                          (d, d, customer_id, q + 1e-9)):
        score = 0
        if r["sku"]:
            if r["sku"] != part["sku"]:
                continue
            score += 100
        if r["trd"]:
            score += 50
        crit = (("brd", part["brd"]), ("ctg", part["ctg"]), ("lvl", part["lvl"]))
        ok = True
        for col, val in crit:
            want = r[col]
            if want in (None, ""):
                continue
            if (val or "").strip().lower() != want.strip().lower():
                ok = False
                break
            score += 1
        if ok and r["ptyp"]:
            want = r["ptyp"].upper()
            if want not in types:
                ok = False
            else:
                score += 1 if want == ptyp else 0.5  # an exact BM rule beats the default-source one
        if ok and (score, r["qmin"] or 0) > best_score:
            best, best_score = r, (score, r["qmin"] or 0)
    return best


def rule_text(conn, r):
    if not r:
        return None
    who = ""
    if r["trd"]:
        t = conn.execute("SELECT code FROM trd WHERE id = ?", (r["trd"],)).fetchone()
        who = f" for {t[0] if t else r['trd']}"
    brk = f" from {r['qmin']:g}" if r["qmin"] else ""
    if r["base"] == "FIX":
        what = "list price of the part" if r["sku"] and not r["trd"] else "fixed price"
        return f"{what}{who}{brk}" + (f" since {r['dfrom']}" if r["dfrom"] else "")
    crit = [f"{k} {r[k]}" for k in ("sku", "brd", "ctg", "lvl", "ptyp") if r[k]]
    base = conn.execute("SELECT name FROM cod WHERE dom = 'prc.base' AND code = ?", (r["base"],)).fetchone()
    return f"{base[0] if base else r['base']} x {r['coef']:g}" + (f" ({', '.join(crit)})" if crit else " (default rule)") + who + brk


def made_cost(conn, sku, loc_id, cur, qty):
    """A made part on a quotation (5.1): what it costs — its average cost (WAP) where it has stock value,
    else the estimate of its bill of materials + routing for that quantity (set-up spread over it).
    (cost, basis, note) in the document currency; cost None when neither is known."""
    import manufacturing
    if not conn.execute("SELECT 1 FROM bom WHERE sku = ? AND stat = 'RELEASED'", (sku,)).fetchone():
        return None, None, None
    b = bases(conn, sku, loc_id, cur)
    if b["WAP"]:
        return b["WAP"], "WAP", "average cost in stock"
    try:
        ex = manufacturing.explode(conn, sku, qty or 1.0)
    except HTTPException as e:
        return None, None, str(e.detail)
    if ex.get("unit_cost") is None:
        return None, None, "; ".join(ex.get("problems") or []) or "the estimate is incomplete"
    v, err = _conv(conn, ex["unit_cost"], currency.base_code(conn), cur)
    return (round(v, 4) if v is not None else None), "EST", f"estimate for {qty or 1:g} (bill of materials + routing)"


def _rule_price(conn, r, b, cur):
    """(price, problem) of one price line for a part whose base values are b."""
    if r["base"] == "FIX":
        p, err = _conv(conn, r["price"], r["cur"] or currency.base_code(conn), cur)
        return (round(p, 2) if p is not None else None), err
    v = b.get(r["base"])
    if v is None:
        return None, (("no manufacturing cost (no released bill of materials)" if r["base"] == "MC"
                       else f"no {r['base']} value for this part") + " — type the price")
    return round(v * r["coef"], 2), None


def best_line(conn, part, customer_id, qty, b, cur):
    """(line, price, problem): the line that applies — and a customer with its own
    price on a part never pays more than the list price for that quantity (a
    list break below their price wins, 5.3)."""
    r = match_rule(conn, part, customer_id, qty=qty)
    if not r:
        return None, None, None
    p, err = _rule_price(conn, r, b, cur)
    if customer_id and r["trd"] and r["sku"] and p is not None:
        lst = match_rule(conn, part, None, qty=qty)
        if lst and lst["sku"] and lst["base"] == "FIX":
            lp, _e = _rule_price(conn, lst, b, cur)
            if lp is not None and lp < p - 1e-9:
                return lst, lp, None
    return r, p, err


def price_for(conn, sku, loc_id, cur, customer_id=None, qty=None, quote=False):
    """The proposed unit price of a part and how it was reached.
    quote: a made part is priced on its cost (WAP, else the estimate for qty) x the coefficient of its rule."""
    part = conn.execute("SELECT sku, brd, ctg, lvl, ptyp, dsrc, vcls, mdl, optp FROM par WHERE sku = ?", (sku,)).fetchone()
    if not part:
        raise HTTPException(404, f"Part {sku} not found")
    b = bases(conn, sku, loc_id, cur)
    out = {"sku": sku, "price": None, "source": None, "bases": {k: b[k] for k in BASES},
           "notes": b["notes"], "disc": None}
    r, rp, rerr = best_line(conn, part, customer_id, qty, b, cur)
    mcost = made_cost(conn, sku, loc_id, cur, qty) if quote else (None, None, None)
    # 1.1: a build of a model with options and no price of its own: the model's fixed price + its options.
    # (A rule on cost needs nothing: the build's own cost already holds the parts of its options.)
    mline = None
    if part["mdl"] and not (r and r["sku"]):
        mpart = conn.execute("SELECT sku, brd, ctg, lvl, ptyp, dsrc, vcls FROM par WHERE sku = ?", (part["mdl"],)).fetchone()
        mr, mp, _me = best_line(conn, mpart, customer_id, qty, b, cur)
        if mr and mr["sku"] and mr["base"] == "FIX" and mp is not None:
            extra, err = _conv(conn, part["optp"] or 0, currency.base_code(conn), cur)
            if extra is None:
                out["notes"].append(err)
            else:
                raw = _conv(conn, mr["price"], mr["cur"] or currency.base_code(conn), cur)[0]
                if raw is not None and abs(raw - mp) < 0.011:
                    mp = raw                         # rounded once, at the end: else a cent off the price with VAT on the website
                mline = (mr, mp, extra)
    if mline:
        out["rule"] = mline[0]["id"]
        out["price"] = round(mline[1] + mline[2], 2)
        out["source"] = f"{part['mdl']} {mline[1]:,.2f} + options {mline[2]:,.2f}"
    elif r and mcost[0] is not None and r["base"] != "FIX":
        # 5.1: a made part on a quotation — its cost x the margin coefficient of its rule
        out["rule"] = r["id"]
        out["price"] = round(mcost[0] * r["coef"], 2)
        out["source"] = f"{'WAP' if mcost[1] == 'WAP' else 'estimate'} {mcost[0]:,.2f} x {r['coef']:g}"
        out["calc"] = {"cost": mcost[0], "basis": mcost[1], "why": mcost[2], "coef": r["coef"],
                       "margin": round((out["price"] - mcost[0]) / out["price"] * 100, 1) if out["price"] else None}
    elif r:
        out["rule"] = r["id"]
        out["source"] = rule_text(conn, r)
        out["price"], err = rp, rerr
        if err:
            out["notes"].append(err)
        if out["price"] is None and r["base"] != "FIX" and mcost[2] and quote:
            out["notes"].append(f"no cost for this made part: {mcost[2]}")
    else:
        out["notes"].append("no pricing rule matches this part — type the price")
    # 5.3: the quantity breaks above the quantity asked, so the screen can say "10+: 9.00"
    out["breaks"] = []
    if not mline and (r is not None or not quote):
        here = (qty if qty and qty > 0 else 1.0)
        qs = sorted({x[0] for x in conn.execute(
            "SELECT DISTINCT qmin FROM prc WHERE side = 'S' AND qmin IS NOT NULL AND qmin > ? "
            "AND (trd IS NULL OR trd = ?) AND (sku IS NULL OR sku = ?) "
            "AND (dfrom IS NULL OR dfrom <= ?) AND (dto IS NULL OR dto >= ?)",
            (here + 1e-9, customer_id, sku, _today(), _today()))})
        last = out["price"]
        for q in qs[:6]:
            rq, pq, _e = best_line(conn, part, customer_id, q, b, cur)
            if not rq or (r is not None and rq["id"] == r["id"]):
                continue
            if pq is not None and pq != last:
                out["breaks"].append({"qmin": q, "price": pq})
                last = pq
    if customer_id:
        c = conn.execute("SELECT disc, vreg FROM trd WHERE id = ?", (customer_id,)).fetchone()
        if c:
            out["disc"] = c["disc"]
            out["vcod"], out["vrat"] = vat_for(conn, c["vreg"], part["vcls"])
    # The floor: never sell below what it costs.
    floor = [x for x in (b["LC"], b["WAP"]) if x is not None]
    out["floor"] = round(max(floor), 4) if floor else None
    return out


# ═════════════════════════════ Endpoints ═════════════════════════════

@router.get("/api/pricing/price")
def get_price(sku: str, loc_id: int, customer: Optional[str] = None, qty: Optional[float] = None, quote: bool = False):
    conn = conn_()
    try:
        sku = (sku or "").strip().upper()
        cur = conn.execute("SELECT cur FROM loc WHERE id = ?", (loc_id,)).fetchone()
        cid = None
        if customer:
            c = conn.execute("SELECT id FROM trd WHERE code = ?", (customer.strip(),)).fetchone()
            cid = c[0] if c else None
        return price_for(conn, sku, loc_id, cur[0] if cur else None, cid, qty=qty, quote=quote)
    finally:
        conn.close()


GRID = "side = 'S' AND sku IS NULL"        # Parameters > Pricing: the sales rules on criteria


def _grid(conn):
    out = []
    for r in conn.execute(f"SELECT p.*, t.code AS customer FROM prc p LEFT JOIN trd t ON t.id = p.trd "
                          f"WHERE p.{GRID.replace(' AND ', ' AND p.')} ORDER BY p.id"):
        out.append(dict(r) | {"text": rule_text(conn, r)})
    return out


@router.get("/api/pricing/rules")
def list_rules():
    conn = conn_()
    try:
        return _grid(conn)
    finally:
        conn.close()


class RuleIn(BaseModel):
    id: Optional[int] = None
    brd: Optional[str] = None
    ctg: Optional[str] = None
    lvl: Optional[str] = None
    ptyp: Optional[str] = None
    customer: Optional[str] = None     # one customer's rule (code); empty = every customer
    base: str
    coef: float
    dfrom: Optional[Day] = None
    dto: Optional[Day] = None
    qmin: Optional[float] = None       # 5.3: from this quantity on (empty = any)
    note: Optional[str] = None


@router.put("/api/pricing/rules")
def save_rules(rows: List[RuleIn]):
    """The whole grid of sales rules at once (the part and supplier prices are not in it)."""
    conn = conn_()
    try:
        trk = audit.track(conn, "prc", GRID).start()
        keep = []
        seen = set()
        for n, r in enumerate(rows, start=1):
            base = (r.base or "").strip().upper()
            if base not in BASES:
                raise HTTPException(400, f"Rule {n}: pick a base")
            if not r.coef or r.coef <= 0:
                raise HTTPException(400, f"Rule {n}: the coefficient has to be above zero")
            vals = [(x or "").strip() or None for x in (r.brd, r.ctg, r.lvl, r.ptyp)]
            if vals[0]:
                vals[0] = vals[0].upper()
            if vals[2]:
                vals[2] = vals[2].upper()
            if vals[3] and not conn.execute("SELECT 1 FROM cod WHERE dom = 'par.ptyp' AND code = ?",
                                            (vals[3].upper(),)).fetchone():
                raise HTTPException(400, f"Rule {n}: unknown part type {vals[3]}")
            if vals[3]:
                vals[3] = vals[3].upper()
            trd = None
            if (r.customer or "").strip():
                t = conn.execute("SELECT id, role FROM trd WHERE code = ?", (r.customer.strip(),)).fetchone()
                if not t or "C" not in (t["role"] or ""):
                    raise HTTPException(400, f"Rule {n}: {r.customer} is not a customer")
                trd = t["id"]
            dfrom, dto = (r.dfrom or None), (r.dto or None)
            for v in (dfrom, dto):
                if v and len(v) != 10:
                    raise HTTPException(400, f"Rule {n}: dates as YYYY-MM-DD")
            if dfrom and dto and dto < dfrom:
                raise HTTPException(400, f"Rule {n}: valid to is before valid from")
            qmin = r.qmin if r.qmin and r.qmin > 0 else None
            if r.qmin is not None and r.qmin < 0:
                raise HTTPException(400, f"Rule {n}: the quantity break has to be above zero")
            key = (tuple(v.lower() if v else None for v in vals), trd, dfrom, dto, qmin)
            if key in seen:
                raise HTTPException(400, f"Rule {n}: the same criteria are already on another rule")
            seen.add(key)
            args = (*vals, trd, base, r.coef, dfrom, dto, (r.note or "").strip() or None, qmin)
            if r.id and conn.execute(f"SELECT 1 FROM prc WHERE id = ? AND {GRID}", (r.id,)).fetchone():
                conn.execute("UPDATE prc SET brd = ?, ctg = ?, lvl = ?, ptyp = ?, trd = ?, base = ?, coef = ?, "
                             "dfrom = ?, dto = ?, note = ?, qmin = ? WHERE id = ?", (*args, r.id))
                keep.append(r.id)
            else:
                keep.append(conn.execute(
                    "INSERT INTO prc (side, brd, ctg, lvl, ptyp, trd, base, coef, dfrom, dto, note, qmin) "
                    "VALUES ('S', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", args).lastrowid)
        conn.execute(f"DELETE FROM prc WHERE {GRID} AND id NOT IN ({','.join('?' * len(keep)) or 'NULL'})", keep)
        conn.commit()
        trk.done()
        return _grid(conn)
    finally:
        conn.close()


@router.get("/api/parts/{sku}/prices")
def part_prices(sku: str):
    """Every price line of one part, sales and purchase, current and past — newest first."""
    conn = conn_()
    try:
        rows = conn.execute(
            "SELECT p.id, p.side, p.trd, t.code AS trd_code, t.name AS trd_name, p.base, p.price, p.coef, p.cur, "
            "p.dfrom, p.dto, p.note, p.qmin FROM prc p LEFT JOIN trd t ON t.id = p.trd WHERE p.sku = ? "
            "ORDER BY p.side, t.code, COALESCE(p.qmin, 0), p.dfrom IS NULL, p.dfrom DESC, p.id DESC",
            (sku.upper(),)).fetchall()
        today = date.today().isoformat()
        return [dict(r) | {"current": (r["dfrom"] is None or r["dfrom"] <= today) and (r["dto"] is None or r["dto"] >= today)}
                for r in rows]
    finally:
        conn.close()


# ═════════════════════════════ Customer prices and quantity breaks (5.3) ═════════════════════════════
# A part's sales price for every customer (its list price) or for one customer,
# from a quantity on (empty = any), with its dates. All FIX lines of prc, side S.

def _customer_id(conn, code):
    if not (code or "").strip():
        return None
    t = conn.execute("SELECT id, role FROM trd WHERE code = ?", (code.strip(),)).fetchone()
    if not t or "C" not in (t["role"] or ""):
        raise HTTPException(400, f"{code} is not a customer")
    return t["id"]


def add_sales_price(conn, sku, customer_id, qmin, price, cur, dfrom=None, dto=None, note=None):
    """One sales price line. Without a break it follows the dated history of
    set_price (the previous one closes the day before); with a break the same
    part / customer / quantity / start date is replaced."""
    if price is None or price < 0:
        raise HTTPException(400, f"{sku}: the price can't be empty or below zero")
    if qmin is not None and qmin <= 0:
        raise HTTPException(400, f"{sku}: the quantity break has to be above zero")
    for v in (dfrom, dto):
        if v and len(v) != 10:
            raise HTTPException(400, "Dates as YYYY-MM-DD")
    if dfrom and dto and dto < dfrom:
        raise HTTPException(400, "Valid to is before valid from")
    if qmin in (None, 1) and not dto:
        set_price(conn, "S", sku, customer_id, price, cur, dfrom, note)
        return
    conn.execute("DELETE FROM prc WHERE side = 'S' AND base = 'FIX' AND sku = ? AND trd IS ? AND qmin IS ? AND dfrom IS ?",
                 (sku, customer_id, qmin if qmin not in (None, 1) else None, dfrom))
    conn.execute("INSERT INTO prc (side, sku, trd, base, price, cur, dfrom, dto, note, qmin) "
                 "VALUES ('S', ?, ?, 'FIX', ?, ?, ?, ?, ?, ?)",
                 (sku, customer_id, price, cur or None, dfrom, dto, note, qmin if qmin not in (None, 1) else None))


class SalesPriceIn(BaseModel):
    customer: Optional[str] = None     # empty = the list price, every customer
    qmin: Optional[float] = None       # from this quantity (empty = any)
    price: float
    cur: Optional[str] = None          # empty = the base currency
    dfrom: Optional[Day] = None
    dto: Optional[Day] = None
    note: Optional[str] = None


@router.post("/api/parts/{sku}/sales-prices")
def post_sales_price(sku: str, body: SalesPriceIn):
    conn = conn_()
    try:
        p = conn.execute("SELECT sku FROM par WHERE sku = ? COLLATE NOCASE", (sku.strip(),)).fetchone()
        if not p:
            raise HTTPException(404, f"Part {sku} not found")
        sku = p["sku"]
        cid = _customer_id(conn, body.customer)
        cur = (body.cur or "").strip().upper() or currency.base_code(conn)
        if not conn.execute("SELECT 1 FROM cur WHERE code = ?", (cur,)).fetchone():
            raise HTTPException(400, f"Unknown currency {cur}")
        with audit.track(conn, "prc", "side = 'S' AND sku = ?", (sku,)):
            add_sales_price(conn, sku, cid, body.qmin, body.price, cur, body.dfrom or None, body.dto or None,
                            (body.note or "").strip() or None)
        conn.commit()
    finally:
        conn.close()
    return part_prices(sku)


@router.delete("/api/sales-prices/{prc_id}")
def delete_sales_price(prc_id: int):
    """Remove one sales price of a part (list or customer price). Rules on
    criteria go through Parameters > Pricing, supplier prices through the part's suppliers."""
    conn = conn_()
    try:
        r = conn.execute("SELECT * FROM prc WHERE id = ? AND side = 'S' AND sku IS NOT NULL", (prc_id,)).fetchone()
        if not r:
            raise HTTPException(404, "Not a sales price of a part")
        with audit.track(conn, "prc", "id = ?", (prc_id,)):
            conn.execute("DELETE FROM prc WHERE id = ?", (prc_id,))
        conn.commit()
        sku = r["sku"]
    finally:
        conn.close()
    return part_prices(sku)


@router.get("/api/price-list/{customer}")
def price_list(customer: str, day: Optional[str] = None):
    """A customer's price list: every part with a price line written for them
    (their own prices and breaks), then the list prices with breaks — the
    price they pay at each quantity, valid that day (default today)."""
    conn = conn_()
    try:
        return _price_list(conn, customer, day)
    finally:
        conn.close()


def _price_list(conn, customer, day=None):
    d = _today(day)
    t = conn.execute("SELECT id, code, name, lnam, disc FROM trd WHERE code = ?", (customer,)).fetchone()
    if not t:
        raise HTTPException(404, f"Customer {customer} not found")
    rows = conn.execute(
        """SELECT p.sku, par.name, par.uni, p.trd, p.qmin, p.price, p.cur, p.dfrom, p.dto
           FROM prc p JOIN par ON par.sku = p.sku
           WHERE p.side = 'S' AND p.base = 'FIX' AND p.sku IS NOT NULL
             AND (p.trd = ? OR (p.trd IS NULL AND p.sku IN (SELECT sku FROM prc WHERE side = 'S' AND sku IS NOT NULL
                                                         AND (trd = ? OR qmin IS NOT NULL))))
             AND (p.dfrom IS NULL OR p.dfrom <= ?) AND (p.dto IS NULL OR p.dto >= ?)
           ORDER BY p.sku, COALESCE(p.qmin, 0)""", (t["id"], t["id"], d, d)).fetchall()
    parts = {}
    for r in rows:
        x = parts.setdefault(r["sku"], {"sku": r["sku"], "name": r["name"], "uni": r["uni"], "own": False,
                                        "c": {}, "l": {}})
        (x["c"] if r["trd"] else x["l"])[r["qmin"] or 1] = r
        x["own"] = x["own"] or bool(r["trd"])

    def at(steps, q):
        ks = [k for k in steps if k <= q + 1e-9]
        return steps[max(ks)] if ks else None
    out = []
    for x in parts.values():
        # What they pay at each step: their own price, unless the list is lower there (best_line).
        res, last = [], None
        for q in sorted(set(x["c"]) | set(x["l"])):
            c, l = at(x["c"], q), at(x["l"], q)
            pick = c if c and (not l or c["price"] <= l["price"]) else l
            if pick and (last is None or pick["price"] != last):
                res.append({"qmin": q, "price": pick["price"], "cur": pick["cur"] or currency.base_code(conn),
                            "who": "customer" if pick["trd"] else "list", "dto": pick["dto"]})
                last = pick["price"]
        out.append({"sku": x["sku"], "name": x["name"], "uni": x["uni"], "own": x["own"], "steps": res})
    return {"customer": t["code"], "name": t["lnam"] or t["name"], "disc": t["disc"], "day": d, "parts": out}
