"""Freyja — kits (standard jobs) on quotations and sales orders.

A kit is a part of type K. Nothing new describes it:
  * its content is its bill of materials (bom / bml): the revision that
    applies on the day, revisions and validity dates included;
  * its labour is its routing (rtg / rto / rtl): hours per labour type, sold
    at the labour type's selling rate (lab.srate);
  * its flat rate is its price in the price table (prc), dated and per customer
    like any other price.

On a quotation or sales order a kit becomes one kit line (ltyp K) heading its
lines: the components (P lines, picked and delivered like any part) and the
labour (F lines, fee LAB). The money is on those lines, never on the K line:
  * FLAT: the flat rate x the quantity is spread over the lines in proportion
    to their normal price, the rounding going on the biggest line — so
    invoices, credit notes, VAT and margins need nothing special;
  * SUM: every line at its normal price, the kit is only a shortcut.
A line added to the kit later (orl.kx) is either charged on top (C, at its
normal price) or included in the flat rate (I): price 0, its cost still counts
in the margin of the job.

A kit ticked "made" (par.kmake) is not exploded: it is an ordinary part line,
made to order by a manufacturing order from the same bill of materials and
routing, and sold at its flat rate.

How the customer sees it (par.kprt, frozen on the K line): K the kit line
only · KC the kit line and its components without prices · C the components
only, each with its price.
"""
from fastapi import HTTPException

import pricing
import units

PRINT_MODES = ("K", "KC", "C")
PRICE_MODES = ("FLAT", "SUM")


def is_kit(part) -> bool:
    return (part["ptyp"] or "").upper() == "K"


def is_sales_kit(part) -> bool:
    """Exploded on an order (not made)."""
    return is_kit(part) and not part["kmake"]


def content(conn, sku, qty, day=None):
    """What `qty` kits are made of on a day: components and labour hours.
    Phantom components are exploded in place, like on a manufacturing order."""
    import manufacturing as mfg
    b = mfg.applicable(conn, sku, day)
    if not b:
        raise HTTPException(400, f"Kit {sku} has no released bill of materials valid today — "
                                 "its content is its bill of materials (Manufacturing > Bills of materials)")
    parts = {}

    def walk(bom, factor, depth):
        if depth > 10:
            raise HTTPException(400, f"Kit {sku}: phantom components nest too deep")
        for l in conn.execute("SELECT l.*, p.ptyp FROM bml l JOIN par p ON p.sku = l.sku WHERE l.bom = ? ORDER BY l.line",
                              (bom["id"],)):
            q = factor * l["qty"] / bom["qty"]
            if l["fphan"]:
                sub = mfg.applicable(conn, l["sku"], day)
                if sub:
                    walk(sub, q, depth + 1)
                    continue
            parts[l["sku"]] = parts.get(l["sku"], 0) + q
    walk(b, qty, 0)
    labour = {}
    r = mfg.applicable(conn, sku, day, "rtg")
    if r:
        for t in conn.execute(
                "SELECT t.lab, t.npeop, t.setup, t.run, b.code, b.name, b.rate, b.srate FROM rto o "
                "JOIN rtl t ON t.rto = o.id JOIN lab b ON b.id = t.lab WHERE o.rtg = ? AND o.sub IS NULL "
                "ORDER BY o.opr, t.id", (r["id"],)):
            h = t["npeop"] * (t["setup"] + t["run"] * qty)
            if h <= 0:
                continue
            x = labour.setdefault(t["lab"], {"lab": t["lab"], "code": t["code"], "name": t["name"],
                                             "rate": t["rate"], "srate": t["srate"], "hours": 0.0})
            x["hours"] += h
    # A whole-unit part needed 1.5 times is 2 on the order: rounded up to its unit.
    comps = [{"sku": s, "qty": units.round_up(conn, s, round(q, 6))} for s, q in parts.items() if q > 1e-9]
    if not comps and not labour:
        raise HTTPException(400, f"Kit {sku}: its bill of materials is empty")
    return comps, list(labour.values())


def _weights(lines):
    """Normal value of each line: the weight its share of the flat rate follows."""
    w = [max((l["qty"] or 0) * (l["base"] or 0), 0) for l in lines]
    if sum(w) <= 0:
        w = [l["qty"] or 0 for l in lines]
    if sum(w) <= 0:
        w = [1] * len(lines)
    return w


def spread(total, lines):
    """Unit prices for the lines so that sum(qty x price) = total exactly, in
    proportion to their weights; the rounding left goes on the biggest line."""
    if not lines:
        return []
    w = _weights(lines)
    tw = sum(w)
    amounts = [round(total * x / tw, 2) for x in w]
    amounts[max(range(len(lines)), key=lambda i: w[i])] += round(total - sum(amounts), 2)
    out = []
    for l, a in zip(lines, amounts):
        q = l["qty"] or 0
        out.append(round(a / q, 6) if q else 0)
    # Unit prices with 6 decimals can leave a cent: put it back on the biggest line.
    got = sum(round((l["qty"] or 0) * p, 2) for l, p in zip(lines, out))
    diff = round(total - got, 2)
    if abs(diff) >= 0.005:
        i = max(range(len(lines)), key=lambda i: w[i])
        q = lines[i]["qty"] or 1
        out[i] = round(out[i] + diff / q, 6)
    return out


def _base_price(conn, sku, loc_id, cur, customer_id):
    return pricing.price_for(conn, sku, loc_id, cur, customer_id)["price"]


def kit_price(conn, sku, loc_id, cur, customer_id):
    """The flat rate of one kit for this customer (None when no price is set)."""
    return _base_price(conn, sku, loc_id, cur, customer_id)


def explode(conn, h, part, qty, loc_id, insert_line, flat=None, dneed=None):
    """Write the kit line and its lines on order h (QO / SO). insert_line(**cols)
    inserts one orl row and returns its id. Returns the id of the K line."""
    mode = (part["kprc"] or "FLAT").upper()
    comps, labour = content(conn, part["sku"], qty)
    if mode == "FLAT":
        if flat is None:
            flat = kit_price(conn, part["sku"], loc_id, h["cur"], h["trd"])
        if flat is None:
            raise HTTPException(400, f"Kit {part['sku']} has no flat rate — set its price (Parts > Info: list price, "
                                     "or a customer price), type the price, or price it as the sum of its lines")
    kid = insert_line(ltyp="K", sku=part["sku"], loc=loc_id, qty=qty, kflat=flat if mode == "FLAT" else None,
                      kprt=(part["kprt"] or "K").upper(), dneed=dneed)
    rows = []
    for c in comps:
        rows.append({"ltyp": "P", "sku": c["sku"], "qty": c["qty"],
                     "base": _base_price(conn, c["sku"], loc_id, h["cur"], h["trd"])})
    for lb in labour:
        rate = lb["srate"]
        if rate is None and mode == "SUM":
            raise HTTPException(400, f"Labour type {lb['code']} has no selling rate per hour — set it in "
                                     "Manufacturing > Cost centres & labour, or price the kit at a flat rate")
        rows.append({"ltyp": "F", "fee": "LAB", "lab": lb["lab"], "qty": round(lb["hours"], units.QDEC),
                     "txt": f"Labour — {lb['name']}", "base": rate if rate is not None else lb["rate"]})
    if mode == "SUM":
        missing = [r["sku"] for r in rows if r["ltyp"] == "P" and r["base"] is None]
        if missing:
            raise HTTPException(400, f"No price proposed for {', '.join(missing)} — set their price, "
                                     "or price the kit at a flat rate")
        prices = [r["base"] for r in rows]
    else:
        prices = spread(round(flat * qty, 2), rows)
    for r, p in zip(rows, prices):
        insert_line(ltyp=r["ltyp"], sku=r.get("sku"), loc=loc_id, qty=r["qty"], price=p, fee=r.get("fee"),
                    txt=r.get("txt"), lab=r.get("lab"), kit=kid, dneed=dneed if r["ltyp"] == "P" else None,
                    nodisc=mode == "FLAT")
    return kid


def respread(conn, kit_id):
    """After a kit line's lines changed (a quantity, a line added or removed):
    spread its flat rate again over the charged lines. No-op for SUM kits."""
    k = conn.execute("SELECT * FROM orl WHERE id = ? AND ltyp = 'K'", (kit_id,)).fetchone()
    if not k or k["kflat"] is None:
        return
    lines = [dict(r) for r in conn.execute(
        "SELECT l.*, (SELECT h.cur FROM orh h WHERE h.id = l.orh) AS cur, (SELECT h.trd FROM orh h WHERE h.id = l.orh) AS ctm "
        "FROM orl l WHERE l.kit = ? AND l.kx IS NULL AND l.ltyp IN ('P','F') ORDER BY l.line", (kit_id,))]
    if not lines:
        return
    for l in lines:
        if l["ltyp"] == "P":
            l["base"] = _base_price(conn, l["sku"], l["loc"], l["cur"], l["ctm"])
        else:
            r = conn.execute("SELECT rate, srate FROM lab WHERE id = ?", (l["lab"],)).fetchone() if l["lab"] else None
            l["base"] = (r["srate"] if r["srate"] is not None else r["rate"]) if r else l["price"]
    for l, p in zip(lines, spread(round(k["kflat"] * k["qty"], 2), lines)):
        conn.execute("UPDATE orl SET price = ?, disc = NULL WHERE id = ?", (p, l["id"]))


def rescale(conn, kit_id, new_qty):
    """The kit quantity changed: every line follows (labour setup hours included
    proportionally — simple and predictable), then the flat rate is spread again."""
    k = conn.execute("SELECT * FROM orl WHERE id = ? AND ltyp = 'K'", (kit_id,)).fetchone()
    if not k or not k["qty"]:
        return
    f = new_qty / k["qty"]
    for l in conn.execute("SELECT id, ltyp, sku, qty FROM orl WHERE kit = ? AND kx IS NULL", (kit_id,)).fetchall():
        q = round(l["qty"] * f, units.QDEC)
        if l["ltyp"] == "P":
            q = units.round_up(conn, l["sku"], q)
        conn.execute("UPDATE orl SET qty = ? WHERE id = ?", (max(q, 0.001), l["id"]))
    conn.execute("UPDATE orl SET qty = ? WHERE id = ?", (new_qty, kit_id))
    respread(conn, kit_id)


def kit_totals(lines):
    """For a document's lines (dicts with amount / cost): totals per kit line id."""
    out = {}
    for l in lines:
        if l.get("kit"):
            t = out.setdefault(l["kit"], {"amount": 0.0, "cost": 0.0, "ncomp": 0, "vrats": set()})
            t["amount"] += l.get("amount") or 0
            t["cost"] += (l.get("cost") or 0) * (l.get("qty") or 0) if l.get("cost") is not None else 0
            t["ncomp"] += 1
            if l.get("vrat") is not None:
                t["vrats"].add(float(l["vrat"]))
    for t in out.values():
        t["amount"] = round(t["amount"], 2)
        t["cost"] = round(t["cost"], 2)
        t["margin"] = round(t["amount"] - t["cost"], 2)
    return out


def print_plan(lines, info):
    """What a quotation / order / invoice prints, kit by kit, following the
    kit's printing (K / KC / C). lines: the document lines in order (dicts with
    kit, kx, amount, vrat, qty); info: kit line id -> {mode, sku, name, uni,
    qty, line, full} (full = the amount of the whole kit on its order, to show
    the share of a kit on a partial invoice). A line charged on top of a kit
    (kx C) always prints as itself. Returns rows:
      ("line", l)                            an ordinary line
      ("kit", kinfo, qty, amount, vat_text)  the kit and its price
      ("comp", l)                            a component listed without price"""
    groups = {}
    for l in lines:
        if l.get("kit") and l.get("kx") != "C" and l["kit"] in info:
            groups.setdefault(l["kit"], []).append(l)
    done, out = set(), []

    def block(kid):
        done.add(kid)
        k, members = info[kid], groups.get(kid, [])
        mode = (k.get("mode") or "K").upper()
        if mode == "C":
            out.extend(("line", m) for m in members)
            return
        amount = round(sum(m.get("amount") or 0 for m in members), 2)
        qty = k["qty"]
        if k.get("full") and abs(amount - k["full"]) > 0.005 and k["full"]:
            qty = round(k["qty"] * amount / k["full"], 2)
        rates = {float(m["vrat"]) for m in members if m.get("vrat") is not None and (m.get("amount") or 0)}
        vat = f"{rates.pop():g}%" if len(rates) == 1 else ("mixed" if rates else "")
        if members and members[0].get("inh"):          # an invoice: its own line numbers
            k = dict(k, line=members[0]["line"])
        out.append(("kit", k, qty, amount, vat))
        if mode == "KC":
            out.extend(("comp", m) for m in members)

    for l in lines:
        if l.get("ltyp") == "K":
            if l["id"] in info and l["id"] not in done:
                block(l["id"])
            continue
        kid = l.get("kit")
        if kid and l.get("kx") != "C" and kid in info:
            if kid not in done:
                block(kid)
            continue
        out.append(("line", l))
    return out


def info_for_order(conn, order_id):
    """Kit lines of an order -> what print_plan needs."""
    out = {}
    for k in conn.execute("SELECT k.id, k.line, k.sku, k.qty, k.kprt, p.name, p.uni FROM orl k "
                          "LEFT JOIN par p ON p.sku = k.sku WHERE k.orh = ? AND k.ltyp = 'K'", (order_id,)):
        full = conn.execute(
            "SELECT COALESCE(SUM(ROUND(qty * COALESCE(price, 0) * (1 - COALESCE(disc, 0) / 100.0), 2)), 0) "
            "FROM orl WHERE kit = ? AND (kx IS NULL OR kx = 'I')", (k["id"],)).fetchone()[0]
        out[k["id"]] = {"mode": k["kprt"] or "K", "sku": k["sku"], "name": k["name"], "uni": k["uni"],
                        "qty": k["qty"], "line": k["line"], "full": round(full, 2)}
    return out
