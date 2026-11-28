"""Freyja — the Home dashboard: what needs doing, at a glance.

Tiles, each a count, the few most urgent lines and where to go to act on it.
Only the tiles the person is allowed to see (their permissions), and only for
the location picked (their home location by default, or all of theirs).
"""
from datetime import date, timedelta
from typing import Optional

from fastapi import APIRouter, Request

import auth
from core import get_conn

router = APIRouter()

TOP = 5


def _tile(key, group, title, count, items, go, level="info", unit=None, note=None):
    return {"key": key, "group": group, "title": title, "count": count, "items": items[:TOP],
            "go": go, "level": level if count else "ok", "unit": unit, "note": note}


def _in(col, locs):
    return ("", []) if locs is None else (f" AND {col} IN ({','.join('?' * len(locs)) or 'NULL'})", list(locs))


@router.get("/api/dashboard")
def dashboard(request: Request, loc_id: Optional[int] = None):
    user = auth.user_of(request)
    lv = lambda dom: auth.level_of(user, dom)
    allowed = auth.allowed_locs(user)
    if loc_id:
        locs = {loc_id} if allowed is None or loc_id in allowed else set()
    else:
        locs = allowed                     # None = every location
    today = date.today().isoformat()
    month = date.today().replace(day=1).isoformat()
    soon = (date.today() + timedelta(days=7)).isoformat()
    conn = get_conn()
    tiles, kpis = [], []
    try:
        # ───────────── Buying ─────────────
        if lv("PO") >= 1:
            w, p = _in("l.loc", locs)
            rows = conn.execute(
                f"""SELECT h.id, h.num, t.name AS who, h.dcrea,
                           (SELECT ROUND(SUM(qty * COALESCE(price, 0)), 2) FROM orl WHERE orh = h.id AND ltyp <> 'T') AS amt,
                           h.cur
                    FROM orh h JOIN trd t ON t.id = h.trd
                    WHERE h.type = 'PO' AND h.stat = 'DRAFT'
                      AND (NOT EXISTS (SELECT 1 FROM orl l WHERE l.orh = h.id)
                           OR EXISTS (SELECT 1 FROM orl l WHERE l.orh = h.id{w}))
                    ORDER BY h.id""", p).fetchall()
            tiles.append(_tile("po_draft", "Buying", "Draft POs to send", len(rows),
                               [{"label": r["num"], "sub": f"{r['who']} · {r['cur'] or ''} {r['amt'] or 0:,.2f}",
                                 "open": ["po", r["id"]]} for r in rows], ["screen", "po"], "warn"))
            w, p = _in("v.loc", locs)
            rows = conn.execute(
                f"""SELECT v.po, v.po_num, v.line, v.sku, v.qty_open, v.dexp, t.name AS who
                    FROM v_po_line v JOIN trd t ON t.id = v.trd
                    WHERE v.fover = 1{w} ORDER BY v.dexp""", p).fetchall()
            tiles.append(_tile("po_late", "Buying", "Receipts overdue", len(rows),
                               [{"label": f"{r['po_num']}/{r['line']} {r['sku']}",
                                 "sub": f"{r['qty_open']:g} expected {r['dexp']} · {r['who']}", "open": ["po", r["po"]]}
                                for r in rows], ["screen", "po"], "bad"))
        if lv("RCV") >= 1:
            import purchasing
            w, p = _in("m.loc", locs)
            rows = conn.execute(
                f"""SELECT m.id, m.num, m.deta, t.name AS who, l.name AS loc_name
                    FROM mvh m JOIN trd t ON t.id = m.trd JOIN loc l ON l.id = m.loc
                    WHERE m.type = 'RS' AND EXISTS (SELECT 1 FROM mvl WHERE mvh = m.id AND sts = 'IT' AND fcan = 0){w}
                    ORDER BY m.deta IS NULL, m.deta""", p).fetchall()
            items = []
            for r in rows:
                left = sum(purchasing.transit_left(conn, x[0]) for x in conn.execute(
                    "SELECT id FROM mvl WHERE mvh = ? AND sts = 'IT'", (r["id"],)))
                if left > 1e-9:
                    late = r["deta"] and r["deta"] < today
                    items.append({"label": r["num"], "sub": f"{left:g} from {r['who']} → {r['loc_name']}"
                                  + (f" · ETA {r['deta']}" if r["deta"] else ""), "late": bool(late),
                                  "open": ["receipt", r["id"]]})
            tiles.append(_tile("transit", "Buying", "Goods in transit", len(items), items, ["screen", "rcv"],
                               "bad" if any(i["late"] for i in items) else "info",
                               note="ETA passed" if any(i["late"] for i in items) else None))
        if lv("REO") >= 1:
            import reorder
            scope = "ALL" if locs is None else ",".join(str(x) for x in locs) or "0"
            try:
                rl = reorder.get_reorder_list(scope=scope, levels=None) if (locs is None or locs) else []
            except Exception:
                rl = []
            so = [r for r in rl if r["source"] == "SO"]
            tiles.append(_tile("reorder", "Buying", "To reorder", len(rl),
                               [{"label": r["sku"], "sub": f"{r['loc_name']} · " + (f"{r['qty_proposed']:g}" if r['qty_proposed'] is not None else "qty to decide")
                                 + (" · customer order" if r["source"] == "SO" else ""), "open": ["reorder", None]}
                                for r in sorted(rl, key=lambda r: r["source"] != "SO")],
                               ["screen", "reorder"], "warn",
                               note=f"{len(so)} for customer orders" if so else None))
        if lv("INV") >= 1:
            rows = conn.execute(
                """SELECT i.id, i.num, i.ref, i.ddue, i.amt, i.cur, t.name AS who FROM inh i JOIN trd t ON t.id = i.trd
                   WHERE i.type IN ('SI','CI') AND i.fpay = 0 AND i.ddue IS NOT NULL AND i.ddue <= ?
                   ORDER BY i.ddue""", (soon,)).fetchall()
            tiles.append(_tile("sinv_due", "Buying", "Supplier invoices due (7 days)", len(rows),
                               [{"label": f"{r['ref'] or r['num']}", "sub": f"{r['who']} · {r['cur'] or ''} {r['amt'] or 0:,.2f}"
                                 f" · due {r['ddue']}", "late": r["ddue"] < today, "open": ["sinv", r["id"]]} for r in rows],
                               ["screen", "inv"], "warn"))

        # ───────────── Selling ─────────────
        if lv("SAL") >= 1 or lv("DEL") >= 1:
            w, p = _in("v.loc", locs)
            rows = conn.execute(
                f"""SELECT v.so, v.num, t.name AS who, MIN(v.dneed) AS dneed, SUM(v.qty_open) AS q, COUNT(*) AS n
                    FROM v_so_line v JOIN trd t ON t.id = v.trd
                    WHERE v.qty_open > 0{w} GROUP BY v.so ORDER BY dneed IS NULL, dneed""", p).fetchall()
            late = [r for r in rows if r["dneed"] and r["dneed"] < today]
            tiles.append(_tile("to_deliver", "Selling", "Orders to deliver", len(rows),
                               [{"label": r["num"], "sub": f"{r['who']} · {r['n']} line(s)"
                                 + (f" · needed {r['dneed']}" if r["dneed"] else ""),
                                 "late": bool(r["dneed"] and r["dneed"] < today), "open": ["sale", r["so"]]} for r in rows],
                               ["screen", "del"], "bad" if late else "warn",
                               note=f"{len(late)} late" if late else None))
        if lv("SAL") >= 1:
            import billing
            dl = billing.deliveries_pending(conn)
            tot = {}
            for d in dl:
                tot[d["cur"]] = tot.get(d["cur"], 0) + d["amount"]
            tiles.append(_tile("to_invoice", "Selling", "Deliveries to invoice", len(dl),
                               [{"label": d["num"], "sub": f"{d['trd_name']} · {d['cur'] or ''} {d['amount']:,.2f}",
                                 "open": ["cinv_todo", d["trd_code"]]} for d in dl],
                               ["screen", "cinv_todo"], "warn",
                               note=" + ".join(f"{c or ''} {v:,.2f}" for c, v in tot.items()) or None))
            rows = conn.execute(
                """SELECT h.id, h.num, t.name AS who, h.dsent, h.dval FROM orh h JOIN trd t ON t.id = h.trd
                   WHERE h.type = 'QO' AND h.stat = 'SENT' ORDER BY h.dval IS NULL, h.dval""").fetchall()
            tiles.append(_tile("quotes", "Selling", "Quotes waiting for an answer", len(rows),
                               [{"label": r["num"], "sub": f"{r['who']}" + (f" · valid to {r['dval']}" if r["dval"] else ""),
                                 "late": bool(r["dval"] and r["dval"] < today), "open": ["sale", r["id"]]} for r in rows],
                               ["screen", "quotes"], "info"))

            # ───────────── Money ─────────────
            import credit
            owed = credit.owed_by(conn)
            names = {r["id"]: r for r in conn.execute("SELECT id, code, name, COALESCE(cst, 'G') AS cst, cstr FROM trd")}
            over = sorted([(k, v) for k, v in owed.items() if v["overdue"] > 0], key=lambda x: -x[1]["overdue"])
            tiles.append(_tile("overdue", "Money", "Customers overdue", len(over),
                               [{"label": names[k]["code"], "sub": f"{names[k]['name']} · {v['overdue']:,.2f} overdue"
                                 f" since {v['oldest_due']}", "late": True, "cst": names[k]["cst"],
                                 "open": ["receivables", None]} for k, v in over],
                               ["screen", "receivables"], "bad",
                               note=f"{sum(v['overdue'] for _, v in over):,.2f} overdue" if over else None))
            flagged = [r for r in names.values() if r["cst"] in ("O", "R")]
            flagged.sort(key=lambda r: r["cst"] != "R")
            tiles.append(_tile("flagged", "Money", "Customers on watch or blocked", len(flagged),
                               [{"label": r["code"], "sub": f"{r['name']}" + (f" · {r['cstr']}" if r["cstr"] else ""),
                                 "cst": r["cst"], "open": ["receivables", None]} for r in flagged],
                               ["screen", "receivables"], "bad" if any(r["cst"] == "R" for r in flagged) else "warn"))

            # KPIs: what went out this month, at what margin (per currency).
            w, p = _in("m.loc", locs)
            k = {}
            for r in conn.execute(
                    f"""SELECT o.cur, SUM(ml.qty * ol.price * (1 - COALESCE(ol.disc, 0) / 100.0)) AS amt,
                               SUM(ml.qty * COALESCE(ml.val, 0)) + COALESCE(SUM((SELECT SUM(amt) FROM cva WHERE dlv = ml.id)), 0) AS cost
                        FROM mvl ml JOIN mvh m ON m.id = ml.mvh AND m.type = 'DC' AND m.lnk IS NULL
                        JOIN orl ol ON ol.id = ml.orl JOIN orh o ON o.id = ol.orh
                        WHERE ml.fcan = 0 AND m.ddoc >= ?{w} GROUP BY o.cur""", [month] + p):
                k[r["cur"]] = {"sales": round(r["amt"] or 0, 2), "margin": round((r["amt"] or 0) - (r["cost"] or 0), 2)}
            for cur, v in k.items():
                kpis.append({"label": f"Sold this month ({cur})", "value": v["sales"], "cur": cur})
                kpis.append({"label": f"Margin this month ({cur})", "value": v["margin"], "cur": cur,
                             "pct": round(v["margin"] / v["sales"] * 100, 1) if v["sales"] else None})

        # ───────────── Stock ─────────────
        if lv("PAR") >= 1:
            w, p = _in("s.loc", locs)
            rows = conn.execute(
                f"""SELECT s.sku, s.sts, l.name AS loc_name, SUM(s.qty) AS q, c.name AS sts_name
                    FROM stk s JOIN loc l ON l.id = s.loc
                    LEFT JOIN cod c ON c.dom = 'stk.sts' AND c.code = s.sts
                    WHERE s.sts IN ('DM','QT','BL') AND s.qty > 0{w}
                    GROUP BY s.sku, s.loc, s.sts ORDER BY s.sts, s.sku""", p).fetchall()
            tiles.append(_tile("apart", "Stock", "Stock set apart", len(rows),
                               [{"label": r["sku"], "sub": f"{r['q']:g} {(r['sts_name'] or r['sts']).lower()} · {r['loc_name']}",
                                 "open": ["part", r["sku"]]} for r in rows], ["screen", "mv"], "warn",
                               note="damaged, quarantine, blocked"))
        if lv("SAL") >= 1:
            w, p = _in("m.loc", locs)
            rows = conn.execute(
                f"""SELECT m.id, m.num, ml.sku, o.num AS so_num,
                           ol.price * (1 - COALESCE(ol.disc, 0) / 100.0) AS price,
                           COALESCE(ml.val, 0) + COALESCE((SELECT SUM(amt) FROM cva WHERE dlv = ml.id), 0) / ml.qty AS cost
                    FROM mvl ml JOIN mvh m ON m.id = ml.mvh AND m.type = 'DC' AND m.lnk IS NULL
                    JOIN orl ol ON ol.id = ml.orl JOIN orh o ON o.id = ol.orh
                    WHERE ml.fcan = 0 AND m.ddoc >= ?{w}
                      AND ol.price * (1 - COALESCE(ol.disc, 0) / 100.0) <
                          COALESCE(ml.val, 0) + COALESCE((SELECT SUM(amt) FROM cva WHERE dlv = ml.id), 0) / ml.qty
                    ORDER BY m.id DESC""", [month] + p).fetchall()
            tiles.append(_tile("below_cost", "Stock", "Sold below cost this month", len(rows),
                               [{"label": f"{r['num']} {r['sku']}", "sub": f"{r['so_num']} · price {r['price']:,.2f} < cost {r['cost']:,.2f}",
                                 "open": ["delivery", r["id"]]} for r in rows], ["screen", "del"], "bad"))
        return {"tiles": tiles, "kpis": kpis, "today": today, "loc_id": loc_id}
    finally:
        conn.close()
