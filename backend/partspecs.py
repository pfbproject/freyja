"""Freyja — part specs (1.1): do the parts of a build fit together?

Each part says, once, on itself (Parts > Specs):

  what it is        IS   rim depth 60 · brake DISC · axle 12X100; 12X142
  what it accepts   IN   brake: DISC            the other part has to be one of these
                    MAX  rim depth: 40          … at most
                    MIN  tyre width: 28         … at least

Nobody writes rules between two parts: every limit of a part is compared with what
the other parts of the build say they are. A new wheel only needs its own specs.
The names of the specs are a code list (Parameters > Codes > Specs, dom 'par.spc');
a name that is not active is no longer compared.

A build whose parts do not fit is refused where it is put together (partopts.resolve):
quotation, website request, sales order, and again when the quotation is accepted,
before its part number and bill of materials exist. Something nobody filled in is never
refused: it is allowed and said (gaps), because Freyja cannot check what it does not know.

Only the direct components are compared: a sub-assembly says itself what it is.
The website does the same comparison (freyja-block.html, clashes()): change one, change both."""
import re
from typing import Dict, List

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

import audit
from core import begin_write, get_conn, resolve_sku

router = APIRouter()

ACTS = ("IS", "IN", "MAX", "MIN")


# ═════════════════════════════ Values ═════════════════════════════

def _num(v):
    try:
        return float(v)
    except ValueError:
        return None


def values(text) -> List[str]:
    """'disc; Rim' -> ['DISC', 'RIM'] · '2,4' -> ['2.4']. A comma between two digits is a decimal comma."""
    text = re.sub(r"(?<=\d),(?=\d)", ".", str(text or ""))
    out = []
    for v in re.split(r"[;,]", text):
        v = re.sub(r"\s+", " ", v).strip().upper()
        if re.fullmatch(r"-?\d+(\.\d+)?", v):
            v = f"{float(v):.10g}"
        if v and v not in out:
            out.append(v)
    return out


def misfit(act, want, has) -> bool:
    """The limit (act, want) of one part against what another part is. Text where a number is asked says nothing."""
    if act == "IN":
        return not set(want) & set(has)
    nums = [n for n in map(_num, has) if n is not None]
    if not nums:
        return False
    return max(nums) > float(want[0]) if act == "MAX" else min(nums) < float(want[0])


def says(act, want) -> str:
    return {"IN": "needs " + " or ".join(want), "MAX": f"{want[0]} at most", "MIN": f"{want[0]} at least"}[act]


def low(name) -> str:
    """Rim depth (mm) -> rim depth (mm), but ISO stays ISO."""
    return name[:1].lower() + name[1:] if name[1:2].islower() else name


# ═════════════════════════════ Reading ═════════════════════════════

def load(conn, skus) -> Dict[str, dict]:
    """{sku: {"is": {spec: values}, "needs": [(act, spec, values)]}} — only the parts that say something."""
    skus, out = list(dict.fromkeys(skus)), {}
    for i in range(0, len(skus), 400):
        part = skus[i:i + 400]
        for r in conn.execute("SELECT s.sku, s.act, s.spc, s.val FROM psp s JOIN cod c ON c.dom = 'par.spc' AND c.code = s.spc AND c.fact = 1 "
                              f"WHERE s.sku IN ({','.join('?' * len(part))}) ORDER BY s.sku, s.line", part):
            d = out.setdefault(r["sku"], {"is": {}, "needs": []})
            if r["act"] == "IS":
                d["is"][r["spc"]] = values(r["val"])
            else:
                d["needs"].append((r["act"], r["spc"], values(r["val"])))
    return out


def names(conn) -> Dict[str, str]:
    return {r["code"]: r["name"] for r in conn.execute("SELECT code, name FROM cod WHERE dom = 'par.spc'")}


def problems(conn, skus) -> List[str]:
    """What does not fit among these parts, in words for the maker."""
    sp = load(conn, skus)
    if len(sp) < 2:
        return []
    nm, out = None, []
    for a, x in sp.items():
        for act, spec, want in x["needs"]:
            for b, y in sp.items():
                has = y["is"].get(spec)
                if b == a or not has or not misfit(act, want, has):
                    continue
                if nm is None:
                    nm = names(conn)
                    part = {r["sku"]: r["name"] for r in conn.execute(f"SELECT sku, name FROM par WHERE sku IN ({','.join('?' * len(sp))})", list(sp))}
                out.append(f"{part[b]} ({b}) does not fit {part[a]} ({a}): {low(nm[spec])} is {' / '.join(has)}, {says(act, want)}")
    return out


# ═════════════════════════════ The Specs tab ═════════════════════════════

class SpecIn(BaseModel):
    act: str                         # IS · IN · MAX · MIN
    spec: str
    val: str


def _full(conn, sku):
    return {"sku": sku, "specs": [{"act": r["act"], "spec": r["spc"], "val": r["val"]} for r in
                                  conn.execute("SELECT act, spc, val FROM psp WHERE sku = ? ORDER BY act <> 'IS', line", (sku,))],
            "names": [dict(r) for r in conn.execute("SELECT code, name, des, fact FROM cod WHERE dom = 'par.spc' ORDER BY sort, code")]}


def _sku(conn, sku):
    real = resolve_sku(conn, sku)
    if not real:
        raise HTTPException(404, f"Part {sku} not found")
    return real


@router.get("/api/parts/{sku}/specs")
def get_specs(sku: str):
    conn = get_conn()
    try:
        return _full(conn, _sku(conn, sku))
    finally:
        conn.close()


@router.put("/api/parts/{sku}/specs")
def save_specs(sku: str, specs: List[SpecIn]):
    """All the specs of a part at once. Orders and builds already made are not touched."""
    conn = begin_write(get_conn())
    try:
        sku = _sku(conn, sku)
        nm, rows, seen = names(conn), [], set()
        for s in specs:
            act, spec, val = s.act.strip().upper(), s.spec.strip().upper(), values(s.val)
            if act not in ACTS:
                raise HTTPException(400, "A spec is IS (what the part is), IN (one of), MAX (at most) or MIN (at least)")
            if spec not in nm:
                raise HTTPException(400, f"Spec {s.spec or '(empty)'} is not in the list (Parameters > Codes > Specs)")
            if (act, spec) in seen:
                raise HTTPException(400, f"{nm[spec]} is there twice" + (" — several values go on one line: DISC; RIM" if act in ("IS", "IN") else ""))
            seen.add((act, spec))
            if not val:
                raise HTTPException(400, f"{nm[spec]}: type a value, or remove the line")
            if act in ("MAX", "MIN") and (len(val) > 1 or _num(val[0]) is None):
                raise HTTPException(400, f"{nm[spec]}: 'at most' and 'at least' take one number, without the unit")
            rows.append((act, spec, "; ".join(val)))
        lim = {(a, s): float(v) for a, s, v in rows if a in ("MAX", "MIN")}
        for (a, s), v in lim.items():
            if a == "MIN" and v > lim.get(("MAX", s), v):
                raise HTTPException(400, f"{nm[s]}: at least {v:g} is more than at most {lim['MAX', s]:g}")
        with audit.track(conn, "psp", "sku = ?", (sku,), key=("sku", "act", "spc")):
            conn.execute("DELETE FROM psp WHERE sku = ?", (sku,))
            conn.executemany("INSERT INTO psp (sku, line, act, spc, val) VALUES (?, ?, ?, ?, ?)",
                             [(sku, n * 10, *r) for n, r in enumerate(rows, start=1)])
            conn.commit()
        return _full(conn, sku)
    finally:
        conn.close()
