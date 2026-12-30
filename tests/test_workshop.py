"""1.1: the workshop, the warranty, the claims on suppliers and the bike's passport."""
import datetime as dt

import pytest

M = "WSBIKE"
COST = {"WS-FRAME": 500, "WS-MOTOR": 300, "WS-WHEEL": 100, "WS-TYRE": 20, "WS-CHAIN": 10}


@pytest.fixture(scope="module")
def shop(api):
    for s, c in COST.items():
        api.post("/parts", {"sku": s, "name": s[3:].title(), "uni": "u", "lprc": c * 2, **({"trk": "S"} if s == "WS-MOTOR" else {})})
        api.post(f"/parts/{s}/suppliers", {"supplier": "SUP", "price": c, "cur": "EUR", "fdef": 1})
    api.post("/movements", {"type": "AI", "loc_id": api.W1, "note": "x", "lines": [
        {"sku": s, "qty": 10 if s == "WS-MOTOR" else 40, "val": c, **({"nums": ", ".join(f"MOT{i}" for i in range(10))} if s == "WS-MOTOR" else {})} for s, c in COST.items()]})
    api.post("/parts", {"sku": M, "name": "Workshop bike", "uni": "u", "ptyp": "M", "trk": "S", "lprc": 2000, "wmon": 24})
    api.patch("/parts/WS-FRAME", {"wmon": 120})
    api.patch("/parts/WS-TYRE", {"wmon": 0})
    b = api.post("/boms", {"sku": M})
    api.put(f"/boms/{b['id']}/lines", [{"sku": "WS-FRAME", "qty": 1}, {"sku": "WS-MOTOR", "qty": 1}, {"sku": "WS-WHEEL", "qty": 2}, {"sku": "WS-TYRE", "qty": 2}])
    api.post(f"/boms/{b['id']}/action", {"action": "release"})
    if not api.get("/mfg/resources")["lab"]:
        api.put("/mfg/labour", [{"code": "MECH", "name": "Mechanic", "rate": 30, "srate": 60}])
    return api


def bike(api, num, day=None):
    """Made on an order, delivered to CUS."""
    o = api.post("/sales", {"type": "SO", "customer": "CUS", "loc_id": api.W1})
    o = api.post(f"/sales/{o['id']}/lines", {"ltyp": "P", "sku": M, "qty": 1})
    o = api.post(f"/sales/{o['id']}/action", {"action": "confirm"})
    m = api.post("/mo", {"so_line": o["lines"][0]["id"]})
    api.post(f"/mo/{m['id']}/action", {"action": "release"})
    api.post(f"/mo/{m['id']}/issue", {})
    api.post(f"/mo/{m['id']}/report", {"qgood": 1, "nums": num})
    api.post("/deliveries", {"customer": "CUS", "loc_id": api.W1, "type": "DC", "ddoc": day, "lines": [{"orl": o["lines"][0]["id"], "qty": 1, "nums": num}]})
    return num


def onhand(api, sku):
    return sum(r["onhand"] for r in api.get(f"/parts/{sku}/availability?loc_id={api.W1}"))


def on(p, sku):
    return [x for x in p["parts"] if x["sku"] == sku]


def test_passport_knows_what_is_on_the_bike(shop):
    api = shop
    bike(api, "BK-1", "2026-01-31")
    p = api.get(f"/bikes/passport?sku={M}&num=BK-1")
    assert on(p, "WS-MOTOR")[0]["num"] == "MOT0" and on(p, "WS-WHEEL")[0]["qty"] == 2
    assert p["sold"]["code"] == "CUS" and p["warranty"]["until"] == "2028-01-31"
    assert on(p, "WS-FRAME")[0]["warranty"]["until"] == "2036-01-31"
    assert on(p, "WS-MOTOR")[0]["warranty"]["until"] == "2028-01-31"       # nothing said on the part: the bike's
    assert not on(p, "WS-TYRE")[0]["warranty"]["ok"]
    p = api.post("/bikes/passport/number", {"sku": M, "num": "BK-1", "part": "WS-FRAME", "pnum": "FR-9"})
    assert on(p, "WS-FRAME")[0]["num"] == "FR-9"
    api.fails("POST", "/bikes/passport/number", {"sku": M, "num": "BK-1", "part": "WS-CHAIN", "pnum": "X"})
    assert [b["num"] for b in api.get("/bikes?q=BK-1")] == ["BK-1"]
    assert "BK-1" in api.c.get("/print/passport", params={"sku": M, "num": "BK-1", "token": api.h["x-token"]}).text


def test_a_job_with_all_three_payers(shop):
    api = shop
    bike(api, "BK-2", (dt.date.today() - dt.timedelta(days=90)).isoformat())
    j = api.post("/workshop", {"sku": M, "snum": "BK-2", "loc_id": api.W1, "fault": "Motor stops", "dplan": dt.date.today().isoformat(), "mech": "ADMIN"})
    assert j["trd_code"] == "CUS" and j["warranty"]["ok"]
    api.fails("POST", "/workshop", {"sku": M, "snum": "BK-2", "loc_id": api.W1})     # already on the stand
    old = next(x for x in j["bike_parts"] if x["sku"] == "WS-MOTOR")["num"]
    u = f"/workshop/{j['id']}"
    j = api.post(u + "/lines", {"kind": "P", "sku": "WS-MOTOR", "qty": 1})
    assert j["lines"][0]["payer"] == "W" and j["lines"][0]["onum"] == old             # proposed by the warranty
    j = api.post(u + "/lines", {"kind": "P", "sku": "WS-TYRE", "qty": 2})
    assert j["lines"][1]["payer"] == "C"                                             # tyres have none
    api.post(u + "/lines", {"kind": "P", "sku": "WS-CHAIN", "qty": 1, "payer": "G"})
    api.post(u + "/lines", {"kind": "L", "qty": 60, "payer": "W"})
    j = api.post(u + "/lines", {"kind": "L", "qty": 20, "payer": "C", "price": 60})
    plan = api.get("/workshop/plan")
    assert any(d["booked"] == 80 for m in plan["mechanics"] for d in m["days"])
    before = {s: onhand(api, s) for s in COST}
    j = api.post(u + "/action", {"action": "in"})
    j = api.post(u + "/action", {"action": "done"})
    assert j["stat"] == "DONE" and not j["to_deliver"]
    assert {s: before[s] - onhand(api, s) for s in COST} == {"WS-FRAME": 0, "WS-MOTOR": 1, "WS-WHEEL": 0, "WS-TYRE": 2, "WS-CHAIN": 1}
    o = api.get(f"/sales/{j['so']}")
    assert [(x["ltyp"], x["sku"]) for x in o["lines"]] == [("P", "WS-TYRE"), ("F", None)]      # only what the customer pays
    assert o["lines"][1]["price"] == 20 and o["lines"][0]["qty_open"] == 0
    rate = next(x["rate"] for x in api.get("/mfg/resources")["lab"] if x["code"] == j["lines"][3]["lab_code"])
    c, = j["claims"]
    assert (c["sku"], c["snum"], c["trd_code"], c["apart"], c["alab"]) == ("WS-MOTOR", old, "SUP", 300, rate)
    assert j["totals"]["warranty"] == 300 + rate and j["totals"]["goodwill"] == 10
    p = api.get(f"/bikes/passport?sku={M}&num=BK-2")
    new = on(p, "WS-MOTOR")
    assert len(new) == 1 and new[0]["num"] not in (None, old) and new[0]["warranty"]["until"] > p["warranty"]["until"]
    assert on(p, "WS-CHAIN") and sum(x["qty"] for x in on(p, "WS-TYRE")) == 2
    for path, b in ((u + "/lines", {"kind": "L", "qty": 5}), (u + "/action", {"action": "done"}), (u + "/action", {"action": "cancel"})):
        api.fails("POST", path, b)
    page = api.print_page(f"/print/workshop/{j['id']}")[1]
    assert "Under warranty" in page and "BK-2" in page
    assert api.post(u + "/action", {"action": "out"})["dout"]
    # the claim: replacement, credit and labour, in one answer
    cu = f"/claims/{c['id']}"
    api.fails("PATCH", cu, {"action": "accepted"})
    assert "number of their credit note" in api.fails("PATCH", cu, {"action": "accepted", "rpart": 50})
    api.patch(cu, {"action": "sent", "ref": "RMA-7"})
    n = onhand(api, "WS-MOTOR")
    c = api.patch(cu, {"action": "accepted", "rqty": 1, "rlab": 25, "rpart": 50, "cnref": "SCN-1"})
    assert c["stat"] == "ACCEPTED" and onhand(api, "WS-MOTOR") == n + 1 and c["rval"] == pytest.approx(300)
    api.fails("PATCH", cu, {"action": "accepted", "rqty": 1})
    t = api.get(u)["totals"]
    assert t["recovered"] == pytest.approx(375) and t["result"] == pytest.approx(t["customer"] - t["cost"] + 375)


def test_another_brand_and_what_is_refused(shop):
    api = shop
    api.fails("POST", "/workshop", {"customer": "CUS", "loc_id": api.W1})
    api.fails("POST", "/workshop", {"sku": M, "snum": "NOPE", "loc_id": api.W1, "customer": "CUS"})
    j = api.post("/workshop", {"customer": "CUS", "loc_id": api.W1, "bike": "Giant Defy, blue", "snum": "GX1", "fault": "Chain"})
    u = f"/workshop/{j['id']}"
    api.fails("POST", u + "/action", {"action": "done"})                              # nothing done yet
    j = api.post(u + "/lines", {"kind": "P", "sku": "WS-CHAIN", "qty": 99})
    assert j["lines"][0]["payer"] == "C" and j["warranty"]["why"] == "not sold by us"
    assert "Not in stock" in api.fails("POST", u + "/action", {"action": "done"})
    assert api.get(u)["stat"] == "BOOKED" and not api.get(u)["so"]
    api.patch(u + "/lines/1", {"qty": 1})
    j = api.post(u + "/action", {"action": "done"})
    assert j["so_num"] and not j["claims"]
    k = api.post("/workshop", {"customer": "CUS", "loc_id": api.W1, "bike": "Trek", "fault": "x"})
    api.post(f"/workshop/{k['id']}/action", {"action": "cancel"})
    assert k["num"] not in [x["num"] for x in api.get("/workshop")]


def test_an_old_bike_is_out_of_warranty(shop):
    api = shop
    bike(api, "BK-3", "2020-01-15")
    j = api.post("/workshop", {"sku": M, "snum": "BK-3", "loc_id": api.W1})
    assert not j["warranty"]["ok"]
    assert api.post(f"/workshop/{j['id']}/lines", {"kind": "P", "sku": "WS-MOTOR", "qty": 1})["lines"][0]["payer"] == "C"
    assert api.post(f"/workshop/{j['id']}/lines", {"kind": "P", "sku": "WS-FRAME", "qty": 1})["lines"][1]["payer"] == "W"      # ten years


def test_the_money_of_a_claim_is_a_credit_note(shop):
    import finance
    import main
    api = shop
    c = next(x for x in api.get("/claims?stat=ACCEPTED") if x["cn_num"])
    i = next(x for x in api.get("/invoices?type=CN") if x["num"] == c["cn_num"])
    assert i["ref"] == "SCN-1" and i["amt"] == 75 and i["trd_code"] == "SUP"
    assert [(l["sku"], l["amt"]) for l in api.get(f"/invoices/{i['id']}")["lines"]] == [("WS-MOTOR", 50), (None, 25)]
    conn = main.get_conn()
    try:
        x = finance.Ctx(conn)
        for perp in (True, False):
            x.set["perpetual"] = perp
            p, = finance.build_inv(x, i["id"])
            by = {}
            for l in p["lines"]:
                assert not l.get("missing"), l
                by[l["flow"]] = by.get(l["flow"], 0) + l["amt"]
            assert abs(sum(by.values())) < 0.01 and by["ADJ" if perp else "PUR"] == -75       # against what was given away
            assert by["CREDITOR"] == pytest.approx(75 + i["vat"]) and i["vat"] > 0
    finally:
        conn.close()
    api.delete(f"/invoices/{i['id']}")                       # recorded by mistake: the replacement stays, the money goes
    c = next(x for x in api.get("/claims?stat=ALL") if x["id"] == c["id"])
    assert (c["stat"], c["rqty"], c["rpart"], c["cn_num"]) == ("ACCEPTED", 1, None, None)


def test_claim_before_the_repair(shop):
    api = shop
    bike(api, "BK-4", (dt.date.today() - dt.timedelta(days=9)).isoformat())
    j = api.post("/workshop", {"sku": M, "snum": "BK-4", "loc_id": api.W1, "fault": "Dead motor"})
    u = f"/workshop/{j['id']}"
    api.post(u + "/lines", {"kind": "P", "sku": "WS-MOTOR", "qty": 1})
    api.post(u + "/lines", {"kind": "P", "sku": "WS-WHEEL", "qty": 1})
    api.post(u + "/lines", {"kind": "P", "sku": "WS-TYRE", "qty": 1})
    api.fails("POST", u + "/lines/3/claim")                                              # the customer pays that one
    j = api.post(u + "/lines/1/claim")
    assert j["stat"] == "WAIT" and j["lines"][0]["claim"]["stat"] == "OPEN"
    api.fails("POST", u + "/lines/1/claim")
    api.fails("PATCH", u + "/lines/1", {"payer": "C"})
    api.fails("DELETE", u + "/lines/1")
    api.fails("POST", u + "/action", {"action": "cancel"})
    api.post(u + "/lines", {"kind": "L", "qty": 30, "payer": "W"})
    c = j["claims"][0]
    c = api.patch(f"/claims/{c['id']}", {"action": "accepted", "rqty": 1, "rnums": "NEWMOT"})
    assert not c["cn_num"] and api.get(u)["lines"][0]["nnum"] == "NEWMOT"
    j = api.post(u + "/lines/2/claim")
    w = j["lines"][1]["claim"]
    api.patch(f"/claims/{w['id']}", {"action": "refused"})
    api.patch(u + "/lines/2", {"payer": "C"})                                            # refused: somebody else pays
    api.post(u + "/action", {"action": "in"})
    j = api.post(u + "/action", {"action": "done"})
    assert j["stat"] == "DONE" and len(j["claims"]) == 2                                 # no second one
    p = api.get(f"/bikes/passport?sku={M}&num=BK-4")
    assert on(p, "WS-MOTOR")[0]["num"] == "NEWMOT"
