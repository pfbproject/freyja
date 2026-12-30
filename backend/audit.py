"""Freyja — change log (table log).

Who changed what, when: one line per field that changed, holding both the old
and the new value, so a line reads on its own. A new record or a removed one
is one line (field '*') with a short summary of it.

How a route uses it:

    with audit.track(conn, "par", "sku = ?", (sku,)):
        conn.execute("UPDATE par SET ...")
        conn.commit()

or, to leave a route's code as it is:

    t = audit.track(conn, "par", "sku = ?", (sku,)).start()
    ...                       # the route's own updates and commit
    t.done()

The rows matching the WHERE are read before and after; what differs is logged
(and committed) when the block ends without an error. Rows are matched by
rowid, or by `key` columns for grids saved as a whole (delete + insert).

Stock movements, orders and invoices are not re-logged here when they are
created: they carry who created them and when (cre / dcre) already. What is
logged is what changes afterwards, and the master data.

Who: the guard puts the signed-in user in USER for the request.
Retention: cfg 'log.days' — empty = keep forever; purge() runs at startup and
when the setting is saved.
"""
import contextvars
import os
from datetime import datetime, timedelta, timezone

from audit_labels import FIELDS, TABLES

USER = contextvars.ContextVar("audit_user", default=None)
STRICT = bool(os.environ.get("SM_AUDIT_STRICT"))      # the tests: a logging error fails the test

# Never logged: secrets, technical keys, and stamps the software moves itself.
SKIP = {"id", "dcre", "cre"}
SKIP_TABLE = {
    "usr": {"pwd", "dlog", "fchg"},
    "orl": {"vcod", "vrat", "pic"},
    "cod": {"sort"},
    "trd": {"cstd", "cstu", "logo"},          # the logo is an image: "changed" is logged, not its bytes
    "mvl": {"finv"},
    "inh": {"pusr", "eout", "echk"},
    "cur": {"ddat"},
    "cnl": {"dcnt", "ucnt", "dref", "bqty", "mvl"},
    "cnh": {"dpost", "upost"},
}

# Fields holding the id of another record: logged as its code.
REFS = {"sdef": ("trd", "code"), "urel": ("usr", "code"), "uend": ("usr", "code"), "trd": ("trd", "code"), "own": ("trd", "code"), "loc": ("loc", "full"), "dloc": ("loc", "full"),
        "slsp": ("usr", "code"), "scar": ("trd", "code"), "pcar": ("trd", "code"),
        "prf": ("usr", "code"), "usr": ("usr", "code"), "orh": ("orh", "num"), "cnh": ("cnh", "num"),
        "inh": ("inh", "num"), "mvh": ("mvh", "num"), "dep": ("dep", "code"), "ccn": ("ccn", "code"),
        "sup": ("trd", "code"), "xmo": ("orh", "num"), "po": ("orh", "num"), "uset": ("usr", "code"),
        "rmo": ("orh", "num"), "rnt": ("rnt", "num")}


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def label(tbl, fld):
    if fld == "*":
        return "record"
    return FIELDS.get(tbl, {}).get(fld, fld)


def _ref(conn, fld, v):
    if v is None or fld not in REFS:
        return v
    t, c = REFS[fld]
    try:
        r = conn.execute(f"SELECT {c} FROM {t} WHERE id = ?", (v,)).fetchone()
    except Exception:
        return v
    return r[0] if r and r[0] is not None else v


def _txt(v):
    if v is None or v == "":
        return None
    if isinstance(v, float):
        return f"{v:.10g}"
    return str(v)


def _code(conn, tbl, i):
    r = conn.execute(f"SELECT {REFS[tbl][1] if tbl in REFS else 'code'} FROM {tbl} WHERE id = ?", (i,)).fetchone() \
        if i is not None else None
    return r[0] if r else None


def record_of(conn, tbl, r):
    """(record as shown, part concerned, third party concerned)."""
    g = r.get
    if tbl == "par":
        return g("sku"), g("sku"), None
    if tbl == "psu":
        s = _code(conn, "trd", g("trd"))
        return f"{g('sku')} / {s}", g("sku"), s
    if tbl == "res":
        return f"{g('sku')} @ {_code(conn, 'loc', g('loc'))}", g("sku"), None
    if tbl == "trd":
        return g("code"), None, g("code")
    if tbl == "loc":
        return g("full") or g("code"), None, _code(conn, "trd", g("trd"))
    if tbl == "orh":
        return g("num"), None, _code(conn, "trd", g("trd"))
    if tbl == "orl":
        h = conn.execute("SELECT h.num, t.code FROM orh h JOIN trd t ON t.id = h.trd WHERE h.id = ?",
                         (g("orh"),)).fetchone()
        return f"{h[0] if h else g('orh')} / {g('line')}", g("sku"), h[1] if h else None
    if tbl == "inh":
        return g("num") or g("ref") or str(g("id")), None, _code(conn, "trd", g("trd"))
    if tbl in ("mvl", "cnl"):
        head = "mvh" if tbl == "mvl" else "cnh"
        n = _code(conn, head, g(head))
        return f"{n} / {g('line')}", g("sku"), None
    if tbl == "cns":
        return f"{_code(conn, 'cnh', g('cnh'))} / sheet {g('sht')}", None, None
    if tbl == "cod":
        return f"{g('dom')} / {g('code')}", None, None
    if tbl == "cfg":
        return g("key"), None, None
    if tbl == "cur":
        return g("code"), None, None
    if tbl == "prj":
        return g("num") or str(g("id")), None, _code(conn, "trd", g("trd"))
    if tbl == "seq":
        return g("doc"), None, None
    if tbl == "usr":
        return g("code"), None, None
    if tbl == "prm":
        return f"{_code(conn, 'usr', g('usr'))} / {g('dom')}", None, None
    if tbl == "rpl":
        return f"{g('old')} -> {g('new')}", g("old"), None
    if tbl == "opt":
        return f"{g('sku')} option {g('code')}", g("sku"), None
    if tbl == "opv":
        o = conn.execute("SELECT sku, code FROM opt WHERE id = ?", (g("opt"),)).fetchone()
        return f"{o[0] if o else '?'} {o[1] if o else '?'} = {g('code')}", o[0] if o else None, None
    if tbl == "opl":
        o = conn.execute("SELECT o.sku, o.code, v.code FROM opv v JOIN opt o ON o.id = v.opt WHERE v.id = ?",
                         (g("opv"),)).fetchone()
        return (f"{o[0]} {o[1]} = {o[2]} / {g('line')}" if o else f"option part {g('line')}"), o[0] if o else None, None
    if tbl in ("wsj", "wcl"):
        return g("num") or str(g("id")), g("sku"), _code(conn, "trd", g("trd"))
    if tbl == "psp":
        return f"{g('sku')} {g('act')} {g('spc')}", g("sku"), None
    if tbl == "alt":
        return f"{g('a')} {'<->' if g('ftwo') else '<-'} {g('b')}", g("a"), None
    if tbl == "lsl":
        return f"lost sale {g('id')} {g('sku') or g('ask') or ''}".strip(), g("sku"), _code(conn, "trd", g("trd"))
    if tbl == "pfm":
        return f"price file layout {_code(conn, 'trd', g('trd'))}", None, _code(conn, "trd", g("trd"))
    if tbl == "rpt":
        return g("name"), None, None
    if tbl in ("ccn", "lab"):
        return g("code"), None, None
    if tbl == "rnt":
        return g("num") or str(g("id")), None, _code(conn, "trd", g("sup"))
    if tbl == "dep":
        own = _code(conn, "trd", g("own")) if g("own") else None
        return f"department {g('code')}" + (f" / {own}" if own else ""), None, own
    if tbl == "cal":
        return f"calendar {g('dfrom')}", None, None
    if tbl == "rtg":
        return f"{g('sku')} routing rev {g('rev')}", g("sku"), None
    if tbl == "rto":
        h = conn.execute("SELECT sku, rev FROM rtg WHERE id = ?", (g("rtg"),)).fetchone()
        return f"{h[0] if h else '?'} routing rev {h[1] if h else '?'} / op {g('opr')}", h[0] if h else None, None
    if tbl == "rtl":
        return f"operation labour {g('rto')}", None, None
    if tbl == "bom":
        return f"{g('sku')} rev {g('rev')}", g("sku"), None
    if tbl == "bml":
        h = conn.execute("SELECT sku, rev FROM bom WHERE id = ?", (g("bom"),)).fetchone()
        return f"{h[0] if h else '?'} rev {h[1] if h else '?'} / {g('line')}", g("sku"), None
    if tbl == "sops":
        return f"S&OP scenario {g('name')}", None, None
    if tbl == "sopv":
        n = conn.execute("SELECT name FROM sops WHERE id = ?", (g("sops"),)).fetchone()
        return f"S&OP {n[0] if n else g('sops')} / {g('fam') or '(no family)'} / {g('ym')}", None, None
    if tbl == "sopd":
        return f"S&OP decision {g('id')}", None, None
    if tbl == "prc":
        who = _code(conn, "trd", g("trd")) if g("trd") else None
        if g("sku"):
            side = "purchase price" if g("side") == "P" else "sales price"
            return f"{g('sku')} {side}" + (f" / {who}" if who else "") + (f" from {g('dfrom')}" if g("dfrom") else ""), \
                g("sku"), who
        crit = " ".join(x for x in (g("brd"), g("ctg"), g("lvl"), g("ptyp")) if x) or "any part"
        return f"rule {crit}" + (f" / {who}" if who else ""), None, who
    return str(g("id") or ""), g("sku"), None


def write(conn, tbl, rec, fld, old, new, act="U", sku=None, tpy=None):
    conn.execute("INSERT INTO log (dcre, usr, tbl, rec, fld, lab, old, new, act, sku, tpy) "
                 "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                 (now(), USER.get(), tbl, rec, fld, label(tbl, fld), _txt(old), _txt(new), act, sku, tpy))


def _summary(conn, tbl, r):
    skip = SKIP | SKIP_TABLE.get(tbl, set())
    parts = [f"{k}={_txt(_ref(conn, k, v))}" for k, v in r.items()
             if k not in skip and k != "rowid" and v not in (None, "")]
    s = "; ".join(parts)
    return s if len(s) <= 400 else s[:397] + "..."


def event(conn, tbl, row_where, params, fld, old, new):
    """A change that is not a field edit (an action: sent, cancelled, a
    password reset...) — logged against the record, then committed."""
    r = conn.execute(f"SELECT * FROM {tbl} WHERE {row_where}", params).fetchone()
    if not r:
        return
    rec, sku, tpy = record_of(conn, tbl, dict(r))
    write(conn, tbl, rec, fld, old, new, "U", sku, tpy)
    conn.commit()


class track:
    def __init__(self, conn, tbl, where="1 = 1", params=(), key=None, first=True):
        """first=False: a field filled for the first time (empty -> value) is
        not logged — a count typed in is work, a count changed is history."""
        self.conn, self.tbl, self.where, self.params, self.key = conn, tbl, where, tuple(params), key
        self.first = first

    def _rows(self, extra_rowids=()):
        sql = f"SELECT rowid AS rowid, * FROM {self.tbl} WHERE ({self.where})"
        params = list(self.params)
        if extra_rowids:
            sql += f" OR rowid IN ({','.join('?' * len(extra_rowids))})"
            params += list(extra_rowids)
        out = {}
        for r in self.conn.execute(sql, params):
            d = dict(r)
            k = tuple(d.get(c) for c in self.key) if self.key else d["rowid"]
            out[k] = d
        return out

    def __enter__(self):
        self.before = self._rows()
        return self

    # Without a with block: t = audit.track(...).start() ... commit ... t.done()
    start = __enter__

    def done(self):
        self.__exit__(None, None, None)

    def __exit__(self, exc_type, exc, tb):
        if exc_type:
            return False
        try:
            self._log()
        except Exception as e:
            # The log must never stop the work itself — but say so.
            import sys
            print(f"change log: {self.tbl} not logged ({e})", file=sys.stderr)
            if STRICT:
                raise
            return False
        return False

    def _log(self):
        conn, tbl = self.conn, self.tbl
        rowids = [] if self.key else list(self.before)
        after = self._rows(rowids)
        skip = SKIP | SKIP_TABLE.get(tbl, set())
        n = 0
        for k, old in self.before.items():
            new = after.get(k)
            if new is None:
                rec, sku, tpy = record_of(conn, tbl, old)
                write(conn, tbl, rec, "*", _summary(conn, tbl, old), None, "D", sku, tpy)
                n += 1
                continue
            rec, sku, tpy = record_of(conn, tbl, new)
            for f, v in new.items():
                if f in skip or f == "rowid":
                    continue
                o = old.get(f)
                if not self.first and _txt(o) is None:
                    continue
                if _txt(o) != _txt(v):
                    write(conn, tbl, rec, f, _ref(conn, f, o), _ref(conn, f, v), "U", sku, tpy)
                    n += 1
        for k, new in after.items():
            if k not in self.before:
                rec, sku, tpy = record_of(conn, tbl, new)
                write(conn, tbl, rec, "*", None, _summary(conn, tbl, new), "C", sku, tpy)
                n += 1
        if n:
            conn.commit()
        self.before = after     # a second done() logs only what changed since


class tracks:
    """Several tracks started and done together (an order header and its lines)."""
    def __init__(self, *ts):
        self.ts = ts

    def start(self):
        for t in self.ts:
            t.start()
        return self

    def done(self):
        for t in reversed(self.ts):
            t.done()

    def __enter__(self):
        return self.start()

    def __exit__(self, exc_type, exc, tb):
        if not exc_type:
            self.done()
        return False


def order(conn, orh_id):
    """An order header and all its lines."""
    return tracks(track(conn, "orh", "id = ?", (orh_id,)), track(conn, "orl", "orh = ?", (orh_id,)))


def party(conn, code):
    """A third party, its locations and its contacts (its brands are logged on the brand codes)."""
    sub = "trd IN (SELECT id FROM trd WHERE code = ?)"
    return tracks(track(conn, "trd", "code = ?", (code,)), track(conn, "loc", sub, (code,)),
                  track(conn, "ctc", sub, (code,)))


def person(conn, code=None, uid=None):
    """A user (or profile) with their locations (usr.locs), and their permissions."""
    if uid is not None:
        w, p = "usr = ?", (uid,)
        head = track(conn, "usr", "id = ?", (uid,))
    else:
        w, p = "usr IN (SELECT id FROM usr WHERE code = ? COLLATE NOCASE)", (code,)
        head = track(conn, "usr", "code = ? COLLATE NOCASE", (code,))
    return tracks(head, track(conn, "prm", w, p, key=["usr", "dom"]))


def purge(conn):
    """Remove the lines older than cfg 'log.days' (empty = keep forever)."""
    r = conn.execute("SELECT val FROM cfg WHERE key = 'log.days'").fetchone()
    try:
        days = int(r[0]) if r and r[0] not in (None, "") else None
    except ValueError:
        days = None
    if not days:
        return 0
    limit = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")
    n = conn.execute("DELETE FROM log WHERE dcre < ?", (limit,)).rowcount
    conn.commit()
    return n
