"""Freyja — the ERPNext connector (finance only).

The money lives in ERPNext; Freyja keeps the operations. Two flows, nothing else:

  Freyja -> ERPNext   the journal entries of the INVOICES (customer invoices and credit notes:
                      receivables; supplier invoices, credit notes and cost invoices: payables),
                      as ERPNext Journal Entries. Nothing about stock: the connector only works
                      with Parameters > Finance in "Periodic" (invoices only) — stock stays in the
                      movements of Freyja.
  ERPNext -> Freyja   the payments, read only: an invoice is ticked "paid" when ERPNext shows
                      nothing left to pay on it (Payment Ledger). A partly paid invoice stays
                      unticked. Payments are never entered nor sent by Freyja.

Customer validation (the traffic light) and credit limits are NOT synchronised, on purpose:
finance sets them by hand on each side.

The rules that keep it safe:
  * a Freyja entry goes once: its number (JE26-000012) is the ERPNext "Reference Number"
    (cheque_no), looked up before anything is created — a lost answer never makes a duplicate;
  * a correction in Freyja is a new Journal Entry in ERPNext (neither side edits what is posted);
  * customers / suppliers: linked once (trd.erpc / trd.erps). An existing ERPNext party with the
    same name is linked, a missing one is created, two with the same name -> linked by hand;
  * a tick set by the counter (cash) is never undone here; a tick this connector set is taken back
    if the payment is cancelled in ERPNext. A counter tick ERPNext still sees as open is listed.

ERPNext side: an API user (key + secret) with the role Accounts Manager (Journal Entry,
Customer, Supplier, Payment Ledger Entry). Works with ERPNext v14 and later (Payment Ledger).
"""
import json
import ssl
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

import audit
import auth
import currency
import finance
from core import get_conn

router = APIRouter()

EPS = 0.005
CFG = {"fin.erp.on": "0", "fin.erp.url": "", "fin.erp.key": "", "fin.erp.submit": "1", "fin.erp.every": "15",
       "fin.erp.from": "", "fin.erp.cgroup": "All Customer Groups", "fin.erp.sgroup": "All Supplier Groups",
       "fin.erp.territory": "All Territories"}
SECRET = "fin.erp.secret"
LAST = "fin.erp.last"
BATCH = 200                     # entries sent per run (the rest go on the next one)
MAP_KINDS = ("CO", "CC", "ACC", "DEP")   # company, default cost centre (per company), account, department -> cost centre


class ErpError(Exception):
    def __init__(self, status, msg):
        super().__init__(msg)
        self.status, self.msg = status, msg


# ═════════════════════════════ Settings ═════════════════════════════

def settings(conn, secret=False):
    rows = {r["key"]: r["val"] for r in conn.execute("SELECT key, val FROM cfg WHERE key LIKE 'fin.erp.%'")}
    v = lambda k: rows[k] if rows.get(k) not in (None, "") else CFG.get(k, "")
    try:
        every = max(5, int(v("fin.erp.every") or 15))
    except ValueError:
        every = 15
    out = {"on": v("fin.erp.on") == "1", "url": (v("fin.erp.url") or "").rstrip("/"), "key": v("fin.erp.key") or "",
           "secret_set": bool(rows.get(SECRET)), "submit": v("fin.erp.submit") != "0", "every": every,
           "from": v("fin.erp.from") or "", "cgroup": v("fin.erp.cgroup"), "sgroup": v("fin.erp.sgroup"),
           "territory": v("fin.erp.territory"), "last": _json(rows.get(LAST))}
    if secret:
        out["secret"] = rows.get(SECRET) or ""
    return out


def _json(v):
    try:
        return json.loads(v) if v else None
    except ValueError:
        return None


def maps(conn):
    """{kind: {(own_id or None, code): ext}}"""
    out = {k: {} for k in MAP_KINDS}
    for r in conn.execute("SELECT kind, own, code, ext FROM erm"):
        out.setdefault(r["kind"], {})[(r["own"], r["code"])] = r["ext"]
    return out


def _pick(m, kind, own, code):
    d = m.get(kind, {})
    return d.get((own, code)) or d.get((None, code))


# ═════════════════════════════ HTTP (the Frappe REST API) ═════════════════════════════

def _urllib(method, url, headers, data, timeout):
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    ctx = ssl.create_default_context()
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


TRANSPORT = _urllib            # the tests put a fake ERPNext here


def _frappe_msg(body: bytes, status: int) -> str:
    """The readable part of a Frappe error."""
    try:
        d = json.loads(body or b"{}")
    except ValueError:
        return f"HTTP {status}: {(body or b'')[:200].decode('utf-8', 'replace')}"
    msgs = []
    if d.get("_server_messages"):
        try:
            for m in json.loads(d["_server_messages"]):
                m = json.loads(m) if isinstance(m, str) and m.startswith("{") else m
                msgs.append(m.get("message") if isinstance(m, dict) else str(m))
        except ValueError:
            pass
    if not msgs and d.get("exception"):
        msgs.append(str(d["exception"]).split(":", 1)[-1].strip())
    if not msgs and d.get("message"):
        msgs.append(str(d["message"]))
    import re
    txt = re.sub(r"<[^>]+>", "", " ".join(m for m in msgs if m)) or f"HTTP {status}"
    return txt[:400]


class Client:
    def __init__(self, s):
        if not s["url"] or not s["key"] or not s.get("secret"):
            raise ErpError(0, "ERPNext is not set up: address, API key and API secret (Parameters > Finance > ERPNext)")
        self.base = s["url"]
        self.auth = f"token {s['key']}:{s['secret']}"

    def call(self, method, path, params=None, body=None, timeout=30):
        url = self.base + path
        if params:
            url += "?" + urllib.parse.urlencode({k: (json.dumps(v) if isinstance(v, (list, dict)) else v)
                                                 for k, v in params.items()})
        headers = {"Authorization": self.auth, "Accept": "application/json"}
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        try:
            status, raw = TRANSPORT(method, url, headers, data, timeout)
        except (urllib.error.URLError, OSError, ValueError) as e:
            raise ErpError(0, f"ERPNext not reachable at {self.base}: {getattr(e, 'reason', e)}")
        if status in (401, 403):
            raise ErpError(status, "ERPNext refused the API key / secret, or the user lacks the permission: "
                           + _frappe_msg(raw, status))
        if status >= 300:
            raise ErpError(status, _frappe_msg(raw, status))
        try:
            return json.loads(raw or b"{}")
        except ValueError:
            raise ErpError(status, "ERPNext answered something that is not JSON — is the address right?")

    def get_list(self, doctype, filters=None, fields=None, limit=0):
        p = {"fields": fields or ["name"], "limit_page_length": limit}
        if filters:
            p["filters"] = filters
        return self.call("GET", f"/api/resource/{urllib.parse.quote(doctype)}", p).get("data") or []

    def get_doc(self, doctype, name):
        try:
            return self.call("GET", f"/api/resource/{urllib.parse.quote(doctype)}/{urllib.parse.quote(name, safe='')}").get("data")
        except ErpError as e:
            if e.status == 404:
                return None
            raise

    def insert(self, doctype, doc):
        return self.call("POST", f"/api/resource/{urllib.parse.quote(doctype)}", body=doc).get("data") or {}


# ═════════════════════════════ Parties ═════════════════════════════

def ensure_party(conn, cl: Client, s, code, ptype, cache):
    """The ERPNext Customer / Supplier of a third party: the one linked, else one with the same name
    (linked now), else created. Two with the same name: an error — link it by hand."""
    k = (ptype, code)
    if k in cache:
        return cache[k]
    col = "erpc" if ptype == "Customer" else "erps"
    t = conn.execute(f"SELECT id, code, name, vatn, {col} AS ext FROM trd WHERE code = ?", (code,)).fetchone()
    if not t:
        raise ErpError(0, f"third party {code} not found")
    name = t["ext"]
    if name and not cl.get_doc(ptype, name):
        name = None                                   # deleted / renamed in ERPNext: find it again
    if not name:
        field = "customer_name" if ptype == "Customer" else "supplier_name"
        found = cl.get_list(ptype, [[field, "=", t["name"]]], ["name"])
        if len(found) > 1:
            raise ErpError(0, f"{len(found)} ERPNext {ptype.lower()}s are called “{t['name']}” — link {code} to the right one "
                              f"(Parameters > Finance > ERPNext > Third parties)")
        if found:
            name = found[0]["name"]
        else:
            doc = {field: t["name"], "tax_id": t["vatn"] or None}
            if ptype == "Customer":
                doc.update(customer_type="Company", customer_group=s["cgroup"], territory=s["territory"])
            else:
                doc.update(supplier_type="Company", supplier_group=s["sgroup"])
            name = cl.insert(ptype, {k2: v for k2, v in doc.items() if v is not None})["name"]
        with audit.track(conn, "trd", "id = ?", (t["id"],), key=("code",)):
            conn.execute(f"UPDATE trd SET {col} = ? WHERE id = ?", (name, t["id"]))
            conn.commit()
    cache[k] = name
    return name


# ═════════════════════════════ Freyja -> ERPNext: the invoice entries ═════════════════════════════

def waiting(conn, s, limit=BATCH):
    """Invoice entries not in ERPNext yet, dated from the start date, oldest first."""
    return conn.execute("SELECT h.*, t.code AS own_code FROM jeh h JOIN trd t ON t.id = h.own "
                        "WHERE h.src = 'INV' AND h.erp IS NULL AND h.ddoc >= ? ORDER BY h.id LIMIT ?",
                        (s["from"] or "0000", limit)).fetchall()


def build_je(conn, cl: Client, s, m, h, pcache):
    """The ERPNext Journal Entry of one Freyja entry (raises ErpError with what is missing)."""
    own = h["own"]
    company = _pick(m, "CO", None, h["own_code"])
    if not company:
        raise ErpError(0, f"no ERPNext company for {h['own_code']} (ERPNext > Companies)")
    dflt_cc = _pick(m, "CC", None, h["own_code"])
    inv = conn.execute("SELECT type, ddue, ref FROM inh WHERE id = ?", (h["sid"],)).fetchone()
    rows, missing = [], []
    for l in conn.execute("SELECT * FROM jel WHERE jeh = ? ORDER BY line", (h["id"],)):
        acc = _pick(m, "ACC", own, l["acc"])
        if not acc:
            missing.append(l["acc"])
            continue
        r = {"account": acc, "debit_in_account_currency": round(l["dr"] or 0, 2),
             "credit_in_account_currency": round(l["cr"] or 0, 2)}
        cc = (_pick(m, "DEP", own, l["dep"]) if l["dep"] else None) or dflt_cc
        if cc:
            r["cost_center"] = cc
        if l["flow"] in ("DEBTOR", "CREDITOR") and l["party"]:
            ptype = "Customer" if l["flow"] == "DEBTOR" else "Supplier"
            r["party_type"], r["party"] = ptype, ensure_party(conn, cl, s, l["party"], ptype, pcache)
        txt = l["txt"] or l["sku"]
        if txt:
            r["user_remark"] = txt
        rows.append(r)
    if missing:
        raise ErpError(0, "no ERPNext account for " + ", ".join(sorted(set(missing))) + " (ERPNext > Accounts)")
    doc = {"company": company, "posting_date": h["ddoc"], "voucher_type": "Journal Entry",
           "cheque_no": h["num"], "cheque_date": h["ddoc"],
           "user_remark": f"Freyja {h['snum'] or ''} — {h['txt'] or ''}".strip()[:500], "accounts": rows}
    if inv and inv["ddue"]:
        doc["due_date"] = inv["ddue"]
    if inv and inv["ref"] and inv["type"] in ("SI", "CN", "CI"):
        doc["bill_no"], doc["bill_date"] = inv["ref"], h["ddoc"]
    if s["submit"]:
        doc["docstatus"] = 1
    return doc


def push(conn, cl: Client, s, m):
    """Send the waiting invoice entries. Returns {sent, linked, errors}."""
    out = {"sent": 0, "linked": 0, "errors": 0}
    pcache = {}
    for h in waiting(conn, s):
        try:
            # already there (an answer lost on the way, a run interrupted)? link it, never create it twice
            there = cl.get_list("Journal Entry", [["cheque_no", "=", h["num"]], ["docstatus", "<", 2]], ["name"])
            if there:
                name = there[0]["name"]
                out["linked"] += 1
            else:
                name = cl.insert("Journal Entry", build_je(conn, cl, s, m, h, pcache))["name"]
                out["sent"] += 1
            conn.execute("UPDATE jeh SET erp = ?, erpd = ?, erpe = NULL WHERE id = ?", (name, auth.now(), h["id"]))
        except ErpError as e:
            out["errors"] += 1
            conn.execute("UPDATE jeh SET erpe = ? WHERE id = ?", (e.msg[:400], h["id"]))
            if e.status == 0 and "not reachable" in e.msg:
                conn.commit()
                raise
        conn.commit()
    return out


# ═════════════════════════════ ERPNext -> Freyja: paid ═════════════════════════════

def _invoices_to_check(conn):
    """Invoices with entries in ERPNext that are open, ticked by this connector (to take a cancelled
    payment back), or ticked at the counter in the last 90 days (to list what ERPNext still sees open)."""
    since = date.fromordinal(date.today().toordinal() - 90).isoformat()
    rows = conn.execute(
        "SELECT i.id, i.num, i.type, i.fpay, COALESCE(i.perp, 0) AS perp, i.dpay, t.code AS tcode, "
        "group_concat(h.erp) AS jes FROM inh i JOIN trd t ON t.id = i.trd "
        "JOIN jeh h ON h.src = 'INV' AND h.sid = i.id AND h.erp IS NOT NULL "
        "WHERE i.type IN ('CU','CC','SI','CN','CI') AND (i.fpay = 0 OR i.perp = 1 OR COALESCE(i.dpay, '') >= ?) "
        "GROUP BY i.id ORDER BY i.id", (since,)).fetchall()
    return rows


def pull(conn, cl: Client):
    """Read the outstanding amount of every invoice from the ERPNext Payment Ledger and tick / untick.
    Returns {checked, ticked, unticked, open_counter: [...]}."""
    invs = _invoices_to_check(conn)
    by_je = {}
    for i in invs:
        for je in (i["jes"] or "").split(","):
            if je:
                by_je[je] = i["id"]
    ple = {}                                             # inh id -> {"rows": n, "out": sum, "pays": set, "last": date}
    names = list(by_je)
    for n in range(0, len(names), 50):
        chunk = names[n:n + 50]
        for p in cl.get_list("Payment Ledger Entry",
                             [["against_voucher_type", "=", "Journal Entry"], ["against_voucher_no", "in", chunk],
                              ["delinked", "=", 0]],
                             ["against_voucher_no", "voucher_type", "voucher_no", "amount", "posting_date"]):
            iid = by_je.get(p["against_voucher_no"])
            if iid is None:
                continue
            d = ple.setdefault(iid, {"rows": 0, "out": 0.0, "pays": [], "last": None})
            d["rows"] += 1
            d["out"] += float(p.get("amount") or 0)
            if p.get("voucher_no") not in by_je:          # a payment / reconciliation, not our own entry
                if p["voucher_no"] not in d["pays"]:
                    d["pays"].append(p["voucher_no"])
                pd = str(p.get("posting_date") or "")[:10]
                d["last"] = max(d["last"] or pd, pd)
    out = {"checked": len(invs), "ticked": 0, "unticked": 0, "open_counter": []}
    for i in invs:
        d = ple.get(i["id"])
        if not d:                                        # not submitted in ERPNext yet (draft): nothing to say
            continue
        left = round(d["out"], 2)
        conn.execute("UPDATE inh SET eout = ?, echk = ? WHERE id = ?", (left, auth.now(), i["id"]))
        settled = abs(left) < EPS
        if settled and not i["fpay"]:
            with audit.track(conn, "inh", "id = ?", (i["id"],)):
                conn.execute("UPDATE inh SET fpay = 1, perp = 1, dpay = ?, pref = ?, pusr = NULL WHERE id = ?",
                             (d["last"] or date.today().isoformat(), ("ERPNext " + ", ".join(d["pays"]))[:80], i["id"]))
                conn.commit()
            out["ticked"] += 1
        elif not settled and i["fpay"] and i["perp"]:
            with audit.track(conn, "inh", "id = ?", (i["id"],)):
                conn.execute("UPDATE inh SET fpay = 0, perp = 0, dpay = NULL, pref = NULL, pusr = NULL WHERE id = ?", (i["id"],))
                conn.commit()
            out["unticked"] += 1
        elif not settled and i["fpay"] and not i["perp"]:
            out["open_counter"].append({"num": i["num"], "party": i["tcode"], "left": left, "dpay": i["dpay"]})
    conn.commit()
    return out


# ═════════════════════════════ The run ═════════════════════════════

def sync(conn, who=None):
    """Post what is pending (finance), send the invoice entries, read the payments back."""
    s = settings(conn, secret=True)
    out = {"ran": auth.now(), "posted": 0, "sent": 0, "linked": 0, "errors": 0, "checked": 0, "ticked": 0,
           "unticked": 0, "open_counter": [], "error": None}
    try:
        check_mode(conn, s)
        r = finance.run(conn, who=who)
        out["posted"] = r["posted"]
        cl = Client(s)
        out.update(push(conn, cl, s, maps(conn)))
        p = pull(conn, cl)
        out.update({k: p[k] for k in ("checked", "ticked", "unticked", "open_counter")})
    except (ErpError, HTTPException) as e:
        out["error"] = getattr(e, "msg", None) or str(getattr(e, "detail", e))
    except Exception as e:                               # the sync never stops the server
        out["error"] = f"{type(e).__name__}: {e}"
    conn.execute("INSERT INTO cfg (key, val) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET val = excluded.val",
                 (LAST, json.dumps(out)))
    conn.commit()
    return out


def check_mode(conn, s=None):
    if finance.settings(conn)["perpetual"]:
        raise HTTPException(400, "The ERPNext connector sends invoices only: set Parameters > Finance > Settings > "
                                 "Stock in the books to “Periodic” first")


def due(conn, now=None):
    s = settings(conn)
    if not s["on"]:
        return False
    last = (s["last"] or {}).get("ran")
    if not last:
        return True
    now = now or datetime.utcnow()
    try:
        t = datetime.strptime(last[:16], "%Y-%m-%d %H:%M")
    except ValueError:
        return True
    return (now - t).total_seconds() >= s["every"] * 60


def tick():
    """Called every minute by the server (main.py)."""
    conn = get_conn()
    try:
        if due(conn):
            sync(conn)
    finally:
        conn.close()


# ═════════════════════════════ Screens ═════════════════════════════

def _overview(conn):
    s = settings(conn)
    owns = [dict(r) for r in conn.execute("SELECT id, code, name FROM trd WHERE role LIKE '%O%' ORDER BY code")]
    m = maps(conn)
    accs = [dict(r) for r in conn.execute(
        "SELECT DISTINCT a.code, a.name FROM gla a WHERE a.fact = 1 AND (a.code IN (SELECT DISTINCT acc FROM jel l JOIN jeh h "
        "ON h.id = l.jeh WHERE h.src = 'INV') OR a.code IN (SELECT acc FROM gld WHERE flow IN ('SALE','SDISC','DEBTOR','CREDITOR',"
        "'PUR','PURSRV','ROUND')) OR a.code IN (SELECT acc FROM gtx WHERE acc IS NOT NULL) OR a.code IN (SELECT acc2 FROM gtx "
        "WHERE acc2 IS NOT NULL)) ORDER BY a.code")]
    deps = [dict(r) for r in conn.execute("SELECT DISTINCT code, name FROM dep ORDER BY code")]
    st = s["from"] or "0000"
    errors = [dict(r) for r in conn.execute(
        "SELECT h.num, h.snum, h.ddoc, t.code AS own_code, h.erpe FROM jeh h JOIN trd t ON t.id = h.own "
        "WHERE h.src = 'INV' AND h.erp IS NULL AND h.erpe IS NOT NULL AND h.ddoc >= ? ORDER BY h.id LIMIT 200", (st,))]
    n_wait = conn.execute("SELECT COUNT(*) FROM jeh WHERE src = 'INV' AND erp IS NULL AND ddoc >= ?", (st,)).fetchone()[0]
    n_sent = conn.execute("SELECT COUNT(*) FROM jeh WHERE erp IS NOT NULL").fetchone()[0]
    parties = [dict(r) for r in conn.execute(
        "SELECT code, name, role, erpc, erps FROM trd WHERE (instr(role, 'C') > 0 OR instr(role, 'S') > 0 OR instr(role, 'P') > 0 "
        "OR instr(role, 'M') > 0 OR instr(role, 'T') > 0) AND (erpc IS NOT NULL OR erps IS NOT NULL OR code IN "
        "(SELECT DISTINCT party FROM jel l JOIN jeh h ON h.id = l.jeh WHERE h.src = 'INV' AND l.party IS NOT NULL)) ORDER BY code")]
    return s | {"perpetual": finance.settings(conn)["perpetual"], "base": currency.base_code(conn),
                "companies": [{"code": o["code"], "name": o["name"], "company": _pick(m, "CO", None, o["code"]) or "",
                               "cc": _pick(m, "CC", None, o["code"]) or ""} for o in owns],
                "accounts": [a | {"ext": m["ACC"].get((None, a["code"]), "")} for a in accs],
                "departments": [d | {"ext": m["DEP"].get((None, d["code"]), "")} for d in deps],
                "waiting": n_wait, "sent": n_sent, "errors": errors, "parties": parties}


@router.get("/api/finance/erpnext")
def overview():
    conn = get_conn()
    try:
        return _overview(conn)
    finally:
        conn.close()


class ErpSettingsIn(BaseModel):
    on: bool = False
    url: Optional[str] = None
    key: Optional[str] = None
    secret: Optional[str] = None       # empty = keep the one saved
    submit: bool = True
    every: int = 15
    dfrom: Optional[str] = None
    cgroup: Optional[str] = None
    sgroup: Optional[str] = None
    territory: Optional[str] = None


@router.put("/api/finance/erpnext/settings")
def save_settings(body: ErpSettingsIn):
    conn = get_conn()
    try:
        url = (body.url or "").strip().rstrip("/")
        if url and not url.lower().startswith(("https://", "http://")):
            raise HTTPException(400, "The ERPNext address starts with https:// (e.g. https://erp.example.ie)")
        if body.dfrom:
            try:
                date.fromisoformat(body.dfrom)
            except ValueError:
                raise HTTPException(400, "Send from: a date like 2026-10-01")
        if body.on:
            check_mode(conn)
            if not url or not (body.key or "").strip():
                raise HTTPException(400, "Switching it on needs the ERPNext address and API key")
            if not body.dfrom:
                raise HTTPException(400, "Switching it on needs a “Send from” date: entries dated before stay out of ERPNext")
            if not (body.secret or "").strip() and not settings(conn)["secret_set"]:
                raise HTTPException(400, "Switching it on needs the API secret")
        vals = {"fin.erp.on": "1" if body.on else "0", "fin.erp.url": url, "fin.erp.key": (body.key or "").strip(),
                "fin.erp.submit": "1" if body.submit else "0", "fin.erp.every": str(max(5, min(1440, body.every or 15))),
                "fin.erp.from": body.dfrom or "", "fin.erp.cgroup": (body.cgroup or "").strip() or CFG["fin.erp.cgroup"],
                "fin.erp.sgroup": (body.sgroup or "").strip() or CFG["fin.erp.sgroup"],
                "fin.erp.territory": (body.territory or "").strip() or CFG["fin.erp.territory"]}
        with audit.track(conn, "cfg", f"key LIKE 'fin.erp.%' AND key NOT IN ('{SECRET}', '{LAST}')", key=("key",)):
            for k, v in vals.items():
                conn.execute("INSERT INTO cfg (key, val) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET val = excluded.val", (k, v))
            conn.commit()
        if (body.secret or "").strip():                 # never in the change log
            conn.execute("INSERT INTO cfg (key, val) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET val = excluded.val",
                         (SECRET, body.secret.strip()))
            audit.write(conn, "cfg", SECRET, "val", None, "(changed)")
            conn.commit()
        return _overview(conn)
    finally:
        conn.close()


class MapIn(BaseModel):
    kind: str                          # CO / CC / ACC / DEP
    code: str                          # own company code / account code / department code
    ext: Optional[str] = None          # the ERPNext name (empty = remove)


@router.put("/api/finance/erpnext/maps")
def save_maps(rows: List[MapIn]):
    conn = get_conn()
    try:
        with audit.track(conn, "erm", key=("kind", "own", "code")):
            for r in rows:
                kind = (r.kind or "").upper()
                if kind not in MAP_KINDS or not (r.code or "").strip():
                    raise HTTPException(400, "A mapping: kind CO / CC / ACC / DEP and a code")
                code, ext = r.code.strip(), (r.ext or "").strip()
                conn.execute("DELETE FROM erm WHERE kind = ? AND own IS NULL AND code = ?", (kind, code))
                if ext:
                    conn.execute("INSERT INTO erm (kind, own, code, ext) VALUES (?, NULL, ?, ?)", (kind, code, ext))
            conn.commit()
        return _overview(conn)
    finally:
        conn.close()


class PartyIn(BaseModel):
    erpc: Optional[str] = None
    erps: Optional[str] = None


@router.put("/api/finance/erpnext/parties/{code}")
def link_party(code: str, body: PartyIn):
    """Link a third party to its ERPNext customer / supplier by hand (empty = unlink: found again next time)."""
    conn = get_conn()
    try:
        t = conn.execute("SELECT id FROM trd WHERE code = ?", (code,)).fetchone()
        if not t:
            raise HTTPException(404, f"Third party {code} not found")
        with audit.track(conn, "trd", "id = ?", (t["id"],), key=("code",)):
            conn.execute("UPDATE trd SET erpc = ?, erps = ? WHERE id = ?",
                         ((body.erpc or "").strip() or None, (body.erps or "").strip() or None, t["id"]))
            conn.commit()
        return _overview(conn)
    finally:
        conn.close()


@router.post("/api/finance/erpnext/test")
def test_connection():
    """Who we are in ERPNext, its companies and their currency."""
    conn = get_conn()
    try:
        s = settings(conn, secret=True)
        try:
            cl = Client(s)
            user = cl.call("GET", "/api/method/frappe.auth.get_logged_user").get("message")
            comps = cl.get_list("Company", fields=["name", "abbr", "default_currency"])
        except ErpError as e:
            raise HTTPException(400, e.msg)
        base = currency.base_code(conn)
        return {"user": user, "companies": comps,
                "warnings": [f"{c['name']} keeps its books in {c['default_currency']}, Freyja posts in {base}"
                             for c in comps if c.get("default_currency") and base and c["default_currency"] != base]}
    finally:
        conn.close()


@router.get("/api/finance/erpnext/lookup")
def lookup(kind: str, company: Optional[str] = None):
    """ERPNext names to pick from: accounts / cost centres (of a company), companies."""
    conn = get_conn()
    try:
        s = settings(conn, secret=True)
        try:
            cl = Client(s)
            if kind == "company":
                return [r["name"] for r in cl.get_list("Company")]
            f = [["is_group", "=", 0]] + ([["company", "=", company]] if company else [])
            if kind == "account":
                return [r["name"] for r in cl.get_list("Account", f + [["disabled", "=", 0]], ["name"])]
            if kind == "cost_center":
                return [r["name"] for r in cl.get_list("Cost Center", f, ["name"])]
        except ErpError as e:
            raise HTTPException(400, e.msg)
        raise HTTPException(400, "kind = company, account or cost_center")
    finally:
        conn.close()


@router.post("/api/finance/erpnext/run")
def run_now(request: Request):
    conn = get_conn()
    try:
        return sync(conn, who=auth.me_id(request))
    finally:
        conn.close()
