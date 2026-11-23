"""Shared DB-rebuild logic used by migrate_from_csv.py (schema v2).

Each source hands over rows as lists of dicts using the v2 field names —
this module does the schema reset and the inserts. Links between tables use
business codes, not ids:  third party code (trd.code) and location full
code (loc.full, e.g. 12AW2).

Safety: refuses to overwrite an existing data/stock.db unless force=True.
"""
import shutil
import sqlite3
from datetime import datetime
from pathlib import Path

import units

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = ROOT / "data" / "stock.db"
SCHEMA_PATH = Path(__file__).resolve().parent / "schema.sql"
VIEWS_PATH = Path(__file__).resolve().parent / "views.sql"


def clean(v):
    """Empty string -> None."""
    return v if v not in (None, "") else None


def clean_date(v):
    """Normalize a date value to 'YYYY-MM-DD' (drops any time part)."""
    v = clean(v)
    return None if v is None else str(v)[:10]


def num(v, default=0.0):
    v = clean(v)
    return default if v is None else float(v)


ROLE_ORDER = "OCSMTP"


def norm_role(v):
    """'sc' / 'S,C' / 'CS' -> 'CS' (uppercase, known letters only, fixed order)."""
    letters = set(str(v or "").upper())
    return "".join(ch for ch in ROLE_ORDER if ch in letters)


def fresh_db(force: bool) -> sqlite3.Connection:
    """Back up and replace data/stock.db with an empty v2 database."""
    DB_PATH.parent.mkdir(exist_ok=True)
    if DB_PATH.exists():
        if not force:
            raise SystemExit(f"{DB_PATH} already exists. Re-run with --force to replace it "
                             "(a timestamped backup is kept next to it).")
        backup = DB_PATH.with_name(f"stock_backup_{datetime.now():%Y%m%d_%H%M%S}.db")
        shutil.copy2(DB_PATH, backup)
        print(f"Backup: {backup}")
        DB_PATH.unlink()
    conn = sqlite3.connect(DB_PATH)
    conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
    conn.executescript(VIEWS_PATH.read_text(encoding="utf-8"))
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def build_db(trd_rows, loc_rows, par_rows, stk_rows, res_rows, force=False):
    conn = fresh_db(force)
    try:
        trd_id = {}
        for r in trd_rows:
            cur = conn.execute(
                "INSERT INTO trd (code, name, role, lead, mail, coef) VALUES (?, ?, ?, ?, ?, ?)",
                (r["code"], r["name"], norm_role(r.get("role")),
                 int(num(r.get("lead"))) if clean(r.get("lead")) else None,
                 clean(r.get("mail")), num(r.get("coef"), None)),
            )
            trd_id[r["code"]] = cur.lastrowid

        loc_id = {}
        for r in loc_rows:
            full = r["trd"] + r["code"]
            cur = conn.execute(
                "INSERT INTO loc (trd, code, full, name, type, cur) VALUES (?, ?, ?, ?, ?, ?)",
                (trd_id[r["trd"]], r["code"], full, r.get("name") or r["code"],
                 clean(r.get("type")) or "WH", clean(r.get("cur"))),
            )
            loc_id[full] = cur.lastrowid

        conn.executemany(
            "INSERT INTO par (sku, name, ctg, brd, des, sku2, uni, lvl) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [(r["sku"], r["name"], clean(r.get("ctg")), clean(r.get("brd")), clean(r.get("des")),
              clean(r.get("sku2")), clean(r.get("uni")), clean(r.get("lvl"))) for r in par_rows],
        )

        conn.executemany(
            "INSERT INTO stk (sku, own, loc, qty, val, bin, dti, dto) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [(r["sku"], trd_id[r["own"]], loc_id[r["loc"]], round(num(r.get("qty")), units.QDEC), num(r.get("val")),
              clean(r.get("bin")), clean_date(r.get("dti")), clean_date(r.get("dto"))) for r in stk_rows],
        )

        conn.executemany(
            "INSERT INTO res (sku, loc, res, par1, par2, par3, par4, par5, par6, par7, par8) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [(r["sku"], loc_id[r["loc"]], int(num(r["res"])), *[num(r.get(f"par{i}")) for i in range(1, 9)])
             for r in res_rows],
        )
        conn.commit()
    except (KeyError, sqlite3.IntegrityError) as e:
        conn.close()
        DB_PATH.unlink()
        raise SystemExit(f"Load failed, nothing kept (restore the backup if needed): {e!r}")
    print(f"Built {DB_PATH}")
    conn.close()
