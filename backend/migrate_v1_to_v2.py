"""One-shot migration of a v1 database (cpy/par/stk/res) to schema v2.

Usage:
    python migrate_v1_to_v2.py                       # data/stock.db -> data/stock.db (v1 kept as data/stock_v1.db)
    python migrate_v1_to_v2.py OLD.db NEW.db         # explicit paths, OLD is never modified

What it does:
  cpy  -> trd (one row per company, role = O) + loc (one row per warehouse, type WH,
          full code = ccode + wcode, currency kept on the location)
  par  -> par (sec_sku renamed sku2)
  stk  -> stk (ccode/wcode -> own + loc, qty becomes decimal)
  res  -> res (ccode/wcode -> loc; rows with a rule code v2 doesn't know are skipped and reported)
  cod  -> loaded by schema.sql
"""
import shutil
import sqlite3
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATA = HERE.parent / "data"
SCHEMA = HERE / "schema.sql"
VALID_RES = {0, 11, 12, 21, 22, 31, 32, 40, 50, 51, 60, 61, 62}


def migrate(old_path: Path, new_path: Path):
    old = sqlite3.connect(old_path)
    old.row_factory = sqlite3.Row
    tables = {r[0] for r in old.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if "cpy" not in tables:
        raise SystemExit(f"{old_path} has no cpy table - is it already v2?")

    if new_path.exists():
        new_path.unlink()
    new = sqlite3.connect(new_path)
    new.executescript(SCHEMA.read_text(encoding="utf-8"))
    new.executescript((HERE / "views.sql").read_text(encoding="utf-8"))
    new.execute("PRAGMA foreign_keys = ON")

    # --- cpy -> trd + loc
    trd_id, loc_id = {}, {}
    for r in old.execute("SELECT ccode, cname, wcode, wname, cur FROM cpy ORDER BY id"):
        if r["ccode"] not in trd_id:
            cur = new.execute("INSERT INTO trd (code, name, role) VALUES (?, ?, 'O')", (r["ccode"], r["cname"]))
            trd_id[r["ccode"]] = cur.lastrowid
        cur = new.execute(
            "INSERT INTO loc (trd, code, full, name, type, cur) VALUES (?, ?, ?, ?, 'WH', ?)",
            (trd_id[r["ccode"]], r["wcode"], r["ccode"] + r["wcode"], r["wname"], r["cur"]),
        )
        loc_id[(r["ccode"], r["wcode"])] = cur.lastrowid

    # --- par
    new.executemany(
        "INSERT INTO par (sku, name, ctg, brd, des, sku2, uni, lvl) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        [tuple(r) for r in old.execute("SELECT sku, name, ctg, brd, des, sec_sku, uni, lvl FROM par")],
    )

    # --- stk
    # A sku that only differs by case from a real part (e.g. '1r1808' vs '1R1808')
    # is pointed at the real part; anything else unknown is skipped.
    by_upper = {s.upper(): s for (s,) in old.execute("SELECT sku FROM par")}
    fixed_case, skipped_stk = [], []
    rows = []
    for r in old.execute("SELECT id, sku, ccode, wcode, qty, val, bin, dti, dto FROM stk ORDER BY id"):
        key = (r["ccode"], r["wcode"])
        sku = r["sku"]
        if sku not in by_upper.values():
            if sku.upper() in by_upper:
                fixed_case.append(f"stk id {r['id']}: {sku} -> {by_upper[sku.upper()]}")
                sku = by_upper[sku.upper()]
            else:
                skipped_stk.append(f"stk id {r['id']}: unknown part {sku}")
                continue
        if key not in loc_id:
            skipped_stk.append(f"stk id {r['id']}: unknown warehouse {key}")
            continue
        rows.append((sku, trd_id[r["ccode"]], loc_id[key], round(float(r["qty"] or 0), 2),
                     float(r["val"] or 0), r["bin"], r["dti"], r["dto"]))
    new.executemany("INSERT INTO stk (sku, own, loc, qty, val, bin, dti, dto) VALUES (?, ?, ?, ?, ?, ?, ?, ?)", rows)

    # --- res
    skipped_res = []
    rows = []
    for r in old.execute("SELECT * FROM res ORDER BY id"):
        key = (r["ccode"], r["wcode"])
        if r["res"] not in VALID_RES or key not in loc_id:
            skipped_res.append(f"{r['sku']} @ {r['ccode']}{r['wcode']} (code {r['res']})")
            continue
        rows.append((r["sku"], loc_id[key], r["res"], *[r[f"par{i}"] for i in range(1, 9)]))
    new.executemany(
        "INSERT INTO res (sku, loc, res, par1, par2, par3, par4, par5, par6, par7, par8) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", rows)

    new.commit()
    bad = new.execute("PRAGMA foreign_key_check").fetchall()
    if bad:
        raise SystemExit(f"Foreign key problems after migration: {bad[:5]}")

    # --- report
    def n(db, t):
        return db.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
    print(f"trd {n(new,'trd')} | loc {n(new,'loc')} | par {n(old,'par')} -> {n(new,'par')} | "
          f"stk {n(old,'stk')} -> {n(new,'stk')} | res {n(old,'res')} -> {n(new,'res')} | cod {n(new,'cod')}")
    q_old = old.execute("SELECT SUM(qty), ROUND(SUM(qty*val), 2) FROM stk").fetchone()
    q_new = new.execute("SELECT SUM(qty), ROUND(SUM(qty*val), 2) FROM stk").fetchone()
    print(f"stock qty / value  v1 {tuple(q_old)}  v2 {tuple(q_new)}")
    for s in fixed_case:
        print(f"fixed case: {s}")
    for s in skipped_stk:
        print(f"skipped {s}")
    for s in skipped_res:
        print(f"skipped res row: {s}")
    old.close()
    new.close()


if __name__ == "__main__":
    if len(sys.argv) == 3:
        migrate(Path(sys.argv[1]), Path(sys.argv[2]))
    elif len(sys.argv) == 1:
        live, backup = DATA / "stock.db", DATA / "stock_v1.db"
        if backup.exists():
            raise SystemExit(f"{backup} already exists - migration was probably done already.")
        shutil.copy2(live, backup)
        migrate(backup, live)
        print(f"Done. v1 kept as {backup}")
    else:
        print(__doc__)
