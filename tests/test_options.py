"""1.1: options on a made part — size, colour (a parameter, the painting is a
part), wheels — the builds they give, their price, their order to MO to stock."""
import sqlite3


def _bike(api, m="TITRACK"):
    """A bike model with a bill of materials and the options Size, Colour, Wheels, Bell."""
    if api._do("GET", f"/parts/{m}", ok=False) and api.status == 200:
        return m
    for s, n, c in (("FRAME-S", "Raw frame S", 800), ("FRAME-L", "Raw frame L", 850), ("PAINT-RED", "Painting red", 120),
                    ("PAINT-BLK", "Painting black", 100), ("WH-STD", "Standard wheels", 200), ("WH-ZIPP", "Zipp wheels", 1500),
                    ("GRP", "Groupset", 600), ("BELL", "Bell", 5), ("DECAL-L", "Decal set large", 8)):
        if api._do("GET", f"/parts/{s}", ok=False) and api.status == 200:
            continue
        api.post("/parts", {"sku": s, "name": n, "uni": "u"})
        api.post(f"/parts/{s}/suppliers", {"supplier": "SUP", "price": c, "cur": "EUR", "fdef": 1})
        api.post("/movements", {"type": "AI", "loc_id": api.W1, "note": "opening", "lines": [{"sku": s, "qty": 10, "val": c}]})
    api.post("/parts", {"sku": m, "name": "Titrack gravel", "uni": "u", "ptyp": "M", "lprc": 3000})
    b = api.post("/boms", {"sku": m})
    api.put(f"/boms/{b['id']}/lines", [{"sku": "GRP", "qty": 1}, {"sku": "WH-STD", "qty": 1}])
    api.post(f"/boms/{b['id']}/action", {"action": "release"})
    api.put(f"/parts/{m}/options", OPTS)
    return m


OPTS = [
    {"code": "size", "name": "Size", "in_sku": True, "group": "Frame", "values": [
        {"code": "S", "name": "Small", "lines": [{"sku": "FRAME-S"}]},
        {"code": "L", "name": "Large", "default": True, "lines": [{"sku": "FRAME-L"}]}]},
    {"code": "COL", "name": "Colour", "values": [
        {"code": "RED", "name": "Red", "price": 150, "lines": [{"sku": "PAINT-RED"}, {"sku": "DECAL-L", "wth": "SIZE=L"}]},
        {"code": "BLK", "name": "Black", "lines": [{"sku": "PAINT-BLK"}]}]},
    {"code": "WHL", "name": "Wheels", "values": [
        {"code": "STD", "name": "Standard"},
        {"code": "ZIPP", "name": "Zipp", "price": 1800, "lines": [{"act": "R", "old": "WH-STD", "sku": "WH-ZIPP"}]}]},
    {"code": "BELL", "name": "Bell", "required": False, "values": [{"code": "YES", "name": "Bell", "price": 9, "lines": [{"sku": "BELL"}]}]},
]
RED = {"SIZE": "L", "COL": "RED", "WHL": "ZIPP"}


def _so(api, **kw):
    return api.post("/sales", {"type": "SO", "customer": "CUS", "loc_id": api.W1, **kw})


def test_grid_is_checked(api):
    m = _bike(api)
    d = api.get(f"/parts/{m}/options")
    assert [o["code"] for o in d["options"]] == ["SIZE", "COL", "WHL", "BELL"]
    assert d["options"][2]["values"][1]["lines"][0]["old"] == "WH-STD"

    def bad(o):
        return api.fails("PUT", f"/parts/{m}/options", o)
    assert "not found" in bad([{"code": "A", "values": [{"code": "X", "lines": [{"sku": "NOPE"}]}]}])
    assert "twice" in bad([{"code": "A", "values": [{"code": "X"}, {"code": "x"}]}])
    assert "itself" in bad([{"code": "A", "values": [{"code": "X", "lines": [{"sku": m}]}]}])
    assert "not a choice" in bad([{"code": "A", "values": [{"code": "X", "lines": [{"sku": "BELL", "wth": "SIZE=L"}]}]}])
    assert "no choice" in bad([{"code": "A", "values": []}])
    assert "not a made part" in api.fails("PUT", "/parts/P100/options", OPTS)
    assert len(api.get(f"/parts/{m}/options")["options"]) == 4          # a refused grid changes nothing


def test_preview_writes_nothing(api):
    m = _bike(api)
    before = api.get("/parts/search?q=TITRACK-S&limit=50")["total"]
    r = api.post(f"/parts/{m}/configure", {"choices": {"SIZE": "S", "COL": "BLK", "WHL": "STD"}, "loc_id": api.W1})
    assert r["sku"].startswith("TITRACK-S0") and not r["exists"]
    assert sorted(l["sku"] for l in r["lines"]) == ["FRAME-S", "GRP", "PAINT-BLK", "WH-STD"]
    assert r["price"] == 3000
    assert api.get("/parts/search?q=TITRACK-S&limit=50")["total"] == before
    assert "choose the size" in api.fails("POST", f"/parts/{m}/configure", {"choices": {}})
    assert "not a choice" in api.fails("POST", f"/parts/{m}/configure", {"choices": {**RED, "SIZE": "XL"}})
    assert "no option" in api.fails("POST", f"/parts/{m}/configure", {"choices": {**RED, "FOO": "1"}})


def test_order_to_stock(api):
    """The chosen wheels replace the standard ones, on the order, the MO and in the cost."""
    m = _bike(api)
    so = _so(api)
    assert "choose the size" in api.fails("POST", f"/sales/{so['id']}/lines", {"sku": m, "qty": 1})
    d = api.post(f"/sales/{so['id']}/lines", {"sku": m, "qty": 1, "options": RED})
    ln = d["lines"][0]
    zipp = ln["sku"]
    assert zipp == "TITRACK-L001" and ln["price"] == 4950
    b = api.get(f"/parts/{zipp}")
    assert b["name"] == "Titrack gravel Large" and "Wheels Zipp" in (b.get("description") or b.get("des"))     # short name, all of it below
    assert "Wheels Zipp" in ln["conf"]
    d = api.post(f"/sales/{so['id']}/lines", {"sku": m, "qty": 1, "options": {**RED, "COL": "BLK"}})
    assert d["lines"][1]["sku"] == "TITRACK-L002"
    d = api.post(f"/sales/{so['id']}/lines", {"sku": m, "qty": 1, "options": {**RED, "SIZE": "S"}})
    assert d["lines"][2]["sku"] == "TITRACK-S001"                       # a counter per size
    # asked again: the same build, no new part
    d = api.post(f"/sales/{so['id']}/lines", {"sku": m, "qty": 2, "options": RED})
    assert d["lines"][3]["sku"] == zipp
    api.post(f"/sales/{so['id']}/action", {"action": "confirm"})
    assert "has options" in api.fails("POST", "/mo", {"sku": m, "qty": 1, "loc_id": api.W1})
    mo = api.post("/mo", {"so_line": ln["id"]})
    need = {c["sku"]: c["qty"] for c in mo["components"]}
    assert need == {"GRP": 1, "WH-ZIPP": 1, "FRAME-L": 1, "PAINT-RED": 1, "DECAL-L": 1}
    # two builds, two costs: the wheels make the difference
    a = api.get(f"/boms/explode?sku={zipp}")["unit_cost"]
    so2 = _so(api)
    std = api.post(f"/sales/{so2['id']}/lines", {"sku": m, "qty": 1, "options": {**RED, "WHL": "STD"}})["lines"][0]["sku"]
    assert round(a - api.get(f"/boms/explode?sku={std}")["unit_cost"], 2) == round(1300 * 1.2, 2)


def test_a_change_makes_a_new_build_and_leaves_the_old(api):
    m = _bike(api)
    so = _so(api)
    ch = {"SIZE": "S", "COL": "RED", "WHL": "ZIPP"}
    old = api.post(f"/sales/{so['id']}/lines", {"sku": m, "qty": 1, "options": ch})["lines"][0]
    new = [dict(o) for o in OPTS]
    new[0] = {"code": "SIZE", "name": "Size", "values": [
        {"code": "S", "name": "Small", "price": 50, "lines": [{"sku": "FRAME-S"}, {"sku": "BELL", "qty": 2}]}, OPTS[0]["values"][1]]}
    api.put(f"/parts/{m}/options", new)
    try:
        d = api.post(f"/sales/{so['id']}/lines", {"sku": m, "qty": 1, "options": ch})
        assert d["lines"][1]["sku"] != old["sku"] and d["lines"][1]["price"] == 5000
        assert d["lines"][0]["price"] == old["price"] == 4950
        assert "BELL" not in {r["sku"] for r in api.get(f"/boms/explode?sku={old['sku']}")["rows"]}
    finally:
        api.put(f"/parts/{m}/options", OPTS)


def _parts(api):
    return api.get("/parts/search?sku=TITRACK*&limit=500")["total"]


def test_a_quotation_makes_no_part_until_it_is_accepted(api):
    m = _bike(api)
    ch = {"SIZE": "S", "COL": "BLK", "WHL": "STD", "BELL": "YES"}
    n = _parts(api)
    q = api.post("/sales", {"type": "QO", "customer": "CUS", "loc_id": api.W1})
    d = api.post(f"/sales/{q['id']}/lines", {"sku": m, "qty": 1, "options": ch})
    ln = d["lines"][0]
    assert ln["sku"] == m and ln["price"] == 3009 and "Size Small / Colour Black / Wheels Standard / Bell" in ln["conf"] and ln["part_name"] == "Titrack gravel"
    assert ln["cost"] == round((800 + 100 + 200 + 600 + 5) * 1.2, 2) and ln["margin"] == round(3009 - ln["cost"], 2)
    assert "Size Small / Colour Black" in api.print_page(f"/print/sale/{q['id']}")[1]
    assert _parts(api) == n
    api.patch(f"/sales/{q['id']}/lines/1", {"price": 2900})
    api.post(f"/sales/{q['id']}/action", {"action": "send"})
    o = api.post(f"/sales/{q['id']}/action", {"action": "accept"})["order"]["lines"][0]
    assert o["sku"].startswith("TITRACK-S") and o["price"] == 2900 and _parts(api) == n + 1      # the agreed price stays
    assert "BELL" in {r["sku"] for r in api.get(f"/boms/explode?sku={o['sku']}")["rows"]}


def test_the_name_and_builds_named_before(api):
    import core
    import partopts
    m = _bike(api)
    import copy
    o = copy.deepcopy(OPTS)
    o[1]["in_name"] = True
    o[0]["values"][1]["moves"] = [{"first": 5, "last": 6, "x": 1, "y": -4.4}]
    d = api.put(f"/parts/{m}/options", o)
    assert d["options"][0]["values"][1]["moves"] == [{"first": 5, "last": 6, "x": 1, "y": -4.4}]
    try:
        so = _so(api)
        sku = api.post(f"/sales/{so['id']}/lines", {"sku": m, "qty": 1, "options": RED})["lines"][0]["sku"]
        assert api.get(f"/parts/{sku}")["name"] == "Titrack gravel Large, Red"
        c = core.get_conn()
        c.execute("UPDATE par SET name = 'Titrack gravel — Size Large / Colour Red / Wheels Zipp', des = NULL WHERE sku = ?", (sku,))
        partopts.rename_builds(c)
        assert tuple(c.execute("SELECT name, des FROM par WHERE sku = ?", (sku,)).fetchone()) == \
            ("Titrack gravel Large, Red", "Size Large / Colour Red / Wheels Zipp")
        c.execute("UPDATE par SET name = 'Titrack gravel — my own name' WHERE sku = ?", (sku,))
        partopts.rename_builds(c)
        assert c.execute("SELECT name FROM par WHERE sku = ?", (sku,)).fetchone()[0].endswith("my own name")
        c.commit()
        c.close()
        o[0]["values"][1]["moves"] = [{"first": 6, "last": 5}]
        assert "layer" in api.fails("PUT", f"/parts/{m}/options", o)
    finally:
        api.put(f"/parts/{m}/options", OPTS)


def test_numbers_as_sizes_and_no_size(api):
    _bike(api)
    for sku, opts, want in (
            ("ROAD", [{"code": "SIZE", "in_sku": True, "values": [{"code": "54", "lines": [{"sku": "FRAME-S"}]}]}], "ROAD-54-001"),
            ("CHAIR", [{"code": "WOOD", "values": [{"code": "OAK", "lines": [{"sku": "FRAME-S"}]}]}], "CHAIR-001")):
        api.post("/parts", {"sku": sku, "name": sku, "uni": "u", "ptyp": "M"})
        api.put(f"/parts/{sku}/options", opts)
        c = {opts[0]["code"]: opts[0]["values"][0]["code"]}
        assert api.post(f"/parts/{sku}/configure", {"choices": c})["sku"] == want
    two = [{"code": "A", "in_sku": True, "values": [{"code": "X"}]}, {"code": "B", "in_sku": True, "values": [{"code": "Y"}]}]
    assert "Only one option" in api.fails("PUT", "/parts/CHAIR/options", two)


def test_choices_that_do_not_go_together(api):
    m = _bike(api)
    import copy
    o = copy.deepcopy(OPTS)
    o[2]["values"][1]["not_with"] = ["size=S"]
    api.put(f"/parts/{m}/options", o)
    try:
        assert "Wheels Zipp does not go with Size Small" in api.fails("POST", f"/parts/{m}/configure", {"choices": {**RED, "SIZE": "S"}})
        so = _so(api)
        assert "does not go with" in api.fails("POST", f"/sales/{so['id']}/lines", {"sku": m, "qty": 1, "options": {**RED, "SIZE": "S"}})
        api.post(f"/parts/{m}/configure", {"choices": RED})
        o[2]["values"][1].update(default=True, not_with=["SIZE=L"])
        assert "default choices do not go together" in api.fails("PUT", f"/parts/{m}/options", o)
        o[2]["values"][1]["not_with"] = ["WHL=STD"]
        assert "another option" in api.fails("PUT", f"/parts/{m}/options", o)
    finally:
        api.put(f"/parts/{m}/options", OPTS)


def test_copy_and_delete(api):
    _bike(api)
    api.post("/parts", {"sku": "TIROAD", "name": "Tiroad", "uni": "u", "ptyp": "M"})
    d = api.post("/parts/TIROAD/options/copy", {"source": "TITRACK"})
    assert len(d["options"]) == 4
    assert "already" in api.fails("POST", "/parts/TIROAD/options/copy", {"source": "TITRACK"})
    # no bill of materials: the wheels have nothing to replace, and it says so
    assert "not in the bill of materials" in api.fails("POST", "/parts/TIROAD/configure", {"choices": RED})
    assert "option part" in api.fails("DELETE", "/parts/FRAME-S")
    assert "option part" in api.fails("DELETE", "/parts/TITRACK")
    api.delete("/parts/TIROAD")
    so = _so(api)
    b = api.post(f"/sales/{so['id']}/lines", {"sku": "TITRACK", "qty": 1, "options": RED})["lines"][0]["sku"]
    assert "options are set on TITRACK" in api.fails("PUT", f"/parts/{b}/options", OPTS)


def test_existing_database_is_upgraded(api, tmp_path):
    """A 1.0 database (no option tables, no columns on the part) gets them at startup and keeps its data."""
    import os, shutil, subprocess, sys
    import core
    db = tmp_path / "old.db"
    src, dst = sqlite3.connect(core.DB_PATH), sqlite3.connect(db)
    with dst:
        src.backup(dst)
    dst.execute("PRAGMA foreign_keys = OFF")
    for t in ("web", "opl", "opv", "opt"):
        dst.execute(f"DROP TABLE {t}")
    dst.execute("DROP INDEX IF EXISTS idx_par_mdl")
    for v in [r[0] for r in dst.execute("SELECT name FROM sqlite_master WHERE type = 'view'")]:
        dst.execute(f"DROP VIEW {v}")
    for t, c in (("par", "mdl"), ("par", "opts"), ("par", "optp"), ("par", "fweb"), ("par", "wwks"), ("par", "wpic"), ("orl", "opts")):
        dst.execute(f"ALTER TABLE {t} DROP COLUMN {c}")
    n = dst.execute("SELECT COUNT(*) FROM par").fetchone()[0]
    dst.commit(); dst.close(); src.close()
    r = subprocess.run([sys.executable, "-c", "import upgrade; upgrade.run(); upgrade.run()"], cwd=os.path.dirname(core.__file__),
                       env={**os.environ, "SM_DB": str(db)}, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    c = sqlite3.connect(db)
    assert c.execute("SELECT COUNT(*) FROM par").fetchone()[0] == n
    assert {"mdl", "opts", "optp"} <= {x[1] for x in c.execute("PRAGMA table_info(par)")}
    assert {"opt", "opv", "opl"} <= {x[0] for x in c.execute("SELECT name FROM sqlite_master")}
    assert c.execute("PRAGMA foreign_key_check").fetchall() == []
