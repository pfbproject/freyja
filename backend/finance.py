"""Freyja — finance: the posting engine and the exports to the accounting.

The software does not keep the books. It hands the accountant clean, balanced,
locked journal entries (jeh / jel), in the base currency, and lets them go out
in export batches (a CSV file, a pull API). Nothing is ever edited: when a
document changes after it was posted (a line cancelled, a landed cost that
arrived, a report cancelled), posting again writes a CORRECTION — the difference
between what the document should have posted and what it did, key by key.

What posts (perpetual stock — Parameters > Finance can switch to invoices only):

  Customer invoice CU     Dr debtors (with VAT)   Cr sales per line, Cr VAT per rate   (credit note CC: the reverse)
  Supplier invoice SI     Dr GRNI at the PO price, Dr landed accrual the price difference, Dr VAT
                          Cr creditors                                                  (CN: the reverse)
  Cost invoice CI         Dr landed accrual (allocated to receipts) or services bought, Dr VAT, Cr creditors
  Receipt RS              Dr stock (at the landed estimate)  Cr GRNI (PO price)  Cr landed accrual (the estimate)
  Return to supplier RT   Dr GRNI  Dr price variance  Cr stock
  Delivery DC / return RC Dr cost of sales  Cr stock (a service: Cr labour absorbed)
  Adjustment AI / AO, OB  stock against stock adjustments / opening balances
  Transfer TR             stock to stock between locations (an own company to another: through intercompany)
  Material issue MI       Dr WIP  Cr stock          Production receipt MR   Dr stock  Cr WIP
  MO report (mcf)         Dr WIP  Cr machine / subcontracting absorbed, Cr labour absorbed
  MO close                Dr stock (the variance put on it) / manufacturing variance  Cr WIP
  Landed correction cva   Dr stock / cost of sales / adjustments  Cr landed accrual
  Rental settlement rna   Dr WIP / stock / manufacturing variance  Cr machine absorbed

The account of each line: its ACCOUNT FAMILY (part, fee type, cost type, labour
type — cod acc.fam) + its FLOW (cod acc.flow) + department + VAT regime + own
company, through the determination table gld: the most specific row wins
(VAT regime 8, department 4, family 2, company 1; empty = any). VAT by the tax
table gtx (side, VAT regime, rate -> tax code and account; reverse charge posts
input and output VAT both). A line whose key was posted once keeps its account
for every later correction, so changing a rule never moves what was posted.
"""
import csv
import io
import json
from pathlib import Path
from datetime import date, timedelta
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel

import audit
import auth
import currency
import numbering
from core import DB_PATH, get_conn, Day

router = APIRouter()

EPS = 0.005
WEIGHTS = {"vreg": 8, "dep": 4, "fam": 2, "own": 1}
DIMS = [("dep", "Department"), ("prj", "Project"), ("loc", "Plant / warehouse")]
CFG = {"fin.perpetual": "1", "fin.start": "", "fin.jnl.SAL": "SAL", "fin.jnl.PUR": "PUR", "fin.jnl.STK": "STK",
       "fin.jnl.MFG": "MFG", "fin.csv.sep": ",",
       "fin.auto": "0", "fin.auto.time": "02:00", "fin.auto.dir": "",
       "fin.dims": json.dumps([{"dim": "dep", "on": 1, "col": "Department"}, {"dim": "prj", "on": 1, "col": "Project"},
                               {"dim": "loc", "on": 0, "col": "Plant"}])}


def _r(x):
    return round((x or 0) + 0.0, 2)


def _today():
    return date.today().isoformat()


# ═════════════════════════════ Settings ═════════════════════════════

def settings(conn):
    rows = {r["key"]: r["val"] for r in conn.execute("SELECT key, val FROM cfg WHERE key LIKE 'fin.%'")}
    v = lambda k: rows.get(k, CFG.get(k)) if rows.get(k) is not None else CFG.get(k)
    try:
        dims = json.loads(v("fin.dims"))
    except (TypeError, ValueError):
        dims = json.loads(CFG["fin.dims"])
    known = {d["dim"] for d in dims}
    dims += [{"dim": k, "on": 0, "col": lab} for k, lab in DIMS if k not in known]
    return {"perpetual": v("fin.perpetual") != "0", "start": v("fin.start") or "",
            "jnl": {k: v(f"fin.jnl.{k}") or k for k in ("SAL", "PUR", "STK", "MFG")},
            "dims": dims, "sep": v("fin.csv.sep") or ",",
            "auto": v("fin.auto") == "1", "auto_time": v("fin.auto.time") or "02:00",
            "auto_dir": v("fin.auto.dir") or "", "auto_dir_default": str(AUTO_DIR),
            "auto_last": _json(rows.get("fin.auto.last")),
            "closes": [dict(r) for r in conn.execute(
                "SELECT id, code, name, fclo FROM trd WHERE role LIKE '%O%' ORDER BY code")]}


# next to the database (data\exports), never inside the program folder: an installed
# Freyja cannot write there, and it would not be in the backups.
AUTO_DIR = DB_PATH.parent / "exports"


def _json(v):
    try:
        return json.loads(v) if v else None
    except ValueError:
        return None


def close_date(conn, own):
    r = conn.execute("SELECT fclo FROM trd WHERE id = ?", (own,)).fetchone()
    return r["fclo"] if r and r["fclo"] else None


# ═════════════════════════════ Families, accounts, VAT ═════════════════════════════

def part_family(conn, sku, cache):
    if not sku:
        return None
    k = ("p", sku)
    if k not in cache:
        p = conn.execute("SELECT afam, ptyp FROM par WHERE sku = ?", (sku,)).fetchone()
        t = ((p["ptyp"] if p else None) or "B").upper()
        cache[k] = (p["afam"] if p and p["afam"] else
                    {"S": "SERVICE", "M": "MADE", "BM": "MADE", "K": "KIT"}.get(t, "GOODS"))
    return cache[k]


def code_family(conn, dom, code, cache):
    k = (dom, code)
    if k not in cache:
        c = conn.execute("SELECT afam FROM cod WHERE dom = ? AND code = ?", (dom, code)).fetchone() if code else None
        dflt = {"orl.fee": {"SUB": "SUBCON", "RNT": "RENTAL", "RNX": "RENTAL", "LAB": "SERVICE"}.get(code, "FEE"),
                "inl.ctype": "FREIGHT"}.get(dom)
        cache[k] = (c["afam"] if c and c["afam"] else dflt)
    return cache[k]


def lab_family(conn, lab_id, cache):
    k = ("lab", lab_id)
    if k not in cache:
        r = conn.execute("SELECT afam FROM lab WHERE id = ?", (lab_id,)).fetchone()
        cache[k] = r["afam"] if r and r["afam"] else "SERVICE"
    return cache[k]


def resolve(conn, own, flow, fam=None, dep=None, vreg=None, rules=None):
    """The account of a line, and the rule that gave it (None, None = no rule)."""
    rules = rules if rules is not None else [dict(r) for r in conn.execute("SELECT * FROM gld")]
    best, score = None, -1
    for g in rules:
        if g["flow"] != flow:
            continue
        if (g["own"] is not None and g["own"] != own) or (g["fam"] and g["fam"] != fam) or \
                (g["dep"] is not None and g["dep"] != dep) or (g["vreg"] and g["vreg"] != vreg):
            continue
        s = WEIGHTS["vreg"] * bool(g["vreg"]) + WEIGHTS["dep"] * (g["dep"] is not None) + \
            WEIGHTS["fam"] * bool(g["fam"]) + WEIGHTS["own"] * (g["own"] is not None)
        if s > score or (s == score and g["id"] < best["id"]):
            best, score = g, s
    return (best["acc"], best) if best else (None, None)


def tax_of(conn, own, side, vreg, rate, taxes=None):
    taxes = taxes if taxes is not None else [dict(r) for r in conn.execute("SELECT * FROM gtx")]
    best, score = None, -1
    for t in taxes:
        if t["side"] != side or t["vreg"] != (vreg or "DOM"):
            continue
        if t["own"] is not None and t["own"] != own:
            continue
        if t["rate"] is not None and abs(t["rate"] - (rate or 0)) > 1e-6:
            continue
        s = 2 * (t["rate"] is not None) + (t["own"] is not None)
        if s > score:
            best, score = t, s
    return best


def purchase_vat(conn, own, vreg, rate_bases):
    """What a supplier should charge: [(rate, base)] (invoice currency) -> {charged, lines: [...]}.
    Reverse charge (self-assessed) and rates without a VAT account charge nothing."""
    out, tot = [], 0.0
    taxes = [dict(r) for r in conn.execute("SELECT * FROM gtx")]
    for rate, base in sorted(rate_bases.items()):
        t = tax_of(conn, own, "P", vreg or "DOM", rate, taxes)
        self_ = bool(t and t["fself"])
        v = _r(base * rate / 100) if (t and t["acc"] and not self_) else 0.0
        tot += v
        out.append({"rate": rate, "base": _r(base), "vat": v, "code": t["code"] if t else None, "self": self_,
                    "none": not self_ and not (t and t["acc"])})
    return {"charged": _r(tot), "lines": out, "vreg": vreg or "DOM"}


def vat_rate_of_class(conn, cls, cache):
    k = ("vat", cls or "STD")
    if k not in cache:
        r = conn.execute("SELECT num FROM cod WHERE dom = 'vat.cls' AND code = ?", (cls or "STD",)).fetchone()
        cache[k] = float(r["num"]) if r and r["num"] is not None else 0.0
    return cache[k]


# ═════════════════════════════ What a document should post ═════════════════════════════
# A builder returns a list of postings: {own, date, jnl, txt, snum, lines: [...]}. A line:
#   rkey (unique in its document), flow, fam, dep (id), amt (+ debit / - credit, base currency),
#   party, sku, prj, loc, dep_code, vcod, vbase, cur, famt, txt, acc (VAT lines: given)

class Ctx:
    def __init__(self, conn):
        self.conn = conn
        self.cache = {}
        self.base = currency.base_code(conn)
        self.set = settings(conn)
        self.rules = [dict(r) for r in conn.execute("SELECT * FROM gld")]
        self.taxes = [dict(r) for r in conn.execute("SELECT * FROM gtx")]
        self.deps = {r["id"]: r["code"] for r in conn.execute("SELECT id, code FROM dep")}
        self.prjs = {r["id"]: r["num"] for r in conn.execute("SELECT id, num FROM prj")}
        self.locs = {r["id"]: dict(r) for r in conn.execute("SELECT id, full, trd, cur FROM loc")}
        self.trds = {r["id"]: dict(r) for r in conn.execute("SELECT id, code, name, vreg, role FROM trd")}

    def b(self, amount, cur):
        return currency.to_base(self.conn, amount or 0, cur or self.base) or 0.0

    def loc_cur(self, loc):
        l = self.locs.get(loc)
        return (l and l["cur"]) or self.base


def _line(rkey, flow, amt, **kw):
    d = {"rkey": rkey, "flow": flow, "amt": amt, "fam": None, "dep": None, "party": None, "sku": None, "prj": None,
         "loc": None, "vcod": None, "vbase": None, "cur": None, "famt": None, "txt": None, "acc": None}
    d.update(kw)
    return d


def build_inv(x: Ctx, inh_id):
    conn = x.conn
    h = conn.execute("SELECT i.*, t.code AS tcode, t.name AS tname, t.vreg AS tvreg FROM inh i JOIN trd t ON t.id = i.trd "
                     "WHERE i.id = ?", (inh_id,)).fetchone()
    if not h or (h["type"] == "SI" and h["mst"] == "W"):
        return []
    own = h["own"] or (conn.execute("SELECT own FROM orh WHERE id = ?", (h["orh"],)).fetchone() or [None])[0]
    if own is None:
        loc = conn.execute("SELECT m.loc FROM inl x JOIN mvl ml ON ml.id = x.mvl JOIN mvh m ON m.id = ml.mvh "
                           "WHERE x.inh = ? LIMIT 1", (inh_id,)).fetchone()
        own = x.locs.get(loc["loc"], {}).get("trd") if loc else None
    if own is None:
        own = next((t["id"] for t in x.trds.values() if "O" in (t["role"] or "")), None)
    cur = h["cur"] or x.base
    dep_h = h["dep"]
    lines = []
    if h["type"] in ("CU", "CC"):
        import billing
        f = billing.full(conn, inh_id)
        vreg = f["vreg"] or "DOM"
        sg = 1 if h["type"] == "CU" else -1
        for l in f["lines"]:
            if l["ltyp"] not in ("P", "F", "D") or not l["amount"]:
                continue
            ol = conn.execute("SELECT prj, loc, fee FROM orl WHERE id = ?", (l["orl"],)).fetchone() if l["orl"] else None
            if l["ltyp"] == "P":
                flow, fam = "SALE", part_family(conn, l["sku"], x.cache)
            elif l["ltyp"] == "F":
                flow, fam = "SALE", code_family(conn, "orl.fee", ol["fee"] if ol else None, x.cache)
            else:
                flow, fam = "SDISC", None
            lines.append(_line(f"L{l['id']}", flow, -sg * x.b(l["amount"], cur), fam=fam, dep=l["dep"] or dep_h,
                               sku=l["sku"], prj=ol["prj"] if ol else None, loc=ol["loc"] if ol else None,
                               txt=(l["sku"] or l["txt"] or "")[:60], vreg=vreg))
        vat_total = 0.0
        for v in f["vat_lines"]:
            t = tax_of(conn, own, "S", vreg, v["rate"], x.taxes)
            if t is None:
                lines.append(_line(f"VAT:?{v['rate']}", "VATOUT", 0, acc=None, txt=f"no tax code for sales {vreg} {v['rate']:g}%",
                                   vreg=vreg, missing=f"No tax code for sales, VAT regime {vreg}, rate {v['rate']:g}%"))
                continue
            if t["acc"] and v["vat"]:
                lines.append(_line(f"VAT:{t['code']}", "VATOUT", -sg * x.b(v["vat"], cur), acc=t["acc"], vcod=t["code"],
                                   vbase=_r(sg * x.b(v["base"], cur)), dep=dep_h))
            vat_total += v["vat"]
        gross = f["total_net"] + vat_total
        lines.append(_line("DEBTOR", "DEBTOR", sg * x.b(gross, cur), party=h["tcode"], dep=dep_h,
                           cur=cur if cur != x.base else None, famt=_r(sg * gross) if cur != x.base else None,
                           txt=h["tname"][:60], vreg=vreg))
        text = f"{'Invoice' if sg > 0 else 'Credit note'} {h['num']} — {h['tcode']} {h['tname']}"
        return [{"own": own, "date": h["ddoc"], "jnl": "SAL", "txt": text, "snum": h["num"], "lines": lines}]

    # supplier side: SI / CN / CI
    vreg = h["tvreg"] or "DOM"
    sg = -1 if h["type"] == "CN" else 1
    perp = x.set["perpetual"]
    vat = {}                       # (rate) -> net base
    net_total = 0.0
    for l in conn.execute("SELECT x.*, p.vcls, p.ptyp FROM inl x LEFT JOIN par p ON p.sku = x.sku WHERE x.inh = ? ORDER BY x.line",
                          (inh_id,)).fetchall():
        amt_b = x.b(l["amt"], cur)
        net_total += amt_b
        if h["type"] == "CI":
            fam = code_family(conn, "inl.ctype", l["ctype"], x.cache)
            alloc = conn.execute("SELECT a.mvl, a.amt, ml.sku, ml.dep, m.loc, o.prj FROM coa a JOIN mvl ml ON ml.id = a.mvl "
                                 "JOIN mvh m ON m.id = ml.mvh LEFT JOIN orl o ON o.id = ml.orl WHERE a.inl = ? ORDER BY a.id",
                                 (l["id"],)).fetchall()
            flow = "LANDED" if (perp and alloc) else ("PUR" if (alloc and not perp) else "PURSRV")
            if alloc:
                # one line per receipt line it is allocated to: the part, project, department, plant of what it paid for
                tot = sum(a["amt"] for a in alloc) or 1.0
                done = 0.0
                for n, a in enumerate(alloc):
                    part = _r(amt_b * a["amt"] / tot) if n < len(alloc) - 1 else _r(amt_b - done)
                    done += part
                    lines.append(_line(f"L{l['id']}:A{a['mvl']}", flow, sg * part, fam=fam, dep=a["dep"] or l["dep"] or dep_h,
                                       party=h["tcode"], sku=a["sku"], prj=a["prj"], loc=a["loc"],
                                       txt=(l["ctype"] or "cost")[:60], vreg=vreg))
            else:
                lines.append(_line(f"L{l['id']}", flow, sg * amt_b, fam=fam, dep=l["dep"] or dep_h, party=h["tcode"],
                                   txt=(l["ctype"] or "cost")[:60], vreg=vreg))
            c = conn.execute("SELECT ref FROM cod WHERE dom = 'inl.ctype' AND code = ?", (l["ctype"],)).fetchone()
            cls = (c["ref"] if c and c["ref"] else ("EXE" if l["ctype"] == "CU" else "STD"))
            rate = vat_rate_of_class(conn, cls, x.cache)
        elif l["orl"] and l["spst"]:
            # 5.3 subcontracting: clears what the reports absorbed; the difference goes onto the MO (WIP) or,
            # the MO closed, to the manufacturing variance
            mo = conn.execute("SELECT m.* FROM orl o JOIN mop p ON p.id = o.mop JOIN orh m ON m.id = p.orh WHERE o.id = ?",
                              (l["orl"],)).fetchone()
            rate = vat_rate_of_class(conn, None, x.cache)
            dims = {"dep": l["dep"] or (mo["dep"] if mo else None) or dep_h, "prj": mo["prj"] if mo else None,
                    "loc": mo["loc"] if mo else None, "sku": mo["msku"] if mo else None, "party": h["tcode"]}
            if not perp:
                lines.append(_line(f"L{l['id']}", "PURSRV", sg * amt_b, fam="SUBCON", vreg=vreg, **dims))
            else:
                dif = _r(l["sdif"] or 0)
                lines.append(_line(f"L{l['id']}:ABS", "MACHABS", sg * (amt_b - dif), fam="SUBCON", vreg=vreg, **dims))
                if abs(dif) > EPS:
                    lines.append(_line(f"L{l['id']}:DIF", "WIP" if l["spst"] == "WIP" else "MFGVAR", sg * dif,
                                       fam=part_family(conn, mo["msku"], x.cache) if mo else None, vreg=vreg, **dims))
        else:
            fam = part_family(conn, l["sku"], x.cache)
            rate = vat_rate_of_class(conn, l["vcls"], x.cache)
            r = conn.execute("SELECT ml.id, ml.qty, ml.val, ml.orl, ml.dep, m.loc, COALESCE(m.rate, 1) AS rate, o.price AS po_price, "
                             "o.prj FROM mvl ml JOIN mvh m ON m.id = ml.mvh LEFT JOIN orl o ON o.id = ml.orl WHERE ml.id = ?",
                             (l["mvl"],)).fetchone() if l["mvl"] else None
            dims = {"dep": l["dep"] or (r["dep"] if r else None) or dep_h, "prj": r["prj"] if r else None,
                    "loc": r["loc"] if r else None, "sku": l["sku"], "party": h["tcode"]}
            if perp and h["type"] == "CN" and not l["mvl"]:
                # 1.1: credited on a warranty claim, nothing went back from stock: against the parts that were given away (AO)
                lines.append(_line(f"L{l['id']}", "ADJ", sg * amt_b, fam=fam, vreg=vreg, **dims))
            elif not perp:
                lines.append(_line(f"L{l['id']}", "PUR", sg * amt_b, fam=fam, vreg=vreg, **dims))
            else:
                unit = (r["po_price"] * r["rate"]) if (r and r["po_price"] is not None) else ((r["val"] or 0) if r else 0)
                cleared = x.b((l["qty"] or 0) * unit, x.loc_cur(r["loc"])) if r else amt_b
                lines.append(_line(f"L{l['id']}:GRNI", "GRNI", sg * cleared, fam=fam, vreg=vreg, **dims))
                diff = amt_b - cleared
                if abs(diff) > EPS:
                    # with a PO price the ERP puts the difference on the stock (landed correction): cleared there
                    flow = "LANDED" if (r and r["po_price"] is not None and h["type"] == "SI") else "PPV"
                    lines.append(_line(f"L{l['id']}:VAR", flow, sg * diff, fam=fam, vreg=vreg, **dims))
        vat[rate] = vat.get(rate, 0.0) + amt_b
    vat_total = 0.0
    charged = []                   # [tax row, base, vat] the supplier charges (not self-assessed)
    for rate, base in sorted(vat.items()):
        t = tax_of(conn, own, "P", vreg, rate, x.taxes)
        if t is None:
            lines.append(_line(f"VAT:?{rate}", "VATIN", 0, missing=f"No tax code for purchases, VAT regime {vreg}, rate {rate:g}%"))
            continue
        r_ = t["srate"] if (t["fself"] and t["srate"] is not None) else rate
        v = _r(base * r_ / 100)
        if t["fself"]:
            if t["acc"] and v:
                lines.append(_line(f"VAT:{t['code']}", "VATIN", sg * v, acc=t["acc"], vcod=t["code"], vbase=_r(sg * base), dep=dep_h))
                lines.append(_line(f"VAT:{t['code']}:RC", "VATOUT", -sg * v, acc=t["acc2"] or t["acc"], vcod=t["code"],
                                   vbase=_r(sg * base), dep=dep_h))
        elif t["acc"]:
            charged.append([t, base, v])
    typed = h["vat"] if "vat" in h.keys() else None
    if typed is not None:
        # 5.1: the VAT printed on their invoice is what posts; a difference with the calculation (rounding,
        # a part with the wrong VAT class) goes on the rate that carries the most
        tv = _r(x.b(typed, cur))
        diff = _r(tv - sum(c[2] for c in charged))
        if diff and charged:
            max(charged, key=lambda c: abs(c[1]))[2] = _r(max(charged, key=lambda c: abs(c[1]))[2] + diff)
        elif diff:
            t = next((g for g in sorted(x.taxes, key=lambda g: -(g["rate"] or 0)) if g["side"] == "P" and g["vreg"] == vreg
                      and g["acc"] and not g["fself"] and (g["own"] is None or g["own"] == own)), None)
            if t is None:
                lines.append(_line("VAT:?typed", "VATIN", 0, missing=f"VAT on the invoice but no purchase VAT account for VAT regime {vreg}"))
            else:
                charged.append([t, 0.0, tv])
    for t, base, v in charged:
        if v:
            lines.append(_line(f"VAT:{t['code']}", "VATIN", sg * v, acc=t["acc"], vcod=t["code"], vbase=_r(sg * base), dep=dep_h))
            vat_total += v
    gross = net_total + vat_total
    if typed is not None:
        famt = _r(-sg * ((h["amt"] or 0) + typed)) if cur != x.base else None
    else:
        famt = _r(-sg * (h["amt"] or 0) * gross / net_total) if (cur != x.base and net_total) else None
    lines.append(_line("CREDITOR", "CREDITOR", -sg * gross, party=h["tcode"], dep=dep_h, txt=h["tname"][:60],
                       cur=cur if cur != x.base else None, famt=famt, vreg=vreg))
    label = {"SI": "Supplier invoice", "CN": "Supplier credit note", "CI": "Cost invoice"}[h["type"]]
    text = f"{label} {h['num']}{' (' + h['ref'] + ')' if h['ref'] else ''} — {h['tcode']} {h['tname']}"
    return [{"own": own, "date": h["ddoc"] or (h["dcre"] or _today())[:10], "jnl": "PUR", "txt": text, "snum": h["num"],
             "lines": lines}]


INTERNAL = ("AI", "AO", "TR", "OB", "MI", "MR")


def build_mv(x: Ctx, mvh_id):
    conn = x.conn
    if not x.set["perpetual"]:
        return []
    m = conn.execute("SELECT m.*, t.code AS tcode FROM mvh m JOIN trd t ON t.id = m.trd WHERE m.id = ?", (mvh_id,)).fetchone()
    if not m:
        return []
    out = {}

    def post(own, date_, jnl):
        if own not in out:
            out[own] = {"own": own, "date": date_, "jnl": jnl, "snum": m["num"], "lines": [],
                        "txt": f"{m['num']} — {MV_NAME.get(m['type'], m['type'])}" + (f" {m['tcode']}" if m["type"] in ("RS", "RT", "DC", "RC") else "")}
        return out[own]

    mo_prj = None
    if m["mor"]:
        r = conn.execute("SELECT prj FROM orh WHERE id = ?", (m["mor"],)).fetchone()
        mo_prj = r["prj"] if r else None
    jnl = "MFG" if m["type"] in ("MI", "MR") else "STK"
    rows = conn.execute("SELECT ml.*, o.price AS po_price, o.prj AS oprj, h.own AS oown, p.ptyp FROM mvl ml "
                        "LEFT JOIN orl o ON o.id = ml.orl LEFT JOIN orh h ON h.id = o.orh LEFT JOIN par p ON p.sku = ml.sku "
                        "WHERE ml.mvh = ? AND ml.fcan = 0 ORDER BY ml.line", (mvh_id,)).fetchall()
    for l in rows:
        own = m["trd"] if m["type"] in INTERNAL else (l["oown"] or x.locs.get(m["loc"], {}).get("trd"))
        fam = part_family(conn, l["sku"], x.cache)
        svc = (l["ptyp"] or "").upper() == "S"
        q, v = l["qty"] or 0, l["val"] or 0
        lc = x.loc_cur(m["loc"])
        val = _r(x.b(q * v, lc))
        dims = {"fam": fam, "dep": l["dep"], "sku": l["sku"], "prj": l["oprj"] or mo_prj, "loc": m["loc"]}
        k = f"L{l['id']}"
        P = post(own, m["ddoc"], jnl)["lines"]
        t = m["type"]
        if t in ("RS", "RT"):
            unit = (l["po_price"] * (m["rate"] or 1)) if l["po_price"] is not None else v
            grni = _r(x.b(q * unit, lc))
            sg = 1 if t == "RS" else -1
            P.append(_line(f"{k}:STK", "PURSRV" if svc else "STOCK", sg * val, **dims))
            P.append(_line(f"{k}:GRNI", "GRNI", -sg * grni, party=m["tcode"], **dims))
            if abs(val - grni) > EPS:
                P.append(_line(f"{k}:LND", "LANDED" if t == "RS" else "PPV", -sg * (val - grni), **dims))
        elif t in ("DC", "RC"):
            sg = 1 if t == "DC" else -1
            P.append(_line(f"{k}:COGS", "COGS", sg * val, **dims))
            P.append(_line(f"{k}:STK", "LABABS" if svc else "STOCK", -sg * val, **dims))
        elif t in ("AI", "AO", "OB"):
            sg = -1 if t == "AO" else 1
            P.append(_line(f"{k}:STK", "STOCK", sg * val, **dims))
            P.append(_line(f"{k}:ADJ", "OPEN" if t == "OB" else "ADJ", -sg * val, **dims))
        elif t in ("MI", "MR"):
            sg = 1 if t == "MR" else -1
            P.append(_line(f"{k}:STK", "STOCK", sg * val, **dims))
            P.append(_line(f"{k}:WIP", "WIP", -sg * val, **dims))
        elif t == "TR":
            dest = m["dest"] or m["loc"]
            if dest == m["loc"]:
                continue                                    # a change of status or bin: no value moves
            dc = x.loc_cur(dest)
            val_in = _r(x.b(q * v * (m["rate"] or 1), dc))
            # 5.3: stock sent to a location held at a third party (consignment, a subcontractor)
            # stays ours — only a location of ANOTHER own company goes through intercompany
            dt = x.locs.get(dest, {}).get("trd")
            down = dt if dt and "O" in (x.trds.get(dt, {}).get("role") or "") else own
            P.append(_line(f"{k}:OUT", "STOCK", -val, **dims))
            if down == own:
                P.append(_line(f"{k}:IN", "STOCK", val_in, **{**dims, "loc": dest}))
                if abs(val_in - val) > EPS:
                    P.append(_line(f"{k}:FX", "ROUND", val - val_in, **dims))
            else:
                P.append(_line(f"{k}:ICO", "INTERCO", val, **dims))
                Q = post(down, m["ddoc"], jnl)["lines"]
                Q.append(_line(f"{k}:IN", "STOCK", val_in, **{**dims, "loc": dest}))
                Q.append(_line(f"{k}:ICO", "INTERCO", -val_in, **dims))
    return [p for p in out.values()]


MV_NAME = {"RS": "receipt from", "RT": "return to", "DC": "delivery to", "RC": "return from", "AI": "adjustment in",
           "AO": "adjustment out", "TR": "transfer", "OB": "opening balance", "MI": "material issue", "MR": "production receipt"}


def _mo(conn, mo_id):
    return conn.execute("SELECT o.*, p.afam, p.ptyp FROM orh o LEFT JOIN par p ON p.sku = o.msku WHERE o.id = ?", (mo_id,)).fetchone()


def build_mcf(x: Ctx, mcf_id):
    conn = x.conn
    if not x.set["perpetual"]:
        return []
    f = conn.execute("SELECT f.*, p.sub, p.ccn, p.opr, c.frent FROM mcf f LEFT JOIN mop p ON p.id = f.mop "
                     "LEFT JOIN ccn c ON c.id = p.ccn WHERE f.id = ?", (mcf_id,)).fetchone()
    if not f:
        return []
    h = _mo(conn, f["orh"])
    dims = {"dep": h["dep"], "prj": h["prj"], "loc": h["loc"], "sku": h["msku"]}
    lines = []
    if not f["fcan"]:
        mc = _r(f["mcost"])
        if mc:
            fam = "SUBCON" if f["sub"] else ("RENTAL" if f["frent"] else None)
            lines.append(_line("WIP:M", "WIP", mc, fam=part_family(conn, h["msku"], x.cache), **dims))
            lines.append(_line("ABS:M", "MACHABS", -mc, fam=fam, **dims))
        for c in conn.execute("SELECT lab, SUM(cost) AS cost FROM mcl WHERE mcf = ? GROUP BY lab", (mcf_id,)).fetchall():
            lc = _r(c["cost"])
            if lc:
                lines.append(_line(f"WIP:L{c['lab']}", "WIP", lc, fam=part_family(conn, h["msku"], x.cache), **dims))
                lines.append(_line(f"ABS:L{c['lab']}", "LABABS", -lc, fam=lab_family(conn, c["lab"], x.cache), **dims))
    return [{"own": h["own"], "date": f["ddoc"], "jnl": "MFG", "snum": h["num"], "lines": lines,
             "txt": f"{h['num']} op {f['opr'] or '—'} — reported {f['ddoc']}"}]


def build_moc(x: Ctx, mo_id):
    conn = x.conn
    if not x.set["perpetual"]:
        return []
    h = _mo(conn, mo_id)
    if not h or h["stat"] != "CLOSED" or not h["mvar"]:
        return []
    var = _r(h["mvar"])
    onstk = _r(h["mvst"]) if h["mvst"] is not None else var
    dims = {"dep": h["dep"], "prj": h["prj"], "loc": h["loc"], "sku": h["msku"], "fam": part_family(conn, h["msku"], x.cache)}
    lines = [_line("WIP", "WIP", -var, **dims)]
    if onstk:
        lines.append(_line("STK", "STOCK", onstk, **dims))
    if abs(var - onstk) > EPS:
        lines.append(_line("VAR", "MFGVAR", var - onstk, **dims))
    return [{"own": h["own"], "date": (h["mclo"] or _today())[:10], "jnl": "MFG", "snum": h["num"], "lines": lines,
             "txt": f"{h['num']} closed — variance {var:+,.2f}"}]


def build_cva(x: Ctx, cva_id):
    conn = x.conn
    if not x.set["perpetual"]:
        return []
    c = conn.execute("SELECT c.*, r.sku, r.dep, m.loc, h.own, o.prj, d.dep AS ddep FROM cva c JOIN mvl r ON r.id = c.rcv "
                     "JOIN mvh m ON m.id = r.mvh LEFT JOIN orl o ON o.id = r.orl LEFT JOIN orh h ON h.id = o.orh "
                     "LEFT JOIN mvl d ON d.id = c.dlv WHERE c.id = ?", (cva_id,)).fetchone()
    if not c:
        return []
    own = c["own"] or x.locs.get(c["loc"], {}).get("trd")
    amt = _r(x.b(c["amt"], x.loc_cur(c["loc"])))
    if not amt:
        return []
    flow = "COGS" if c["dlv"] else ("ADJ" if (c["note"] or "").startswith("left the location") else "STOCK")
    dims = {"fam": part_family(conn, c["sku"], x.cache), "dep": c["ddep"] or c["dep"], "sku": c["sku"], "prj": c["prj"],
            "loc": c["loc"]}
    num = conn.execute("SELECT m.num FROM mvl r JOIN mvh m ON m.id = r.mvh WHERE r.id = ?", (c["rcv"],)).fetchone()
    return [{"own": own, "date": c["ddoc"], "jnl": "STK", "snum": num["num"] if num else None,
             "txt": f"Landed cost correction {num['num'] if num else ''} {c['sku']}",
             "lines": [_line("D", flow, amt, **dims), _line("C", "LANDED", -amt, **dims)]}]


def build_rna(x: Ctx, rna_id):
    conn = x.conn
    if not x.set["perpetual"]:
        return []
    a = conn.execute("SELECT a.*, r.num, r.dset, r.stat FROM rna a JOIN rnt r ON r.id = a.rnt WHERE a.id = ?", (rna_id,)).fetchone()
    if not a or a["stat"] != "SETTLED" or abs(a["adj"] or 0) < EPS:
        return []
    h = _mo(conn, a["mo"])
    post = a["post"] or ("STK" if (h["stat"] == "CLOSED" and (h["mclo"] or "") < (a["dset"] or "")) else "WIP")
    flow = {"WIP": "WIP", "STK": "STOCK", "VAR": "MFGVAR"}[post]
    adj = _r(a["adj"])
    dims = {"dep": h["dep"], "prj": h["prj"], "loc": h["loc"], "sku": h["msku"]}
    return [{"own": h["own"], "date": (a["dset"] or _today())[:10], "jnl": "MFG", "snum": a["num"],
             "txt": f"Rental {a['num']} settled on {h['num']}",
             "lines": [_line("D", flow, adj, fam=part_family(conn, h["msku"], x.cache), **dims),
                       _line("C", "MACHABS", -adj, fam="RENTAL", **dims)]}]


BUILD = {"INV": build_inv, "MV": build_mv, "MCF": build_mcf, "MOC": build_moc, "CVA": build_cva, "RNA": build_rna}


def sources(conn, x: Ctx):
    """Every document that could post, from the start date on: (src, id, date)."""
    st = x.set["start"] or "0000"
    out = [("INV", r[0], r[1]) for r in conn.execute(
        "SELECT id, ddoc FROM inh WHERE COALESCE(ddoc, substr(dcre, 1, 10)) >= ? AND NOT (type = 'SI' AND mst = 'W')", (st,))]
    if x.set["perpetual"]:
        out += [("MV", r[0], r[1]) for r in conn.execute("SELECT id, ddoc FROM mvh WHERE ddoc >= ?", (st,))]
        out += [("MCF", r[0], r[1]) for r in conn.execute("SELECT id, ddoc FROM mcf WHERE ddoc >= ?", (st,))]
        out += [("MOC", r[0], r[1]) for r in conn.execute(
            "SELECT id, substr(mclo, 1, 10) FROM orh WHERE type = 'MO' AND stat = 'CLOSED' AND substr(mclo, 1, 10) >= ?", (st,))]
        out += [("CVA", r[0], r[1]) for r in conn.execute("SELECT id, ddoc FROM cva WHERE ddoc >= ?", (st,))]
        out += [("RNA", r[0], r[1]) for r in conn.execute(
            "SELECT a.id, substr(r.dset, 1, 10) FROM rna a JOIN rnt r ON r.id = a.rnt WHERE r.stat = 'SETTLED' "
            "AND substr(r.dset, 1, 10) >= ?", (st,))]
    # documents posted before (even if now outside: e.g. a start date moved) are looked at too — but switching
    # to "invoices only" never takes back what the stock side posted
    seen = {(s, i) for s, i, _ in out}
    scope = None if x.set["perpetual"] else {"INV"}
    out += [(r[0], r[1], r[2]) for r in conn.execute("SELECT src, sid, MIN(ddoc) FROM jeh GROUP BY src, sid")
            if (r[0], r[1]) not in seen and (scope is None or r[0] in scope)]
    return out


# ═════════════════════════════ Posting ═════════════════════════════

def _posted(conn, src, sid):
    """{(own, rkey): {amt, acc, line...}} of what a document has posted so far."""
    out = {}
    for r in conn.execute("SELECT h.own, l.* FROM jel l JOIN jeh h ON h.id = l.jeh WHERE h.src = ? AND h.sid = ? "
                          "ORDER BY l.id", (src, sid)):
        k = (r["own"], r["rkey"])
        if k not in out:
            out[k] = dict(r) | {"amt": 0.0}
        out[k]["amt"] += (r["dr"] or 0) - (r["cr"] or 0)
    return out


def run(conn, x: Ctx = None, dry=False, who=None, only=None):
    """Post what is not posted yet (corrections included). dry: only say what would post and what blocks.
    Returns {entries: [...], problems: [...], posted: n}."""
    x = x or Ctx(conn)
    entries, problems = [], []
    for src, sid, d0 in (only or sources(conn, x)):
        try:
            targets = BUILD[src](x, sid)
        except Exception as e:                                    # a document the engine cannot read: say so
            problems.append({"src": src, "sid": sid, "snum": None, "date": d0, "own": None, "msg": f"cannot be posted: {e}"})
            continue
        posted = _posted(conn, src, sid)
        tgt = {}
        meta = {}
        for p in targets:
            for l in p["lines"]:
                k = (p["own"], l["rkey"])
                tgt[k] = tgt.get(k, 0.0) + (l["amt"] or 0)
                meta[k] = (p, l)
        by_own = {}
        bad = []
        for k in set(tgt) | set(posted):
            delta = _r(tgt.get(k, 0.0) - (posted[k]["amt"] if k in posted else 0.0))
            if abs(delta) < EPS:
                continue
            own, rkey = k
            if k in posted:
                old = posted[k]
                acc = old["acc"]
                p = meta[k][0] if k in meta else None
                l = meta[k][1] if k in meta else {f: old.get(f) for f in ("flow", "party", "sku", "vcod", "cur", "txt")} | \
                    {"dep_code": old["dep"], "prj_code": old["prj"], "loc_code": old["loc"], "vbase": None, "famt": None}
            else:
                p, l = meta[k]
                if l.get("missing"):
                    bad.append(l["missing"]); continue
                acc = l["acc"] or resolve(conn, own, l["flow"], l["fam"], l["dep"], l.get("vreg"), x.rules)[0]
                if not acc:
                    dep = x.deps.get(l["dep"]) or "any"
                    bad.append(f"no account for {l['flow']} / family {l['fam'] or 'any'} / department {dep}"
                               f" / VAT regime {l.get('vreg') or 'any'}")
                    continue
            by_own.setdefault(own, {"p": p, "lines": []})["lines"].append((rkey, acc, delta, l))
        snum = next((p["snum"] for p in targets if p.get("snum")), None) or \
            (conn.execute("SELECT snum FROM jeh WHERE src = ? AND sid = ? LIMIT 1", (src, sid)).fetchone() or [None])[0]
        if bad:
            for b in dict.fromkeys(bad):
                problems.append({"src": src, "sid": sid, "snum": snum, "date": d0,
                                 "own": next(iter(by_own), None) or (targets[0]["own"] if targets else None), "msg": b})
            continue
        for own, g in by_own.items():
            tot = _r(sum(d for _, _, d, _ in g["lines"]))
            if abs(tot) > 0.05:
                problems.append({"src": src, "sid": sid, "snum": snum, "date": d0, "own": own,
                                 "msg": f"does not balance ({tot:+,.2f}) — please report it"})
                continue
            if abs(tot) >= EPS:
                racc = resolve(conn, own, "ROUND", rules=x.rules)[0]
                if not racc:
                    problems.append({"src": src, "sid": sid, "snum": snum, "date": d0, "own": own, "msg": "no account for ROUND"})
                    continue
                g["lines"].append(("ROUND", racc, -tot, {"flow": "ROUND", "txt": "rounding"}))
            if g["p"] is None:                            # the document now posts nothing: take back what it did
                last = conn.execute("SELECT jnl, txt FROM jeh WHERE src = ? AND sid = ? AND own = ? ORDER BY id DESC LIMIT 1",
                                    (src, sid, own)).fetchone()
                g["p"] = {"date": d0, "jnl": last["jnl"] if last else "STK", "txt": (last["txt"] if last else snum)}
            p = g["p"]
            ddoc = p["date"] or d0 or _today()
            clo = close_date(conn, own)
            if clo and ddoc <= clo:
                ddoc = (date.fromisoformat(clo) + timedelta(days=1)).isoformat()
            kind = "C" if any(k[0] == own for k in posted) else "P"
            e = {"src": src, "sid": sid, "snum": snum, "own": own, "ddoc": ddoc, "jnl": x.set["jnl"].get(p["jnl"], p["jnl"]),
                 "kind": kind, "txt": ("Correction — " if kind == "C" else "") + (p.get("txt") or snum or ""),
                 "lines": g["lines"]}
            entries.append(e)
            if not dry:
                _write(conn, x, e, who)
    if not dry:
        conn.commit()
    return {"entries": entries, "problems": problems, "posted": 0 if dry else len(entries)}


def _code(x: Ctx, kind, v):
    if v is None:
        return None
    if isinstance(v, str):
        return v
    return {"dep": x.deps, "prj": x.prjs}.get(kind, {}).get(v) if kind != "loc" else (x.locs.get(v) or {}).get("full")


def _write(conn, x: Ctx, e, who):
    jid = conn.execute("INSERT INTO jeh (num, own, jnl, ddoc, src, sid, snum, kind, txt, dcre, cre) "
                       "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                       (numbering.next_number(conn, "JE"), e["own"], e["jnl"], e["ddoc"], e["src"], e["sid"], e["snum"],
                        e["kind"], (e["txt"] or "")[:200], auth.now(), who)).lastrowid
    for n, (rkey, acc, amt, l) in enumerate(sorted(e["lines"], key=lambda t: (t[2] < 0, t[0])), start=1):
        conn.execute(
            "INSERT INTO jel (jeh, line, acc, flow, rkey, dr, cr, party, vcod, vbase, dep, prj, loc, sku, cur, famt, txt) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (jid, n, acc, l.get("flow") or "?", rkey, _r(amt) if amt > 0 else 0, _r(-amt) if amt < 0 else 0, l.get("party"),
             l.get("vcod"), l.get("vbase"), l.get("dep_code") or _code(x, "dep", l.get("dep")),
             l.get("prj_code") or _code(x, "prj", l.get("prj")), l.get("loc_code") or _code(x, "loc", l.get("loc")),
             l.get("sku"), l.get("cur"), l.get("famt"), (l.get("txt") or "")[:120] or None))
    e["num"] = conn.execute("SELECT num FROM jeh WHERE id = ?", (jid,)).fetchone()[0]


# ═════════════════════════════ The Irish starting set ═════════════════════════════

IE_CHART = [
    ("1100", "Debtors control", "A"), ("1200", "Stock — goods for resale", "A"), ("1210", "Stock — manufactured goods", "A"),
    ("1220", "Work in progress", "A"), ("1500", "Intercompany", "A"),
    ("2100", "Creditors control", "L"), ("2150", "Goods received not invoiced", "L"), ("2160", "Landed cost accrual", "L"),
    ("2200", "VAT on sales", "L"), ("2201", "VAT on purchases", "A"),
    ("4000", "Sales — parts and goods", "I"), ("4010", "Sales — parts, workshop", "I"), ("4050", "Sales — EU", "I"),
    ("4060", "Sales — export", "I"), ("4100", "Sales — services and labour", "I"), ("4200", "Sales — manufactured goods", "I"),
    ("4300", "Sales — carriage and fees", "I"), ("4900", "Discounts allowed", "I"),
    ("5000", "Cost of sales — goods", "X"), ("5010", "Cost of sales — services", "X"), ("5020", "Purchases", "X"),
    ("5050", "Purchases — services and subcontracting", "X"), ("5100", "Purchase price variance", "X"),
    ("5200", "Stock adjustments", "X"), ("5300", "Manufacturing variance", "X"),
    ("5600", "Direct labour absorbed", "X"), ("5610", "Machine, subcontracting and rental absorbed", "X"),
    ("9990", "Opening balances", "Q"), ("9998", "Rounding", "X"),
]
IE_RULES = [  # flow, family, VAT regime, account
    ("SALE", None, None, "4000"), ("SALE", "MADE", None, "4200"), ("SALE", "SERVICE", None, "4100"), ("SALE", "FEE", None, "4300"),
    ("SALE", None, "EU", "4050"), ("SALE", None, "EXP", "4060"), ("SDISC", None, None, "4900"),
    ("DEBTOR", None, None, "1100"), ("CREDITOR", None, None, "2100"),
    ("COGS", None, None, "5000"), ("COGS", "SERVICE", None, "5010"),
    ("STOCK", None, None, "1200"), ("STOCK", "MADE", None, "1210"), ("WIP", None, None, "1220"),
    ("GRNI", None, None, "2150"), ("LANDED", None, None, "2160"), ("PPV", None, None, "5100"),
    ("PUR", None, None, "5020"), ("PURSRV", None, None, "5050"), ("ADJ", None, None, "5200"), ("OPEN", None, None, "9990"),
    ("LABABS", None, None, "5600"), ("MACHABS", None, None, "5610"), ("MFGVAR", None, None, "5300"),
    ("INTERCO", None, None, "1500"), ("ROUND", None, None, "9998"),
]
IE_TAX = [  # side, VAT regime, rate, code, account, self-assessed, self rate, output account
    ("S", "DOM", 23, "S23", "2200", 0, None, None), ("S", "DOM", 13.5, "S13.5", "2200", 0, None, None),
    ("S", "DOM", 9, "S9", "2200", 0, None, None), ("S", "DOM", 0, "S0", None, 0, None, None),
    ("S", "EU", None, "EU-S", None, 0, None, None), ("S", "EXP", None, "EXP", None, 0, None, None),
    ("P", "DOM", 23, "P23", "2201", 0, None, None), ("P", "DOM", 13.5, "P13.5", "2201", 0, None, None),
    ("P", "DOM", 9, "P9", "2201", 0, None, None), ("P", "DOM", 0, "P0", None, 0, None, None),
    ("P", "EU", None, "EU-RC", "2201", 1, None, "2200"), ("P", "EXP", None, "IMP", None, 0, None, None),
]


def seed_ie(conn, force=False):
    """The Irish starting chart, rules and VAT codes — only into empty tables (force: add what is missing)."""
    if not force and conn.execute("SELECT 1 FROM gla LIMIT 1").fetchone():
        return False
    for code, name, kind in IE_CHART:
        conn.execute("INSERT OR IGNORE INTO gla (own, code, name, kind) VALUES (NULL, ?, ?, ?)", (code, name, kind))
    if force or not conn.execute("SELECT 1 FROM gld LIMIT 1").fetchone():
        have = {(r["flow"], r["fam"], r["vreg"]) for r in conn.execute("SELECT flow, fam, vreg FROM gld WHERE own IS NULL AND dep IS NULL")}
        for flow, fam, vreg, acc in IE_RULES:
            if (flow, fam, vreg) not in have:
                conn.execute("INSERT INTO gld (own, flow, fam, dep, vreg, acc) VALUES (NULL, ?, ?, NULL, ?, ?)", (flow, fam, vreg, acc))
    if force or not conn.execute("SELECT 1 FROM gtx LIMIT 1").fetchone():
        have = {(r["side"], r["vreg"], r["rate"]) for r in conn.execute("SELECT side, vreg, rate FROM gtx WHERE own IS NULL")}
        for side, vreg, rate, code, acc, fself, srate, acc2 in IE_TAX:
            if (side, vreg, rate) not in have:
                conn.execute("INSERT INTO gtx (own, side, vreg, rate, code, acc, fself, srate, acc2) VALUES (NULL, ?, ?, ?, ?, ?, ?, ?, ?)",
                             (side, vreg, rate, code, acc, fself, srate, acc2))
    return True


# ═════════════════════════════ Reading ═════════════════════════════

def _own_id(conn, own):
    if own in (None, ""):
        return None
    r = conn.execute("SELECT id FROM trd WHERE (code = ? COLLATE NOCASE OR CAST(id AS TEXT) = ?) AND role LIKE '%O%'",
                     (str(own), str(own))).fetchone()
    if not r:
        raise HTTPException(404, f"Own company {own} not found")
    return r["id"]


def _setup(conn):
    x = settings(conn)
    accs = [dict(r) | {"own_code": (conn.execute("SELECT code FROM trd WHERE id = ?", (r["own"],)).fetchone() or [None])[0]}
            for r in conn.execute("SELECT * FROM gla ORDER BY code")]
    rules = [dict(r) | {"own_code": (conn.execute("SELECT code FROM trd WHERE id = ?", (r["own"],)).fetchone() or [None])[0],
                        "dep_code": (conn.execute("SELECT code FROM dep WHERE id = ?", (r["dep"],)).fetchone() or [None])[0]}
             for r in conn.execute("SELECT * FROM gld ORDER BY flow, fam IS NOT NULL, fam, vreg IS NOT NULL, vreg, id")]
    taxes = [dict(r) for r in conn.execute("SELECT * FROM gtx ORDER BY side DESC, vreg, rate DESC")]
    fams = [dict(r) for r in conn.execute("SELECT code, name, fact FROM cod WHERE dom = 'acc.fam' ORDER BY sort, code")]
    flows = [dict(r) for r in conn.execute("SELECT code, name, des FROM cod WHERE dom = 'acc.flow' ORDER BY sort")]
    fees = [dict(r) for r in conn.execute("SELECT dom, code, name, afam FROM cod WHERE dom IN ('orl.fee','inl.ctype') ORDER BY dom, sort, code")]
    for f in fees:
        f["dflt"] = code_family(conn, f["dom"], f["code"], {}) if not f["afam"] else None
    labs = [dict(r) for r in conn.execute("SELECT id, code, name, afam FROM lab ORDER BY code")]
    return x | {"accounts": accs, "rules": rules, "taxes": taxes, "families": fams, "flows": flows, "fees": fees, "labour": labs,
                "cur": currency.base_code(conn)}


@router.get("/api/finance/setup")
def get_setup():
    conn = get_conn()
    try:
        return _setup(conn)
    finally:
        conn.close()


class SettingsIn(BaseModel):
    perpetual: bool = True
    start: Optional[Day] = None
    jnl: Dict[str, str] = {}
    dims: List[Dict[str, Any]] = []
    sep: Optional[str] = ","
    auto: bool = False                 # the night run: post + export every company up to yesterday
    auto_time: Optional[str] = "02:00"
    auto_dir: Optional[str] = None     # where the CSV files go (empty = data/exports)


@router.put("/api/finance/settings")
def save_settings(body: SettingsIn):
    conn = get_conn()
    try:
        if body.start:
            try:
                date.fromisoformat(body.start)
            except ValueError:
                raise HTTPException(400, "Start date like 2026-01-01")
        if body.perpetual and conn.execute("SELECT 1 FROM cfg WHERE key = 'fin.erp.on' AND val = '1'").fetchone():
            raise HTTPException(400, "The ERPNext connector is on and sends invoices only — switch it off "
                                     "(Finance > ERPNext) before going back to perpetual stock")
        t = (body.auto_time or "02:00").strip()
        try:
            hh, mm = (int(x) for x in t.split(":"))
            assert 0 <= hh < 24 and 0 <= mm < 60
        except (ValueError, AssertionError):
            raise HTTPException(400, "Night run time like 02:00")
        vals = {"fin.perpetual": "1" if body.perpetual else "0", "fin.start": body.start or "",
                "fin.csv.sep": body.sep if body.sep in (",", ";", "\t") else ",",
                "fin.auto": "1" if body.auto else "0", "fin.auto.time": f"{hh:02d}:{mm:02d}",
                "fin.auto.dir": (body.auto_dir or "").strip()}
        for k in ("SAL", "PUR", "STK", "MFG"):
            if body.jnl.get(k):
                vals[f"fin.jnl.{k}"] = body.jnl[k].strip().upper()[:10]
        dims = [{"dim": d.get("dim"), "on": 1 if d.get("on") else 0, "col": (d.get("col") or "").strip()[:40] or d.get("dim")}
                for d in body.dims if d.get("dim") in {k for k, _ in DIMS}]
        if dims:
            vals["fin.dims"] = json.dumps(dims)
        with audit.track(conn, "cfg", "key LIKE 'fin.%'", key=("key",)):
            for k, v in vals.items():
                conn.execute("INSERT INTO cfg (key, val) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET val = excluded.val", (k, v))
            conn.commit()
        return _setup(conn)
    finally:
        conn.close()


class AccIn(BaseModel):
    id: Optional[int] = None
    own: Optional[str] = None
    code: str
    name: str
    kind: str = "X"
    fact: int = 1
    note: Optional[str] = None


@router.put("/api/finance/accounts")
def save_accounts(rows: List[AccIn]):
    conn = get_conn()
    try:
        keep, seen = [], set()
        with audit.track(conn, "gla", key=("code",)):
            for r in rows:
                code = (r.code or "").strip()
                if not code or not (r.name or "").strip():
                    raise HTTPException(400, "Every account needs a code and a name")
                own = _own_id(conn, r.own)
                if (own, code) in seen:
                    raise HTTPException(400, f"Account {code} is twice in the chart")
                seen.add((own, code))
                kind = (r.kind or "X").upper()
                if kind not in ("A", "L", "Q", "I", "X"):
                    raise HTTPException(400, f"Account {code}: kind A, L, Q, I or X")
                vals = (own, code, r.name.strip(), kind, 1 if r.fact else 0, (r.note or "").strip() or None)
                if r.id and conn.execute("SELECT 1 FROM gla WHERE id = ?", (r.id,)).fetchone():
                    conn.execute("UPDATE gla SET own = ?, code = ?, name = ?, kind = ?, fact = ?, note = ? WHERE id = ?", (*vals, r.id))
                    keep.append(r.id)
                else:
                    keep.append(conn.execute("INSERT INTO gla (own, code, name, kind, fact, note) VALUES (?, ?, ?, ?, ?, ?)", vals).lastrowid)
            gone = conn.execute(f"SELECT id, code FROM gla WHERE id NOT IN ({','.join('?' * len(keep))})", keep).fetchall() \
                if keep else conn.execute("SELECT id, code FROM gla").fetchall()
            for g in gone:
                if conn.execute("SELECT 1 FROM jel WHERE acc = ? LIMIT 1", (g["code"],)).fetchone() or \
                        conn.execute("SELECT 1 FROM gld WHERE acc = ? LIMIT 1", (g["code"],)).fetchone():
                    raise HTTPException(400, f"Account {g['code']} is used (rules or journal) — set it inactive instead")
                conn.execute("DELETE FROM gla WHERE id = ?", (g["id"],))
            conn.commit()
        return _setup(conn)
    finally:
        conn.close()


class RuleIn(BaseModel):
    own: Optional[str] = None
    flow: str
    fam: Optional[str] = None
    dep: Optional[str] = None
    vreg: Optional[str] = None
    acc: str
    note: Optional[str] = None


def _check_acc(conn, acc, own=None):
    if not conn.execute("SELECT 1 FROM gla WHERE code = ? AND (own IS NULL OR own = ?)", (acc, own or -1)).fetchone():
        raise HTTPException(400, f"Account {acc} is not in the chart")


@router.put("/api/finance/rules")
def save_rules(rows: List[RuleIn]):
    conn = get_conn()
    try:
        flows = {r[0] for r in conn.execute("SELECT code FROM cod WHERE dom = 'acc.flow'")}
        fams = {r[0] for r in conn.execute("SELECT code FROM cod WHERE dom = 'acc.fam'")}
        out, seen = [], set()
        for r in rows:
            flow = (r.flow or "").strip().upper()
            if flow not in flows:
                raise HTTPException(400, f"Unknown flow {r.flow}")
            fam = (r.fam or "").strip().upper() or None
            if fam and fam not in fams:
                raise HTTPException(400, f"Unknown account family {fam} (Parameters > Codes > Account families)")
            vreg = (r.vreg or "").strip().upper() or None
            if vreg and vreg not in ("DOM", "EU", "EXP"):
                raise HTTPException(400, "VAT regime DOM, EU or EXP (or empty = any)")
            own = _own_id(conn, r.own)
            dep = None
            if (r.dep or "").strip():
                d = conn.execute("SELECT id FROM dep WHERE code = ? AND (own IS NULL OR own = ? OR ? IS NULL) ORDER BY own IS NULL DESC",
                                 (r.dep.strip().upper(), own, own)).fetchone()
                if not d:
                    raise HTTPException(400, f"Unknown department {r.dep}")
                dep = d["id"]
            acc = (r.acc or "").strip()
            _check_acc(conn, acc, own)
            k = (own, flow, fam, dep, vreg)
            if k in seen:
                raise HTTPException(400, f"Two rules for {flow} / {fam or 'any'} / {r.dep or 'any'} / {vreg or 'any'} — keep one")
            seen.add(k)
            out.append((own, flow, fam, dep, vreg, acc, (r.note or "").strip() or None))
        with audit.track(conn, "gld"):
            conn.execute("DELETE FROM gld")
            conn.executemany("INSERT INTO gld (own, flow, fam, dep, vreg, acc, note) VALUES (?, ?, ?, ?, ?, ?, ?)", out)
            conn.commit()
        return _setup(conn)
    finally:
        conn.close()


class TaxIn(BaseModel):
    own: Optional[str] = None
    side: str
    vreg: str
    rate: Optional[float] = None
    code: str
    acc: Optional[str] = None
    fself: int = 0
    srate: Optional[float] = None
    acc2: Optional[str] = None
    note: Optional[str] = None


@router.put("/api/finance/taxes")
def save_taxes(rows: List[TaxIn]):
    conn = get_conn()
    try:
        out = []
        for r in rows:
            side, vreg = (r.side or "").upper(), (r.vreg or "").upper()
            if side not in ("S", "P") or vreg not in ("DOM", "EU", "EXP") or not (r.code or "").strip():
                raise HTTPException(400, "A VAT row: side S / P, VAT regime DOM / EU / EXP and a tax code")
            own = _own_id(conn, r.own)
            for a in (r.acc, r.acc2):
                if (a or "").strip():
                    _check_acc(conn, a.strip(), own)
            out.append((own, side, vreg, r.rate, r.code.strip(), (r.acc or "").strip() or None, 1 if r.fself else 0, r.srate,
                        (r.acc2 or "").strip() or None, (r.note or "").strip() or None))
        with audit.track(conn, "gtx"):
            conn.execute("DELETE FROM gtx")
            conn.executemany("INSERT INTO gtx (own, side, vreg, rate, code, acc, fself, srate, acc2, note) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", out)
            conn.commit()
        return _setup(conn)
    finally:
        conn.close()


class FamIn(BaseModel):
    dom: str                           # orl.fee / inl.ctype / lab
    code: str
    afam: Optional[str] = None


@router.put("/api/finance/families")
def save_families(rows: List[FamIn]):
    """The account family of fee types, cost types and labour types (empty = the default)."""
    conn = get_conn()
    try:
        fams = {r[0] for r in conn.execute("SELECT code FROM cod WHERE dom = 'acc.fam'")}
        for r in rows:
            f = (r.afam or "").strip().upper() or None
            if f and f not in fams:
                raise HTTPException(400, f"Unknown account family {f}")
            if r.dom == "lab":
                conn.execute("UPDATE lab SET afam = ? WHERE code = ?", (f, r.code))
            elif r.dom in ("orl.fee", "inl.ctype"):
                conn.execute("UPDATE cod SET afam = ? WHERE dom = ? AND code = ?", (f, r.dom, r.code))
        conn.commit()
        return _setup(conn)
    finally:
        conn.close()


@router.post("/api/finance/seed")
def seed(force: bool = True):
    """Add the Irish starting chart, rules and VAT codes that are missing (nothing is overwritten)."""
    conn = get_conn()
    try:
        seed_ie(conn, force=force)
        conn.commit()
        return _setup(conn)
    finally:
        conn.close()


@router.get("/api/finance/resolve")
def try_rule(flow: str, fam: Optional[str] = None, dep: Optional[str] = None, vreg: Optional[str] = None, own: Optional[str] = None):
    """Which account a line would take, and by which rule — to test the table."""
    conn = get_conn()
    try:
        oid = _own_id(conn, own)
        did = None
        if dep:
            d = conn.execute("SELECT id FROM dep WHERE code = ?", (dep.strip().upper(),)).fetchone()
            did = d["id"] if d else -1
        acc, rule = resolve(conn, oid, flow.upper(), (fam or "").upper() or None, did, (vreg or "").upper() or None)
        name = conn.execute("SELECT name FROM gla WHERE code = ?", (acc,)).fetchone() if acc else None
        return {"acc": acc, "acc_name": name["name"] if name else None, "rule": rule}
    finally:
        conn.close()


# ═════════════════════════════ Posting, journal, balance ═════════════════════════════

def _entry_rows(conn, where, args, limit=500):
    hs = [dict(r) for r in conn.execute(
        f"SELECT h.*, t.code AS own_code, x.num AS jex_num FROM jeh h JOIN trd t ON t.id = h.own LEFT JOIN jex x ON x.id = h.jex "
        f"WHERE {where} ORDER BY h.ddoc DESC, h.id DESC LIMIT ?", (*args, limit))]
    for h in hs:
        h["lines"] = [dict(l) for l in conn.execute(
            "SELECT l.*, a.name AS acc_name FROM jel l LEFT JOIN gla a ON a.code = l.acc AND (a.own IS NULL OR a.own = ?) "
            "WHERE l.jeh = ? ORDER BY l.line", (h["own"], h["id"]))]
        h["dr"] = _r(sum(l["dr"] for l in h["lines"]))
        h["cr"] = _r(sum(l["cr"] for l in h["lines"]))
    return hs


@router.get("/api/finance/pending")
def pending():
    """What posting now would write, and what blocks (a dry run)."""
    conn = get_conn()
    try:
        r = run(conn, dry=True)
        return {"entries": [{k: e[k] for k in ("src", "snum", "own", "ddoc", "jnl", "kind", "txt")} |
                            {"amount": _r(sum(d for _, _, d, _ in e["lines"] if d > 0)), "nlines": len(e["lines"])}
                            for e in r["entries"]][:500],
                "count": len(r["entries"]), "problems": r["problems"]}
    finally:
        conn.close()


@router.post("/api/finance/post")
def post_now(request: Request):
    conn = get_conn()
    try:
        r = run(conn, who=auth.me_id(request))
        return {"posted": r["posted"], "problems": r["problems"],
                "entries": [{k: e.get(k) for k in ("num", "src", "snum", "ddoc", "jnl", "kind", "txt")} for e in r["entries"]][:200]}
    finally:
        conn.close()


@router.get("/api/finance/journal")
def journal(own: Optional[str] = None, dfrom: Optional[str] = None, dto: Optional[str] = None, acc: Optional[str] = None,
            q: Optional[str] = None, jnl: Optional[str] = None, batch: Optional[str] = None, limit: int = 200):
    conn = get_conn()
    try:
        w, a = ["1 = 1"], []
        if own:
            w.append("h.own = ?"); a.append(_own_id(conn, own))
        if dfrom:
            w.append("h.ddoc >= ?"); a.append(dfrom)
        if dto:
            w.append("h.ddoc <= ?"); a.append(dto)
        if jnl:
            w.append("h.jnl = ?"); a.append(jnl.upper())
        if acc:
            w.append("h.id IN (SELECT jeh FROM jel WHERE acc = ?)"); a.append(acc)
        if q:
            w.append("(h.snum LIKE ? OR h.num LIKE ? OR h.txt LIKE ?)"); a += [f"%{q}%"] * 3
        if batch == "none":
            w.append("h.jex IS NULL")
        elif batch:
            w.append("h.jex = (SELECT id FROM jex WHERE num = ?)"); a.append(batch)
        return {"entries": _entry_rows(conn, " AND ".join(w), a, max(1, min(limit, 2000))), "cur": currency.base_code(conn)}
    finally:
        conn.close()


@router.get("/api/finance/balance")
def trial_balance(own: Optional[str] = None, dto: Optional[str] = None):
    """Debit, credit and balance per account up to a date — the trial balance of what the software posted."""
    conn = get_conn()
    try:
        oid = _own_id(conn, own)
        w, a = ["1 = 1"], []
        if oid:
            w.append("h.own = ?"); a.append(oid)
        if dto:
            w.append("h.ddoc <= ?"); a.append(dto)
        rows = [dict(r) for r in conn.execute(
            f"SELECT l.acc, (SELECT name FROM gla g WHERE g.code = l.acc ORDER BY g.own IS NULL LIMIT 1) AS name, "
            f"(SELECT kind FROM gla g WHERE g.code = l.acc ORDER BY g.own IS NULL LIMIT 1) AS kind, "
            f"ROUND(SUM(l.dr), 2) AS dr, ROUND(SUM(l.cr), 2) AS cr, ROUND(SUM(l.dr - l.cr), 2) AS bal "
            f"FROM jel l JOIN jeh h ON h.id = l.jeh WHERE {' AND '.join(w)} GROUP BY l.acc ORDER BY l.acc", a)]
        return {"accounts": rows, "dr": _r(sum(r["dr"] for r in rows)), "cr": _r(sum(r["cr"] for r in rows)),
                "cur": currency.base_code(conn)}
    finally:
        conn.close()


# ═════════════════════════════ Exports ═════════════════════════════

class ExportIn(BaseModel):
    own: str
    dto: str                           # entries dated up to this day
    close: bool = False                # and close the books up to it


def _batch(conn, num):
    b = conn.execute("SELECT x.*, t.code AS own_code, t.name AS own_name, u.code AS cre_code FROM jex x JOIN trd t ON t.id = x.own "
                     "LEFT JOIN usr u ON u.id = x.cre WHERE x.num = ? OR CAST(x.id AS TEXT) = ?", (num, num)).fetchone()
    if not b:
        raise HTTPException(404, f"Export {num} not found")
    return b


def _export(conn, oid, dto, close=False, who=None, strict=True, ran=None):
    """Put every entry of that company not exported yet, dated up to dto, in a new batch (posting first unless ran).
    strict: refused while a document dated up to dto cannot be posted. Not strict (the night run): the blocked
    documents simply wait — they post and go out in a later batch once their rule is there. None = nothing new."""
    r = ran or run(conn, who=who)
    if strict:
        blocking = [p for p in r["problems"] if (p["date"] or "") <= dto and p["own"] in (oid, None)]
        if blocking:
            raise HTTPException(400, "Not exported — these documents cannot be posted yet: " + "; ".join(
                f"{p['snum'] or p['src'] + str(p['sid'])}: {p['msg']}" for p in blocking[:8])
                + (f" (+{len(blocking) - 8} more)" if len(blocking) > 8 else "") + ". Fix the rules in Parameters > Finance.")
    ids = [x["id"] for x in conn.execute("SELECT id FROM jeh WHERE jex IS NULL AND own = ? AND ddoc <= ?", (oid, dto))]
    if not ids:
        if strict:
            raise HTTPException(400, "Nothing new to export up to that day")
        return None
    tot = conn.execute(f"SELECT COUNT(*), ROUND(SUM(dr), 2), ROUND(SUM(cr), 2) FROM jel WHERE jeh IN ({','.join('?' * len(ids))})",
                       ids).fetchone()
    num = numbering.next_number(conn, "EX")
    bid = conn.execute("INSERT INTO jex (num, own, dto, nent, nlin, dr, cr, fclose, dcre, cre) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                       (num, oid, dto, len(ids), tot[0], tot[1], tot[2], 1 if close else 0, auth.now(), who)).lastrowid
    conn.execute(f"UPDATE jeh SET jex = ? WHERE id IN ({','.join('?' * len(ids))})", (bid, *ids))
    if close:
        with audit.track(conn, "trd", "id = ?", (oid,), key=("code",)):
            conn.execute("UPDATE trd SET fclo = ? WHERE id = ? AND (fclo IS NULL OR fclo < ?)", (dto, oid, dto))
    conn.commit()
    return _batch(conn, num)


@router.post("/api/finance/exports", status_code=201)
def make_export(body: ExportIn, request: Request):
    """Post what is pending, then put every entry not exported yet, dated up to dto, in a new batch.
    Refused while a document dated up to dto cannot be posted (no account, no tax code)."""
    conn = get_conn()
    try:
        oid = _own_id(conn, body.own)
        try:
            date.fromisoformat(body.dto)
        except ValueError:
            raise HTTPException(400, "Up to a date like 2026-09-30")
        if body.close and not auth.can(request, "FIN", 3):
            raise HTTPException(403, "Closing a period needs Finance level 3")
        return dict(_export(conn, oid, body.dto, body.close, auth.me_id(request)))
    finally:
        conn.close()


# ── the night run ──

def auto_folder(conn):
    d = settings(conn)["auto_dir"]
    return Path(d) if d else AUTO_DIR


def auto_run(conn, who=None, dto=None):
    """Post everything, then one batch per own company up to yesterday, each written as a CSV file in the folder.
    Returns (and keeps in cfg fin.auto.last) what it did."""
    dto = dto or (date.today() - timedelta(days=1)).isoformat()
    out = {"ran": auth.now(), "day": date.today().isoformat(), "dto": dto, "batches": [], "problems": 0, "error": None}
    try:
        r = run(conn, who=who)
        out["posted"] = r["posted"]
        out["problems"] = len(r["problems"])
        folder = auto_folder(conn)
        for c in conn.execute("SELECT id, code FROM trd WHERE role LIKE '%O%' ORDER BY code").fetchall():
            b = _export(conn, c["id"], dto, who=who, strict=False, ran=r)
            if not b:
                continue
            name = f'{b["num"]}-{b["own_code"]}-{b["dto"]}.csv'
            try:
                folder.mkdir(parents=True, exist_ok=True)
                (folder / name).write_bytes(_csv(conn, b).encode("utf-8-sig"))
                out["batches"].append({"num": b["num"], "own": c["code"], "nent": b["nent"], "file": str(folder / name)})
            except OSError as e:
                out["batches"].append({"num": b["num"], "own": c["code"], "nent": b["nent"], "file": None})
                out["error"] = f"CSV not written to {folder}: {e} — the batch is made, download it from Exports"
    except Exception as e:  # the night run never stops the server
        out["error"] = str(getattr(e, "detail", e))
    conn.execute("INSERT INTO cfg (key, val) VALUES ('fin.auto.last', ?) ON CONFLICT(key) DO UPDATE SET val = excluded.val",
                 (json.dumps(out),))
    conn.commit()
    return out


def auto_due(conn, now=None):
    """The night run is due: switched on, its time has passed today and it has not run today."""
    from datetime import datetime
    s = settings(conn)
    if not s["auto"]:
        return False
    now = now or datetime.now()
    if now.strftime("%H:%M") < s["auto_time"]:
        return False
    return (s["auto_last"] or {}).get("day") != now.date().isoformat()


def auto_tick():
    """Called every minute by the server (main.py)."""
    conn = get_conn()
    try:
        if auto_due(conn):
            auto_run(conn)
    finally:
        conn.close()


@router.post("/api/finance/auto/run")
def auto_run_now(request: Request):
    """Run the night export now (up to yesterday)."""
    conn = get_conn()
    try:
        return auto_run(conn, who=auth.me_id(request))
    finally:
        conn.close()


@router.get("/api/finance/exports")
def list_exports(own: Optional[str] = None, limit: int = 100):
    conn = get_conn()
    try:
        w, a = "1 = 1", []
        if own:
            w, a = "x.own = ?", [_own_id(conn, own)]
        return [dict(r) for r in conn.execute(
            f"SELECT x.*, t.code AS own_code, u.code AS cre_code FROM jex x JOIN trd t ON t.id = x.own LEFT JOIN usr u ON u.id = x.cre "
            f"WHERE {w} ORDER BY x.id DESC LIMIT ?", (*a, limit))]
    finally:
        conn.close()


def _csv(conn, batch_row):
    s = settings(conn)
    dims = [d for d in s["dims"] if d["on"]]
    rows = conn.execute(
        "SELECT h.num AS entry, h.jnl, h.ddoc, h.src, h.snum, h.kind, h.txt AS etxt, l.*, "
        "(SELECT name FROM gla g WHERE g.code = l.acc ORDER BY g.own IS NULL LIMIT 1) AS acc_name, "
        "(SELECT name FROM trd t WHERE t.code = l.party) AS party_name "
        "FROM jel l JOIN jeh h ON h.id = l.jeh WHERE h.jex = ? ORDER BY h.ddoc, h.id, l.line", (batch_row["id"],)).fetchall()
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=s["sep"], lineterminator="\r\n")
    w.writerow(["Batch", "Company", "Journal", "Entry", "Date", "Document", "Account", "Account name", "Debit", "Credit",
                "Party", "Party name", "Tax code", "Tax base", "Description", *[d["col"] for d in dims], "Currency",
                "Amount in currency", "Part", "Correction"])
    for r in rows:
        w.writerow([batch_row["num"], batch_row["own_code"], r["jnl"], r["entry"], r["ddoc"], r["snum"] or "", r["acc"],
                    r["acc_name"] or "", f"{r['dr']:.2f}" if r["dr"] else "", f"{r['cr']:.2f}" if r["cr"] else "",
                    r["party"] or "", r["party_name"] or "", r["vcod"] or "", f"{r['vbase']:.2f}" if r["vbase"] is not None else "",
                    (r["txt"] or r["etxt"] or "")[:120], *[r[d["dim"]] or "" for d in dims], r["cur"] or "",
                    f"{r['famt']:.2f}" if r["famt"] is not None else "", r["sku"] or "", "yes" if r["kind"] == "C" else ""])
    return buf.getvalue()


@router.get("/api/finance/exports/{num}/csv")
def export_csv(num: str):
    conn = get_conn()
    try:
        b = _batch(conn, num)
        data = _csv(conn, b)
        return Response(content=data.encode("utf-8-sig"), media_type="text/csv",
                        headers={"Content-Disposition": f'attachment; filename="{b["num"]}-{b["own_code"]}-{b["dto"]}.csv"'})
    finally:
        conn.close()


# ── the pull API: an accounting software or an integrator takes the batches ──

@router.get("/api/finance/api/entries")
def api_entries(after: Optional[str] = None, batch: Optional[str] = None, own: Optional[str] = None):
    """The exported entries, batch by batch: ?after=EX26-0003 gives every later batch (empty = all);
    ?batch=EX26-0004 one batch. Amounts in the base currency, debit / credit per line, with the dimensions."""
    conn = get_conn()
    try:
        w, a = ["1 = 1"], []
        if batch:
            w.append("x.id = ?"); a.append(_batch(conn, batch)["id"])
        elif after:
            w.append("x.id > ?"); a.append(_batch(conn, after)["id"])
        if own:
            w.append("x.own = ?"); a.append(_own_id(conn, own))
        out = []
        for b in conn.execute(f"SELECT x.*, t.code AS own_code FROM jex x JOIN trd t ON t.id = x.own WHERE {' AND '.join(w)} "
                              f"ORDER BY x.id LIMIT 50", a).fetchall():
            ents = _entry_rows(conn, "h.jex = ?", (b["id"],), 100000)
            out.append({"batch": b["num"], "company": b["own_code"], "up_to": b["dto"], "created": b["dcre"],
                        "entries": [{"entry": e["num"], "journal": e["jnl"], "date": e["ddoc"], "document": e["snum"],
                                     "correction": e["kind"] == "C", "text": e["txt"],
                                     "lines": [{k: l[k] for k in ("acc", "acc_name", "dr", "cr", "party", "vcod", "vbase", "dep",
                                                                  "prj", "loc", "sku", "cur", "famt", "txt")} for l in e["lines"]]}
                                    for e in reversed(ents)]})
        return {"currency": currency.base_code(conn), "batches": out}
    finally:
        conn.close()


@router.get("/api/finance/api/parties")
def api_parties(role: Optional[str] = None, since: Optional[str] = None):
    """Customers and suppliers as the accounting needs them (code, name, VAT number, address, terms)."""
    conn = get_conn()
    try:
        w, a = ["(t.role LIKE '%C%' OR t.role LIKE '%S%' OR t.role LIKE '%M%' OR t.role LIKE '%T%')"], []
        if role in ("C", "S"):
            w.append("t.role LIKE ?"); a.append(f"%{role}%")
        cols = {r[1] for r in conn.execute("PRAGMA table_info(trd)")}
        extra = [c for c in ("vatn", "vreg", "creg", "pter", "iban", "bic", "mail") if c in cols]
        rows = []
        for t in conn.execute(f"SELECT t.id, t.code, t.name, t.role, {', '.join('t.' + c for c in extra)} FROM trd t "
                              f"WHERE {' AND '.join(w)} ORDER BY t.code", a).fetchall():
            d = dict(t)
            adr = conn.execute("SELECT * FROM loc WHERE trd = ? ORDER BY id LIMIT 1", (t["id"],)).fetchone()
            if adr:
                ad = dict(adr)
                d["address"] = {k: ad.get(k) for k in ("adr1", "adr2", "zip", "city", "cty") if k in ad}
            d.pop("id")
            rows.append(d)
        return {"parties": rows}
    finally:
        conn.close()
