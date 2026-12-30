"""Freyja — the workshop and the warranty claims (1.1).

A job (wsj, WJ26-0001) is one bike on the stand: any brand. One sold by Freyja is known by its serial
number, with its parts and its warranty (bikes.py); any other is a few words and its frame number.

  BOOKED -> IN (on the stand) <-> WAIT (waiting for parts) -> DONE -> OUT (collected) · CANCELLED

Its lines (wsl) are parts and labour, and each says who pays:
  C customer    they go on ONE sales order made when the job is done: delivered there, invoiced as usual
  W warranty    the part leaves the stock by an adjustment (AO), nothing on the customer's order;
                a claim on the supplier (wcl) is opened for each part
  G goodwill    the same, without a claim
Nothing touches the stock or the money before "done". The planning is a day and a mechanic.

A claim (WC26-0001): OPEN -> SENT -> ACCEPTED / REFUSED. It opens when the job is done, or before ("claim now") when the
supplier has to agree first or sends the part: the job then waits, and done opens no second one. Accepted: a credit, a
replacement part (it comes into stock at its average cost) and money for the labour, in any mix. The money becomes a
supplier credit note (inh CN, lines without a movement)."""
from datetime import date, timedelta
from typing import List, Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

import audit
import auth
import bikes
import credit
import currency
import manufacturing as mfg
import numbering
import pricing
import sales
import stock_moves
import tracking
import units
from core import Day, begin_write, get_conn, resolve_sku

router = APIRouter()

LIVE = ("BOOKED", "IN", "WAIT")
PAYERS = {"C": "customer", "W": "warranty", "G": "goodwill"}


def _today():
    return date.today().isoformat()


def _job(conn, job_id, live=False):
    j = conn.execute("SELECT * FROM wsj WHERE id = ?", (job_id,)).fetchone()
    if not j:
        raise HTTPException(404, "Workshop job not found")
    if live and j["stat"] not in LIVE:
        raise HTTPException(400, f"{j['num']} is {j['stat'].lower()}: it can no longer change")
    return j


def _cost(conn, l, own, loc):
    """What one unit of a line costs us (an hour for labour)."""
    if l["kind"] == "L":
        return l["rate"] or 0
    if l["val"] is not None:
        return l["val"]
    _q, avg = stock_moves.avg_cost(conn, l["sku"], own, loc)
    if avg:
        return avg
    b = pricing.bases(conn, l["sku"], None, currency.base_code(conn))
    return next((b[k] for k in ("LC", "PP", "MC") if b[k] is not None), 0) or 0


def full(conn, job_id):
    j = conn.execute(
        "SELECT j.*, t.code AS trd_code, t.name AS trd_name, t.phon, t.mail, l.full AS loc_full, l.name AS loc_name, l.trd AS own, l.cur, p.name AS part_name, "
        "p.des AS conf, u.code AS mech_code, u.name AS mech_name, s.num AS so_num, s.stat AS so_stat, c.code AS cre_code FROM wsj j "
        "JOIN trd t ON t.id = j.trd JOIN loc l ON l.id = j.loc LEFT JOIN par p ON p.sku = j.sku LEFT JOIN usr u ON u.id = j.mech "
        "LEFT JOIN orh s ON s.id = j.so LEFT JOIN usr c ON c.id = j.cre WHERE j.id = ?", (job_id,)).fetchone()
    if not j:
        raise HTTPException(404, "Workshop job not found")
    d = dict(j)
    sale = bikes.sold(conn, j["sku"], j["snum"]) if j["sku"] else None
    on = j["ddone"] or _today()
    d["sold"] = sale
    d["warranty"] = bikes.warranty(conn, j["sku"], j["snum"], on=on, sale=sale)
    items = bikes.parts_on(conn, j["sku"], j["snum"])[0] if j["sku"] else []
    nm = lambda s: conn.execute("SELECT name FROM par WHERE sku = ?", (s,)).fetchone()["name"]
    d["bike_parts"] = [x | {"name": nm(x["sku"]), "warranty": bikes.warranty(conn, j["sku"], j["snum"], x["sku"], x["since"], on, sale)} for x in items]
    if j["sku"]:
        import partopts
        d["pic"] = partopts.picture_of(conn, j["sku"])
    out, tot = [], {k: 0.0 for k in ("customer", "warranty", "goodwill", "cost", "minutes")}
    for r in conn.execute("SELECT w.*, p.name AS part_name, p.uni, p.trk, b.code AS lab_code, b.name AS lab_name, b.rate, o.name AS old_name FROM wsl w "
                          "LEFT JOIN par p ON p.sku = w.sku LEFT JOIN par o ON o.sku = w.osku LEFT JOIN lab b ON b.id = w.lab "
                          "WHERE w.wsj = ? ORDER BY w.line", (job_id,)).fetchall():
        l = dict(r)
        n = l["qty"] / 60 if l["kind"] == "L" else l["qty"]           # labour: minutes, priced by the hour
        l["cost"] = round(_cost(conn, l, j["own"], j["loc"]) * n, 2)
        l["amount"] = round((l["price"] or 0) * n, 2) if l["payer"] == "C" else 0.0
        if l["kind"] == "P":
            l["free"] = None if stock_moves.is_service(conn, l["sku"]) or j["stat"] not in LIVE else _usable(conn, l["sku"], j["own"], j["loc"])
        if l["osku"] or l["kind"] == "P":
            x = next((x for x in items if x["sku"] == (l["osku"] or l["sku"]) and (not l["onum"] or x["num"] == l["onum"])), None)
            l["warranty"] = bikes.warranty(conn, j["sku"], j["snum"], x["sku"], x["since"], on, sale) if x and j["stat"] in LIVE else None
        tot["cost"] += l["cost"]
        tot["minutes"] += l["qty"] if l["kind"] == "L" else 0
        if l["payer"] == "C":
            tot["customer"] += l["amount"]
        else:
            tot["warranty" if l["payer"] == "W" else "goodwill"] += l["cost"]
        out.append(l)
    d["lines"] = out
    by = {r["wsl"]: dict(r) for r in conn.execute("SELECT wsl, id, num, stat FROM wcl WHERE wsj = ? ORDER BY id", (job_id,))}
    for l in out:
        l["claim"] = by.get(l["id"])
    d["claims"] = [_claim(conn, r["id"]) for r in conn.execute("SELECT id FROM wcl WHERE wsj = ? ORDER BY id", (job_id,))]
    tot["recovered"] = sum((c["rpart"] or 0) + (c["rlab"] or 0) + (c["rval"] or 0) for c in d["claims"] if c["stat"] == "ACCEPTED")
    tot["result"] = tot["customer"] - tot["cost"] + tot["recovered"]
    d["totals"] = {k: round(v, 2) for k, v in tot.items()}
    return d


def _usable(conn, sku, own, loc):
    return round(conn.execute("SELECT COALESCE(SUM(qty), 0) FROM stk WHERE sku = ? AND own = ? AND loc = ? AND sts = 'OK'", (sku, own, loc)).fetchone()[0], units.QDEC)


# ═════════════════════════════ Jobs ═════════════════════════════

@router.get("/api/workshop")
def list_jobs(request: Request, stat: str = "OPEN", q: Optional[str] = None, limit: int = 200):
    conn = get_conn()
    try:
        sql, args = ("SELECT j.id, j.num, j.stat, j.sku, j.snum, COALESCE(p.name, j.bike) AS bike, j.fault, j.dplan, j.din, j.ddone, j.loc, t.name AS trd_name, "
                     "u.name AS mech_name, (SELECT COALESCE(SUM(qty), 0) FROM wsl WHERE wsj = j.id AND kind = 'L') AS mins FROM wsj j JOIN trd t ON t.id = j.trd "
                     "LEFT JOIN par p ON p.sku = j.sku LEFT JOIN usr u ON u.id = j.mech WHERE 1 = 1"), []
        if stat == "OPEN":
            sql += " AND j.stat IN ('BOOKED','IN','WAIT','DONE')"
        elif stat != "ALL":
            sql += " AND j.stat = ?"; args.append(stat)
        if q and q.strip():
            sql += " AND (j.num LIKE ? OR j.snum LIKE ? OR t.name LIKE ? OR j.bike LIKE ? OR p.name LIKE ?)"
            args += [f"%{q.strip()}%"] * 5
        mine = auth.allowed_locs(auth.user_of(request))
        if mine is not None:
            sql += f" AND j.loc IN ({','.join(str(int(x)) for x in mine) or 'NULL'})"
        rows = conn.execute(sql + " ORDER BY j.stat IN ('DONE','OUT','CANCELLED'), j.dplan IS NULL, j.dplan, j.id DESC LIMIT ?", (*args, limit))
        return [dict(r) | {"late": bool(r["stat"] in LIVE and r["dplan"] and r["dplan"] < _today())} for r in rows]
    finally:
        conn.close()


@router.get("/api/workshop/setup")
def setup():
    """What the screen's lists hold: the mechanics (any active user), the labour types, our workshops."""
    conn = get_conn()
    try:
        return {"mechanics": [dict(r) for r in conn.execute("SELECT code, name FROM usr WHERE fprf = 0 AND fact = 1 ORDER BY name")],
                "labour": [dict(r) for r in conn.execute("SELECT code, name, rate, srate FROM lab WHERE fact = 1 ORDER BY id")],
                "locations": [dict(r) for r in conn.execute("SELECT l.id, l.full, l.name FROM loc l JOIN trd t ON t.id = l.trd WHERE instr(t.role, 'O') > 0 "
                                                            "AND l.type IN ('WH','PL') ORDER BY l.full")], "cur": currency.base_code(conn)}
    finally:
        conn.close()


@router.get("/api/workshop/plan")
def plan(request: Request, start: Optional[str] = None, days: int = 7):
    """Per day and mechanic: the minutes booked, and the minutes they have (first labour type's hours a day, closed days out)."""
    conn = get_conn()
    try:
        d0 = date.fromisoformat(start) if start else date.today()
        ds = [(d0 + timedelta(days=i)).isoformat() for i in range(max(1, min(days, 31)))]
        lab = conn.execute("SELECT * FROM lab WHERE fact = 1 ORDER BY id LIMIT 1").fetchone()
        exc = mfg._exceptions(conn)
        has = {d: round(60 * (mfg.day_hours(dict(lab) | {"npeop": 1}, "lab", date.fromisoformat(d), exc) if lab else (8 if date.fromisoformat(d).weekday() < 5 else 0))) for d in ds}
        mine = auth.allowed_locs(auth.user_of(request))
        rows = [dict(r) for r in conn.execute(
            "SELECT j.id, j.num, j.stat, j.dplan, j.loc, COALESCE(p.name, j.bike) AS bike, t.name AS trd_name, COALESCE(u.name, '') AS mech, "
            "(SELECT COALESCE(SUM(qty), 0) FROM wsl WHERE wsj = j.id AND kind = 'L') AS mins FROM wsj j JOIN trd t ON t.id = j.trd "
            "LEFT JOIN par p ON p.sku = j.sku LEFT JOIN usr u ON u.id = j.mech WHERE j.stat IN ('BOOKED','IN','WAIT') AND j.dplan BETWEEN ? AND ? "
            "ORDER BY j.dplan, j.id", (ds[0], ds[-1])) if mine is None or r["loc"] in mine]
        who = sorted({r["mech"] for r in rows}, key=lambda m: (m == "", m))
        return {"days": [{"day": d, "minutes": has[d]} for d in ds],
                "mechanics": [{"name": m, "days": [{"day": d, "jobs": [r for r in rows if r["mech"] == m and r["dplan"] == d],
                                                    "booked": sum(r["mins"] for r in rows if r["mech"] == m and r["dplan"] == d)} for d in ds]} for m in who]}
    finally:
        conn.close()


@router.get("/api/workshop/{job_id}")
def get_job(job_id: int):
    conn = get_conn()
    try:
        return full(conn, job_id)
    finally:
        conn.close()


class JobIn(BaseModel):
    customer: Optional[str] = None
    loc_id: Optional[int] = None
    sku: Optional[str] = None          # one of ours: its reference and serial number …
    snum: Optional[str] = None         # … or only the frame number of another brand
    bike: Optional[str] = None         # another brand: what it is, in words
    fault: Optional[str] = None
    work: Optional[str] = None         # what was found and done
    dplan: Optional[Day] = None
    mech: Optional[str] = None         # the mechanic's user code ('' = nobody)


def _fields(conn, body):
    out = {}
    if body.mech is not None:
        u = conn.execute("SELECT id FROM usr WHERE code = ? COLLATE NOCASE AND fprf = 0 AND fact = 1", (body.mech.strip(),)).fetchone() if body.mech.strip() else None
        if body.mech.strip() and not u:
            raise HTTPException(400, f"User {body.mech} not found")
        out["mech"] = u["id"] if u else None
    for f, n in (("fault", 1000), ("work", 2000), ("bike", 120)):
        if getattr(body, f) is not None:
            out[f] = getattr(body, f).strip()[:n] or None
    if body.dplan is not None:
        out["dplan"] = body.dplan or None
    return out


@router.post("/api/workshop", status_code=201)
def create_job(body: JobIn, request: Request):
    conn = begin_write(get_conn())
    try:
        sku, snum = (resolve_sku(conn, body.sku) if body.sku else None), (body.snum or "").strip() or None
        if body.sku and not (sku and snum and conn.execute("SELECT 1 FROM mvn n JOIN mvl l ON l.id = n.mvl WHERE l.sku = ? AND n.num = ?", (sku, snum)).fetchone()):
            raise HTTPException(400, f"No {body.sku} with the serial number {snum or '(empty)'}")
        if not sku and not (body.bike or "").strip():
            raise HTTPException(400, "Pick one of your bikes, or say what it is (brand and model)")
        own = bikes.sold(conn, sku, snum) if sku else None
        code = (body.customer or "").strip() or (own["code"] if own else "")
        if not code:
            raise HTTPException(400, "Pick the customer")
        c = sales._trd(conn, code, "C")
        loc = conn.execute("SELECT l.id, l.full FROM loc l JOIN trd t ON t.id = l.trd AND instr(t.role, 'O') > 0 WHERE l.id = ? AND l.type IN ('WH','PL')", (body.loc_id,)).fetchone()
        if not loc:
            raise HTTPException(400, "Pick one of your own workshops or warehouses")
        auth.check_loc(request, loc["id"], loc["full"])
        if snum:
            dup = conn.execute("SELECT num FROM wsj WHERE snum = ? AND sku IS ? AND stat IN ('BOOKED','IN','WAIT')", (snum, sku)).fetchone()
            if dup:
                raise HTTPException(400, f"This bike is already on {dup['num']}")
        f = _fields(conn, body)
        f = f | {"num": numbering.next_number(conn, "WJ"), "stat": "BOOKED", "trd": c["id"], "loc": loc["id"], "sku": sku, "snum": snum,
                 "cre": auth.me_id(request), "dcre": audit.now()}
        if sku:
            f.pop("bike", None)
        jid = conn.execute(f"INSERT INTO wsj ({', '.join(f)}) VALUES ({', '.join('?' * len(f))})", tuple(f.values())).lastrowid
        conn.commit()
        return full(conn, jid)
    finally:
        conn.close()


@router.patch("/api/workshop/{job_id}")
def update_job(job_id: int, body: JobIn, request: Request):
    conn = begin_write(get_conn())
    try:
        j = _job(conn, job_id)
        auth.check_loc(request, j["loc"])
        if j["stat"] not in LIVE and (j["stat"] == "CANCELLED" or body.model_fields_set - {"work"}):
            raise HTTPException(400, f"{j['num']} is {j['stat'].lower()}: only what was done can still be written")
        f = _fields(conn, body)
        if f:
            with audit.track(conn, "wsj", "id = ?", (job_id,)):
                conn.execute(f"UPDATE wsj SET {', '.join(k + ' = ?' for k in f)} WHERE id = ?", (*f.values(), job_id))
                conn.commit()
        return full(conn, job_id)
    finally:
        conn.close()


# ═════════════════════════════ Lines ═════════════════════════════

class JobLineIn(BaseModel):
    kind: str = "P"                    # P part · L labour
    sku: Optional[str] = None
    qty: Optional[float] = None        # pieces, or minutes of labour
    price: Optional[float] = None      # per piece, or per hour; empty = proposed
    payer: Optional[str] = None        # C customer · W warranty · G goodwill; empty = by the warranty
    osku: Optional[str] = None         # the part it replaces on the bike
    onum: Optional[str] = None         # … its serial number
    nnum: Optional[str] = None         # the serial number of the new one
    lab: Optional[str] = None
    txt: Optional[str] = None


def _payer(v):
    v = (v or "").strip().upper()
    if v not in PAYERS:
        raise HTTPException(400, "Who pays is C (customer), W (warranty) or G (goodwill)")
    return v


@router.post("/api/workshop/{job_id}/lines", status_code=201)
def add_line(job_id: int, body: JobLineIn, request: Request):
    conn = begin_write(get_conn())
    try:
        j = _job(conn, job_id, live=True)
        auth.check_loc(request, j["loc"])
        loc = conn.execute("SELECT cur FROM loc WHERE id = ?", (j["loc"],)).fetchone()
        kind = body.kind.upper()
        if not body.qty or body.qty <= 0:
            raise HTTPException(400, "Type the minutes" if kind == "L" else "Type a quantity")
        sku = osku = lab = None
        onum, price = (body.onum or "").strip() or None, body.price
        if price is not None and price < 0:
            raise HTTPException(400, "A price cannot be negative")
        payer = _payer(body.payer) if body.payer else None
        if kind == "L":
            lab = conn.execute("SELECT id, rate, srate FROM lab WHERE code = ? COLLATE NOCASE", (body.lab.strip(),)).fetchone() if body.lab else \
                conn.execute("SELECT id, rate, srate FROM lab WHERE fact = 1 ORDER BY id LIMIT 1").fetchone()
            if not lab:
                raise HTTPException(400, "Make a labour type first (Manufacturing > Cost centres & labour)")
            price = price if price is not None else (lab["srate"] if lab["srate"] is not None else lab["rate"])
        elif kind == "P":
            sku = resolve_sku(conn, body.sku or "")
            p = conn.execute("SELECT sku, ptyp, kmake FROM par WHERE sku = ?", (sku,)).fetchone() if sku else None
            if not p:
                raise HTTPException(404, f"Part {body.sku or '(empty)'} not found")
            import kits
            import partopts
            if kits.is_sales_kit(conn.execute("SELECT * FROM par WHERE sku = ?", (sku,)).fetchone()) or partopts.needs_choices(conn, sku):
                raise HTTPException(400, f"{sku} cannot be fitted as it is: pick one part")
            units.check_qty(conn, sku, body.qty)
            items = bikes.parts_on(conn, j["sku"], j["snum"])[0] if j["sku"] else []
            osku = resolve_sku(conn, body.osku) if body.osku else (sku if any(x["sku"] == sku for x in items) else None)
            if body.osku and not any(x["sku"] == osku and (not onum or x["num"] == onum) for x in items):
                raise HTTPException(400, f"{body.osku} {onum or ''} is not on this bike".replace("  ", " "))
            if price is None:
                price = pricing.price_for(conn, sku, j["loc"], loc["cur"], j["trd"], qty=body.qty)["price"]
            if payer is None and osku:
                x = next(x for x in items if x["sku"] == osku and (not onum or x["num"] == onum))
                onum = onum or x["num"]
                payer = "W" if bikes.warranty(conn, j["sku"], j["snum"], osku, x["since"])["ok"] else "C"
        else:
            raise HTTPException(400, "A line is a part (P) or labour (L)")
        payer = payer or "C"
        n = (conn.execute("SELECT MAX(line) FROM wsl WHERE wsj = ?", (job_id,)).fetchone()[0] or 0) + 1
        conn.execute("INSERT INTO wsl (wsj, line, kind, sku, txt, qty, price, payer, osku, onum, nnum, lab) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                     (job_id, n, kind, sku, (body.txt or "").strip()[:200] or None, round(body.qty, units.QDEC), price, payer, osku, onum,
                      (body.nnum or "").strip() or None, lab["id"] if lab else None))
        conn.commit()
        return full(conn, job_id)
    finally:
        conn.close()


@router.patch("/api/workshop/{job_id}/lines/{line}")
def edit_line(job_id: int, line: int, body: JobLineIn, request: Request):
    conn = begin_write(get_conn())
    try:
        j = _job(conn, job_id, live=True)
        auth.check_loc(request, j["loc"])
        l = conn.execute("SELECT * FROM wsl WHERE wsj = ? AND line = ?", (job_id, line)).fetchone()
        if not l:
            raise HTTPException(404, f"Line {line} not found")
        f, given = {}, body.model_fields_set
        c = _live_claim(conn, l["id"])
        if c and ((body.payer and body.payer.upper() != l["payer"]) or (body.qty is not None and body.qty != l["qty"])):
            raise HTTPException(400, f"{c['num']} is open for this line: its quantity and who pays stay as they are, unless the supplier refuses")
        if body.qty is not None:
            if body.qty <= 0:
                raise HTTPException(400, "The quantity has to be above zero")
            if l["sku"]:
                units.check_qty(conn, l["sku"], body.qty)
            f["qty"] = round(body.qty, units.QDEC)
        if body.price is not None:
            if body.price < 0:
                raise HTTPException(400, "A price cannot be negative")
            f["price"] = body.price
        if body.payer is not None:
            f["payer"] = _payer(body.payer)
        for k in ("nnum", "txt"):
            if k in given:
                f[k] = (getattr(body, k) or "").strip()[:200] or None
        if f:
            conn.execute(f"UPDATE wsl SET {', '.join(k + ' = ?' for k in f)} WHERE id = ?", (*f.values(), l["id"]))
            conn.commit()
        return full(conn, job_id)
    finally:
        conn.close()


@router.delete("/api/workshop/{job_id}/lines/{line}")
def drop_line(job_id: int, line: int, request: Request):
    conn = begin_write(get_conn())
    try:
        j = _job(conn, job_id, live=True)
        auth.check_loc(request, j["loc"])
        c = conn.execute("SELECT c.num FROM wcl c JOIN wsl w ON w.id = c.wsl WHERE w.wsj = ? AND w.line = ?", (job_id, line)).fetchone()
        if c:
            raise HTTPException(400, f"{c['num']} was made for this line: it stays, change who pays if the supplier refused")
        conn.execute("DELETE FROM wsl WHERE wsj = ? AND line = ?", (job_id, line))
        conn.commit()
        return full(conn, job_id)
    finally:
        conn.close()


def _live_claim(conn, wsl_id):
    return conn.execute("SELECT * FROM wcl WHERE wsl = ? AND stat <> 'REFUSED' ORDER BY id DESC LIMIT 1", (wsl_id,)).fetchone()


def _open_claim(conn, j, l, worth, labour, who):
    """A claim for one warranty line, on the supplier of the part that failed. None: we made it ourselves, nobody to claim from."""
    bad = l["osku"] or l["sku"]
    sup = pricing._default_supplier(conn, bad) or pricing._default_supplier(conn, l["sku"])
    if not sup:
        return None
    sid = conn.execute("SELECT id FROM trd WHERE code = ?", (sup["code"],)).fetchone()["id"]
    return conn.execute("INSERT INTO wcl (num, wsj, wsl, trd, sku, qty, snum, stat, apart, alab, rsn, cre, dcre) VALUES (?, ?, ?, ?, ?, ?, ?, 'OPEN', ?, ?, ?, ?, ?)",
                        (numbering.next_number(conn, "WC"), j["id"], l["id"], sid, bad, l["qty"], l["onum"], round(worth * l["qty"], 2), round(labour, 2),
                         j["fault"], who, audit.now())).lastrowid


def _warranty_labour(conn, job_id):
    """The warranty labour of the job no claim asks for yet."""
    w = conn.execute("SELECT COALESCE(SUM(b.rate * w.qty / 60), 0) FROM wsl w JOIN lab b ON b.id = w.lab WHERE w.wsj = ? AND w.kind = 'L' AND w.payer = 'W'", (job_id,)).fetchone()[0]
    return max(w - conn.execute("SELECT COALESCE(SUM(alab), 0) FROM wcl WHERE wsj = ? AND stat <> 'REFUSED'", (job_id,)).fetchone()[0], 0)


@router.post("/api/workshop/{job_id}/lines/{line}/claim", status_code=201)
def claim_now(job_id: int, line: int, request: Request):
    """Before the repair: the supplier has to agree first, or sends the part. The job waits."""
    conn = begin_write(get_conn())
    try:
        j = _job(conn, job_id, live=True)
        auth.check_loc(request, j["loc"])
        l = conn.execute("SELECT * FROM wsl WHERE wsj = ? AND line = ?", (job_id, line)).fetchone()
        if not l:
            raise HTTPException(404, f"Line {line} not found")
        if l["kind"] != "P" or l["payer"] != "W":
            raise HTTPException(400, "A claim is for a part under warranty")
        c = conn.execute("SELECT num FROM wcl WHERE wsl = ?", (l["id"],)).fetchone()
        if c:
            raise HTTPException(400, f"{c['num']} is there already for this line")
        own = conn.execute("SELECT trd FROM loc WHERE id = ?", (j["loc"],)).fetchone()["trd"]
        if not _open_claim(conn, j, l, _cost(conn, l, own, j["loc"]), _warranty_labour(conn, job_id), auth.me_id(request)):
            raise HTTPException(400, f"{l['osku'] or l['sku']} has no supplier to claim from (Parts > Suppliers)")
        with audit.track(conn, "wsj", "id = ?", (job_id,)):
            conn.execute("UPDATE wsj SET stat = 'WAIT' WHERE id = ?", (job_id,))
            conn.commit()
        return full(conn, job_id)
    finally:
        conn.close()


# ═════════════════════════════ Status ═════════════════════════════

class ActIn(BaseModel):
    action: str                        # in · wait · done · out · cancel


@router.post("/api/workshop/{job_id}/action")
def act(job_id: int, body: ActIn, request: Request):
    a = body.action.lower()
    if a == "done":
        return done(job_id, request)
    conn = begin_write(get_conn())
    try:
        j = _job(conn, job_id)
        auth.check_loc(request, j["loc"])
        ok = {"in": ("BOOKED", "WAIT"), "wait": ("BOOKED", "IN"), "out": ("DONE",), "cancel": LIVE}
        if a not in ok:
            raise HTTPException(400, "The action is in, wait, done, out or cancel")
        if j["stat"] not in ok[a]:
            raise HTTPException(400, f"{j['num']} is {j['stat'].lower()}")
        c = conn.execute("SELECT num FROM wcl WHERE wsj = ? AND stat <> 'REFUSED'", (job_id,)).fetchone() if a == "cancel" else None
        if c:
            raise HTTPException(400, f"{c['num']} is with the supplier: the job stays until it is refused, or finish it")
        with audit.track(conn, "wsj", "id = ?", (job_id,)):
            conn.execute("UPDATE wsj SET stat = ?, din = COALESCE(din, ?), dout = ? WHERE id = ?",
                         ({"in": "IN", "wait": "WAIT", "out": "OUT", "cancel": "CANCELLED"}[a], _today() if a == "in" else None,
                          _today() if a == "out" else None, job_id))
            conn.commit()
        return full(conn, job_id)
    finally:
        conn.close()


def done(job_id, request):
    """Parts out, the customer's order made, the passport written, the claims opened: all of it or nothing. The customer's
    parts are then delivered on that order like any delivery."""
    conn = begin_write(get_conn())
    ship = []
    try:
        j = _job(conn, job_id, live=True)
        loc = conn.execute("SELECT * FROM loc WHERE id = ?", (j["loc"],)).fetchone()
        auth.check_loc(request, loc["id"], loc["full"])
        lines = conn.execute("SELECT w.*, b.rate, b.name AS lab_name FROM wsl w LEFT JOIN lab b ON b.id = w.lab WHERE wsj = ? ORDER BY line", (job_id,)).fetchall()
        if not lines and not (j["work"] or "").strip():
            raise HTTPException(400, "Nothing was done yet: add parts or labour, or write what was done")
        me, own, day = auth.me_id(request), loc["trd"], _today()
        parts, need = [l for l in lines if l["kind"] == "P"], {}
        for l in parts:
            if l["price"] is None and l["payer"] == "C":
                raise HTTPException(400, f"Line {l['line']}: type the price of {l['sku']}")
            if not stock_moves.is_service(conn, l["sku"]):
                need[l["sku"]] = need.get(l["sku"], 0) + l["qty"]
        miss = [f"{s} ({_usable(conn, s, own, loc['id']):g} in stock, {q:g} needed)" for s, q in need.items() if _usable(conn, s, own, loc["id"]) < q - 1e-9]
        if miss:
            raise HTTPException(400, f"Not in stock at {loc['full']}: " + ", ".join(miss))
        for l in parts:
            conn.execute("UPDATE wsl SET val = ? WHERE id = ?", (_cost(conn, l, own, loc["id"]), l["id"]))
        paid = [l for l in lines if l["payer"] == "C"]
        so = None
        if paid:
            credit.check_not_blocked(conn, j["trd"], "Finishing the job")
            c = conn.execute("SELECT vreg FROM trd WHERE id = ?", (j["trd"],)).fetchone()
            vreg = c["vreg"] or "DOM"
            what = j["bike"] or f"{j['sku']}"
            so = conn.execute("INSERT INTO orh (num, type, stat, trd, own, cur, dcrea, loc, vreg, note, cre, dsent) VALUES (?, 'SO', 'CONFIRMED', ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                              (numbering.next_number(conn, "SO"), j["trd"], own, loc["cur"], day, loc["id"], vreg,
                               f"Workshop {j['num']}: {what}{' ' + j['snum'] if j['snum'] else ''}", me, auth.now())).lastrowid
            fee_vat = conn.execute("SELECT ref FROM cod WHERE dom = 'orl.fee' AND code = 'LAB'").fetchone()
            for n, l in enumerate(paid, start=1):
                if l["kind"] == "P":
                    vcod, vrat = pricing.vat_for(conn, vreg, conn.execute("SELECT vcls FROM par WHERE sku = ?", (l["sku"],)).fetchone()["vcls"])
                    oid = conn.execute("INSERT INTO orl (orh, line, ltyp, sku, loc, qty, price, vcod, vrat) VALUES (?, ?, 'P', ?, ?, ?, ?, ?, ?)",
                                       (so, n, l["sku"], loc["id"], l["qty"], l["price"], vcod, vrat)).lastrowid
                    ship.append((oid, l["qty"], l["nnum"]))
                else:                                    # an order line holds 3 decimals: 20 minutes are 1 job, not 0.333 h
                    vcod, vrat = pricing.vat_for(conn, vreg, fee_vat["ref"] if fee_vat else None)
                    conn.execute("INSERT INTO orl (orh, line, ltyp, fee, txt, loc, qty, price, vcod, vrat) VALUES (?, ?, 'F', 'LAB', ?, ?, 1, ?, ?, ?)",
                                 (so, n, f"{l['txt'] or l['lab_name']}, {l['qty']:g} min", loc["id"], round((l["price"] or 0) * l["qty"] / 60, 2), vcod, vrat))
        ours = [l for l in parts if l["payer"] != "C" and not stock_moves.is_service(conn, l["sku"])]
        if ours:
            mid = conn.execute("INSERT INTO mvh (num, type, trd, loc, ddoc, note, cre) VALUES (?, 'AO', ?, ?, ?, ?, ?)",
                               (numbering.next_number(conn, "AO"), own, loc["id"], day, f"Workshop {j['num']}: warranty and goodwill", me)).lastrowid
            n = 0
            for l in ours:
                unit, taken = stock_moves.remove_spread(conn, l["sku"], own, loc["id"], l["qty"], None, day, f"{j['num']} / {l['sku']}")
                conn.execute("UPDATE wsl SET val = ? WHERE id = ?", (unit, l["id"]))
                for b, q in taken:
                    n += 1
                    ml = conn.execute("INSERT INTO mvl (mvh, line, sku, qty, val, bin) VALUES (?, ?, ?, ?, ?, ?)", (mid, n, l["sku"], q, unit, b)).lastrowid
                    nums = l["nnum"] if tracking.kind(conn, l["sku"]) and len(taken) == 1 else None
                    got = tracking.record(conn, ml, nums)
                    if tracking.kind(conn, l["sku"]) == "S" and not l["nnum"] and len(got) == 1 and got[0][0]:
                        conn.execute("UPDATE wsl SET nnum = ? WHERE id = ?", (got[0][0], l["id"]))
        for l in conn.execute("SELECT * FROM wsl WHERE wsj = ? AND kind = 'P' ORDER BY line", (job_id,)).fetchall():
            if j["snum"] and not stock_moves.is_service(conn, l["sku"]):
                if l["osku"]:
                    bikes.event(conn, j["sku"], j["snum"], "OFF", l["osku"], l["qty"], l["onum"], job_id, me)
                bikes.event(conn, j["sku"], j["snum"], "FIT", l["sku"], l["qty"], l["nnum"], job_id, me)
        # labour noted since a claim that is not sent yet goes on it; a line without a claim gets one, a refused one does not
        left = _warranty_labour(conn, job_id)
        c = conn.execute("SELECT id FROM wcl WHERE wsj = ? AND stat = 'OPEN' ORDER BY id LIMIT 1", (job_id,)).fetchone()
        if c and left:
            conn.execute("UPDATE wcl SET alab = COALESCE(alab, 0) + ? WHERE id = ?", (round(left, 2), c["id"]))
            left = 0
        for l in conn.execute("SELECT * FROM wsl WHERE wsj = ? AND kind = 'P' AND payer = 'W' AND id NOT IN (SELECT wsl FROM wcl) ORDER BY line", (job_id,)).fetchall():
            if _open_claim(conn, j, l, l["val"] or 0, left, me):
                left = 0
        with audit.track(conn, "wsj", "id = ?", (job_id,)):
            conn.execute("UPDATE wsj SET stat = 'DONE', ddone = ?, din = COALESCE(din, ?), so = ? WHERE id = ?", (day, day, so, job_id))
            conn.commit()
        cus = conn.execute("SELECT code FROM trd WHERE id = ?", (j["trd"],)).fetchone()["code"]
    finally:
        conn.close()
    late = None
    if ship:
        tok = sales.FROM_PICKING.set(True)               # taken from the shelf by the mechanic: no picking list
        try:
            sales.post_delivery(sales.DeliveryIn(customer=cus, loc_id=j["loc"], type="DC", note=f"Workshop {j['num']}",
                                                 lines=[sales.DeliveryLineIn(orl=o, qty=q, nums=n) for o, q, n in ship]), request)
        except HTTPException as x:
            late = str(x.detail)
        finally:
            sales.FROM_PICKING.reset(tok)
    conn = get_conn()
    try:
        if so and not late:
            sales._refresh_status(conn, so)
            conn.commit()
        return full(conn, job_id) | {"to_deliver": late}
    finally:
        conn.close()


# ═════════════════════════════ Claims on the suppliers ═════════════════════════════

def _claim(conn, cid):
    r = conn.execute("SELECT c.*, t.code AS trd_code, t.name AS trd_name, t.mail AS trd_mail, p.name AS part_name, j.num AS job, j.sku AS bike_sku, j.snum AS bike_num, "
                     "j.bike, j.loc, j.ddone, j.stat AS job_stat, m.num AS mv_num, i.num AS cn_num, i.ref AS cn_ref, i.vat AS cn_vat, p.trk FROM wcl c JOIN trd t ON t.id = c.trd JOIN par p ON p.sku = c.sku JOIN wsj j ON j.id = c.wsj "
                     "LEFT JOIN mvh m ON m.id = c.mvh LEFT JOIN inh i ON i.id = c.cn WHERE c.id = ?", (cid,)).fetchone()
    if not r:
        raise HTTPException(404, "Warranty claim not found")
    return dict(r)


@router.get("/api/claims")
def list_claims(stat: str = "OPEN", q: Optional[str] = None):
    conn = get_conn()
    try:
        sql, args = "SELECT c.id FROM wcl c JOIN trd t ON t.id = c.trd JOIN wsj j ON j.id = c.wsj WHERE 1 = 1", []
        if stat == "OPEN":
            sql += " AND c.stat IN ('OPEN','SENT')"
        elif stat != "ALL":
            sql += " AND c.stat = ?"; args.append(stat)
        if q and q.strip():
            sql += " AND (c.num LIKE ? OR c.sku LIKE ? OR c.snum LIKE ? OR t.name LIKE ? OR j.num LIKE ? OR j.snum LIKE ?)"
            args += [f"%{q.strip()}%"] * 6
        return [_claim(conn, r["id"]) for r in conn.execute(sql + " ORDER BY c.id DESC LIMIT 200", args).fetchall()]
    finally:
        conn.close()


def _credit_note(conn, c, f, body, request):
    """Their credit note for what they pay back: it lowers what we owe them and goes to the accounts like any other."""
    import invoicing
    if not auth.can(request, "INV", 2):
        raise HTTPException(403, "Recording a supplier's credit note needs Invoices level 2: ask a colleague, or record only the replacement")
    ref = (body.cnref or "").strip()[:60]
    if not ref:
        raise HTTPException(400, "Type the number of their credit note")
    dup = conn.execute("SELECT num FROM inh WHERE trd = ? AND ref = ? AND type = 'CN'", (c["trd"], ref)).fetchone()
    if dup:
        raise HTTPException(409, f"Credit note {ref} is recorded already ({dup['num']})")
    if body.vat is not None and body.vat < 0:
        raise HTTPException(400, "VAT is typed as on their document, without a sign")
    own = conn.execute("SELECT trd FROM loc WHERE id = ?", (c["loc"],)).fetchone()["trd"]
    rows = [r for r in ({"sku": c["sku"], "qty": c["qty"], "amt": round(f.get("rpart") or 0, 2), "txt": f"Warranty {c['num']}"},
                        {"sku": None, "qty": None, "amt": round(f.get("rlab") or 0, 2), "txt": f"Labour, warranty {c['num']}"}) if r["amt"]]
    calc = invoicing.expected_vat(conn, c["trd"], own, rows)["charged"]
    iid = conn.execute("INSERT INTO inh (num, type, trd, own, ref, ddoc, cur, amt, note, cre, vat, vatc) VALUES (?, 'CN', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                       (numbering.next_number(conn, "CN"), c["trd"], own, ref, _today(), currency.base_code(conn), round(sum(r["amt"] for r in rows), 2),
                        f"Warranty claim {c['num']}, {c['job']}", auth.me_id(request), round(body.vat if body.vat is not None else calc, 2), calc)).lastrowid
    conn.executemany("INSERT INTO inl (inh, line, sku, qty, price, amt, ltyp, txt) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                     [(iid, n, r["sku"], r["qty"], round(r["amt"] / r["qty"], 4) if r["qty"] else None, r["amt"], "P" if r["sku"] else "F", r["txt"])
                      for n, r in enumerate(rows, start=1)])
    return iid


class ClaimIn(BaseModel):
    action: Optional[str] = None       # sent · accepted · refused · reopen; empty = only the fields
    apart: Optional[float] = None      # asked for the part / the labour
    alab: Optional[float] = None
    ref: Optional[str] = None          # their case number, then their credit note
    rsn: Optional[str] = None          # what is wrong / what they answered
    rpart: Optional[float] = None      # accepted: credited for the part
    rlab: Optional[float] = None       # accepted: paid for the labour
    rqty: Optional[float] = None       # accepted: replacement pieces received, into our stock
    rnums: Optional[str] = None        # … their serial numbers, for a tracked part
    cnref: Optional[str] = None        # the number of their credit note, when they give money
    vat: Optional[float] = None        # the VAT on it; empty = calculated


@router.patch("/api/claims/{cid}")
def update_claim(cid: int, body: ClaimIn, request: Request):
    conn = begin_write(get_conn())
    try:
        c = _claim(conn, cid)
        auth.check_loc(request, c["loc"])
        a, f = (body.action or "").lower(), {}
        if c["stat"] in ("ACCEPTED", "REFUSED") and not (a == "reopen" and c["stat"] == "REFUSED"):
            raise HTTPException(400, f"{c['num']} is {c['stat'].lower()} already")
        for k in ("apart", "alab", "rpart", "rlab", "rqty"):
            v = getattr(body, k)
            if v is not None:
                if v < 0:
                    raise HTTPException(400, "An amount cannot be negative")
                if k[0] == "r" and a != "accepted":
                    raise HTTPException(400, "What they give is entered when they accept")
                f[k] = v
        for k, n in (("ref", 60), ("rsn", 1000)):
            if getattr(body, k) is not None:
                f[k] = getattr(body, k).strip()[:n] or None
        if a == "sent":
            f |= {"stat": "SENT", "dsent": _today()}
        elif a == "refused":
            f |= {"stat": "REFUSED", "dres": _today()}
        elif a == "reopen":
            f |= {"stat": "OPEN", "dres": None}
        elif a == "accepted":
            if not any(f.get(k) for k in ("rpart", "rlab", "rqty")):
                raise HTTPException(400, "Say what they give: a credit, a replacement part, or money for the labour")
            f |= {"stat": "ACCEPTED", "dres": _today()}
            if f.get("rqty"):
                units.check_qty(conn, c["sku"], f["rqty"])
                own = conn.execute("SELECT trd FROM loc WHERE id = ?", (c["loc"],)).fetchone()["trd"]
                val = _cost(conn, {"kind": "P", "val": None, "sku": c["sku"]}, own, c["loc"])
                mid = conn.execute("INSERT INTO mvh (num, type, trd, loc, ddoc, note, cre) VALUES (?, 'AI', ?, ?, ?, ?, ?)",
                                   (numbering.next_number(conn, "AI"), own, c["loc"], _today(), f"Replacement from {c['trd_name']}, claim {c['num']}", auth.me_id(request))).lastrowid
                stock_moves.add_stock(conn, c["sku"], own, c["loc"], f["rqty"], val, None, _today())
                ml = conn.execute("INSERT INTO mvl (mvh, line, sku, qty, val) VALUES (?, 1, ?, ?, ?)", (mid, c["sku"], f["rqty"], round(val, 6))).lastrowid
                got = tracking.record(conn, ml, body.rnums)
                # the job still waits for this very part: its number is the one that will be fitted
                if c["trk"] == "S" and len(got) == 1:
                    conn.execute("UPDATE wsl SET nnum = ? WHERE id = ? AND sku = ? AND qty = 1 AND nnum IS NULL AND wsj IN (SELECT id FROM wsj WHERE stat IN ('BOOKED','IN','WAIT'))",
                                 (got[0][0], c["wsl"], c["sku"]))
                f |= {"mvh": mid, "rval": round(val * f["rqty"], 2)}
            if f.get("rpart") or f.get("rlab"):
                f["cn"] = _credit_note(conn, c, f, body, request)
        elif a:
            raise HTTPException(400, "The action is sent, accepted, refused or reopen")
        if f:
            with audit.track(conn, "wcl", "id = ?", (cid,)):
                conn.execute(f"UPDATE wcl SET {', '.join(k + ' = ?' for k in f)} WHERE id = ?", (*f.values(), cid))
                conn.commit()
        return _claim(conn, cid)
    finally:
        conn.close()
