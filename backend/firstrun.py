"""Freyja — the first start of a new install, and the certificate download.

A brand-new database has one administrator, ADMIN, with a random password
written to FIRST-ADMIN.txt (upgrade.py). Installed with the Windows installer
there is no console to read it from, so the first screen asks the person at
the server to choose the administrator password and the second backup place.

That screen only works:
  - while FIRST-ADMIN.txt is still there and ADMIN has never chosen a password,
  - from the computer Freyja runs on (127.0.0.1): on a network nobody else can
    take the administrator account before the owner does.
Afterwards it is gone for good.

/cert/... hands the laptops the certificate to trust in "Server for my team"
(see certs.py). Public on purpose: it is a public certificate, no secret.
"""
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel

import auth
import backups
import core
import upgrade

router = APIRouter()
LOCAL_HOSTS = {"127.0.0.1", "::1", "localhost", "testclient"}


def _note() -> Path:
    return Path(core.DB_PATH).resolve().parent / upgrade.FIRST_NOTE


def needed() -> bool:
    if not _note().exists():
        return False
    conn = core.get_conn()
    try:
        r = conn.execute("SELECT fchg FROM usr WHERE code = 'ADMIN' AND fprf = 0").fetchone()
        return bool(r and r["fchg"])
    finally:
        conn.close()


def _local(request: Request) -> bool:
    return bool(request.client) and request.client.host in LOCAL_HOSTS


@router.get("/api/setup/state")
def state(request: Request):
    return {"needed": needed(), "here": _local(request)}


@router.get("/api/setup/places")
def setup_places(request: Request):
    """The cloud folders of this computer, for the setup screen (nobody is signed in yet)."""
    return backups.detect_places() if needed() and _local(request) else []


class SetupIn(BaseModel):
    password: str
    dir2: Optional[str] = None


@router.post("/api/setup")
def setup(body: SetupIn, request: Request):
    if not needed():
        raise HTTPException(409, "Freyja is already set up — sign in")
    if not _local(request):
        raise HTTPException(403, "Finish the setup on the computer where Freyja is installed")
    if len(body.password) < 8:
        raise HTTPException(400, "Choose a password of at least 8 characters")
    if (body.dir2 or "").strip():
        backups._check_folder(body.dir2)           # refuse before changing anything
    conn = core.get_conn()
    try:
        conn.execute("UPDATE usr SET pwd = ?, fchg = 0 WHERE code = 'ADMIN' AND fprf = 0",
                     (auth.hash_password(body.password),))
        conn.commit()
    finally:
        conn.close()
    try:
        _note().unlink()
    except OSError:
        pass
    if (body.dir2 or "").strip():
        backups.save(backups.BackupIn(dir2=body.dir2))
    return auth.login(auth.LoginIn(code="ADMIN", password=body.password), request)


# ─── First steps (Freyja the helper shows them on the home screen) ───
# Each step is done when the data says so: nothing to tick by hand.
FIRST_STEPS = [
    ("company", "Create your company", "Parameters > Third parties: tick the Own company role", "company"),
    ("warehouse", "Add a warehouse", "Still on your company: add a location of type Warehouse", "company"),
    ("supplier", "Add a supplier", "Parameters > Third parties: tick the Supplier role", "company"),
    ("part", "Create your first part", "Parts: type a part number and a name, then Create part", "parts"),
    ("stock", "Put in your opening stock", "Stock > Stock movements: an adjustment in, or Parameters > Import", "stock"),
    ("backup", "Choose a second place for the backups", "Parameters > General > Backups (OneDrive, Google Drive…)", "backup"),
    ("users", "Add the people who will use Freyja", "Parameters > Users", "users"),
]


@router.get("/api/firststeps")
def first_steps():
    conn = core.get_conn()
    try:
        one = lambda sql: bool(conn.execute(sql).fetchone())          # noqa: E731
        done = {
            "company": one("SELECT 1 FROM trd WHERE role LIKE '%O%' LIMIT 1"),
            "warehouse": one("SELECT 1 FROM loc l JOIN trd t ON t.id = l.trd WHERE t.role LIKE '%O%' LIMIT 1"),
            "supplier": one("SELECT 1 FROM trd WHERE role LIKE '%S%' LIMIT 1"),
            "part": one("SELECT 1 FROM par LIMIT 1"),
            "stock": one("SELECT 1 FROM mvl LIMIT 1") or one("SELECT 1 FROM stk WHERE qty <> 0 LIMIT 1"),
            "backup": bool(backups.second_dir(conn)),
            "users": conn.execute("SELECT COUNT(*) FROM usr WHERE fprf = 0").fetchone()[0] > 1,
        }
    finally:
        conn.close()
    steps = [{"key": k, "title": t, "how": h, "go": g, "done": done[k]} for k, t, h, g in FIRST_STEPS]
    return {"steps": steps, "all_done": all(x["done"] for x in steps)}


# ─── the certificate the laptops trust (Server for my team) ───

CERT_FILES = {"freyja-ca.cer": "application/pkix-cert",
              "install-freyja-certificate.cmd": "application/octet-stream"}


@router.get("/cert/{name}")
def cert_file(name: str):
    if name not in CERT_FILES:
        raise HTTPException(404, "Not found")
    f = Path(core.DB_PATH).resolve().parent / "certs" / name
    if not f.exists():
        raise HTTPException(404, "This Freyja does not use its own certificate")
    return FileResponse(f, media_type=CERT_FILES[name], filename=name)
