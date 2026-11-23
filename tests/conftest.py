"""Test setup: a brand-new, empty database in a temp folder, the app started
on it, and a small world created through the API — one own company with two
warehouses (EUR and GBP), a supplier, a carrier, customers and parts.
Nothing here touches data/stock.db.

Run from the project folder:   py -m pytest
"""
import os
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))
_tmp = tempfile.mkdtemp(prefix="freyja-test-")
os.environ["SM_DB"] = str(Path(_tmp) / "test.db")
os.environ["SM_AUDIT_STRICT"] = "1"     # a change-log error fails the test
os.environ["SM_NO_AUTO_PDF"] = "1"
os.environ["SM_FIRST_PASSWORD"] = "first-pass-1"   # the first administrator of a new database      # issued documents: PDFs only where a test asks for them

from fastapi.testclient import TestClient  # noqa: E402

import main  # noqa: E402  (creates and upgrades the empty test database)


class Api:
    """Thin client: api.post('/sales', {...}) -> json, and the status kept."""

    def __init__(self, client, token):
        self.c = client
        self.h = {"x-token": token}
        self.status = None

    def _do(self, method, url, body=None, ok=True):
        r = self.c.request(method, "/api" + url, json=body, headers=self.h)
        self.status = r.status_code
        data = r.json() if r.headers.get("content-type", "").startswith("application/json") else r.text
        if ok and r.status_code >= 300:
            raise AssertionError(f"{method} {url} -> {r.status_code}: {data}")
        return data

    def get(self, url, **kw): return self._do("GET", url, **kw)
    def post(self, url, body=None, **kw): return self._do("POST", url, body, **kw)
    def patch(self, url, body=None, **kw): return self._do("PATCH", url, body, **kw)
    def put(self, url, body=None, **kw): return self._do("PUT", url, body, **kw)
    def delete(self, url, **kw): return self._do("DELETE", url, **kw)

    def fails(self, method, url, body=None):
        """The call must be refused; returns the message."""
        d = self._do(method, url, body, ok=False)
        assert self.status >= 400, f"{method} {url} should have been refused"
        return d.get("detail") if isinstance(d, dict) else d

    def print_page(self, path):
        r = self.c.get(path, params={"token": self.h["x-token"]})
        return r.status_code, r.text


@pytest.fixture(scope="session")
def api():
    client = TestClient(main.app)
    # The first administrator of a new database must change the starter password.
    tok = client.post("/api/auth/login", json={"code": "ADMIN", "password": "first-pass-1"}).json()["token"]
    client.post("/api/auth/password", json={"old": "first-pass-1", "new": "test-password-1"}, headers={"x-token": tok})
    tok = client.post("/api/auth/login", json={"code": "ADMIN", "password": "test-password-1"}).json()["token"]
    a = Api(client, tok)
    _world(a)
    return a


def _world(a):
    a.put("/currencies", [{"code": "EUR", "name": "Euro", "sym": "€", "rate": 1, "fbase": 1},
                          {"code": "GBP", "name": "Pound sterling", "sym": "£", "rate": 1.17, "fbase": 0}])
    a.post("/third-parties", {"code": "OWN", "name": "Test company", "role": "O", "locations": [
        {"code": "W1", "name": "Dublin", "type": "WH", "cur": "EUR"},
        {"code": "W2", "name": "Belfast", "type": "WH", "cur": "GBP"}]})
    a.post("/third-parties", {"code": "SUP", "name": "Supplier", "role": "S", "lead": 5, "coef": 1.2})
    a.post("/third-parties", {"code": "CAR", "name": "Carrier", "role": "T"})
    a.post("/third-parties", {"code": "CUS", "name": "Customer", "role": "C", "pday": 30})
    a.post("/third-parties", {"code": "EUC", "name": "EU customer", "role": "C", "vreg": "EU"})
    locs = {l["full"]: l["id"] for l in a.get("/locations")}
    a.W1, a.W2 = locs["OWNW1"], locs["OWNW2"]
    for sku, name in (("P100", "Filter"), ("P200", "Hose"), ("P300", "Belt")):
        a.post("/parts", {"sku": sku, "name": name, "uni": "u"})
        a.post(f"/parts/{sku}/suppliers", {"supplier": "SUP", "price": 10, "cur": "EUR", "fdef": 1})
    # Opening stock at a known cost: 100 x P100 at 12.00 in Dublin.
    a.post("/movements", {"type": "AI", "loc_id": a.W1, "note": "opening", "lines": [
        {"sku": "P100", "qty": 100, "val": 12}, {"sku": "P200", "qty": 50, "val": 5}]})
    a.put("/pricing/rules", [{"base": "PP", "coef": 1.5}])
