"""Freyja — backups to a second place.

The app already copies the database into data/backup/ on startup and every
6 hours (core.backup_db). Those copies sit on the same disk: a stolen or dead
laptop takes them too. So each copy is also sent to a SECOND FOLDER the
customer chooses: their OneDrive, Google Drive, Dropbox, iCloud Drive, Box,
a USB disk or a network share. Every one of those cloud services syncs a
normal folder on the computer, so "connecting" a cloud is just pointing
Freyja at that folder: no account, no password, no API key kept in Freyja.

What goes there, in <folder>/Freyja backups/:
  - the database copies (the 20 most recent are kept there too)
  - files/ : the attached documents (data/files), only new or changed files
    are copied, nothing is ever deleted there

Settings (cfg): bak.dir2 = the folder, empty = not set (the welcome screen
then warns people who can change settings).
"""
import os
import shutil
import string
import threading
from datetime import datetime
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

import audit
import core

router = APIRouter()

SUB = "Freyja backups"
_state = {"last": None, "last_ok": None, "error": None}
_lock = threading.Lock()


def _cfg(conn, key, default=None):
    r = conn.execute("SELECT val FROM cfg WHERE key = ?", (key,)).fetchone()
    return r["val"] if r and r["val"] is not None else default


def second_dir(conn=None) -> Optional[Path]:
    own = conn is None
    conn = conn or core.get_conn()
    try:
        v = (_cfg(conn, "bak.dir2", "") or "").strip()
        return Path(v) if v else None
    except Exception:
        return None
    finally:
        if own:
            conn.close()


# ─── Finding the cloud folders on this computer ───

def _cand(paths):
    seen, out = set(), []
    for label, p in paths:
        try:
            if p and Path(p).is_dir():
                key = str(Path(p).resolve()).lower()
                if key not in seen:
                    seen.add(key)
                    out.append({"name": label, "path": str(Path(p))})
        except OSError:
            pass
    return out


def detect_places():
    """Cloud and sync folders found on this computer (Windows, macOS, Linux)."""
    home = Path.home()
    c = []
    # OneDrive, personal and work/school. Windows sets these variables; the folder name
    # tells them apart ("OneDrive" vs "OneDrive - Company"), so two buttons never look the same.
    def od_label(p):
        n = Path(p).name
        return "OneDrive (personal)" if n == "OneDrive" else n.replace("OneDrive - ", "OneDrive · ")
    for var in ("OneDriveConsumer", "OneDriveCommercial", "OneDrive"):
        v = os.environ.get(var)
        if v:
            c.append((od_label(v), v))
    for p in sorted(home.glob("OneDrive*")):
        c.append((od_label(p), p))
    # Google Drive for desktop: a drive letter (G:) with "My Drive", or a folder in the home
    if os.name == "nt":
        for letter in string.ascii_uppercase:
            for sub in ("My Drive", "Mon Drive", "Mi unidad", "Meine Ablage"):
                c.append(("Google Drive", f"{letter}:\\{sub}"))
    for p in (home / "Google Drive" / "My Drive", home / "Google Drive", home / "My Drive"):
        c.append(("Google Drive", p))
    for p in sorted((home / "Library" / "CloudStorage").glob("*")) if (home / "Library" / "CloudStorage").is_dir() else []:
        n = p.name.split("-")[0]
        c.append((n.replace("GoogleDrive", "Google Drive"), p / "My Drive" if (p / "My Drive").is_dir() else p))
    # Dropbox, iCloud, Box, pCloud, Nextcloud
    c += [("Dropbox", home / "Dropbox"), ("Dropbox", home / "Dropbox (Personal)"),
          ("iCloud Drive", home / "iCloudDrive"),
          ("iCloud Drive", home / "Library" / "Mobile Documents" / "com~apple~CloudDocs"),
          ("Box", home / "Box"), ("pCloud", home / "pCloudDrive"), ("Nextcloud", home / "Nextcloud")]
    return _cand(c)


# ─── Copying ───

def _keep_recent(folder: Path, stem: str):
    old = sorted(folder.glob(f"{stem}-[0-9]*.db"))[:-core.BACKUP_KEEP]
    for f in old:
        try:
            f.unlink()
        except OSError:
            pass


def _mirror_files(dst_root: Path):
    src_root = core.DB_PATH.resolve().parent / "files"
    if not src_root.is_dir():
        return 0
    n = 0
    for src in src_root.rglob("*"):
        if not src.is_file():
            continue
        dst = dst_root / "files" / src.relative_to(src_root)
        try:
            if dst.exists() and dst.stat().st_size == src.stat().st_size and dst.stat().st_mtime >= src.stat().st_mtime:
                continue
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            n += 1
        except OSError:
            pass
    return n


def copy_to_second(copy: Optional[Path]):
    """Send one backup (made by core.backup_db) to the second folder. Never raises."""
    if not copy:
        return False
    d2 = second_dir()
    if not d2:
        return False
    with _lock:
        _state["last"] = datetime.now().isoformat(timespec="seconds")
        try:
            target = d2 / SUB
            target.mkdir(parents=True, exist_ok=True)
            shutil.copy2(copy, target / copy.name)
            _keep_recent(target, Path(core.DB_PATH).stem)
            _mirror_files(target)
            _state["last_ok"] = _state["last"]
            _state["error"] = None
            return True
        except Exception as e:                    # a failed copy must never stop the app
            _state["error"] = f"{type(e).__name__}: {e}"
            print(f"[backup] second copy failed: {e}")
            return False


def backup_both(tag="auto"):
    """One backup in data/backup/ and, if set, in the second folder."""
    t = core.backup_db(tag)
    copy_to_second(t)
    return t


def _check_folder(p: str) -> Path:
    p = (p or "").strip().strip('"')
    if not p:
        raise HTTPException(400, "Choose a folder")
    path = Path(os.path.expanduser(p))
    if not path.is_absolute():
        raise HTTPException(400, "Give the full path of the folder, e.g. C:\\Users\\you\\OneDrive")
    if not path.is_dir():
        raise HTTPException(400, f"This folder does not exist on the computer that runs Freyja: {path}")
    db_dir = core.DB_PATH.resolve().parent
    try:
        if path.resolve() == db_dir or db_dir in path.resolve().parents:
            raise HTTPException(400, "Choose a folder outside Freyja's data folder — the point is a second place")
    except OSError:
        pass
    try:
        (path / SUB).mkdir(exist_ok=True)
        probe = path / SUB / ".freyja-write-test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
    except OSError as e:
        raise HTTPException(400, f"Freyja cannot write in this folder: {e}")
    return path


# ─── Endpoints ───

@router.get("/api/backup/status")
def status():
    conn = core.get_conn()
    try:
        d2 = second_dir(conn)
    finally:
        conn.close()
    copies = sorted(core.BACKUP_DIR.glob(f"{Path(core.DB_PATH).stem}-[0-9]*.db")) if core.BACKUP_DIR.is_dir() else []
    return {
        "dir1": str(core.BACKUP_DIR),
        "dir2": str(d2) if d2 else "",
        "dir2_ok": bool(d2 and d2.is_dir()),
        "last_local": copies[-1].name if copies else None,
        "count_local": len(copies),
        "last_second": _state["last_ok"],
        "error": _state["error"],
        "every_hours": core.BACKUP_HOURS,
        "keep": core.BACKUP_KEEP,
    }


@router.get("/api/backup/places")
def places():
    return detect_places()


class BackupIn(BaseModel):
    dir2: Optional[str] = None


@router.put("/api/backup/settings")
def save(body: BackupIn):
    val = "" if not (body.dir2 or "").strip() else str(_check_folder(body.dir2))
    conn = core.get_conn()
    try:
        trk = audit.track(conn, "cfg", key=["key"]).start()
        conn.execute("INSERT INTO cfg (key, val) VALUES ('bak.dir2', ?) "
                     "ON CONFLICT(key) DO UPDATE SET val = excluded.val", (val,))
        trk.done()
        conn.commit()
    finally:
        conn.close()
    if val:                                       # a first copy straight away, so the folder is proven
        backup_both("manual")
    return status()


@router.post("/api/backup/now")
def now():
    t = backup_both("manual")
    if not t:
        raise HTTPException(500, "The backup failed — see the window that runs Freyja")
    return status()
