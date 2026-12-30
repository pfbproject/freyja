"""Freyja — settings, document numbers, currencies, version."""
import audit
import sqlite3
from datetime import date, datetime
from pathlib import Path
from typing import List, Optional

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel

import auth
import currency
import landed
import numbering
import units
from core import (ROOT, DB_PATH, FRONTEND_DIR, APP_VERSION, get_conn, backup_db, wildcard_to_sql,
                  integrity_to_http, check_code as _check_code, check_pct as _check_pct, resolve_sku,
                  REORDER_LOC_TYPES)

router = APIRouter()


@router.get("/api/settings")
def get_settings():
    conn = get_conn()
    try:
        return {r["key"]: r["val"] for r in conn.execute("SELECT key, val FROM cfg")}
    finally:
        conn.close()


class SettingsIn(BaseModel):
    coef_months: Optional[int] = None
    # stock counts
    cnt_post: Optional[int] = None          # CNT level to post: 2 or 3
    cnt_sts: Optional[List[str]] = None     # statuses counted by default
    cnt_book_l: Optional[bool] = None       # legal sheets show the book qty
    cnt_book_q: Optional[bool] = None       # quick sheets show the book qty
    cnt_zero_l: Optional[bool] = None       # legal counts include lines at 0
    cnt_zero_q: Optional[bool] = None       # quick counts include lines at 0
    cnt_sort: Optional[str] = None          # BIN / SKU
    cnt_tolp: Optional[str] = None          # % (empty = not used)
    cnt_tolv: Optional[str] = None          # value (empty = not used)
    cnt_lines: Optional[int] = None         # lines per sheet
    rpt_screen: Optional[int] = None        # report lines shown on screen (Excel has them all)
    inv_tolp: Optional[str] = None          # three-way match: unit price tolerance %
    inv_tolv: Optional[str] = None          # three-way match: invoice price variance tolerance (amount)
    inv_auto: Optional[bool] = None         # each receipt makes its invoice to receive
    opt_name: Optional[str] = None          # what this company calls a configured part: Bike, Table… (empty = Configured part)


def _set(conn, key, val):
    conn.execute("INSERT INTO cfg (key, val) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET val = excluded.val",
                 (key, val))


def _tol(v, what):
    v = (v or "").strip()
    if not v:
        return ""
    try:
        f = float(v)
    except ValueError:
        raise HTTPException(400, f"{what}: a number, or empty for not used")
    if f < 0:
        raise HTTPException(400, f"{what} cannot be negative")
    return f"{f:g}"


@router.put("/api/settings")
def save_settings(body: SettingsIn):
    conn = get_conn()
    try:
        trk = audit.track(conn, "cfg", key=["key"]).start()
        if body.coef_months is not None:
            if not 1 <= body.coef_months <= 120:
                raise HTTPException(400, "The coefficient window is between 1 and 120 months")
            conn.execute("INSERT INTO cfg (key, val) VALUES ('coef.months', ?) "
                         "ON CONFLICT(key) DO UPDATE SET val = excluded.val", (str(body.coef_months),))
        if body.cnt_post is not None:
            if body.cnt_post not in (2, 3):
                raise HTTPException(400, "Posting a count needs level 2 or level 3")
            _set(conn, "cnt.post", str(body.cnt_post))
        if body.cnt_sts is not None:
            sts = [x.strip().upper() for x in body.cnt_sts if x.strip()]
            if not sts or any(x not in ("OK", "DM", "QT", "BL") for x in sts):
                raise HTTPException(400, "Statuses counted: at least one of OK, DM, QT, BL")
            _set(conn, "cnt.sts", ",".join(sts))
        if body.cnt_book_l is not None:
            _set(conn, "cnt.book.L", "1" if body.cnt_book_l else "0")
        if body.cnt_book_q is not None:
            _set(conn, "cnt.book.Q", "1" if body.cnt_book_q else "0")
        if body.cnt_zero_l is not None:
            _set(conn, "cnt.zero.L", "1" if body.cnt_zero_l else "0")
        if body.cnt_zero_q is not None:
            _set(conn, "cnt.zero.Q", "1" if body.cnt_zero_q else "0")
        if body.cnt_sort is not None:
            if body.cnt_sort.upper() not in ("BIN", "SKU"):
                raise HTTPException(400, "Sheet order: BIN or SKU")
            _set(conn, "cnt.sort", body.cnt_sort.upper())
        if body.cnt_tolp is not None:
            _set(conn, "cnt.tolp", _tol(body.cnt_tolp, "Recount tolerance %"))
        if body.cnt_tolv is not None:
            _set(conn, "cnt.tolv", _tol(body.cnt_tolv, "Recount tolerance value"))
        if body.cnt_lines is not None:
            if not 1 <= body.cnt_lines <= 500:
                raise HTTPException(400, "Lines per sheet: between 1 and 500")
            _set(conn, "cnt.lines", str(body.cnt_lines))
        if body.inv_tolp is not None:
            _set(conn, "inv.tolp", _tol(body.inv_tolp, "Invoice price tolerance %"))
        if body.inv_tolv is not None:
            _set(conn, "inv.tolv", _tol(body.inv_tolv, "Invoice variance tolerance"))
        if body.inv_auto is not None:
            _set(conn, "inv.auto", "1" if body.inv_auto else "0")
        if body.opt_name is not None:
            name = " ".join(body.opt_name.split())
            if len(name) > 30:
                raise HTTPException(400, "The name of a configured part: 30 characters at most")
            _set(conn, "opt.name", name)
        if body.rpt_screen is not None:
            if not 1 <= body.rpt_screen <= 20000:
                raise HTTPException(400, "Report lines on screen: between 1 and 20000 — Excel always has every line")
            _set(conn, "rpt.screen", str(body.rpt_screen))
        conn.commit()
        trk.done()
        return get_settings()
    finally:
        conn.close()


@router.get("/api/version")
def version():
    return {"version": APP_VERSION, "name": "Freyja"}





@router.get("/api/sequences")
def list_sequences():
    conn = get_conn()
    try:
        return [dict(r) for r in conn.execute("SELECT * FROM seq ORDER BY name")]
    finally:
        conn.close()


class SequenceIn(BaseModel):
    doc: str
    pref: Optional[str] = None
    dpat: Optional[str] = None
    sep: Optional[str] = None
    wid: Optional[int] = None
    nxt: Optional[int] = None


@router.put("/api/sequences")
def save_sequences(rows: List[SequenceIn]):
    """The client's own document number format. Changing the pattern does not
    renumber anything that already exists — it only affects the next one."""
    conn = get_conn()
    try:
        trk = audit.track(conn, "seq", key=["doc"]).start()
        for r in rows:
            if r.dpat is not None and r.dpat not in ("", "YY", "YYMM"):
                raise HTTPException(400, f"{r.doc}: the date part must be empty, YY or YYMM")
            if r.wid is not None and not 1 <= r.wid <= 10:
                raise HTTPException(400, f"{r.doc}: the width must be between 1 and 10")
            if r.nxt is not None and r.nxt < 1:
                raise HTTPException(400, f"{r.doc}: the next number must be 1 or more")
            sets, vals = [], []
            for f in ("pref", "dpat", "sep"):
                v = getattr(r, f)
                if v is not None:
                    sets.append(f"{f} = ?"); vals.append(v.strip())
            for f in ("wid", "nxt"):
                v = getattr(r, f)
                if v is not None:
                    sets.append(f"{f} = ?"); vals.append(v)
            if sets:
                conn.execute(f"UPDATE seq SET {', '.join(sets)} WHERE doc = ?", (*vals, r.doc))
        conn.commit()
        trk.done()
        return list_sequences()
    finally:
        conn.close()



# ═════════════════════════════ Currencies and exchange rates ═════════════════════════════


@router.get("/api/currencies")
def list_currencies():
    conn = get_conn()
    try:
        return [dict(r) for r in conn.execute(
            "SELECT code, name, sym, rate, fbase, ddat FROM cur ORDER BY fbase DESC, code")]
    finally:
        conn.close()


class CurrencyIn(BaseModel):
    code: str
    name: Optional[str] = None
    sym: Optional[str] = None      # printed in front of amounts on documents
    rate: Optional[float] = None
    fbase: Optional[int] = None


@router.put("/api/currencies")
def save_currencies(rows: List[CurrencyIn]):
    """The whole list at once: it is a small grid the client edits in one go."""
    if not rows:
        raise HTTPException(400, "Keep at least one currency")
    bases = [r for r in rows if r.fbase]
    if len(bases) != 1:
        raise HTTPException(400, "Tick exactly one base currency")
    conn = get_conn()
    try:
        trk = audit.track(conn, "cur", key=["code"]).start()
        for r in rows:
            code = currency.to_iso(r.code)
            if not code:
                raise HTTPException(400, "A currency code is required")
            if not currency.ISO_RE.match(code):
                raise HTTPException(400, f"{r.code}: use the 3-letter ISO code (EUR, GBP, USD...) — "
                                         "the symbol goes in its own column")
            rate = 1.0 if r.fbase else float(r.rate or 0)
            if rate <= 0:
                raise HTTPException(400, f"{code}: the rate has to be above zero")
            conn.execute(
                "INSERT INTO cur (code, name, sym, rate, fbase, ddat) VALUES (?, ?, ?, ?, ?, datetime('now')) "
                "ON CONFLICT(code) DO UPDATE SET name = excluded.name, sym = excluded.sym, rate = excluded.rate, "
                "fbase = excluded.fbase, ddat = CASE WHEN cur.rate <> excluded.rate OR excluded.fbase = 1 "
                "THEN datetime('now') ELSE cur.ddat END",
                (code, (r.name or currency.KNOWN.get(code, (code,))[0]).strip(),
                 (r.sym or "").strip() or currency.KNOWN.get(code, (None, None))[1],
                 rate, 1 if r.fbase else 0))
        keep = [currency.to_iso(r.code) for r in rows]
        used = [c for (c,) in conn.execute(
            "SELECT cur FROM loc WHERE cur IS NOT NULL UNION SELECT cur FROM prc WHERE cur IS NOT NULL "
            "UNION SELECT cur FROM orh WHERE cur IS NOT NULL UNION SELECT cur FROM inh WHERE cur IS NOT NULL")
                if c not in keep]
        if used:
            raise HTTPException(400, f"{', '.join(used)} is still used (locations, suppliers or documents) — "
                                     "it cannot be removed")
        conn.execute(f"DELETE FROM cur WHERE code NOT IN ({','.join('?' * len(keep))})", keep)
        conn.commit()
        trk.done()
        return list_currencies()
    finally:
        conn.close()


def _rate_between(conn, src: str, dst: str):
    return currency.rate_between(conn, src, dst)


@router.get("/api/exchange-rate")
def exchange_rate(src: str, dst: str):
    """Pre-fills the exchange rate on transfers and receipts."""
    conn = get_conn()
    try:
        r = _rate_between(conn, (src or "").upper(), (dst or "").upper())
        return {"src": src, "dst": dst, "rate": r,
                "note": None if r is not None else "No rate set for one of these currencies"}
    finally:
        conn.close()


# Location types that hold our own stock and can be reordered for.
