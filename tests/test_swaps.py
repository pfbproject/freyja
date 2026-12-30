"""1.1: finished bikes in stock, and swapping a few parts to make the one a customer wants."""
import pytest

M = "SWBIKE"


def opts():
    one = lambda code, name, *parts, **kw: {"code": code, "name": name, "lines": [{"sku": s, "qty": q} for s, q in parts], **kw}
    return [
        {"code": "SIZE", "name": "Size", "in_sku": True, "values": [one("M", "Medium", ("SW-FR-M", 1), default=True), one("L", "Large", ("SW-FR-L", 1))]},
        {"code": "WHL", "name": "Wheels", "swap": True, "minutes": 30, "values": [one("ALY", "Alloy", ("SW-ALY", 1), default=True), one("DT", "DT Swiss", ("SW-DT", 1), price=700)]},
        {"code": "TYR", "name": "Tyres", "swap": True, "minutes": 20, "values": [one("BLK", "Black", ("SW-T1", 2), default=True), one("TAN", "Tan", ("SW-T2", 2))]},
        {"code": "MUD", "name": "Mudguards", "required": False, "swap": True, "minutes": 40, "values": [one("YES", "Full", ("SW-GUARD", 1))]}]


COST = {"SW-BOX": 8, "SW-FR-M": 800, "SW-FR-L": 820, "SW-ALY": 200, "SW-DT": 600, "SW-T1": 30, "SW-T2": 40, "SW-GUARD": 50}


@pytest.fixture(scope="module")
def shop(api):
    for s, c in COST.items():
        api.post("/parts", {"sku": s, "name": s.title(), "uni": "u"})
        api.post(f"/parts/{s}/suppliers", {"supplier": "SUP", "price": c, "cur": "EUR", "fdef": 1})
    api.post("/movements", {"type": "AI", "loc_id": api.W1, "note": "x", "lines": [{"sku": s, "qty": 20, "val": COST[s]} for s in ("SW-ALY", "SW-DT", "SW-T1", "SW-T2")]})
    api.post("/parts", {"sku": M, "name": "Swap bike", "uni": "u", "ptyp": "M", "trk": "S", "lprc": 2000})
    b = api.post("/boms", {"sku": M})
    api.put(f"/boms/{b['id']}/lines", [{"sku": "SW-BOX", "qty": 1}])
    api.post(f"/boms/{b['id']}/action", {"action": "release"})
    api.put(f"/parts/{M}/options", opts())
    if not api.get("/mfg/resources")["lab"]:
        api.put("/mfg/labour", [{"code": "SWMECH", "name": "Mechanic", "rate": 40}])
    return api


def C(**kw):
    return {"SIZE": "M", "WHL": "ALY", "TYR": "BLK", **kw}


def order(api, ch, confirm=True, qty=1, **kw):
    o = api.post("/sales", {"type": "SO", "customer": "CUS", "loc_id": api.W1})
    o = api.post(f"/sales/{o['id']}/lines", {"ltyp": "P", "sku": M, "qty": qty, "options": ch, "price": 2500, **kw} if isinstance(ch, dict)
                 else {"ltyp": "P", "sku": ch, "qty": qty, "price": 2500})
    return api.post(f"/sales/{o['id']}/action", {"action": "confirm"}) if confirm else o


def stock(api, *serials, **ch):
    """Finished bikes nobody ordered."""
    o = order(api, C(**ch), confirm=False)
    sku = o["lines"][0]["sku"]
    api.post(f"/sales/{o['id']}/action", {"action": "cancel"})
    api.post("/movements", {"type": "AI", "loc_id": api.W1, "note": "stock", "lines": [{"sku": sku, "qty": len(serials), "val": 1000, "nums": ", ".join(serials)}]})
    return sku


def onhand(api, sku):
    return sum(r["onhand"] for r in api.get(f"/parts/{sku}/availability?loc_id={api.W1}"))


def have(api, sku, loc=None):
    return {r["sku"]: r for r in api.get(f"/models/{M}/stock" + (f"?loc_id={loc}" if loc else ""))}.get(sku)


def ready(api, ch, **kw):
    return api.post(f"/parts/{M}/configure", {"choices": ch, "loc_id": api.W1, "quote": True, **kw})["ready"]


def wipe(api):
    for r in api.get(f"/models/{M}/stock"):
        api.post("/movements", {"type": "AO", "loc_id": r["loc"], "note": "clear", "lines": [{"sku": r["sku"], "qty": r["free"]}]})


def test_in_stock_unless_on_any_sales_order(shop):
    api = shop
    sku = stock(api, "A1")
    assert have(api, sku)["free"] == 1 and have(api, sku)["nums"] == ["A1"]
    o = order(api, sku, confirm=False)                 # a draft order is enough
    assert have(api, sku) is None and not ready(api, C())["same"]
    api.post(f"/sales/{o['id']}/action", {"action": "cancel"})
    assert ready(api, C())["same"][0]["sku"] == sku
    q = api.post("/sales", {"type": "QO", "customer": "CUS", "loc_id": api.W1})      # sold as it is, on a quotation
    q = api.post(f"/sales/{q['id']}/lines", {"ltyp": "P", "sku": sku, "qty": 1})
    assert q["lines"][0]["sku"] == sku and q["lines"][0]["conf"] and q["lines"][0]["price"]
    assert have(api, sku)                              # a quotation promises nothing
    wipe(api)


def test_what_can_be_proposed(shop):
    api = shop
    a, tan, large = stock(api, "B1"), stock(api, "B2", TYR="TAN"), stock(api, "B3", SIZE="L", WHL="DT")
    s = ready(api, C(WHL="DT"))["swaps"]
    assert [x["sku"] for x in s] == [a, tan]           # one change before two; never another size
    assert s[0]["mins"] == 30 and s[1]["mins"] == 50 and s[0]["on"] == {"SW-DT": 1} and s[0]["off"] == {"SW-ALY": 1}
    assert s[1]["on"] == {"SW-DT": 1, "SW-T1": 2}
    m = ready(api, C(MUD="YES"))["swaps"]
    assert m[0]["sku"] == a and m[0]["missing"] == ["SW-GUARD"] and not m[0]["off"]
    grid = opts()
    grid[1]["swap"] = False                            # the tick decides
    api.put(f"/parts/{M}/options", grid)
    assert not ready(api, C(WHL="DT"))["swaps"]
    api.put(f"/parts/{M}/options", opts())
    assert large not in [x["sku"] for x in ready(api, C())["swaps"]]
    wipe(api)


def test_the_whole_job(shop):
    api = shop
    src = stock(api, "FRAME-77")
    o = order(api, C(WHL="DT"))
    ln = o["lines"][0]
    assert [x["sku"] for x in ln["swaps"]] == [src]
    aly, dt = onhand(api, "SW-ALY"), onhand(api, "SW-DT")
    m = api.post("/swaps", {"so_line": ln["id"], "sku": src})
    assert m["stat"] == "CONFIRMED" and m["msku"] == ln["sku"] and m["swap"]["num"] == "FRAME-77" and m["swap"]["mins"] == 30
    assert have(api, src) is None                      # taken: not offered twice
    assert not api.get(f"/sales/{o['id']}")["lines"][0]["swaps"]
    api.fails("POST", "/swaps", {"so_line": ln["id"], "sku": src})
    for path, body in ((f"/mo/{m['id']}/report", {"qgood": 1}), (f"/mo/{m['id']}/action", {"action": "close"}), (f"/mo/{m['id']}/action", {"action": "plan"}),
                       (f"/mo/{m['id']}/sub-orders", {})):
        api.fails("POST", path, body)
    code, page = api.print_page(f"/print/swap/{m['id']}")
    assert code == 200 and "FRAME-77" in page and "SW-ALY" in page and "SW-DT" in page and "30 minutes" in page
    price = api.get(f"/sales/{o['id']}")["lines"][0]["price"]
    m = api.post(f"/mo/{m['id']}/swap-done", {})
    rate = next(x["rate"] for x in api.get("/mfg/resources")["lab"] if x["code"] == m["reports"][0]["labour"][0]["lab_code"])
    assert m["stat"] == "CLOSED" and m["received"] == 1 and m["cost"]["variance"] == 0
    want = 1000 + 600 + rate / 2 - 200                 # bike + new wheels + labour - old wheels
    assert m["cost"]["plan"]["total"] == pytest.approx(want) and m["cost"]["received_value"] == pytest.approx(want)
    assert m["cost"]["actual"]["total"] == pytest.approx(want)
    assert onhand(api, "SW-ALY") == aly + 1 and onhand(api, "SW-DT") == dt - 1 and onhand(api, src) == 0
    lots = api.get(f"/parts/{ln['sku']}/lots")["rows"]
    assert [(r["num"], r["qty"]) for r in lots] == [("FRAME-77", 1)]
    back = api.get(f"/trace?sku={ln['sku']}&num=FRAME-77")["backward"]
    assert (back[0]["sku"], back[0]["num"]) == (src, "FRAME-77")
    s = api.get(f"/sales/{o['id']}")["lines"][0]
    assert s["stocked"] and not s["swaps"] and s["price"] == price and s["cost"] == pytest.approx(want)
    d = api.post("/deliveries", {"customer": "CUS", "loc_id": api.W1, "type": "DC", "lines": [{"orl": ln["id"], "qty": 1}]})
    assert d


def test_cancel_puts_everything_back(shop):
    api = shop
    src = stock(api, "C1", "C2")
    o = order(api, C(WHL="DT", TYR="TAN"))
    m = api.post("/swaps", {"so_line": o["lines"][0]["id"], "sku": src, "num": "C2"})
    dt = onhand(api, "SW-DT")
    m = api.post(f"/mo/{m['id']}/issue", {})
    assert onhand(api, "SW-DT") == dt - 1 and onhand(api, src) == 1
    api.post(f"/mo/{m['id']}/action", {"action": "cancel"})
    assert onhand(api, "SW-DT") == dt and have(api, src)["nums"] == ["C1", "C2"]
    api.fails("POST", "/swaps", {"so_line": o["lines"][0]["id"], "sku": src, "num": "NOPE"})
    assert api.get(f"/sales/{o['id']}")["lines"][0]["swaps"]
    api.post(f"/sales/{o['id']}/action", {"action": "cancel"})
    wipe(api)


def test_a_bike_with_no_cost_never_goes_below_zero(shop):
    api = shop
    o = order(api, C(WHL="DT"), confirm=False)
    dear = o["lines"][0]["sku"]
    api.post(f"/sales/{o['id']}/action", {"action": "cancel"})
    api.post("/movements", {"type": "AI", "loc_id": api.W1, "note": "x", "lines": [{"sku": dear, "qty": 1, "val": 0, "nums": "Z1"}]})
    o = order(api, C())
    m = api.post("/swaps", {"so_line": o["lines"][0]["id"], "sku": dear})
    m = api.post(f"/mo/{m['id']}/swap-done", {"minutes": 15})
    assert m["cost"]["received_value"] == pytest.approx(0) and m["cost"]["actual"]["total"] == pytest.approx(0)
    assert m["reports"][0]["labour"][0]["hours"] == 0.25


def test_several_at_once_and_for_our_own_stock(shop):
    api = shop
    src = stock(api, "S1", "S2", "S3", TYR="TAN")
    m = api.post("/swaps", {"model": M, "choices": C(TYR="TAN", WHL="DT"), "loc_id": api.W1, "sku": src, "qty": 2})
    assert len(m["all"]) == 2 and not m["so_num"] and m["swap"]["num"] == "S1" and have(api, src)["nums"] == ["S3"]
    api.fails("POST", "/swaps", {"model": M, "choices": C(TYR="TAN", WHL="DT"), "loc_id": api.W1, "sku": src, "qty": 2})      # one left: none is made
    assert have(api, src)["free"] == 1
    api.fails("POST", "/swaps", {"sku": src})
    done = api.post(f"/mo/{m['id']}/swap-done", {})
    assert have(api, done["msku"])["nums"] == ["S1"]
    o = order(api, C(TYR="TAN", MUD="YES"))
    api.fails("POST", "/swaps", {"so_line": o["lines"][0]["id"], "sku": src, "qty": 2})                                      # the line needs one


def test_a_spare_goes_with_a_bike(shop):
    api = shop
    api.post("/codes", {"dom": "par.spc", "code": "SWAXLE", "name": "Swap axle"})
    api.put("/parts/SW-FR-M/specs", [{"act": "IN", "spec": "SWAXLE", "val": "12X142"}])
    for s, a in (("SW-SPARE", "12X142"), ("SW-WRONG", "12X148")):
        api.post("/parts", {"sku": s, "name": s, "uni": "u", "lprc": 100})
        api.put(f"/parts/{s}/specs", [{"act": "IS", "spec": "SWAXLE", "val": a}])
    q = api.post("/sales", {"type": "QO", "customer": "CUS", "loc_id": api.W1})
    u = f"/sales/{q['id']}"
    api.post(u + "/lines", {"ltyp": "P", "sku": M, "qty": 1, "options": C()})
    q = api.post(u + "/lines", {"ltyp": "P", "sku": "SW-SPARE", "qty": 1, "goes": 1})
    assert q["lines"][1]["goes"] == 1 and not q["lines"][1]["goes_bad"]
    q = api.post(u + "/lines", {"ltyp": "P", "sku": "SW-WRONG", "qty": 1, "goes": 1})
    assert "12X148" in q["lines"][2]["goes_bad"]
    assert not api.patch(u + "/lines/3", {"goes": 0})["lines"][2].get("goes_bad")
    api.fails("PATCH", u + "/lines/3", {"goes": 2})                                    # not a bike
    r = api.post(u + "/action", {"action": "accept"})
    assert r["order"]["lines"][1]["goes"] == 1 and not r["order"]["lines"][1]["goes_bad"]
    api.put("/parts/SW-FR-M/specs", [])


def test_reports_on_bikes_only(shop):
    api = shop
    d = {"src": "STOCK", "cols": ["sku", "qty"]}
    every, bikes = (api.post("/reports/run", {"definition": d, "builds": b})["rows"] for b in (False, True))
    assert any(r[0] == "SW-ALY" for r in every) and bikes and all(r[0].startswith(M) for r in bikes)


def test_the_website_shows_what_is_ready(shop):
    import main
    import website
    api = shop
    api.put(f"/parts/{M}/website", {"on": True})
    conn = main.get_conn()
    ready = lambda: next(m for m in website.catalogue(conn)[0]["models"] if m["code"] == M).get("ready")
    try:
        assert ready() is None                          # nothing about stock without the tick
        conn.execute("INSERT OR REPLACE INTO cfg (key, val) VALUES ('web.stock', '1')")
        conn.commit()
        a = ready()
        assert a and all(set(x) >= {"SIZE", "WHL", "TYR"} for x in a)
        base, full = website._still(website.catalogue(conn)[0]), website._hash(website.catalogue(conn)[0])
        stock(api, "W1", SIZE="L", TYR="TAN", WHL="DT")
        assert {"SIZE": "L", "TYR": "TAN", "WHL": "DT"} in ready()
        assert website._still(website.catalogue(conn)[0]) == base and website._hash(website.catalogue(conn)[0]) != full
    finally:
        conn.execute("DELETE FROM cfg WHERE key = 'web.stock'")
        conn.commit()
        conn.close()
        api.put(f"/parts/{M}/website", {"on": False})
