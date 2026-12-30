"""Freyja — lost sales.

What a customer asked for and did not buy. Three ways in:

  M  typed      the counter / the phone: "Lost sale" on the Parts screen, or
                Sales > Lost sales — also for a part we do not carry (typed as
                asked, no part number needed)
  Q  quotation  rejected or expired with a reason: one lost sale per part line
  S  order      a line closed short with a reason: what was still owed

The reason (cod dom 'lsl.rsn') says whether it was real demand: Number 1 =
yes (no stock, too long, not stocked, alternative refused), 0 = no (price,
quotation never answered). For an own company that ticks "Lost sales count as
demand" (trd.flsd), the real-demand ones are added to the usage of its
warehouses (DDMRP ADU, ddmrp.Context).

The summary answers the stocking question: parts (or numbers asked for) lost
N times or more over the period and not stocked there — "stock it?".
"""
from datetime import date, timedelta
from typing import Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

import audit
import auth
import units
from core import get_conn, resolve_sku, wildcard_to_sql, Day, begin_write

router = APIRouter()

SRC = {"M": "Typed", "Q": "Quotation lost", "S": "Order line closed short"}


def _reason(conn, rsn):
    code = (rsn or "").strip().upper()
    r = conn.execute("SELECT code, name, num, fact FROM cod WHERE dom = 'lsl.rsn' AND code = ?", (code,)).fetchone()
    if not r:
        raise HTTPException(400, f"Lost sale reason {rsn or '(empty)'} unknown — Parameters > Codes, Lost sale reasons")
    return r


def _own_loc(conn, loc_id):
    l = conn.execute("SELECT l.id, l.full, l.cur, l.trd, l.type, t.role FROM loc l JOIN trd t ON t.id = l.trd "
                     "WHERE l.id = ?", (loc_id,)).fetchone()
    if not l or "O" not in (l["role"] or "") or l["type"] not in ("WH", "PL"):
        raise HTTPException(400, "Pick one of our warehouses")
    return l


def record(conn, *, loc_id, qty, rsn, sku=None, ask=None, trd=None, note=None, src="M", orl=None,
           price=None, cur=None, dlost=None, user_id=None):
    """One lost sale, checked. Returns its id."""
    loc = _own_loc(conn, loc_id)
    _reason(conn, rsn)
    if qty is None or qty <= 0:
        raise HTTPException(400, "Quantity must be above zero")
    real = resolve_sku(conn, sku) if sku else None
    ask = (ask or "").strip() or None
    if sku and not real:
        ask = ask or sku.strip()            # not one of our parts: kept as it was asked for
    if not real and not ask:
        raise HTTPException(400, "Type the part number (or what the customer asked for)")
    if real:
        qty = units.check_qty(conn, real, qty)
    try:
        d = date.fromisoformat((dlost or date.today().isoformat())[:10]).isoformat()
    except ValueError:
        raise HTTPException(400, "Date: YYYY-MM-DD")
    return conn.execute(
        "INSERT INTO lsl (dlost, loc, own, sku, ask, qty, trd, rsn, note, src, orl, price, cur, cre, dcre) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (d, loc["id"], loc["trd"], real, ask, round(qty, units.QDEC), trd, rsn.strip().upper(),
         (note or "").strip() or None, src, orl, price, cur or loc["cur"], user_id, audit.now())).lastrowid


def _net(l):
    return round((l["price"] or 0) * (1 - (l["disc"] or 0) / 100), 4) if l["price"] is not None else None


def from_quote(conn, h, rsn, note, user_id):
    """A quotation lost: one lost sale per part line (kit components count, the
    kit heading line does not)."""
    _reason(conn, rsn)
    n = 0
    for l in conn.execute("SELECT * FROM orl WHERE orh = ? AND ltyp = 'P' AND sku IS NOT NULL ORDER BY line", (h["id"],)):
        if conn.execute("SELECT 1 FROM lsl WHERE orl = ?", (l["id"],)).fetchone():
            continue                          # reopened and lost again: once is enough
        record(conn, loc_id=l["loc"], qty=l["qty"], rsn=rsn, sku=l["sku"], trd=h["trd"], note=note, src="Q",
               orl=l["id"], price=_net(l), cur=h["cur"], user_id=user_id)
        n += 1
    return n


def from_short(conn, h, line, qty_open, rsn, note, user_id):
    """An order line closed short: what was still owed is lost."""
    if qty_open <= 1e-9 or line["ltyp"] != "P" or not line["sku"]:
        return None
    return record(conn, loc_id=line["loc"], qty=qty_open, rsn=rsn, sku=line["sku"], trd=h["trd"], note=note,
                  src="S", orl=line["id"], price=_net(line), cur=h["cur"], user_id=user_id)


def demand_usage(conn, since: str):
    """{(sku, loc): qty} lost since that day that counts as demand: reason
    Number 1, own company ticking 'Lost sales count as demand'."""
    out = {}
    for r in conn.execute(
            "SELECT s.sku, s.loc, SUM(s.qty) AS q FROM lsl s JOIN trd t ON t.id = s.own "
            "JOIN cod c ON c.dom = 'lsl.rsn' AND c.code = s.rsn "
            "WHERE s.sku IS NOT NULL AND s.dlost >= ? AND COALESCE(t.flsd, 0) = 1 AND COALESCE(c.num, 0) = 1 "
            "GROUP BY s.sku, s.loc", (since,)):
        out[(r["sku"], r["loc"])] = r["q"]
    return out


# ═════════════════════════════ Routes ═════════════════════════════

_SELECT = """SELECT s.id, s.dlost, s.loc, l.full AS loc_full, s.sku, p.name AS part_name, s.ask, s.qty, p.uni,
                    t.code AS customer, t.name AS customer_name, s.rsn, c.name AS rsn_name, COALESCE(c.num, 0) AS fdem,
                    s.note, s.src, s.orl, (SELECT h.num FROM orl x JOIN orh h ON h.id = x.orh WHERE x.id = s.orl) AS doc_num,
                    s.price, s.cur, ROUND(s.qty * COALESCE(s.price, 0), 2) AS value,
                    u.code AS cre_code, s.dcre
             FROM lsl s JOIN loc l ON l.id = s.loc LEFT JOIN par p ON p.sku = s.sku LEFT JOIN trd t ON t.id = s.trd
             LEFT JOIN cod c ON c.dom = 'lsl.rsn' AND c.code = s.rsn LEFT JOIN usr u ON u.id = s.cre"""


def _row(r):
    d = dict(r)
    d["src_name"] = SRC.get(d["src"], d["src"])
    d["what"] = d["sku"] or d["ask"]
    return d


@router.get("/api/lost-sales")
def list_lost(request: Request, dfrom: Optional[str] = None, dto: Optional[str] = None, loc_id: Optional[int] = None,
              sku: Optional[str] = None, customer: Optional[str] = None, rsn: Optional[str] = None,
              src: Optional[str] = None, limit: int = 1000):
    conn = get_conn()
    try:
        where, params = ["1 = 1"], []
        if dfrom:
            where.append("s.dlost >= ?"); params.append(dfrom[:10])
        if dto:
            where.append("s.dlost <= ?"); params.append(dto[:10])
        if loc_id:
            where.append("s.loc = ?"); params.append(loc_id)
        locs = auth.allowed_locs(auth.user_of(request))
        if locs is not None:
            where.append(f"s.loc IN ({','.join('?' * len(locs)) or 'NULL'})"); params += list(locs)
        if sku:
            pat = wildcard_to_sql(sku.strip())
            where.append("(UPPER(COALESCE(s.sku, s.ask)) LIKE UPPER(?))"); params.append(pat)
        if customer:
            where.append("t.code = ? COLLATE NOCASE"); params.append(customer.strip())
        if rsn:
            where.append("s.rsn = ?"); params.append(rsn.strip().upper())
        if src:
            where.append("s.src = ?"); params.append(src.strip().upper())
        rows = [_row(r) for r in conn.execute(
            f"{_SELECT} WHERE {' AND '.join(where)} ORDER BY s.dlost DESC, s.id DESC LIMIT ?",
            params + [max(1, min(limit, 5000))])]
        return {"lines": rows, "count": len(rows), "qty": round(sum(r["qty"] for r in rows), 3),
                "value": round(sum(r["value"] for r in rows), 2)}
    finally:
        conn.close()


class LostIn(BaseModel):
    sku: Optional[str] = None          # our part number — or what was asked for, when it is not one of ours
    ask: Optional[str] = None          # what the customer asked for (free text)
    qty: float
    loc_id: int
    customer: Optional[str] = None
    rsn: str
    note: Optional[str] = None
    dlost: Optional[Day] = None
    price: Optional[float] = None


@router.post("/api/lost-sales", status_code=201)
def add_lost(body: LostIn, request: Request):
    conn = begin_write(get_conn())
    try:
        auth.check_loc(request, body.loc_id)
        trd = None
        if (body.customer or "").strip():
            t = conn.execute("SELECT id, role FROM trd WHERE code = ? COLLATE NOCASE", (body.customer.strip(),)).fetchone()
            if not t or not any(x in (t["role"] or "") for x in "CP"):
                raise HTTPException(400, f"Customer {body.customer} not found")
            trd = t["id"]
        price = body.price
        real = resolve_sku(conn, body.sku) if body.sku else None
        if price is None and real:
            import pricing
            loc = _own_loc(conn, body.loc_id)
            try:
                price = pricing.price_for(conn, real, loc["id"], loc["cur"], trd)["price"]
            except HTTPException:
                price = None
        # a lost sale carries who typed it and when (cre / dcre), like a document
        lid = record(conn, loc_id=body.loc_id, qty=body.qty, rsn=body.rsn, sku=body.sku, ask=body.ask, trd=trd,
                     note=body.note, price=price, dlost=body.dlost, user_id=auth.me_id(request))
        conn.commit()
        return _row(conn.execute(f"{_SELECT} WHERE s.id = ?", (lid,)).fetchone())
    finally:
        conn.close()


@router.delete("/api/lost-sales/{lid}")
def delete_lost(lid: int):
    """Typed by mistake."""
    conn = begin_write(get_conn())
    try:
        if not conn.execute("SELECT 1 FROM lsl WHERE id = ?", (lid,)).fetchone():
            raise HTTPException(404, "Lost sale not found")
        with audit.track(conn, "lsl", "id = ?", (lid,)):
            conn.execute("DELETE FROM lsl WHERE id = ?", (lid,))
            conn.commit()
        return {"deleted": lid}
    finally:
        conn.close()


def _stocked(conn, sku, loc):
    if not sku:
        return False, None
    r = conn.execute("SELECT res FROM res WHERE sku = ? AND loc = ?", (sku, loc)).fetchone()
    if r and r["res"]:
        return True, r["res"]
    s = conn.execute("SELECT COALESCE(SUM(qty), 0) FROM stk WHERE sku = ? AND loc = ? AND sts = 'OK'", (sku, loc)).fetchone()[0]
    return s > 1e-9, (r["res"] if r else None)


@router.get("/api/lost-sales/summary")
def summary(request: Request, days: int = 365, loc_id: Optional[int] = None, min_times: int = 3,
            sku: Optional[str] = None):
    """Per part (or number asked for) and warehouse: how often it was lost,
    how much, for how many customers — and whether it is stocked there."""
    conn = get_conn()
    try:
        since = (date.today() - timedelta(days=max(1, days))).isoformat()
        where, params = ["s.dlost >= ?"], [since]
        if loc_id:
            where.append("s.loc = ?"); params.append(loc_id)
        locs = auth.allowed_locs(auth.user_of(request))
        if locs is not None:
            where.append(f"s.loc IN ({','.join('?' * len(locs)) or 'NULL'})"); params += list(locs)
        if sku:
            where.append("UPPER(COALESCE(s.sku, s.ask)) LIKE UPPER(?)"); params.append(wildcard_to_sql(sku.strip()))
        rows = conn.execute(
            f"""SELECT COALESCE(s.sku, UPPER(TRIM(s.ask))) AS what, s.sku, s.loc, l.full AS loc_full,
                       MAX(p.name) AS part_name, COUNT(*) AS times, SUM(s.qty) AS qty,
                       SUM(CASE WHEN COALESCE(c.num, 0) = 1 THEN s.qty ELSE 0 END) AS qdem,
                       COUNT(DISTINCT s.trd) AS customers, MAX(s.dlost) AS dlast,
                       ROUND(SUM(s.qty * COALESCE(s.price, 0)), 2) AS value,
                       GROUP_CONCAT(DISTINCT s.rsn) AS reasons
                FROM lsl s JOIN loc l ON l.id = s.loc LEFT JOIN par p ON p.sku = s.sku
                LEFT JOIN cod c ON c.dom = 'lsl.rsn' AND c.code = s.rsn
                WHERE {' AND '.join(where)}
                GROUP BY COALESCE(s.sku, UPPER(TRIM(s.ask))), s.loc
                ORDER BY times DESC, qty DESC""", params).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["stocked"], d["rule"] = _stocked(conn, r["sku"], r["loc"])
            d["known"] = bool(r["sku"])
            d["suggest"] = d["times"] >= max(1, min_times) and not d["stocked"]
            d["qty"] = round(d["qty"], 3)
            d["qdem"] = round(d["qdem"], 3)
            out.append(d)
        return {"since": since, "min_times": min_times, "lines": out,
                "to_stock": sum(1 for d in out if d["suggest"])}
    finally:
        conn.close()


@router.get("/api/parts/{sku}/lost-sales")
def part_lost(sku: str, request: Request, days: int = 365):
    conn = get_conn()
    try:
        real = resolve_sku(conn, sku)
        if not real:
            raise HTTPException(404, f"Part {sku} not found")
        since = (date.today() - timedelta(days=max(1, days))).isoformat()
        rows = [_row(r) for r in conn.execute(
            f"{_SELECT} WHERE s.sku = ? AND s.dlost >= ? ORDER BY s.dlost DESC, s.id DESC", (real, since))]
        per = {}
        for r in rows:
            p = per.setdefault(r["loc"], {"loc_id": r["loc"], "loc_full": r["loc_full"], "times": 0, "qty": 0.0,
                                          "qdem": 0.0})
            p["times"] += 1
            p["qty"] = round(p["qty"] + r["qty"], 3)
            if r["fdem"]:
                p["qdem"] = round(p["qdem"] + r["qty"], 3)
        for p in per.values():
            p["stocked"], p["rule"] = _stocked(conn, real, p["loc_id"])
        return {"sku": real, "since": since, "lines": rows, "per_loc": sorted(per.values(), key=lambda x: x["loc_full"])}
    finally:
        conn.close()
