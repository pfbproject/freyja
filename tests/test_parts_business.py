"""5.2 — what a parts business needs on top: alternatives, lost sales, stock vs
emergency purchase orders, manufacturer price files. Same small world as
test_flows.py (conftest.py)."""
import base64

from test_flows import deliver, so_with


def _part(api, sku, name=None, price=10, stock=0, val=5):
    api.post("/parts", {"sku": sku, "name": name or f"Part {sku}", "uni": "u"})
    api.post(f"/parts/{sku}/suppliers", {"supplier": "SUP", "price": price, "cur": "EUR", "fdef": 1})
    if stock:
        api.post("/movements", {"type": "AI", "loc_id": api.W1, "note": "setup",
                                "lines": [{"sku": sku, "qty": stock, "val": val}]})


def _customer(api, code):
    if api.c.get(f"/api/third-parties/{code}", headers=api.h).status_code == 404:
        api.post("/third-parties", {"code": code, "name": f"Customer {code}", "role": "C"})
    return code


def _xl(header, rows):
    import xlsx
    return base64.b64encode(xlsx.build("t", [{"label": h, "type": "txt"} for h in header], rows)).decode()


# ─────────────────────────── alternatives ───────────────────────────

def test_alternatives_both_ways_one_way_and_stock_kept_apart(api):
    _part(api, "AL1", "OEM filter")
    _part(api, "AL2", "Aftermarket filter", stock=7)
    _part(api, "AL3", "Universal filter", stock=2)
    r = api.post("/parts/AL1/alternatives", {"sku": "al2", "note": "same thread"})
    assert [(a["sku"], a["way"], a["available"]) for a in r["alternatives"]] == [("AL2", "both", 7)]
    # both ways: AL1 shows on AL2 too
    assert [a["sku"] for a in api.get("/parts/AL2/alternatives")["alternatives"]] == ["AL1"]
    # one way: AL3 can go for AL1, not the reverse
    api.post("/parts/AL1/alternatives", {"sku": "AL3", "both": False})
    assert [a["sku"] for a in api.get("/parts/AL1/alternatives")["alternatives"]] == ["AL2", "AL3"]
    assert api.get("/parts/AL3/alternatives")["alternatives"] == []
    # typing it the other way round makes it both ways, never a second row
    api.post("/parts/AL3/alternatives", {"sku": "AL1", "both": False})
    a3 = api.get("/parts/AL3/alternatives")["alternatives"]
    assert [(a["sku"], a["way"]) for a in a3] == [("AL1", "both")]
    assert "itself" in api.fails("POST", "/parts/AL1/alternatives", {"sku": "AL1"})
    assert "not found" in api.fails("POST", "/parts/AL1/alternatives", {"sku": "NOPE"})
    # each keeps its own stock: the alternative's stock never counts on the part
    assert api.get(f"/parts/AL1/availability?loc_id={api.W1}")[0]["onhand"] == 0
    # removed both ways, in the change log
    api.delete("/parts/AL1/alternatives/AL2")
    assert [a["sku"] for a in api.get("/parts/AL2/alternatives")["alternatives"]] == []
    assert [x for x in api.get("/log?tbl=alt")["lines"] if x["act"] == "D"]


def test_alternatives_import_and_part_delete(api):
    _part(api, "AI1")
    _part(api, "AI2")
    _part(api, "AI3")
    h = ["Part", "Alternative", "Both ways", "Note"]
    rows = [["AI1", "AI2", None, "fits"], ["AI2", "AI3", "N", None], ["AI1", "AI1", None, None], ["AI1", "ZZ9", None, None]]
    c = api.post("/import/ALT/check", {"filename": "t.xlsx", "content": _xl(h, rows)})
    assert c["counts"]["new"] == 2 and c["counts"]["error"] == 2
    api.post("/import/ALT/run", {"filename": "t.xlsx", "content": _xl(h, rows)})
    assert [(a["sku"], a["way"]) for a in api.get("/parts/AI2/alternatives")["alternatives"]] == [("AI1", "both"), ("AI3", "for")]
    assert api.post("/import/ALT/check", {"filename": "t.xlsx", "content": _xl(h, rows[:2])})["counts"]["same"] == 2
    # a part with no history goes, its alternatives with it
    api.delete("/parts/AI3")
    assert [a["sku"] for a in api.get("/parts/AI2/alternatives")["alternatives"]] == ["AI1"]


# ─────────────────────────── lost sales ───────────────────────────

def test_lost_sales_typed_quote_and_short_line(api):
    _part(api, "LS1", price=10)
    # typed at the counter: our part, priced from the rules (10 x 1.5)
    r = api.post("/lost-sales", {"sku": "ls1", "qty": 2, "loc_id": api.W1, "customer": "CUS", "rsn": "NS"})
    assert r["sku"] == "LS1" and r["price"] == 15 and r["src"] == "M" and r["fdem"] == 1 and r["value"] == 30
    # a number we do not carry is kept as asked
    r = api.post("/lost-sales", {"sku": "XYZ-123", "qty": 1, "loc_id": api.W1, "rsn": "NC"})
    assert r["sku"] is None and r["ask"] == "XYZ-123"
    assert "reason" in api.fails("POST", "/lost-sales", {"sku": "LS1", "qty": 1, "loc_id": api.W1, "rsn": "??"})
    assert "warehouse" in api.fails("POST", "/lost-sales", {"sku": "LS1", "qty": 1, "loc_id": 999999, "rsn": "NS"})
    # a quotation lost: one per part line, price as quoted
    q = api.post("/sales", {"type": "QO", "customer": "CUS", "loc_id": api.W1})
    q = api.post(f"/sales/{q['id']}/lines", {"sku": "LS1", "qty": 4, "price": 12})
    q = api.post(f"/sales/{q['id']}/lines", {"ltyp": "T", "txt": "a text line"})
    q = api.post(f"/sales/{q['id']}/action", {"action": "reject", "lost_rsn": "PR", "lost_note": "cheaper online"})
    assert q["stat"] == "REJECTED"
    ql = api.get("/lost-sales?sku=LS1&src=Q")["lines"]
    assert len(ql) == 1 and ql[0]["qty"] == 4 and ql[0]["price"] == 12 and ql[0]["doc_num"] == q["num"] \
        and ql[0]["fdem"] == 0
    # expired: same, once
    q2 = api.post("/sales", {"type": "QO", "customer": "CUS", "loc_id": api.W1})
    api.post(f"/sales/{q2['id']}/lines", {"sku": "LS1", "qty": 1})
    assert api.post(f"/sales/{q2['id']}/action", {"action": "expire", "lost_rsn": "QX"})["stat"] == "EXPIRED"
    # an order line closed short: what was still owed
    so = so_with(api, "CUS", [{"sku": "LS1", "qty": 5}])
    api.post("/movements", {"type": "AI", "loc_id": api.W1, "note": "x", "lines": [{"sku": "LS1", "qty": 2, "val": 5}]})
    deliver(api, "CUS", so["lines"][0]["id"], 2)
    api.patch(f"/sales/{so['id']}/lines/1", {"fshrt": 1, "lost_rsn": "LT"})
    sl = api.get("/lost-sales?sku=LS1&src=S")["lines"]
    assert len(sl) == 1 and sl[0]["qty"] == 3
    # closing short with no reason records nothing
    so2 = so_with(api, "CUS", [{"sku": "LS1", "qty": 1}])
    api.patch(f"/sales/{so2['id']}/lines/1", {"fshrt": 1})
    assert len(api.get("/lost-sales?sku=LS1&src=S")["lines"]) == 1
    # the part's own view
    p = api.get("/parts/LS1/lost-sales")
    assert len(p["lines"]) == 4 and p["per_loc"][0]["times"] == 4 and p["per_loc"][0]["qdem"] == 5   # NS 2 + LT 3
    # deleted (typed by mistake)
    lid = api.get("/lost-sales?sku=LS1&src=M")["lines"][0]["id"]
    api.delete(f"/lost-sales/{lid}")
    assert not api.get("/lost-sales?sku=LS1&src=M")["lines"]


def test_lost_sales_summary_suggests_stocking(api):
    api.post("/parts", {"sku": "LS2", "name": "Never stocked", "uni": "u"})
    for _ in range(3):
        api.post("/lost-sales", {"sku": "LS2", "qty": 1, "loc_id": api.W1, "rsn": "NC"})
    for _ in range(3):
        api.post("/lost-sales", {"ask": "abc 99", "qty": 2, "loc_id": api.W1, "rsn": "NC"})
    s = api.get(f"/lost-sales/summary?loc_id={api.W1}&min_times=3")
    ls2 = [l for l in s["lines"] if l["what"] == "LS2"][0]
    assert ls2["times"] == 3 and ls2["suggest"] and not ls2["stocked"]
    abc = [l for l in s["lines"] if l["what"] == "ABC 99"][0]
    assert abc["times"] == 3 and abc["qty"] == 6 and not abc["known"] and abc["suggest"]
    # with a rule it is stocked: no suggestion
    api.put(f"/parts/LS2/rules/{api.W1}", {"res": 31, "par1": 1, "par2": 2})
    ls2 = [l for l in api.get(f"/lost-sales/summary?loc_id={api.W1}")["lines"] if l["what"] == "LS2"][0]
    assert ls2["stocked"] and not ls2["suggest"]


def test_lost_sales_feed_ddmrp_usage_when_the_company_ticks_it(api):
    s = api.get("/ddmrp/setup")
    profs = [p for p in s["profiles"] if p["id"] != 3] + [{"id": 3, "name": "Std", "ltf": 50, "vf": 50, "occ": 0, "sl": 95}]
    api.put("/ddmrp/setup", {"adu_days": 90, "spike_pct": 50, "horizon": 0, "adu_method": "PAST",
                             "adu_fwd_days": 30, "adu_blend": 50, "profiles": profs, "daf": []})
    _part(api, "LD1", stock=500)
    so = so_with(api, "CUS", [{"sku": "LD1", "qty": 90, "price": 15}])
    deliver(api, "CUS", so["lines"][0]["id"], 90)
    api.put(f"/parts/LD1/rules/{api.W1}", {"res": 60, "par1": 3, "par2": 0})
    adu = lambda: [b for b in api.get("/ddmrp/buffers?sku=LD1")["buffers"]][0]["adu"]
    assert adu() == 1
    api.post("/lost-sales", {"sku": "LD1", "qty": 45, "loc_id": api.W1, "rsn": "NS"})
    api.post("/lost-sales", {"sku": "LD1", "qty": 900, "loc_id": api.W1, "rsn": "PR"})    # price: not demand
    assert adu() == 1                                                                   # not ticked yet
    api.patch("/third-parties/OWN", {"flsd": 1})
    try:
        assert adu() == 1.5                                                             # (90 + 45) / 90
    finally:
        api.patch("/third-parties/OWN", {"flsd": 0})


# ─────────────────────────── stock vs emergency orders ───────────────────────────

def test_emergency_order_from_a_short_line_pegged_on_arrival(api):
    api.patch("/third-parties/SUP", {"elead": 1, "esur": 10, "minv": 1000})
    try:
        _part(api, "EM1", price=20, stock=1, val=20)
        so = so_with(api, "CUS", [{"sku": "EM1", "qty": 3}])
        line = so["lines"][0]
        pv = api.get(f"/sales/{so['id']}/lines/1/emergency")
        assert pv["short"] == 2 and pv["supplier"] == "SUP"
        po = api.post(f"/sales/{so['id']}/lines/1/emergency", {})
        pl = [l for l in po["lines"] if l["sku"] == "EM1"][0]
        assert po["otyp"] == "E" and po["otyp_name"] == "Emergency order" and po["stat"] == "DRAFT"
        assert pl["qty"] == 2 and pl["price"] == 22 and pl["peg_num"] == so["num"] and pl["peg_customer"] == "CUS"
        from datetime import date, timedelta
        assert pl["dexp"] == (date.today() + timedelta(days=1)).isoformat()
        # nothing more is short now: it is on order
        assert "already on emergency order" in api.fails("POST", f"/sales/{so['id']}/lines/1/emergency", {})
        # a second short order to the same supplier lands on the same draft
        _part(api, "EM2", price=5)
        so2 = so_with(api, "CUS", [{"sku": "EM2", "qty": 1}])
        po2 = api.post(f"/sales/{so2['id']}/lines/1/emergency", {})
        assert po2["id"] == po["id"] and len([l for l in po2["lines"] if l["ltyp"] == "P"]) == 2
        # below the supplier minimum (1000): an emergency order goes anyway
        assert po2["fmin"] == 0
        api.post(f"/purchase-orders/{po['id']}/action", {"action": "send"})
        assert [p for p in api.get("/purchase-orders?otyp=E") if p["id"] == po["id"]]
        # the sales line shows it
        st = [l for l in api.get(f"/sales/{so['id']}")["lines"] if l["sku"] == "EM1"][0]["emg"]
        assert st["pos"] == [po["num"]] and st["ordered"] == 2 and st["arrived"] == 0
        # another customer orders the same part
        so3 = so_with(api, _customer(api, "CU2"), [{"sku": "EM1", "qty": 2}])
        # the receipt says who it is for
        ol = api.get(f"/receipts/open-lines?supplier=SUP&loc_id={api.W1}")["lines"]
        rl = [l for l in ol if l["sku"] == "EM1" and l["po"] == po["id"]][0]
        assert rl["peg_num"] == so["num"] and rl["otyp"] == "E"
        api.post("/receipts", {"supplier": "SUP", "loc_id": api.W1, "lines": [{"orl": rl["orl"], "qty": 2}]})
        st = [l for l in api.get(f"/sales/{so['id']}")["lines"] if l["sku"] == "EM1"][0]["emg"]
        assert st["arrived"] == 2 and st["held"] == 2
        # on hand 3, 2 held for CUS: EUC can take 1, not 2
        msg = api.fails("POST", "/deliveries", {"customer": "CU2", "loc_id": api.W1,
                                                "lines": [{"orl": so3["lines"][0]["id"], "qty": 2}]})
        assert msg.startswith("PEGGED:") and so["num"] in msg
        deliver(api, "CU2", so3["lines"][0]["id"], 1)
        # ... or more when forced
        deliver(api, "CU2", so3["lines"][0]["id"], 1, peg_ok=True)
        # the customer who waited gets theirs (2 of them came for it)
        deliver(api, "CUS", line["id"], 1)
        st = [l for l in api.get(f"/sales/{so['id']}")["lines"] if l["sku"] == "EM1"][0]["emg"]
        assert st["held"] == 1
    finally:
        api.patch("/third-parties/SUP", {"clear": ["elead", "esur", "minv"]})


def test_emergency_goods_first_in_picking_and_not_given_away(api):
    _part(api, "EP1", price=4)
    api.put("/picking/locations", {"ids": [api.W1]})
    try:
        so_first = so_with(api, _customer(api, "CU2"), [{"sku": "EP1", "qty": 2}])           # older, no emergency
        so_urg = so_with(api, "CUS", [{"sku": "EP1", "qty": 2}])
        po = api.post(f"/sales/{so_urg['id']}/lines/1/emergency", {"qty": 2})
        api.post(f"/purchase-orders/{po['id']}/action", {"action": "send"})
        rl = [l for l in api.get(f"/receipts/open-lines?supplier=SUP&loc_id={api.W1}")["lines"] if l["po"] == po["id"]][0]
        api.post("/receipts", {"supplier": "SUP", "loc_id": api.W1, "lines": [{"orl": rl["orl"], "qty": 2}]})
        todo = [o for o in api.get(f"/picking/to-pick?loc_id={api.W1}") if o["id"] in (so_first["id"], so_urg["id"])]
        assert todo[0]["id"] == so_urg["id"] and todo[0]["emergency"] == 1
        assert [o for o in todo if o["id"] == so_first["id"]][0]["lines"][0]["available"] == 0
        assert "Nothing" in api.fails("POST", "/picking", {"so_id": so_first["id"], "loc_id": api.W1})
        pk = api.post("/picking", {"so_id": so_urg["id"], "loc_id": api.W1})
        assert sum(l["qty"] for l in pk["lines"]) == 2
        api.post(f"/picking/{pk['id']}/done", {})
    finally:
        api.put("/picking/locations", {"ids": []})


def test_stock_and_emergency_po_types(api):
    po = api.post("/purchase-orders", {"supplier": "SUP", "own": "OWN"})
    assert po["otyp"] == "S"
    assert api.post(f"/purchase-orders/{po['id']}/type", {"otyp": "E"})["otyp"] == "E"
    assert "S stock" in api.fails("POST", f"/purchase-orders/{po['id']}/type", {"otyp": "X"})
    assert api.post("/purchase-orders", {"supplier": "SUP", "own": "OWN", "otyp": "E"})["otyp"] == "E"
    # the reorder only makes stock orders
    _part(api, "ER1")
    api.put(f"/parts/ER1/rules/{api.W1}", {"res": 31, "par1": 5, "par2": 10})
    r = api.post("/purchase-orders/from-reorder", {"lines": [{"sku": "ER1", "loc_id": api.W1, "qty": 10, "supplier": "SUP"}]})
    assert api.get(f"/purchase-orders/{r['created'][0]}")["otyp"] == "S"


# ─────────────────────────── manufacturer price files ───────────────────────────

def _pf(api, step, header, rows, **kw):
    body = {"supplier": "SUP", "filename": "list.xlsx", "content": _xl(header, rows)}
    body.update(kw)
    return api.post(f"/price-files/{step}", body)


def test_price_file_mapping_tolerance_create_and_supersede(api):
    _part(api, "PF1", price=10)
    _part(api, "PF2", price=10)
    _part(api, "PF3", price=10)
    api.patch("/parts/PF3/suppliers/SUP", {"ref": "M-777"})
    api.post("/parts", {"sku": "PF4", "name": "Bought elsewhere", "uni": "u"})
    head = ["Article", "Designation", "Net price", "RRP", "Superseded by"]
    rows = [["PF1", "x", 10.5, 19, None],          # +5 %
            ["PF2", "x", 15, 25, None],            # +50 %: held
            ["M777", "x", 9, None, None],          # their reference, read without the dash: -10 %
            ["PF4", "x", 3, None, None],           # first price from this supplier
            ["NEW-9", "Brand new part", 7, None, None],
            ["PF1", "twice", 1, None, None],
            ["XQOLD-77", None, 2, None, "PF1"]]
    h = api.post("/price-files/headers", {"supplier": "SUP", "filename": "list.xlsx", "content": _xl(head, rows)})
    assert h["map"]["sku"] == "Article" and h["map"]["price"] == "Net price" and h["map"]["name"] == "Designation"
    assert h["map"]["list"] == "RRP" and h["map"]["new"] == "Superseded by" and not h["saved"]
    c = _pf(api, "check", head, rows, dfrom="2026-01-01")
    by = {l["their"]: l for l in c["errors"] + c["lines"]}         # PF1 twice: the valid line wins here
    assert by["PF1"]["action"] == "up" and by["PF1"]["pct"] == 5.0
    assert by["PF2"]["action"] == "held" and "50" in by["PF2"]["detail"]
    assert by["M777"]["action"] == "down" and by["M777"]["sku"] == "PF3"
    assert by["PF4"]["action"] == "new"
    assert "not one of our parts" in by["NEW-9"]["detail"] and "row" in [l for l in c["errors"] if l["row"] == 7][0]["detail"]
    assert c["counts"]["error"] == 3                                       # NEW-9, PF1 twice, XQOLD-77 (no description)
    # create the new parts: NEW-9 comes in, OLD-1 still needs a description
    c = _pf(api, "check", head, rows, fnew=True, tolp=60)
    by = {l["their"]: l for l in c["errors"] + c["lines"]}
    assert by["NEW-9"]["action"] == "create" and by["PF2"]["action"] == "up"
    r = _pf(api, "run", head, rows, fnew=True, tolp=60, list_prices=True)
    assert r["created"] == 1 and r["errors"] == 2
    sup = lambda s: [x for x in api.get(f"/parts/{s}/suppliers") if x["code"] == "SUP"][0]
    assert sup("PF1")["price"] == 10.5 and sup("PF2")["price"] == 15 and sup("PF3")["price"] == 9
    assert sup("PF4")["price"] == 3 and sup("PF4")["fdef"] == 1 and sup("NEW-9")["price"] == 7
    assert api.get("/parts/NEW-9")["name"] == "Brand new part"
    assert api.get("/parts/PF1")["lprc"] == 19
    # the layout is kept: the next file goes through with no mapping
    lay = api.get("/price-files/layout/SUP")["layout"]
    assert lay["map"]["sku"] == "Article" and lay["fnew"] == 1 and lay["tolp"] == 60
    c = _pf(api, "check", head, [["PF1", "x", 10.5, None, None]])
    assert c["counts"]["same"] == 1
    # error file: their columns + Reason
    raw = api.c.post("/api/price-files/errors", json={"supplier": "SUP", "filename": "l.xlsx",
                                                      "content": _xl(head, rows), "fnew": False},
                     headers=api.h)
    assert raw.status_code == 200 and raw.content[:2] == b"PK"


def test_price_file_supersession_column(api):
    _part(api, "PS1", price=4)
    _part(api, "PS2", price=5)
    head = ["Part number", "Price", "Replaced by"]
    r = _pf(api, "run", head, [["PS1", 4, "PS2"], ["PS2", 5, None]])
    assert r["replacements"] == 1
    assert api.get("/parts/PS1/replacements")["replaced_by"]["new"] == "PS2"
    # held lines are left out unless accepted
    r = _pf(api, "run", head, [["PS2", 50, None]])
    assert r["held_left"] == 1 and r["written"] == 0
    r = _pf(api, "run", head, [["PS2", 50, None]], accept_held=True)
    assert r["written"] == 1
    assert "Map the column" in api.fails("POST", "/price-files/check", {
        "supplier": "SUP", "filename": "x.xlsx", "content": _xl(["Foo", "Bar"], [["a", 1]]), "map": {"sku": "Foo"}})
