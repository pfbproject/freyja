"""Freyja launcher — starts the server, keeps it running, opens the window.

    python launcher.py open     open Freyja in its own window (starts it if needed)
    python launcher.py serve    run Freyja and restart it if it ever stops
                                (what Windows starts at log-in / at boot)
    python launcher.py stop     stop it
    python launcher.py cert     make / renew the HTTPS certificate and say where it is
    python launcher.py info     show the settings in use

The Windows installer writes freyja.ini next to this file:

    [freyja]
    mode = local        ; local = just this computer, team = server for my team
    port = 8000         ; team: 8443
    data = C:\\ProgramData\\Freyja\\data
    ; cert_file / key_file = your own certificate (team mode), optional

Without freyja.ini (a developer's copy) Freyja runs in local mode on port 8000
with the database in data/ next to this file — the same as running uvicorn by hand.
"""
import configparser
import os
import shutil
import ssl
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
BACKEND = HERE / "backend"


# ─── settings ───

def load():
    cfg = configparser.ConfigParser()
    for f in (os.environ.get("FREYJA_INI"), HERE / "freyja.ini",
              Path(os.environ.get("ProgramData", "/nonexistent")) / "Freyja" / "freyja.ini"):
        if f and Path(f).is_file():
            raw = Path(f).read_bytes()
            # UTF-8 (with or without the BOM Windows tools add), else the Windows code page
            # (Inno Setup writes INI files that way): a path like C:\Users\Clément must survive.
            for enc in ("utf-8-sig", "cp1252"):
                try:
                    cfg.read_string(raw.decode(enc))
                    break
                except UnicodeDecodeError:
                    continue
            break
    s = cfg["freyja"] if cfg.has_section("freyja") else {}
    mode = (s.get("mode") or "local").strip().lower()
    mode = "team" if mode == "team" else "local"
    port = int(s.get("port") or (8443 if mode == "team" else 8000))
    # %USERPROFILE%-style variables are allowed (the Microsoft Store package uses them)
    data = Path(os.path.expandvars(s.get("data") or str(HERE / "data")))
    return {"mode": mode, "port": port, "data": data,
            "cert_file": (s.get("cert_file") or "").strip(), "key_file": (s.get("key_file") or "").strip()}


def url(c, host="localhost"):
    return f"{'https' if c['mode'] == 'team' else 'http'}://{host}:{c['port']}/"


def _log_file(c):
    d = c["data"] / "logs"
    d.mkdir(parents=True, exist_ok=True)
    return d / "freyja.log"


def _pid_file(c):
    return c["data"] / "freyja.pid"


def alive(c, wait=0.0):
    """Is a Freyja answering on the port? (wait: seconds to keep trying)"""
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE                     # only asking "are you there", not sending anything
    end = time.time() + wait
    while True:
        try:
            with urllib.request.urlopen(url(c, "127.0.0.1") + "api/version", timeout=2, context=ctx) as r:
                return b"Freyja" in r.read()
        except Exception:
            if time.time() >= end:
                return False
            time.sleep(0.5)


def _quiet():
    """pythonw has no console: send output to the log instead of nowhere."""
    if sys.stdout is None or sys.stderr is None:
        f = open(_log_file(load()), "a", encoding="utf-8", buffering=1)
        sys.stdout = sys.stdout or f
        sys.stderr = sys.stderr or f


def _no_window():
    return {"creationflags": 0x08000000} if os.name == "nt" else {}      # CREATE_NO_WINDOW


# ─── commands ───

def cmd_run():
    """One server process (serve restarts it)."""
    c = load()
    c["data"].mkdir(parents=True, exist_ok=True)
    os.environ["SM_DB"] = str(c["data"] / "stock.db")
    os.environ.setdefault("FREYJA_MODE", c["mode"])
    os.chdir(BACKEND)
    sys.path.insert(0, str(BACKEND))
    import uvicorn
    opts = {"host": "127.0.0.1", "port": c["port"], "log_level": "warning"}
    if c["mode"] == "team":
        opts["host"] = "0.0.0.0"
        if c["cert_file"] and c["key_file"]:
            opts["ssl_certfile"], opts["ssl_keyfile"] = c["cert_file"], c["key_file"]
        else:
            import certs
            crt, key, _ = certs.ensure(c["data"] / "certs")
            opts["ssl_certfile"], opts["ssl_keyfile"] = str(crt), str(key)
    uvicorn.run("main:app", **opts)


def cmd_serve():
    """Keep Freyja running: start it, and start it again if it stops."""
    c = load()
    if alive(c):
        print("Freyja is already running on", url(c))
        return
    try:
        (c["data"] / "freyja.stop").unlink()            # an old stop request must not stop this start
    except OSError:
        pass
    _pid_file(c).parent.mkdir(parents=True, exist_ok=True)
    _pid_file(c).write_text(str(os.getpid()))
    log = open(_log_file(c), "a", encoding="utf-8")
    pause = 2
    try:
        while True:
            started = time.time()
            log.write(f"\n--- {time.strftime('%Y-%m-%d %H:%M:%S')} starting Freyja ({c['mode']}, port {c['port']})\n")
            log.flush()
            child = subprocess.Popen([sys.executable, str(HERE / "launcher.py"), "run"],
                                     stdout=log, stderr=log, cwd=str(HERE), **_no_window())
            (c["data"] / "freyja-child.pid").write_text(str(child.pid))
            code = child.wait()
            log.write(f"--- {time.strftime('%Y-%m-%d %H:%M:%S')} Freyja stopped (code {code})\n")
            log.flush()
            if (c["data"] / "freyja.stop").exists():
                (c["data"] / "freyja.stop").unlink()
                break
            if alive(c, wait=3):            # another copy took the port (started twice at log-in): leave it to that one
                break
            pause = 2 if time.time() - started > 60 else min(pause * 2, 60)   # don't spin on a crash at start
            time.sleep(pause)
    finally:
        for f in (_pid_file(c), c["data"] / "freyja-child.pid"):
            try:
                f.unlink()
            except OSError:
                pass


def cmd_stop():
    c = load()
    (c["data"]).mkdir(parents=True, exist_ok=True)
    (c["data"] / "freyja.stop").write_text("stop")
    for f in (_pid_file(c), c["data"] / "freyja-child.pid"):
        try:
            pid = int(f.read_text())
            if os.name == "nt":
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)], capture_output=True, **_no_window())
            else:
                os.kill(pid, 15)
        except (OSError, ValueError):
            pass
    print("Freyja stopped.")


def _browser():
    cands = []
    if os.name == "nt":
        for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles"),
                     os.environ.get("LOCALAPPDATA")):
            if base:
                cands += [Path(base) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
                          Path(base) / "Google" / "Chrome" / "Application" / "chrome.exe"]
    for n in ("msedge", "google-chrome", "chromium", "chromium-browser", "chrome"):
        w = shutil.which(n)
        if w:
            cands.append(Path(w))
    return next((str(p) for p in cands if p and Path(p).is_file()), None)


def cmd_open():
    """Open Freyja in its own window, like a normal program."""
    c = load()
    if not alive(c):
        if c["mode"] == "local":            # just this computer: start it quietly in the background
            exe = sys.executable
            if os.name == "nt" and exe.lower().endswith("python.exe"):
                w = Path(exe).with_name("pythonw.exe")
                exe = str(w) if w.exists() else exe
            subprocess.Popen([exe, str(HERE / "launcher.py"), "serve"], cwd=str(HERE),
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **_no_window())
        alive(c, wait=45)
    target = url(c)
    b = _browser()
    if b:
        subprocess.Popen([b, f"--app={target}"], **_no_window())
    else:
        import webbrowser
        webbrowser.open(target)


def cmd_cert():
    c = load()
    sys.path.insert(0, str(BACKEND))
    import certs
    crt, key, cer = certs.ensure(c["data"] / "certs")
    print("Server certificate:", crt)
    print("For the laptops   :", cer, "and", cer.with_name("install-freyja-certificate.cmd"))
    print("They can also download it from", url(c) + "cert/install-freyja-certificate.cmd")


def cmd_info():
    c = load()
    for k, v in c.items():
        print(f"{k:10}: {v}")
    print(f"{'address':10}: {url(c)}")
    print(f"{'running':10}: {'yes' if alive(c) else 'no'}")


def main(argv):
    cmd = (argv[1] if len(argv) > 1 else "open").lower()
    if cmd in ("serve", "run"):
        _quiet()
    {"run": cmd_run, "serve": cmd_serve, "stop": cmd_stop, "open": cmd_open,
     "cert": cmd_cert, "info": cmd_info}.get(cmd, lambda: print(__doc__))()


if __name__ == "__main__":
    main(sys.argv)
