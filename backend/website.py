"""Freyja — the website: the catalogue goes out, the quote requests come in (1.1).

Freyja often runs on a laptop that is off at night, so the website never calls
it. Freyja calls the website, both ways, through one small file on the maker's
hosting (website/freyja-mailbox.php):

  publish   the parts ticked "sold on the website", their options, prices, weeks
            and pictures -> freyja/freyja-catalogue.js, which the page reads
  collect   the requests waiting there -> table web, then deleted there. A person
            turns each into a quotation (or dismisses it). With web.quote = 1 Freyja
            makes the quotation itself, as a DRAFT for a prospect: nothing leaves
            before somebody sends it, and what is doubtful waits with its reason.

What is published is written out field by field in catalogue(): no component, no
cost, no supplier, no stock can slip in.

Settings (cfg): web.url (the address of the mailbox), web.key (encrypted, like the
mail password), web.auto (collect every N minutes, empty = by hand), web.loc (the
warehouse the quotations are made from), web.vat (1 = prices shown with VAT),
web.pub / web.hash (last published: when, and what)."""
import base64
import hashlib
import io
import json
import re
import secrets
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Optional

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel

import audit
import auth
import currency
import mail
import partopts
import partspecs
import pricing
import sales
import thirdparties
from core import DB_PATH, ROOT, begin_write, get_conn

router = APIRouter()

PICS = DB_PATH.parent / "files" / "website"
KIT = ROOT / "website"
MAX_PIC = 3 * 1024 * 1024
RID = re.compile(r"^\d{14}-[0-9a-f]{16}$")
CODE = re.compile(r"^[A-Z0-9_.]{1,12}$")


# ═════════════════════════════ Settings ═════════════════════════════

def _cfg(conn):
    return {r["key"][4:]: r["val"] for r in conn.execute("SELECT key, val FROM cfg WHERE key LIKE 'web.%'")}


def _set(conn, **kv):
    for k, v in kv.items():
        conn.execute("INSERT INTO cfg (key, val) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET val = excluded.val", ("web." + k, v))


def check_url(url):
    """https, or this computer (the test website). The key travels with every call."""
    url = (url or "").strip()
    if not url:
        return None
    u = urllib.parse.urlsplit(url)
    if u.scheme == "http" and u.hostname in ("localhost", "127.0.0.1"):
        pass
    elif u.scheme != "https" or not u.hostname or u.username or u.password:
        raise HTTPException(400, "The address starts with https:// (e.g. https://www.your-site.com/freyja/freyja-mailbox.php)")
    if u.query or u.fragment or not u.path.endswith(".php"):
        raise HTTPException(400, "The address ends with /freyja/freyja-mailbox.php")
    return url


# ═════════════════════════════ Talking to the mailbox ═════════════════════════════

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):         # the key must not follow a redirect to another site
        return None


def _http(method, url, headers, data, timeout):
    # Windows tries "localhost" on IPv6 first and waits 2 seconds before IPv4: 33 pictures took over a minute.
    url = url.replace("http://localhost:", "http://127.0.0.1:", 1)
    try:
        with urllib.request.build_opener(_NoRedirect).open(
                urllib.request.Request(url, data=data, method=method, headers=headers), timeout=timeout) as r:
            return r.status, r.read(8 * 1024 * 1024)
    except urllib.error.HTTPError as e:
        return e.code, e.read(4096)


TRANSPORT = _http


def call(conn, do, data=None, name=None):
    c = _cfg(conn)
    if not c.get("url") or not c.get("key"):
        raise HTTPException(400, "The website is not connected yet (Sales > Website > Connection)")
    q = {"do": do, **({"name": name} if name else {})}
    raw = data if isinstance(data, bytes) else json.dumps(data, ensure_ascii=False).encode() if data is not None else None
    try:
        st, body = TRANSPORT("POST" if raw is not None else "GET", c["url"] + "?" + urllib.parse.urlencode(q),
                             {"X-Freyja-Key": mail._dec(c["key"]), "User-Agent": "Freyja", "Accept": "application/json",
                              "Content-Type": "application/octet-stream" if isinstance(data, bytes) else "application/json"}, raw, 25)
    except (urllib.error.URLError, OSError) as e:
        raise HTTPException(502, f"The website does not answer: {getattr(e, 'reason', e)}")
    if st == 403:
        raise HTTPException(502, "The website refused the key — download the website files again and replace freyja-mailbox.php there")
    if st in (301, 302, 303, 307, 308):
        raise HTTPException(502, "The website sends that address elsewhere — type the exact one (with or without www)")
    try:
        d = json.loads(body)
    except ValueError:
        d = None
    if st != 200 or not isinstance(d, dict):
        why = d.get("error") if isinstance(d, dict) else "is freyja-mailbox.php there, and does the website have PHP?"
        raise HTTPException(502, f"The website answered {st}: {why}")
    return d


# ═════════════════════════════ The catalogue ═════════════════════════════

def catalogue(conn):
    """(what the website gets, the pictures it needs, what to look at first)."""
    base = currency.base_code(conn)
    vat = _cfg(conn).get("vat", "1") == "1"
    models, pics, warn = [], set(), []
    stock = _cfg(conn).get("stock") == "1"

    def pic(f):
        pics.add(f)
        return "pics/" + f

    for p in conn.execute("SELECT sku, name, des, vcls, wwks, wpic FROM par WHERE fweb = 1 AND mdl IS NULL ORDER BY name, sku").fetchall():
        up = 1 + (pricing.vat_for(conn, "DOM", p["vcls"])[1] or 0) / 100 if vat else 1
        line = pricing.fixed_line(conn, "S", p["sku"])
        price = pricing._conv(conn, line["price"], line["cur"] or base, base)[0] if line else None
        if price is None:
            warn.append(f"{p['sku']} has no list price: the website shows no price for it")
        opts, grid = [], partopts.options_of(conn, p["sku"])
        for o in grid:
            vals = [{"code": v["code"], "name": v["name"], "price": round((v["price"] or 0) * up, 2), "default": v["default"],
                     "note": v["note"], "weeks": v["weeks"] or 0, "swatch": v["swatch"], "not_with": v["not_with"],
                     "pictures": [{"img": pic(q["file"]), "z": q["z"], "with": q["wth"]} for q in v["pictures"]],
                     "moves": v["moves"]}
                    for v in o["values"] if v["active"]]
            if vals:
                opts.append({"code": o["code"], "name": o["name"], "group": o["group"], "required": o["required"], "values": vals})
            elif o["required"]:
                warn.append(f"{p['sku']}: {o['name']} has no choice offered any more — nobody can ask for a quote")
        fit = _fit(conn, p["sku"], grid)
        start = {o["code"]: next((v["code"] for v in o["values"] if v["default"]), o["values"][0]["code"] if o["required"] else "") for o in opts}
        if fit:
            bad = partopts.fit_of(conn, p["sku"], start)["bad"]
            if bad:
                warn.append(f"What is shown first does not go together: {bad}")
        warn += [f"{p['sku']}: {g}" for g in partopts.gaps(conn, p["sku"], None, grid)]
        models.append({"code": p["sku"], "name": p["name"], "text": p["des"], "price": round(price * up, 2) if price is not None else None,
                       "weeks": p["wwks"], "picture": pic(p["wpic"]) if p["wpic"] else None, "options": opts, **({"fit": fit} if fit else {}),
                       **({"ready": _ready(conn, p["sku"], opts)} if stock else {})})
    return {"version": 1, "cur": base, "vat": vat, "models": models}, pics, warn


def _fit(conn, sku, grid):
    """What the page needs to grey out what does not fit: the specs that are compared, on parts without a number or
    a name. A spec nothing limits stays here."""
    parts = partopts.fit_parts(conn, sku, grid)
    asked = {s for q in parts for _a, s, _w in q["needs"]}
    ids, nm, out = {}, partspecs.names(conn), []
    for q in parts:
        own = {s: v for s, v in q["is"].items() if s in asked}
        if own or q["needs"]:
            out.append({"id": ids.setdefault(q["sku"], len(ids)), "on": q["on"], "with": q["with"], "off": q["off"], "is": own,
                        "needs": [list(n) for n in q["needs"]]})
    return {"names": {s: nm[s] for s in sorted(asked)}, "parts": out} if asked else None


def _ready(conn, sku, opts):
    """The finished ones a visitor can still ask for exactly as they are: only their choices, never a number or how many."""
    import swaps
    c, out = _cfg(conn), []
    offered = {o["code"]: {v["code"] for v in o["values"]} for o in opts}
    need = {o["code"] for o in opts if o["required"]}
    for f in swaps.finished(conn, sku, int(c["loc"]) if c.get("loc") else None):
        ch = {x["o"]: x["v"] for x in f["opts"]}
        if all(v in offered.get(o, ()) for o, v in ch.items()) and need <= set(ch) and ch not in out:
            out.append(ch)
    return out


def _still(cat):
    """The catalogue without what is in stock: what a person decides to publish."""
    return _hash({**cat, "models": [{k: v for k, v in m.items() if k != "ready"} for m in cat["models"]]})


def _hash(cat):
    return hashlib.sha256(json.dumps(cat, sort_keys=True).encode()).hexdigest()


def _state(conn, request=None):
    c = _cfg(conn)
    cat, _p, warn = catalogue(conn)
    reqs = []
    for r in conn.execute("SELECT w.*, p.name AS model_name, h.num AS quote, h.stat AS quote_stat FROM web w LEFT JOIN par p ON p.sku = w.sku "
                          "LEFT JOIN orh h ON h.id = w.orh ORDER BY w.stat <> 'NEW', w.id DESC LIMIT 200").fetchall():
        d, names = dict(r), {}
        ch = json.loads(r["opts"] or "{}")
        for o in partopts.options_of(conn, r["sku"]):
            for v in o["values"]:
                if ch.get(o["code"]) == v["code"]:
                    names[o["code"]] = partopts.say(o["name"], v["name"])
        d["choices"] = [names.get(k, v) for k, v in ch.items()]
        d["pic"] = partopts.picture(conn, r["sku"], ch) if r["stat"] == "NEW" else None
        del d["opts"], d["rid"]
        reqs.append(d)
    return {"url": c.get("url") or "", "has_key": bool(c.get("key")), "auto": c.get("auto") or "", "auto_quote": c.get("quote") == "1", "vat": c.get("vat", "1") == "1", "stock": c.get("stock") == "1",
            "loc_id": int(c["loc"]) if c.get("loc") else None, "ready": bool(c.get("url") and c.get("key")),
            "published": c.get("pub"), "changed": bool(cat["models"] or c.get("hash")) and c.get("hash") != _hash(cat),
            "models": [{"sku": m["code"], "name": m["name"], "price": m["price"], "options": len(m["options"]), "weeks": m["weeks"]}
                       for m in cat["models"]], "cur": cat["cur"], "warnings": warn, "requests": reqs}


@router.get("/api/website")
def get_state():
    conn = get_conn()
    try:
        return _state(conn)
    finally:
        conn.close()


class WebIn(BaseModel):
    url: Optional[str] = None
    auto: Optional[int] = None       # minutes; empty = by hand
    loc_id: Optional[int] = None
    vat: bool = True
    stock: Optional[bool] = None     # show the finished ones that are in stock; empty = as it was


@router.put("/api/website")
def save_state(body: WebIn, request: Request):
    conn = begin_write(get_conn())
    try:
        url = check_url(body.url)
        if body.auto is not None and not 1 <= body.auto <= 1440:
            raise HTTPException(400, "Collect every 1 to 1440 minutes (empty = by hand)")
        if body.loc_id:
            auth.check_loc(request, body.loc_id)
            if not conn.execute("SELECT 1 FROM loc l JOIN trd t ON t.id = l.trd WHERE l.id = ? AND instr(t.role, 'O') > 0", (body.loc_id,)).fetchone():
                raise HTTPException(400, "Pick one of your own warehouses")
        with audit.track(conn, "cfg", "key LIKE 'web.%'", key=("key",)):
            _set(conn, url=url, auto=str(body.auto) if body.auto else None, loc=str(body.loc_id) if body.loc_id else None,
                 vat="1" if body.vat else "0")
            if body.stock is not None:
                _set(conn, stock="1" if body.stock else "0")
            conn.commit()
        return _state(conn)
    finally:
        conn.close()


@router.post("/api/website/key")
def new_key():
    """A new key: the freyja-mailbox.php already on the website stops working until it is replaced."""
    conn = begin_write(get_conn())
    try:
        _set(conn, key=mail._enc(secrets.token_urlsafe(32)))
        conn.commit()
        audit.write(conn, "cfg", "web.key", "*", None, "new website key", "U")
        conn.commit()
        return _state(conn)
    finally:
        conn.close()


def mailbox_php(key):
    src = (KIT / "freyja-mailbox.php").read_text(encoding="utf-8")
    mark = "const KEY_SHA256 = '';"
    if src.count(mark) != 1:
        raise HTTPException(500, "website/freyja-mailbox.php is not the original file")
    return src.replace(mark, f"const KEY_SHA256 = '{hashlib.sha256(key.encode()).hexdigest()}';")


@router.get("/api/website/kit")
def kit():
    """The files to put on the website, this company's key fingerprint already in the mailbox."""
    conn = get_conn()
    try:
        c = _cfg(conn)
        if not c.get("key"):
            raise HTTPException(400, "Make the key first")
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("READ-ME.txt", (KIT / "READ-ME.txt").read_text(encoding="utf-8").replace("\r\n", "\n").replace("\n", "\r\n"))
            z.writestr("freyja/freyja-mailbox.php", mailbox_php(mail._dec(c["key"])))
            z.writestr("freyja-block.html", (KIT / "freyja-block.html").read_text(encoding="utf-8"))
        return Response(buf.getvalue(), media_type="application/zip",
                        headers={"Content-Disposition": 'attachment; filename="freyja-website.zip"'})
    finally:
        conn.close()


@router.post("/api/website/test")
def test():
    conn = get_conn()
    try:
        if not call(conn, "ping").get("writable"):
            raise HTTPException(502, "The website answers, but its freyja folder cannot be written — ask your host for write permission on it")
        return {"ok": True}
    finally:
        conn.close()


@router.post("/api/website/publish")
def publish():
    conn = get_conn()
    try:
        cat, pics, _warn = catalogue(conn)
        have = set(call(conn, "pics").get("pics") or [])
        for f in sorted(pics - have):                    # pictures first: the catalogue never names one that is not there
            p = PICS / f
            if not p.is_file():
                raise HTTPException(400, f"A picture is missing on this computer ({f}) — add it again on the option")
            call(conn, "pic", p.read_bytes(), name=f)
        call(conn, "catalogue", cat)
        _set(conn, pub=audit.now(), hash=_hash(cat), base=_still(cat))
        conn.commit()
        return _state(conn)
    finally:
        conn.close()


# ═════════════════════════════ The requests ═════════════════════════════

def _t(v, n):
    return v.strip()[:n] or None if isinstance(v, str) else None


def collect(conn):
    """The waiting requests into the web table, then deleted on the website. Interrupted in between, the
    next time brings the same ones back and they are recognised (rid)."""
    ids, new = [], 0
    for r in call(conn, "list").get("requests") or []:
        if not isinstance(r, dict) or not RID.match(str(r.get("id") or "")):
            continue
        ch = {k: v for k, v in (r.get("choices") or {}).items() if CODE.match(k) and isinstance(v, str) and CODE.match(v)} \
            if isinstance(r.get("choices"), dict) else {}
        price = r.get("price")
        new += conn.execute(
            "INSERT OR IGNORE INTO web (rid, dcre, sku, opts, price, cur, name, mail, note) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (r["id"], _t(r.get("at"), 19) or audit.now(), _t(r.get("model"), 40) or "?", json.dumps(ch),
             float(price) if isinstance(price, (int, float)) else None, _t(r.get("cur"), 3), _t(r.get("name"), 120),
             _t(r.get("email"), 200), _t(r.get("note"), 2000))).rowcount
        ids.append(r["id"])
    conn.commit()
    if ids:
        call(conn, "done", {"ids": ids})
    return new


@router.post("/api/website/collect")
def collect_now(request: Request):
    conn = get_conn()
    try:
        n = collect(conn)
    finally:
        conn.close()
    made = quote_waiting(request)
    conn = get_conn()
    try:
        return {"new": n, "made": made, **_state(conn)}
    finally:
        conn.close()


_last = None


def tick():
    """Called every minute by the server (main.py)."""
    global _last
    conn = get_conn()
    try:
        c = _cfg(conn)
        now = datetime.now(timezone.utc)
        if not (c.get("auto") and c.get("url") and c.get("key")) or (_last and (now - _last).total_seconds() < int(c["auto"]) * 60 - 5):
            return
        _last = now
        collect(conn)
        # a bike sold or finished since: the website follows on its own. Anything else changed waits for Publish now
        cat = catalogue(conn)[0] if c.get("stock") == "1" else None
        moved = cat and c.get("base") == _still(cat) and c.get("hash") != _hash(cat)
    finally:
        conn.close()
    if moved:
        publish()
    quote_waiting(NOBODY)


def _req(conn, req_id):
    r = conn.execute("SELECT * FROM web WHERE id = ?", (req_id,)).fetchone()
    if not r:
        raise HTTPException(404, "Request not found")
    if r["stat"] != "NEW":
        raise HTTPException(400, "This request is handled already")
    return r


# ───────── the tick: quotations made without a click ─────────

NOBODY = SimpleNamespace(state=SimpleNamespace(user=None))        # Freyja itself: no person is acting
PER_DAY = 20                                                      # a flood of fake requests stays a list to dismiss


class AutoIn(BaseModel):
    on: bool


@router.put("/api/website/auto-quote")
def set_auto_quote(body: AutoIn, request: Request):
    """On: what is waiting becomes a draft quotation at once, and every new request as it is collected."""
    conn = begin_write(get_conn())
    try:
        if body.on and not _cfg(conn).get("loc"):
            raise HTTPException(400, "Pick the warehouse for the website's quotations first (Connection)")
        with audit.track(conn, "cfg", "key LIKE 'web.%'", key=("key",)):
            _set(conn, quote="1" if body.on else "0")
            if not body.on:
                conn.execute("UPDATE web SET why = NULL")
            conn.commit()
    finally:
        conn.close()
    made = quote_waiting(request)
    conn = get_conn()
    try:
        return {"made": made, **_state(conn)}
    finally:
        conn.close()


def _doubt(conn, r, c):
    """Why a person has to look at this request first, or None. Nothing is created here."""
    if conn.execute("SELECT COUNT(*) FROM web w JOIN orh h ON h.id = w.orh WHERE w.fauto = 1 AND h.dcrea = ?", (sales.today(),)).fetchone()[0] >= PER_DAY:
        return f"{PER_DAY} quotations were made on their own today: the others wait for you"
    p = conn.execute("SELECT sku, vcls FROM par WHERE sku = ? AND fweb = 1", (r["sku"],)).fetchone()
    if not p:
        return f"{r['sku']} is no longer sold on the website"
    cur = conn.execute("SELECT cur FROM loc WHERE id = ?", (int(c["loc"]),)).fetchone()["cur"]
    ch = json.loads(r["opts"] or "{}")
    if partopts.has_options(conn, r["sku"]):                      # a choice that is not offered any more is refused here
        price = partopts.for_quote(conn, r["sku"], ch, int(c["loc"]), cur, None, 1)[2]
    else:
        price = pricing.price_for(conn, r["sku"], int(c["loc"]), cur, None, qty=1, quote=True)["price"]
    if price is None:
        return "It has no price today"
    if r["price"] is None:
        return "The website showed no price"
    vat = pricing.vat_for(conn, "DOM", p["vcls"])[1] if c.get("vat", "1") == "1" else 0
    now = round(price * (1 + (vat or 0) / 100), 2)
    if r["cur"] != cur or abs(now - r["price"]) > 1:
        return f"The website showed {r['price']:,.2f} {r['cur'] or ''}, today it is {now:,.2f} {cur}"
    return None


def quote_waiting(request) -> int:
    """With the tick on: a draft quotation for every waiting request without a doubt. The others keep their reason,
    and are tried again the next time (a price put right, a choice offered again)."""
    conn = get_conn()
    try:
        c = _cfg(conn)
        if c.get("quote") != "1" or not c.get("loc"):
            return 0
        ids = [r["id"] for r in conn.execute("SELECT id FROM web WHERE stat = 'NEW' ORDER BY id")]
    finally:
        conn.close()
    made = 0
    for i in ids:
        conn = get_conn()
        try:
            try:
                r = conn.execute("SELECT * FROM web WHERE id = ? AND stat = 'NEW'", (i,)).fetchone()
                if not r:
                    continue
                why = _doubt(conn, r, c)
            except HTTPException as x:
                why = str(x.detail)
            conn.rollback()                                       # the price was tried, never kept
        finally:
            conn.close()
        if not why:
            try:
                make_quote(i, request)
            except HTTPException as x:
                why = str(x.detail)
        conn = begin_write(get_conn())
        try:
            conn.execute("UPDATE web SET why = ?, fauto = CASE WHEN stat = 'QUOTED' AND ? THEN 1 ELSE fauto END WHERE id = ? AND (stat = 'NEW' OR ?)",
                         (why[:300] if why else None, not why, i, not why))
            conn.commit()
        finally:
            conn.close()
        made += not why
    return made


@router.post("/api/website/requests/{req_id}/quote")
def make_quote(req_id: int, request: Request):
    """The person with that email address, else a new prospect, and a draft quotation on today's prices."""
    conn = get_conn()
    try:
        r = _req(conn, req_id)
        c = _cfg(conn)
        if not c.get("loc"):
            raise HTTPException(400, "Pick the warehouse for the website's quotations first (Connection)")
        loc = int(c["loc"])
        if not r["name"] or not r["mail"]:
            raise HTTPException(400, "The request has no name or email")
        p = conn.execute("SELECT sku FROM par WHERE sku = ? AND fweb = 1", (r["sku"],)).fetchone()
        if not p:
            raise HTTPException(400, f"{r['sku']} is no longer sold on the website")
        ch = json.loads(r["opts"] or "{}")
        if partopts.has_options(conn, r["sku"]):
            partopts.resolve(conn, partopts._model(conn, r["sku"]), ch)        # refused before anything is created
        t = conn.execute("SELECT code FROM trd WHERE LOWER(mail) = LOWER(?) AND (instr(role, 'C') > 0 OR instr(role, 'P') > 0) AND fact = 1 "
                         "ORDER BY instr(role, 'C') = 0, id LIMIT 1",
                         (r["mail"],)).fetchone()
        if not conn.execute("UPDATE web SET stat = 'QUOTED' WHERE id = ? AND stat = 'NEW'", (req_id,)).rowcount:
            raise HTTPException(400, "This request is handled already")
        conn.commit()                                    # taken: a second click or a colleague cannot make a second quotation
    finally:
        conn.close()
    try:
        q, code = _quote(r, t, loc, ch, request)
    except Exception:
        conn = get_conn()
        conn.execute("UPDATE web SET stat = 'NEW' WHERE id = ?", (req_id,))
        conn.commit()
        conn.close()
        raise
    conn = begin_write(get_conn())
    try:
        # the details live on the customer and the quotation now
        conn.execute("UPDATE web SET orh = ?, mail = NULL, note = NULL WHERE id = ?", (q["id"], req_id))
        conn.commit()
    finally:
        conn.close()
    shown, now = r["price"], q["total_gross"] if _vat_on() else q["total_net"]
    return {"quote": q["id"], "num": q["num"], "customer": code, "new_customer": not t, "shown": shown, "now": now,
            "differs": shown is not None and r["cur"] == q["cur"] and abs(shown - now) > 1}


def _quote(r, t, loc, ch, request):
    code = t["code"] if t else thirdparties.create_third_party(
        thirdparties.ThirdPartyCreate(name=r["name"], role="P", mail=r["mail"], not_duplicate=True))["code"]
    q = sales.create_sale(sales.SaleCreate(type="QO", customer=code, loc_id=loc, cref="Website",
                                           note=f"Asked on the website: {r['note']}" if r["note"] else None), request)
    q = sales.add_line(q["id"], sales.SaleLineIn(sku=r["sku"], qty=1, options=ch or None), request)
    return q, code


def _vat_on():
    conn = get_conn()
    try:
        return _cfg(conn).get("vat", "1") == "1"
    finally:
        conn.close()


@router.post("/api/website/requests/{req_id}/dismiss")
def dismiss(req_id: int):
    conn = begin_write(get_conn())
    try:
        _req(conn, req_id)
        conn.execute("UPDATE web SET stat = 'DISMISSED', name = NULL, mail = NULL, note = NULL WHERE id = ?", (req_id,))
        conn.commit()
        return _state(conn)
    finally:
        conn.close()


# ═════════════════════════════ Pictures ═════════════════════════════

class PicIn(BaseModel):
    content: str                     # base64, with or without the data: header


def store_picture(data: bytes) -> str:
    ext = "png" if data[:8] == b"\x89PNG\r\n\x1a\n" else "jpg" if data[:3] == b"\xff\xd8\xff" else \
        "webp" if data[:4] == b"RIFF" and data[8:12] == b"WEBP" else None
    if not ext:
        raise HTTPException(400, "A picture for the website is a PNG, WebP or JPG file (PNG or WebP if it has to be see-through)")
    if len(data) > MAX_PIC:
        raise HTTPException(400, "That picture is over 3 MB — make it smaller first (1600 pixels wide is plenty)")
    PICS.mkdir(parents=True, exist_ok=True)
    name = f"{hashlib.sha256(data).hexdigest()[:20]}.{ext}"
    (PICS / name).write_bytes(data)
    return name


@router.post("/api/website/pictures", status_code=201)
def add_picture(body: PicIn):
    try:
        data = base64.b64decode(body.content.split(",", 1)[-1], validate=True)
    except ValueError:
        raise HTTPException(400, "The picture could not be read")
    return {"file": store_picture(data)}


@router.get("/api/website/pictures/{name}")
def get_picture(name: str):
    if not partopts.PIC.match(name) or not (PICS / name).is_file():
        raise HTTPException(404, "Picture not found")
    return FileResponse(PICS / name)
