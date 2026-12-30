"""Freyja — the reorder: rules evaluated on stock + on order."""
import sqlite3
from datetime import date, datetime
from pathlib import Path
from typing import List, Optional

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel

import auth
import replacements
import currency
import landed
import numbering
import units
from core import (ROOT, DB_PATH, FRONTEND_DIR, APP_VERSION, get_conn, backup_db, wildcard_to_sql,
                  integrity_to_http, check_code as _check_code, check_pct as _check_pct, resolve_sku,
                  REORDER_LOC_TYPES)

router = APIRouter()


import purchasing

# ═════════════════════════════ Reordering ═════════════════════════════

# The full ABC classification list — fixed, not derived from which levels
# happen to be in use yet.
ABC_LEVELS = ["A", "B", "C", "D"]


@router.get("/api/abc-levels")
def list_abc_levels():
    """Powers the 'Use ABC code?' popup on Stock Reordering."""
    return ABC_LEVELS


# Rule codes with real engine logic today. 50+ (MRP/MRP II/DDMRP) are still
# stubs (see cod, dom 'res.res') — parts on those rules are left out.
ACTIVE_RULE_CODES = (11, 12, 21, 22, 31, 32, 40, 60, 61, 62)


def _position_label(stock: float, qto: float, qdraft: float = 0, qres: float = 0, qit: float = 0) -> str:
    """How the stock position is described in the reason text."""
    parts, names = [stock], ["Stock"]
    if qit:
        parts.append(qit); names.append("in transit")
    if qto:
        parts.append(qto); names.append("on order")
    if qdraft:
        parts.append(qdraft); names.append("draft PO / planned MO")
    if len(parts) == 1 and not qres:
        return f"Stock ({stock:g})"
    txt = " + ".join(names) + (" − orders to serve" if qres else "")
    nums = " + ".join(f"{p:g}" for p in parts) + (f" − {qres:g}" if qres else "")
    return f"{txt} ({nums} = {sum(parts) - qres:g})"


def _evaluate_rule(res_code: int, par1: float, par2: float, stock: float, qto: float,
                   last_in: Optional[str], today: date, qdraft: float = 0, qres: float = 0, qit: float = 0):
    """Given one RES row plus the stock position (stock + qty on order + qty on
    draft POs − what confirmed customer orders still need), decide whether it
    triggers and what to suggest.
    Returns (triggered, proposed_qty or None, reason)."""
    pos = stock + qit + qto + qdraft - qres
    lbl = _position_label(stock, qto, qdraft, qres, qit)

    if res_code == 11:  # Manual, strict
        if pos < par1:
            return True, None, f"{lbl} is below safety stock ({par1:g}) — will be missing soon, qty to decide."
        return False, None, None

    if res_code == 12:  # Manual, inclusive
        if pos <= par1:
            return True, None, f"{lbl} is at or below safety stock ({par1:g}) — will be missing soon, qty to decide."
        return False, None, None

    if res_code == 21:  # Reorder point, fixed qty, strict
        if pos < par1:
            return True, par2, f"{lbl} is below safety stock ({par1:g}) — order the fixed reorder amount of {par2:g}."
        return False, None, None

    if res_code == 22:  # Reorder point, fixed qty, inclusive
        if pos <= par1:
            return True, par2, f"{lbl} is at or below safety stock ({par1:g}) — order the fixed reorder amount of {par2:g}."
        return False, None, None

    if res_code == 31:  # Min/Max, order-up-to, strict
        if pos < par1:
            qty = max(par2 - pos, 0)
            return True, qty, f"{lbl} is below MIN ({par1:g}) — order up to MAX ({par2:g}), so order {qty:g}."
        return False, None, None

    if res_code == 32:  # Min/Max, order-up-to, inclusive
        if pos <= par1:
            qty = max(par2 - pos, 0)
            return True, qty, f"{lbl} is at or below MIN ({par1:g}) — order up to MAX ({par2:g}), so order {qty:g}."
        return False, None, None

    if res_code == 40:  # Periodic
        # last_in = date last ordered (last PO), falling back to last receipt.
        if qto or qdraft or qit:
            return False, None, None  # already on order / in a draft PO / on its way for this cycle
        if not last_in:
            return False, None, None  # no order or receipt history yet
        days_since = (today - date.fromisoformat(last_in)).days
        if days_since >= par1:
            return True, par2, (
                f"Last ordered {last_in} ({days_since} days ago, reorder interval is "
                f"{par1:g} days) — order the fixed reorder amount of {par2:g}."
            )
        return False, None, None

    return False, None, None


@router.get("/api/reorder")
def get_reorder_list(
    scope: str = Query("ALL", description="Comma-separated location ids, or 'ALL' for every own stock location"),
    levels: Optional[str] = Query(None, description="Comma-separated PAR.lvl values to include, e.g. 'A,C'"),
):
    """For every part with an active restocking rule in the selected
    locations, evaluate its trigger against the stock position (stock on hand
    + open and draft purchase orders − confirmed customer orders not delivered)
    and return the ones that fire. Parts ordered by customers and not covered
    by stock + purchase orders come too, rule or not, for what is missing."""
    conn = get_conn()
    try:
        if scope in ("ALL", "", None):
            loc_ids = [r["id"] for r in conn.execute(
                "SELECT l.id FROM loc l JOIN trd t ON t.id = l.trd "
                f"WHERE instr(t.role, 'O') > 0 AND l.type IN ({','.join('?' * len(REORDER_LOC_TYPES))})",
                REORDER_LOC_TYPES).fetchall()]
        else:
            try:
                loc_ids = [int(t) for t in scope.split(",") if t.strip()]
            except ValueError:
                raise HTTPException(400, "scope must be 'ALL' or comma-separated location ids")
        if not loc_ids:
            return []

        level_list = [lv.strip() for lv in levels.split(",") if lv.strip()] if levels else None

        sql = (
            "SELECT r.sku, r.loc, r.res, r.par1, r.par2, r.par3, "
            "p.name, p.brd AS brand, p.lvl AS level, p.uni AS unit, p.ptyp, "
            "l.full AS loc_full, l.name AS loc_name, l.cur AS currency, t.name AS own_name "
            "FROM res r "
            "JOIN par p ON p.sku = r.sku "
            "JOIN loc l ON l.id = r.loc "
            "JOIN trd t ON t.id = l.trd "
            f"WHERE r.loc IN ({','.join('?' * len(loc_ids))}) "
            f"AND r.res IN ({','.join('?' * len(ACTIVE_RULE_CODES))})"
        )
        params: list = list(loc_ids) + list(ACTIVE_RULE_CODES)
        if level_list:
            sql += f" AND p.lvl IN ({','.join('?' * len(level_list))})"
            params.extend(level_list)
        res_rows = conn.execute(sql, params).fetchall()

        # Stock per part/location (bins and owners collapsed), weighted unit
        # value, and the most recent receipt date (used by code 40).
        stk_by_key = {
            (r["sku"], r["loc"]): dict(r) for r in conn.execute(
                "SELECT sku, loc, SUM(qty) AS qty, "
                "CASE WHEN SUM(qty) > 0 THEN SUM(qty * val) / SUM(qty) ELSE 0 END AS val, "
                "MAX(dti) AS last_in FROM stk WHERE sts = 'OK' GROUP BY sku, loc"
            ).fetchall()
        }
        # Paid and on its way (supplier invoice in advance): not usable yet,
        # but it will be — it counts in the position like stock on order.
        it_by_key = {(r["sku"], r["loc"]): r["q"] for r in conn.execute(
            "SELECT sku, loc, SUM(qty) AS q FROM stk WHERE sts = 'IT' GROUP BY sku, loc HAVING SUM(qty) > 0")}
        qto_by_key = {(r["sku"], r["loc"]): dict(r) for r in conn.execute(
            "SELECT sku, loc, qto, qdraft, dnext FROM v_qto").fetchall()}
        # Manufacturing orders count as supply of the part made, like purchase
        # orders: released / in progress = on order, planned = like a draft PO.
        mo_by_key: dict = {}
        for r in conn.execute(
                "SELECT o.num, o.msku AS sku, o.loc, o.stat, o.mdue, o.mqty - COALESCE((SELECT SUM(ml.qty) FROM mvl ml "
                "JOIN mvh mh ON mh.id = ml.mvh AND mh.type = 'MR' WHERE mh.mor = o.id AND ml.sku = o.msku AND ml.fcan = 0), 0) AS qleft "
                "FROM orh o WHERE o.type = 'MO' AND o.stat IN ('DRAFT','CONFIRMED','PARTIAL')"):
            if r["qleft"] <= 1e-9:
                continue
            key = (r["sku"], r["loc"])
            q = qto_by_key.setdefault(key, {"sku": r["sku"], "loc": r["loc"], "qto": 0, "qdraft": 0, "dnext": None})
            firm = r["stat"] != "DRAFT"
            q["qto" if firm else "qdraft"] = round((q["qto" if firm else "qdraft"] or 0) + r["qleft"], units.QDEC)
            if firm and r["mdue"] and (not q["dnext"] or r["mdue"] < q["dnext"]):
                q["dnext"] = r["mdue"]
            m = mo_by_key.setdefault(key, {"firm": 0.0, "planned": 0.0, "nums": []})
            m["firm" if firm else "planned"] = round(m["firm" if firm else "planned"] + r["qleft"], units.QDEC)
            m["nums"].append(r["num"])
        # Last time each part/location was ordered (any PO not cancelled) — code 40.
        last_po = {(r["sku"], r["loc"]): r["d"] for r in conn.execute(
            "SELECT l.sku, l.loc, MAX(h.dcrea) AS d FROM orl l JOIN orh h ON h.id = l.orh "
            "WHERE h.type = 'PO' AND h.stat <> 'CANCELLED' GROUP BY l.sku, l.loc").fetchall()}

        # Suppliers per part (default first), with landed cost = price x coef.
        sup_by_sku: dict = {}
        for p in conn.execute(
                "SELECT p.sku, t.code, t.name, p.price, p.cur, p.fdef, p.moq, p.mult, p.puni, p.pfac, "
                "COALESCE(t.coef, 1) AS coef, a.uni AS suni, "
                "COALESCE(p.lead, t.lead, 0) AS lead FROM v_psu p JOIN trd t ON t.id = p.trd "
                "JOIN par a ON a.sku = p.sku "
                "WHERE t.fact = 1 ORDER BY p.fdef DESC, t.name").fetchall():
            d = dict(p)
            # Everything the reorder compares and rounds is in stock units: price
            # per piece, minimum and multiple in pieces (a box of 12 = multiple of 12).
            pk = units.pack_of(p["puni"], p["pfac"], p["price"], p["moq"], p["mult"])
            d["price"], d["moq"], d["mult"] = pk["price_su"], pk["moq_su"], pk["mult_su"]
            d["pfac"] = pk["pfac"]
            d["pack"] = units.pack_label(p["puni"], pk["pfac"], p["suni"])
            d["landed"] = round(pk["price_su"] * p["coef"], 4) if pk["price_su"] is not None else None
            sup_by_sku.setdefault(p["sku"], []).append(d)

        # A part with no supplier of its own falls back to its brand's default
        # supplier, so one row on the brand covers a whole catalogue. There is
        # no price on a brand, so those lines arrive with the price left open.
        brd_by_sku = {r["sku"]: r["brd"] for r in conn.execute(
            "SELECT sku, brd FROM par WHERE brd IS NOT NULL AND brd <> ''")}
        brand_sup: dict = {}
        for r in conn.execute(
                "SELECT c.code AS brd, t.code, t.name, COALESCE(t.coef, 1) AS coef, "
                "COALESCE(t.lead, 0) AS lead FROM cod c JOIN trd t ON t.id = c.sdef "
                "WHERE c.dom = 'par.brd' AND t.fact = 1"):
            brand_sup[(r["brd"], None)] = {
                "sku": None, "code": r["code"], "name": r["name"], "price": None, "cur": None,
                "fdef": 1, "moq": None, "mult": None, "coef": r["coef"], "lead": r["lead"],
                "landed": None, "from_brand": r["brd"]}

        # What confirmed customer orders still need, per part / location.
        dem_by_key: dict = {}
        for d in conn.execute(
                "SELECT l.sku, l.loc, l.num, l.qty_open, l.dneed FROM v_so_line l "
                "WHERE l.qty_open > 0 ORDER BY l.dneed IS NULL, l.dneed, l.num").fetchall():
            e = dem_by_key.setdefault((d["sku"], d["loc"]), {"qty": 0.0, "orders": [], "dfirst": None})
            e["qty"] = round(e["qty"] + d["qty_open"], units.QDEC)
            if d["num"] not in e["orders"]:
                e["orders"].append(d["num"])
            if d["dneed"] and (not e["dfirst"] or d["dneed"] < e["dfirst"]):
                e["dfirst"] = d["dneed"]

        # Components of manufacturing orders not issued yet (planned ones too):
        # demand on the plant's stock, like a customer order, needed by the start.
        for d in conn.execute(
                "SELECT l.id, l.sku, l.loc, l.qty, o.num, o.mstart FROM orl l JOIN orh o ON o.id = l.orh "
                "WHERE o.type = 'MO' AND o.stat IN ('DRAFT','CONFIRMED','PARTIAL') ORDER BY o.mstart, o.num").fetchall():
            issued = conn.execute("SELECT COALESCE(SUM(ml.qty), 0) FROM mvl ml JOIN mvh mh ON mh.id = ml.mvh AND mh.type = 'MI' "
                                  "WHERE ml.orl = ? AND ml.fcan = 0", (d["id"],)).fetchone()[0]
            left = round(d["qty"] - issued, units.QDEC)
            if left <= 1e-9:
                continue
            e = dem_by_key.setdefault((d["sku"], d["loc"]), {"qty": 0.0, "orders": [], "dfirst": None})
            e["qty"] = round(e["qty"] + left, units.QDEC)
            e.setdefault("mos", [])
            if d["num"] not in e["orders"]:
                e["orders"].append(d["num"])
                e["mos"].append(d["num"])
            if d["mstart"] and (not e["dfirst"] or d["mstart"] < e["dfirst"]):
                e["dfirst"] = d["mstart"]

        # Replaced parts: never bought again; their figures move to the part
        # that replaces them (replacements.py).
        replaced = replacements.fold_for_reorder(conn, stk_by_key, it_by_key, qto_by_key, dem_by_key)

        def suppliers_of(sku, loc):
            sups = sup_by_sku.get(sku, [])
            if not sups:
                brd = brd_by_sku.get(sku)
                fallback = brand_sup.get((brd, loc)) or brand_sup.get((brd, None)) if brd else None
                if fallback:
                    sups = [fallback]
            return sups

        made_ok: dict = {}

        def makeable(sku):
            """A made part with a bill of materials released for today."""
            if sku not in made_ok:
                import manufacturing
                made_ok[sku] = manufacturing.applicable(conn, sku, today.isoformat()) is not None
            return made_ok[sku]

        def line(r, source, res_code, proposed, reason, stock, val, qto, qdraft, q, dem, qit=0):
            ptyp = (r.get("ptyp") if isinstance(r, dict) else r["ptyp"]) or "B"
            make = ptyp.upper() in ("M", "BM")
            sups = suppliers_of(r["sku"], r["loc"])
            if make and ptyp.upper() == "M":
                sups = []                                # made, never bought
            raw, round_note = proposed, None
            if proposed is not None:
                # Whole units stay whole: 2.5 filters is not a proposal.
                whole = units.round_up(conn, r["sku"], proposed)
                if whole != proposed:
                    proposed = whole
                    reason = f"{reason} Rounded up to {proposed:g} {r['unit'] or ''} (whole units)."
            if proposed is not None and sups:
                proposed, round_note = purchasing.round_order_qty(proposed, sups[0]["moq"], sups[0]["mult"])
                if round_note:
                    reason = f"{reason} Rounded up to {proposed:g} ({round_note})."
                if sups[0].get("pack"):
                    reason = f"{reason} {units.in_pack(proposed, sups[0]['puni'], sups[0]['pfac'], r['unit'])}."
            qres = dem["qty"] if dem else 0
            return {
                "sku": r["sku"], "name": r["name"], "brand": r["brand"],
                "level": r["level"], "unit": r["unit"],
                "loc_id": r["loc"], "loc_full": r["loc_full"], "loc_name": r["loc_name"],
                "own_name": r["own_name"], "currency": r["currency"], "res_code": res_code,
                "source": source,       # RULE: a restocking rule · SO: customer orders not covered
                "stock": stock, "qto": qto, "qdraft": qdraft, "next_expected": q["dnext"] if q else None,
                "qtransit": qit,
                "qres": qres, "so_nums": dem["orders"] if dem else [], "dneed": dem["dfirst"] if dem else None,
                "val": val,
                "qty_proposed": proposed, "qty_raw": raw, "round_note": round_note,
                "qty_editable": res_code in (11, 12),   # manual rules: the user types the qty
                "suppliers": sups,
                # default supplier first; a made part: MAKE (a buy-or-make part with a supplier: buy by default)
                "supplier": sups[0]["code"] if sups else ("MAKE" if make else None),
                "make": make, "make_ok": makeable(r["sku"]) if make else False,
                "mo": mo_by_key.get((r["sku"], r["loc"])),
                "mo_nums": dem.get("mos", []) if dem else [],
                "qty_after_order": (stock + qit + qto + qdraft - qres + proposed) if proposed is not None else None,
                "total_value": (proposed * val) if proposed is not None else None,
                "reason": reason,
            }

        today = date.today()
        ddm = None                     # the DDMRP figures, read once when a rule 60 comes up
        results = []
        done = set()
        for r in res_rows:
            if r["sku"] in replaced:
                continue
            key = (r["sku"], r["loc"])
            s = stk_by_key.get(key)
            q = qto_by_key.get(key)
            dem = dem_by_key.get(key)
            stock = s["qty"] if s else 0
            val = s["val"] if s else 0
            last_in = last_po.get(key) or (s["last_in"] if s else None)
            qto = q["qto"] if q else 0
            qdraft = q["qdraft"] if q else 0
            qres = dem["qty"] if dem else 0
            qit = it_by_key.get(key, 0)

            buf = None                 # DDMRP: the buffer, so the screen can draw it
            if r["res"] in (60, 61, 62):
                if ddm is None:
                    import ddmrp
                    ddm = ddmrp.Context(conn, today)
                triggered, proposed, reason = ddmrp.evaluate(ddm, r["sku"], r["loc"], r["par1"], r["par2"],
                                                             stock, qit, qto, qdraft, r["par3"], r["res"])
                if triggered:
                    buf = ddmrp.slim(ddmrp.buffer(ddm, r["sku"], r["loc"], r["par1"], r["par2"],
                                                  stock, qit, qto, qdraft, r["par3"], r["res"]))
            else:
                triggered, proposed, reason = _evaluate_rule(r["res"], r["par1"], r["par2"], stock, qto,
                                                             last_in, today, qdraft, qres, qit)
            if not triggered:
                continue
            # The rule must at least cover the customer orders it is short of.
            short = round(qres - (stock + qit + qto + qdraft), 2)
            if proposed is not None and short > proposed:
                reason = f"{reason} Raised to {short:g} to cover the orders ({', '.join(dem['orders'])})."
                proposed = short
            done.add(key)
            results.append(line(r, "RULE", r["res"], proposed, reason, stock, val, qto, qdraft, q, dem, qit))
            results[-1]["buffer"] = buf

        # Customer orders not covered by stock + on order, for parts without a
        # rule here (or whose rule did not fire): order what is missing.
        loc_set = set(loc_ids)
        info = {}
        for key, dem in dem_by_key.items():
            if key in done or key[1] not in loc_set:
                continue
            s = stk_by_key.get(key)
            q = qto_by_key.get(key)
            stock = s["qty"] if s else 0
            qto = q["qto"] if q else 0
            qdraft = q["qdraft"] if q else 0
            qit = it_by_key.get(key, 0)
            short = round(dem["qty"] - (stock + qit + qto + qdraft), units.QDEC)
            if short <= 1e-9:
                continue
            if key[0] not in info:
                info[key[0]] = conn.execute("SELECT name, brd AS brand, lvl AS level, uni AS unit, ptyp FROM par WHERE sku = ?",
                                            (key[0],)).fetchone()
            p = info[key[0]]
            if not p or (level_list and p["level"] not in level_list):
                continue
            l = conn.execute("SELECT l.full AS loc_full, l.name AS loc_name, l.cur AS currency, t.name AS own_name "
                             "FROM loc l JOIN trd t ON t.id = l.trd WHERE l.id = ?", (key[1],)).fetchone()
            r = {"sku": key[0], "loc": key[1], **dict(p), **dict(l)}
            when = f" by {dem['dfirst']}" if dem["dfirst"] else ""
            mos = dem.get("mos", [])
            sos = [o for o in dem["orders"] if o not in mos]
            who = " and ".join(x for x in (
                (f"Customer order{'s' if len(sos) > 1 else ''} {', '.join(sos)}" if sos else ""),
                (f"{'manufacturing' if sos else 'Manufacturing'} order{'s' if len(mos) > 1 else ''} {', '.join(mos)}" if mos else "")) if x)
            reason = (f"{who} need{'' if len(dem['orders']) > 1 else 's'} {dem['qty']:g}{when} — "
                      f"{_position_label(stock, qto, qdraft, 0, qit)} — order the {short:g} missing.")
            results.append(line(r, "SO", None, short, reason, stock, s["val"] if s else 0, qto, qdraft, q, dem, qit))
        return results
    finally:
        conn.close()
