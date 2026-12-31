"""1.1: the website — catalogue out, requests in — against the test website and, when PHP is here, the real mailbox."""
import base64
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
import zipfile
from io import BytesIO

import pytest

from test_options import OPTS, RED, _bike

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==")


@pytest.fixture(params=["python", "php"])
def site(request, api, tmp_path):
    """The mailbox running, and Freyja connected to it with the key it made itself."""
    if request.param == "php" and not shutil.which("php"):
        pytest.skip("no PHP on this computer")
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    api.post("/website/key")
    r = api.c.get("/api/website/kit", headers=api.h)
    z = zipfile.ZipFile(BytesIO(r.content))
    php = z.read("freyja/freyja-mailbox.php").decode()
    finger = re.search(r"KEY_SHA256 = '([0-9a-f]{64})'", php)[1]
    if request.param == "php":
        (tmp_path / "freyja").mkdir()
        (tmp_path / "freyja" / "freyja-mailbox.php").write_bytes(z.read("freyja/freyja-mailbox.php"))
        keep = tmp_path / "freyja"
        p = subprocess.Popen(["php", "-S", f"127.0.0.1:{port}", "-t", str(tmp_path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    else:
        keep = tmp_path
        (tmp_path / "key.sha256").write_text(finger)
        p = subprocess.Popen([sys.executable, os.path.join(ROOT, "website", "site_server.py")], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             env={**os.environ, "FREYJA_SITE_DATA": str(tmp_path), "FREYJA_SITE_PORT": str(port)})
    base = f"http://127.0.0.1:{port}"
    for _ in range(50):
        try:
            socket.create_connection(("127.0.0.1", port), 1).close()
            break
        except OSError:
            time.sleep(.1)
    api.put("/website", {"url": base + "/freyja/freyja-mailbox.php", "loc_id": api.W1})
    yield base, keep, request.param
    p.terminate()
    p.wait()


def _get(url, data=None, headers=None):
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data=data, headers=headers or {})) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def _send(base, **kw):
    b = {"model": "TITRACK", "choices": RED, "price_shown": 6088.5, "cur": "EUR", "name": "Aoife Byrne", "email": "aoife@rider.example", "note": "Hi", **kw}
    return _get(base + "/freyja/freyja-mailbox.php?do=send", json.dumps(b).encode(), {"Content-Type": "application/json"})[0]


def test_the_whole_way(api, site):
    base, keep, kind = site
    m = _bike(api)
    who = f"aoife.{kind}@rider.example"
    pic = api.post("/website/pictures", {"content": base64.b64encode(PNG).decode()})["file"]
    o = json.loads(json.dumps(OPTS))
    o[1]["values"][0].update(swatch="#c9281e", weeks=1, pictures=[{"file": pic, "z": 4, "wth": "WHL=ZIPP"}])
    api.put(f"/parts/{m}/options", o)
    assert api.post("/website/test")["ok"]
    api.put(f"/parts/{m}/website", {"on": True, "weeks": 6})
    assert api.get("/website")["changed"]
    st = api.post("/website/publish")
    assert not st["changed"] and st["published"]
    code, js = _get(base + "/freyja/freyja-catalogue.js")
    cat = json.loads(js.decode().split("=", 1)[1].strip().rstrip(";"))
    [model] = cat["models"]
    assert model["price"] == 3690 and model["weeks"] == 6                    # 3000 + 23 % VAT
    red = model["options"][1]["values"][0]
    assert red["price"] == 184.5 and red["pictures"] == [{"img": "pics/" + pic, "z": 4, "with": "WHL=ZIPP"}]
    assert _get(base + "/freyja/pics/" + pic)[1] == PNG
    # nothing internal leaves: no component, no supplier
    assert not re.search(r"PAINT-RED|FRAME-|WH-ZIPP|GRP|SUP\b", js.decode())

    assert _send(base, email=who) == 200
    assert _send(base, email="not an address") == 400
    assert _send(base, website="http://spam.example", email=who) == 200       # the hidden field: thrown away
    r = api.post("/website/collect")
    assert r["new"] == 1 and api.post("/website/collect")["new"] == 0         # collected once, gone from the website
    req = r["requests"][0]
    assert req["choices"] == ["Size Large", "Colour Red", "Wheels Zipp"] and req["mail"] == who
    parts = api.get("/parts/search?sku=TITRACK*&limit=500")["total"]
    q = api.post(f"/website/requests/{req['id']}/quote")
    assert q["new_customer"] and not q["differs"] and q["now"] == 6088.5
    d = api.get(f"/sales/{q['quote']}")
    assert d["type"] == "QO" and d["stat"] == "DRAFT" and d["lines"][0]["sku"] == m and d["lines"][0]["price"] == 4950
    assert api.get("/parts/search?sku=TITRACK*&limit=500")["total"] == parts
    assert "handled already" in api.fails("POST", f"/website/requests/{req['id']}/quote")
    assert [w for w in api.get("/website")["requests"] if w["id"] == req["id"]][0]["mail"] is None      # cleared here once quoted
    # the same person again: the same customer
    _send(base, email=who.upper(), choices={**RED, "SIZE": "S"})
    req = api.post("/website/collect")["requests"][0]
    assert api.post(f"/website/requests/{req['id']}/quote")["customer"] == q["customer"]
    # choices that no longer exist: refused, nothing created, the request stays
    _send(base, choices={**RED, "SIZE": "XXL"}, email="new@rider.example")
    req = api.post("/website/collect")["requests"][0]
    assert "not a choice" in api.fails("POST", f"/website/requests/{req['id']}/quote")
    assert not [t for t in api.get("/third-parties?role=C") if t.get("mail") == "new@rider.example"]
    x = [w for w in api.post(f"/website/requests/{req['id']}/dismiss")["requests"] if w["id"] == req["id"]][0]
    assert x["stat"] == "DISMISSED" and x["name"] is None and x["mail"] is None
    # unticked: it leaves the website at the next publish
    api.put(f"/parts/{m}/website", {"on": False})
    api.post("/website/publish")
    assert json.loads(_get(base + "/freyja/freyja-catalogue.js")[1].decode().split("=", 1)[1].strip().rstrip(";"))["models"] == []
    api.put(f"/parts/{m}/options", OPTS)


def test_only_freyja_has_the_key(api, site):
    base, keep, kind = site
    box = base + "/freyja/freyja-mailbox.php?do="
    _send(base)
    for do in ("list", "ping", "pics"):
        assert _get(box + do)[0] == 403
        assert _get(box + do, headers={"X-Freyja-Key": "guess"})[0] == 403
    assert _get(box + "catalogue", b'{"models":[]}')[0] == 403
    assert _get(box + "done", b'{"ids":[]}')[0] == 403
    # the waiting requests cannot be read by their address either
    f = next(p for p in (keep / "requests").iterdir() if p.name.startswith("r-"))
    code, body = _get(f"{base}/freyja/requests/{f.name}")
    assert b"Aoife" not in body
    assert _get(base + "/freyja/pics/..%2f..%2fkey.sha256")[0] in (400, 403, 404)
    api.post("/website/collect")
    api.post("/website/key")                       # a new key: the old mailbox refuses it, and Freyja says what to do
    assert "refused the key" in api.fails("POST", "/website/test")


def test_php_brakes_a_flood(api, site):
    base, keep, kind = site
    if kind != "php":
        pytest.skip("only the real mailbox")
    assert [_send(base) for _ in range(11)] == [200] * 10 + [429]


def test_script_in_a_name_stays_text(api, site):
    base, keep, kind = site
    api.post("/parts", {"sku": f"EVIL-{kind}", "name": "</script><script>alert(1)</script>", "uni": "u", "lprc": 5})
    api.put(f"/parts/EVIL-{kind}/website", {"on": True})
    api.post("/website/publish")
    assert b"</script>" not in _get(base + "/freyja/freyja-catalogue.js")[1]
    api.put(f"/parts/EVIL-{kind}/website", {"on": False})


def test_addresses_and_pictures(api):
    for bad in ("http://www.shop.example/freyja/freyja-mailbox.php", "https://shop.example/freyja", "ftp://x/y.php", "https://a:b@shop.example/x.php"):
        assert "address" in api.fails("PUT", "/website", {"url": bad})
    assert "PNG" in api.fails("POST", "/website/pictures", {"content": base64.b64encode(b"<svg onload=x>").decode()})
    assert api.c.get("/api/website/pictures/..%2Fsecret.key", headers=api.h).status_code >= 400


def _quote_of(api, req):
    return api.get(f"/sales/{req['orh']}")


def test_quotations_on_their_own(api, site):
    base, _keep, kind = site
    m = _bike(api)
    pic = api.post("/website/pictures", {"content": base64.b64encode(PNG).decode()})["file"]
    o = json.loads(json.dumps(OPTS))
    red = o[1]["values"][0]
    red["pictures"] = [{"file": pic, "z": 4, "wth": None}]
    o[0]["values"][1]["moves"] = [{"first": 4, "last": 4, "x": 1, "y": -4.4}]
    api.put(f"/parts/{m}/options", o)
    api.put(f"/parts/{m}/website", {"on": True, "weeks": 6})
    price = next(x for x in api.post("/website/publish")["models"] if x["sku"] == m)["price"]
    assert price
    who = f"auto.{kind}@rider.example"
    try:
        # by hand first: nothing happens alone, and a wrong price shows no reason
        _send(base, price_shown=1, email=who)
        w = api.post("/website/collect")
        assert w["new"] == 1 and w["made"] == 0 and not w["auto_quote"]
        r = next(x for x in w["requests"] if x["stat"] == "NEW")
        assert r["why"] is None and r["pic"] == [{"f": pic, "x": 1.0, "y": -4.4}]
        shown = api.post(f"/website/requests/{r['id']}/quote")["now"]

        assert api.put("/website/auto-quote", {"on": True})["auto_quote"]
        _send(base, price_shown=shown, email=f"new.{who}", name="Oisin Kelly")
        _send(base, price_shown=shown - 50, email=f"cheap.{who}")
        _send(base, price_shown=shown, email=f"odd.{who}", choices={**RED, "COL": "GONE"})
        w = api.post("/website/collect")
        assert w["new"] == 3 and w["made"] == 1
        waiting = [x for x in w["requests"] if x["stat"] == "NEW"]
        assert len(waiting) == 2 and all(x["why"] for x in waiting) and any("today it is" in x["why"] for x in waiting)
        done = next(x for x in w["requests"] if x["name"] == "Oisin Kelly")
        assert done["quote_stat"] == "DRAFT" and done["fauto"] == 1
        q = _quote_of(api, done)
        assert q["stat"] == "DRAFT" and abs(q["total_gross"] - shown) < .02
        assert "P" in api.get(f"/third-parties/{q['trd_code']}")["role"]
        assert "prospect" in api.fails("POST", "/sales", {"type": "SO", "customer": q["trd_code"], "loc_id": api.W1})

        # sent: the picture is kept, whatever is drawn later
        want = [{"f": pic, "x": 1.0, "y": -4.4}]
        assert q["lines"][0]["pic"] == want
        api.post(f"/sales/{q['id']}/action", {"action": "send"})
        html = api.c.get(f"/print/sale/{q['id']}", headers=api.h).text
        assert "data:image/png;base64," in html and "translate(1.0%,-4.4%)" in html
        o[0]["values"][1]["moves"] = []
        api.put(f"/parts/{m}/options", o)
        assert _quote_of(api, done)["lines"][0]["pic"] == want
        so = api.post(f"/sales/{q['id']}/action", {"action": "accept"})["order"]
        assert so["lines"][0]["pic"] == want and so["lines"][0]["sku"] != m
        assert api.get(f"/third-parties/{q['trd_code']}")["role"] == "C"
        api.post(f"/sales/{so['id']}/action", {"action": "confirm"})
        assert api.post("/mo", {"so_line": so["lines"][0]["id"]})["pic"] == want

        # the price is put right: what waited goes through the next time; off again: nothing alone
        api.put("/website/auto-quote", {"on": False})
        assert all(x["why"] is None for x in api.get("/website")["requests"])
    finally:
        api.put("/website/auto-quote", {"on": False})
        for x in api.get("/website")["requests"]:
            if x["stat"] == "NEW":
                api.post(f"/website/requests/{x['id']}/dismiss")
        api.put(f"/parts/{m}/options", OPTS)


def test_every_choice_is_said_once():
    import partopts
    assert partopts.say("Bottle and cage", "Bottle and cage") == "Bottle and cage"
    assert partopts.say("Pedals", "Flat pedals") == "Flat pedals" and partopts.say("Colour", "Red") == "Colour Red"
