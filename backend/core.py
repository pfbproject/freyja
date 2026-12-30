"""Freyja — what every module shares: paths, the database
connection, backups, the version and a few small checks."""
import os
import sqlite3
from datetime import date, datetime
from pathlib import Path
from typing import Annotated, Optional

from fastapi import HTTPException
from pydantic import AfterValidator

ROOT = Path(__file__).resolve().parent.parent
# SM_DB points the app at another database file (the test suite uses a copy).
DB_PATH = Path(os.environ.get("SM_DB") or ROOT / "data" / "stock.db")
FRONTEND_DIR = ROOT / "frontend"

# The version the frontend checks against, so a browser running yesterday's
# files is told to reload instead of failing in odd ways.
APP_VERSION = "1.1.0"   # public version (internal builds up to 5.3 before the first release)


def get_conn():
    conn = sqlite3.connect(DB_PATH, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def begin_write(conn):
    """Take the write lock BEFORE reading what a document is checked against.
    Without it two people saving at the same instant both read "5 left" and both
    post 5. The second one now waits its turn and is checked on fresh figures."""
    conn.execute("BEGIN IMMEDIATE")
    return conn


# ─── Dates ───
def check_day(v):
    """A date typed or sent to the app is YYYY-MM-DD (empty = none). Anything
    else would be stored as text and break sorting, reports and due dates."""
    if v is None or not v.strip():
        return v
    v = v.strip()
    try:
        ok = len(v) == 10 and date.fromisoformat(v).isoformat() == v
    except ValueError:
        ok = False
    if not ok:
        raise HTTPException(400, f"{v} is not a valid date — use YYYY-MM-DD, e.g. 2026-12-31")
    return v


Day = Annotated[str, AfterValidator(check_day)]


# ─── Backups ───
# The database is one file, so a copy is a complete backup. Taken through
# SQLite itself rather than copying the file, so a backup is always consistent
# even if somebody is writing at that moment.
BACKUP_DIR = Path(DB_PATH).resolve().parent / "backup"   # next to the database it copies: a test or demo database never fills the real backup folder
BACKUP_KEEP = 20
BACKUP_HOURS = 6


def backup_db(tag: str = "auto"):
    try:
        BACKUP_DIR.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        target = BACKUP_DIR / f"{Path(DB_PATH).stem}-{stamp}-{tag}.db"   # stock-..., demo-...: each database prunes only its own copies
        src = sqlite3.connect(DB_PATH)
        dst = sqlite3.connect(target)
        with dst:
            src.backup(dst)
        src.close()
        dst.close()
        old = sorted(BACKUP_DIR.glob(f"{Path(DB_PATH).stem}-[0-9]*.db"))[:-BACKUP_KEEP]
        for f in old:
            f.unlink()
        return target
    except Exception as e:                       # a failed backup must never stop the app
        print(f"[backup] failed: {e}")
        return None



def wildcard_to_sql(pattern: str) -> str:
    """Windows-style '*' wildcard -> SQL LIKE '%' wildcard.
    'tube*' -> 'tube%' (starts with), '*tube*' -> '%tube%' (contains).
    If the user typed no '*' at all, treat it as a contains-search by default.
    """
    if "*" in pattern:
        return pattern.replace("*", "%")
    return f"%{pattern}%"


def integrity_to_http(e: sqlite3.IntegrityError) -> HTTPException:
    """Turn a DB constraint/trigger failure into a readable 4xx."""
    msg = str(e)
    if "loc.full" in msg:
        return HTTPException(409, "This full location code (third party code + location code) is already used")
    if "UNIQUE" in msg:
        return HTTPException(409, "Already exists: " + msg.split(":", 1)[-1].strip())
    return HTTPException(400, msg)



def check_code(conn, dom, v, what):
    v = (v or "").strip().upper()
    if v and not conn.execute("SELECT 1 FROM cod WHERE dom = ? AND code = ? AND fact = 1", (dom, v)).fetchone():
        raise HTTPException(400, f"Unknown {what} {v}")
    return v or None



def check_pct(v):
    if v is not None and not (0 <= v <= 100):
        raise HTTPException(400, "A discount is between 0 and 100%")
    return v



REORDER_LOC_TYPES = ("WH", "PL")


def resolve_sku(conn, sku: str) -> Optional[str]:
    """Exact part number, else the same one typed in another case (1r1808 -> 1R1808)."""
    sku = (sku or "").strip()
    r = conn.execute("SELECT sku FROM par WHERE sku = ?", (sku,)).fetchone() or \
        conn.execute("SELECT sku FROM par WHERE sku = ? COLLATE NOCASE ORDER BY sku LIMIT 1", (sku,)).fetchone()
    return r["sku"] if r else None
