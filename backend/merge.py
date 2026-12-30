"""Freyja — merge two third parties that are the same company (5.1).

  122 merged into 1001: 1001 is kept, 122 is emptied into it and kept INACTIVE, marked "merged into 1001"
  (old printouts, the change log and posted journal entries still say 122 — nothing posted is rewritten).

What happens, in one transaction (a backup of the database is taken first):
  * roles: both (122 supplier + 1001 carrier -> 1001 supplier + carrier);
  * fields: a field empty on 1001 takes 122's value; when both have a different value, the person
    chooses (the preview lists them) — 1001's by default;
  * everything pointing at 122 moves to 1001: locations (a location code already used on 1001 is renamed,
    its full code follows), contacts, orders, movements, invoices, projects, rentals, supplier prices
    (a part both supply keeps 1001's line), prices, subcontracted operations, brand suppliers, documents
    (its folder third/122 moves into third/1001);
  * ERPNext: 1001 keeps its links, takes 122's where it has none; when both are linked, the preview says
    to merge them in ERPNext too (Freyja never touches ERPNext's customers / suppliers).
Own companies are never merged (stock ownership, books, numbering).
"""
import shutil
from typing import Dict, Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

import audit
import auth
from audit_labels import FIELDS
from core import backup_db, get_conn, begin_write

router = APIRouter()

SKIP = {"id", "code", "role", "fact", "logo", "prnt", "fclo", "dreq", "cstd", "cstu", "cstr", "erpc", "erps", "mrg"}
# (table, column, what it is) — every reference to a third party that follows the merge
MOVE = [("loc", "trd", "locations"), ("ctc", "trd", "contacts"), ("orh", "trd", "orders (quotes, sales, purchase, MOs)"),
        ("mvh", "trd", "goods movements"), ("inh", "trd", "invoices and credit notes"), ("prj", "trd", "projects"),
        ("rnt", "sup", "equipment rentals"), ("prc", "trd", "prices"), ("rto", "sub", "routing operations subcontracted"),
        ("mop", "sub", "MO operations subcontracted"), ("psu", "trd", "part supplier lines")]


def _party(conn, code):
    t = conn.execute("SELECT * FROM trd WHERE code = ?", ((code or "").strip(),)).fetchone()
    if not t:
        raise HTTPException(404, f"Third party {code} not found")
    return t


def _check(src, dst):
    if src["id"] == dst["id"]:
        raise HTTPException(400, "Pick two different third parties")
    if "O" in (src["role"] or "") or "O" in (dst["role"] or ""):
        raise HTTPException(400, "An own company is never merged (its stock, books and numbering are its own)")
    if "mrg" in src.keys() and src["mrg"]:
        raise HTTPException(400, f"{src['code']} was already merged into another third party")
    if "mrg" in dst.keys() and dst["mrg"]:
        raise HTTPException(400, f"{dst['code']} was merged into another third party — merge into that one")


def _role_union(a, b):
    from thirdparties import ROLE_ORDER
    return "".join(c for c in ROLE_ORDER if c in (a or "") + (b or ""))


def _plan(conn, src, dst):
    labels = FIELDS.get("trd", {})
    fields, fills = [], []
    for k in src.keys():
        if k in SKIP:
            continue
        a, b = src[k], dst[k]
        if a in (None, "") or a == b:
            continue
        if b in (None, ""):
            fills.append({"key": k, "label": labels.get(k, k), "value": a})
        else:
            fields.append({"key": k, "label": labels.get(k, k), "src": a, "dst": b})
    counts = []
    for t, c, what in MOVE:
        n = conn.execute(f"SELECT COUNT(*) FROM {t} WHERE {c} = ?", (src["id"],)).fetchone()[0]
        if n:
            counts.append({"what": what, "n": n})
    brands = conn.execute("SELECT COUNT(*) FROM cod WHERE dom = 'par.brd' AND (sdef = ? OR ',' || COALESCE(ssec, '') || ',' "
                          "LIKE ?)", (src["id"], f"%,{src['id']},%")).fetchone()[0]
    if brands:
        counts.append({"what": "brands it supplies", "n": brands})
    files = conn.execute("SELECT COUNT(*) FROM att WHERE area = 'TRD' AND akey = ?", (src["code"],)).fetchone()[0]
    if files:
        counts.append({"what": "documents", "n": files})
    dl = {r["code"] for r in conn.execute("SELECT code FROM loc WHERE trd = ?", (dst["id"],))}
    renamed = [{"code": r["code"], "to": _free_code(r["code"], dl)} for r in conn.execute("SELECT code FROM loc WHERE trd = ?", (src["id"],))
               if r["code"] in dl]
    both_psu = conn.execute("SELECT COUNT(*) FROM psu a JOIN psu b ON b.sku = a.sku AND b.trd = ? WHERE a.trd = ?",
                            (dst["id"], src["id"])).fetchone()[0]
    warn = []
    if both_psu:
        warn.append(f"{both_psu} part(s) are on both as supplier lines: {dst['code']}'s line is kept, {src['code']}'s is removed")
    for col, what in (("erpc", "customer"), ("erps", "supplier")):
        if col in src.keys() and src[col] and dst[col] and src[col] != dst[col]:
            warn.append(f"Both are linked to an ERPNext {what} ({src[col]} and {dst[col]}): {dst['code']} keeps {dst[col]} — "
                        f"merge {src[col]} into it in ERPNext too")
    if not dst["fact"]:
        warn.append(f"{dst['code']} is inactive — it will be made active")
    return {"src": {"code": src["code"], "name": src["name"], "role": src["role"], "fact": src["fact"]},
            "dst": {"code": dst["code"], "name": dst["name"], "role": dst["role"], "fact": dst["fact"]},
            "role": _role_union(src["role"], dst["role"]), "fields": fields, "fills": fills, "moves": counts,
            "renamed": renamed, "warnings": warn}


def _free_code(code, used):
    n = 2
    while f"{code}{n}" in used:
        n += 1
    return f"{code}{n}"


@router.get("/api/third-parties/merge/preview")
def preview(src: str, dst: str):
    """What merging src into dst would do — nothing is changed."""
    conn = get_conn()
    try:
        s, d = _party(conn, src), _party(conn, dst)
        _check(s, d)
        return _plan(conn, s, d)
    finally:
        conn.close()


class MergeIn(BaseModel):
    src: str                           # the one that goes (kept inactive, "merged into")
    dst: str                           # the one kept
    take: Dict[str, str] = {}          # field -> "src" to take src's value where both differ (default: dst's)


@router.post("/api/third-parties/merge")
def merge(body: MergeIn, request: Request):
    conn = begin_write(get_conn())
    try:
        s, d = _party(conn, body.src), _party(conn, body.dst)
        _check(s, d)
        plan = _plan(conn, s, d)
    finally:
        conn.close()
    backup_db("merge")
    conn = get_conn()
    try:
        s, d = _party(conn, body.src), _party(conn, body.dst)
        trk = audit.tracks(audit.party(conn, d["code"]), audit.party(conn, s["code"])).start()
        # 1. the record kept: roles of both, empty fields filled, chosen values
        sets = {"role": plan["role"], "fact": 1}
        for f in plan["fills"]:
            sets[f["key"]] = f["value"]
        for f in plan["fields"]:
            if body.take.get(f["key"]) == "src":
                sets[f["key"]] = f["src"]
                if f["key"] == "cst":
                    sets["cstr"] = s["cstr"]
        for col in ("erpc", "erps"):
            if col in s.keys() and s[col] and not d[col]:
                sets[col] = s[col]
        conn.execute(f"UPDATE trd SET {', '.join(k + ' = ?' for k in sets)} WHERE id = ?", (*sets.values(), d["id"]))
        # 2. locations: a code already used on the one kept is renamed; the full code follows
        used = {r["code"] for r in conn.execute("SELECT code FROM loc WHERE trd = ?", (d["id"],))}
        for l in conn.execute("SELECT id, code FROM loc WHERE trd = ?", (s["id"],)).fetchall():
            code = l["code"] if l["code"] not in used else _free_code(l["code"], used)
            used.add(code)
            conn.execute("UPDATE loc SET trd = ?, code = ?, full = ? WHERE id = ?", (d["id"], code, d["code"] + code, l["id"]))
        # 3. supplier lines: a part both supply keeps the kept one's line
        conn.execute("DELETE FROM psu WHERE trd = ? AND sku IN (SELECT sku FROM psu WHERE trd = ?)", (s["id"], d["id"]))
        for t, c, _ in MOVE:
            if t != "loc":
                conn.execute(f"UPDATE {t} SET {c} = ? WHERE {c} = ?", (d["id"], s["id"]))
        # 4. brands it supplies
        for b in conn.execute("SELECT code, sdef, ssec FROM cod WHERE dom = 'par.brd'").fetchall():
            others = [int(x) for x in (b["ssec"] or "").split(",") if x.strip().isdigit()]
            if b["sdef"] != s["id"] and s["id"] not in others:
                continue
            sdef = d["id"] if b["sdef"] == s["id"] else b["sdef"]
            others = [d["id"] if x == s["id"] else x for x in others]
            others = [x for x in dict.fromkeys(others) if x != sdef]
            conn.execute("UPDATE cod SET sdef = ?, ssec = ? WHERE dom = 'par.brd' AND code = ?",
                         (sdef, ",".join(map(str, others)) or None, b["code"]))
        # 5. the one that goes: inactive, marked
        conn.execute("UPDATE trd SET fact = 0, mrg = ?, erpc = NULL, erps = NULL WHERE id = ?", (d["id"], s["id"]))
        conn.commit()
        trk.done()
        # 6. its documents (after the commit: a file that cannot move stays listed under the old code)
        moved = _move_files(conn, s["code"], d["code"])
        audit.write(conn, "trd", d["code"], "*", None, f"{s['code']} — {s['name']} merged into it", "U", None, d["code"])
        audit.write(conn, "trd", s["code"], "mrg", None, f"merged into {d['code']} — {d['name']}", "U", None, s["code"])
        conn.commit()
        return {"kept": d["code"], "merged": s["code"], "role": plan["role"], "moves": plan["moves"],
                "renamed": plan["renamed"], "files": moved, "warnings": plan["warnings"]}
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _move_files(conn, src_code, dst_code):
    import files
    n = 0
    old, new = files.folder("TRD", src_code), files.ensure_folder("TRD", dst_code)
    root = files.FILES_DIR
    for a in conn.execute("SELECT id, path FROM att WHERE area = 'TRD' AND akey = ?", (src_code,)).fetchall():
        p = root / a["path"]
        target = files._unique(new / p.name)
        try:
            if p.exists():
                shutil.move(str(p), str(target))
            conn.execute("UPDATE att SET akey = ?, path = ? WHERE id = ?",
                         (dst_code, str(target.relative_to(root)).replace("\\", "/"), a["id"]))
            n += 1
        except OSError:
            pass                                  # the file stays where it was, still listed under the old code
    try:
        if old.exists() and not any(old.iterdir()):
            old.rmdir()
    except OSError:
        pass
    return n
