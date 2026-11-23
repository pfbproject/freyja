"""5.3 — printed PO v3, part picture, quantity breaks, subcontracting
(components out, invoice differences onto the MO), manufacturing imports."""


# ─────────────────────────── printed PO v3 ───────────────────────────

def test_po_print_addresses_and_terms(api):
    api.patch("/third-parties/OWN/locations/W1", {"adr1": "1 Harbour Road", "city": "Dublin 1", "ctry": "IE",
                                                   "dins": "Gate B, 8:00-16:00"})
    api.patch("/third-parties/OWN/locations/W2", {"adr1": "5 Donegall Quay", "city": "Belfast", "ctry": "GB"})
    api.patch("/third-parties/SUP", {"pter": "N30", "pmet": "TR", "inco": "DAP", "incp": "Dublin", "pcar": "CAR"})
    pid = api.post("/purchase-orders/from-reorder", {"lines": [
        {"sku": "P300", "loc_id": api.W1, "qty": 3, "supplier": "SUP"}]})["created"][0]
    code, html = api.print_page(f"/print/po/{pid}")
    assert code == 200
    assert "Deliver to" in html and "1 Harbour Road" in html and "Gate B, 8:00-16:00" in html
    assert "30 days net" in html and "Bank transfer" in html and "DAP" in html and "Carrier" in html
    assert "Invoice to" in html and "<th>Deliver to</th>" not in html      # one warehouse: one box, no column
    api.post(f"/purchase-orders/{pid}/lines", {"sku": "P300", "loc_id": api.W2, "qty": 2})
    code, html = api.print_page(f"/print/po/{pid}")
    assert "Deliver to OWNW1" in html and "Deliver to OWNW2" in html and "5 Donegall Quay" in html
    assert "<th>Deliver to</th>" in html
    api.post(f"/purchase-orders/{pid}/action", {"action": "cancel"})


# ─────────────────────────── part picture ───────────────────────────

PNG = ("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")


def test_part_picture_from_documents(api):
    code, _ = api.print_page("/api/parts/P200/picture")
    assert code == 404                                         # nothing filed yet
    api.post("/files/PAR/P200", {"filename": "drawing.png", "content": PNG})
    code, _ = api.print_page("/api/parts/P200/picture")
    assert code == 404                                         # an image, but not named by the part number
    api.post("/files/PAR/P200", {"filename": "p200.PNG", "content": PNG})
    r = api.c.get("/api/parts/P200/picture", params={"token": api.h["x-token"]})
    assert r.status_code == 200 and r.headers["content-type"].startswith("image/")


# ─────────────────────────── customer prices and quantity breaks ───────────────────────────

def _xl(header, rows):
    import base64
    import xlsx
    return base64.b64encode(xlsx.build("t", [{"label": h, "type": "txt"} for h in header], rows)).decode()


def _imp(api, kind, header, rows, step="check", **opts):
    return api.post(f"/import/{kind}/{step}", dict({"filename": "t.xlsx", "content": _xl(header, rows)}, **opts))


def price(api, sku, qty=None, customer="CUS"):
    return api.get(f"/pricing/price?sku={sku}&loc_id={api.W1}&customer={customer}" + (f"&qty={qty}" if qty else ""))


def test_quantity_breaks_and_customer_prices(api):
    api.post("/parts", {"sku": "QB1", "name": "Bolt", "uni": "u"})
    api.post("/parts/QB1/sales-prices", {"price": 2.00})                         # list price
    api.post("/parts/QB1/sales-prices", {"price": 1.80, "qmin": 10})             # list, 10+
    api.post("/parts/QB1/sales-prices", {"price": 1.50, "qmin": 100})            # list, 100+
    api.post("/parts/QB1/sales-prices", {"customer": "CUS", "price": 1.70})      # CUS net price
    api.post("/parts/QB1/sales-prices", {"customer": "CUS", "price": 1.20, "qmin": 100})
    assert price(api, "QB1", customer="EUC")["price"] == 2.0
    p = price(api, "QB1", 9, "EUC")
    assert p["price"] == 2.0 and [b["qmin"] for b in p["breaks"]] == [10, 100]
    assert price(api, "QB1", 10, "EUC")["price"] == 1.8 and "from 10" in price(api, "QB1", 10, "EUC")["source"]
    assert price(api, "QB1", 250, "EUC")["price"] == 1.5
    assert price(api, "QB1", 1)["price"] == 1.7                                  # their own price beats the list
    assert price(api, "QB1", 100)["price"] == 1.2
    # on a sales line the quantity decides
    so = api.post("/sales", {"type": "QO", "customer": "CUS", "loc_id": api.W1})
    so = api.post(f"/sales/{so['id']}/lines", {"ltyp": "P", "sku": "QB1", "qty": 120})
    assert so["lines"][-1]["price"] == 1.2
    # the customer's price list, and its printout
    pl = api.get("/price-list/CUS")
    qb = next(x for x in pl["parts"] if x["sku"] == "QB1")
    assert [(s["qmin"], s["price"], s["who"]) for s in qb["steps"]] == [(1, 1.7, "customer"),
                                                                       (100, 1.2, "customer")]
    code, html = api.print_page("/print/price-list/CUS")
    assert code == 200 and "QB1" in html and "100+" in html
    # removing a break
    rows = api.get("/parts/QB1/prices")
    brk = next(r for r in rows if r["qmin"] == 100 and r["trd_code"] == "CUS")
    api.delete(f"/sales-prices/{brk['id']}")
    assert price(api, "QB1", 100)["price"] == 1.5
    # a rule on criteria can carry a break too (grid)
    api.put("/pricing/rules", [{"base": "PP", "coef": 1.5}, {"base": "PP", "coef": 1.2, "qmin": 50}])
    assert price(api, "P200", 10)["price"] == 15.0 and price(api, "P200", 50)["price"] == 12.0
    api.put("/pricing/rules", [{"base": "PP", "coef": 1.5}])


def test_import_sales_prices(api):
    h = ["Part number", "Customer", "From qty", "Price", "Valid from"]
    rows = [["P300", "", "", 30, ""], ["P300", "", 20, 27, ""], ["P300", "CUS", 20, 25, ""],
            ["P300", "SUP", "", 1, ""], ["NOPE", "", "", 1, ""]]
    c = _imp(api, "CPR", h, rows)
    assert c["counts"]["add"] == 3 and c["counts"]["error"] == 2
    _imp(api, "CPR", h, rows, step="run")
    assert price(api, "P300", 1, "EUC")["price"] == 30 and price(api, "P300", 20, "EUC")["price"] == 27
    assert price(api, "P300", 20)["price"] == 25


# ─────────────────────────── subcontracting: components out, invoice differences ───────────────────────────

def _inv_post(api, body):
    c = api.post("/invoices/vat-calc", {"type": body["type"], "trd": body["trd"], "lines": body.get("lines", [])})
    return api.post("/invoices", {**body, "vat": c["charged"]})


def _sub_world(api):
    res = api.get("/mfg/resources")
    if not any(c["code"] == "SCC" for c in res["ccn"]):
        api.put("/mfg/cost-centres", [{k: c[k] for k in ("id", "code", "name", "nmach", "hshift", "nshift", "eff", "rate")}
                                      for c in res["ccn"]] + [{"code": "SCC", "name": "Subcontract follow-up", "rate": 0}])
    api.post("/third-parties", {"code": "SC5", "name": "Plating subcontractor", "role": "M", "lead": 2})
    api.post("/parts", {"sku": "SCR", "name": "Plating salt", "uni": "u"})
    api.post("/parts/SCR/suppliers", {"supplier": "SUP", "price": 2, "cur": "EUR", "fdef": 1})
    api.post("/movements", {"type": "AI", "loc_id": api.W1, "note": "opening", "lines": [{"sku": "SCR", "qty": 20, "val": 2}]})
    api.post("/parts", {"sku": "SCF", "name": "Plated bracket", "uni": "u", "ptyp": "M"})
    b = api.post("/boms", {"sku": "SCF"})
    api.put(f"/boms/{b['id']}/lines", [{"sku": "SCR", "qty": 2, "opr": 10}])
    api.post(f"/boms/{b['id']}/action", {"action": "release"})
    r = api.post("/routings", {"sku": "SCF"})
    api.put(f"/routings/{r['id']}/ops", [{"name": "Plating", "ccn": "SCC", "sub": "SC5", "sprice": 7, "slead": 2}])
    api.post(f"/routings/{r['id']}/action", {"action": "release"})


def test_subcontracting_components_out_and_invoice_difference(api):
    _sub_world(api)
    m = api.post("/mo", {"sku": "SCF", "qty": 5, "loc_id": api.W1})
    api.post(f"/mo/{m['id']}/action", {"action": "release"})
    # the plating salt goes to the subcontractor: still ours, at their place, no longer to pick
    out = api.post(f"/mo/{m['id']}/subcontract/send", {"opr": 10})
    [c] = out["components"]
    assert (c["sent"], c["at_sub"], c["to_issue"]) == (10, 10, 0) and out["ops"][0]["sub_loc"] == "SC5CS"
    at = {s["loc_full"]: s["qty"] for s in api.get("/stock/SCR")}
    assert at.get("SC5CS") == 10 and at.get("OWNW1") == 10
    # 1 extra comes back unused later: send 1 more then bring back what is left after the report
    api.post(f"/mo/{m['id']}/subcontract/send", {"opr": 10, "lines": [{"orl": c["id"], "qty": 1}]})
    po = api.post(f"/mo/{m['id']}/subcontract", {"opr": 10})["po"]
    api.post(f"/purchase-orders/{po['id']}/action", {"action": "send"})
    # back from plating: the report uses up 2 x 5 at their place
    rep = api.post(f"/mo/{m['id']}/report", {"opr": 10, "qgood": 5})
    [c] = rep["components"]
    assert c["at_sub"] == 1 and c["issued"] == 10 and rep["cost"]["actual"]["machine"] == 35
    back = api.post(f"/mo/{m['id']}/subcontract/send", {"opr": 10, "back": True})
    assert back["components"][0]["at_sub"] == 0
    at = {s["loc_full"]: s["qty"] for s in api.get("/stock/SCR")}
    assert not at.get("SC5CS") and at.get("OWNW1") == 10
    # their invoice: 7.40 a piece instead of 7.00 -> +2.00 onto the order
    lines = api.get("/invoices/subcontract-lines?supplier=SC5")
    [sl] = [x for x in lines if x["po"] == po["id"]]
    assert sl["left"] == 5
    inv = _inv_post(api, {"type": "SI", "trd": "SC5", "ref": "PL-77", "cur": "EUR", "amt": 37,
                          "lines": [{"orl": sl["orl"], "qty": 5, "price": 7.4}]})
    assert inv["lines"][0]["sdif"] == 2.0 and inv["lines"][0]["spst"] == "WIP"
    assert "only 0 left" in api.fails("POST", "/invoices", {"type": "SI", "trd": "SC5", "ref": "PL-78", "vat": 0,
                                                             "lines": [{"orl": sl["orl"], "qty": 1}]})
    full = api.get(f"/mo/{m['id']}")
    assert full["cost"]["actual"]["machine"] == 37 and full["sub_invoices"][0]["sdif"] == 2.0
    # the books balance, the subcontracting absorbed account clears for this order
    r = api.post("/finance/post")
    assert r["problems"] == []
    for e in api.get("/finance/journal?limit=5000")["entries"]:
        assert round(e["dr"] - e["cr"], 2) == 0, e["num"]


# ─────────────────────────── manufacturing imports ───────────────────────────

def test_import_cost_centres_labour_and_routings(api):
    c = _imp(api, "CCN", ["Code", "Name", "Machines", "Hours a shift", "Rate per hour", "Working days", "Plant"],
             [["imc-a", "Import lathe", 2, 8, 45, "12345", "OWNW1"], ["IMC-B", "Import paint", 1, 7.5, 30, "123456", ""],
              ["IMC-X", "", 1, 8, 1, "", ""], ["IMC-Y", "Bad", 1, 30, 1, "", ""]])
    assert c["counts"]["new"] == 2 and c["counts"]["error"] == 2
    _imp(api, "CCN", ["Code", "Name", "Machines", "Hours a shift", "Rate per hour", "Working days", "Plant"],
         [["imc-a", "Import lathe", 2, 8, 45, "12345", "OWNW1"], ["IMC-B", "Import paint", 1, 7.5, 30, "123456", ""]], step="run")
    c = _imp(api, "CCN", ["Code", "Rate per hour"], [["IMC-A", 50]])
    assert c["counts"]["update"] == 1 and "45 -> 50" in c["lines"][0]["detail"]
    _imp(api, "CCN", ["Code", "Rate per hour"], [["IMC-A", 50]], step="run")
    _imp(api, "LAB", ["Code", "Name", "Cost per hour", "People"], [["IML-M", "Import machinist", 32, 3]], step="run")
    res = api.get("/mfg/resources")
    a = next(x for x in res["ccn"] if x["code"] == "IMC-A")
    assert (a["rate"], a["nmach"], a["loc_full"]) == (50, 2, "OWNW1")
    assert next(x for x in res["lab"] if x["code"] == "IML-M")["npeop"] == 3
    # a routing: op 10 on the lathe with a machinist, op 20 painted outside
    api.post("/parts", {"sku": "IMF", "name": "Imported routing part", "uni": "u", "ptyp": "M"})
    api.post("/third-parties", {"code": "I53S", "name": "Import subcontractor", "role": "M"})
    h = ["Part made", "Operation", "Name", "Cost centre", "Machine setup h", "Machine run h", "Labour type", "People",
         "Labour run h", "Subcontractor", "Subcontract price"]
    rows = [["IMF", 10, "Turn", "IMC-A", 0.5, 0.2, "IML-M", 1, 0.2, "", ""],
            ["IMF", 20, "Paint", "IMC-B", "", "", "", "", "", "I53S", 4],
            ["IMF", 20, "", "", "", "", "IML-M", 1, 0.1, "", ""],              # labour on a subcontracted op: refused
            ["IMF", 30, "", "IMC-A", "", 1, "", "", "", "", ""]]                 # first line without a name: refused
    c = _imp(api, "RTG", h, rows)
    assert c["counts"]["add"] == 2 and c["counts"]["error"] == 2
    r = _imp(api, "RTG", h, rows, step="run")
    assert r["documents"] == ["IMF rev A"]
    rid = api.get("/routings?sku=IMF")["revisions"][0]["id"]
    full = api.get(f"/routings/{rid}")
    ops = {o["opr"]: o for o in full["ops"]}
    assert ops[10]["run"] == 0.2 and ops[10]["labour"][0]["lab_code"] == "IML-M" and ops[20]["sub_code"] == "I53S"


def test_import_opening_stock_with_lots_and_serials(api):
    api.post("/parts", {"sku": "ISL", "name": "Imported lot part", "uni": "u"})
    api.patch("/parts/ISL", {"trk": "L"})
    api.post("/parts", {"sku": "ISS", "name": "Imported serial part", "uni": "u"})
    api.patch("/parts/ISS", {"trk": "S"})
    h = ["Location", "Part number", "Qty", "Unit cost", "Lot / serial numbers", "Expiry"]
    rows = [["OWNW1", "ISL", 50, 3, "L1:30; L2:20", "2027-06-30"], ["OWNW1", "ISS", 2, 100, "SN-1, SN-2", ""],
            ["OWNW1", "ISS", 2, 100, "SN-3", ""], ["OWNW1", "ISL", 5, 3, "L3:4", ""], ["OWNW1", "P100", 1, 1, "X", ""],
            ["OWNW1", "ISS", 1, 100, "SN-2", ""]]
    c = _imp(api, "STK", h, rows)
    assert c["counts"]["add"] == 2 and c["counts"]["error"] == 4
    _imp(api, "STK", h, rows, step="run")
    got = {x["num"]: (x["qty"], x["dexp"]) for x in api.get(f"/parts/ISL/lots?loc_id={api.W1}")["rows"]}
    assert got["L1"] == (30, "2027-06-30") and got["L2"] == (20, "2027-06-30")
    assert {x["num"] for x in api.get(f"/parts/ISS/lots?loc_id={api.W1}")["rows"]} == {"SN-1", "SN-2"}
