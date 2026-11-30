"""Release 1.0: first start, HTTPS certificate, install as an app."""
import os
import subprocess
import sys
from pathlib import Path

import auth


def test_first_start_sets_admin_password_and_backup(tmp_path):
    """A new install: the setup screen sets the ADMIN password (from the server
    only), removes FIRST-ADMIN.txt and can set the second backup place."""
    backend = os.path.dirname(auth.__file__)
    (tmp_path / "data").mkdir()
    db = tmp_path / "data" / "new.db"
    cloud = tmp_path / "GoogleDrive"
    cloud.mkdir()
    code = f"""
import os, sys
sys.path.insert(0, {backend!r})
from fastapi.testclient import TestClient
import main
c = TestClient(main.app)
assert c.get('/api/setup/state').json() == {{'needed': True, 'here': True}}
assert c.post('/api/setup', json={{'password': 'short'}}).status_code == 400
r = c.post('/api/setup', json={{'password': 'my-own-pass-1', 'dir2': {str(cloud)!r}}})
assert r.status_code == 200, r.text
assert r.json()['token'] and not r.json()['fchg']
assert c.get('/api/setup/state').json()['needed'] is False
assert c.post('/api/setup', json={{'password': 'another-pass-2'}}).status_code == 409
assert c.post('/api/auth/login', json={{'code': 'ADMIN', 'password': 'my-own-pass-1'}}).status_code == 200
print('OK')
"""
    env = {k: v for k, v in os.environ.items() if k != "SM_FIRST_PASSWORD"}
    env["SM_DB"] = str(db)
    out = subprocess.run([sys.executable, "-c", code], cwd=backend, env=env, capture_output=True, text=True, timeout=120)
    assert out.returncode == 0 and "OK" in out.stdout, out.stderr[-2000:]
    assert not (tmp_path / "data" / "FIRST-ADMIN.txt").exists()
    assert list((cloud / "Freyja backups").glob("new-*.db"))


def test_setup_refused_from_another_computer(api, monkeypatch):
    import firstrun
    monkeypatch.setattr(firstrun, "needed", lambda: True)
    # the test client counts as this computer; any other address must be refused
    monkeypatch.setattr(firstrun, "LOCAL_HOSTS", {"127.0.0.1"})
    r = api.c.post("/api/setup", json={"password": "long-enough-1"})
    assert r.status_code == 403
    assert api.c.get("/api/setup/state").json() == {"needed": True, "here": False}


def test_already_set_up_database_shows_no_setup(api):
    assert api.c.get("/api/setup/state").json()["needed"] is False


def test_certificate_for_every_name_and_trusted_through_the_ca(tmp_path):
    import certs
    from cryptography import x509
    crt, key, cer = certs.ensure(tmp_path)
    names, ips = certs.this_computer()
    c = x509.load_pem_x509_certificate(crt.read_bytes())
    ca = x509.load_der_x509_certificate(cer.read_bytes())
    assert c.issuer == ca.subject
    san = c.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    assert "localhost" in san.get_values_for_type(x509.DNSName)
    assert "127.0.0.1" in [str(i) for i in san.get_values_for_type(x509.IPAddress)]
    ca.public_key().verify(c.signature, c.tbs_certificate_bytes,
                           __import__("cryptography.hazmat.primitives.asymmetric.ec", fromlist=["ECDSA"]).ECDSA(c.signature_hash_algorithm))
    first = crt.read_bytes()
    certs.ensure(tmp_path)                       # nothing changed: kept as it is
    assert crt.read_bytes() == first
    assert (tmp_path / "install-freyja-certificate.cmd").read_bytes().count(b"\r\n") > 5


def test_install_as_app_files(api):
    m = api.c.get("/manifest.webmanifest")
    assert m.status_code == 200 and m.json()["display"] == "standalone"
    for i in m.json()["icons"]:
        assert api.c.get(i["src"]).status_code == 200
    assert api.c.get("/sw.js").status_code == 200
    assert api.c.get("/cert/freyja-ca.cer").status_code == 404        # local install: no certificate
    assert api.c.get("/cert/../stock.db").status_code == 404


def test_launcher_reads_its_settings(tmp_path, monkeypatch):
    root = Path(auth.__file__).resolve().parent.parent
    sys.path.insert(0, str(root))
    import launcher
    ini = tmp_path / "freyja.ini"
    ini.write_text("[freyja]\nmode = team\ndata = " + str(tmp_path / "d") + "\n")
    monkeypatch.setenv("FREYJA_INI", str(ini))
    c = launcher.load()
    assert c["mode"] == "team" and c["port"] == 8443 and launcher.url(c).startswith("https://")
    ini.write_text("[freyja]\nmode = local\n")
    c = launcher.load()
    assert c["port"] == 8000 and launcher.url(c) == "http://localhost:8000/"


def test_first_steps_follow_the_data(api):
    d = api.get("/firststeps")
    keys = [s["key"] for s in d["steps"]]
    assert keys == ["company", "warehouse", "supplier", "part", "stock", "backup", "users"]
    assert d["all_done"] == all(s["done"] for s in d["steps"])
    assert next(s for s in d["steps"] if s["key"] == "backup")["done"] is False


def test_po_list_counts_service_lines():
    import purchasing, inspect
    assert "f.ltyp = 'F'" in inspect.getsource(purchasing.list_pos).split("AS nlines")[0]


def test_launcher_expands_variables_in_data_path(tmp_path, monkeypatch):
    """The Store version keeps its data in %USERPROFILE%\\Freyja."""
    import importlib, sys
    root = Path(__file__).resolve().parent.parent
    sys.path.insert(0, str(root))
    launcher = importlib.import_module("launcher")
    ini = tmp_path / "f.ini"
    ini.write_text("[freyja]\nmode = local\ndata = $FREYJA_T_HOME/Freyja\n", encoding="utf-8")
    monkeypatch.setenv("FREYJA_INI", str(ini))
    monkeypatch.setenv("FREYJA_T_HOME", str(tmp_path))
    assert launcher.load()["data"] == tmp_path / "Freyja"


def test_finance_exports_go_next_to_the_database():
    import core, finance
    assert finance.AUTO_DIR == core.DB_PATH.parent / "exports"


def test_msix_files_are_consistent():
    import xml.dom.minidom
    root = Path(__file__).resolve().parent.parent / "installer" / "msix"
    m = xml.dom.minidom.parse(str(root / "AppxManifest.xml"))
    names = {e.getAttribute("Executable") for e in m.getElementsByTagName("Application")}
    names |= {e.getAttribute("Executable") for e in m.getElementsByTagName("desktop:Extension")}
    assert names == {"Freyja.exe", "Freyja-serve.exe"}
    for tag, attr in (("uap:VisualElements", "Square150x150Logo"), ("uap:VisualElements", "Square44x44Logo")):
        assert (root / m.getElementsByTagName(tag)[0].getAttribute(attr).replace("\\", "/")).is_file()
    assert (root / "Assets" / "StoreLogo.png").is_file()
    assert "%USERPROFILE%" in (root / "freyja.ini").read_text()
    assert (root / "build-msix.ps1").read_bytes().count(b"\r\n") > 20
