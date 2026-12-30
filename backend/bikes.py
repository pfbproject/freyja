"""Freyja — the passport of one serial-numbered piece (a bike), and its warranty (1.1).

What is on it now is worked out, not typed: the parts issued to the manufacturing order
that made it (with their own serial numbers), then every parts swap (swaps.py), then what
the workshop took off and fitted (table bfe), and what somebody noted by hand.

Warranty: par.wmon months, on the bike and on each part (0 = none, empty on a part = the
bike's; a build takes its model's). It starts the day the bike was delivered; a part
fitted later starts the day it was fitted. The last day counts."""
import json
from calendar import monthrange
from datetime import date
from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

import audit
import auth
import manufacturing as mfg
import units
from core import begin_write, get_conn, resolve_sku
from fastapi import Request

router = APIRouter()


def add_months(day, n):
    d = date.fromisoformat(day)
    y, m = divmod(d.year * 12 + d.month - 1 + n, 12)
    return date(y, m + 1, min(d.day, monthrange(y, m + 1)[1])).isoformat()


def months(conn, sku):
    """Months of warranty of a part, a build taking its model's. None = nothing said."""
    r = conn.execute("SELECT COALESCE(p.wmon, m.wmon) FROM par p LEFT JOIN par m ON m.sku = p.mdl WHERE p.sku = ?", (sku,)).fetchone()
    return r[0] if r else None


def sold(conn, sku, num):
    """The delivery that put it in the customer's hands: day, customer, order. None while it is ours."""
    r = conn.execute(
        """SELECT h.type, h.ddoc, h.num AS doc, t.id AS trd, t.code, t.name, s.num AS so FROM mvn n JOIN mvl l ON l.id = n.mvl AND l.fcan = 0
           JOIN mvh h ON h.id = l.mvh JOIN trd t ON t.id = h.trd LEFT JOIN orl o ON o.id = l.orl LEFT JOIN orh s ON s.id = o.orh
           WHERE l.sku = ? AND n.num = ? AND h.type IN ('DC','RC') ORDER BY h.ddoc DESC, h.id DESC LIMIT 1""", (sku, num)).fetchone()
    return dict(r) if r and r["type"] == "DC" else None


def _made(conn, sku, num, seen=()):
    """[{sku, qty, num}] as it left the manufacturing orders, and the order that made it."""
    r = conn.execute("SELECT h.mor FROM mvn n JOIN mvl l ON l.id = n.mvl AND l.fcan = 0 JOIN mvh h ON h.id = l.mvh AND h.type = 'MR' "
                     "JOIN orh o ON o.id = h.mor AND o.msku = l.sku WHERE l.sku = ? AND n.num = ? ORDER BY h.id DESC LIMIT 1", (sku, num)).fetchone()
    mo = conn.execute("SELECT * FROM orh WHERE id = ?", (r["mor"],)).fetchone() if r else None
    if not mo:                                          # bought or counted in: what its bill of materials says
        b = mfg.applicable(conn, sku)
        return [{"sku": l["sku"], "qty": round(l["qty"] / b["qty"], units.QDEC), "num": None} for l in mfg._lines(conn, b["id"])] if b else [], None
    # what was really taken out for it, with the numbers; an order of several pieces cannot say which piece got which
    issued = [dict(x) for x in conn.execute(
        "SELECT l.sku, SUM(COALESCE(n.qty, l.qty)) AS qty, NULLIF(n.num, '') AS num FROM mvl l JOIN mvh h ON h.id = l.mvh AND h.type = 'MI' "
        "LEFT JOIN mvn n ON n.mvl = l.id WHERE h.mor = ? AND l.fcan = 0 GROUP BY l.sku, n.num ORDER BY l.sku", (mo["id"],))]
    if mo["sws"]:
        if mo["id"] in seen:
            return [], mo
        out, _m = _made(conn, mo["sws"], num, (*seen, mo["id"]))
        for x in conn.execute("SELECT sku, qty FROM swr WHERE orh = ?", (mo["id"],)):
            _take(out, x["sku"], None, x["qty"])
        return out + [x for x in issued if x["sku"] != mo["sws"]], mo
    each = mo["mqty"] or 1
    if each > 1:
        by = {}
        for x in issued:
            by[x["sku"]] = by.get(x["sku"], 0) + x["qty"]
        issued = [{"sku": s, "qty": round(q / each, units.QDEC), "num": None} for s, q in by.items()]
    if not issued:
        issued = [{"sku": l["sku"], "qty": round(l["qty"] / each, units.QDEC), "num": None}
                  for l in conn.execute("SELECT sku, qty FROM orl WHERE orh = ? ORDER BY line", (mo["id"],))]
    return issued, mo


def _take(items, sku, num, qty):
    """Take qty of a part off the list: that serial number first, then the piece without one."""
    left = qty
    for x in sorted([x for x in items if x["sku"] == sku], key=lambda x: (num is not None and x["num"] != num, x["num"] is not None)):
        if left <= 1e-9:
            break
        n = min(left, x["qty"])
        x["qty"] = round(x["qty"] - n, units.QDEC)
        left -= n
        if x["qty"] <= 1e-9:
            items.remove(x)
    return left < qty


def parts_on(conn, sku, num):
    """What is on it today: [{sku, qty, num, since}], since = the day a later part was fitted."""
    items, mo = _made(conn, sku, num) if sku else ([], None)
    items = [x | {"since": None} for x in items]
    # a swap changes the reference and keeps the number: what was noted before it still counts
    for e in conn.execute("SELECT * FROM bfe WHERE num = ? AND (sku = ? OR sku IS NULL OR sku IN "
                          "(SELECT sku FROM par WHERE mdl = (SELECT mdl FROM par WHERE sku = ?))) ORDER BY id", (num, sku, sku)).fetchall():
        if e["act"] == "OFF":
            _take(items, e["part"], e["pnum"], e["qty"])
        elif e["act"] == "FIT":
            items.append({"sku": e["part"], "qty": e["qty"], "num": e["pnum"], "since": e["ddoc"]})
        else:                                           # NUM: the serial number of a part that is on it, read and typed
            x = next((x for x in items if x["sku"] == e["part"]), None)
            if x:
                x["num"] = e["pnum"]
    return items, mo


def warranty(conn, sku, num, part=None, since=None, on=None, sale=None):
    """{until, ok, why} for the bike, or for one part on it."""
    on = on or date.today().isoformat()
    sale = sale or (sold(conn, sku, num) if sku else None)
    if not sale:
        return {"until": None, "ok": False, "why": "not sold by us" if not sku else "not delivered yet"}
    n = months(conn, part) if part else None
    n = months(conn, sku) if n is None else n
    if not n:
        return {"until": None, "ok": False, "why": "no warranty set" if n is None else "no warranty on it"}
    until = add_months(max(since or sale["ddoc"], sale["ddoc"]), n)
    return {"until": until, "ok": on <= until, "why": f"until {until}" if on <= until else f"ended {until}"}


def passport(conn, sku, num):
    p = conn.execute("SELECT p.sku, p.name, p.des, p.mdl, m.name AS model_name FROM par p LEFT JOIN par m ON m.sku = p.mdl WHERE p.sku = ?", (sku,)).fetchone()
    known = p and conn.execute("SELECT 1 FROM mvn n JOIN mvl l ON l.id = n.mvl WHERE l.sku = ? AND n.num = ? LIMIT 1", (sku, num)).fetchone()
    if not known:
        raise HTTPException(404, f"No {sku} with the serial number {num}")
    import partopts
    sale = sold(conn, sku, num)
    items, mo = parts_on(conn, sku, num)
    for x in items:
        q = conn.execute("SELECT name, uni, trk FROM par WHERE sku = ?", (x["sku"],)).fetchone()
        x |= {"name": q["name"], "uni": q["uni"], "trk": q["trk"], "warranty": warranty(conn, sku, num, x["sku"], x["since"], sale=sale)}
    hist = [{"day": r["ddoc"], "doc": r["doc"], "what": r["what"]} for r in conn.execute(
        """SELECT h.ddoc, h.num AS doc, l.sku || ': ' || CASE h.type WHEN 'MR' THEN 'made' WHEN 'DC' THEN 'delivered to ' || t.name WHEN 'RC' THEN 'returned by ' || t.name
             WHEN 'AI' THEN 'added to stock' WHEN 'AO' THEN 'taken out of stock' WHEN 'TR' THEN 'moved' WHEN 'MI' THEN 'used on ' || COALESCE(o.num, '?')
             WHEN 'RS' THEN 'received from ' || t.name ELSE h.type END AS what
           FROM mvn n JOIN mvl l ON l.id = n.mvl AND l.fcan = 0 JOIN mvh h ON h.id = l.mvh JOIN trd t ON t.id = h.trd LEFT JOIN orh o ON o.id = h.mor
           WHERE n.num = ? AND (l.sku = ? OR l.sku IN (SELECT sku FROM par WHERE mdl = ?)) ORDER BY h.ddoc, h.id""", (num, sku, p["mdl"]))]
    jobs = [dict(r) for r in conn.execute("SELECT id, num, stat, COALESCE(dout, ddone, din, dplan, substr(dcre, 1, 10)) AS day, fault, work FROM wsj "
                                          "WHERE snum = ? AND (sku = ? OR sku IN (SELECT sku FROM par WHERE mdl = ?)) AND stat <> 'CANCELLED' ORDER BY id",
                                          (num, sku, p["mdl"]))]
    hist += [{"day": j["day"], "doc": j["num"], "what": "workshop: " + (j["work"] or j["fault"] or ""), "job": j["id"]} for j in jobs]
    hist += [{"day": e["ddoc"], "doc": "", "what": {"NUM": "serial number noted on ", "FIT": "fitted ", "OFF": "taken off "}[e["act"]] + e["part"] +
              (f" ({e['pnum']})" if e["pnum"] else "")} for e in conn.execute("SELECT * FROM bfe WHERE num = ? AND wsj IS NULL AND sku IS NOT NULL AND "
                                                                              "(sku = ? OR sku IN (SELECT sku FROM par WHERE mdl = ?))", (num, sku, p["mdl"]))]
    return {**dict(p), "num": num, "pic": partopts.picture_of(conn, sku), "sold": sale, "warranty": warranty(conn, sku, num, sale=sale),
            "mo": mo["num"] if mo else None, "mo_id": mo["id"] if mo else None, "parts": sorted(items, key=lambda x: (x["num"] is None, x["sku"])),
            "history": sorted(hist, key=lambda x: x["day"] or "")}


# ═════════════════════════════ Routes ═════════════════════════════

@router.get("/api/bikes")
def find(q: str = "", limit: int = 30):
    """The made, serial-numbered pieces whose number, reference or customer holds this text. A number that was swapped
    shows under its present reference."""
    conn = get_conn()
    try:
        like = f"%{q.strip().replace('*', '%')}%"
        out, seen = [], set()
        for r in conn.execute(
                """SELECT l.sku, n.num, p.name, p.mdl, MAX(h.id) AS last FROM mvn n JOIN mvl l ON l.id = n.mvl AND l.fcan = 0 JOIN mvh h ON h.id = l.mvh
                   JOIN par p ON p.sku = l.sku AND p.trk = 'S' AND p.ptyp IN ('M','BM','K') LEFT JOIN trd t ON t.id = h.trd AND h.type IN ('DC','RC')
                   WHERE n.num <> '' GROUP BY l.sku, n.num HAVING n.num LIKE ? OR l.sku LIKE ? OR p.name LIKE ? OR GROUP_CONCAT(COALESCE(t.name, '') || ' ' || COALESCE(t.code, '')) LIKE ?
                   ORDER BY last DESC, l.id DESC LIMIT 400""", (like, like, like, like)).fetchall():
            key = (r["mdl"] or r["sku"], r["num"])
            if key in seen:
                continue
            seen.add(key)
            s = sold(conn, r["sku"], r["num"])
            out.append({"sku": r["sku"], "num": r["num"], "name": r["name"], "sold": s["ddoc"] if s else None, "customer": s["name"] if s else None,
                        "customer_code": s["code"] if s else None, "warranty": warranty(conn, r["sku"], r["num"], sale=s)})
            if len(out) >= limit:
                break
        return out
    finally:
        conn.close()


@router.get("/api/bikes/passport")
def get_passport(sku: str, num: str):
    conn = get_conn()
    try:
        return passport(conn, resolve_sku(conn, sku) or sku, num.strip())
    finally:
        conn.close()


class NoteIn(BaseModel):
    sku: str
    num: str
    part: str                          # the part on it
    pnum: str                          # its serial number: a motor, a crankset, a battery


@router.post("/api/bikes/passport/number")
def note_number(body: NoteIn, request: Request):
    """The serial number of a part, read on the bike: for what is not tracked in stock, or was made several at a time."""
    conn = begin_write(get_conn())
    try:
        sku, part, num, pnum = resolve_sku(conn, body.sku) or body.sku, resolve_sku(conn, body.part) or body.part, body.num.strip(), body.pnum.strip()
        if not 1 <= len(pnum) <= 40:
            raise HTTPException(400, "Type the serial number, 40 characters at most")
        d = passport(conn, sku, num)
        if not any(x["sku"] == part for x in d["parts"]):
            raise HTTPException(400, f"{part} is not on {sku} {num}")
        other = conn.execute("SELECT num FROM bfe WHERE part = ? AND pnum = ? AND num <> ? ORDER BY id DESC LIMIT 1", (part, pnum, num)).fetchone()
        if other and any(x["sku"] == part and x["num"] == pnum for x in parts_on(conn, conn.execute(
                "SELECT sku FROM bfe WHERE part = ? AND pnum = ? AND num = ? ORDER BY id DESC LIMIT 1", (part, pnum, other["num"])).fetchone()["sku"], other["num"])[0]):
            raise HTTPException(400, f"{part} {pnum} is already on {other['num']}")
        event(conn, sku, num, "NUM", part, 1, pnum, None, auth.me_id(request))
        conn.commit()
        return passport(conn, sku, num)
    finally:
        conn.close()


def event(conn, sku, num, act, part, qty, pnum, wsj, who):
    conn.execute("INSERT INTO bfe (sku, num, act, part, qty, pnum, ddoc, wsj, cre, dcre) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                 (sku, num, act, part, qty, pnum or None, date.today().isoformat(), wsj, who, audit.now()))
