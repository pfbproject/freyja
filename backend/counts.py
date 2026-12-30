"""Freyja — stock counts: legal inventory and quick counts.

One engine, two types (cnh.type):
  L  legal inventory — one or more whole locations, no part filter; or a
     rolling count (ABC levels / not counted for N days) so every part is
     counted at least once over the year. Locked once posted.
  Q  quick count — one or a few bins, or a few parts, to check.

The flow
  1. Create: pick the locations, the statuses, the sheets split. Every stock
     row selected becomes a line with its book qty taken NOW (the cut-off).
  2. Print the sheets (blind or with the book qty, by bin or by part number)
     and / or type the counts on screen. A part found that is not on a sheet
     is added to it ("+ Found part").
  3. Variances: counted - book. Over the tolerance -> recount (printable
     recount sheet). Every variance needs a reason.
  4. Post: the variances become movements linked to the count — AI (over),
     AO (short) at the average cost, and TR bin -> bin for a part short in one
     bin and over in another with reason Wrong bin. Each counted stock row
     gets its last counted date (stk.dcnt).

No freeze. The warehouse keeps working during the count; a line whose part
moved after its cut-off is flagged (hover says which movement, when). If the
count was taken after that movement, "Refresh book" takes the book qty again
at the current time for that line. Posting always applies counted - book to
today's stock, which is exactly "rebuild the stock at the cut-off from the
stock and the movements since".
"""
from datetime import date, datetime, timedelta, timezone
from typing import Dict, List, Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel
from core import begin_write

import tracking
import audit
import auth
import numbering
import units
from stock_moves import (TRANSIT, STATUSES, add_stock, avg_cost, change_status, remove_stock, resolve_sku,
                         _owner, _loc)

router = APIRouter()
_get_conn = None

COUNTABLE = tuple(s for s in STATUSES if s != TRANSIT)   # in transit is not physically here


def init(get_conn):
    global _get_conn
    _get_conn = get_conn


def conn_():
    return _get_conn()


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def cfg(conn, key, default=None):
    r = conn.execute("SELECT val FROM cfg WHERE key = ?", (key,)).fetchone()
    return r["val"] if r and r["val"] not in (None, "") else default


def sort_key(sort):
    """Sheet order, the way a person reads it: 'door' before 'FORGE'."""
    if sort == "BIN":
        return lambda r: ((r["bin"] or "").lower(), r["sku"].lower())
    return lambda r: (r["sku"].lower(), (r["bin"] or "").lower())


def local(utc: Optional[str]) -> str:
    """UTC 'YYYY-MM-DD HH:MM:SS' -> the server's local time, for printed documents."""
    if not utc:
        return ""
    d = datetime.strptime(utc, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc).astimezone()
    return d.strftime("%Y-%m-%d %H:%M")


def _num(v):
    try:
        return float(v) if v not in (None, "") else None
    except ValueError:
        return None


# ═════════════════════════════ Reading a count ═════════════════════════════

def counted(l):
    """Final counted qty of a line: the recount when there is one."""
    return l["cqt2"] if l["cqt2"] is not None else l["cqt1"]


def over_tolerance(h, bqty, cqty, val) -> bool:
    """Variance big enough to ask for a recount: over tolp % of the book qty,
    or over tolv in value. An empty tolerance is not used."""
    if cqty is None:
        return False
    var = abs(cqty - bqty)
    if var < 1e-9:
        return False
    if h["tolp"] is not None:
        if bqty <= 0 or var / bqty * 100 > h["tolp"] + 1e-9:
            return True
    if h["tolv"] is not None and var * (val or 0) > h["tolv"] + 1e-9:
        return True
    return False


def _header(conn, cnh_id):
    h = conn.execute(
        """SELECT h.*, t.name AS type_name, s.name AS stat_name, u.code AS cre_code, p.code AS post_code
           FROM cnh h LEFT JOIN cod t ON t.dom = 'cnh.type' AND t.code = h.type
           LEFT JOIN cod s ON s.dom = 'cnh.stat' AND s.code = h.stat
           LEFT JOIN usr u ON u.id = h.cre LEFT JOIN usr p ON p.id = h.upost
           WHERE h.id = ?""", (cnh_id,)).fetchone()
    if not h:
        raise HTTPException(404, f"Count {cnh_id} not found")
    return h


def _open(conn, cnh_id):
    h = _header(conn, cnh_id)
    if h["stat"] != "OPEN":
        raise HTTPException(400, f"Count {h['num']} is {h['stat'].lower()} — it cannot be changed any more")
    return h


def _moves_since(conn, h, lines):
    """Movements of the lines' parts at their locations since the earliest
    reference time, except the count's own postings:
    {(sku, loc): [(dcre, num, type, signed qty), ...]}. Each line then keeps
    the ones after its own reference time."""
    if not lines:
        return {}
    since = min(l["dref"] for l in lines)
    locs = sorted({l["loc"] for l in lines})
    skus = sorted({l["sku"] for l in lines})
    ql = ",".join("?" * len(locs))
    if len(skus) <= 500:
        part_sql, part_params = f"ml.sku IN ({','.join('?' * len(skus))})", skus
    else:                        # a big count: every part of the count
        part_sql, part_params = "ml.sku IN (SELECT sku FROM cnl WHERE cnh = ?)", [h["id"]]
    rows = conn.execute(
        f"""SELECT ml.sku, m.loc, m.dest, m.type, m.num, m.dcre, ml.qty
            FROM mvl ml JOIN mvh m ON m.id = ml.mvh
            WHERE m.dcre > ? AND ml.fcan = 0 AND (m.cnh IS NULL OR m.cnh <> ?)
              AND (m.loc IN ({ql}) OR m.dest IN ({ql})) AND {part_sql}
            ORDER BY m.dcre""", [since, h["id"], *locs, *locs, *part_params]).fetchall()
    out = {}
    for r in rows:
        sign = 1 if r["type"] in ("RS", "RC", "AI", "OB", "MR") else -1
        if r["type"] == "TR":
            if r["loc"] in locs:
                out.setdefault((r["sku"], r["loc"]), []).append((r["dcre"], r["num"], r["type"], -r["qty"]))
            if r["dest"] in locs:
                out.setdefault((r["sku"], r["dest"]), []).append((r["dcre"], r["num"], r["type"], r["qty"]))
        else:
            out.setdefault((r["sku"], r["loc"]), []).append((r["dcre"], r["num"], r["type"], sign * r["qty"]))
    return out


def _open_pos(conn, lines):
    """Open purchase order qty per (sku, loc): goods that may be on the shelf
    with the receipt not booked yet — the classic cause of a count surplus."""
    skus = sorted({l["sku"] for l in lines})
    if not skus:
        return {}
    out = {}
    for i in range(0, len(skus), 500):
        chunk = skus[i:i + 500]
        for r in conn.execute(
                f"SELECT sku, loc, SUM(qty_open) AS q, GROUP_CONCAT(DISTINCT po_num) AS pos FROM v_po_line "
                f"WHERE qty_open > 0 AND sku IN ({','.join('?' * len(chunk))}) GROUP BY sku, loc", chunk):
            out[(r["sku"], r["loc"])] = (r["q"], r["pos"])
    return out


def count_full(conn, cnh_id: int, sheet: Optional[int] = None, sku: Optional[str] = None):
    """The count with its sheets and lines, flags worked out. sku: only that
    part's lines (what a screen needs back after one line changed — the flags
    of a line only ever depend on the lines of the same part)."""
    h = _header(conn, cnh_id)
    sheets = [dict(r) for r in conn.execute(
        """SELECT s.id, s.sht, s.loc, s.team, s.dprt, l.full AS loc_full, l.name AS loc_name, l.cur,
                  (SELECT COUNT(*) FROM cnl WHERE cns = s.id) AS nlines,
                  (SELECT COUNT(*) FROM cnl WHERE cns = s.id AND (cqt1 IS NOT NULL OR cqt2 IS NOT NULL)) AS ndone,
                  (SELECT MIN(COALESCE(bin, '')) FROM cnl WHERE cns = s.id) AS bfrom,
                  (SELECT MAX(COALESCE(bin, '')) FROM cnl WHERE cns = s.id) AS bto
           FROM cns s JOIN loc l ON l.id = s.loc WHERE s.cnh = ? ORDER BY s.sht""", (cnh_id,))]
    order = ("COALESCE(c.bin, '') COLLATE NOCASE, c.sku COLLATE NOCASE" if h["sort"] == "BIN"
             else "c.sku COLLATE NOCASE, COALESCE(c.bin, '') COLLATE NOCASE")
    sql = f"""SELECT c.*, s.sht, p.name, p.uni, p.lvl, l.full AS loc_full, l.cur, o.code AS own_code,
                     r.name AS rsn_name, m.num AS mv_num, u.code AS ucnt_code,
                     (SELECT qty FROM stk k WHERE k.sku = c.sku AND k.own = c.own AND k.loc = c.loc
                        AND k.bin IS c.bin AND k.sts = c.sts ORDER BY k.id LIMIT 1) AS qnow
              FROM cnl c JOIN cns s ON s.id = c.cns JOIN par p ON p.sku = c.sku JOIN loc l ON l.id = c.loc
              JOIN trd o ON o.id = c.own
              LEFT JOIN cod r ON r.dom = 'cnl.rsn' AND r.code = c.rsn
              LEFT JOIN mvl ml ON ml.id = c.mvl LEFT JOIN mvh m ON m.id = ml.mvh
              LEFT JOIN usr u ON u.id = c.ucnt
              WHERE c.cnh = ?"""
    params = [cnh_id]
    if sheet:
        sql += " AND s.sht = ?"; params.append(sheet)
    if sku:
        sql += " AND c.sku = ?"; params.append(sku)
    raw = conn.execute(sql + f" ORDER BY s.sht, {order}", params).fetchall()
    moves = _moves_since(conn, h, raw) if h["stat"] == "OPEN" else {}
    pos = _open_pos(conn, raw) if h["stat"] == "OPEN" else {}

    lines, tot = [], {"lines": 0, "done": 0, "recount": 0, "noreason": 0, "moved": 0,
                      "var_plus": 0.0, "var_minus": 0.0}
    # Short in one bin and over in another, same part / owner / location / status:
    # most likely a wrong bin.
    short, over = set(), set()
    for l in raw:
        c = counted(l)
        if c is None:
            continue
        k = (l["sku"], l["own"], l["loc"], l["sts"])
        if c < l["bqty"] - 1e-9:
            short.add(k)
        elif c > l["bqty"] + 1e-9:
            over.add(k)
    for l in raw:
        d = dict(l)
        c = counted(l)
        d["cqty"] = c
        d["var"] = round(c - l["bqty"], units.QDEC) if c is not None else None
        d["vval"] = round(d["var"] * (l["val"] or 0), 2) if c is not None else None
        d["frecount"] = int(l["cqt2"] is None and over_tolerance(h, l["bqty"], l["cqt1"], l["val"]))
        k = (l["sku"], l["own"], l["loc"], l["sts"])
        d["fwb"] = int(d["var"] not in (None, 0) and k in short and k in over)
        mv = [m for m in moves.get((l["sku"], l["loc"]), []) if m[0] > l["dref"]]
        d["moved"] = [{"dcre": m[0], "num": m[1], "type": m[2], "qty": m[3]} for m in mv]
        po = pos.get((l["sku"], l["loc"]))
        d["open_po"] = {"qty": po[0], "pos": po[1]} if po else None
        lines.append(d)
        tot["lines"] += 1
        if c is not None:
            tot["done"] += 1
            if d["var"] > 0:
                tot["var_plus"] += d["vval"]
            elif d["var"] < 0:
                tot["var_minus"] += d["vval"]
            if d["var"] and not l["rsn"]:
                tot["noreason"] += 1
        tot["recount"] += d["frecount"]
        tot["moved"] += 1 if mv else 0
    tot["var_plus"] = round(tot["var_plus"], 2)
    tot["var_minus"] = round(tot["var_minus"], 2)
    out = dict(h)
    out["sheets"] = sheets
    out["lines"] = lines
    out["totals"] = tot
    return out


# ═════════════════════════════ Creating a count ═════════════════════════════

class CountIn(BaseModel):
    type: str                               # L legal · Q quick
    loc_ids: List[int]
    sts: Optional[List[str]] = None         # statuses counted; default from the settings
    levels: Optional[List[str]] = None      # L rolling: ABC levels (empty = all)
    days: Optional[int] = None              # L rolling: only rows not counted for N days
    bins: Optional[List[str]] = None        # Q: these bins
    skus: Optional[List[str]] = None        # Q: these parts
    split: str = "LOC"                      # LOC one sheet per location · BIN one per bin · N every N lines
    nlines: Optional[int] = None            # split N: lines per sheet (default from the settings)
    fbook: Optional[bool] = None            # print the book qty; default from the settings per type
    fzero: Optional[bool] = None            # include lines at 0; default from the settings per type
    sort: Optional[str] = None              # BIN / SKU
    tolp: Optional[float] = None
    tolv: Optional[float] = None
    note: Optional[str] = None


@router.post("/api/counts", status_code=201)
def create_count(body: CountIn, request: Request):
    typ = (body.type or "").upper()
    if typ not in ("L", "Q"):
        raise HTTPException(400, "Type must be L (legal inventory) or Q (quick count)")
    if not body.loc_ids:
        raise HTTPException(400, "Pick at least one location")
    split = (body.split or "LOC").upper()
    if split not in ("LOC", "BIN", "N"):
        raise HTTPException(400, "Split must be LOC, BIN or N")
    conn = begin_write(conn_())
    try:
        locs = []
        for lid in dict.fromkeys(body.loc_ids):
            l = _loc(conn, lid)
            auth.check_loc(request, l["id"], l["full"])
            locs.append(l)
        sts = [s.strip().upper() for s in (body.sts or cfg(conn, "cnt.sts", "OK,DM,QT,BL").split(",")) if s.strip()]
        bad = [s for s in sts if s not in COUNTABLE]
        if bad or not sts:
            raise HTTPException(400, f"Statuses counted: any of {', '.join(COUNTABLE)} (in transit is not counted)")
        levels = [v.strip().upper() for v in (body.levels or []) if v.strip()]
        bins = [b.strip() for b in (body.bins or []) if b.strip()]
        skus = []
        for s in body.skus or []:
            if not s.strip():
                continue
            r = resolve_sku(conn, s)
            if not r:
                raise HTTPException(404, f"Part {s.strip()} not found")
            skus.append(r)
        if typ == "Q" and not bins and not skus:
            raise HTTPException(400, "A quick count needs bins or parts to count")
        if typ == "L" and (bins or skus):
            raise HTTPException(400, "A legal count takes whole locations — no bin or part filter "
                                     "(use ABC levels / not counted for N days for a rolling count)")
        sort = (body.sort or cfg(conn, "cnt.sort", "BIN")).upper()
        if sort not in ("BIN", "SKU"):
            raise HTTPException(400, "Sort must be BIN or SKU")
        fbook = body.fbook if body.fbook is not None else cfg(conn, f"cnt.book.{typ}", "0") == "1"
        fzero = body.fzero if body.fzero is not None else cfg(conn, f"cnt.zero.{typ}", "1" if typ == "Q" else "0") == "1"
        tolp = body.tolp if body.tolp is not None else _num(cfg(conn, "cnt.tolp"))
        tolv = body.tolv if body.tolv is not None else _num(cfg(conn, "cnt.tolv"))
        nlines = body.nlines or int(cfg(conn, "cnt.lines", "40"))
        if nlines < 1:
            raise HTTPException(400, "Lines per sheet: at least 1")
        cut = now()

        # Words for the list / the print: what this count covers.
        flt = []
        if levels:
            flt.append("ABC " + ",".join(levels))
        if body.days:
            flt.append(f"not counted for {body.days} days")
        if bins:
            flt.append("bins " + ", ".join(bins))
        if skus:
            flt.append("parts " + ", ".join(skus[:10]) + (" ..." if len(skus) > 10 else ""))
        if fzero:
            flt.append("lines at 0 included")

        # The stock rows to count, per location.
        rows_by_loc = {}
        for l in locs:
            sql = ("SELECT k.sku, k.own, k.loc, k.bin, k.sts, k.qty FROM stk k JOIN par p ON p.sku = k.sku "
                   f"WHERE k.loc = ? AND k.sts IN ({','.join('?' * len(sts))})")
            params = [l["id"], *sts]
            if skus:
                sql += f" AND k.sku IN ({','.join('?' * len(skus))})"; params += skus
            if bins:
                sql += f" AND k.bin IN ({','.join('?' * len(bins))})"; params += bins
            if levels:
                sql += f" AND UPPER(COALESCE(p.lvl, '')) IN ({','.join('?' * len(levels))})"; params += levels
            if body.days:
                limit = (date.today() - timedelta(days=body.days)).isoformat()
                sql += " AND (k.dcnt IS NULL OR k.dcnt < ?)"; params.append(limit)
            rows = [dict(r) for r in conn.execute(sql, params)]
            # Merge duplicate stock rows (same part / owner / bin / status) into one line.
            merged = {}
            for r in rows:
                k = (r["sku"], r["own"], r["bin"], r["sts"])
                if k in merged:
                    merged[k]["qty"] += r["qty"]
                else:
                    merged[k] = r
            # Lines at 0 (a bin emptied, a part asked for with no stock here):
            # only when the count asks for them.
            rows = [r for r in merged.values() if fzero or r["qty"] > 0]
            own = _owner(conn, None, l) if "O" in (l["role"] or "") else None
            if fzero and skus and not bins and own:
                for s_ in skus:
                    if not any(r["sku"] == s_ for r in rows):
                        rows.append({"sku": s_, "own": own["id"], "loc": l["id"], "bin": None, "sts": "OK", "qty": 0})
            if rows:
                rows_by_loc[l["id"]] = rows
        # Safety: a part asked for by name never disappears from the count. With
        # no stock in any of the locations, it gets one empty line in the first
        # own location, so somebody looks for it.
        if skus and not bins and not fzero:
            have = {r["sku"] for rows in rows_by_loc.values() for r in rows}
            first = next((l for l in locs if "O" in (l["role"] or "")), None)
            if first:
                own = _owner(conn, None, first)
                for s_ in skus:
                    if s_ not in have:
                        rows_by_loc.setdefault(first["id"], []).append(
                            {"sku": s_, "own": own["id"], "loc": first["id"], "bin": None, "sts": "OK", "qty": 0})
        if not rows_by_loc:
            raise HTTPException(400, "Nothing to count: no stock matches this selection")

        c = conn.execute("INSERT INTO cnh (num, type, dcut, sts, fbook, fzero, sort, tolp, tolv, flt, note, cre) "
                         "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                         (numbering.next_number(conn, "IC"), typ, cut, ",".join(sts), int(bool(fbook)), int(bool(fzero)), sort,
                          tolp, tolv, " · ".join(flt) or None, (body.note or "").strip() or None,
                          auth.me_id(request)))
        cnh_id = c.lastrowid
        sht, line = 0, 0
        key = sort_key(sort)
        for l in locs:
            rows = sorted(rows_by_loc.get(l["id"], []), key=key)
            if not rows:
                continue
            # Split into sheets: one per location, one per bin, or every N lines.
            groups = []
            if split == "LOC":
                groups = [rows]
            elif split == "BIN":
                for r in sorted(rows, key=sort_key("BIN")):
                    if groups and (groups[-1][0]["bin"] or "") == (r["bin"] or ""):
                        groups[-1].append(r)
                    else:
                        groups.append([r])
                groups = [sorted(g, key=key) for g in groups]
            else:
                groups = [rows[i:i + nlines] for i in range(0, len(rows), nlines)]
            for g in groups:
                sht += 1
                cns_id = conn.execute("INSERT INTO cns (cnh, sht, loc) VALUES (?, ?, ?)",
                                      (cnh_id, sht, l["id"])).lastrowid
                for r in g:
                    line += 1
                    _, val = avg_cost(conn, r["sku"], r["own"], r["loc"])
                    conn.execute("INSERT INTO cnl (cnh, cns, line, sku, own, loc, bin, sts, bqty, val, dref) "
                                 "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                                 (cnh_id, cns_id, line, r["sku"], r["own"], r["loc"], r["bin"], r["sts"],
                                  round(r["qty"], units.QDEC), val, cut))
        conn.commit()
        return count_full(conn, cnh_id)
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


# ═════════════════════════════ Listing / reading ═════════════════════════════

@router.get("/api/counts")
def list_counts(stat: Optional[str] = None, limit: int = 100):
    conn = conn_()
    try:
        sql = """SELECT h.id, h.num, h.type, h.stat, h.dcut, h.dpost, h.flt, h.note, t.name AS type_name,
                        u.code AS cre_code,
                        (SELECT GROUP_CONCAT(full, ', ') FROM (SELECT DISTINCT l.full FROM cns s
                           JOIN loc l ON l.id = s.loc WHERE s.cnh = h.id ORDER BY l.full)) AS locs,
                        (SELECT COUNT(*) FROM cns WHERE cnh = h.id) AS nsheets,
                        (SELECT COUNT(*) FROM cnl WHERE cnh = h.id) AS nlines,
                        (SELECT COUNT(*) FROM cnl WHERE cnh = h.id AND (cqt1 IS NOT NULL OR cqt2 IS NOT NULL)) AS ndone,
                        (SELECT ROUND(SUM((COALESCE(cqt2, cqt1) - bqty) * COALESCE(val, 0)), 2) FROM cnl
                           WHERE cnh = h.id AND COALESCE(cqt2, cqt1) IS NOT NULL) AS vnet
                 FROM cnh h LEFT JOIN cod t ON t.dom = 'cnh.type' AND t.code = h.type
                 LEFT JOIN usr u ON u.id = h.cre"""
        params = []
        if stat:
            sql += " WHERE h.stat = ?"; params.append(stat.upper())
        sql += " ORDER BY h.id DESC LIMIT ?"; params.append(limit)
        return [dict(r) for r in conn.execute(sql, params)]
    finally:
        conn.close()


@router.get("/api/counts/coverage")
def coverage(days: int = 365):
    """Rolling legal count: how much of the stock of each location has been
    counted in the last N days (a year by default), by ABC level."""
    conn = conn_()
    try:
        since = (date.today() - timedelta(days=days)).isoformat()
        rows = conn.execute(
            """SELECT l.id AS loc_id, l.full AS loc_full, l.name AS loc_name, COALESCE(p.lvl, '-') AS lvl,
                      COUNT(*) AS nrows,
                      SUM(CASE WHEN k.dcnt >= ? THEN 1 ELSE 0 END) AS ncounted,
                      ROUND(SUM(k.qty * k.val), 2) AS value,
                      ROUND(SUM(CASE WHEN k.dcnt >= ? THEN k.qty * k.val ELSE 0 END), 2) AS vcounted,
                      MIN(k.dcnt) AS oldest
               FROM stk k JOIN loc l ON l.id = k.loc JOIN par p ON p.sku = k.sku
               WHERE k.qty > 0 AND k.sts <> 'IT'
               GROUP BY l.id, COALESCE(p.lvl, '-') ORDER BY l.full, lvl""", (since, since)).fetchall()
        return {"since": since, "rows": [dict(r) for r in rows]}
    finally:
        conn.close()


@router.get("/api/counts/locations")
def count_locations(request: Request):
    """Locations for a new count, with what they hold. The screen offers the
    own companies' locations with stock first; the rest (stock at customers /
    suppliers, empty locations) behind "+ Other locations"."""
    conn = conn_()
    try:
        rows = conn.execute(
            """SELECT l.id, l.full, l.name, l.type, t.code AS trd_code, t.name AS trd_name,
                      CASE WHEN instr(t.role, 'O') > 0 THEN 1 ELSE 0 END AS fown,
                      (SELECT COUNT(*) FROM stk k WHERE k.loc = l.id AND k.qty > 0 AND k.sts <> 'IT') AS nrows,
                      (SELECT COUNT(DISTINCT k.sku) FROM stk k WHERE k.loc = l.id AND k.qty > 0 AND k.sts <> 'IT') AS nparts
               FROM loc l JOIN trd t ON t.id = l.trd
               ORDER BY fown DESC, nrows = 0, l.full""").fetchall()
        ok = auth.allowed_locs(auth.user_of(request))
        return [dict(r) for r in rows if ok is None or r["id"] in ok]
    finally:
        conn.close()


@router.get("/api/counts/candidates")
def count_candidates(loc_ids: str, kind: str = "part", sts: Optional[str] = None):
    """What can be picked for a quick count in these locations: the parts with
    stock (kind=part) or the bins holding stock (kind=bin)."""
    conn = conn_()
    try:
        ids = [int(x) for x in loc_ids.split(",") if x.strip().isdigit()]
        if not ids:
            return []
        stl = [x.strip().upper() for x in (sts or "OK,DM,QT,BL").split(",") if x.strip()]
        ql, qs = ",".join("?" * len(ids)), ",".join("?" * len(stl))
        if kind == "bin":
            rows = conn.execute(
                f"""SELECT COALESCE(k.bin, '') AS bin, l.full AS loc_full, COUNT(DISTINCT k.sku) AS nparts,
                           ROUND(SUM(k.qty), 3) AS qty
                    FROM stk k JOIN loc l ON l.id = k.loc
                    WHERE k.loc IN ({ql}) AND k.sts IN ({qs}) AND k.qty > 0
                    GROUP BY COALESCE(k.bin, ''), l.full ORDER BY COALESCE(k.bin, '') COLLATE NOCASE, l.full""",
                [*ids, *stl]).fetchall()
        else:
            rows = conn.execute(
                f"""SELECT k.sku, p.name, p.brd, p.lvl, p.uni, ROUND(SUM(k.qty), 3) AS qty,
                           GROUP_CONCAT(DISTINCT COALESCE(k.bin, '-')) AS bins, MAX(k.dcnt) AS dcnt
                    FROM stk k JOIN par p ON p.sku = k.sku
                    WHERE k.loc IN ({ql}) AND k.sts IN ({qs}) AND k.qty > 0
                    GROUP BY k.sku ORDER BY k.sku COLLATE NOCASE""", [*ids, *stl]).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


@router.get("/api/counts/{cnh_id}")
def get_count(cnh_id: int, sheet: Optional[int] = None):
    conn = conn_()
    try:
        return count_full(conn, cnh_id, sheet)
    finally:
        conn.close()


# ═════════════════════════════ Entering counts ═════════════════════════════

class LineIn(BaseModel):
    cqt1: Optional[float] = None
    cqt2: Optional[float] = None
    rsn: Optional[str] = None
    val: Optional[float] = None
    clear: Optional[List[str]] = None       # fields to empty: cqt1, cqt2, rsn


def _check_qty(conn, sku, v, what):
    if v is None:
        return None
    v = round(v, 2)
    if v < 0:
        raise HTTPException(400, f"{what}: a counted qty cannot be negative")
    if v > 0:
        units.check_qty(conn, sku, v, what)
    return v


@router.patch("/api/counts/{cnh_id}/lines/{line_id}")
def update_line(cnh_id: int, line_id: int, body: LineIn, request: Request):
    conn = begin_write(conn_())
    try:
        _open(conn, cnh_id)
        l = conn.execute("SELECT * FROM cnl WHERE id = ? AND cnh = ?", (line_id, cnh_id)).fetchone()
        if not l:
            raise HTTPException(404, "Line not found")
        auth.check_loc(request, l["loc"])
        trk = audit.track(conn, "cnl", "id = ?", (line_id,), first=False).start()
        sets, vals = [], []
        what = f"Line {l['line']} ({l['sku']})"
        clear = set(body.clear or [])
        if body.cqt1 is not None or "cqt1" in clear:
            sets.append("cqt1 = ?"); vals.append(None if "cqt1" in clear else _check_qty(conn, l["sku"], body.cqt1, what))
        if body.cqt2 is not None or "cqt2" in clear:
            if "cqt2" not in clear and l["cqt1"] is None and body.cqt1 is None:
                raise HTTPException(400, f"{what}: enter the first count before a recount")
            sets.append("cqt2 = ?"); vals.append(None if "cqt2" in clear else _check_qty(conn, l["sku"], body.cqt2, what))
        if body.rsn is not None or "rsn" in clear:
            rsn = None if "rsn" in clear else (body.rsn or "").strip().upper() or None
            if rsn and not conn.execute("SELECT 1 FROM cod WHERE dom = 'cnl.rsn' AND code = ? AND fact = 1",
                                        (rsn,)).fetchone():
                raise HTTPException(400, f"Unknown variance reason {rsn}")
            sets.append("rsn = ?"); vals.append(rsn)
        if body.val is not None:
            if body.val < 0:
                raise HTTPException(400, "A unit cost cannot be negative")
            sets.append("val = ?"); vals.append(body.val)
        if any(s.startswith("cqt") for s in sets):
            sets += ["dcnt = ?", "ucnt = ?"]; vals += [now(), auth.me_id(request)]
        if sets:
            conn.execute(f"UPDATE cnl SET {', '.join(sets)} WHERE id = ?", (*vals, line_id))
        conn.commit()
        trk.done()
        return [x for x in count_full(conn, cnh_id, sku=l["sku"])["lines"] if x["id"] == line_id][0]
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


@router.post("/api/counts/{cnh_id}/lines/{line_id}/refresh")
def refresh_line(cnh_id: int, line_id: int, request: Request):
    """The part moved after the cut-off and the count was taken after that
    movement: take the book qty (and cost) again, now."""
    conn = begin_write(conn_())
    try:
        _open(conn, cnh_id)
        l = conn.execute("SELECT * FROM cnl WHERE id = ? AND cnh = ?", (line_id, cnh_id)).fetchone()
        if not l:
            raise HTTPException(404, "Line not found")
        _refresh(conn, l)
        conn.commit()
        return [x for x in count_full(conn, cnh_id, sku=l["sku"])["lines"] if x["id"] == line_id][0]
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _refresh(conn, l):
    q = conn.execute("SELECT COALESCE(SUM(qty), 0) FROM stk WHERE sku = ? AND own = ? AND loc = ? AND bin IS ? "
                     "AND sts = ?", (l["sku"], l["own"], l["loc"], l["bin"], l["sts"])).fetchone()[0]
    _, val = avg_cost(conn, l["sku"], l["own"], l["loc"])
    conn.execute("UPDATE cnl SET bqty = ?, val = COALESCE(?, val), dref = ? WHERE id = ?",
                 (round(q, units.QDEC), val, now(), l["id"]))


class SheetIn(BaseModel):
    team: Optional[str] = None


@router.patch("/api/counts/{cnh_id}/sheets/{sht}")
def update_sheet(cnh_id: int, sht: int, body: SheetIn):
    conn = begin_write(conn_())
    try:
        _open(conn, cnh_id)
        trk = audit.track(conn, "cns", "cnh = ? AND sht = ?", (cnh_id, sht)).start()
        c = conn.execute("UPDATE cns SET team = ? WHERE cnh = ? AND sht = ?",
                         ((body.team or "").strip() or None, cnh_id, sht))
        if not c.rowcount:
            raise HTTPException(404, "Sheet not found")
        conn.commit()
        trk.done()
        return {"ok": True}
    finally:
        conn.close()


class FoundIn(BaseModel):
    sku: str
    qty: float
    bin: Optional[str] = None
    sts: Optional[str] = None
    val: Optional[float] = None
    own: Optional[str] = None       # owner code, when the location is not an own company's


@router.post("/api/counts/{cnh_id}/sheets/{sht}/lines", status_code=201)
def add_found(cnh_id: int, sht: int, body: FoundIn, request: Request):
    """A part found where the sheet did not expect it: added to that sheet,
    with its book qty taken now (0 when the system has none there)."""
    conn = begin_write(conn_())
    try:
        h = _open(conn, cnh_id)
        s = conn.execute("SELECT * FROM cns WHERE cnh = ? AND sht = ?", (cnh_id, sht)).fetchone()
        if not s:
            raise HTTPException(404, "Sheet not found")
        loc = _loc(conn, s["loc"])
        auth.check_loc(request, loc["id"], loc["full"])
        own = _owner(conn, body.own, loc)
        sku = resolve_sku(conn, body.sku)
        if not sku:
            raise HTTPException(404, f"Part {body.sku.strip()} not found")
        sts = (body.sts or "OK").strip().upper()
        if sts not in h["sts"].split(","):
            raise HTTPException(400, f"This count covers the statuses {h['sts']} only")
        bin_ = (body.bin or "").strip() or None
        qty = _check_qty(conn, sku, body.qty, sku)
        dup = conn.execute("SELECT c.line, s.sht FROM cnl c JOIN cns s ON s.id = c.cns WHERE c.cnh = ? AND c.sku = ? "
                           "AND c.own = ? AND c.loc = ? AND c.bin IS ? AND c.sts = ?",
                           (cnh_id, sku, own["id"], loc["id"], bin_, sts)).fetchone()
        if dup:
            raise HTTPException(409, f"{sku} in bin {bin_ or '(no bin)'} is already on sheet {dup['sht']}, "
                                     f"line {dup['line']}")
        q, val = avg_cost(conn, sku, own["id"], loc["id"])
        if val is None:
            val = body.val
        bq = conn.execute("SELECT COALESCE(SUM(qty), 0) FROM stk WHERE sku = ? AND own = ? AND loc = ? AND bin IS ? "
                          "AND sts = ?", (sku, own["id"], loc["id"], bin_, sts)).fetchone()[0]
        line = conn.execute("SELECT COALESCE(MAX(line), 0) + 1 FROM cnl WHERE cnh = ?", (cnh_id,)).fetchone()[0]
        t = now()
        lid = conn.execute(
            "INSERT INTO cnl (cnh, cns, line, sku, own, loc, bin, sts, bqty, val, dref, cqt1, dcnt, ucnt, fadd) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)",
            (cnh_id, s["id"], line, sku, own["id"], loc["id"], bin_, sts, round(bq, 2), val, t, qty, t,
             auth.me_id(request))).lastrowid
        conn.commit()
        return [x for x in count_full(conn, cnh_id, sku=sku)["lines"] if x["id"] == lid][0]
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


@router.delete("/api/counts/{cnh_id}/lines/{line_id}")
def delete_found(cnh_id: int, line_id: int):
    """Only a found part added by mistake can be taken off a sheet."""
    conn = begin_write(conn_())
    try:
        _open(conn, cnh_id)
        l = conn.execute("SELECT fadd FROM cnl WHERE id = ? AND cnh = ?", (line_id, cnh_id)).fetchone()
        if not l:
            raise HTTPException(404, "Line not found")
        trk = audit.track(conn, "cnl", "id = ?", (line_id,)).start()
        if not l["fadd"]:
            raise HTTPException(400, "Only a found part added during the count can be removed — "
                                     "count 0 for a line that is not there")
        conn.execute("DELETE FROM cnl WHERE id = ?", (line_id,))
        conn.commit()
        trk.done()
        return {"ok": True}
    finally:
        conn.close()


class ActionIn(BaseModel):
    action: str                     # fill · refresh-moved · post · cancel
    reason: Optional[str] = None    # cancel: why


@router.post("/api/counts/{cnh_id}/action")
def count_action(cnh_id: int, body: ActionIn, request: Request):
    a = (body.action or "").lower()
    conn = begin_write(conn_())
    try:
        h = _open(conn, cnh_id)
        trk = audit.track(conn, "cnh", "id = ?", (cnh_id,)).start()
        if a == "fill":
            # Testing only: every line not counted yet gets its book qty.
            auth.require(request, "CNT", 9, "Filling every line with the book qty")
            conn.execute("UPDATE cnl SET cqt1 = bqty, dcnt = ?, ucnt = ? WHERE cnh = ? AND cqt1 IS NULL AND cqt2 IS NULL",
                         (now(), auth.me_id(request), cnh_id))
        elif a == "refresh-moved":
            full = count_full(conn, cnh_id)
            for l in full["lines"]:
                if l["moved"]:
                    _refresh(conn, l)
        elif a == "cancel":
            auth.require(request, "CNT", int(cfg(conn, "cnt.post", "3")), "Cancelling a count")
            note = ((h["note"] or "") + f"\nCancelled: {body.reason}".rstrip(": ")).strip() if body.reason else h["note"]
            conn.execute("UPDATE cnh SET stat = 'CANCELLED', dpost = ?, upost = ?, note = ? WHERE id = ?",
                         (now(), auth.me_id(request), note, cnh_id))
        elif a == "post":
            auth.require(request, "CNT", int(cfg(conn, "cnt.post", "3")), "Posting a count")
            _post(conn, h, request)
        else:
            raise HTTPException(400, "Action must be fill, refresh-moved, post or cancel")
        conn.commit()
        trk.done()
        return count_full(conn, cnh_id)
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


# ═════════════════════════════ Posting ═════════════════════════════

def _post(conn, h, request):
    full = count_full(conn, h["id"])
    lines = full["lines"]
    problems = []
    for l in lines:
        w = f"Sheet {l['sht']} line {l['line']} ({l['sku']}, bin {l['bin'] or '-'})"
        if l["cqty"] is None:
            problems.append(f"{w}: not counted")
        elif l["frecount"]:
            problems.append(f"{w}: over the tolerance — recount it")
        elif l["var"] and not l["rsn"]:
            problems.append(f"{w}: variance {l['var']:+g} needs a reason")
        elif l["var"] and l["var"] > 0 and l["val"] is None and l["rsn"] != "WB":
            problems.append(f"{w}: no cost for this part here — enter a unit cost")
    if problems:
        more = f" (and {len(problems) - 8} more)" if len(problems) > 8 else ""
        raise HTTPException(400, "Cannot post yet: " + "; ".join(problems[:8]) + more)

    today = date.today().isoformat()
    me = auth.me_id(request)
    note = f"Stock count {h['num']}"
    docs = {}           # (type, own, loc) -> [mvh_id, next line]

    def doc(typ, own, loc):
        k = (typ, own, loc)
        if k not in docs:
            mid = conn.execute("INSERT INTO mvh (num, type, trd, loc, dest, ddoc, note, cre, cnh) "
                               "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                               (numbering.next_number(conn, typ), typ, own, loc, loc if typ == "TR" else None,
                                today, note, me, h["id"])).lastrowid
            docs[k] = [mid, 0]
        docs[k][1] += 1
        return docs[k]

    def mvline(typ, own, loc, sku, qty, unit, bin_, bin2, sts):
        d = doc(typ, own, loc)
        mid = conn.execute(
            "INSERT INTO mvl (mvh, line, sku, qty, val, bin, bin2, sts) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (d[0], d[1], sku, qty, round(unit or 0, 6), bin_, bin2, None if sts == "OK" else sts)).lastrowid
        tracking.record(conn, mid)            # a count finds pieces without their numbers: worked out
        return mid

    # Wrong bin: pair the shortages with the surpluses of the same part /
    # owner / location / status, as bin -> bin transfers.
    wb = {}
    for l in lines:
        if l["var"] and l["rsn"] == "WB":
            wb.setdefault((l["sku"], l["own"], l["loc"], l["sts"]), []).append(l)
    left = {l["id"]: l["var"] for l in lines}
    for (sku, own, loc, sts), group in wb.items():
        shorts = [l for l in group if l["var"] < 0]
        overs = [l for l in group if l["var"] > 0]
        for s in shorts:
            for o in overs:
                q = round(min(-left[s["id"]], left[o["id"]]), units.QDEC)
                if q <= 0:
                    continue
                w = f"{sku} bin {s['bin'] or '-'} -> {o['bin'] or '-'}"
                unit, _ = change_status(conn, sku, own, loc, q, sts, s["bin"], sts, o["bin"], today, w)
                mid = mvline("TR", own, loc, sku, q, unit, s["bin"], o["bin"], sts)
                conn.execute("UPDATE cnl SET mvl = ? WHERE id IN (?, ?)", (mid, s["id"], o["id"]))
                left[s["id"]] = round(left[s["id"]] + q, units.QDEC)
                left[o["id"]] = round(left[o["id"]] - q, units.QDEC)

    # Everything else: adjustments in / out at the average cost.
    for l in lines:
        q = left[l["id"]]
        if abs(q) < 1e-9:
            continue
        w = f"Sheet {l['sht']} line {l['line']} ({l['sku']})"
        if q > 0:
            _, current = avg_cost(conn, l["sku"], l["own"], l["loc"])
            unit = current if current is not None else l["val"]
            if unit is None:
                raise HTTPException(400, f"{w}: no cost for this part here — enter a unit cost")
            add_stock(conn, l["sku"], l["own"], l["loc"], q, unit, l["bin"], today, l["sts"])
            mid = mvline("AI", l["own"], l["loc"], l["sku"], q, unit, l["bin"], None, l["sts"])
        else:
            try:
                unit = remove_stock(conn, l["sku"], l["own"], l["loc"], -q, l["bin"], today, w, l["sts"])
            except HTTPException as e:
                raise HTTPException(400, f"{e.detail} now — the part moved since it was counted: "
                                         "refresh its book qty and check the count")
            mid = mvline("AO", l["own"], l["loc"], l["sku"], -q, unit, l["bin"], None, l["sts"])
        conn.execute("UPDATE cnl SET mvl = ? WHERE id = ?", (mid, l["id"]))

    # Last counted date on every stock row the count covered.
    for l in lines:
        conn.execute("UPDATE stk SET dcnt = ? WHERE sku = ? AND own = ? AND loc = ? AND bin IS ? AND sts = ?",
                     (now(), l["sku"], l["own"], l["loc"], l["bin"], l["sts"]))
    conn.execute("UPDATE cnh SET stat = 'POSTED', dpost = ?, upost = ? WHERE id = ?", (now(), me, h["id"]))


# ═════════════════════════════ Count sheets (print) ═════════════════════════════

@router.get("/print/count/{cnh_id}")
def print_count(cnh_id: int, sheet: Optional[int] = None, recount: int = 0,
                book: Optional[int] = None, sort: Optional[str] = None, blank: int = 8):
    """The count sheets, one page per sheet: bin, part, description, status,
    unit, book qty (or not: blind), a box to write the count, and empty lines
    at the end for parts found that are not on the sheet. recount=1 prints only
    the lines waiting for a recount, without the first count (still blind)."""
    import printing
    e = printing.e
    conn = conn_()
    try:
        full = count_full(conn, cnh_id, sheet)
        show_book = bool(full["fbook"] if book is None else book)
        sort = (sort or full["sort"]).upper()
        if full["stat"] == "OPEN" and not recount:
            t = now()
            if sheet:
                conn.execute("UPDATE cns SET dprt = ? WHERE cnh = ? AND sht = ? AND dprt IS NULL", (t, cnh_id, sheet))
            else:
                conn.execute("UPDATE cns SET dprt = ? WHERE cnh = ? AND dprt IS NULL", (t, cnh_id))
            conn.commit()
    finally:
        conn.close()
    posted = full["stat"] == "POSTED"
    sts_name = {"OK": "", "DM": "Damaged", "QT": "Quarantine", "BL": "Blocked"}
    key = sort_key(sort)
    pages = []
    for s in full["sheets"]:
        if sheet and s["sht"] != sheet:
            continue
        lines = sorted([l for l in full["lines"] if l["sht"] == s["sht"] and (not recount or l["frecount"])], key=key)
        if recount and not lines:
            continue
        head = ("<th>#</th><th>Bin</th><th>Part number</th><th>Description</th><th>Status</th><th>Unit</th>"
                + ("<th class=n>Book</th>" if show_book or posted else "")
                + ("<th class=n>Counted</th><th class=n>Variance</th><th>Reason</th>" if posted
                   else f"<th style='width:18%'>{'Recount' if recount else 'Counted'}</th>"))
        rows = ""
        for l in lines:
            rows += (f"<tr><td>{l['line']}</td><td><b>{e(l['bin'] or '')}</b></td><td><b>{e(l['sku'])}</b></td>"
                     f"<td>{e(l['name'])}</td><td>{e(sts_name.get(l['sts'], l['sts']))}</td><td>{e(l['uni'] or '')}</td>"
                     + (f"<td class=n>{l['bqty']:g}</td>" if show_book or posted else "")
                     + (f"<td class=n>{'' if l['cqty'] is None else format(l['cqty'], 'g')}</td>"
                        f"<td class=n>{'' if not l['var'] else format(l['var'], '+g')}</td><td>{e(l['rsn_name'] or '')}</td>"
                        if posted else "<td></td>") + "</tr>")
        if not posted:
            ncol = 7 + (1 if show_book else 0)
            rows += (f"<tr><td colspan={ncol} style='background:#eef3f7;'><b>Found parts</b> — not on this sheet: "
                     "write bin, part number, status and qty</td></tr>")
            rows += "".join(f"<tr style='height:26px;'>{'<td></td>' * ncol}</tr>" for _ in range(blank if not recount else 0))
        title = ("Recount sheet" if recount else "Count sheet") + f" {full['num']} / {s['sht']}"
        kind = full["type_name"] or ("Legal inventory" if full["type"] == "L" else "Quick count")
        pages.append(f"""<div style="page-break-after: always;">
<div class="top"><div><h1>{e(title)}</h1><div>{e(kind)}{(' · ' + e(full['flt'])) if full['flt'] else ''}</div>
 <div style="margin-top:8px;"><b>Location</b> {e(s['loc_full'])} — {e(s['loc_name'])} &nbsp;
 <b>Bins</b> {e(s['bfrom'] or '-')} to {e(s['bto'] or '-')} &nbsp; <b>Lines</b> {len(lines)}</div>
 <div><b>Cut-off</b> {e(local(full['dcut']))} &nbsp; <b>Statuses</b> {e(full['sts'])}
 {'' if show_book or posted else ' &nbsp; <b>Blind count</b>'}</div></div>
 <div class="box"><b>Team</b><br>{e(s['team'] or '')}<br><br><b>Date / time</b></div></div>
<table><thead><tr>{head}</tr></thead><tbody>{rows}</tbody></table>
<div class="sign"><div>Counted by (name, signature)</div><div>Checked by</div><div>Entered in the software by</div></div>
</div>""")
    if not pages:
        pages = ["<p>Nothing to print: no line waiting for a recount.</p>"]
    footer = f"Posted {e(local(full['dpost']))} by {e(full['post_code'] or '')}" if posted else None
    return printing.page(f"{full['num']} — count sheets", "".join(pages), footer=footer)
