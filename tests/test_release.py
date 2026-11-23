"""Release checks (1 December 2026): sign-in throttling."""
import auth


def _login(api, code, pwd):
    return api.c.post("/api/auth/login", json={"code": code, "password": pwd})


def test_signin_locked_after_five_wrong_passwords(api):
    auth.reset_throttle()
    api.post("/users", {"code": "LOCK1", "name": "Lock", "surn": "Test", "password": "right-pass1", "prf": "MASTER"})
    for _ in range(auth.LOCK_FAILS):
        assert _login(api, "LOCK1", "wrong").status_code == 401
    r = _login(api, "LOCK1", "right-pass1")              # right password, but locked now
    assert r.status_code == 429 and "Too many wrong passwords" in r.json()["detail"]
    assert int(r.headers["Retry-After"]) > 0
    assert _login(api, "lock1", "right-pass1").status_code == 429   # code is not case-sensitive
    auth.reset_throttle()
    assert _login(api, "LOCK1", "right-pass1").status_code == 200


def test_signin_success_clears_the_count(api):
    auth.reset_throttle()
    api.post("/users", {"code": "LOCK2", "name": "Lock", "surn": "Two", "password": "right-pass2", "prf": "MASTER"})
    for _ in range(auth.LOCK_FAILS - 1):
        assert _login(api, "LOCK2", "wrong").status_code == 401
    assert _login(api, "LOCK2", "right-pass2").status_code == 200
    for _ in range(auth.LOCK_FAILS - 1):                  # a fresh count after the good sign-in
        assert _login(api, "LOCK2", "wrong").status_code == 401
    assert _login(api, "LOCK2", "right-pass2").status_code == 200
    auth.reset_throttle()


def test_signin_one_user_locked_does_not_lock_another(api):
    auth.reset_throttle()
    api.post("/users", {"code": "LOCK3", "name": "Lock", "surn": "Three", "password": "right-pass3", "prf": "MASTER"})
    for _ in range(auth.LOCK_FAILS):
        _login(api, "NOBODY", "wrong")
    assert _login(api, "NOBODY", "x").status_code == 429
    assert _login(api, "LOCK3", "right-pass3").status_code == 200
    auth.reset_throttle()


def test_signin_address_limit_across_codes(api):
    auth.reset_throttle()
    for i in range(auth.LOCK_FAILS_ADDR):
        assert _login(api, f"GUESS{i}", "wrong").status_code == 401
    assert _login(api, "ADMIN", "anything").status_code == 429   # this address is braked for every code
    auth.reset_throttle()



def test_new_database_has_no_shared_starter_password(tmp_path):
    """A brand-new database gets a random first password, shown once and written
    to FIRST-ADMIN.txt next to the database; the old pfb123 never works."""
    import os, sqlite3, subprocess, sys
    backend = os.path.dirname(auth.__file__)
    db = tmp_path / "fresh.db"
    env = {k: v for k, v in os.environ.items() if k != "SM_FIRST_PASSWORD"}
    env["SM_DB"] = str(db)
    out = subprocess.run([sys.executable, "-c", "import main"], cwd=backend, env=env,
                         capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stderr
    note = (tmp_path / "FIRST-ADMIN.txt").read_text(encoding="utf-8")
    pwd = note.split("password ")[1].split()[0]
    assert pwd in out.stdout and len(pwd) >= 12
    conn = sqlite3.connect(db)
    stored, fchg = conn.execute("SELECT pwd, fchg FROM usr WHERE code = 'ADMIN'").fetchone()
    conn.close()
    assert fchg == 1 and auth.check_password(pwd, stored) and not auth.check_password("pfb123", stored)


def test_backups_go_next_to_the_database_not_the_real_folder():
    import core
    from pathlib import Path
    assert core.BACKUP_DIR == Path(core.DB_PATH).resolve().parent / "backup"
    assert core.BACKUP_DIR != (core.ROOT / "data" / "backup").resolve()   # tests run on a temp database
    t = core.backup_db("test")
    assert t and t.parent == core.BACKUP_DIR and t.name.startswith(Path(core.DB_PATH).stem + "-")
