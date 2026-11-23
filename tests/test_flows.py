"""The flows of the software, end to end, as a user would run them.
Each test builds what it needs on top of the small world of conftest.py."""


def avail(api, sku, loc):
    return api.get(f"/parts/{sku}/availability?loc_id={loc}")[0]


def so_with(api, customer, lines, confirm=True):
    so = api.post("/sales", {"type": "SO", "customer": customer, "loc_id": api.W1})
    for l in lines:
        so = api.post(f"/sales/{so['id']}/lines", l)
    if confirm:
        so = api.post(f"/sales/{so['id']}/action", {"action": "confirm"})
    return so


def deliver(api, customer, orl, qty, **kw):
    return api.post("/deliveries", {"customer": customer, "loc_id": api.W1,
                                    "lines": [{"orl": orl, "qty": qty}], **kw})


def inv_post(api, body, **kw):
    """A supplier document with the VAT printed on it (5.1: required) — here the VAT the software calculates."""
    if not body.get("draft") and "vat" not in body:
        c = api.post("/invoices/vat-calc", {"type": body["type"], "trd": body["trd"], "lines": body.get("lines", [])})
        body = {**body, "vat": c["charged"]}
    return api.post("/invoices", body, **kw)


# ─────────────────────────── set-up and rules of the house ───────────────────────────

def test_every_route_has_a_permission():
    import auth, main
    assert auth.check_routes(main.app) == []


def test_units_refuse_half_parts(api):
    so = api.post("/sales", {"type": "QO", "customer": "CUS", "loc_id": api.W1})
    assert "whole" in api.fails("POST", f"/sales/{so['id']}/lines", {"sku": "P100", "qty": 2.5})
    assert "whole" in api.fails("POST", "/movements", {"type": "AI", "loc_id": api.W1, "note": "x",
                                                        "lines": [{"sku": "P100", "qty": 0.5}]})


def test_currency_codes_are_iso(api):
    assert "ISO" in api.fails("PUT", "/currencies", [{"code": "EUR", "rate": 1, "fbase": 1}, {"code": "DOLL", "rate": 1, "fbase": 0}])


# ─────────────────────────── purchasing ───────────────────────────

def test_purchase_receive_invoice_and_real_costs(api):
    before = avail(api, "P300", api.W1)["onhand"]
    po = api.post("/purchase-orders/from-reorder", {"lines": [
        {"sku": "P300", "loc_id": api.W1, "qty": 10, "supplier": "SUP"}]})
    assert po["docs"][0]["num"].startswith("PO")
    pid = po["created"][0]
    api.post(f"/purchase-orders/{pid}/action", {"action": "send"})
    assert "only the expected date" in api.fails("PATCH", f"/purchase-orders/{pid}/lines/1", {"qty": 99})

    ol = api.get(f"/receipts/open-lines?supplier=SUP&loc_id={api.W1}&type=RS")["lines"]
    orl = [l for l in ol if l["sku"] == "P300"][0]["orl"]
    rc = api.post("/receipts", {"supplier": "SUP", "loc_id": api.W1, "lines": [{"orl": orl, "qty": 10}]})
    assert rc["num"].startswith("RS")
    a = avail(api, "P300", api.W1)
    assert a["onhand"] == before + 10
    # Unit cost at receipt = 10.00 x coefficient 1.2
    stock = [s for s in api.get("/stock/P300") if s["loc_id"] == api.W1][0]
    assert abs(stock["val"] - 12.0) < 1e-6

    # Real costs: 10 of freight on 100 of goods -> real unit cost 11.00, not 12.00
    mvl = api.get("/invoices/pending?supplier=SUP&type=SI")["lines"]
    line = [l for l in mvl if l["sku"] == "P300"][0]["mvl"]
    inv_post(api, {"type": "SI", "trd": "SUP", "ref": "S-1", "cur": "EUR", "amt": 100,
                           "lines": [{"mvl": line, "qty": 10, "price": 10}]})
    # billed twice: recorded (it is their document) but blocked by the three-way match, not payable
    s2 = inv_post(api, {"type": "SI", "trd": "SUP", "ref": "S-2", "cur": "EUR", "amt": 100,
                                "lines": [{"mvl": line, "qty": 10, "price": 10}]})
    assert s2["mst"] == "B" and "more invoiced than received" in s2["match"]["reasons"]
    assert "blocked" in api.fails("POST", f"/invoices/{s2['id']}/paid", {"paid": True})
    api.delete(f"/invoices/{s2['id']}")
    inv_post(api, {"type": "CI", "trd": "CAR", "ref": "F-1", "cur": "EUR", "amt": 10,
                           "lines": [{"amt": 10, "ctype": "FR"}], "alloc": [{"mvl": line, "amt": 10}]})
    stock = [s for s in api.get("/stock/P300") if s["loc_id"] == api.W1][0]
    assert abs(stock["val"] - 11.0) < 1e-4
    coef = api.get("/suppliers/SUP/coefficient")
    assert coef["suggested"] == 1.1


# ─────────────────────────── three-way match ───────────────────────────

def _po_received(api, sku, qty, price, receipts):
    """A sent PO of qty at price, received in the given quantities -> receipt line ids."""
    api.post("/parts", {"sku": sku, "name": "Match part", "uni": "u"})
    api.post(f"/parts/{sku}/suppliers", {"supplier": "SUP", "price": price, "cur": "EUR", "fdef": 1})
    po = api.post("/purchase-orders/from-reorder", {"lines": [
        {"sku": sku, "loc_id": api.W1, "qty": qty, "supplier": "SUP"}]})
    pid = po["created"][0]
    api.patch(f"/purchase-orders/{pid}/lines/1", {"price": price})
    api.post(f"/purchase-orders/{pid}/action", {"action": "send"})
    orl = [l for l in api.get(f"/receipts/open-lines?supplier=SUP&loc_id={api.W1}&type=RS")["lines"]
           if l["sku"] == sku][0]["orl"]
    ids = []
    for q in receipts:
        rc = api.post("/receipts", {"supplier": "SUP", "loc_id": api.W1, "lines": [{"orl": orl, "qty": q}]})
        ids.append((rc["id"], rc["lines"][0]["mvl"]))
    return ids


def test_match_partial_deliveries_and_rounding(api):
    # order 4 at 3.3333, delivered 3 then 1, invoiced 3 then 1 at 3.33 (the supplier's rounding)
    (ra, la), (rb, lb) = _po_received(api, "TM1", 4, 3.3333, [3, 1])
    ia = inv_post(api, {"type": "SI", "trd": "SUP", "ref": "TM-A", "cur": "EUR",
                                "lines": [{"mvl": la, "qty": 3, "price": 3.33}]})
    ib = inv_post(api, {"type": "SI", "trd": "SUP", "ref": "TM-B", "cur": "EUR",
                                "lines": [{"mvl": lb, "qty": 1, "price": 3.33}]})
    assert ia["mst"] == "M" and ib["mst"] == "M"
    assert api.get(f"/receipts/{ra}")["stat"] == "INVOICED" and api.get(f"/receipts/{rb}")["stat"] == "INVOICED"
    # one delivery over two invoices: what is left stays to invoice
    ((rc, lc),) = _po_received(api, "TM2", 10, 5, [10])
    i1 = inv_post(api, {"type": "SI", "trd": "SUP", "ref": "TM-C1", "cur": "EUR",
                                "lines": [{"mvl": lc, "qty": 8, "price": 5}]})
    assert i1["mst"] == "M" and api.get(f"/receipts/{rc}")["stat"] == "PART_INV"
    left = [l for l in api.get("/invoices/pending?supplier=SUP&type=SI")["lines"] if l["mvl"] == lc][0]
    assert left["qty"] == 2 and left["qty_rcv"] == 10 and left["qty_inv"] == 8
    i2 = inv_post(api, {"type": "SI", "trd": "SUP", "ref": "TM-C2", "cur": "EUR",
                                "lines": [{"mvl": lc, "qty": 2, "price": 5}]})
    assert i2["mst"] == "M" and api.get(f"/receipts/{rc}")["stat"] == "INVOICED"
    assert not [l for l in api.get("/invoices/pending?supplier=SUP&type=SI")["lines"] if l["mvl"] == lc]
    # deleting the second puts its 2 back to invoice
    api.delete(f"/invoices/{i2['id']}")
    assert api.get(f"/receipts/{rc}")["stat"] == "PART_INV"


def test_match_price_blocked_approved_into_stock_value(api):
    ((rc, ln),) = _po_received(api, "TM3", 10, 10, [10])
    val = lambda: [s for s in api.get("/stock/TM3") if s["loc_id"] == api.W1][0]["val"]
    assert abs(val() - 12.0) < 1e-6                              # 10 x coefficient 1.2
    inv = inv_post(api, {"type": "SI", "trd": "SUP", "ref": "TM-P", "cur": "EUR",
                                 "lines": [{"mvl": ln, "qty": 10, "price": 11}]})
    assert inv["mst"] == "B" and inv["mvar"] == 10
    assert inv["lines"][0]["match"]["pct"] == 10 and inv["lines"][0]["match"]["price_off"]
    assert abs(val() - 12.0) < 1e-6                              # blocked: nothing moves yet
    assert "blocked" in api.fails("POST", f"/invoices/{inv['id']}/paid", {"paid": True})
    assert "why" in api.fails("POST", f"/invoices/{inv['id']}/approve", {"reason": " "}).lower()
    inv = api.post(f"/invoices/{inv['id']}/approve", {"reason": "price increase agreed by phone"})
    assert inv["mst"] == "A" and inv["mrsn"] and inv["musr_code"]
    assert abs(val() - 13.0) < 1e-6                              # the real price is in the stock value
    api.post(f"/invoices/{inv['id']}/paid", {"paid": True})
    assert "untick" in api.fails("DELETE", f"/invoices/{inv['id']}")
    api.post(f"/invoices/{inv['id']}/paid", {"paid": False})
    api.delete(f"/invoices/{inv['id']}")
    assert abs(val() - 12.0) < 1e-6                              # and out again when it is deleted
    # a small difference inside the tolerances is matched and carried into the value
    inv = inv_post(api, {"type": "SI", "trd": "SUP", "ref": "TM-P2", "cur": "EUR",
                                 "lines": [{"mvl": ln, "qty": 10, "price": 10.1}]})
    assert inv["mst"] == "M" and abs(val() - 12.1) < 1e-6
    # the invoice-level amount tolerance: 1.5% on 1000 units is inside the % but 15 over the 10
    ((_, l2),) = _po_received(api, "TM4", 1000, 1, [1000])
    inv = inv_post(api, {"type": "SI", "trd": "SUP", "ref": "TM-P3", "cur": "EUR",
                                 "lines": [{"mvl": l2, "qty": 1000, "price": 1.015}]})
    assert inv["mst"] == "B" and any("tolerance" in r for r in inv["match"]["reasons"])


def test_invoice_to_receive_auto_correct_print_post(api):
    # each receipt makes its invoice to receive at the PO price
    ((ra, la), (rb, lb)) = _po_received(api, "TE1", 10, 4, [6, 4])
    drafts = [i for i in api.get("/invoices?type=SI&match=W&limit=200")
              if api.get(f"/invoices/{i['id']}")["lines"][0]["mvl"] in (la, lb)]
    assert len(drafts) == 2 and all(d["num"].startswith("EI") for d in drafts)
    assert api.get(f"/receipts/{ra}")["stat"] == "EXPECTED"
    da = [d for d in drafts if api.get(f"/invoices/{d['id']}")["lines"][0]["mvl"] == la][0]
    # not payable, printable under its own name
    assert "invoice to receive" in api.fails("POST", f"/invoices/{da['id']}/paid", {"paid": True})
    code, page = api.print_page(f"/print/expected/{da['id']}")
    assert code == 200 and "Invoice to receive" in page and "not an invoice" in page
    # correction: the supplier said 4.05 (inside the 2 % — 4.10 would be blocked when posted)
    d = api.patch(f"/invoices/{da['id']}/lines/1", {"price": 4.05})
    assert d["amt"] == 24.3 and d["mst"] == "W"
    assert "left" in api.fails("PATCH", f"/invoices/{da['id']}/lines/1", {"qty": 7})
    # a second invoice to receive cannot reserve the same qty again
    assert "invoice to receive" in api.fails("POST", "/invoices", {"type": "SI", "trd": "SUP", "draft": True,
                                                                   "lines": [{"mvl": la, "qty": 1}]})
    # their invoice arrives: post it with their number — matched, the draft is gone
    inv = api.post(f"/invoices/{da['id']}/post", {"ref": "THEIR-1", "amt": 24.3, "vat": 5.59})
    assert inv["num"].startswith("SI") and inv["mst"] == "M" and inv["ref"] == "THEIR-1"
    assert "not found" in api.fails("GET", f"/invoices/{da['id']}").lower() or api.status == 404
    assert api.get(f"/receipts/{ra}")["stat"] == "INVOICED"
    # the other one: their invoice entered on the normal screen takes it off the draft too
    db = [d for d in drafts if d["id"] != da["id"]][0]
    p = [l for l in api.get("/invoices/pending?supplier=SUP&type=SI")["lines"] if l["mvl"] == lb][0]
    assert p["qty"] == 4 and p["drafts"][0]["num"] == db["num"]
    inv_post(api, {"type": "SI", "trd": "SUP", "ref": "THEIR-2", "lines": [{"mvl": lb, "qty": 3, "price": 4}]})
    d = api.get(f"/invoices/{db['id']}")
    assert d["mst"] == "W" and d["lines"][0]["qty"] == 1          # 1 still expected
    assert api.get(f"/receipts/{rb}")["stat"] == "PART_INV"
    # removing its last line removes it; the 1 is back to invoice
    assert api.delete(f"/invoices/{db['id']}/lines/1")["deleted"] == db["id"]
    assert api.get(f"/receipts/{rb}")["stat"] == "PART_INV"
    # switched off: a receipt makes none; saved by hand instead
    api.put("/settings", {"inv_auto": False})
    try:
        ((rc, lc),) = _po_received(api, "TE2", 5, 2, [5])
        assert api.get(f"/receipts/{rc}")["stat"] == "TO_INV"
        d = inv_post(api, {"type": "SI", "trd": "SUP", "draft": True, "lines": [{"mvl": lc}]})
        assert d["mst"] == "W" and d["lines"][0]["qty"] == 5 and api.get(f"/receipts/{rc}")["stat"] == "EXPECTED"
    finally:
        api.put("/settings", {"inv_auto": True})


# ─────────────────────────── full third party, documents ───────────────────────────

def test_third_party_full_record_contacts_addresses(api):
    f = api.get("/third-party-fields")
    assert any(x["key"] == "pter" and x["options"] for x in f["trd"]) and f["ctc"] and f["loc"]
    t = api.post("/third-parties", {"code": "FRC", "name": "Garage Dupont", "role": "C", "lnam": "Dupont SAS",
                                    "lfrm": "SAS", "ctry": "fr", "lang": "FR", "pter": "M45", "pmet": "LCR",
                                    "locations": [{"code": "HQ", "name": "Siège", "type": "HO", "adr1": "12 rue Haute",
                                                   "zip": "63000", "city": "Clermont-Ferrand", "ctry": "FR"}]})
    assert t["ctry"] == "FR" and t["pter"] == "M45" and t["locations"][0]["city"] == "Clermont-Ferrand"
    assert "unknown code" in api.fails("PATCH", "/third-parties/FRC", {"pter": "XX"})
    assert "IBAN" in api.fails("PATCH", "/third-parties/FRC", {"iban": "FR7630006000011234567890188"})
    assert api.patch("/third-parties/FRC", {"iban": "FR76 3000 6000 0112 3456 7890 189"})["iban"] == "FR7630006000011234567890189"
    assert "unknown field" in api.fails("PATCH", "/third-parties/FRC", {"colour": "red"})
    t = api.patch("/third-parties/FRC", {"clear": ["iban"]})
    assert t["iban"] is None
    # contacts: several, one main, what they receive; GDPR export and erase
    t = api.post("/third-parties/FRC/contacts", {"name": "Marie Dupont", "role": "ACC", "mail": "marie@dupont.fr",
                                                "docs": "cu, rm", "fdef": True, "gbas": "CT"})
    assert t["contacts"][0]["docs"] == "CU,RM"
    assert "email" in api.fails("POST", "/third-parties/FRC/contacts", {"name": "X", "mail": "not-an-email"})
    t = api.post("/third-parties/FRC/contacts", {"name": "Paul", "mail": "paul@dupont.fr", "docs": "SO", "fdef": 1})
    assert [c["name"] for c in t["contacts"] if c["fdef"]] == ["Paul"]            # one main contact
    cid = [c for c in t["contacts"] if c["name"] == "Marie Dupont"][0]["id"]
    ex = api.get(f"/contacts/{cid}/export")
    assert ex["Email"] == "marie@dupont.fr" and ex["GDPR basis"].startswith("CT")
    t = api.delete(f"/contacts/{cid}")
    assert [c["name"] for c in t["contacts"]] == ["Paul"]


def test_payment_terms_due_dates():
    import partyspec
    from datetime import date
    class C:                         # a tiny stand-in for the database
        def __init__(self, pter, rule, n): self.pter, self.rule, self.n = pter, rule, n
        def execute(self, sql, p):
            me = self
            class R:
                def fetchone(self_):
                    return {"pter": me.pter, "pday": None} if "FROM trd" in sql else {"num": me.n, "ref": me.rule}
            return R()
    d = date(2026, 1, 20)
    assert partyspec.due_date(C("N30", "NET", 30), 1, d) == date(2026, 2, 19)
    assert partyspec.due_date(C("M45", "EOMA", 45), 1, d) == date(2026, 3, 31)     # 6 March -> end of March
    assert partyspec.due_date(C("EM30", "EOMB", 30), 1, d) == date(2026, 3, 2)     # 31 Jan + 30
    assert partyspec.due_date(C("ADV", "ADV", 0), 1, d) == d
    assert partyspec.due_date(C(None, None, None), 1, d) == date(2026, 2, 19)      # nothing set: 30 days


def test_documents_program_titles_logo_legal(api):
    api.patch("/third-parties/OWN", {"lnam": "Test Company Ltd", "lfrm": "LTD", "creg": "123456",
                                     "iban": "IE29AIBK93115212345678", "capi": "EUR 10,000"})
    api.patch("/third-parties/OWN/locations/W1", {"adr1": "1 Harbour Road", "city": "Dublin 1", "ctry": "IE"})
    api.put("/third-parties/OWN/logo", {"data": "data:image/png;base64,iVBORw0KGgo="})
    assert "own companies" in api.fails("PUT", "/third-parties/CUS/logo", {"data": "data:image/png;base64,AA=="})
    d = api.put("/doc-settings", {"own": "OWN", "lang": None, "rows": [
        {"dtyp": "SO", "titl": "Order acknowledgement", "term": "Goods remain our property until paid."}]})
    assert [x for x in d["docs"] if x["dtyp"] == "SO"][0]["titl"] == "Order acknowledgement"
    so = so_with(api, "CUS", [{"sku": "P100", "qty": 1}])
    code, page = api.print_page(f"/print/sale/{so['id']}")
    assert code == 200 and "Order acknowledgement" in page and "remain our property" in page
    assert "data:image/png" in page and "1 Harbour Road" in page and "IBAN IE29AIBK93115212345678" in page
    # a French customer gets the French standard title
    api.patch("/third-parties/CUS", {"lang": "FR"})
    q = api.post("/sales", {"type": "QO", "customer": "CUS", "loc_id": api.W1})
    code, page = api.print_page(f"/print/sale/{q['id']}")
    assert "Devis" in page
    api.patch("/third-parties/CUS", {"clear": ["lang"]})
    api.put("/doc-settings", {"own": "OWN", "rows": [{"dtyp": "SO"}]})
    api.delete("/third-parties/OWN/logo")


# ─────────────────────────── sales: price, VAT, discounts ───────────────────────────

def test_quote_price_vat_discounts(api):
    api.patch("/third-parties/CUS", {"disc": 10})
    q = api.post("/sales", {"type": "QO", "customer": "CUS", "loc_id": api.W1})
    q = api.post(f"/sales/{q['id']}/lines", {"sku": "P100", "qty": 4})
    p = q["lines"][0]
    assert p["price"] == 15.0 and p["disc"] == 10 and p["vrat"] == 23      # 10 x 1.5, customer -10%
    q = api.post(f"/sales/{q['id']}/lines", {"ltyp": "F", "fee": "TR", "price": 20})
    q = api.post(f"/sales/{q['id']}/lines", {"ltyp": "D", "dpct": 5})
    q = api.post(f"/sales/{q['id']}/lines", {"ltyp": "T", "txt": "Tail-lift"})
    # 4 x 13.50 = 54.00, + 20 fee = 74.00, -5% = -3.70 -> 70.30, VAT 23% = 16.17
    assert q["total_net"] == 70.30 and q["total_vat"] == 16.17 and q["total_gross"] == 86.47
    code, html = api.print_page(f"/print/sale/{q['id']}")
    assert code == 200 and "Quotation" in html
    api.patch("/third-parties/CUS", {"clear": ["disc"]})


def test_eu_reverse_charge_needs_vat_number(api):
    so = so_with(api, "EUC", [{"sku": "P100", "qty": 1}], confirm=False)
    assert so["lines"][0]["vrat"] == 0
    assert "VAT number" in api.fails("POST", f"/sales/{so['id']}/action", {"action": "confirm"})
    api.patch("/third-parties/EUC", {"vatn": "FR00123456789"})
    api.post(f"/sales/{so['id']}/action", {"action": "confirm"})


# ─────────────────────────── deliveries, returns, invoices ───────────────────────────

def test_invoice_after_delivery_and_full_credit(api):
    so = so_with(api, "CUS", [{"sku": "P100", "qty": 3}, {"ltyp": "F", "fee": "TR", "price": 10}])
    orl = so["lines"][0]["id"]
    assert "deliver first" in api.fails("POST", f"/sales/{so['id']}/invoice")   # fees wait for goods
    deliver(api, "CUS", orl, 3)
    inv = api.post(f"/sales/{so['id']}/invoice")
    assert inv["num"].startswith("CU") and inv["total_net"] == 55.0            # 3 x 15 + 10
    assert inv["ddue"]
    api.fails("POST", f"/sales/{so['id']}/invoice")                            # nothing left
    cc = api.post(f"/customer-invoices/{inv['id']}/credit")
    assert cc["type"] == "CC" and cc["total_gross"] == inv["total_gross"]
    api.fails("POST", f"/customer-invoices/{inv['id']}/credit")                # only once
    assert api.get(f"/sales/{so['id']}/billing")["total_to_invoice"] == 55.0  # invoiceable again
    code, html = api.print_page(f"/print/invoice/{cc['id']}")
    assert code == 200 and "Credit note" in html


def test_invoice_from_deliveries_one_or_several(api):
    """Invoicing starts from the deliveries: one, or several of one customer
    (even from different orders) on one invoice; the fees follow their order."""
    so1 = so_with(api, "CUS", [{"sku": "P100", "qty": 2}, {"ltyp": "F", "fee": "TR", "price": 10}])
    so2 = so_with(api, "CUS", [{"sku": "P200", "qty": 1}])
    a = deliver(api, "CUS", so1["lines"][0]["id"], 1)
    b = deliver(api, "CUS", so1["lines"][0]["id"], 1)
    c = deliver(api, "CUS", so2["lines"][0]["id"], 1)
    todo = {d["id"]: d for d in api.get("/deliveries-to-invoice?customer=CUS")}
    assert {a["id"], b["id"], c["id"]} <= set(todo) and todo[a["id"]]["amount"] == 15.0
    assert api.get(f"/deliveries/{a['id']}")["to_invoice"] == 15.0

    inv = api.post("/deliveries/invoice", {"ids": [a["id"], c["id"]]})      # two orders, one invoice
    assert inv["total_net"] == 40.0                                           # 15 + fee 10 + 15
    assert inv["orh"] is None and so1["num"] in inv["so_num"] and so2["num"] in inv["so_num"]
    assert a["num"] in inv["dl_nums"] and c["num"] in inv["dl_nums"]
    assert "Nothing left" in api.fails("POST", "/deliveries/invoice", {"ids": [a["id"]]})
    assert api.get(f"/deliveries/{a['id']}")["invoices"][0]["num"] == inv["num"]

    inv2 = api.post("/deliveries/invoice", {"ids": [b["id"]]})                # fee already invoiced
    assert inv2["total_net"] == 15.0 and inv2["orh"] == so1["id"]
    assert not {a["id"], b["id"], c["id"]} & {d["id"] for d in api.get("/deliveries-to-invoice?customer=CUS")}
    assert len(api.get(f"/customer-invoices?so={so1['id']}")) == 2

    api.post(f"/customer-invoices/{inv['id']}/credit")                         # a wrong invoice
    back = {d["id"] for d in api.get("/deliveries-to-invoice?customer=CUS")}
    assert {a["id"], c["id"]} <= back and b["id"] not in back
    code, html = api.print_page(f"/print/invoice/{inv['id']}")
    assert code == 200 and a["num"] in html


def test_invoice_deliveries_rules(api):
    so = so_with(api, "CUS", [{"sku": "P100", "qty": 2}])
    orl = so["lines"][0]["id"]
    d = deliver(api, "CUS", orl, 2)
    ex = api.post("/deliveries", {"type": "RC", "rret": "EX", "customer": "CUS", "loc_id": api.W1,
                                  "lines": [{"orl": orl, "qty": 1}]})
    assert "replacement" in api.fails("POST", "/deliveries/invoice", {"ids": [ex["replacement"]["id"]]})
    assert "Only deliveries" in api.fails("POST", "/deliveries/invoice", {"ids": [ex["id"]]})
    api.patch("/third-parties/EUC", {"vatn": "FR00123456789"})
    eu = so_with(api, "EUC", [{"sku": "P100", "qty": 1}])
    e = deliver(api, "EUC", eu["lines"][0]["id"], 1)
    assert "different customers" in api.fails("POST", "/deliveries/invoice", {"ids": [d["id"], e["id"]]})
    inv = api.post("/deliveries/invoice", {"ids": [d["id"]]})                  # exchange: still 2 billed
    assert [l["qty"] for l in inv["lines"]] == [2.0]


def test_return_exchange_damaged(api):
    so = so_with(api, "CUS", [{"sku": "P100", "qty": 2}])
    orl = so["lines"][0]["id"]
    deliver(api, "CUS", orl, 2)
    before = avail(api, "P100", api.W1)
    api.fails("POST", "/deliveries", {"type": "RC", "customer": "CUS", "loc_id": api.W1,
                                      "lines": [{"orl": orl, "qty": 1}]})          # a reason is required
    ex = api.post("/deliveries", {"type": "RC", "rret": "EX", "customer": "CUS", "loc_id": api.W1,
                                  "lines": [{"orl": orl, "qty": 1}]})
    assert ex["replacement"]["num"].startswith("DL") and ex["credits"] == []
    after = avail(api, "P100", api.W1)
    assert after["onhand"] == before["onhand"] - 1 and after["damaged"] == before["damaged"] + 1
    so = api.get(f"/sales/{so['id']}")
    assert so["stat"] == "CLOSED" and so["lines"][0]["qty_open"] == 0


def test_return_wrong_part_after_invoice(api):
    so = so_with(api, "CUS", [{"sku": "P100", "qty": 2}])
    orl = so["lines"][0]["id"]
    deliver(api, "CUS", orl, 2)
    api.post(f"/sales/{so['id']}/invoice")
    wp = api.post("/deliveries", {"type": "RC", "rret": "WP", "customer": "CUS", "loc_id": api.W1,
                                  "lines": [{"orl": orl, "qty": 1}]})
    assert len(wp["credits"]) == 1 and wp["credits"][0]["total_net"] == 15.0
    so = api.get(f"/sales/{so['id']}")
    assert so["lines"][0]["qty_open"] == 0                                      # not owed again
    api.post("/parts", {"sku": "P500", "name": "No supplier yet", "uni": "u"})
    assert "type the price" in api.fails("POST", f"/sales/{so['id']}/lines", {"sku": "P500", "qty": 1})
    so = api.post(f"/sales/{so['id']}/lines", {"sku": "P200", "qty": 1})         # the right part
    assert so["stat"] in ("PARTIAL", "CONFIRMED")


def test_refund_before_invoice_just_invoices_less(api):
    so = so_with(api, "CUS", [{"sku": "P100", "qty": 2}])
    orl = so["lines"][0]["id"]
    deliver(api, "CUS", orl, 2)
    rf = api.post("/deliveries", {"type": "RC", "rret": "RF", "customer": "CUS", "loc_id": api.W1,
                                  "lines": [{"orl": orl, "qty": 1}]})
    assert rf["credits"] == []
    inv = api.post(f"/sales/{so['id']}/invoice")
    assert [l["qty"] for l in inv["lines"]] == [1.0]
    assert "only 1 delivered" in api.fails("POST", "/deliveries", {
        "type": "RC", "rret": "RF", "customer": "CUS", "loc_id": api.W1, "lines": [{"orl": orl, "qty": 5}]})


def test_real_costs_correct_margin_already_sold(api):
    """Received at the estimated coefficient, part of it sold, then the real
    freight arrives lower: stock on hand and the delivery margin are both corrected."""
    api.post("/parts", {"sku": "P400", "name": "Gasket", "uni": "u"})
    api.post("/parts/P400/suppliers", {"supplier": "SUP", "price": 10, "cur": "EUR", "fdef": 1})
    pid = api.post("/purchase-orders/from-reorder", {"lines": [
        {"sku": "P400", "loc_id": api.W1, "qty": 10, "supplier": "SUP"}]})["created"][0]
    api.post(f"/purchase-orders/{pid}/action", {"action": "send"})
    orl = [l for l in api.get(f"/receipts/open-lines?supplier=SUP&loc_id={api.W1}&type=RS")["lines"]
           if l["sku"] == "P400"][0]["orl"]
    api.post("/receipts", {"supplier": "SUP", "loc_id": api.W1, "lines": [{"orl": orl, "qty": 10}]})
    so = so_with(api, "CUS", [{"sku": "P400", "qty": 4, "price": 20}])
    dl = deliver(api, "CUS", so["lines"][0]["id"], 4)
    assert dl["total_cost"] == 48.0                                              # 4 x 12.00 estimated
    mvl = [l for l in api.get("/invoices/pending?supplier=SUP&type=SI")["lines"] if l["sku"] == "P400"][0]["mvl"]
    inv_post(api, {"type": "CI", "trd": "CAR", "ref": "F-2", "cur": "EUR", "amt": 10,
                           "lines": [{"amt": 10, "ctype": "FR"}], "alloc": [{"mvl": mvl, "amt": 10}]})
    dl = api.get(f"/deliveries/{dl['id']}")
    assert dl["total_cost"] == 44.0                                              # 4 x 11.00 real
    stock = [s for s in api.get("/stock/P400") if s["loc_id"] == api.W1][0]
    assert abs(stock["val"] - 11.0) < 1e-4


def test_movements_history_and_numbers(api):
    h = api.get("/parts/P100/movements")
    assert h and all(m["num"] for m in h)


# ─────────────────────────── purchase order: fee and text lines ───────────────────────────

def test_po_fee_and_text_lines(api):
    api.patch("/third-parties/SUP", {"minv": 100})
    pid = api.post("/purchase-orders/from-reorder", {"lines": [
        {"sku": "P200", "loc_id": api.W1, "qty": 5, "supplier": "SUP"}]})["created"][0]
    po = api.post(f"/purchase-orders/{pid}/lines", {"ltyp": "F", "fee": "TR", "price": 60})
    po = api.post(f"/purchase-orders/{pid}/lines", {"ltyp": "T", "txt": "Deliver before noon"})
    assert po["total_goods"] == 50.0 and po["total_fees"] == 60.0 and po["total"] == 110.0
    assert po["fmin"] == 1                                    # fees do not count for the minimum
    assert "minimum" in api.fails("POST", f"/purchase-orders/{pid}/action", {"action": "send"})
    po = api.patch(f"/purchase-orders/{pid}/lines/2", {"price": 45})
    assert po["total_fees"] == 45.0
    code, html = api.print_page(f"/print/po/{pid}")
    assert code == 200 and "Deliver before noon" in html and "CHECK COPY" in html
    api.post(f"/purchase-orders/{pid}/action", {"action": "send", "override": True, "note": "urgent"})
    assert "can no longer change" in api.fails("PATCH", f"/purchase-orders/{pid}/lines/2", {"price": 1})
    # Only the part line is receivable.
    ol = api.get(f"/receipts/open-lines?supplier=SUP&loc_id={api.W1}&type=RS")["lines"]
    assert [l for l in ol if l["po"] == pid] and all(l["sku"] for l in ol)
    api.patch("/third-parties/SUP", {"clear": ["minv"]})


# ─────────────────────────── credit control ───────────────────────────

def test_customer_traffic_light_blocks_and_warns(api):
    api.post("/third-parties", {"code": "RED", "name": "Slow payer", "role": "C"})
    so = so_with(api, "RED", [{"sku": "P100", "qty": 1}])
    assert "reason" in api.fails("PUT", "/third-parties/RED/status", {"cst": "R"})
    s = api.put("/third-parties/RED/status", {"cst": "R", "reason": "3 invoices overdue"})
    assert s["cst"] == "R" and s["cstu_code"] == "ADMIN"
    assert "blocked" in api.fails("POST", "/deliveries", {"customer": "RED", "loc_id": api.W1,
                                                          "lines": [{"orl": so["lines"][0]["id"], "qty": 1}]})
    assert "blocked" in api.fails("POST", "/sales", {"type": "SO", "customer": "RED", "loc_id": api.W1})
    q = api.post("/sales", {"type": "QO", "customer": "RED", "loc_id": api.W1})   # quotes still allowed
    assert q["credit"]["cst"] == "R"
    api.put("/third-parties/RED/status", {"cst": "O", "reason": "paid part of it"})
    deliver(api, "RED", so["lines"][0]["id"], 1)                                 # orange: allowed
    assert api.get("/customers/RED/credit")["cst"] == "O"


def test_paid_tick_owed_report_and_export(api):
    api.post("/third-parties", {"code": "PAY", "name": "Payer", "role": "C"})
    so = so_with(api, "PAY", [{"sku": "P100", "qty": 2}])
    deliver(api, "PAY", so["lines"][0]["id"], 2)
    inv = api.post(f"/sales/{so['id']}/invoice")                                  # 2 x 15 = 30 + 23% = 36.90
    rep = {c["code"]: c for c in api.get("/receivables")["customers"]}
    assert rep["PAY"]["owed"] == 36.90 and rep["PAY"]["n_open"] == 1
    p = api.post(f"/invoices/{inv['id']}/paid", {"paid": True, "pref": "BANK-123"})
    assert p["fpay"] == 1 and p["pref"] == "BANK-123" and p["dpay"]
    assert "PAY" not in {c["code"] for c in api.get("/receivables")["customers"]}
    assert all(i["fpay"] == 0 for i in api.get("/customer-invoices?paid=0"))
    r = api.c.get("/api/invoice-export", params={"side": "customer", "token": api.h["x-token"]})
    assert r.status_code == 200 and inv["num"] in r.text and "BANK-123" in r.text
    api.post(f"/invoices/{inv['id']}/paid", {"paid": False})
    assert api.get("/customers/PAY/credit")["owed"] == 36.90


# ─────────────────────────── reorder and customer orders ───────────────────────────

def _reorder(api, sku):
    return [r for r in api.get(f"/reorder?scope={api.W1}") if r["sku"] == sku]


def test_reorder_brings_customer_orders_without_rule(api):
    """A part with no rule, ordered by a customer and not in stock, comes up
    for what is missing, and its PO line carries the customer's need date."""
    api.post("/parts", {"sku": "P600", "name": "Special seal", "uni": "u"})
    api.post("/parts/P600/suppliers", {"supplier": "SUP", "price": 10, "cur": "EUR", "fdef": 1})
    assert _reorder(api, "P600") == []
    so_with(api, "CUS", [{"sku": "P600", "qty": 3, "dneed": "2030-01-15"}])
    [r] = _reorder(api, "P600")
    assert r["source"] == "SO" and r["qty_proposed"] == 3 and r["qres"] == 3 and r["dneed"] == "2030-01-15"
    assert api.get("/parts/P600/so-lines")[0]["qty_open"] == 3
    po = api.post("/purchase-orders/from-reorder", {"lines": [
        {"sku": "P600", "loc_id": api.W1, "qty": 3, "supplier": "SUP", "dneed": r["dneed"]}]})
    line = api.get(f"/purchase-orders/{po['created'][0]}")["lines"][0]
    assert line["dneed"] == "2030-01-15"
    assert _reorder(api, "P600") == []                      # covered by the draft PO now


def test_reorder_rule_counts_customer_orders(api):
    """12 in stock, MIN 5 / MAX 20, 10 promised to a customer: 2 are really
    left, so the rule fires now and orders up to 20 -> 18."""
    api.post("/parts", {"sku": "P700", "name": "Pump", "uni": "u"})
    api.post("/parts/P700/suppliers", {"supplier": "SUP", "price": 10, "cur": "EUR", "fdef": 1})
    api.post("/movements", {"type": "AI", "loc_id": api.W1, "note": "opening", "lines": [
        {"sku": "P700", "qty": 12, "val": 10}]})
    api.put(f"/parts/P700/rules/{api.W1}", {"res": 31, "par1": 5, "par2": 20})
    assert _reorder(api, "P700") == []
    so_with(api, "CUS", [{"sku": "P700", "qty": 10}])
    [r] = _reorder(api, "P700")
    assert r["source"] == "RULE" and r["qty_proposed"] == 18 and r["qty_after_order"] == 20
    assert "orders to serve" in r["reason"]


# ─────────────────────────── stock status and goods in transit ───────────────────────────

def test_stock_status_change_and_write_off(api):
    """Stock set apart (quarantine) is not sold, not available, not counted by
    the reorder; it keeps its value and can be scrapped from that status."""
    api.post("/parts", {"sku": "P900", "name": "Valve", "uni": "u"})
    api.post("/movements", {"type": "AI", "loc_id": api.W1, "note": "opening", "lines": [
        {"sku": "P900", "qty": 10, "val": 4}]})
    tr = api.post("/movements", {"type": "TR", "loc_id": api.W1, "dest_id": api.W1, "note": "to check",
                                 "lines": [{"sku": "P900", "qty": 4, "sts": "OK", "sts2": "QT"}]})
    assert tr["lines"][0]["sts2"] == "QT"
    a = avail(api, "P900", api.W1)
    assert a["onhand"] == 6 and a["held"] == 4
    so = so_with(api, "CUS", [{"sku": "P900", "qty": 8, "price": 9}])
    assert "only 6" in api.fails("POST", "/deliveries", {"customer": "CUS", "loc_id": api.W1,
                                                        "lines": [{"orl": so["lines"][0]["id"], "qty": 8}]})
    api.post("/movements", {"type": "AO", "loc_id": api.W1, "note": "scrapped after check",
                            "lines": [{"sku": "P900", "qty": 1, "sts": "QT"}]})
    assert avail(api, "P900", api.W1)["held"] == 3
    stock = [s for s in api.get("/stock/P900") if s["loc_id"] == api.W1]
    assert all(abs(s["val"] - 4) < 1e-6 for s in stock)                    # value pool unchanged
    assert "in transit comes only" in api.fails("POST", "/movements", {
        "type": "AI", "loc_id": api.W1, "note": "x", "lines": [{"sku": "P900", "qty": 1, "sts": "IT"}]})


def test_supplier_invoice_before_goods_transit_and_arrival(api):
    """China case: the invoice comes first, the goods go In transit (valued,
    not usable), freight can be put on them at sea, then they arrive."""
    api.post("/parts", {"sku": "P950", "name": "Motor", "uni": "u"})
    api.post("/parts/P950/suppliers", {"supplier": "SUP", "price": 10, "cur": "EUR", "fdef": 1})
    po = api.post("/purchase-orders/from-reorder", {"lines": [
        {"sku": "P950", "loc_id": api.W1, "qty": 10, "supplier": "SUP"}]})
    pid = po["created"][0]
    api.post(f"/purchase-orders/{pid}/action", {"action": "send"})
    [pl] = [l for l in api.get("/invoices/po-lines?supplier=SUP")["lines"] if l["sku"] == "P950"]
    assert "arrival" in api.fails("POST", "/invoices", {"type": "SI", "trd": "SUP", "ref": "CN-88", "advance": True,
                                                        "lines": [{"orl": pl["orl"], "qty": 10, "price": 10}]})
    inv = inv_post(api, {"type": "SI", "trd": "SUP", "ref": "CN-88", "advance": True, "eta": "2030-03-01",
                                 "amt": 100, "lines": [{"orl": pl["orl"], "qty": 10, "price": 10}]})
    rs_num = inv["lines"][0]["doc_num"]
    assert rs_num.startswith("RS")
    a = avail(api, "P950", api.W1)
    assert a["onhand"] == 0 and a["transit"] == 10 and a["onorder"] == 0
    line = [l for l in api.get(f"/purchase-orders/{pid}")["lines"] if l["sku"] == "P950"][0]
    assert line["qty_transit"] == 10 and line["dexp"] == "2030-03-01"
    assert all(l["sku"] != "P950" for l in api.get("/invoices/pending?supplier=SUP&type=SI")["lines"])
    # Nothing to receive a second time: the PO line is covered.
    ol = api.get(f"/receipts/open-lines?supplier=SUP&loc_id={api.W1}&type=RS")["lines"]
    assert all(l["sku"] != "P950" for l in ol)
    # The reorder sees it coming.
    api.put(f"/parts/P950/rules/{api.W1}", {"res": 31, "par1": 5, "par2": 20})
    assert _reorder(api, "P950") == []
    # Freight while at sea: 10 of real costs for 20 estimated -> value 11, not 12.
    mvl = [c for c in api.get("/invoices/allocation-candidates?supplier=SUP") if c["sku"] == "P950"][0]["mvl"]
    inv_post(api, {"type": "CI", "trd": "CAR", "ref": "F-SEA", "cur": "EUR", "amt": 10,
                           "lines": [{"amt": 10, "ctype": "FR"}], "alloc": [{"mvl": mvl, "amt": 10}]})
    stock = [s for s in api.get("/stock/P950") if s["loc_id"] == api.W1][0]
    assert abs(stock["val"] - 11.0) < 1e-4
    # Arrival: 8 now, 2 still on the way.
    rs = [r for r in api.get("/receipts?supplier=SUP&type=RS") if r["num"] == rs_num][0]
    assert rs["transit_left"] == 10 and rs["deta"] == "2030-03-01"
    got = api.post(f"/receipts/{rs['id']}/arrive", {"lines": [{"line": 1, "qty": 8, "bin": "A1"}]})
    assert got["transit_left"] == 2 and got["arrival"].startswith("TR")
    assert "only 2" in api.fails("POST", f"/receipts/{rs['id']}/arrive", {"lines": [{"line": 1, "qty": 3}]})
    assert "credit the invoice" in api.fails("POST", f"/receipts/{rs['id']}/lines/1/cancel")
    a = avail(api, "P950", api.W1)
    assert a["onhand"] == 8 and a["transit"] == 2
    stock = [s for s in api.get("/stock/P950") if s["loc_id"] == api.W1]
    assert all(abs(s["val"] - 11.0) < 1e-4 for s in stock)                 # same value, now on the shelf


def test_damaged_return_goes_back_to_supplier_from_status(api):
    so = so_with(api, "CUS", [{"sku": "P100", "qty": 1}])
    orl = so["lines"][0]["id"]
    deliver(api, "CUS", orl, 1)
    before = avail(api, "P100", api.W1)["damaged"]
    api.post("/deliveries", {"type": "RC", "rret": "EX", "customer": "CUS", "loc_id": api.W1,
                             "lines": [{"orl": orl, "qty": 1}]})
    assert avail(api, "P100", api.W1)["damaged"] == before + 1
    api.post("/movements", {"type": "AO", "loc_id": api.W1, "note": "scrapped",
                            "lines": [{"sku": "P100", "qty": 1, "sts": "DM"}]})
    assert avail(api, "P100", api.W1)["damaged"] == before


def test_dashboard_tiles(api):
    d = api.get("/dashboard")
    keys = {t["key"] for t in d["tiles"]}
    assert {"po_draft", "transit", "reorder", "to_deliver", "to_invoice", "overdue", "apart"} <= keys
    assert any(t["key"] == "transit" and t["count"] >= 1 for t in d["tiles"])   # P950: 2 still on the way
    assert any(k["label"].startswith("Sold this month") for k in d["kpis"])
    assert api.get(f"/dashboard?loc_id={api.W2}")["tiles"]


# ─────────────────────────── stock counts ───────────────────────────

def _stock(api, sku, loc, bin_=None):
    return sum(s["qty"] for s in api.get(f"/stock/{sku}") if s["loc_id"] == loc and (bin_ is None or s["bin"] == bin_))


def _line(count, sku, bin_):
    return [l for l in count["lines"] if l["sku"] == sku and l["bin"] == bin_][0]


def test_movements_carry_date_and_time(api):
    m = api.post("/movements", {"type": "AI", "loc_id": api.W1, "note": "time check",
                                "lines": [{"sku": "P200", "qty": 1, "bin": "T1"}]})
    import sqlite3, os
    c = sqlite3.connect(os.environ["SM_DB"])
    dcre = c.execute("SELECT dcre FROM mvh WHERE id = ?", (m["id"],)).fetchone()[0]
    assert dcre and len(dcre) == 19 and dcre[10] == " "      # 'YYYY-MM-DD HH:MM:SS'


def test_quick_count_wrong_bin_becomes_a_transfer(api):
    api.post("/parts", {"sku": "C100", "name": "Count part", "uni": "u"})
    api.post("/movements", {"type": "AI", "loc_id": api.W1, "note": "setup", "lines": [
        {"sku": "C100", "qty": 20, "val": 5, "bin": "CA1"}, {"sku": "C100", "qty": 10, "val": 5, "bin": "CB1"}]})
    cnt = api.post("/counts", {"type": "Q", "loc_ids": [api.W1], "bins": ["CA1", "CB1"], "tolp": 5, "tolv": 50})
    assert cnt["num"].startswith("IC") and cnt["stat"] == "OPEN"
    a1, b1 = _line(cnt, "C100", "CA1"), _line(cnt, "C100", "CB1")
    assert (a1["bqty"], b1["bqty"]) == (20, 10)
    # 2 short in A1, 2 over in B1: over 5 % -> recount, and flagged as a likely wrong bin
    a1 = api.patch(f"/counts/{cnt['id']}/lines/{a1['id']}", {"cqt1": 18})
    b1 = api.patch(f"/counts/{cnt['id']}/lines/{b1['id']}", {"cqt1": 12})
    assert a1["frecount"] and b1["frecount"] and b1["fwb"]
    assert "recount" in api.fails("POST", f"/counts/{cnt['id']}/action", {"action": "post"})
    api.patch(f"/counts/{cnt['id']}/lines/{a1['id']}", {"cqt2": 18, "rsn": "WB"})
    api.patch(f"/counts/{cnt['id']}/lines/{b1['id']}", {"cqt2": 12, "rsn": "WB"})
    done = api.post(f"/counts/{cnt['id']}/action", {"action": "post"})
    assert done["stat"] == "POSTED"
    assert _stock(api, "C100", api.W1, "CA1") == 18 and _stock(api, "C100", api.W1, "CB1") == 12
    mv = [m for m in api.get("/movements?limit=5") if m["note"] == f"Stock count {cnt['num']}"]
    assert [m["type"] for m in mv] == ["TR"]                    # a transfer, not an in + an out
    stock = [s for s in api.get("/stock/C100") if s["loc_id"] == api.W1][0]
    assert abs(stock["val"] - 5) < 1e-6                        # the average cost does not move
    assert "posted" in api.fails("PATCH", f"/counts/{cnt['id']}/lines/{a1['id']}", {"cqt1": 1})


def test_count_no_freeze_moved_flag_and_refresh(api):
    api.post("/parts", {"sku": "C200", "name": "Busy part", "uni": "u"})
    api.post("/movements", {"type": "AI", "loc_id": api.W1, "note": "setup",
                            "lines": [{"sku": "C200", "qty": 10, "val": 3, "bin": "M1"}]})
    cnt = api.post("/counts", {"type": "Q", "loc_ids": [api.W1], "skus": ["C200"]})
    l = _line(cnt, "C200", "M1")
    assert l["moved"] == []
    import time; time.sleep(1.1)                                # movements carry the time to the second
    api.post("/movements", {"type": "AO", "loc_id": api.W1, "note": "picked during the count",
                            "lines": [{"sku": "C200", "qty": 4, "bin": "M1"}]})
    l = _line(api.get(f"/counts/{cnt['id']}"), "C200", "M1")
    assert l["moved"] and l["moved"][0]["qty"] == -4 and l["bqty"] == 10
    # Counted after the pick: take the book again, now
    time.sleep(1.1)
    l = api.post(f"/counts/{cnt['id']}/lines/{l['id']}/refresh")
    assert l["bqty"] == 6 and l["moved"] == []
    api.patch(f"/counts/{cnt['id']}/lines/{l['id']}", {"cqt1": 6})
    assert api.post(f"/counts/{cnt['id']}/action", {"action": "post"})["stat"] == "POSTED"
    assert _stock(api, "C200", api.W1) == 6


def test_count_shortage_found_part_and_legal_fill(api):
    api.post("/parts", {"sku": "C300", "name": "Lost part", "uni": "u"})
    api.post("/parts", {"sku": "C400", "name": "Found part", "uni": "u"})
    api.post("/movements", {"type": "AI", "loc_id": api.W2, "note": "setup",
                            "lines": [{"sku": "C300", "qty": 5, "val": 8, "bin": "Z1"}]})
    # Legal count of the whole Belfast warehouse, blind, 2 lines per sheet
    cnt = api.post("/counts", {"type": "L", "loc_ids": [api.W2], "split": "N", "nlines": 2, "fbook": False})
    assert "no bin or part filter" in api.fails("POST", "/counts", {"type": "L", "loc_ids": [api.W2], "bins": ["Z1"]})
    code, page = api.print_page(f"/print/count/{cnt['id']}")
    assert code == 200 and "Count sheet" in page and "Blind count" in page and ">Book<" not in page
    # Fill everything with the book qty (level 9, testing), then the real differences
    cnt = api.post(f"/counts/{cnt['id']}/action", {"action": "fill"})
    assert cnt["totals"]["done"] == cnt["totals"]["lines"]
    l = _line(cnt, "C300", "Z1")
    api.patch(f"/counts/{cnt['id']}/lines/{l['id']}", {"cqt1": 4})
    api.patch(f"/counts/{cnt['id']}/lines/{l['id']}", {"cqt2": 4})
    assert "needs a reason" in api.fails("POST", f"/counts/{cnt['id']}/action", {"action": "post"})
    api.patch(f"/counts/{cnt['id']}/lines/{l['id']}", {"rsn": "LS"})
    # A part found on the shelf that the system did not know, with no cost yet
    f = api.post(f"/counts/{cnt['id']}/sheets/1/lines", {"sku": "C400", "qty": 3, "bin": "Z2"})
    assert f["fadd"] == 1 and f["bqty"] == 0 and f["var"] == 3
    api.patch(f"/counts/{cnt['id']}/lines/{f['id']}", {"cqt2": 3, "rsn": "FD"})
    assert "unit cost" in api.fails("POST", f"/counts/{cnt['id']}/action", {"action": "post"})
    api.patch(f"/counts/{cnt['id']}/lines/{f['id']}", {"val": 7})
    done = api.post(f"/counts/{cnt['id']}/action", {"action": "post"})
    assert done["stat"] == "POSTED"
    assert _stock(api, "C300", api.W2) == 4 and _stock(api, "C400", api.W2, "Z2") == 3
    types = sorted(m["type"] for m in api.get("/movements?limit=10") if m["note"] == f"Stock count {cnt['num']}")
    assert types == ["AI", "AO"]
    cov = api.get("/counts/coverage")
    assert any(r["loc_id"] == api.W2 and r["ncounted"] > 0 for r in cov["rows"])


def test_count_settings(api):
    s = api.put("/settings", {"cnt_post": 2, "cnt_sts": ["OK", "DM"], "cnt_tolp": "", "cnt_tolv": "100"})
    assert s["cnt.post"] == "2" and s["cnt.sts"] == "OK,DM" and s["cnt.tolp"] == ""
    assert "level 2 or level 3" in api.fails("PUT", "/settings", {"cnt_post": 5})
    api.put("/settings", {"cnt_post": 3, "cnt_sts": ["OK", "DM", "QT", "BL"], "cnt_tolp": "5", "cnt_tolv": "50"})


def test_count_lines_at_zero(api):
    api.post("/parts", {"sku": "C500", "name": "Emptied part", "uni": "u"})
    api.post("/parts", {"sku": "C600", "name": "Never stocked", "uni": "u"})
    api.post("/movements", {"type": "AI", "loc_id": api.W1, "note": "setup", "lines": [
        {"sku": "C500", "qty": 5, "val": 2, "bin": "E1"}, {"sku": "C500", "qty": 3, "val": 2, "bin": "E2"}]})
    api.post("/movements", {"type": "AO", "loc_id": api.W1, "note": "setup", "lines": [{"sku": "C500", "qty": 3, "bin": "E2"}]})
    # With lines at 0: the emptied bin, and the part in every location picked
    c = api.post("/counts", {"type": "Q", "loc_ids": [api.W1, api.W2], "skus": ["C500", "C600"], "fzero": True})
    got = sorted((l["loc"], l["sku"], l["bin"] or "") for l in c["lines"])
    assert got == sorted([(api.W1, "C500", "E1"), (api.W1, "C500", "E2"), (api.W2, "C500", ""),
                          (api.W1, "C600", ""), (api.W2, "C600", "")])
    api.post(f"/counts/{c['id']}/action", {"action": "cancel"})
    # Without: only stock, but a part asked for never disappears (one empty line, first location)
    c = api.post("/counts", {"type": "Q", "loc_ids": [api.W1, api.W2], "skus": ["C500", "C600"], "fzero": False})
    got = sorted((l["loc"], l["sku"], l["bin"] or "") for l in c["lines"])
    assert got == sorted([(api.W1, "C500", "E1"), (api.W1, "C600", "")])
    assert "lines at 0" not in (c["flt"] or "")
    api.post(f"/counts/{c['id']}/action", {"action": "cancel"})


# ─────────────────────────── units of measure ───────────────────────────

def test_purchase_unit_box(api):
    api.post("/parts", {"sku": "U100", "name": "Spark plug", "uni": "u"})
    # A pack needs its size; the stock unit itself is no purchase unit at all
    assert "factor" in api.fails("POST", "/parts/U100/suppliers", {"supplier": "SUP", "price": 24, "cur": "EUR",
                                                                   "puni": "BOX"})
    s = api.post("/parts/U100/suppliers", {"supplier": "SUP", "price": 24, "cur": "EUR", "puni": "box", "pfac": 12})[0]
    assert s["puni"] == "BOX" and s["pfac"] == 12 and s["pack"] == "BOX of 12 u"
    assert abs(s["price_su"] - 2) < 1e-9 and abs(s["landed"] - 2.4) < 1e-9        # per piece, x coefficient 1.2
    # Sales price base = supplier price per piece
    p = api.get(f"/pricing/price?sku=U100&loc_id={api.W1}")
    assert abs(p["price"] - 3.0) < 1e-6                                           # 2.00 x 1.5

    po = api.post("/purchase-orders", {"supplier": "SUP", "own": "OWN"})
    po = api.post(f"/purchase-orders/{po['id']}/lines", {"sku": "U100", "loc_id": api.W1, "qty": 30})
    l = [x for x in po["lines"] if x["sku"] == "U100"][0]
    assert l["qty"] == 36 and l["pqty"] == 3 and l["puni"] == "BOX"              # whole boxes
    assert abs(l["pprc"] - 24) < 1e-9 and abs(l["amt"] - 72) < 1e-9
    po = api.patch(f"/purchase-orders/{po['id']}/lines/{l['line']}", {"pqty": 2, "pprc": 22.8})
    l = [x for x in po["lines"] if x["sku"] == "U100"][0]
    assert l["qty"] == 24 and abs(l["price"] - 1.9) < 1e-9 and abs(l["amt"] - 45.6) < 1e-9
    code, page = api.print_page(f"/print/po/{po['id']}")
    assert "2 BOX" in page and "/ BOX" in page

    # The box size changes later: the PO line keeps the one it was made with
    api.patch("/parts/U100/suppliers/SUP", {"pfac": 10})
    l = [x for x in api.get(f"/purchase-orders/{po['id']}")["lines"] if x["sku"] == "U100"][0]
    assert l["pfac"] == 12 and l["qty"] == 24

    api.post(f"/purchase-orders/{po['id']}/action", {"action": "send"})
    ol = api.get(f"/receipts/open-lines?supplier=SUP&loc_id={api.W1}&type=RS")["lines"]
    r = [x for x in ol if x["sku"] == "U100"][0]
    assert r["puni"] == "BOX" and r["pfac"] == 12
    api.post("/receipts", {"supplier": "SUP", "loc_id": api.W1, "lines": [{"orl": r["orl"], "qty": 24}]})
    stock = [x for x in api.get("/stock/U100") if x["loc_id"] == api.W1][0]
    assert stock["qty"] == 24 and abs(stock["val"] - 1.9 * 1.2) < 1e-6          # per piece, landed

    # Once stock has moved, the stock unit is fixed
    assert "cannot change" in api.fails("PATCH", "/parts/U100", {"uni": "kg"})


def test_purchase_unit_standard_conversion(api):
    # Stocked in grams, bought by the kilo: the factor is the truth, not typed
    api.post("/parts", {"sku": "U200", "name": "Grease", "uni": "g"})
    s = api.post("/parts/U200/suppliers", {"supplier": "SUP", "price": 8, "cur": "EUR", "puni": "kg", "pfac": 5})[0]
    assert s["pfac"] == 1000 and s["fauto"] == 1 and abs(s["price_su"] - 0.008) < 1e-12
    po = api.post("/purchase-orders", {"supplier": "SUP", "own": "OWN"})
    po = api.post(f"/purchase-orders/{po['id']}/lines", {"sku": "U200", "loc_id": api.W1, "pqty": 2.5})
    l = [x for x in po["lines"] if x["sku"] == "U200"][0]
    assert l["qty"] == 2500 and abs(l["amt"] - 20) < 1e-9                          # 2.5 kg, not forced to whole kg
    units = {u["code"]: u for u in api.get("/units")}
    assert units["kg"]["dim"] == "W" and units["BOX"]["dim"] is None


def test_changing_purchase_unit_converts_price_and_quantities(api):
    api.post("/parts", {"sku": "U300", "name": "Filter", "uni": "u"})
    api.post("/parts/U300/suppliers", {"supplier": "SUP", "price": 16.25, "cur": "EUR", "moq": 6, "mult": 2})
    s = api.patch("/parts/U300/suppliers/SUP", {"puni": "BOX", "pfac": 12})[0]
    assert abs(s["price"] - 195) < 1e-9 and abs(s["price_su"] - 16.25) < 1e-9     # same price per piece
    assert s["moq"] == 1 and s["mult"] is None                                     # 6 u = half a box -> 1 box
    s = api.patch("/parts/U300/suppliers/SUP", {"clear": ["puni"]})[0]
    assert s["puni"] is None and abs(s["price"] - 16.25) < 1e-9 and s["moq"] == 12


def test_supplier_invoice_shows_the_purchase_unit(api):
    api.post("/parts", {"sku": "U400", "name": "Bulb", "uni": "u"})
    api.post("/parts/U400/suppliers", {"supplier": "SUP", "price": 60, "cur": "EUR", "puni": "BOX", "pfac": 12})
    po = api.post("/purchase-orders", {"supplier": "SUP", "own": "OWN"})
    api.post(f"/purchase-orders/{po['id']}/lines", {"sku": "U400", "loc_id": api.W1, "pqty": 4})
    api.post(f"/purchase-orders/{po['id']}/action", {"action": "send"})
    ol = [x for x in api.get(f"/receipts/open-lines?supplier=SUP&loc_id={api.W1}&type=RS")["lines"] if x["sku"] == "U400"][0]
    api.post("/receipts", {"supplier": "SUP", "loc_id": api.W1, "lines": [{"orl": ol["orl"], "qty": 48}]})
    pend = [x for x in api.get("/invoices/pending?supplier=SUP&type=SI")["lines"] if x["sku"] == "U400"][0]
    assert pend["puni"] == "BOX" and pend["pfac"] == 12 and pend["qty"] == 48 and abs(pend["amt"] - 240) < 1e-9
    inv = inv_post(api, {"type": "SI", "trd": "SUP", "ref": "S-U400", "cur": "EUR", "amt": 240,
                                 "lines": [{"mvl": pend["mvl"], "qty": 48, "price": pend["price"]}]})
    l = [x for x in api.get(f"/invoices/{inv['id']}")["lines"] if x["sku"] == "U400"][0]
    assert l["puni"] == "BOX" and l["pfac"] == 12 and l["uni"] == "u"


def test_kg_keeps_three_decimals(api):
    # kg allows 3 decimals (to the gram): nothing may be cut to 2 on the way
    api.post("/parts", {"sku": "K100", "name": "Copper wire", "uni": "kg"})
    api.post("/parts/K100/suppliers", {"supplier": "SUP", "price": 10, "cur": "EUR", "fdef": 1})
    po = api.post("/purchase-orders", {"supplier": "SUP", "own": "OWN"})
    po = api.post(f"/purchase-orders/{po['id']}/lines", {"sku": "K100", "loc_id": api.W1, "qty": 1.125})
    assert [x for x in po["lines"] if x["sku"] == "K100"][0]["qty"] == 1.125
    api.post("/movements", {"type": "AI", "loc_id": api.W1, "note": "kg", "lines": [{"sku": "K100", "qty": 5.555, "val": 3}]})
    assert [x for x in api.get("/stock/K100") if x["loc_id"] == api.W1][0]["qty"] == 5.555
    so = api.post("/sales", {"customer": "CUS", "loc_id": api.W1})
    so = api.post(f"/sales/{so['id']}/lines", {"sku": "K100", "qty": 0.125})
    assert [x for x in so["lines"] if x["sku"] == "K100"][0]["qty"] == 0.125
    # A 4th decimal is refused, not rounded
    assert "decimals" in api.fails("POST", "/movements", {"type": "AI", "loc_id": api.W1, "note": "kg",
                                                          "lines": [{"sku": "K100", "qty": 1.0005, "val": 3}]})
    # A unit cannot be given more decimals than the software keeps
    assert "0 to 3" in api.fails("PATCH", "/codes/par.uni/kg", {"num": 4})


def test_stock_unit_locked_by_an_open_order(api):
    # No movement yet, but a PO in boxes of 12 u: switching u -> kg would turn it into boxes of 12 kg
    api.post("/parts", {"sku": "L100", "name": "Bolt", "uni": "u"})
    api.post("/parts/L100/suppliers", {"supplier": "SUP", "price": 24, "cur": "EUR", "puni": "BOX", "pfac": 12, "fdef": 1})
    po = api.post("/purchase-orders", {"supplier": "SUP", "own": "OWN"})
    api.post(f"/purchase-orders/{po['id']}/lines", {"sku": "L100", "loc_id": api.W1, "pqty": 2})
    assert "cannot change" in api.fails("PATCH", "/parts/L100", {"uni": "kg"})
    # A part on no document at all can still change unit
    api.post("/parts", {"sku": "L200", "name": "Washer", "uni": "u"})
    assert api.patch("/parts/L200", {"uni": "kg"})["unit"] == "kg"


# ─────────────────────────── change log ───────────────────────────

def _log(api, **flt):
    q = "&".join(f"{k}={v}" for k, v in flt.items())
    return api.get(f"/log?{q}")["lines"]


def test_log_part_and_supplier_changes(api):
    api.post("/parts", {"sku": "A100", "name": "Filter", "uni": "u"})
    created = _log(api, sku="A100")
    assert created[0]["act"] == "C" and created[0]["fld"] == "*" and "name=Filter" in created[0]["new"]
    api.patch("/parts/A100", {"name": "Oil filter", "ctg": "FILT"})
    l = {x["fld"]: x for x in _log(api, tbl="par", rec="A100") if x["act"] == "U"}
    assert l["name"]["old"] == "Filter" and l["name"]["new"] == "Oil filter" and l["name"]["lab"] == "Name"
    assert l["ctg"]["old"] is None and l["ctg"]["new"] == "FILT"
    assert l["name"]["usr"] == "ADMIN" and l["name"]["dcre"]
    # Saving the same value again writes nothing
    n = len(_log(api, sku="A100"))
    api.patch("/parts/A100", {"name": "Oil filter"})
    assert len(_log(api, sku="A100")) == n
    # Supplier price (price table): a change is a new dated line, the old one is closed the day
    # before and kept; the record names the part and the supplier, the id is shown as its code
    api.post("/parts/A100/suppliers", {"supplier": "SUP", "price": 10, "cur": "EUR"})
    api.patch("/parts/A100/suppliers/SUP", {"price": 11.5})
    from datetime import date, timedelta
    lines = _log(api, tbl="prc", rec="A100 purchase price / SUP*")
    closed = [x for x in lines if x["fld"] == "dto"][0]
    assert closed["old"] is None and closed["new"] == (date.today() - timedelta(days=1)).isoformat()
    made = [x for x in lines if x["act"] == "C" and "price=11.5" in (x["new"] or "")][0]
    assert made["tpy"] == "SUP" and made["sku"] == "A100"
    hist = api.get("/parts/A100/prices")
    assert [(h["price"], h["current"]) for h in hist if h["side"] == "P"] == [(11.5, True), (10, False)]
    assert api.get("/parts/A100/suppliers")[0]["price"] == 11.5
    # Wildcards, and the History tab of the third party
    assert any(x["rec"].startswith("A100 purchase price / SUP") for x in _log(api, rec="A1*"))
    assert any(x["rec"].startswith("A100 purchase price / SUP") for x in _log(api, tpy="SUP"))
    # A part deleted: one line with what it was
    api.post("/parts", {"sku": "A199", "name": "Typo part", "uni": "u"})
    api.delete("/parts/A199")
    d = [x for x in _log(api, tbl="par", rec="A199") if x["act"] == "D"][0]
    assert "name=Typo part" in d["old"] and d["new"] is None


def test_log_purchase_order_line_and_status(api):
    api.post("/parts", {"sku": "A200", "name": "Hose", "uni": "u"})
    api.post("/parts/A200/suppliers", {"supplier": "SUP", "price": 5, "cur": "EUR", "fdef": 1})
    po = api.post("/purchase-orders", {"supplier": "SUP", "own": "OWN"})
    po = api.post(f"/purchase-orders/{po['id']}/lines", {"sku": "A200", "loc_id": api.W1, "qty": 10})
    num = po["num"]
    api.patch(f"/purchase-orders/{po['id']}/lines/1", {"qty": 12})
    q = [x for x in _log(api, tbl="orl", rec=f"{num} / 1") if x["fld"] == "qty"][0]
    assert q["old"] == "10" and q["new"] == "12" and q["sku"] == "A200" and q["tpy"] == "SUP"
    api.post(f"/purchase-orders/{po['id']}/action", {"action": "send"})
    s = [x for x in _log(api, tbl="orh", rec=num) if x["fld"] == "stat"][0]
    assert s["old"] == "DRAFT" and s["new"] == "SENT"


def test_log_third_party_settings_and_users(api):
    api.patch("/third-parties/CAR", {"name": "Carrier Ltd"})
    t = [x for x in _log(api, tpy="CAR") if x["fld"] == "name"][0]
    assert t["old"] == "Carrier" and t["new"] == "Carrier Ltd" and t["tbl"] == "trd"
    api.put("/settings", {"coef_months": 6})
    c = [x for x in _log(api, tbl="cfg", rec="coef.months")][0]
    assert c["old"] == "12" and c["new"] == "6"
    api.put("/settings", {"coef_months": 12})
    tables = {t["code"]: t["name"] for t in api.get("/log/tables")}
    assert tables["par"] == "Parts information" and "cfg" in tables


def test_log_count_only_changed_counts(api):
    api.post("/parts", {"sku": "A300", "name": "Belt", "uni": "u"})
    api.post("/movements", {"type": "AI", "loc_id": api.W1, "note": "setup", "lines": [{"sku": "A300", "qty": 4, "val": 1, "bin": "L1"}]})
    c = api.post("/counts", {"type": "Q", "loc_ids": [api.W1], "skus": ["A300"]})
    lid = c["lines"][0]["id"]
    api.patch(f"/counts/{c['id']}/lines/{lid}", {"cqt1": 4})            # typed in: work, not history
    assert not [x for x in _log(api, tbl="cnl") if x["sku"] == "A300"]
    api.patch(f"/counts/{c['id']}/lines/{lid}", {"cqt1": 3})            # changed: history
    x = [x for x in _log(api, tbl="cnl") if x["sku"] == "A300"][0]
    assert x["fld"] == "cqt1" and x["old"] == "4" and x["new"] == "3"
    api.post(f"/counts/{c['id']}/action", {"action": "cancel"})


def test_log_retention(api):
    import sqlite3
    import main
    s = api.get("/log/settings")
    assert s["days"] is None and s["lines"] > 0                         # default: kept forever
    conn = sqlite3.connect(main.DB_PATH)
    conn.execute("INSERT INTO log (dcre, tbl, rec, fld, act) VALUES ('2020-01-01 10:00:00', 'par', 'OLD1', 'name', 'U')")
    conn.commit(); conn.close()
    assert "36500" in api.fails("PUT", "/log/settings", {"days": 0})
    r = api.put("/log/settings", {"days": 30})
    assert r["days"] == 30 and r["removed"] == 1 and not _log(api, rec="OLD1")
    assert [x for x in _log(api, tbl="cfg", rec="log.days")][0]["new"] == "30"
    r = api.put("/log/settings", {"days": None})
    assert r["days"] is None


def test_log_user_with_changes_cannot_be_deleted(api):
    api.post("/users", {"code": "LOGU", "name": "Log", "surn": "User", "password": "abcdef1", "prf": "MASTER"})
    tok = api.c.post("/api/auth/login", json={"code": "LOGU", "password": "abcdef1"}).json()["token"]
    api.c.post("/api/auth/password", json={"old": "abcdef1", "new": "abcdef2"}, headers={"x-token": tok})
    tok = api.c.post("/api/auth/login", json={"code": "LOGU", "password": "abcdef2"}).json()["token"]
    r = api.c.patch("/api/third-parties/CUS", json={"pday": 45}, headers={"x-token": tok})
    assert r.status_code == 200
    x = [x for x in _log(api, tpy="CUS") if x["fld"] == "pter"][0]         # days became terms
    assert x["usr"] == "LOGU" and x["old"] == "N30" and x["new"] == "N45"
    assert "change log" in api.fails("DELETE", "/users/LOGU")


# ─────────────────────────── reports ───────────────────────────

def _std(api, code):
    return [r for r in api.get("/reports") if r["code"] == code][0]


def _run(api, **body):
    return api.post("/reports/run", body)


def test_report_stock_at_a_date_and_reconciliation(api):
    api.post("/parts", {"sku": "R100", "name": "Report part", "uni": "u"})
    api.post("/movements", {"type": "AI", "loc_id": api.W1, "note": "in", "ddoc": "2026-01-10",
                            "lines": [{"sku": "R100", "qty": 10, "val": 2}]})
    api.post("/movements", {"type": "AO", "loc_id": api.W1, "note": "out", "ddoc": "2026-02-10",
                            "lines": [{"sku": "R100", "qty": 3}]})
    rid = _std(api, "STD-VAL-AT")["id"]
    def at(d):
        r = _run(api, id=rid, params={"at": d}, answers={"0": ""})
        i = {c["code"]: n for n, c in enumerate(r["columns"])}
        return [(x[i["qty"]], x[i["value"]]) for x in r["rows"] if x[i["sku"]] == "R100"]
    assert at("2026-01-09") == []
    assert at("2026-01-31") == [(10, 20)]
    assert at("today") == [(7, 14)]
    # Stock table and movements agree everywhere
    assert _run(api, id=_std(api, "STD-RECON")["id"])["count"] == 0


def test_report_custom_grouped_asked_filter_and_totals(api):
    d = {"src": "STOCK", "cols": ["loc", "qty", "value"], "group": ["loc"], "aggs": {"qty": "sum", "value": "sum"},
         "filters": [{"col": "sku", "op": "like", "val": "P*", "ask": True, "label": "Parts"}],
         "sort": [{"col": "loc", "dir": "asc"}], "params": {}}
    r = api.post("/reports", {"name": "My stock per location", "definition": d})
    assert r["fstd"] == 0 and r["def"]["group"] == ["loc"]
    res = _run(api, id=r["id"], answers={"0": "P1*"})
    assert res["columns"][1]["label"] == "Qty (sum)" and res["totals"][1] == sum(x[1] for x in res["rows"])
    # Grouped report: a column neither grouped nor totalled is refused, in words
    bad = dict(d, cols=["loc", "sku", "qty"])
    assert "group by it" in api.fails("POST", "/reports/run", {"definition": bad})
    # Names outside the whitelist never reach SQL
    assert "Unknown column" in api.fails("POST", "/reports/run",
                                         {"definition": dict(d, cols=["loc", "qty; DROP TABLE par"])})
    # A value is a bound parameter, not SQL
    inj = dict(d, filters=[{"col": "sku", "op": "=", "val": "x' OR '1'='1"}])
    assert _run(api, definition=inj)["count"] == 0
    # Its change is in the log, and it can be deleted
    api.patch(f"/reports/{r['id']}", {"name": "Stock per location"})
    assert [x for x in api.get("/log?tbl=rpt")["lines"] if x["fld"] == "name"][0]["new"] == "Stock per location"
    api.delete(f"/reports/{r['id']}")


def test_report_standard_is_read_only_copy_is_not(api):
    std = _std(api, "STD-DEAD")
    assert "copy it" in api.fails("PATCH", f"/reports/{std['id']}", {"name": "Mine"})
    c = api.post(f"/reports/{std['id']}/copy")
    assert c["fstd"] == 0 and c["name"].startswith("Dead stock (copy") and c["def"] == std["def"]
    api.patch(f"/reports/{c['id']}", {"name": "My dead stock"})
    api.delete(f"/reports/{c['id']}")


def test_report_relative_dates_and_excel(api):
    import io
    import zipfile
    d = {"src": "MOVES", "cols": ["date", "doc", "sku", "qty", "value"],
         "filters": [{"col": "date", "op": ">=", "val": "today-3650"}], "sort": [{"col": "date", "dir": "asc"}]}
    res = _run(api, definition=d)
    assert res["count"] > 0
    r = api.c.post("/api/reports/xlsx", json={"definition": d}, headers=api.h)
    assert r.status_code == 200 and "spreadsheetml" in r.headers["content-type"]
    z = zipfile.ZipFile(io.BytesIO(r.content))
    sheet = z.read("xl/worksheets/sheet1.xml").decode()
    assert "<autoFilter" in sheet and 'state="frozen"' in sheet and "Total" in sheet
    try:
        import openpyxl
    except ImportError:
        return
    ws = openpyxl.load_workbook(io.BytesIO(r.content)).active
    assert [c.value for c in ws[1]] == ["Date", "Document", "Part number", "Qty", "Value"]
    first = [c.value for c in ws[2]]
    assert hasattr(first[0], "year") and isinstance(first[3], (int, float))     # a real date, a real number


def test_report_follows_locations_and_permissions(api):
    api.post("/movements", {"type": "AI", "loc_id": api.W2, "note": "setup", "lines": [{"sku": "P300", "qty": 2, "val": 4}]})
    api.post("/users", {"code": "RPTW2", "name": "Belfast", "surn": "Only", "password": "abcdef1",
                        "prf": "MASTER", "locs": [api.W2]})
    tok = api.c.post("/api/auth/login", json={"code": "RPTW2", "password": "abcdef1"}).json()["token"]
    api.c.post("/api/auth/password", json={"old": "abcdef1", "new": "abcdef2"}, headers={"x-token": tok})
    tok = api.c.post("/api/auth/login", json={"code": "RPTW2", "password": "abcdef2"}).json()["token"]
    d = {"src": "STOCK", "cols": ["loc", "sku", "qty"]}
    mine = api.c.post("/api/reports/run", json={"definition": d}, headers={"x-token": tok}).json()
    assert mine["count"] > 0 and {r[0] for r in mine["rows"]} == {"OWNW2"}
    everything = _run(api, definition=d)
    assert "OWNW1" in {r[0] for r in everything["rows"]}


def test_report_screen_limit_but_everything_in_excel(api):
    import io
    import openpyxl
    for i in range(6):
        api.post("/parts", {"sku": f"L{i:03d}", "name": f"Line part {i}", "uni": "u"})
        api.post("/movements", {"type": "AI", "loc_id": api.W1, "note": "lines",
                                "lines": [{"sku": f"L{i:03d}", "qty": i + 1, "val": 10}]})
    assert "20000" in api.fails("PUT", "/settings", {"rpt_screen": 20001})
    api.put("/settings", {"rpt_screen": 3})
    d = {"src": "STOCK", "cols": ["sku", "qty", "value"], "filters": [{"col": "sku", "op": "like", "val": "L0*"}],
         "sort": [{"col": "sku", "dir": "asc"}]}
    r = api.post("/reports/run", {"definition": d, "graph": {"x": "sku", "y": "value"}})
    assert r["count"] == 6 and r["shown"] == 3 and r["more"] and len(r["rows"]) == 3
    assert r["totals"][1] == 21 and r["totals"][2] == 210          # every line, not the 3 on screen
    assert len(r["graph"]) == 6 and r["graph"][5] == ["L005", 60]
    x = api.c.post("/api/reports/xlsx", json={"definition": d}, headers=api.h)
    ws = openpyxl.load_workbook(io.BytesIO(x.content)).active
    assert ws.max_row == 1 + 6 + 1                                  # header, all 6 lines, totals
    api.put("/settings", {"rpt_screen": 500})


# ─────────────────────────── Excel import ───────────────────────────

def _xl(header, rows):
    import base64
    import xlsx
    data = xlsx.build("t", [{"label": h, "type": "txt"} for h in header], rows)
    return base64.b64encode(data).decode()


def _imp(api, kind, header, rows, step="check", **opts):
    return api.post(f"/import/{kind}/{step}", dict({"filename": "t.xlsx", "content": _xl(header, rows)}, **opts))


def test_import_third_parties_and_locations(api):
    h = ["Code*", "Name*", "Roles*", "Payment days", "Active"]
    rows = [["IMS", "Import supplier", "S", None, None],
            ["CUS", None, None, 60, None],                        # update: only what is filled
            ["BAD", "No roles", None, None, None],
            ["IMS", "Twice", "S", None, None]]
    c = _imp(api, "TRD", h, rows)
    assert c["counts"] == {"new": 1, "update": 1, "same": 0, "add": 0, "error": 2}
    assert "roles" in c["errors"][0]["detail"] and "already on line 2" in c["errors"][1]["detail"]
    d = [l for l in c["lines"] if l["key"] == "CUS"][0]["detail"]
    assert "Payment terms:" in d and d.endswith("-> N60")
    assert api.get("/third-parties/IMS", ok=False) and api.status == 404   # the check wrote nothing
    r = _imp(api, "TRD", h, rows, "run")
    assert r["created"] == 1 and r["updated"] == 1 and r["skipped"] == 2
    assert api.get("/third-parties/CUS")["pter"] == "N60" and api.get("/third-parties/IMS")["role"] == "S"
    api.patch("/third-parties/CUS", {"pday": 30})
    r = _imp(api, "LOC", ["Third party", "Location code", "Type", "Currency"], [["IMS", "SF", "SF", "GBP"]], "run")
    assert r["created"] == 1 and api.get("/third-parties/IMS")["locations"][0]["full"] == "IMSSF"
    # the change log knows who imported what
    assert [x for x in api.get("/log?tbl=trd&rec=IMS")["lines"] if x["act"] == "C"][0]["usr"] == "ADMIN"


def test_import_parts_brands_units_and_numbers(api):
    h = ["Part number*", "Name*", "Brand", "Unit", "List price"]
    rows = [[1234, "Numeric number", None, None, "12,50"],       # 1234 read as text, 12,50 as 12.5
            ["imp-1", "Lower case", "NEWBRAND", "kg", None],
            ["P100", "Filter renamed", None, None, None],
            ["P100X", None, None, None, None]]                    # new without a name
    c = _imp(api, "PAR", h, rows)
    assert c["counts"]["error"] == 2 and "NEWBRAND" in c["errors"][0]["detail"]
    c = _imp(api, "PAR", h, rows, create_brands=True)
    assert c["counts"] == {"new": 2, "update": 1, "same": 0, "add": 0, "error": 1} and c["new_brands"] == ["NEWBRAND"]
    _imp(api, "PAR", h, rows, "run", create_brands=True)
    p = api.get("/parts/1234")
    assert p["name"] == "Numeric number" and p["unit"] == "u" and abs(p["lprc"] - 12.5) < 1e-9
    assert api.get("/parts/IMP-1")["brand"] == "NEWBRAND"
    assert api.get("/parts/P100")["name"] == "Filter renamed"
    api.patch("/parts/P100", {"name": "Filter"})
    # the unit of a part on documents cannot change, even by import
    c = _imp(api, "PAR", ["Part number", "Unit"], [["P100", "kg"]])
    assert "cannot change" in c["errors"][0]["detail"]


def test_import_supplier_prices_twice_changes_nothing(api):
    api.post("/parts", {"sku": "IP1", "name": "Imported price", "uni": "u"})
    h = ["Part number", "Supplier", "Price", "Currency", "Purchase unit", "Stock units in one purchase unit", "Default supplier"]
    rows = [["IP1", "SUP", 24, "EUR", "BOX", 12, "Y"], ["IP1", "CUS", 5, "EUR", None, None, None],
            ["NOPART", "SUP", 1, None, None, None, None]]
    c = _imp(api, "PSU", h, rows)
    assert c["counts"]["new"] == 1 and c["counts"]["error"] == 2
    assert "not a supplier" in c["errors"][0]["detail"] and "not found" in c["errors"][1]["detail"]
    _imp(api, "PSU", h, rows[:1], "run")
    s = api.get("/parts/IP1/suppliers")[0]
    assert s["puni"] == "BOX" and s["pfac"] == 12 and s["fdef"] == 1 and abs(s["price_su"] - 2) < 1e-9
    assert _imp(api, "PSU", h, rows[:1])["counts"]["same"] == 1         # same file again: nothing to do
    c = _imp(api, "PSU", ["Part number", "Supplier", "Price"], [["IP1", "SUP", 26.4]])
    assert c["counts"]["update"] == 1 and "24 -> 26.4" in c["lines"][0]["detail"]


def test_import_opening_stock_posts_movements(api):
    api.post("/parts", {"sku": "OS1", "name": "Opening 1", "uni": "u"})
    api.post("/parts", {"sku": "OS2", "name": "Opening 2", "uni": "kg"})
    h = ["Location", "Part number", "Qty", "Unit cost", "Bin"]
    rows = [["OWNW1", "OS1", 10, 2, "Z1"], ["OWNW1", "OS2", 1.5, 4, None], ["OWNW2", "OS1", 3, 2.5, None],
            ["NOWHERE", "OS1", 1, 1, None], ["OWNW1", "OS1", 2.5, 1, None]]
    c = _imp(api, "STK", h, rows)
    assert c["counts"]["add"] == 3 and c["counts"]["error"] == 2
    assert "whole" in c["errors"][1]["detail"]                              # 2.5 pieces refused
    r = _imp(api, "STK", h, rows, "run", note="Opening stock 2026")
    assert len(r["documents"]) == 2 and r["added"] == 3
    st = {x["loc_id"]: x["qty"] for x in api.get("/stock/OS1")}
    assert st[api.W1] == 10 and st[api.W2] == 3
    mv = api.get(f"/movements?type=AI&limit=5")
    assert any(m["note"] == "Opening stock 2026" for m in mv)
    recon = [r for r in api.get("/reports") if r["code"] == "STD-RECON"][0]
    assert api.post("/reports/run", {"id": recon["id"]})["count"] == 0     # still balanced


def test_import_reorder_rules_errors_file_and_csv(api):
    import base64
    import io
    import openpyxl
    h = ["Part number", "Location", "Rule", "Parameter 1", "Parameter 2"]
    rows = [["P100", "OWNW1", 31, 5, 20], ["P200", "OWNW1", 31, 20, 5], ["P300", "CUS", 31, 1, 2]]
    c = _imp(api, "RES", h, rows)
    assert c["counts"]["new"] + c["counts"]["update"] == 1 and c["counts"]["error"] == 2
    x = api.c.post("/api/import/RES/errors", json={"filename": "t.xlsx", "content": _xl(h, rows)}, headers=api.h)
    ws = openpyxl.load_workbook(io.BytesIO(x.content)).active
    assert ws.max_row == 3 and ws.cell(1, 6).value == "Error" and "MAX" in ws.cell(2, 6).value
    # CSV from a French Excel: ; and decimal commas
    csv = "Part number;Supplier;Price\nIP1;SUP;27,90\n".encode("cp1252")
    c = api.post("/import/PSU/check", {"filename": "prices.csv", "content": base64.b64encode(csv).decode()})
    assert c["counts"]["update"] == 1 and "27.9" in c["lines"][0]["detail"]
    # a template comes with its Help sheet
    t = api.c.get("/api/import/PAR/template", headers=api.h)
    wb = openpyxl.load_workbook(io.BytesIO(t.content))
    assert wb.sheetnames == ["Parts", "Help"] and wb["Parts"]["A1"].value == "Part number*"
    # missing key column: refused in words
    assert "missing" in api.fails("POST", "/import/PAR/check", {"filename": "t.xlsx", "content": _xl(["Name"], [["x"]])})


# ─────────────────────────── picking ───────────────────────────

def test_picking_holds_bins_short_pick_and_delivery(api):
    api.post("/parts", {"sku": "PK1", "name": "Picked part", "uni": "u"})
    api.post("/movements", {"type": "AI", "loc_id": api.W1, "note": "setup", "lines": [
        {"sku": "PK1", "qty": 5, "val": 2, "bin": "B2"}, {"sku": "PK1", "qty": 3, "val": 2, "bin": "A1"}]})
    api.put("/picking/locations", {"ids": [api.W1]})
    try:
        so1 = so_with(api, "CUS", [{"sku": "PK1", "qty": 6}])
        orl1 = [l for l in so1["lines"] if l["sku"] == "PK1"][0]["id"]
        # a picking warehouse does not deliver directly
        assert "uses picking" in api.fails("POST", "/deliveries", {"customer": "CUS", "loc_id": api.W1,
                                                                   "lines": [{"orl": orl1, "qty": 1}]})
        todo = [o for o in api.get(f"/picking/to-pick?loc_id={api.W1}") if o["id"] == so1["id"]][0]
        assert todo["lines"][0]["to_pick"] == 6 and todo["lines"][0]["available"] == 6
        pk1 = api.post("/picking", {"so_id": so1["id"], "loc_id": api.W1})
        assert [(l["bin"], l["qty"]) for l in pk1["lines"]] == [("A1", 3), ("B2", 3)]     # walking order
        # a second order only gets what the first one does not hold
        so2 = so_with(api, "CUS", [{"sku": "PK1", "qty": 4}])
        pk2 = api.post("/picking", {"so_id": so2["id"], "loc_id": api.W1})
        assert [(l["bin"], l["qty"]) for l in pk2["lines"]] == [("B2", 2)] and pk2["missing"] == ["PK1 (2 short)"]
        line = [l for l in api.get(f"/sales/{so1['id']}")["lines"] if l["sku"] == "PK1"][0]
        assert line["qty_pick"] == 6
        # nothing changes, goes back to draft or is cancelled under a picker's feet
        assert "open picking list" in api.fails("PATCH", f"/sales/{so1['id']}/lines/1", {"qty": 7})
        assert "picking list" in api.fails("POST", f"/sales/{so1['id']}/action", {"action": "unconfirm"})
        assert "picking list" in api.fails("POST", f"/sales/{so1['id']}/action", {"action": "cancel"})
        code, page = api.print_page(f"/print/picking/{pk1['id']}")
        assert code == 200 and "A1" in page and "B2" in page
        assert api.get(f"/picking/{pk1['id']}")["dprt"]
        # picked 3 + 2 instead of 3 + 3: the delivery takes 5, 1 stays on the order
        done = api.post(f"/picking/{pk1['id']}/done", {"lines": [{"line": 2, "qty": 2}]})
        assert done["stat"] == "DONE" and done["delivery"]["num"] and done["short"] == ["PK1 1"]
        assert "DONE" in api.fails("POST", f"/picking/{pk1['id']}/done", {})
        stock = {r["bin"]: r["qty"] for r in api.get("/stock/PK1") if r["loc_id"] == api.W1}
        assert stock.get("A1", 0) == 0 and stock["B2"] == 3
        so1 = api.get(f"/sales/{so1['id']}")
        l1 = [l for l in so1["lines"] if l["sku"] == "PK1"][0]
        assert l1["qty_del"] == 5 and l1["qty_open"] == 1 and l1["qty_pick"] == 0 and so1["stat"] == "PARTIAL"
        # cancel the second list: its 2 are free again, the 1 missing of order 1 can be picked
        api.post(f"/picking/{pk2['id']}/cancel")
        pk3 = api.post("/picking", {"so_id": so1["id"], "loc_id": api.W1})
        assert [(l["bin"], l["qty"]) for l in pk3["lines"]] == [("B2", 1)]
        assert "Nothing picked" in api.fails("POST", f"/picking/{pk3['id']}/done", {"lines": [{"line": 1, "qty": 0}]})
        api.post(f"/picking/{pk3['id']}/cancel")
    finally:
        api.put("/picking/locations", {"ids": []})


def test_picking_switch_on_location_and_order_view(api):
    """Picking is switched on the own company's warehouse (Parameters > Third
    parties), and the sales order shows its open picking lists."""
    # only an own company's warehouse / plant
    assert "own companies" in api.fails("PATCH", "/third-parties/CUS/locations/X", {"fpick": True}) \
        or api.status == 404
    api.post("/third-parties/SUP/locations", {"code": "SW", "name": "Supplier wh", "type": "WH", "cur": "EUR"})
    assert "own companies" in api.fails("PATCH", "/third-parties/SUP/locations/SW", {"fpick": True})
    t = api.patch("/third-parties/OWN/locations/W1", {"fpick": True})
    assert [l["fpick"] for l in t["locations"] if l["code"] == "W1"] == [1]
    try:
        api.post("/parts", {"sku": "PK2", "name": "Counter part", "uni": "u"})
        api.post("/movements", {"type": "AI", "loc_id": api.W1, "note": "setup", "lines": [
            {"sku": "PK2", "qty": 4, "val": 3, "bin": "C1"}]})
        so = so_with(api, "CUS", [{"sku": "PK2", "qty": 2}])
        line = [l for l in so["lines"] if l["sku"] == "PK2"][0]
        assert line["fpick"] == 1 and so["pickings"] == []
        pk = api.post("/picking", {"so_id": so["id"], "loc_id": api.W1})
        so = api.get(f"/sales/{so['id']}")
        assert [p["num"] for p in so["pickings"]] == [pk["num"]]
        assert so["pickings"][0]["lines"][0]["bin"] == "C1"
        # cannot switch picking off under an open list
        assert "open picking lists" in api.fails("PATCH", "/third-parties/OWN/locations/W1", {"fpick": False})
        api.post(f"/picking/{pk['id']}/done", {})
        so = api.get(f"/sales/{so['id']}")
        assert so["pickings"] == [] and so["stat"] == "CLOSED"
    finally:
        api.patch("/third-parties/OWN/locations/W1", {"fpick": False})


def test_order_back_to_draft_after_confirmation(api):
    so = so_with(api, "CUS", [{"sku": "P200", "qty": 2}])
    so = api.post(f"/sales/{so['id']}/action", {"action": "unconfirm"})
    assert so["stat"] == "DRAFT"
    api.patch(f"/sales/{so['id']}/lines/1", {"qty": 3})
    so = api.post(f"/sales/{so['id']}/action", {"action": "confirm"})
    assert so["stat"] == "CONFIRMED"
    log = [x for x in api.get(f"/log?tbl=orh&rec={so['num']}")["lines"] if x["fld"] == "stat"]
    assert [x["new"] for x in log][:2] == ["CONFIRMED", "DRAFT"]
    # once something is delivered, no way back
    orl = so["lines"][0]["id"]
    deliver(api, "CUS", orl, 1)
    assert "back to draft" in api.fails("POST", f"/sales/{so['id']}/action", {"action": "unconfirm"})


# ─────────────────────────── replacements ───────────────────────────

def _reo(api, sku):
    return [r for r in api.get(f"/reorder?scope={api.W1}") if r["sku"] == sku]


def test_replacement_chain_history_and_search(api):
    for s in ("RA1", "RB1", "RC1"):
        api.post("/parts", {"sku": s, "name": f"Replacement {s}", "uni": "u"})
    r = api.post("/parts/RA1/replacements", {"new": "rb1", "typ": "1", "rsn": "new design"})
    assert r["replaced_by"]["new"] == "RB1" and r["replaced_by"]["typ_name"] == "one-way"
    assert r["current"] == "RB1" and [c["sku"] for c in r["chain"]] == ["RA1", "RB1"]
    assert [x["old"] for x in api.get("/parts/RB1/replacements")["replaces"]] == ["RA1"]
    api.post("/parts/RB1/replacements", {"new": "RC1", "typ": "2"})
    a = api.get("/parts/RA1/replacements")
    assert a["current"] == "RC1" and [c["sku"] for c in a["chain"]] == ["RA1", "RB1", "RC1"]
    assert "loop" in api.fails("POST", "/parts/RC1/replacements", {"new": "RA1"})
    assert "itself" in api.fails("POST", "/parts/RA1/replacements", {"new": "RA1"})
    # search marks it, reports have the column
    hit = [x for x in api.get("/parts/search?sku=RA1")["results"] if x["sku"] == "RA1"][0]
    assert hit["replaced_by"] == "RB1"
    rep = api.post("/reports/run", {"definition": {"src": "STOCK_AT", "cols": ["sku", "replaced_by"]}})
    assert rep["columns"][1]["label"] == "Replaced by"
    # undone by mistake: closed, not erased
    b = api.post("/parts/RB1/replacements/undo", {"rsn": "typo"})
    assert b["replaced_by"] is None and b["history"][0]["dend"] and "undone: typo" in b["history"][0]["rsn"]
    assert api.get("/parts/RA1/replacements")["current"] == "RB1"
    # replaced by another one: the old link is closed and kept
    api.post("/parts/RA1/replacements", {"new": "RC1"})
    h = api.get("/parts/RA1/replacements")["history"]
    assert [x["new"] for x in h] == ["RC1", "RB1"] and h[1]["dend"] and not h[0]["dend"]
    assert [x for x in api.get("/log?tbl=rpl")["lines"] if x["rec"] == "RA1 -> RC1"]
    assert "replacement" in api.fails("DELETE", "/parts/RA1")


def test_replacement_in_reorder(api):
    for s in ("RO1", "RN1", "RO2", "RN2"):
        api.post("/parts", {"sku": s, "name": f"Reorder {s}", "uni": "u"})
        api.post(f"/parts/{s}/suppliers", {"supplier": "SUP", "price": 1, "cur": "EUR", "fdef": 1})
        api.put(f"/parts/{s}/rules/{api.W1}", {"res": 31, "par1": 5, "par2": 10})
    api.post("/movements", {"type": "AI", "loc_id": api.W1, "note": "setup", "lines": [
        {"sku": "RO1", "qty": 4, "val": 1}, {"sku": "RO2", "qty": 4, "val": 1}]})
    assert _reo(api, "RO1") and _reo(api, "RN1")[0]["qty_proposed"] == 10
    # two-way: the old stock counts on the new part; the old one is never bought
    api.post("/parts/RO1/replacements", {"new": "RN1", "typ": "2"})
    assert not _reo(api, "RO1")
    n1 = _reo(api, "RN1")[0]
    assert n1["stock"] == 4 and n1["qty_proposed"] == 6
    # one-way: the old stock cannot go for the new part
    api.post("/parts/RO2/replacements", {"new": "RN2", "typ": "1"})
    assert not _reo(api, "RO2") and _reo(api, "RN2")[0]["qty_proposed"] == 10
    r = api.get("/parts/RO1/replacements")
    assert r["rules_unused"] == 1                                  # its own rule is no longer used


def test_replacement_import(api):
    for s in ("IR1", "IR2", "IR3"):
        api.post("/parts", {"sku": s, "name": f"Import {s}", "uni": "u"})
    h = ["Part replaced", "Replaced by", "Type", "Reason"]
    rows = [["IR1", "IR2", 2, "supplier change"], ["IR2", "IR3", None, None], ["IR3", "IR1", None, None],
            ["IR9", "IR1", None, None]]
    c = _imp(api, "RPL", h, rows)
    assert c["counts"]["new"] == 2 and c["counts"]["error"] == 2
    assert "loop" in c["errors"][0]["detail"] and "not found" in c["errors"][1]["detail"]
    _imp(api, "RPL", h, rows, "run")
    r = api.get("/parts/IR1/replacements")
    assert r["current"] == "IR3" and r["replaced_by"]["typ"] == "2" and r["replaced_by"]["rsn"] == "supplier change"
    assert _imp(api, "RPL", h, rows[:2])["counts"]["same"] == 2


def test_import_full_third_party_addresses_contacts(api):
    r = _imp(api, "TRD", ["Code", "Name", "Roles", "Legal name", "Country", "Payment terms", "IBAN"],
             [["IMPX", "Import Ltd", "S", "Import Limited", "IE", "N30", "IE29AIBK93115212345678"],
              ["IMPY", "Bad Iban", "S", None, None, None, "IE00XXXX"]])
    assert r["counts"]["new"] == 1 and r["counts"]["error"] == 1 and "IBAN" in r["errors"][0]["detail"]
    _imp(api, "TRD", ["Code", "Name", "Roles", "Legal name", "Country", "Payment terms"],
         [["IMPX", "Import Ltd", "S", "Import Limited", "IE", "N30"]], step="run")
    t = api.get("/third-parties/IMPX")
    assert t["lnam"] == "Import Limited" and t["pter"] == "N30"
    _imp(api, "LOC", ["Third party", "Location code", "Type", "Address", "City", "Country", "Default of its type"],
         [["IMPX", "HQ", "HO", "5 Quay St", "Galway", "IE", "Y"]], step="run")
    _imp(api, "CTC", ["Third party", "Name", "Email", "Receives", "GDPR basis"],
         [["IMPX", "Aoife", "aoife@import.ie", "PO", "CT"]], step="run")
    t = api.get("/third-parties/IMPX")
    assert t["locations"][0]["city"] == "Galway" and t["locations"][0]["fdef"] == 1
    assert t["contacts"][0]["docs"] == "PO"
    r = _imp(api, "CTC", ["Third party", "Name", "Phone"], [["IMPX", "aoife", "+353 91 000000"]])
    assert r["counts"]["update"] == 1


def test_third_party_codes_from_counters_and_sub_customers(api):
    peek = api.get("/third-parties/next-code?role=C")
    assert peek["counter"] == "TC" and peek["code"].startswith("CU-")
    assert api.get("/third-parties/next-code?role=C")["code"] == peek["code"]       # looking uses nothing
    assert api.get("/third-parties/next-code?role=S")["code"].startswith("SU-")
    assert api.get("/third-parties/next-code?role=P")["counter"] == "TC"             # prospects: customer counter
    assert api.get("/third-parties/next-code?role=T")["counter"] == "TS"
    assert api.get("/third-parties/next-code?role=OC")["code"] is None               # own company: free code
    assert "Code is required" in api.fails("POST", "/third-parties", {"name": "Us", "role": "O"})
    g = api.post("/third-parties", {"name": "Google", "role": "C", "pter": "N30", "ctry": "IE"})
    assert g["code"] == peek["code"]
    assert api.get("/third-parties/next-code?role=C")["code"] != g["code"]       # used up at save


def test_country_proposes_vat_regime(api):
    api.patch("/third-parties/OWN", {"ctry": "IE"})
    t = api.post("/third-parties", {"name": "Garage Lyon", "role": "C", "ctry": "FR"})
    assert t["vreg"] == "EU"
    assert api.patch(f"/third-parties/{t['code']}", {"ctry": "US"})["vreg"] == "EXP"
    assert api.patch(f"/third-parties/{t['code']}", {"ctry": "IE"})["vreg"] == "DOM"
    assert api.patch(f"/third-parties/{t['code']}", {"ctry": "FR", "vreg": "DOM"})["vreg"] == "DOM"   # typed wins
    f = api.get("/third-party-fields")["trd"]
    keys = [x["key"] for x in f]
    assert keys.index("vatn") == keys.index("creg") + 1 and keys.index("vreg") == keys.index("ctry") + 1
    assert {x["key"]: x["tab"] for x in f}["disc"] == "SAL" and {x["key"]: x["tab"] for x in f}["coef"] == "PUR"


# ─────────────────────────── documents and attachments ───────────────────────────

def test_documents_folders_upload_archive_and_pdfs(api):
    import base64, os, time
    import files
    t = api.post("/third-parties", {"name": "Doc Supplier", "role": "S"})
    assert files.folder("TRD", t["code"]).is_dir()                       # created with it
    up = api.post(f"/files/TRD/{t['code']}", {"filename": "RIB bank/details.pdf",
                                             "content": base64.b64encode(b"%PDF-1.4 rib").decode(), "note": "new IBAN"})
    assert up[0]["name"] == "RIB bank_details.pdf" and up[0]["kind"] == "UPL"
    r = api.c.get(f"/api/files/{up[0]['id']}/open", headers=api.h)
    assert r.status_code == 200 and r.content == b"%PDF-1.4 rib"
    assert "not found" in api.fails("POST", "/files/PAR/NOPE", {"filename": "x.txt", "content": "eA=="})
    api.delete(f"/files/{up[0]['id']}")
    assert api.get(f"/files/TRD/{t['code']}") == []
    # the PDF button: stored in the order's folder, no archive copy
    so = so_with(api, "CUS", [{"sku": "P100", "qty": 1}])
    got = api.post("/files/pdf", {"kind": "SO", "id": so["id"]})
    listed = api.get(f"/files/SAL/{so['num']}")
    assert listed[0]["kind"] == "DOC" and listed[0]["name"] == got["stored"]
    # the email draft: an .eml with the PDF attached, addressed by the contact's document mapping
    import email
    api.post("/third-parties/CUS/contacts", {"name": "Ann Buyer", "mail": "ann@cus.test", "docs": "SO", "fdef": 0})
    r = api.c.get(f"/api/files/{listed[0]['id']}/eml", headers=api.h)
    assert r.status_code == 200 and r.headers["content-type"].startswith("message/rfc822")
    m = email.message_from_bytes(r.content)
    assert "ann@cus.test" in m["To"] and so["num"] in m["Subject"] and m["X-Unsent"] == "1"
    assert any(part.get_filename() == got["stored"] for part in m.walk())
    api.put("/doc-settings", {"rows": [{"dtyp": "SO", "msub": "Order %number% for %party%",
                                        "mbod": "Dear %contact%, see %document% %number% for %amount%. %nope%"}]})
    m = email.message_from_bytes(api.c.get(f"/api/files/{listed[0]['id']}/eml", headers=api.h).content)
    body = next(p for p in m.walk() if p.get_content_type() == "text/plain").get_payload(decode=True).decode()
    api.put("/doc-settings", {"rows": [{"dtyp": "SO", "titl": "Confirmation"}]})      # the Documents tab does not wipe the email texts
    assert next(d for d in api.get("/doc-settings")["docs"] if d["dtyp"] == "SO")["msub"] == "Order %number% for %party%"
    m = email.message_from_bytes(api.c.get(f"/api/files/{listed[0]['id']}/eml", headers=api.h).content)
    assert m["Subject"] == f"Order {so['num']} for " + m["Subject"].split(" for ", 1)[1] and "Dear Ann Buyer, see Order confirmation" in body and "%nope%" in body and "%amount%" not in body and any(c.isdigit() for c in body.split("for ",1)[1])
    # issued automatically: the delivery goes to the order's folder and to the archive
    os.environ.pop("SM_NO_AUTO_PDF", None)
    try:
        dl = deliver(api, "CUS", so["lines"][0]["id"], 1)
        for _ in range(60):
            if any(x["dtyp"] == "DC" for x in api.get(f"/files/SAL/{so['num']}")):
                break
            time.sleep(0.5)
        assert any(x["num"] == dl["num"] for x in api.get(f"/files/SAL/{so['num']}"))
    finally:
        os.environ["SM_NO_AUTO_PDF"] = "1"
    import sqlite3
    c = sqlite3.connect(os.environ["SM_DB"])
    arc = c.execute("SELECT id FROM att WHERE kind = 'ARC' AND num = ?", (dl["num"],)).fetchone()
    c.close()
    assert arc and "kept by law" in api.fails("DELETE", f"/files/{arc[0]}")


# ─────────────────────────── DDMRP buffers (rule 60) ───────────────────────────

def test_ddmrp_buffer_zones_and_reorder(api):
    """90 delivered in the 90-day window = ADU 1; supplier lead time 5 days; profile 2 (50 % / 50 %):
    yellow 5, red 3.75, green 2.5 -> top of red 3.75, yellow 8.75, green 11.25."""
    api.post("/parts", {"sku": "PD1", "name": "Buffered part", "uni": "u"})
    api.post("/parts/PD1/suppliers", {"supplier": "SUP", "price": 10, "cur": "EUR", "fdef": 1})
    api.post("/movements", {"type": "AI", "loc_id": api.W1, "note": "opening", "lines": [{"sku": "PD1", "qty": 200, "val": 10}]})
    so = so_with(api, "CUS", [{"sku": "PD1", "qty": 90, "price": 15}])
    deliver(api, "CUS", so["lines"][0]["id"], 90)
    assert "profile" in api.fails("PUT", f"/parts/PD1/rules/{api.W1}", {"res": 60, "par1": 9, "par2": 0})
    api.put(f"/parts/PD1/rules/{api.W1}", {"res": 60, "par1": 2, "par2": 0})
    b = next(x for x in api.get("/ddmrp/buffers")["buffers"] if x["sku"] == "PD1")
    assert b["problem"] is None and b["adu"] == 1 and b["dlt"] == 5
    assert (round(b["tor"], 2), round(b["toy"], 2), round(b["tog"], 2)) == (3.75, 8.75, 11.25)
    assert b["stock"] == 110 and b["zone"] == "G" and _reorder(api, "PD1") == []
    api.post("/movements", {"type": "AO", "loc_id": api.W1, "note": "scrap", "lines": [{"sku": "PD1", "qty": 105}]})
    b = next(x for x in api.get("/ddmrp/buffers")["buffers"] if x["sku"] == "PD1")
    assert b["stock"] == 5 and b["zone"] == "Y" and b["trigger"] and round(b["order"], 2) == 6.25
    [r] = _reorder(api, "PD1")
    assert r["source"] == "RULE" and r["qty_proposed"] == 7 and "DDMRP" in r["reason"]   # whole units
    # the reorder line carries the buffer, so the screen draws it; Parts > Buffer asks for one part
    assert r["buffer"]["nfp"] == 5 and r["buffer"]["tog"] == 11.25 and r["buffer"]["trigger"]
    [one] = api.get("/ddmrp/buffers?sku=PD1")["buffers"]
    assert one["sku"] == "PD1" and one["loc"] == api.W1 and one["order"] == 6.25
    assert api.get("/ddmrp/buffers?sku=NOSUCH")["buffers"] == []
    # a manual ADU beats the calculated one
    api.put(f"/parts/PD1/rules/{api.W1}", {"res": 60, "par1": 2, "par2": 2})
    b = next(x for x in api.get("/ddmrp/buffers")["buffers"] if x["sku"] == "PD1")
    assert b["adu"] == 2 and b["adu_manual"] and round(b["tog"], 2) == 22.5
    # a lead time typed on the rule beats the supplier's (5 days): 10 days -> yellow 20
    api.put(f"/parts/PD1/rules/{api.W1}", {"res": 60, "par1": 2, "par2": 2, "par3": 10})
    b = next(x for x in api.get("/ddmrp/buffers")["buffers"] if x["sku"] == "PD1")
    assert b["dlt"] == 10 and b["dlt_manual"] and round(b["yellow"], 2) == 20 and round(b["tog"], 2) == 45


def test_ddmrp_setup_profiles_and_settings(api):
    s = api.get("/ddmrp/setup")
    assert len(s["profiles"]) == 6 and s["settings"]["adu_days"] == 90
    body = {"adu_days": 60, "spike_pct": 40, "horizon": 0,
            "profiles": [{"id": 1, "name": "Fast", "ltf": 70, "vf": 20, "occ": 0},
                         {"id": 2, "name": "Slow", "ltf": 40, "vf": 60, "occ": 7}]}
    got = api.put("/ddmrp/setup", body)
    assert got["settings"]["adu_days"] == 60 and [p["id"] for p in got["profiles"]] == [1, 2]
    api.post("/parts", {"sku": "PD2", "name": "Uses profile 2", "uni": "u"})
    api.put(f"/parts/PD2/rules/{api.W1}", {"res": 60, "par1": 2, "par2": 5})
    body["profiles"] = body["profiles"][:1]
    assert "is used by" in api.fails("PUT", "/ddmrp/setup", body)
    body["profiles"][0]["ltf"] = 0
    assert "lead time factor" in api.fails("PUT", "/ddmrp/setup", body)


# ─────────────────────────── DDMRP: frozen zones, alerts, history, ADU, DAF, Poisson ───────────────────────────

def _ddmrp_base(api):
    """Usage window 90 days, past ADU, profile 3 = 50 % / 50 % / no order cycle / 95 % service level."""
    s = api.get("/ddmrp/setup")
    profs = [p for p in s["profiles"] if p["id"] != 3] + [{"id": 3, "name": "Std", "ltf": 50, "vf": 50, "occ": 0, "sl": 95}]
    api.put("/ddmrp/setup", {"adu_days": 90, "spike_pct": 50, "horizon": 0, "adu_method": "PAST",
                             "adu_fwd_days": 30, "adu_blend": 50, "profiles": profs, "daf": []})


def _buf(api, sku):
    [b] = api.get(f"/ddmrp/buffers?sku={sku}")["buffers"]
    return b


def _rcl(rc, sku):
    return next(l for l in rc["lines"] if l["sku"] == sku)


def test_ddmrp_recalculate_validate_and_freeze(api):
    """ADU 1 (90 out over 90 days), lead 5: TOG 11.25 live -> recalculated, validated, frozen.
    More usage does not move frozen zones; the next recalculation shows old and new, and
    only what is validated replaces them. A stale run cannot be validated."""
    _ddmrp_base(api)
    api.post("/parts", {"sku": "DF1", "name": "Frozen part", "uni": "u"})
    api.post("/parts/DF1/suppliers", {"supplier": "SUP", "price": 10, "cur": "EUR", "fdef": 1})
    api.post("/movements", {"type": "AI", "loc_id": api.W1, "note": "opening", "lines": [{"sku": "DF1", "qty": 300, "val": 10}]})
    so = so_with(api, "CUS", [{"sku": "DF1", "qty": 90, "price": 15}])
    deliver(api, "CUS", so["lines"][0]["id"], 90)
    api.put(f"/parts/DF1/rules/{api.W1}", {"res": 60, "par1": 3, "par2": 0})
    b = _buf(api, "DF1")
    assert b["status"] == "LIVE" and b["tog"] == 11.25
    rc = api.post("/ddmrp/recalc", {})
    l = _rcl(rc, "DF1")
    assert l["old"] is None and l["tog"] == 11.25 and l["problem"] is None
    api.post("/ddmrp/recalc/validate", {"ids": [l["id"]], "run": rc["run"]})
    b = _buf(api, "DF1")
    assert b["status"] == "FROZEN" and b["tog"] == 11.25 and b["validated"]
    # twice the usage: the frozen zones do not move
    so = so_with(api, "CUS", [{"sku": "DF1", "qty": 90, "price": 15}])
    deliver(api, "CUS", so["lines"][0]["id"], 90)
    assert _buf(api, "DF1")["tog"] == 11.25
    rc = api.post("/ddmrp/recalc", {})
    l = _rcl(rc, "DF1")
    assert l["tog"] == 22.5 and l["old"]["tog"] == 11.25 and l["change"] == 100.0
    api.post("/ddmrp/recalc/discard", {"ids": [l["id"]], "run": rc["run"]})
    assert _buf(api, "DF1")["tog"] == 11.25
    old = api.post("/ddmrp/recalc", {})["run"]
    import time; time.sleep(1.1)
    rc = api.post("/ddmrp/recalc", {})
    l = _rcl(rc, "DF1")
    assert api.fails("POST", "/ddmrp/recalc/validate", {"ids": [l["id"]], "run": old})
    api.post("/ddmrp/recalc/validate", {"ids": [l["id"]], "run": rc["run"]})
    assert _buf(api, "DF1")["tog"] == 22.5
    h = api.get(f"/ddmrp/history?sku=DF1&loc={api.W1}&days=30")
    assert len(h["zones"]) == 2 and h["zones"][0]["dto"] and h["zones"][1]["dto"] is None
    assert h["series"][-1]["q"] == 120 and h["series"][-2]["q"] == 0      # opened today
    # the rule changes: back to live until validated again
    api.put(f"/parts/DF1/rules/{api.W1}", {"res": 60, "par1": 3, "par2": 4})
    b = _buf(api, "DF1")
    assert b["status"] == "CHANGED" and b["adu"] == 4


def test_ddmrp_adu_forward_blend_and_adjustment_factor(api):
    """Nothing delivered, 60 on order due within 30 days: past ADU 0, forward ADU 2,
    blended 50 % = 1. A 150 % demand adjustment factor makes it 1.5."""
    _ddmrp_base(api)
    api.post("/parts", {"sku": "DA1", "name": "Forward part", "uni": "u"})
    api.post("/parts/DA1/suppliers", {"supplier": "SUP", "price": 10, "cur": "EUR", "fdef": 1})
    api.put(f"/parts/DA1/rules/{api.W1}", {"res": 60, "par1": 3, "par2": 0})
    from datetime import date, timedelta
    so_with(api, "CUS", [{"sku": "DA1", "qty": 60, "price": 15, "dneed": (date.today() + timedelta(days=10)).isoformat()}])
    assert "No usage" in _buf(api, "DA1")["problem"]
    s = api.get("/ddmrp/setup")
    base = {"adu_days": 90, "spike_pct": 50, "horizon": 0, "adu_fwd_days": 30, "adu_blend": 50, "profiles": s["profiles"]}
    api.put("/ddmrp/setup", {**base, "adu_method": "FWD"})
    b = _buf(api, "DA1")
    assert b["adu"] == 2 and b["adu_fwd"] == 2 and b["adu_past"] == 0
    api.put("/ddmrp/setup", {**base, "adu_method": "BLEND"})
    assert _buf(api, "DA1")["adu"] == 1
    t = date.today()
    api.put("/ddmrp/setup", {**base, "adu_method": "BLEND", "daf": [
        {"sku": "DA1", "dfrom": (t - timedelta(days=1)).isoformat(), "dto": (t + timedelta(days=30)).isoformat(), "fac": 150}]})
    b = _buf(api, "DA1")
    assert b["adu"] == 1.5 and b["daf"] == 1.5
    assert api.get("/ddmrp/setup")["daf"][0]["fac"] == 150
    assert "factor" in api.fails("PUT", "/ddmrp/setup", {**base, "daf": [
        {"dfrom": t.isoformat(), "dto": t.isoformat(), "fac": -5}]})
    api.put("/ddmrp/setup", {**base, "adu_method": "PAST", "daf": []})


def test_ddmrp_poisson_and_fixed_lots(api):
    """ADU 0.2 typed, lead 5 -> mean lead time demand 1. At 95 %, Poisson(1) needs 3:
    top of yellow 3, red 2. Rule 62 with a supplier multiple of 5: green = 5, top of green 8,
    nothing in stock -> order 8, in whole lots -> 10."""
    _ddmrp_base(api)
    api.post("/parts", {"sku": "DP1", "name": "Slow part", "uni": "u"})
    api.post("/parts/DP1/suppliers", {"supplier": "SUP", "price": 10, "cur": "EUR", "fdef": 1, "mult": 5})
    api.put(f"/parts/DP1/rules/{api.W1}", {"res": 61, "par1": 3, "par2": 0.2})
    b = _buf(api, "DP1")
    assert b["problem"] is None and b["yellow"] == 1 and b["red"] == 2 and b["toy"] == 3
    api.put(f"/parts/DP1/rules/{api.W1}", {"res": 62, "par1": 3, "par2": 0.2})
    b = _buf(api, "DP1")
    assert b["green"] == 5 and b["tog"] == 8 and b["order"] == 10 and b["lot"] == 5
    [r] = _reorder(api, "DP1")
    assert r["qty_proposed"] == 10 and "lots of 5" in r["reason"] and r["buffer"]["tog"] == 8


def test_ddmrp_on_hand_alert(api):
    """10 on hand, ADU 3 typed, lead 5: on hand falls under half the red zone within
    the lead time -> an alert, dated, worst first."""
    _ddmrp_base(api)
    api.post("/parts", {"sku": "DX1", "name": "Alert part", "uni": "u"})
    api.post("/parts/DX1/suppliers", {"supplier": "SUP", "price": 10, "cur": "EUR", "fdef": 1})
    api.post("/movements", {"type": "AI", "loc_id": api.W1, "note": "opening", "lines": [{"sku": "DX1", "qty": 10, "val": 10}]})
    api.put(f"/parts/DX1/rules/{api.W1}", {"res": 60, "par1": 3, "par2": 3})
    a = next(x for x in api.get("/ddmrp/alerts")["alerts"] if x["sku"] == "DX1")["alert"]
    # red = 3 x 5 x 50 % x 1.5 = 11.25, half = 5.6: 10 - 3 x 2 = 4 on day 2; below 0 on day 4
    assert a["level"] == "R" and a["days"] == 2
    assert _buf(api, "DX1")["alert"]["level"] == "R"


# ─────────────────────────── 4.9: brand suppliers on the brand, user locations, one price table ───────────────────────────

def test_brand_suppliers_live_on_the_brand_code(api):
    """A part with no supplier of its own is bought from its brand's default supplier.
    Making another supplier the default keeps the old one as an alternative; the
    codebook shows and edits the same two fields."""
    api.post("/codes", {"dom": "par.brd", "code": "BRX", "name": "Brand X"})
    api.post("/third-parties", {"code": "SUPB", "name": "Second supplier", "role": "S", "lead": 9})
    api.post("/parts", {"sku": "BX1", "name": "Brand X part", "uni": "u", "brd": "BRX"})
    assert api.get("/parts/BX1/supplier") is None or api.get("/parts/BX1/supplier").get("code") is None
    api.post("/third-parties/SUP/brands", {"brd": "BRX", "fdef": 1})
    api.post("/third-parties/SUPB/brands", {"brd": "BRX", "fdef": 0})
    assert api.get("/parts/BX1/supplier")["code"] == "SUP"
    brx = next(c for c in api.get("/codes/par.brd") if c["code"] == "BRX")
    assert brx["sdef"] == "SUP" and brx["ssec"] == "SUPB"
    api.patch("/third-parties/SUPB/brands/BRX", {"fdef": 1})
    brx = next(c for c in api.get("/codes/par.brd") if c["code"] == "BRX")
    assert brx["sdef"] == "SUPB" and brx["ssec"] == "SUP"           # the old default stays as another supplier
    assert [s["trd_code"] for s in api.get("/brands/BRX/suppliers")] == ["SUPB", "SUP"]
    # edited from the brand side, by code
    api.patch("/codes/par.brd/BRX", {"sdef": "SUP", "ssec": "SUPB"})
    assert api.get("/parts/BX1/supplier")["code"] == "SUP"
    assert "not a supplier" in api.fails("PATCH", "/codes/par.brd/BRX", {"sdef": "CUS"})
    # a supplier named on a brand cannot be deleted
    assert "brands" in api.fails("DELETE", "/third-parties/SUPB")
    api.delete("/third-parties/SUPB/brands/BRX")
    assert [b["brd"] for b in api.get("/third-parties/SUPB/brands")] == []


def test_user_locations_stored_on_the_user(api):
    u = api.post("/users", {"code": "LOCU", "name": "Two", "surn": "Sites", "password": "abcdef1",
                            "prf": "MASTER", "locs": [api.W2, api.W1, api.W2]})
    assert sorted(u["locs"]) == sorted([api.W1, api.W2])
    u = api.patch("/users/LOCU", {"locs": [api.W2]})
    assert u["locs"] == [api.W2]
    assert "Unknown location" in api.fails("PATCH", "/users/LOCU", {"locs": [999999]})
    u = api.patch("/users/LOCU", {"locs": []})
    assert u["locs"] == []                                            # empty = every location


def test_one_price_table_dated_and_customer_prices(api):
    """Purchase prices are dated lines (a future price list does not change today's
    price); the part's list price and a customer price are sales lines; the rules grid
    never touches part or supplier prices."""
    from datetime import date, timedelta
    t = date.today()
    api.post("/parts", {"sku": "PR1", "name": "Priced part", "uni": "u", "lprc": 50})
    api.post("/parts/PR1/suppliers", {"supplier": "SUP", "price": 20, "cur": "EUR", "fdef": 1})
    later = (t + timedelta(days=30)).isoformat()
    api.patch("/parts/PR1/suppliers/SUP", {"price": 25, "dfrom": later})
    assert api.get("/parts/PR1/suppliers")[0]["price"] == 20           # today's price
    p = [h for h in api.get("/parts/PR1/prices") if h["side"] == "P"]
    assert [(h["price"], h["dfrom"], h["dto"]) for h in p] == \
        [(25, later, None), (20, None, (t + timedelta(days=29)).isoformat())]
    assert api.get("/parts/PR1")["lprc"] == 50
    pr = api.get(f"/pricing/price?sku=PR1&loc_id={api.W1}&customer=CUS")
    assert pr["price"] == 50 and "list price" in pr["source"]
    # a rule for one customer beats the general rules but not the part's own price
    grid = api.get("/pricing/rules")
    api.put("/pricing/rules", [*[{k: g[k] for k in ("id", "brd", "ctg", "lvl", "ptyp", "base", "coef", "note")} | {"customer": g["customer"]}
                                 for g in grid],
                               {"customer": "CUS", "base": "PP", "coef": 3}])
    assert api.get(f"/pricing/price?sku=PR1&loc_id={api.W1}&customer=CUS")["price"] == 50
    api.patch("/parts/PR1", {"clear": ["lprc"]})
    pr = api.get(f"/pricing/price?sku=PR1&loc_id={api.W1}&customer=CUS")
    assert pr["price"] == 60 and "for CUS" in pr["source"]               # 20 x 3
    assert api.get(f"/pricing/price?sku=PR1&loc_id={api.W1}&customer=EUC")["price"] != 60
    assert [h["price"] for h in api.get("/parts/PR1/prices") if h["side"] == "P"] == [25, 20]   # grid left them alone
    api.put("/pricing/rules", [{k: g[k] for k in ("id", "brd", "ctg", "lvl", "ptyp", "base", "coef", "note")} | {"customer": g["customer"]}
                               for g in grid])


# ─────────────────────────── Manufacturing: bills of materials ───────────────────────────

def _made(api, sku, name, ptyp="M"):
    api.post("/parts", {"sku": sku, "name": name, "uni": "u", "ptyp": ptyp})


def test_bom_revisions_validity_explosion_and_where_used(api):
    """Frame FR1 = 2 tubes TB1 (10 % scrap) + 1 bracket BR1 (made: 4 bolts BL1).
    Rev A open; rev B dated for a few days overrides A, then A applies again."""
    from datetime import date, timedelta
    for sku, price in (("TB1", 5), ("BL1", 0.5)):
        api.post("/parts", {"sku": sku, "name": sku, "uni": "u"})
        api.post(f"/parts/{sku}/suppliers", {"supplier": "SUP", "price": price, "cur": "EUR", "fdef": 1})
    _made(api, "BR1", "Bracket")
    _made(api, "FR1", "Frame")
    assert "bought part" in api.fails("POST", "/boms", {"sku": "TB1"})
    br = api.post("/boms", {"sku": "BR1"})
    api.put(f"/boms/{br['id']}/lines", [{"sku": "BL1", "qty": 4}])
    api.post(f"/boms/{br['id']}/action", {"action": "release"})
    a = api.post("/boms", {"sku": "FR1"})
    assert a["rev"] == "A" and a["stat"] == "DRAFT"
    api.put(f"/boms/{a['id']}/lines", [{"sku": "TB1", "qty": 2, "scrap": 10}, {"sku": "BR1", "qty": 1}])
    assert "own components" in api.fails("PUT", f"/boms/{a['id']}/lines", [{"sku": "FR1", "qty": 1}])
    a = api.post(f"/boms/{a['id']}/action", {"action": "release"})
    assert a["stat"] == "RELEASED" and a["applies_today"]
    assert "draft" in api.fails("PUT", f"/boms/{a['id']}/lines", [{"sku": "TB1", "qty": 3}])
    # explosion of 10 frames: 22 tubes, 10 brackets, 40 bolts; material cost 22x5x1.2 + 40x0.5x1.2
    ex = api.get("/boms/explode?sku=FR1&qty=10")
    got = {(r["level"], r["sku"]): r["qty"] for r in ex["rows"]}
    assert got == {(1, "TB1"): 22, (1, "BR1"): 10, (2, "BL1"): 40}
    assert ex["material_cost"] == 22 * 5 * 1.2 + 40 * 0.5 * 1.2 and ex["rev"] == "A"
    # rev B for a few days, from tomorrow: 3 tubes
    t = date.today()
    b = api.post(f"/boms/{a['id']}/copy", {"dfrom": (t + timedelta(days=1)).isoformat(), "dto": (t + timedelta(days=5)).isoformat()})
    assert b["rev"] == "B" and len(b["lines"]) == 2
    api.put(f"/boms/{b['id']}/lines", [{"sku": "TB1", "qty": 3}, {"sku": "BR1", "qty": 1}])
    api.post(f"/boms/{b['id']}/action", {"action": "release"})
    on = lambda d: api.get(f"/boms/explode?sku=FR1&qty=1&day={d.isoformat()}")["rev"]
    assert (on(t), on(t + timedelta(days=3)), on(t + timedelta(days=6))) == ("A", "B", "A")
    # a second open revision with the same start cannot be released
    c = api.post(f"/boms/{a['id']}/copy", {})
    assert "same start" in api.fails("POST", f"/boms/{c['id']}/action", {"action": "release"})
    api.delete(f"/boms/{c['id']}")
    # a loop is refused at release
    _made(api, "LP1", "Loop part")
    lp = api.post("/boms", {"sku": "LP1"})
    api.put(f"/boms/{lp['id']}/lines", [{"sku": "FR1", "qty": 1}])
    api.post(f"/boms/{lp['id']}/action", {"action": "release"})
    br2 = api.post(f"/boms/{br['id']}/copy", {"dfrom": (t + timedelta(days=10)).isoformat()})
    api.put(f"/boms/{br2['id']}/lines", [{"sku": "BL1", "qty": 4}, {"sku": "LP1", "qty": 1}])
    assert "Loop" in api.fails("POST", f"/boms/{br2['id']}/action", {"action": "release"})
    # where used: BL1 -> BR1 -> FR1 -> LP1
    wu = api.get("/parts/BL1/where-used")
    assert {(r["level"], r["sku"]) for r in wu["rows"]} >= {(1, "BR1"), (2, "FR1"), (3, "LP1")}
    # a part on a BOM cannot be deleted
    assert "bill(s) of materials" in api.fails("DELETE", "/parts/BL1")


def test_bom_import_creates_drafts_and_leaves_released_alone(api):
    _made(api, "IM1", "Imported assembly")
    for sku in ("IC1", "IC2"):
        api.post("/parts", {"sku": sku, "name": sku, "uni": "u"})
    h = ["sku", "rev", "comp", "qty", "scrap", "batch"]
    rows = [["IM1", "", "IC1", 2, 5, 10], ["IM1", "", "IC2", 1, None, None], ["IM1", "", "NOPE", 1, None, None]]
    c = _imp(api, "BOM", h, rows)
    assert c["counts"]["error"] == 1
    _imp(api, "BOM", h, rows[:2], "run")
    [r] = api.get("/boms?sku=IM1")["revisions"]
    assert r["rev"] == "A" and r["stat"] == "DRAFT" and r["nlines"] == 2 and r["qty"] == 10
    api.post(f"/boms/{r['id']}/action", {"action": "release"})
    c = _imp(api, "BOM", h, [["IM1", "A", "IC1", 3, None, None]])
    assert c["counts"]["error"] == 1                                   # released: never touched


# ─────────────────────────── Manufacturing: cost centres, labour, calendar, routings ───────────────────────────

def test_cost_centres_labour_calendar_capacity_and_routing_cost(api):
    """Turning small: 2 machines x 8 h x 2 shifts x 90 % = 28.8 h a day, 40 / h. Painters: 3 people x 7.5 h, 35 / h.
    A routing for 10 frames: weld 0.5 h setup + 0.2 h each on TURN-S with a machinist; paint 1 h each on PAINT
    with 2 painters. A bank holiday on Monday closes the plant."""
    from datetime import date, timedelta
    r = api.put("/mfg/cost-centres", [
        {"code": "TURN-S", "name": "Turning small", "nmach": 2, "hshift": 8, "nshift": 2, "eff": 90, "rate": 40},
        {"code": "PAINT", "name": "Painting booth", "nmach": 1, "hshift": 8, "nshift": 1, "rate": 25},
        {"code": "SPARE", "name": "Not used", "rate": 1}])
    assert {c["code"]: c["day_hours"] for c in r["ccn"]} == {"PAINT": 8, "SPARE": 8, "TURN-S": 28.8}
    r = api.put("/mfg/labour", [{"code": "MACH", "name": "Machinist", "rate": 45, "npeop": 2, "hday": 8},
                                {"code": "PAINTER", "name": "Painter", "rate": 35, "npeop": 3, "hday": 7.5}])
    monday = date.today() - timedelta(days=date.today().weekday()) + timedelta(weeks=1)
    api.put("/mfg/calendar", [{"dfrom": monday.isoformat(), "hours": 0, "note": "Bank holiday"}])
    cap = api.get(f"/mfg/capacity?start={monday.isoformat()}&weeks=2")
    turn = next(c for c in cap["ccn"] if c["code"] == "TURN-S")["hours"]
    painters = next(c for c in cap["lab"] if c["code"] == "PAINTER")["hours"]
    assert turn == [28.8 * 4, 28.8 * 5] and painters == [22.5 * 4, 22.5 * 5]
    # routing
    _made(api, "RF1", "Routed frame")
    api.post("/parts", {"sku": "RT1", "name": "Tube", "uni": "u"})
    api.post("/parts/RT1/suppliers", {"supplier": "SUP", "price": 10, "cur": "EUR", "fdef": 1})
    b = api.post("/boms", {"sku": "RF1"})
    api.put(f"/boms/{b['id']}/lines", [{"sku": "RT1", "qty": 2}])
    api.post(f"/boms/{b['id']}/action", {"action": "release"})
    rt = api.post("/routings", {"sku": "RF1"})
    assert rt["rev"] == "A"
    assert "unknown cost centre" in api.fails("PUT", f"/routings/{rt['id']}/ops", [{"name": "Weld", "ccn": "NOPE"}])
    rt = api.put(f"/routings/{rt['id']}/ops", [
        {"name": "Weld", "ccn": "TURN-S", "setup": 0.5, "run": 0.2, "labour": [{"lab": "MACH", "setup": 0.5, "run": 0.2}]},
        {"name": "Paint", "ccn": "PAINT", "run": 1, "wait": 1, "labour": [{"lab": "PAINTER", "npeop": 2, "run": 1}]}])
    assert [o["opr"] for o in rt["ops"]] == [10, 20]
    api.post(f"/routings/{rt['id']}/action", {"action": "release"})
    c = api.get("/routings/cost?sku=RF1&qty=10")
    # machine: (0.5 + 2) x 40 + 10 x 25 = 350 · labour: 2.5 x 45 + 10 x 2 x 35 = 812.5
    assert (c["machine"], c["labour"]) == (350, 812.5)
    assert c["days"] == round(2.5 / 14.4 + 10 / 8 + 1, 2)
    ex = api.get("/boms/explode?sku=RF1&qty=10")
    assert ex["material_cost"] == 20 * 10 * 1.2 and ex["machine_cost"] == 350 and ex["labour_cost"] == 812.5
    assert ex["total_cost"] == 240 + 350 + 812.5 and ex["unit_cost"] == round((240 + 350 + 812.5) / 10, 4)
    # the standard cost is the MC pricing base (batch of 1: 24 + 0.7 x 40 + 25 + 0.7 x 45 + 70 = 178.5)
    pr = api.get(f"/pricing/price?sku=RF1&loc_id={api.W1}")
    assert pr["bases"]["MC"] == 24 + 0.7 * 40 + 25 + 0.7 * 45 + 70
    # a cost centre used by a routing cannot be removed; an unused one can
    keep = [{"id": x["id"], "code": x["code"], "name": x["name"], "nmach": x["nmach"], "hshift": x["hshift"],
             "nshift": x["nshift"], "eff": x["eff"], "rate": x["rate"]} for x in api.get("/mfg/resources")["ccn"]]
    assert "used by routings" in api.fails("PUT", "/mfg/cost-centres", [k for k in keep if k["code"] != "PAINT"])
    assert [c["code"] for c in api.put("/mfg/cost-centres", [k for k in keep if k["code"] != "SPARE"])["ccn"]] == ["PAINT", "TURN-S"]
    assert "draft" in api.fails("PUT", f"/routings/{rt['id']}/ops", [])
    cp = api.post(f"/routings/{rt['id']}/copy", {})
    assert cp["rev"] == "B" and len(cp["ops"]) == 2 and cp["ops"][1]["labour"][0]["npeop"] == 2


# ─────────────────────────── Manufacturing orders ───────────────────────────

def _mo_world(api):
    """Cost centre MOC (1 machine, 8 h, 50 / h), labour MOL (30 / h); MF1 = 2 x MC1 + 4 x MC2 (backflushed on op 10);
    routing: op 10 on MOC 1 h setup + 0.5 h each with a machinist 0.5 h each, op 20 on MOC 0.25 h each."""
    res = api.get("/mfg/resources")
    if not any(c["code"] == "MOC" for c in res["ccn"]):
        ccn = [{k: c[k] for k in ("id", "code", "name", "nmach", "hshift", "nshift", "eff", "rate")} for c in res["ccn"]]
        api.put("/mfg/cost-centres", ccn + [{"code": "MOC", "name": "MO centre", "nmach": 1, "hshift": 8, "nshift": 1, "rate": 50}])
        lab = [{k: c[k] for k in ("id", "code", "name", "rate", "npeop", "hday")} for c in res["lab"]]
        api.put("/mfg/labour", lab + [{"code": "MOL", "name": "MO machinist", "rate": 30}])
    for sku in ("MC1", "MC2"):
        api.post("/parts", {"sku": sku, "name": sku, "uni": "u"})
        api.post(f"/parts/{sku}/suppliers", {"supplier": "SUP", "price": 10 if sku == "MC1" else 2, "cur": "EUR", "fdef": 1})
    _made(api, "MF1", "Made frame")
    api.post("/movements", {"type": "AI", "loc_id": api.W1, "note": "setup", "lines": [
        {"sku": "MC1", "qty": 50, "val": 12, "bin": "A1"}, {"sku": "MC2", "qty": 100, "val": 2.5}]})
    b = api.post("/boms", {"sku": "MF1"})
    api.put(f"/boms/{b['id']}/lines", [{"sku": "MC1", "qty": 2}, {"sku": "MC2", "qty": 4, "fbfl": 1, "opr": 10}])
    api.post(f"/boms/{b['id']}/action", {"action": "release"})
    r = api.post("/routings", {"sku": "MF1"})
    api.put(f"/routings/{r['id']}/ops", [
        {"name": "Machine", "ccn": "MOC", "setup": 1, "run": 0.5, "labour": [{"lab": "MOL", "run": 0.5}]},
        {"name": "Finish", "ccn": "MOC", "run": 0.25}])
    api.post(f"/routings/{r['id']}/action", {"action": "release"})


def test_manufacturing_order_pick_report_receive_and_close(api):
    from datetime import date, timedelta
    _mo_world(api)
    due = date.today() + timedelta(weeks=3)
    due = due + timedelta(days=(2 - due.weekday()) % 7)                       # a Wednesday
    assert "bought part" in api.fails("POST", "/mo", {"sku": "MC1", "qty": 1, "loc_id": api.W1})
    mo = api.post("/mo", {"sku": "MF1", "qty": 12, "loc_id": api.W1, "due": due.isoformat()})
    assert mo["num"].startswith("MO") and mo["stat"] == "DRAFT" and mo["bom_rev"] == "A" and mo["rtg_rev"] == "A"
    assert {c["sku"]: c["qty"] for c in mo["components"]} == {"MC1": 24, "MC2": 48}
    mo = api.patch(f"/mo/{mo['id']}", {"qty": 10})
    comp = {c["sku"]: c for c in mo["components"]}
    assert (comp["MC1"]["qty"], comp["MC2"]["qty"], comp["MC2"]["fbfl"], comp["MC2"]["opr"]) == (20, 40, 1, 10)
    # schedule: op 20 ends on the due day, op 10 (6 h on an 8 h machine) the working day before
    assert mo["mdue"] == due.isoformat() and mo["ops"][1]["dend"] == due.isoformat()
    assert mo["ops"][0]["dend"] == (due - timedelta(days=1)).isoformat() == mo["mstart"]
    # planned cost: machine (1 + 5 + 2.5) x 50, labour 5 x 30
    ex = api.get("/boms/explode?sku=MF1&qty=10")
    assert mo["cost"]["plan"] == {"materials": ex["material_cost"], "machine": 425, "labour": 150,
                                  "total": ex["material_cost"] + 575}
    assert "not released" in api.fails("POST", f"/mo/{mo['id']}/report", {"opr": 10, "qgood": 1})
    mo = api.post(f"/mo/{mo['id']}/action", {"action": "release"})
    assert mo["stat"] == "CONFIRMED"
    assert "released" in api.fails("PATCH", f"/mo/{mo['id']}", {"qty": 5})
    # the storeman's list: only MC1 (MC2 is backflushed), picked 18 of 20
    api.put("/picking/locations", {"ids": [api.W1]})
    try:
        assert "uses picking" in api.fails("POST", f"/mo/{mo['id']}/issue", {})
        [tp] = [t for t in api.get(f"/mo/to-pick?loc_id={api.W1}") if t["id"] == mo["id"]]
        assert tp["lines"] == [{"sku": "MC1", "opr": None, "to_pick": 20, "available": 20}]
        r = api.post(f"/mo/{mo['id']}/picking", {})
        assert [p["num"] for p in api.get(f"/picking?loc_id={api.W1}&src=MO")] == [r["picking"]["num"]]
        pk = api.get(f"/picking/{r['picking']['id']}")
        assert [(l["sku"], l["bin"], l["qty"]) for l in pk["lines"]] == [("MC1", "A1", 20)] and pk["src_type"] == "MO"
        listed = [p for p in api.get(f"/picking?loc_id={api.W1}") if p["id"] == pk["id"]][0]
        assert listed["customer_name"] == "Production of MF1"
        code, page = api.print_page(f"/print/picking/{pk['id']}")
        assert code == 200 and "Production" in page
        assert "moved" in api.fails("POST", f"/mo/{mo['id']}/action", {"action": "plan"})
        assert "Picking list" in api.fails("POST", f"/mo/{mo['id']}/action", {"action": "close"})
        done = api.post(f"/picking/{pk['id']}/done", {"lines": [{"line": 1, "qty": 18}]})
        assert done["stat"] == "DONE" and done["delivery"]["num"].startswith("MI") and done["short"] == ["MC1 2"]
        code, page = api.print_page(f"/print/move/{done['delivery']['id']}")       # the issue note, not a delivery
        assert code == 200 and "Material issue" in page and done["delivery"]["num"] in page and "MC1" in page
    finally:
        api.put("/picking/locations", {"ids": []})
    mo = api.get(f"/mo/{mo['id']}")
    c1 = [c for c in mo["components"] if c["sku"] == "MC1"][0]
    assert mo["stat"] == "PARTIAL" and (c1["issued"], c1["to_issue"]) == (18, 2)
    mo = api.post(f"/mo/{mo['id']}/issue", {})                               # the 2 short, straight from the order
    assert [c["issued"] for c in mo["components"] if c["sku"] == "MC1"] == [20]
    assert avail(api, "MC1", api.W1)["onhand"] == 30
    # op 10 done: no receipt yet, MC2 backflushed (40), planned hours by default
    mo = api.post(f"/mo/{mo['id']}/report", {"opr": 10, "qgood": 10})
    assert len(mo["posted"]) == 1 and mo["posted"][0].startswith("MI")
    assert avail(api, "MC2", api.W1)["onhand"] == 60
    op10 = mo["ops"][0]
    assert (op10["good"], op10["mh"], op10["lh"]) == (10, 6, 5)
    # op 20: 6 good received at the planned unit cost, then cancelled, then 10
    mo = api.post(f"/mo/{mo['id']}/report", {"opr": 20, "qgood": 6})
    assert mo["received"] == 6 and avail(api, "MF1", api.W1)["onhand"] == 6
    rep = [r for r in mo["reports"] if r["opr"] == 20][0]
    mo = api.post(f"/mo/{mo['id']}/report/{rep['id']}/cancel")
    assert mo["received"] == 0 and avail(api, "MF1", api.W1)["onhand"] == 0
    mo = api.post(f"/mo/{mo['id']}/report", {"opr": 20, "qgood": 10, "mh": 3})
    assert mo["received"] == 10 and mo["ops"][1]["mh"] == 3
    # close: actual = issued 20 x 12 + 40 x 2.5 + machine (6 + 3) x 50 + labour 5 x 30; the variance goes on stock
    actual = 240 + 100 + 450 + 150
    assert mo["cost"]["actual"]["total"] == actual
    mo = api.post(f"/mo/{mo['id']}/action", {"action": "close"})
    assert mo["stat"] == "CLOSED" and mo["cost"]["variance"] == round(actual - mo["cost"]["received_value"], 4)
    stock = [s for s in api.get("/stock/MF1") if s["loc_id"] == api.W1][0]
    assert abs(stock["val"] - actual / 10) < 1e-4
    assert "not released" in api.fails("POST", f"/mo/{mo['id']}/issue", {})
    # a planned order can be cancelled
    m2 = api.post("/mo", {"sku": "MF1", "qty": 1, "loc_id": api.W1})
    assert api.post(f"/mo/{m2['id']}/action", {"action": "cancel"})["stat"] == "CANCELLED"
    assert [m["num"] for m in api.get("/mo?stat=OPEN&sku=MF1")] == []


def test_manufacturing_order_from_a_sales_order_line(api):
    if not any(m for m in api.get("/mfg/resources")["ccn"] if m["code"] == "MOC") or not api.get("/boms?sku=MF1")["revisions"]:
        _mo_world(api)
    so = so_with(api, "CUS", [{"sku": "MF1", "qty": 3, "price": 500}])
    line = [l for l in so["lines"] if l["sku"] == "MF1"][0]
    mo = api.post("/mo", {"so_line": line["id"]})
    assert (mo["mqty"], mo["so_num"], mo["trd_code"], mo["loc"]) == (3, so["num"], "CUS", api.W1)
    assert [m["id"] for m in api.get(f"/mo?so={so['id']}")] == [mo["id"]]
    assert "bought part" in api.fails("POST", "/mo", {"so_line": line["id"], "sku": "MC1"})
    # the sales order shows the order made for its line
    so = api.get(f"/sales/{so['id']}")
    assert [m["num"] for m in [l for l in so["lines"] if l["sku"] == "MF1"][0]["mos"]] == [mo["num"]]


def test_capacity_load_firm_planned_late_and_reschedule(api):
    """CAPC: 1 machine x 8 h, 5 days = 40 h a week; CAPL: 1 person x 8 h. CF1 takes 1 machine h + 1 labour h each."""
    from datetime import date, timedelta
    res = api.get("/mfg/resources")
    api.put("/mfg/cost-centres", [{k: c[k] for k in ("id", "code", "name", "nmach", "hshift", "nshift", "eff", "rate")}
                                  for c in res["ccn"]] + [{"code": "CAPC", "name": "Capacity centre", "rate": 10}])
    api.put("/mfg/labour", [{k: c[k] for k in ("id", "code", "name", "rate", "npeop", "hday")} for c in res["lab"]]
            + [{"code": "CAPL", "name": "Capacity labour", "rate": 20}])
    api.post("/parts", {"sku": "CC1", "name": "Cap comp", "uni": "u"})
    _made(api, "CF1", "Cap frame")
    b = api.post("/boms", {"sku": "CF1"})
    api.put(f"/boms/{b['id']}/lines", [{"sku": "CC1", "qty": 1}])
    api.post(f"/boms/{b['id']}/action", {"action": "release"})
    r = api.post("/routings", {"sku": "CF1"})
    api.put(f"/routings/{r['id']}/ops", [{"name": "Make", "ccn": "CAPC", "run": 1, "labour": [{"lab": "CAPL", "run": 1}]}])
    api.post(f"/routings/{r['id']}/action", {"action": "release"})
    monday = date.today() - timedelta(days=date.today().weekday()) + timedelta(weeks=5)
    due = monday + timedelta(days=2)                                         # Wednesday, 5 weeks out
    m1 = api.post("/mo", {"sku": "CF1", "qty": 60, "loc_id": api.W1, "due": due.isoformat()})
    assert m1["mstart"] == (monday - timedelta(days=7)).isoformat()        # 8 working days back: Mon to Wed next week
    api.post(f"/mo/{m1['id']}/action", {"action": "release"})
    m2 = api.post("/mo", {"sku": "CF1", "qty": 20, "loc_id": api.W1, "due": due.isoformat()})
    late = api.post("/mo", {"sku": "CF1", "qty": 4, "loc_id": api.W1, "due": (date.today() - timedelta(days=7)).isoformat()})
    ld = api.get(f"/mfg/load?start={(monday - timedelta(weeks=1)).isoformat()}&weeks=2")
    c = next(x for x in ld["ccn"] if x["code"] == "CAPC")
    assert c["cap"] == [40, 40] and c["firm"] == [37.5, 22.5] and c["planned"] == [0, 20]
    assert c["load"] == [37.5, 42.5] and c["over"] == [1] and c["pct"] == [94, 106] and c["late"] == 4
    l = next(x for x in ld["lab"] if x["code"] == "CAPL")
    assert l["load"] == [37.5, 42.5]
    assert {o["num"]: o["hours"] for o in c["orders"]} == {m1["num"]: [37.5, 22.5], m2["num"]: [0, 20], late["num"]: [0, 0]}
    # 10 made on the released one: 50 h left, spread the same way
    api.post(f"/mo/{m1['id']}/report", {"opr": 10, "qgood": 10})
    c = next(x for x in api.get(f"/mfg/load?start={(monday - timedelta(weeks=1)).isoformat()}&weeks=2")["ccn"] if x["code"] == "CAPC")
    assert round(sum(c["firm"]), 2) == 50
    # level it: the planned one a week later, the released one re-dated (its components stay)
    api.patch(f"/mo/{m2['id']}", {"due": (due + timedelta(weeks=1)).isoformat()})
    m1b = api.patch(f"/mo/{m1['id']}", {"due": (due + timedelta(days=2)).isoformat()})
    assert m1b["mdue"] == (due + timedelta(days=2)).isoformat() and m1b["components"][0]["qty"] == 60
    assert "only its dates" in api.fails("PATCH", f"/mo/{m1['id']}", {"qty": 5})
    c = next(x for x in api.get(f"/mfg/load?start={(monday - timedelta(weeks=1)).isoformat()}&weeks=3")["ccn"] if x["code"] == "CAPC")
    assert c["planned"] == [0, 0, 20] and not c["over"]
    for m in (m2, late):
        api.post(f"/mo/{m['id']}/action", {"action": "cancel"})


def test_manufacturing_costs_wip_and_variances(api):
    if not api.get("/mo?stat=CLOSED&sku=MF1"):
        test_manufacturing_order_pick_report_receive_and_close(api)
    d = api.get("/mo/costs")
    closed = [r for r in d["closed"] if r["msku"] == "MF1"]
    assert closed and closed[0]["mclo"] and closed[0]["variance"] == round(closed[0]["actual"]["total"] - closed[0]["received_value"], 4)
    assert d["variance_total"] == round(sum(r["variance"] or 0 for r in d["closed"]), 2)
    for r in d["wip"]:
        assert r["stat"] in ("CONFIRMED", "PARTIAL") and r["wip"] == round(r["actual"]["total"] - r["received_value"], 4)


def test_reorder_make_lines_and_production_demand(api):
    """A made part under a min / max rule comes up as MAKE; planned orders count as supply of it and as demand
    for its components, which come up to buy for the orders that need them."""
    api.post("/parts", {"sku": "RMC1", "name": "Reorder comp", "uni": "u"})
    api.post("/parts/RMC1/suppliers", {"supplier": "SUP", "price": 3, "cur": "EUR", "fdef": 1})
    _made(api, "RMF1", "Reorder made")
    b = api.post("/boms", {"sku": "RMF1"})
    api.put(f"/boms/{b['id']}/lines", [{"sku": "RMC1", "qty": 2}])
    api.post(f"/boms/{b['id']}/action", {"action": "release"})
    api.put(f"/parts/RMF1/rules/{api.W1}", {"res": 31, "par1": 5, "par2": 20})
    [r] = _reorder(api, "RMF1")
    assert r["make"] and r["make_ok"] and r["supplier"] == "MAKE" and r["suppliers"] == [] and r["qty_proposed"] == 20
    out = api.post("/mo/from-reorder", {"lines": [{"sku": "RMF1", "loc_id": api.W1, "qty": 20}]})
    [m] = out["created"]
    assert m["qty"] == 20 and out["errors"] == []
    assert _reorder(api, "RMF1") == []                                       # the planned order covers it
    [c] = _reorder(api, "RMC1")
    assert c["source"] == "SO" and c["qres"] == 40 and c["mo_nums"] == [m["num"]] and c["qty_proposed"] == 40
    assert "Manufacturing order" in c["reason"] and c["supplier"] == "SUP"
    assert "RMC1" in api.fails("POST", "/mo/from-reorder", {"lines": [{"sku": "RMC1", "loc_id": api.W1, "qty": 1}]})
    api.post(f"/mo/{m['id']}/action", {"action": "cancel"})
    api.put(f"/parts/RMF1/rules/{api.W1}", {"res": 0})


def test_mrp_explodes_levels_nets_stock_lots_leads_and_expedites(api):
    """At W2: frame MPF = 2 x sub-assembly MPS + 1 x bought MPB1; MPS = 3 x bought MPB2 (minimum 50).
    A customer orders 10 MPF in 3 weeks. MPS has 4 in stock, MPB2 10."""
    from datetime import date, timedelta
    api.post("/third-parties", {"code": "MSP", "name": "MRP supplier", "role": "S", "lead": 5})
    for sku in ("MPB1", "MPB2"):
        api.post("/parts", {"sku": sku, "name": sku, "uni": "u"})
    api.post("/parts/MPB1/suppliers", {"supplier": "MSP", "price": 4, "cur": "EUR", "fdef": 1})
    api.post("/parts/MPB2/suppliers", {"supplier": "MSP", "price": 1, "cur": "EUR", "fdef": 1, "moq": 50})
    _made(api, "MPS", "MRP sub-assembly")
    _made(api, "MPF", "MRP frame")
    for sku, lines in (("MPS", [{"sku": "MPB2", "qty": 3}]), ("MPF", [{"sku": "MPS", "qty": 2}, {"sku": "MPB1", "qty": 1}])):
        b = api.post("/boms", {"sku": sku})
        api.put(f"/boms/{b['id']}/lines", lines)
        api.post(f"/boms/{b['id']}/action", {"action": "release"})
    api.post("/movements", {"type": "AI", "loc_id": api.W2, "note": "mrp", "lines": [
        {"sku": "MPS", "qty": 4, "val": 20}, {"sku": "MPB2", "qty": 10, "val": 1}]})
    need = date.today() + timedelta(days=21)
    so = api.post("/sales", {"type": "SO", "customer": "CUS", "loc_id": api.W2})
    so = api.post(f"/sales/{so['id']}/lines", {"sku": "MPF", "qty": 10, "price": 100, "dneed": need.isoformat()})
    api.post(f"/sales/{so['id']}/action", {"action": "confirm"})

    def run():
        d = api.get(f"/mrp?loc_id={api.W2}&weeks=8")
        return d, {p["sku"]: p for p in d["planned"] if p["sku"].startswith("MP")}
    d, pl = run()
    assert (pl["MPF"]["action"], pl["MPF"]["qty"], pl["MPF"]["due"], pl["MPF"]["llc"]) == ("MAKE", 10, need.isoformat(), 0)
    assert (pl["MPS"]["qty"], pl["MPS"]["llc"]) == (16, 1)                         # 20 needed, 4 in stock
    assert (pl["MPB1"]["action"], pl["MPB1"]["supplier"], pl["MPB1"]["qty"]) == ("BUY", "MSP", 10)
    assert pl["MPB1"]["start"] == (need - timedelta(days=5)).isoformat()          # supplier lead time
    assert (pl["MPB2"]["need"], pl["MPB2"]["qty"], pl["MPB2"]["llc"]) == (38, 50, 2)  # 48 - 10, minimum 50
    assert pl["MPF"]["pegging"][0]["type"] == "SO" and pl["MPS"]["pegging"][0]["type"] == "PLN"
    t = d["parts"][f"MPB2|{api.W2}"]
    assert t["onhand"] == 10 and sum(t["gross"]) == 48 and sum(t["planned"]) == 50 and t["projected"][-1] == 12
    # a PO for MPB1 due after the need: pulled in, nothing new planned
    api.post("/purchase-orders/from-reorder", {"lines": [{"sku": "MPB1", "loc_id": api.W2, "qty": 10, "supplier": "MSP",
                                                          "dneed": (need + timedelta(days=14)).isoformat()}]})
    d, pl = run()
    assert "MPB1" not in pl
    [ex] = [m for m in d["messages"] if m["type"] == "EXPEDITE" and m["sku"] == "MPB1"]
    assert ex["to"] == need.isoformat()
    # firm the frame: the planned MO is now supply (and its components demand) — nothing more for MPF
    api.post("/mo/from-reorder", {"lines": [{"sku": "MPF", "loc_id": api.W2, "qty": 10, "due": need.isoformat()}]})
    d, pl = run()
    assert "MPF" not in pl and pl["MPS"]["qty"] == 16 and pl["MPB2"]["qty"] == 50
    # a part with a restocking rule is left to Stock reordering
    api.put(f"/parts/MPB2/rules/{api.W2}", {"res": 31, "par1": 1, "par2": 5})
    d, pl = run()
    assert "MPB2" not in pl and d["parts"][f"MPB2|{api.W2}"]["ruled"]
    assert any(m["type"] == "RULE" and m["sku"] == "MPB2" for m in d["messages"])
    api.put(f"/parts/MPB2/rules/{api.W2}", {"res": 0})


def test_sop_review_plans_inventory_rough_cut_scenarios_and_decisions(api):
    """Family SOPFAM = made part SF1 (2 h run + 1 h setup per batch of 1 on SOPC). 10 in stock, 4 delivered this month,
    3 ordered for next month. Official plan next month: demand 20, supply 15."""
    from datetime import date, timedelta
    res = api.get("/mfg/resources")
    api.put("/mfg/cost-centres", [{k: c[k] for k in ("id", "code", "name", "nmach", "hshift", "nshift", "eff", "rate")}
                                  for c in res["ccn"]] + [{"code": "SOPC", "name": "S&OP centre", "rate": 10}])
    api.post("/parts", {"sku": "SC1", "name": "S&OP comp", "uni": "u"})
    api.post("/parts", {"sku": "SF1", "name": "S&OP product", "uni": "u", "ptyp": "M", "ctg": "SOPFAM"})
    b = api.post("/boms", {"sku": "SF1"})
    api.put(f"/boms/{b['id']}/lines", [{"sku": "SC1", "qty": 1}])
    api.post(f"/boms/{b['id']}/action", {"action": "release"})
    r = api.post("/routings", {"sku": "SF1"})
    api.put(f"/routings/{r['id']}/ops", [{"name": "Make", "ccn": "SOPC", "setup": 1, "run": 2}])
    api.post(f"/routings/{r['id']}/action", {"action": "release"})
    api.post("/movements", {"type": "AI", "loc_id": api.W1, "note": "sop", "lines": [{"sku": "SF1", "qty": 10, "val": 50}]})
    so = so_with(api, "CUS", [{"sku": "SF1", "qty": 4, "price": 100}])
    deliver(api, "CUS", [l for l in so["lines"] if l["sku"] == "SF1"][0]["id"], 4)
    nxt = (date.today().replace(day=1) + timedelta(days=32)).replace(day=10)
    so_with(api, "CUS", [{"sku": "SF1", "qty": 3, "price": 100, "dneed": nxt.isoformat()}])
    assert any(f["fam"] == "SOPFAM" for f in api.get("/sop/families"))
    ym, ym2 = date.today().strftime("%Y-%m"), nxt.strftime("%Y-%m")
    api.put("/sop/plan", {"fam": "SOPFAM", "rows": [{"ym": ym2, "dem": 20, "sup": 15}]})
    rv = api.get("/sop/review?fam=SOPFAM&past=2&future=3")
    rows = {r["ym"]: r for r in rv["rows"]}
    assert rows[ym]["sales_q"] == 4 and rows[ym]["inv_q"] == 6 and rows[ym]["sales_v"] == 400
    assert (rows[ym2]["orders_q"], rows[ym2]["dem_used"], rows[ym2]["sup_used"], rows[ym2]["inv_q"]) == (3, 20, 15, 1)
    assert rv["unit_cost"] == 50 and rows[ym2]["inv_v"] == 50
    [rc] = [x for x in rv["rccp"] if x["code"] == "SOPC"]
    assert rc["hpu"] == 3 and rc["load"][1] == 45
    whole = api.get("/sop/rccp?future=3")
    [t] = [x for x in whole["rows"] if x["code"] == "SOPC"]
    assert t["load"][1] == 45 and t["fams"][0]["fam"] == "SOPFAM"
    # a what-if: more demand, same supply
    base = [s for s in api.get("/sop/scenarios") if s["fbase"]][0]
    wi = api.post("/sop/scenarios", {"name": "Big customer wins", "copy_from": base["id"]})
    api.put("/sop/plan", {"sops": wi["id"], "fam": "SOPFAM", "rows": [{"ym": ym2, "dem": 40, "sup": 15}]})
    cmp = api.get(f"/sop/compare?ids={base['id']},{wi['id']}&future=3")
    a, b2 = cmp["scenarios"]
    assert b2["totals"]["dem"][1] - a["totals"]["dem"][1] == 20
    assert "official plan" in api.fails("DELETE", f"/sop/scenarios/{base['id']}")
    api.patch(f"/sop/scenarios/{wi['id']}", {"fbase": True})
    assert [s["name"] for s in api.get("/sop/scenarios") if s["fbase"]] == ["Big customer wins"]
    api.patch(f"/sop/scenarios/{base['id']}", {"fbase": True})
    api.delete(f"/sop/scenarios/{wi['id']}")
    # the decision log
    d = api.post("/sop/decisions", {"fam": "SOPFAM", "txt": "Add a Saturday shift on SOPC in " + ym2, "owner": "Plant manager",
                                    "due": nxt.isoformat()})
    assert [x["id"] for x in api.get("/sop/decisions?stat=OPEN&fam=SOPFAM")] == [d["id"]]
    assert api.patch(f"/sop/decisions/{d['id']}", {"stat": "DONE"})["dclo"]


def test_lot_and_serial_numbers_fefo_checks_and_trace(api):
    """TL1 tracked by lot, TS1 by serial; TF1 (serial) made from 2 x TL1."""
    api.post("/parts", {"sku": "TL1", "name": "Lot part", "uni": "u", "trk": "L"})
    api.post("/parts", {"sku": "TS1", "name": "Serial part", "uni": "u", "trk": "S"})
    mv = lambda typ, sku, qty, nums=None, ok=True: api._do("POST", "/movements", {"type": typ, "loc_id": api.W1, "note": "trk",
        "lines": [{"sku": sku, "qty": qty, "val": 5, "nums": nums}]}, ok=ok)
    mv("AI", "TL1", 30, "L1:10@2027-01-31; L2:20@2026-12-31")
    assert "add up to" in mv("AI", "TL1", 5, "L3:2; L4:2", ok=False)["detail"]
    mv("AO", "TL1", 5)                                                     # FEFO: the lot expiring first
    lots = {r["num"]: r["qty"] for r in api.get("/parts/TL1/lots")["rows"]}
    assert lots == {"L2": 15, "L1": 10}
    mv("AI", "TS1", 3, "S1, S2, S3")
    assert "already in stock" in mv("AI", "TS1", 1, "S1", ok=False)["detail"]
    assert "2 serial number(s) for 3" in mv("AI", "TS1", 3, "S7, S8", ok=False)["detail"]
    g = mv("AI", "TS1", 2)                                                 # numbers made from the document
    nums = sorted(r["num"] for r in api.get("/parts/TS1/lots")["rows"])
    assert nums == sorted(["S1", "S2", "S3", g["num"] + "-001", g["num"] + "-002"])
    so = so_with(api, "CUS", [{"sku": "TS1", "qty": 2, "price": 10}])
    orl = [l for l in so["lines"] if l["sku"] == "TS1"][0]["id"]
    d = api._do("POST", "/deliveries", {"customer": "CUS", "loc_id": api.W1, "lines": [{"orl": orl, "qty": 1, "nums": "S9"}]}, ok=False)
    assert "S9" in d["detail"]
    api.post("/deliveries", {"customer": "CUS", "loc_id": api.W1, "lines": [{"orl": orl, "qty": 1, "nums": "S2"}]})
    assert "S2" not in {r["num"] for r in api.get("/parts/TS1/lots")["rows"]}
    # made: 2 x TF1 from 4 x TL1 lot L1, serials F-001 / F-002
    _made(api, "TF1", "Traced frame")
    api.patch("/parts/TF1", {"trk": "S"})
    b = api.post("/boms", {"sku": "TF1"})
    api.put(f"/boms/{b['id']}/lines", [{"sku": "TL1", "qty": 2}])
    api.post(f"/boms/{b['id']}/action", {"action": "release"})
    m = api.post("/mo", {"sku": "TF1", "qty": 2, "loc_id": api.W1})
    api.post(f"/mo/{m['id']}/action", {"action": "release"})
    c = m["components"][0]["id"]
    api.post(f"/mo/{m['id']}/issue", {"lines": [{"orl": c, "qty": 4, "nums": "L1:4"}]})
    api.post(f"/mo/{m['id']}/report", {"qgood": 2, "nums": "F-001, F-002"})
    so2 = so_with(api, "CUS", [{"sku": "TF1", "qty": 1, "price": 99}])
    api.post("/deliveries", {"customer": "CUS", "loc_id": api.W1, "lines": [
        {"orl": [l for l in so2["lines"] if l["sku"] == "TF1"][0]["id"], "qty": 1, "nums": "F-001"}]})
    back = api.get("/trace?sku=TF1&num=F-001")
    assert [m_["type"] for m_ in back["moves"]] == ["MR", "DC"] and back["moves"][1]["trd_code"] == "CUS"
    assert [(x["sku"], x["num"], x["via"]) for x in back["backward"]] == [("TL1", "L1", m["num"])]
    fwd = api.get("/trace?sku=TL1&num=L1")
    assert sorted(x["num"] for x in fwd["forward"]) == ["F-001", "F-002"]
    assert any(mv_["type"] == "DC" for x in fwd["forward"] for mv_ in x["moves"])      # recall: who has it
    assert {r["num"] for r in api.get("/trace/search?q=F-00")} == {"F-001", "F-002"}
    assert "not tracked" in mv("AI", "P100", 1, "X1", ok=False)["detail"]


def test_ddmrp_for_made_parts_lead_time_decoupling_and_dependent_demand(api):
    """DMF (made, 8 h on an 8 h a day centre = 1 working day -> 2 calendar days) from DMC (bought, 5 days).
    Unbuffered component: DLT = 2 + 5. Once DMC is buffered too, it decouples: DLT = 2."""
    res = api.get("/mfg/resources")
    api.put("/mfg/cost-centres", [{k: c[k] for k in ("id", "code", "name", "nmach", "hshift", "nshift", "eff", "rate")}
                                  for c in res["ccn"]] + [{"code": "DDC", "name": "DDMRP centre", "rate": 10}])
    api.post("/parts", {"sku": "DMC", "name": "DDMRP comp", "uni": "u"})
    api.post("/parts/DMC/suppliers", {"supplier": "SUP", "price": 2, "cur": "EUR", "fdef": 1, "lead": 5})
    _made(api, "DMF", "DDMRP made")
    b = api.post("/boms", {"sku": "DMF"})
    api.put(f"/boms/{b['id']}/lines", [{"sku": "DMC", "qty": 1}])
    api.post(f"/boms/{b['id']}/action", {"action": "release"})
    r = api.post("/routings", {"sku": "DMF"})
    api.put(f"/routings/{r['id']}/ops", [{"name": "Make", "ccn": "DDC", "run": 8}])
    api.post(f"/routings/{r['id']}/action", {"action": "release"})
    _ddmrp_base(api)
    api.put(f"/parts/DMF/rules/{api.W1}", {"res": 60, "par1": 3, "par2": 2})
    b = _buf(api, "DMF")
    assert b["dlt"] == 7 and "via DMC" in b["dlt_how"]
    [line] = _reorder(api, "DMF")
    assert line["supplier"] == "MAKE" and line["buffer"]
    api.put(f"/parts/DMC/rules/{api.W1}", {"res": 60, "par1": 3, "par2": 1})
    assert _buf(api, "DMF")["dlt"] == 2
    # the components of a manufacturing order starting today are qualified demand on the component's buffer
    before = _buf(api, "DMC")["qd"]
    m = api.post("/mo", {"sku": "DMF", "qty": 3, "loc_id": api.W1, "start": date_today()})
    assert _buf(api, "DMC")["qd"] == before + 3
    api.post(f"/mo/{m['id']}/action", {"action": "cancel"})
    for sku in ("DMF", "DMC"):
        api.put(f"/parts/{sku}/rules/{api.W1}", {"res": 0})


def date_today():
    from datetime import date
    return date.today().isoformat()


def test_subcontracted_operation_cost_lead_po_and_report(api):
    api.post("/third-parties", {"code": "SBC", "name": "Painting subcontractor", "role": "M", "lead": 3})
    res = api.get("/mfg/resources")
    if not res["ccn"] or not res["lab"]:
        api.put("/mfg/cost-centres", [{k: c[k] for k in ("id", "code", "name", "nmach", "hshift", "nshift", "eff", "rate")}
                                      for c in res["ccn"]] + [{"code": "SBX", "name": "Follow-up", "rate": 0}])
        api.put("/mfg/labour", [{k: c[k] for k in ("id", "code", "name", "rate", "npeop", "hday")} for c in res["lab"]]
                + [{"code": "SBL", "name": "Any", "rate": 1}])
        res = api.get("/mfg/resources")
    ccn = res["ccn"][0]["code"]
    api.post("/parts", {"sku": "SBR", "name": "Sub raw", "uni": "u"})
    api.post("/parts/SBR/suppliers", {"supplier": "SUP", "price": 1, "cur": "EUR", "fdef": 1})
    _made(api, "SBF", "Subcontracted frame")
    b = api.post("/boms", {"sku": "SBF"})
    api.put(f"/boms/{b['id']}/lines", [{"sku": "SBR", "qty": 1}])
    api.post(f"/boms/{b['id']}/action", {"action": "release"})
    r = api.post("/routings", {"sku": "SBF"})
    assert "no labour of ours" in api.fails("PUT", f"/routings/{r['id']}/ops", [
        {"name": "Paint", "ccn": ccn, "sub": "SBC", "sprice": 7, "slead": 3, "labour": [{"lab": res["lab"][0]["code"], "run": 1}]}])
    assert "not a subcontractor" in api.fails("PUT", f"/routings/{r['id']}/ops", [{"name": "Paint", "ccn": ccn, "sub": "CUS", "sprice": 7}])
    rt = api.put(f"/routings/{r['id']}/ops", [{"name": "Paint", "ccn": ccn, "sub": "SBC", "sprice": 7, "slead": 3}])
    assert rt["ops"][0]["sub_code"] == "SBC"
    api.post(f"/routings/{r['id']}/action", {"action": "release"})
    c = api.get("/routings/cost?sku=SBF&qty=5")
    assert (c["subcontract"], c["machine"], c["labour"], c["days"]) == (35, 35, 0, 3)
    m = api.post("/mo", {"sku": "SBF", "qty": 5, "loc_id": api.W1})
    assert m["cost"]["plan"]["machine"] == 35
    api.post(f"/mo/{m['id']}/action", {"action": "release"})
    out = api.post(f"/mo/{m['id']}/subcontract", {"opr": 10})
    po = api.get(f"/purchase-orders/{out['po']['id']}")
    assert po["stat"] == "DRAFT"
    [fee] = [l for l in po["lines"] if l["ltyp"] == "F"]
    assert fee["qty"] == 5 and fee["price"] == 7
    assert "already" in api.fails("POST", f"/mo/{m['id']}/subcontract", {"opr": 10})
    assert api.get(f"/mo/{m['id']}")["ops"][0]["sub_po"] == out["po"]["num"]
    # back from the subcontractor: reported, its cost is the price x quantity, no hours of ours
    rep = api.post(f"/mo/{m['id']}/report", {"opr": 10, "qgood": 5})
    assert rep["cost"]["actual"]["machine"] == 35 and rep["ops"][0]["mh"] == 0 and rep["received"] == 5
    ld = api.get("/mfg/load?weeks=4")
    assert not any(o["id"] == m["id"] for row in ld["ccn"] for o in row["orders"])


# ─────────────────────────── Kits (standard jobs) ───────────────────────────

def _kit_world(api):
    """Kit KS250 "250 h service": 2 x P100 + 1 x P200 and 1.5 h of a mechanic per kit,
    flat rate 120. Mechanic: cost 40 / h, sold 70 / h."""
    if [x for x in api.get("/parts/search?sku=KS250")["results"] if x["sku"] == "KS250"]:
        return
    r = api.get("/mfg/resources")
    api.put("/mfg/cost-centres", [dict(c, loc=c.get("loc_full")) for c in r["ccn"]] +
            [{"code": "WSHOP", "name": "Workshop", "rate": 0}])
    api.put("/mfg/labour", r["lab"] + [{"code": "MECH", "name": "Mechanic", "rate": 40, "srate": 70}])
    api.post("/parts", {"sku": "KS250", "name": "250 h service", "uni": "u", "ptyp": "K", "lprc": 120})
    b = api.post("/boms", {"sku": "KS250"})
    api.put(f"/boms/{b['id']}/lines", [{"sku": "P100", "qty": 2}, {"sku": "P200", "qty": 1}])
    api.post(f"/boms/{b['id']}/action", {"action": "release"})
    rt = api.post("/routings", {"sku": "KS250"})
    api.put(f"/routings/{rt['id']}/ops", [{"name": "Service", "ccn": "WSHOP",
                                           "labour": [{"lab": "MECH", "run": 1.5}]}])
    api.post(f"/routings/{rt['id']}/action", {"action": "release"})


def _amt(lines, sku_or_fee):
    return [l for l in lines if (l.get("sku") or l.get("fee")) == sku_or_fee and l["ltyp"] != "K"]


def test_kit_flat_rate_spread_extras_scale_deliver_invoice(api):
    _kit_world(api)
    p = api.get("/parts/KS250")
    assert (p["ptyp"], p["kprt"], p["kprc"], p["kmake"]) == ("K", "K", "FLAT", 0)
    so = so_with(api, "CUS", [{"sku": "KS250", "qty": 2}], confirm=False)
    k = so["lines"][0]
    assert k["ltyp"] == "K" and k["kit_mode"] == "FLAT" and k["kflat"] == 120
    kids = [l for l in so["lines"] if l["kit"] == k["id"]]
    assert [(l["ltyp"], l.get("sku") or l["fee"], l["qty"]) for l in kids] == [("P", "P100", 4), ("P", "P200", 2), ("F", "LAB", 3)]
    # flat 240 spread on the normal values: P100 4 x 15 = 60, P200 2 x 15 = 30, labour 3 h x 70 = 210
    assert [l["amount"] for l in kids] == [48, 24, 168] and so["total_net"] == 240 and k["kit_amount"] == 240
    # cost 4 x 12 + 2 x 5 + 3 h x 40 = 178
    assert k["kit_cost"] == 178 and k["kit_margin"] == 62 and so["total_cost"] == 178
    # the price of a line in the flat rate is not typed: the kit's price is
    assert "flat rate" in api.fails("PATCH", f"/sales/{so['id']}/lines/{kids[0]['line']}", {"price": 1})
    # 3 kits: every line follows, 360
    so = api.patch(f"/sales/{so['id']}/lines/{k['line']}", {"qty": 3})
    kids = [l for l in so["lines"] if l["kit"] == k["id"]]
    assert [l["qty"] for l in kids] == [6, 3, 4.5] and so["total_net"] == 360
    # extras: a hose included (no charge, its cost counts), a filter charged on top
    so = api.post(f"/sales/{so['id']}/lines", {"sku": "P200", "qty": 1, "kit": k["line"], "kx": "I"})
    assert so["total_net"] == 360 and so["lines"][0]["kit_cost"] == round(6 * 12 + 3 * 5 + 4.5 * 40 + 5, 2)
    so = api.post(f"/sales/{so['id']}/lines", {"sku": "P100", "qty": 1, "kit": k["line"], "kx": "C"})
    assert so["total_net"] == 375
    # lines of the kit follow their kit line, extras included
    assert [l["ltyp"] for l in so["lines"][:6]] == ["K", "P", "P", "F", "P", "P"]
    # a new flat rate: 100 a kit
    so = api.patch(f"/sales/{so['id']}/lines/{k['line']}", {"price": 100})
    assert so["total_net"] == 315
    # the charged extra becomes included
    extra = [l for l in so["lines"] if l.get("kx") == "C"][0]
    so = api.patch(f"/sales/{so['id']}/lines/{extra['line']}", {"kx": "I"})
    assert so["total_net"] == 300
    so = api.patch(f"/sales/{so['id']}/lines/{extra['line']}", {"kx": "C"})
    assert so["total_net"] == 315
    # prints: kit line only / with components / components only
    for mode, kit_row, p100_row in (("K", True, False), ("KC", True, True), ("C", False, True)):
        api.patch("/parts/KS250", {"kprt": mode})
        q = so_with(api, "CUS", [{"sku": "KS250", "qty": 1}], confirm=False)
        code, html = api.print_page(f"/print/sale/{q['id']}")
        assert code == 200
        assert ("250 h service" in html) == kit_row and ("Filter" in html) == p100_row, mode
        api.post(f"/sales/{q['id']}/action", {"action": "cancel"}, ok=False)
    api.patch("/parts/KS250", {"kprt": "K"})
    # confirm, deliver everything, invoice: the flat rate is what is invoiced
    so = api.post(f"/sales/{so['id']}/action", {"action": "confirm"})
    for l in so["lines"]:
        if l["ltyp"] == "P":
            deliver(api, "CUS", l["id"], l["qty"])
    inv = api.post(f"/sales/{so['id']}/invoice")
    assert inv["total_net"] == 315
    code, html = api.print_page(f"/print/invoice/{inv['id']}")
    assert code == 200 and "250 h service" in html
    # deleting the kit line takes its lines with it (on a draft)
    d = so_with(api, "CUS", [{"sku": "KS250", "qty": 1}], confirm=False)
    d = api.delete(f"/sales/{d['id']}/lines/1")
    assert d["lines"] == []


def test_kit_sum_of_lines_quote_to_order_po_and_rules(api):
    _kit_world(api)
    api.patch("/parts/KS250", {"kprc": "SUM"})
    q = api.post("/sales", {"type": "QO", "customer": "CUS", "loc_id": api.W1})
    q = api.post(f"/sales/{q['id']}/lines", {"sku": "KS250", "qty": 1})
    # 2 x 15 + 15 + 1.5 h x 70
    assert q["total_net"] == 150 and q["lines"][0]["kit_mode"] == "SUM"
    api.post(f"/sales/{q['id']}/action", {"action": "send"}, ok=False)
    r = api.post(f"/sales/{q['id']}/action", {"action": "accept"})
    so = api.get(f"/sales/{[x for x in api.get('/sales?type=SO') if x['src_num'] == q['num']][0]['id']}")
    k = so["lines"][0]
    assert k["ltyp"] == "K" and len([l for l in so["lines"] if l["kit"] == k["id"]]) == 3
    api.patch("/parts/KS250", {"kprc": "FLAT"})
    # bought as its components on a PO
    po = api.post("/purchase-orders", {"supplier": "SUP", "own": "OWN"})
    po = api.post(f"/purchase-orders/{po['id']}/lines", {"sku": "KS250", "loc_id": api.W1, "qty": 2})
    assert sorted((l["sku"], l["qty"]) for l in po["lines"] if l["ltyp"] == "P") == [("P100", 4), ("P200", 2)]
    # a part with stock cannot become a sales kit; a kit is not made unless ticked
    assert "has stock" in api.fails("PATCH", "/parts/P100", {"ptyp": "K"})
    assert "inside another kit" in api.fails("POST", f"/sales/{so['id']}/lines",
                                              {"sku": "KS250", "qty": 1, "kit": k["line"]})


def test_made_kit_is_a_part_line_and_a_manufacturing_order(api):
    _kit_world(api)
    api.post("/parts", {"sku": "KM1", "name": "Made kit", "uni": "u", "ptyp": "K", "kmake": 1, "lprc": 300})
    b = api.post("/boms", {"sku": "KM1"})
    api.put(f"/boms/{b['id']}/lines", [{"sku": "P100", "qty": 1}])
    api.post(f"/boms/{b['id']}/action", {"action": "release"})
    so = so_with(api, "CUS", [{"sku": "KM1", "qty": 2}])
    [l] = so["lines"]
    assert l["ltyp"] == "P" and l["price"] == 300 and l["made"]
    mo = api.post("/mo", {"so_line": l["id"]})
    assert mo["mqty"] == 2
    assert "sold as its components" in api.fails("POST", "/mo", {"sku": "KS250", "qty": 1})


# ─────────────────────────── List import into documents ───────────────────────────

def test_list_import_check_and_add_to_sale_po_and_bom(api):
    _kit_world(api)
    api.post("/parts", {"sku": "1R-0750", "name": "Fuel filter", "uni": "u", "sku2": "CUST-77"})
    api.post("/parts", {"sku": "OLD1", "name": "Old part", "uni": "u"})
    api.post("/parts/OLD1/replacements", {"new": "P300", "typ": "1"})
    text = "Part\tQty\tPrice\np100\t3\t\n1r0750\t2\t9,50\nCUST-77\t1\t9,50\nNOPE\t1\t\nP200\t2.5\t\nKS250\t1\t\nP100\t2\t\nOLD1\t1\t"
    c = api.post("/lists/check", {"target": "SO", "text": text, "loc_id": api.W1})
    by = {l["input"]: l for l in c["lines"]}
    assert by["p100"]["sku"] == "P100" and by["p100"]["qty"] == 5 and "merged" in by["p100"]["msg"]
    assert by["1r0750"]["sku"] == "1R-0750" and by["1r0750"]["price"] == 9.5 and by["1r0750"]["qty"] == 3   # + its secondary number
    assert by["NOPE"]["status"] == "error"
    assert by["P200"]["qty"] == 3 and "rounded up" in by["P200"]["msg"]
    assert by["KS250"]["kit"]
    assert by["1r0750"]["short"] and not by["p100"]["short"]
    assert by["OLD1"]["status"] == "replaced" and by["OLD1"]["sku"] == "P300"
    # add the good lines to a draft order: the kit explodes
    so = api.post("/sales", {"type": "SO", "customer": "CUS", "loc_id": api.W1})
    good = [{"sku": l["sku"], "qty": l["qty"], "price": l["price"]} for l in c["lines"] if l["status"] != "error"]
    r = api.post(f"/sales/{so['id']}/lines/bulk", {"lines": good + [{"sku": "NOPE", "qty": 1}]})
    assert r["added"] == len(good) and len(r["errors"]) == 1
    assert any(l["ltyp"] == "K" for l in r["doc"]["lines"])
    assert [l for l in r["doc"]["lines"] if l["sku"] == "1R-0750"][0]["price"] == 9.5
    # a PO: the kit bought as its components
    po = api.post("/purchase-orders", {"supplier": "SUP", "own": "OWN"})
    r = api.post(f"/purchase-orders/{po['id']}/lines/bulk", {"loc_id": api.W1, "lines": [
        {"sku": "P300", "qty": 4}, {"sku": "KS250", "qty": 1}]})
    assert r["added"] == 2 and {l["sku"] for l in r["doc"]["lines"]} >= {"P300", "P100", "P200"}
    # a BOM: a kit is not a component; a file works like a paste
    c = api.post("/lists/check", {"target": "BOM", "filename": "l.xlsx",
                                  "content": _xl(["Reference", "Quantité"], [["P100", 2], ["KS250", 1]])})
    assert [l["status"] for l in c["lines"]] == ["ok", "error"]
    # no header line: part, quantity
    c = api.post("/lists/check", {"target": "QO", "text": "P100 4\n3 x P200"})
    assert [(l["sku"], l["qty"]) for l in c["lines"]] == [("P100", 4), ("P200", 3)]


def test_list_import_reads_dates_as_need_dates(api):
    # pasted from Excel: part, qty, date — no header
    c = api.post("/lists/check", {"target": "PO", "text": "P100\t12\t15/10/2026\nP200\t6\t16-10-26\nP300\t12\t2026-10-17\t9,5"})
    assert [(l["qty"], l["price"], l["dneed"]) for l in c["lines"]] == [
        (12, None, "2026-10-15"), (6, None, "2026-10-16"), (12, 9.5, "2026-10-17")]
    # a date under a Price header goes to the need date
    c = api.post("/lists/check", {"target": "SO", "text": "Part;Qty;Price\nP100;2;03/04/2027"})
    l = c["lines"][0]
    assert (l["price"], l["dneed"]) == (None, "2027-04-03") and "need date" in l["msg"]


# ─────────────────────────── Projects ───────────────────────────

def test_project_budget_costs_counted_once_forecast_and_rules(api):
    """PR: sells MF1 (made for it) 500 + 2 x P100 at 15 = 530, estimate 400. Costs: its MO (actual as booked,
    planned rest committed), a service bought for it (100: committed, then actual when received, never in stock),
    the 2 P100 delivered (2 x 12). MF1 delivered: already counted in its MO."""
    if not any(m for m in api.get("/mfg/resources")["ccn"] if m["code"] == "MOC") or not api.get("/boms?sku=MF1")["revisions"]:
        _mo_world(api)
    p = api.post("/projects", {"name": "Line 3 retrofit", "customer": "CUS", "est": 400})
    assert p["num"].startswith("PR") and len(p["num"].split("-")[-1]) == 5 and p["stat"] == "OPEN"
    num = p["num"]
    so = so_with(api, "CUS", [{"sku": "MF1", "qty": 1, "price": 500, "prj": num},
                              {"sku": "P100", "qty": 2, "price": 15, "prj": num}])
    assert {l["prj_num"] for l in so["lines"]} == {num}
    eu = api.post("/sales", {"type": "SO", "customer": "EUC", "loc_id": api.W1})
    assert "for customer CUS" in api.fails("POST", f"/sales/{eu['id']}/lines", {"sku": "P100", "qty": 1, "prj": num})
    t = api.get(f"/projects/{num}")["totals"]
    assert t["budget"] == 530 and t["actual"] == 0
    # the MO made for the sales line carries the project
    mf = [l for l in so["lines"] if l["sku"] == "MF1"][0]
    mo = api.post("/mo", {"so_line": mf["id"]})
    assert mo["prj_num"] == num
    mo = api.post(f"/mo/{mo['id']}/action", {"action": "release"})
    planned = mo["cost"]["plan"]["total"]
    t = api.get(f"/projects/{num}")["totals"]
    assert t["committed"] == round(planned, 2) and t["actual"] == 0
    mo = api.post(f"/mo/{mo['id']}/issue", {})
    mo = api.post(f"/mo/{mo['id']}/report", {"opr": 10, "qgood": 1})
    mo_act = mo["cost"]["actual"]["total"]
    assert mo_act > 0
    # a service bought for the project: never in stock
    api.post("/parts", {"sku": "SRV1", "name": "Commissioning day", "uni": "u", "ptyp": "S"})
    api.post("/parts/SRV1/suppliers", {"supplier": "SUP", "price": 100, "cur": "EUR", "fdef": 1})
    po = api.post("/purchase-orders", {"supplier": "SUP", "own": "OWN"})
    po = api.post(f"/purchase-orders/{po['id']}/lines", {"sku": "SRV1", "loc_id": api.W1, "qty": 1, "price": 100, "prj": num})
    assert po["lines"][0]["prj_num"] == num
    t = api.get(f"/projects/{num}")["totals"]
    assert t["committed"] == round(max(planned - mo_act, 0), 2)          # a draft PO is not committed yet
    api.post(f"/purchase-orders/{po['id']}/action", {"action": "send"})
    t = api.get(f"/projects/{num}")["totals"]
    assert t["committed"] == round(max(planned - mo_act, 0) + 100, 2)
    orl = po["lines"][0]["id"]
    api.post("/receipts", {"supplier": "SUP", "loc_id": api.W1, "lines": [{"orl": orl, "qty": 1}]})
    assert [x for x in api.get("/stock/SRV1") if x.get("qty")] == []          # a service is never in stock
    # the 2 filters leave for the project
    p100 = [l for l in so["lines"] if l["sku"] == "P100"][0]
    deliver(api, "CUS", p100["id"], 2)
    d = api.get(f"/projects/{num}")
    t = d["totals"]
    actual = round(mo_act + 100 + 24, 2)
    assert t["actual"] == actual
    committed = round(max(planned - mo_act, 0), 2)
    assert t["committed"] == committed
    assert t["forecast"] == round(actual + max(committed, 400 - actual), 2)
    assert t["margin"] == round(530 - t["forecast"], 2) and t["est_margin"] == 130
    kinds = {r["kind"] for r in d["rows"]}
    assert {"Sale", "Manufacturing", "Service", "Delivered"} <= kinds
    # the made part delivered is not counted twice
    mo = api.post(f"/mo/{mo['id']}/report", {"opr": 20, "qgood": 1})
    deliver(api, "CUS", mf["id"], 1)
    d = api.get(f"/projects/{num}")
    assert [r for r in d["rows"] if r["kind"] == "Delivered" and "MF1" in r["what"]][0]["actual"] == 0
    # invoiced
    inv = api.post(f"/sales/{so['id']}/invoice")
    assert api.get(f"/projects/{num}")["totals"]["invoiced"] == 530
    # a line taken off the project, then put back; a closed project takes no new line
    so2 = so_with(api, "CUS", [{"sku": "P200", "qty": 1, "price": 20, "prj": num}], confirm=False)
    so2 = api.patch(f"/sales/{so2['id']}/lines/1", {"prj": ""})
    assert so2["lines"][0]["prj_num"] is None
    so2 = api.patch(f"/sales/{so2['id']}/lines/1", {"prj": num})
    assert api.get(f"/projects/{num}")["totals"]["pipeline"] == 20
    api.patch(f"/projects/{num}", {"stat": "CLOSED"})
    assert "closed" in api.fails("PATCH", f"/sales/{so2['id']}/lines/1", {"prj": num})
    lst = api.get("/projects?stat=CLOSED")["projects"]
    assert any(x["num"] == num for x in lst)


def test_service_sold_and_delivered_without_stock(api):
    if not [x for x in api.get("/parts/search?sku=SRV1")["results"] if x["sku"] == "SRV1"]:
        api.post("/parts", {"sku": "SRV1", "name": "Commissioning day", "uni": "u", "ptyp": "S"})
    so = so_with(api, "CUS", [{"sku": "SRV1", "qty": 2, "price": 400}])
    deliver(api, "CUS", so["lines"][0]["id"], 2)
    so = api.get(f"/sales/{so['id']}")
    assert so["stat"] == "CLOSED" and so["lines"][0]["qty_del"] == 2
    assert api.post(f"/sales/{so['id']}/invoice")["total_net"] == 800
    assert "never in stock" in api.fails("PATCH", "/parts/P100", {"ptyp": "S"})


def test_service_never_picked(api):
    """A service on an order of a picking warehouse: flagged service, no picking list, no 'in stock' error."""
    api.patch("/third-parties/OWN/locations/W1", {"fpick": True})
    try:
        if not [x for x in api.get("/parts/search?sku=SRV1")["results"] if x["sku"] == "SRV1"]:
            api.post("/parts", {"sku": "SRV1", "name": "Commissioning day", "uni": "u", "ptyp": "S"})
        so = so_with(api, "CUS", [{"sku": "SRV1", "qty": 1, "price": 500}])
        line = so["lines"][0]
        assert line["service"] is True and line["made"] is False
        err = api.fails("POST", "/picking", {"so_id": so["id"], "loc_id": api.W1})
        assert "Nothing of" in err
    finally:
        api.patch("/third-parties/OWN/locations/W1", {"fpick": False})


def test_intervention_for_services_delivery_for_parts_one_post(api):
    """An order with a service and a part: one post gives an intervention IV (the service, the technician's
    hours at his labour rate as its cost) and a delivery DL (the part). Both are invoiced together."""
    _kit_world(api)
    if not [x for x in api.get("/parts/search?sku=SRV2")["results"] if x["sku"] == "SRV2"]:
        api.post("/parts", {"sku": "SRV2", "name": "Hydraulic check", "uni": "u", "ptyp": "S"})
    so = so_with(api, "CUS", [{"sku": "SRV2", "qty": 2, "price": 90}, {"sku": "P100", "qty": 1, "price": 15}])
    srv, p100 = so["lines"][0], so["lines"][1]
    r = api.post("/deliveries", {"customer": "CUS", "loc_id": api.W1, "tech": "Paddy", "lab": "MECH",
                                 "work": "Checked pressures, replaced seal", "lines": [
                                     {"orl": srv["id"], "qty": 2, "hrs": 3}, {"orl": p100["id"], "qty": 1}]})
    assert r["num"].startswith("DL") and not r["fitv"]
    iv = r["intervention"]
    assert iv["num"].startswith("IV") and iv["fitv"] == 1 and iv["tech"] == "Paddy" and iv["lab_code"] == "MECH"
    l = iv["lines"][0]
    assert l["hrs"] == 3 and round(l["qty"] * l["val"], 2) == 120          # 3 h x 40
    code, html = api.print_page(f"/print/move/{iv['id']}")
    assert code == 200 and "Intervention report" in html and "Paddy" in html and "replaced seal" in html
    code, html = api.print_page(f"/print/move/{r['id']}")
    assert "Delivery note" in html
    so = api.get(f"/sales/{so['id']}")
    assert so["stat"] == "CLOSED"
    inv = api.post(f"/sales/{so['id']}/invoice")
    assert inv["total_net"] == 195
    # a service is not returned
    assert "not returned" in api.fails("POST", "/deliveries", {"type": "RC", "rret": "RF", "customer": "CUS",
                                                              "loc_id": api.W1, "lines": [{"orl": srv["id"], "qty": 1}]})
    # services only: just the intervention
    so2 = so_with(api, "CUS", [{"sku": "SRV2", "qty": 1, "price": 90}])
    r = api.post("/deliveries", {"customer": "CUS", "loc_id": api.W1, "lines": [{"orl": so2["lines"][0]["id"], "qty": 1}]})
    assert r["num"].startswith("IV") and r["intervention"] is None and r["lines"][0]["val"] == 0


def test_project_excel_and_print_and_service_line_on_quote(api):
    pr = api.post("/projects", {"name": "Export test", "customer": "CUS", "est": 100})
    r = api.c.get(f"/api/projects/{pr['num']}/xlsx", headers=api.h)
    assert r.status_code == 200 and r.content[:2] == b"PK" and "spreadsheetml" in r.headers["content-type"]
    code, html = api.print_page(f"/print/project/{pr['num']}")
    assert code == 200 and pr["num"] in html and "Forecast" in html
    # a service goes on a quotation like any part (type S), no stock needed
    if not [x for x in api.get("/parts/search?sku=SRV1")["results"] if x["sku"] == "SRV1"]:
        api.post("/parts", {"sku": "SRV1", "name": "Commissioning day", "uni": "u", "ptyp": "S"})
    q = api.post("/sales", {"type": "QO", "customer": "CUS", "loc_id": api.W1})
    q = api.post(f"/sales/{q['id']}/lines", {"sku": "SRV1", "qty": 2, "price": 400})
    assert q["lines"][0]["service"] is True and q["total"] == 800 if "total" in q else True


def test_project_multilevel_mo_subassembly_counted_once(api):
    """PR: MO-A makes 1 x MF1 (the frame), MO-B makes 1 x MB1 (the bike) = 1 x MF1 + 1 x MC1, both on the
    project. The frame is counted on MO-A only — not again when MO-B consumes it."""
    if not any(m for m in api.get("/mfg/resources")["ccn"] if m["code"] == "MOC") or not api.get("/boms?sku=MF1")["revisions"]:
        _mo_world(api)
    if not [x for x in api.get("/parts/search?sku=MB1")["results"] if x["sku"] == "MB1"]:
        _made(api, "MB1", "Made bike")
        b = api.post("/boms", {"sku": "MB1"})
        api.put(f"/boms/{b['id']}/lines", [{"sku": "MF1", "qty": 1}, {"sku": "MC1", "qty": 1}])
        api.post(f"/boms/{b['id']}/action", {"action": "release"})
    num = api.post("/projects", {"name": "Bike build", "customer": "CUS"})["num"]
    a = api.post("/mo", {"sku": "MF1", "qty": 1, "loc_id": api.W1, "prj": num})
    a = api.post(f"/mo/{a['id']}/action", {"action": "release"})
    a = api.post(f"/mo/{a['id']}/issue", {})
    api.post(f"/mo/{a['id']}/report", {"opr": 10, "qgood": 1})
    a = api.post(f"/mo/{a['id']}/report", {"opr": 20, "qgood": 1})
    a_act = a["cost"]["actual"]["total"]
    b = api.post("/mo", {"sku": "MB1", "qty": 1, "loc_id": api.W1, "prj": num})
    b = api.post(f"/mo/{b['id']}/action", {"action": "release"})
    b = api.post(f"/mo/{b['id']}/issue", {})
    frame = [c for c in b["components"] if c["sku"] == "MF1"][0]
    mc1 = [c for c in b["components"] if c["sku"] == "MC1"][0]
    assert frame["issued"] == 1 and b["cost"]["actual"]["total"] == round(frame["issued_value"] + mc1["issued_value"], 4)
    d = api.get(f"/projects/{num}")
    rows = {r["doc"]: r for r in d["rows"] if r["kind"] == "Manufacturing"}
    assert rows[a["num"]]["actual"] == round(a_act, 2)
    assert rows[b["num"]]["actual"] == round(mc1["issued_value"], 2)                 # the frame left out
    assert "made by " + a["num"] in rows[b["num"]]["note"]
    assert d["totals"]["actual"] == round(a_act + mc1["issued_value"], 2)


def test_mo_with_sub_mos_linked_costed_once_and_bom_exports(api):
    """MB1 (bike) = 1 x MF1 (frame, made: 2 x MC1 + 4 x MC2) + 1 x MC1. Planning MB1 with its sub-MOs makes the
    MF1 order linked to it, on the same project, due on the bike's start. Drafts are not committed; the frame
    is counted on its sub-MO only. Cancelling the bike takes its draft sub-MOs with it. The full tree
    (sub-BOM included) comes out in Excel, PDF and print."""
    if not any(m for m in api.get("/mfg/resources")["ccn"] if m["code"] == "MOC") or not api.get("/boms?sku=MF1")["revisions"]:
        _mo_world(api)
    if not [x for x in api.get("/parts/search?sku=MB1")["results"] if x["sku"] == "MB1"]:
        _made(api, "MB1", "Made bike")
        b = api.post("/boms", {"sku": "MB1"})
        api.put(f"/boms/{b['id']}/lines", [{"sku": "MF1", "qty": 1}, {"sku": "MC1", "qty": 1}])
        api.post(f"/boms/{b['id']}/action", {"action": "release"})
    num = api.post("/projects", {"name": "Bike with sub-MOs", "customer": "CUS"})["num"]
    bike = api.post("/mo", {"sku": "MB1", "qty": 2, "loc_id": api.W1, "prj": num, "subs": True})
    assert [(s["msku"], s["mqty"], s["level"]) for s in bike["subs"]] == [("MF1", 2, 1)]
    frame = api.get(f"/mo/{bike['subs'][0]['id']}")
    assert frame["mpar_num"] == bike["num"] and frame["prj_num"] == num
    assert frame["mdue"] == (bike["mstart"] or bike["mdue"])
    assert [c["sub_mo"] for c in bike["components"] if c["sku"] == "MF1"] == [frame["num"]] and bike["subs_missing"] == []
    assert "nothing to plan" in api.fails("POST", f"/mo/{bike['id']}/sub-orders", {})
    # drafts: noted, not committed
    d = api.get(f"/projects/{num}")
    assert d["totals"]["committed"] == 0 and all("draft MO" in r["note"] for r in d["rows"] if r["kind"] == "Manufacturing")
    # released: the bike commits its plan without the frame (the frame's sub-MO commits it)
    frame = api.post(f"/mo/{frame['id']}/action", {"action": "release"})
    bike = api.post(f"/mo/{bike['id']}/action", {"action": "release"})
    rows = {r["doc"]: r for r in api.get(f"/projects/{num}")["rows"] if r["kind"] == "Manufacturing"}
    f_plan, b_plan = frame["cost"]["plan"]["total"], bike["cost"]["plan"]["total"]
    assert rows[frame["num"]]["committed"] == round(f_plan, 2)
    assert rows[bike["num"]]["committed"] == round(b_plan - f_plan, 2)
    assert "sub-MO of " + bike["num"] in rows[frame["num"]]["what"]
    # made and consumed: counted once
    api.post(f"/mo/{frame['id']}/issue", {})
    api.post(f"/mo/{frame['id']}/report", {"opr": 10, "qgood": 2})
    frame = api.post(f"/mo/{frame['id']}/report", {"opr": 20, "qgood": 2})
    bike = api.post(f"/mo/{bike['id']}/issue", {})
    mc1 = [c for c in bike["components"] if c["sku"] == "MC1"][0]
    rows = {r["doc"]: r for r in api.get(f"/projects/{num}")["rows"] if r["kind"] == "Manufacturing"}
    assert rows[frame["num"]]["actual"] == round(frame["cost"]["actual"]["total"], 2)
    assert rows[bike["num"]]["actual"] == round(mc1["issued_value"], 2)
    # cancelling a parent takes its draft sub-MOs
    b2 = api.post("/mo", {"sku": "MB1", "qty": 1, "loc_id": api.W1, "subs": True})
    api.patch(f"/mo/{b2['id']}", {"prj": num})
    assert api.get(f"/mo/{b2['subs'][0]['id']}")["prj_num"] == num                # the sub-MO follows its parent
    api.post(f"/mo/{b2['id']}/action", {"action": "cancel"})
    assert api.get(f"/mo/{b2['subs'][0]['id']}")["stat"] == "CANCELLED"
    # the full tree, sub-BOM included
    q = "sku=MB1&qty=2"
    r = api.c.get(f"/api/boms/explode/xlsx?{q}", headers=api.h)
    assert r.status_code == 200 and r.content[:2] == b"PK" and "BOM-MB1" in r.headers["content-disposition"]
    import io, zipfile
    sheet = zipfile.ZipFile(io.BytesIO(r.content)).read("xl/worksheets/sheet1.xml").decode()
    assert "MF1" in sheet and "    MC2" in sheet                       # the frame's own components, indented
    r = api.c.get("/print/bom", params={"sku": "MB1", "qty": 2, "token": api.h["x-token"]})
    code, html = r.status_code, r.text
    assert code == 200 and "Bill of materials MB1" in html and "MC2" in html and "sub-BOMs: MF1" in html
    r = api.c.get(f"/api/boms/explode/pdf?{q}", headers=api.h)
    assert r.status_code == 200 and (r.content[:4] == b"%PDF" or b"Bill of materials MB1" in r.content)


def test_part_typeahead_by_ref_name_brand_and_made_only(api):
    """The part fields' suggestions: found in the SKU, the name, the 2nd part number or the brand; SKUs starting
    with the text first; made=true keeps only made parts."""
    if not [x for x in api.get("/parts/search?sku=TAH1")["results"] if x["sku"] == "TAH1"]:
        api.post("/parts", {"sku": "TAH1", "name": "Rear wheel set", "uni": "u"})
        api.post("/parts", {"sku": "WHL9", "name": "Spoke", "uni": "u"})
    r = api.get("/parts/search?q=wh&limit=12")
    skus = [x["sku"] for x in r["results"]]
    assert "TAH1" in skus and "WHL9" in skus and skus.index("WHL9") < skus.index("TAH1")   # ref starting with it first
    assert r["results"][0].keys() >= {"sku", "name", "brand", "unit"}
    if not any(m for m in api.get("/mfg/resources")["ccn"] if m["code"] == "MOC") or not api.get("/boms?sku=MF1")["revisions"]:
        _mo_world(api)
    made = [x["sku"] for x in api.get("/parts/search?q=M&made=true&limit=50")["results"]]
    assert "MF1" in made and "MC1" not in made
    assert api.get("/parts/search?q=%20")["results"] == []


# ─────────────────────────── equipment rentals ───────────────────────────

def _press_world(api):
    """PRESS: a rented press (cost centre ticked rented). MRF (made) = 1 x MC1, routing op 10 on PRESS 4 h a unit."""
    if not any(m for m in api.get("/mfg/resources")["ccn"] if m["code"] == "MOC") or not api.get("/boms?sku=MF1")["revisions"]:
        _mo_world(api)
    res = api.get("/mfg/resources")
    if not any(c["code"] == "PRESS" for c in res["ccn"]):
        ccn = [{k: c[k] for k in ("id", "code", "name", "nmach", "hshift", "nshift", "eff", "rate", "frent")} | {"days": c["days"]}
               for c in res["ccn"]]
        api.put("/mfg/cost-centres", ccn + [{"code": "PRESS", "name": "Rented press", "nmach": 1, "hshift": 8, "nshift": 1,
                                             "rate": 0, "frent": 1}])
        _made(api, "MRF", "Pressed frame")
        b = api.post("/boms", {"sku": "MRF"})
        api.put(f"/boms/{b['id']}/lines", [{"sku": "MC1", "qty": 1}])
        api.post(f"/boms/{b['id']}/action", {"action": "release"})
        r = api.post("/routings", {"sku": "MRF"})
        api.put(f"/routings/{r['id']}/ops", [{"name": "Press", "ccn": "PRESS", "run": 4}])
        api.post(f"/routings/{r['id']}/action", {"action": "release"})


def test_rental_booked_used_extended_fee_returned_settled(api):
    """PRESS rented 3 days x 8 h at 240 a day (planned 30 / h). MO A uses it 8 h, MO B 4 h — B on the day after the
    booking, so the press is kept 1 more day. A broken jaw (50) happens on A. Settled with reason 'problem on an
    MO' = B: booked days (720) shared by hours 480 / 240, the extra day (240) to B, the fee to A. Each MO's actual
    cost becomes its share (its reports booked hours x 30, the correction does the rest)."""
    from datetime import date, timedelta
    _press_world(api)
    d0 = date.today() + timedelta(days=(7 - date.today().weekday()) % 7 + 14)        # a Monday, 2-3 weeks ahead
    D = lambda n: (d0 + timedelta(days=n)).isoformat()
    assert "not rented equipment" in api.fails("POST", "/rentals", {"ccn": "MOC", "supplier": "SUP", "dfrom": D(0),
                                                                  "days": 3, "drate": 240, "loc_id": api.W1})
    r = api.post("/rentals", {"ccn": "PRESS", "supplier": "SUP", "dfrom": D(0), "days": 3, "hday": 8, "drate": 240,
                              "loc_id": api.W1})
    num = r["num"]
    assert num.startswith("RN") and r["stat"] == "BOOKED" and (r["dto"], r["dbook"]) == (D(2), D(2))
    assert r["planned_per_hour"] == 30 and r["rent"] == 720 and r["booked_days"] == 3
    assert "already rented" in api.fails("POST", "/rentals", {"ccn": "PRESS", "supplier": "SUP", "dfrom": D(2), "days": 2,
                                                               "drate": 240, "loc_id": api.W1})
    po = api.get(f"/purchase-orders/{r['po']}")
    assert [(l["fee"], l["qty"], l["price"]) for l in po["lines"]] == [("RNT", 3, 240)]
    api.post(f"/purchase-orders/{r['po']}/action", {"action": "send"})            # a fee-only PO can be sent
    # capacity: the press only exists during the rental (8 h a day, every day of it)
    cap = {c["code"]: c for c in api.get(f"/mfg/capacity?start={D(0)}&weeks=2")["ccn"]}["PRESS"]
    assert cap["hours"] == [24, 0]
    # MO A planned inside the rental, MO B two weeks later: no rental covers it
    a = api.post("/mo", {"sku": "MRF", "qty": 2, "loc_id": api.W1, "start": D(0)})
    b = api.post("/mo", {"sku": "MRF", "qty": 1, "loc_id": api.W1, "start": D(14)})
    unc = [u for u in api.get("/rentals")["uncovered"] if u["num"] in (a["num"], b["num"])]
    assert [u["num"] for u in unc] == [b["num"]]
    a = api.post(f"/mo/{a['id']}/action", {"action": "release"})
    b = api.post(f"/mo/{b['id']}/action", {"action": "release"})
    api.post(f"/mo/{a['id']}/report", {"opr": 10, "qgood": 2, "mh": 8, "ddoc": D(0)})
    api.post(f"/mo/{b['id']}/report", {"opr": 10, "qgood": 1, "mh": 4, "ddoc": D(3)})
    # kept one more day, a broken jaw on A
    r = api.post(f"/rentals/{num}/extend", {"days": 1, "note": "B late"})
    assert r["dto"] == D(3) and r["extra_days"] == 1 and r["rent"] == 960
    r = api.post(f"/rentals/{num}/fee", {"mo": a["num"], "amount": 50, "txt": "broken jaw"})
    assert r["fees_total"] == 50
    po = api.get(f"/purchase-orders/{r['po']}")
    assert [(l["fee"], l["qty"]) for l in po["lines"]] == [("RNT", 3), ("RNT", 1), ("RNX", 1)]
    assert "record the return" in api.fails("POST", f"/rentals/{num}/settle", {})
    r = api.post(f"/rentals/{num}/return", {"dret": D(3)})
    assert r["stat"] == "RETURNED" and r["kept_days"] == 4
    assert (r["hours_avail"], r["hours_used"], r["utilisation"]) == (32, 12, 37.5)
    assert r["proposal"]["reason"] == "MO" and r["proposal"]["mo"] == b["num"]
    # settle: the reason decides who pays the extra day
    assert "say why" in api.fails("POST", f"/rentals/{num}/settle", {})
    assert "which MO" in api.fails("POST", f"/rentals/{num}/settle", {"reason": "MO"})
    prev = api.get(f"/rentals/{num}?reason=ABS")                                   # preview: shared by hours instead
    pv = {u["num"]: u for u in prev["usage"]}
    assert (pv[a["num"]]["ext"], pv[b["num"]]["ext"]) == (160, 80)
    r = api.post(f"/rentals/{num}/settle", {"reason": "MO", "mo": b["num"], "note": "B scrapped a frame"})
    assert r["stat"] == "SETTLED" and r["reason"] == "MO"
    u = {x["num"]: x for x in r["usage"]}
    assert (u[a["num"]]["base"], u[a["num"]]["ext"], u[a["num"]]["fee"], u[a["num"]]["mach"], u[a["num"]]["adj"]) == (480, 0, 50, 240, 290)
    assert (u[b["num"]]["base"], u[b["num"]]["ext"], u[b["num"]]["fee"], u[b["num"]]["mach"], u[b["num"]]["adj"]) == (240, 240, 0, 120, 360)
    assert round(u[a["num"]]["total"] + u[b["num"]]["total"], 2) == r["total"] == 1010
    a = api.get(f"/mo/{a['id']}")
    assert a["cost"]["actual"]["machine"] == 530 and a["rentals"][0]["num"] == num
    assert api.get(f"/mo/{b['id']}")["cost"]["actual"]["machine"] == 480
    assert "settled" in api.fails("POST", f"/rentals/{num}/extend", {"days": 1})
    code, html = api.print_page(f"/print/rental/{num}")
    assert code == 200 and num in html and "Problem on an MO" in html and "broken jaw" in html
    st = api.get("/rentals/reasons")
    assert any(x["reason"] == "MO" and x["days"] >= 1 for x in st["reasons"])


def test_rental_extension_proposes_absence_and_cancel(api):
    """An absence in the labour calendar during the rental: the proposed reason is absence, not an MO.
    A rental nothing was reported on can be cancelled: its draft PO goes with it."""
    from datetime import date, timedelta
    _press_world(api)
    d0 = date.today() + timedelta(days=(7 - date.today().weekday()) % 7 + 42)
    D = lambda n: (d0 + timedelta(days=n)).isoformat()
    r = api.post("/rentals", {"ccn": "PRESS", "supplier": "SUP", "dfrom": D(0), "days": 2, "drate": 100, "loc_id": api.W1})
    num = r["num"]
    res = api.get("/mfg/resources")
    cal = [{"dfrom": e["dfrom"], "dto": e["dto"], "ccn": e["ccn_code"], "lab": e["lab_code"], "hours": e["hours"],
            "note": e["note"]} for e in res["cal"]]
    api.put("/mfg/calendar", cal + [{"dfrom": D(0), "dto": D(1), "lab": "MOL", "hours": 0, "note": "flu"}])
    try:
        r = api.post(f"/rentals/{num}/extend", {"days": 1})
        assert r["proposal"]["reason"] == "ABS" and "flu" in r["proposal"]["why"]
        assert any("Planned" in a["text"] or "Ends" in a["text"] or "still here" in a["text"] or "Nothing" in a["text"]
                   for a in r["alerts"]) or r["alerts"] == []
        # a second rental, extended 2 days but back 1 day after the booking: the unused day comes off the PO
        r2 = api.post("/rentals", {"ccn": "PRESS", "supplier": "SUP", "dfrom": D(10), "days": 2, "drate": 100, "loc_id": api.W1})
        api.post(f"/rentals/{r2['num']}/extend", {"days": 2})
        r2 = api.post(f"/rentals/{r2['num']}/return", {"dret": D(14)})                # Thu-Fri booked, back Monday
        assert (r2["dto"], r2["extra_days"], r2["rent"]) == (D(14), 1, 300)
        # working days (PRESS is 12345): 3 days from a Thursday end on the Monday; a Saturday is refused
        r3 = api.post("/rentals", {"ccn": "PRESS", "supplier": "SUP", "dfrom": D(24), "days": 3, "drate": 100, "loc_id": api.W1})
        assert (r3["dto"], r3["booked_days"], r3["rent"]) == (D(28), 3, 300)
        r3 = api.post(f"/rentals/{r3['num']}/extend", {"days": 1})
        assert r3["dto"] == D(29)
        api.post(f"/rentals/{r3['num']}/cancel")
        assert "not a working day" in api.fails("POST", "/rentals", {"ccn": "PRESS", "supplier": "SUP", "dfrom": D(33),
                                                                      "days": 1, "drate": 100, "loc_id": api.W1})
        r = api.post(f"/rentals/{num}/cancel")
        assert r["stat"] == "CANCELLED" and api.get(f"/purchase-orders/{r['po']}")["stat"] == "CANCELLED"
    finally:
        api.put("/mfg/calendar", cal)


# ─────────────────────────── departments ───────────────────────────

def test_departments_default_from_user_follow_the_documents_and_can_be_required(api):
    """PARTS (every company) and WSHOP (OWN only). The user's home department is PARTS: a sales order and its lines
    take it; changing the header carries the lines that had the old one; one line can differ. The delivery and the
    invoice lines take the department of the order line they come from. Required on OWN: no confirmation without."""
    deps = api.put("/departments", {"deps": [{"code": "PARTS", "name": "Parts"}, {"code": "WSHOP", "name": "Workshop", "own": "OWN"}],
                                    "companies": [{"code": "OWN", "dreq": 0}]})
    ids = {d["code"]: d["id"] for d in deps["deps"]}
    assert "not one of your own" in api.fails("PUT", "/departments", {"deps": [{"code": "X", "name": "X", "own": "CUS"}]})
    me = api.get("/auth/me") if api.c.get("/api/auth/me", headers=api.h).status_code == 200 else None
    code = (me or {}).get("code") or "ADMIN"
    api.patch(f"/users/{code}", {"dep": "PARTS"})
    try:
        so = so_with(api, "CUS", [{"sku": "P100", "qty": 2, "price": 20}, {"sku": "P200", "qty": 1, "price": 9}], confirm=False)
        assert so["dep_code"] == "PARTS" and {l["dep_code"] for l in so["lines"]} == {"PARTS"}
        line2 = so["lines"][1]
        api.post("/departments/assign", {"doc": "orl", "id": line2["id"], "dep": "WSHOP"})
        r = api.post("/departments/assign", {"doc": "orh", "id": so["id"], "dep": "WSHOP"})
        assert r["lines"] == 1                                                    # line 1 followed, line 2 already WSHOP
        api.post("/departments/assign", {"doc": "orl", "id": line2["id"], "dep": "PARTS"})
        so = api.post(f"/sales/{so['id']}/action", {"action": "confirm"})
        assert so["dep_code"] == "WSHOP" and [l["dep_code"] for l in so["lines"]] == ["WSHOP", "PARTS"]
        dl = deliver(api, "CUS", so["lines"][1]["id"], 1)
        import sqlite3, os
        db = sqlite3.connect(os.environ["SM_DB"])
        assert db.execute("SELECT dep FROM mvl WHERE mvh = ?", (dl["id"],)).fetchone()[0] == ids["PARTS"]
        inv = api.post(f"/sales/{so['id']}/invoice")
        assert db.execute("SELECT dep FROM inl WHERE inh = ? AND orl = ?", (inv["id"], so["lines"][1]["id"])).fetchone()[0] == ids["PARTS"]
        assert "Unknown or inactive department" in api.fails("POST", "/departments/assign", {"doc": "orh", "id": so["id"], "dep": "NOPE"})
        # required on OWN: an order with none is not confirmed
        back = lambda ds: [{"id": d["id"], "code": d["code"], "name": d["name"], "own": d["own_code"], "fact": d["fact"]} for d in ds]
        api.put("/departments", {"deps": back(deps["deps"]), "companies": [{"code": "OWN", "dreq": 1}]})
        api.patch(f"/users/{code}", {"dep": ""})
        so2 = so_with(api, "CUS", [{"sku": "P100", "qty": 1, "price": 20}], confirm=False)
        assert so2["dep_code"] is None
        assert "department is required" in api.fails("POST", f"/sales/{so2['id']}/action", {"action": "confirm"})
        api.post("/departments/assign", {"doc": "orh", "id": so2["id"], "dep": "PARTS"})
        assert api.post(f"/sales/{so2['id']}/action", {"action": "confirm"})["stat"] == "CONFIRMED"
        assert "used" in api.fails("PUT", "/departments", {"deps": [], "companies": []})
    finally:
        api.put("/departments", {"deps": [{"id": d["id"], "code": d["code"], "name": d["name"], "own": d["own_code"],
                                           "fact": d["fact"]} for d in api.get("/departments")["deps"]],
                                 "companies": [{"code": "OWN", "dreq": 0}]})
        api.patch(f"/users/{code}", {"dep": ""})


def test_report_invoice_lines_by_department(api):
    """The finance analytics: invoice lines grouped by department, net summed."""
    deps = api.put("/departments", {"deps": [{"id": d["id"], "code": d["code"], "name": d["name"], "own": d["own_code"],
                                              "fact": d["fact"]} for d in api.get("/departments")["deps"]]
                                    + ([] if any(d["code"] == "PARTS" for d in api.get("/departments")["deps"])
                                       else [{"code": "PARTS", "name": "Parts"}]), "companies": []})
    so = so_with(api, "CUS", [{"sku": "P100", "qty": 1, "price": 30}], confirm=False)
    api.post("/departments/assign", {"doc": "orh", "id": so["id"], "dep": "PARTS"})
    so = api.post(f"/sales/{so['id']}/action", {"action": "confirm"})
    deliver(api, "CUS", so["lines"][0]["id"], 1)
    api.post(f"/sales/{so['id']}/invoice")
    r = api.post("/reports/run", {"definition": {"src": "INVOICE_LINES", "cols": ["department", "net"],
                                                 "filters": [{"col": "side", "op": "=", "val": "sales"}],
                                                 "group": ["department"], "aggs": {"net": "sum"}}})
    rows = r.get("rows") or r.get("data") or []
    assert any("PARTS" in str(x) for x in rows), r


# ─────────────────────────── finance: posting and exports ───────────────────────────

def _tb(api, sku=None):
    """Trial balance {account: balance}; with sku: only the lines of that part."""
    if sku is None:
        return {a["acc"]: a["bal"] for a in api.get("/finance/balance")["accounts"]}
    out = {}
    for e in api.get(f"/finance/journal?limit=2000")["entries"]:
        for l in e["lines"]:
            if l["sku"] == sku:
                out[l["acc"]] = round(out.get(l["acc"], 0) + l["dr"] - l["cr"], 2)
    return out


def test_finance_purchase_to_sale_posts_balanced_and_clears(api):
    """10 x FN1 bought at 10 (coefficient 1.2 -> stock at 12), invoiced at 10.10, freight 10 allocated: the stock ends at
    11.11 a unit; GRNI and the landed accrual clear to zero; the part's stock account equals the ERP stock value.
    4 sold at 20 (+23 % VAT), then the invoice credited. Every entry balances; posting twice posts nothing."""
    assert any(a["code"] == "1200" for a in api.get("/finance/setup")["accounts"])          # Irish chart seeded
    [(rc_id, mvl)] = _po_received(api, "FN1", 10, 10, [10])
    inv_post(api, {"type": "SI", "trd": "SUP", "ref": "FN-1", "cur": "EUR", "amt": 101,
                           "lines": [{"mvl": mvl, "qty": 10, "price": 10.1}]})
    inv_post(api, {"type": "CI", "trd": "CAR", "ref": "FN-F", "cur": "EUR", "amt": 10,
                           "lines": [{"amt": 10, "ctype": "FR"}], "alloc": [{"mvl": mvl, "amt": 10}]})
    so = so_with(api, "CUS", [{"sku": "FN1", "qty": 4, "price": 20}])
    deliver(api, "CUS", so["lines"][0]["id"], 4)
    inv = api.post(f"/sales/{so['id']}/invoice")
    r = api.post("/finance/post")
    assert r["problems"] == [] and r["posted"] > 0
    assert api.post("/finance/post")["posted"] == 0                                          # idempotent
    for e in api.get("/finance/journal?limit=2000")["entries"]:
        assert round(e["dr"] - e["cr"], 2) == 0, e["num"]
    fn = _tb(api, "FN1")
    stk = [s for s in api.get("/stock/FN1") if s["loc_id"] == api.W1][0]
    assert fn.get("1200") == round(stk["qty"] * stk["val"], 2) == 66.6                         # 6 x 11.10
    assert fn.get("2150", 0) == 0 and fn.get("2160", 0) == 0                                  # GRNI and landed accrual cleared
    assert fn.get("5000") == 44.4 and fn.get("4000") == -80                                   # cost of sales, revenue
    j = api.get(f"/finance/journal?q={inv['num']}")["entries"][0]
    vat = [l for l in j["lines"] if l["acc"] == "2200"][0]
    deb = [l for l in j["lines"] if l["acc"] == "1100"][0]
    assert (vat["cr"], vat["vcod"], deb["dr"], deb["party"]) == (18.4, "S23", 98.4, "CUS")
    # the credit note reverses the sale: revenue and VAT back to zero for the part, the debtor too
    cc = api.post(f"/customer-invoices/{inv['id']}/credit")
    api.post("/finance/post")
    fn = _tb(api, "FN1")
    assert fn.get("4000", 0) == 0
    jc = api.get(f"/finance/journal?q={cc['num']}")["entries"][0]
    assert [l["cr"] for l in jc["lines"] if l["acc"] == "1100"] == [98.4]
    assert [l["dr"] for l in jc["lines"] if l["acc"] == "2200"] == [18.4]


def test_finance_rules_departments_corrections_export_and_close(api):
    """A WSHOP rule sends workshop sales to 4010 with the department as analytic code. A missing rule blocks the export
    and names what is missing. A cancelled receipt line posts a correction. Export: a batch, a CSV, nothing twice;
    closing the period dates later postings after it."""
    import csv, io
    setup = api.get("/finance/setup")
    deps = api.get("/departments")["deps"]
    if not any(d["code"] == "WSHOP" for d in deps):
        api.put("/departments", {"deps": [{"id": d["id"], "code": d["code"], "name": d["name"], "own": d["own_code"],
                                           "fact": d["fact"]} for d in deps] + [{"code": "WSHOP", "name": "Workshop"}],
                                 "companies": []})
    rules = [{"own": r["own_code"], "flow": r["flow"], "fam": r["fam"], "dep": r["dep_code"], "vreg": r["vreg"], "acc": r["acc"]}
             for r in setup["rules"]]
    api.put("/finance/rules", rules + [{"flow": "SALE", "dep": "WSHOP", "acc": "4010"}])
    assert api.get("/finance/resolve?flow=SALE&fam=GOODS&dep=WSHOP&vreg=DOM")["acc"] == "4010"
    assert api.get("/finance/resolve?flow=SALE&fam=GOODS&dep=WSHOP&vreg=EU")["acc"] == "4050"   # VAT regime weighs more
    so = so_with(api, "CUS", [{"sku": "P100", "qty": 1, "price": 30}], confirm=False)
    api.post("/departments/assign", {"doc": "orh", "id": so["id"], "dep": "WSHOP"})
    so = api.post(f"/sales/{so['id']}/action", {"action": "confirm"})
    deliver(api, "CUS", so["lines"][0]["id"], 1)
    inv = api.post(f"/sales/{so['id']}/invoice")
    api.post("/finance/post")
    j = api.get(f"/finance/journal?q={inv['num']}")["entries"][0]
    sale = [l for l in j["lines"] if l["flow"] == "SALE"][0]
    assert (sale["acc"], sale["dep"]) == ("4010", "WSHOP")
    # no rule for cost of sales: a new delivery cannot post, and the export says why
    api.put("/finance/rules", [r for r in rules if r["flow"] != "COGS"])
    so2 = so_with(api, "CUS", [{"sku": "P100", "qty": 1, "price": 30}])
    deliver(api, "CUS", so2["lines"][0]["id"], 1)
    pend = api.get("/finance/pending")
    assert any("no account for COGS" in p["msg"] for p in pend["problems"])
    from datetime import date
    today = date.today().isoformat()
    assert "cannot be posted" in api.fails("POST", "/finance/exports", {"own": "OWN", "dto": today})
    api.put("/finance/rules", rules + [{"flow": "SALE", "dep": "WSHOP", "acc": "4010"}])
    # a receipt line cancelled after posting: a correction takes it back
    [(rc_id, mvl)] = _po_received(api, "FN2", 5, 4, [5])
    api.post("/finance/post")
    before = _tb(api, "FN2")
    assert before.get("1200") == 24.0                                                          # 5 x 4 x 1.2
    rc = api.get(f"/receipts/{rc_id}")
    api.post(f"/receipts/{rc_id}/lines/{rc['lines'][0]['line']}/cancel", {"reason": "wrong part"})
    r = api.post("/finance/post")
    assert any(e["kind"] == "C" and e["snum"] == rc["num"] for e in r["entries"])
    assert _tb(api, "FN2").get("1200", 0) == 0
    # export: everything up to today, then nothing twice
    ex = api.post("/finance/exports", {"own": "OWN", "dto": today})
    assert ex["num"].startswith("EX") and ex["nent"] > 0 and round(ex["dr"] - ex["cr"], 2) == 0
    assert "Nothing new" in api.fails("POST", "/finance/exports", {"own": "OWN", "dto": today})
    raw = api.c.get(f"/api/finance/exports/{ex['num']}/csv", headers=api.h)
    rows = list(csv.reader(io.StringIO(raw.content.decode("utf-8-sig"))))
    assert rows[0][:4] == ["Batch", "Company", "Journal", "Entry"] and "Department" in rows[0] and len(rows) - 1 == ex["nlin"]
    pulled = api.get(f"/finance/api/entries?batch={ex['num']}")["batches"][0]
    assert len(pulled["entries"]) == ex["nent"]
    assert any(p["code"] == "CUS" for p in api.get("/finance/api/parties")["parties"])
    # close the period: what posts next is dated after it
    ex2_err = api.fails("POST", "/finance/exports", {"own": "OWN", "dto": today, "close": True})
    assert "Nothing new" in ex2_err
    so3 = so_with(api, "CUS", [{"sku": "P100", "qty": 1, "price": 30}])
    deliver(api, "CUS", so3["lines"][0]["id"], 1)
    api.post("/finance/exports", {"own": "OWN", "dto": today, "close": True})
    so4 = so_with(api, "CUS", [{"sku": "P100", "qty": 1, "price": 30}])
    dl = deliver(api, "CUS", so4["lines"][0]["id"], 1)
    api.post("/finance/post")
    e = api.get(f"/finance/journal?q={dl['num']}")["entries"][0]
    assert e["ddoc"] > today and e["jex_num"] is None


def test_finance_night_run_exports_each_company_to_files_and_blocked_documents_wait(api, tmp_path):
    """The night run posts, makes one batch per own company with what is not exported yet and writes its CSV in the
    folder. A document that cannot be posted does not stop it: it goes out in a later run once its rule is there.
    Due once a day, after its time; nothing new = no batch."""
    import csv, io
    from datetime import date, datetime
    import finance
    from core import get_conn
    from datetime import timedelta
    today = (date.today() + timedelta(days=5)).isoformat()    # an earlier test closed the books up to today
    setup = api.get("/finance/setup")
    rules = [{"own": r["own_code"], "flow": r["flow"], "fam": r["fam"], "dep": r["dep_code"], "vreg": r["vreg"], "acc": r["acc"]}
             for r in setup["rules"]]
    s = api.put("/finance/settings", {"perpetual": True, "auto": True, "auto_time": "03:30", "auto_dir": str(tmp_path),
                                      "jnl": setup["jnl"], "dims": setup["dims"], "sep": ";"})
    assert (s["auto"], s["auto_time"], s["auto_dir"]) == (True, "03:30", str(tmp_path))
    assert "like 02:00" in api.fails("PUT", "/finance/settings", {"auto": True, "auto_time": "25:00"})
    so = so_with(api, "CUS", [{"sku": "P100", "qty": 1, "price": 40}])
    deliver(api, "CUS", so["lines"][0]["id"], 1)
    inv = api.post(f"/sales/{so['id']}/invoice")
    api.put("/finance/rules", [r for r in rules if r["flow"] != "COGS"])             # the delivery cannot post
    conn = get_conn()
    try:
        assert finance.auto_due(conn, datetime.combine(date.today(), datetime.min.time()).replace(hour=3, minute=40))
        assert not finance.auto_due(conn, datetime.combine(date.today(), datetime.min.time()).replace(hour=3, minute=0))
        out = finance.auto_run(conn, dto=today)
        assert out["error"] is None and out["problems"] >= 1
        b = [x for x in out["batches"] if x["own"] == "OWN"][0]
        rows = list(csv.reader(io.StringIO(open(b["file"], encoding="utf-8-sig").read()), delimiter=";"))
        docs = {r[5] for r in rows[1:]}
        assert inv["num"] in docs and rows[0][0] == "Batch"
        assert not finance.auto_due(conn, datetime.now().replace(hour=23, minute=59))    # once a day
        api.put("/finance/rules", rules)
        out2 = finance.auto_run(conn, dto=today)                                         # the delivery goes out now
        b2 = [x for x in out2["batches"] if x["own"] == "OWN"][0]
        assert b2["num"] != b["num"] and out2["problems"] == 0
        assert {x["num"] for x in api.get("/finance/exports")} >= {b["num"], b2["num"]}
        assert not [x for x in finance.auto_run(conn, dto=today)["batches"] if x["own"] == "OWN"]   # nothing new
    finally:
        conn.close()
    api.put("/finance/settings", {"perpetual": True, "auto": False, "jnl": setup["jnl"], "dims": setup["dims"], "sep": ","})


def test_supplier_vat_is_required_checked_and_posted_as_typed(api):
    """5.1: the VAT printed on a supplier document is required. A gap with the calculation (part VAT class x supplier's
    regime) is refused until confirmed; then the typed VAT is what posts, and the creditor is net + that VAT.
    An EU supplier charges none: reverse charge posts input and output VAT both. An invoice to receive needs none."""
    import csv, io
    [(rc, mvl)] = _po_received(api, "VT1", 10, 10, [10])                          # 100.00 net, 23 % -> 23.00
    body = {"type": "SI", "trd": "SUP", "ref": "VT-1", "cur": "EUR", "amt": 100, "lines": [{"mvl": mvl, "qty": 10, "price": 10}]}
    assert "Enter the VAT" in api.fails("POST", "/invoices", body)
    calc = api.post("/invoices/vat-calc", {"type": "SI", "trd": "SUP", "lines": body["lines"]})
    assert calc["charged"] == 23.0 and calc["lines"][0]["rate"] == 23
    msg = api.fails("POST", "/invoices", {**body, "vat": 21.5})
    assert "differs from the calculated 23.00" in msg and "confirm" in msg
    inv = api.post("/invoices", {**body, "vat": 21.5, "vat_ok": True})
    assert (inv["vat"], inv["vatc"]) == (21.5, 23.0)
    api.post("/finance/post")
    e = [x for x in api.get(f"/finance/journal?q={inv['num']}")["entries"] if x["snum"] == inv["num"]][0]
    vat_in = sum(l["dr"] - l["cr"] for l in e["lines"] if l["flow"] == "VATIN")
    cred = sum(l["cr"] - l["dr"] for l in e["lines"] if l["flow"] == "CREDITOR")
    assert (round(vat_in, 2), round(cred, 2)) == (21.5, 121.5)
    # a rounding gap within 5 cent goes through without asking
    [(rc2, mvl2)] = _po_received(api, "VT2", 3, 3.33, [3])                       # 9.99 -> 2.30
    api.post("/invoices", {"type": "SI", "trd": "SUP", "ref": "VT-2", "cur": "EUR", "lines": [{"mvl": mvl2, "qty": 3, "price": 3.33}],
                           "vat": 2.33})
    # EU supplier: nothing charged, reverse charge self-assessed in the books
    api.post("/third-parties", {"code": "EUS", "name": "EU supplier", "role": "S", "vreg": "EU"})
    ci = {"type": "CI", "trd": "EUS", "ref": "EU-1", "cur": "EUR", "amt": 50, "lines": [{"amt": 50, "ctype": "FR"}],
          "alloc": [{"mvl": mvl, "amt": 50}]}
    assert api.post("/invoices/vat-calc", {"type": "CI", "trd": "EUS", "lines": ci["lines"]})["charged"] == 0
    assert "differs" in api.fails("POST", "/invoices", {**ci, "vat": 11.5})
    c = api.post("/invoices", {**ci, "vat": 0})
    api.post("/finance/post")
    e = [x for x in api.get(f"/finance/journal?q={c['num']}")["entries"] if x["snum"] == c["num"]][0]
    assert round(sum(l["dr"] for l in e["lines"] if l["flow"] == "VATIN"), 2) == 11.5
    assert round(sum(l["cr"] for l in e["lines"] if l["flow"] == "VATOUT"), 2) == 11.5
    assert round(sum(l["cr"] - l["dr"] for l in e["lines"] if l["flow"] == "CREDITOR"), 2) == 50
    # an invoice to receive needs no VAT; posting it as their invoice does
    [(rc3, mvl3)] = _po_received(api, "VT3", 2, 5, [2])
    drafts = [api.get(f"/invoices/{x['id']}") for x in api.get("/invoices?match=W&trd=SUP")]
    d = next((x for x in drafts if any(l["mvl"] == mvl3 for l in x["lines"])), None) or \
        api.post("/invoices", {"type": "SI", "trd": "SUP", "draft": True, "lines": [{"mvl": mvl3}]})
    assert d["vat"] is None
    assert "Enter the VAT" in api.fails("POST", f"/invoices/{d['id']}/post", {"ref": "VT-3"})
    p = api.post(f"/invoices/{d['id']}/post", {"ref": "VT-3", "vat": 2.3})
    assert p["vat"] == 2.3
    # the invoice export carries it
    raw = api.c.get("/api/invoice-export?side=supplier", headers=api.h).content.decode("utf-8-sig")
    row = [r for r in csv.reader(io.StringIO(raw), delimiter=";") if r and r[2] == "VT-1"][0]
    assert (row[10], row[12]) == ("21.50", "121.50")


def test_third_party_never_twice(api):
    """5.1: typing a new third party lists the ones that look like it (legal form, case, accents and punctuation set
    aside; same VAT number, email domain). On save: the same VAT number is refused; the same name needs a confirmation.
    The import refuses both. A supplier that also subcontracts gets the role on its record — no second one."""
    api.post("/third-parties", {"name": "Liffey Freight Services Ltd", "role": "S", "vatn": "IE 6388047V", "mail": "ap@liffeyfreight.ie"})
    dp = [t for t in api.get("/third-parties/search?q=Liffey Freight Services*") if t["name"] == "Liffey Freight Services Ltd"][0]
    hits = api.get("/third-parties/lookalikes?name=LIFFEY-FREIGHT SERVICES LIMITED")
    assert hits and hits[0]["code"] == dp["code"] and "same name" in hits[0]["why"]
    assert api.get("/third-parties/lookalikes?name=Liffey Freight Servces")[0]["code"] == dp["code"]          # a letter missing
    assert "same email domain @liffeyfreight.ie" in api.get("/third-parties/lookalikes?mail=sales@liffeyfreight.ie")[0]["why"]
    assert api.get("/third-parties/lookalikes?mail=joe@gmail.com") == []                                  # public mailbox
    # same VAT number (written differently): refused, says which one
    msg = api.fails("POST", "/third-parties", {"name": "DP Services", "role": "M", "vatn": "6388047 V"})
    assert dp["code"] in msg and "VAT number" in msg
    # same name: a confirmation
    msg = api.fails("POST", "/third-parties", {"name": "Liffey Freight Services Limited", "role": "C"})
    assert msg.startswith("LOOKALIKE:") and dp["code"] in msg
    other = api.post("/third-parties", {"name": "Liffey Freight Services Limited", "role": "C", "not_duplicate": True})
    assert other["code"].startswith("CU-")
    # the subcontractor role goes on the existing supplier
    t = api.patch(f"/third-parties/{dp['code']}", {"role": "SM"})
    assert t["role"] == "SM" and t["code"] == dp["code"]
    # a VAT number typed on another third party: refused too
    assert dp["code"] in api.fails("PATCH", f"/third-parties/{other['code']}", {"vatn": "IE6388047V"})
    # the import: same VAT, same name, twice in the file
    r = _imp(api, "TRD", ["Code", "Name", "Roles", "VAT number"],
             [["SU-99001", "Port of Dublin Services", "S", "IE6388047V"],
              ["SU-99002", "liffey freight services", "S", None],
              ["SU-99003", "Brand New Ltd", "S", "IE1234567T"],
              ["SU-99004", "Other New Ltd", "S", "IE 1234567T"]])
    errs = {l["key"]: l["detail"] for l in r["errors"]}
    assert "already on" in errs.get("SU-99001", "") and "Looks like" in errs.get("SU-99002", "")
    assert "also on SU-99003" in errs.get("SU-99004", "") and "SU-99003" not in errs


def test_merge_two_third_parties(api):
    """5.1: a supplier created twice (one as supplier, one as carrier) is merged: the kept one gets both roles, the
    empty fields of the other, its documents, prices, POs, invoices and locations (a clashing location code renamed);
    the other stays inactive, "merged into", out of the look-alike list. Own companies are refused."""
    a = api.post("/third-parties", {"name": "Merge Freight", "role": "S", "lead": 7, "mail": "ap@mergefreight.ie",
                                    "locations": [{"code": "A", "name": "Depot", "type": "WH"}]})
    b = api.post("/third-parties", {"name": "Merge Freight Carriers", "role": "T", "lead": 3,
                                    "locations": [{"code": "A", "name": "Yard", "type": "WH"}]})
    api.post("/parts", {"sku": "MG1", "name": "Merge part", "uni": "u"})
    api.post("/parts/MG1/suppliers", {"supplier": a["code"], "price": 5, "cur": "EUR", "fdef": 1})
    p = api.get(f"/third-parties/merge/preview?src={a['code']}&dst={b['code']}")
    assert p["role"] == "ST"
    assert {f["key"] for f in p["fields"]} >= {"lead"} and {f["key"] for f in p["fills"]} >= {"mail"}
    assert any(m["what"] == "part supplier lines" for m in p["moves"]) and p["renamed"] == [{"code": "A", "to": "A2"}]
    assert "own company" in api.fails("GET", f"/third-parties/merge/preview?src={a['code']}&dst=OWN")
    r = api.post("/third-parties/merge", {"src": a["code"], "dst": b["code"], "take": {"lead": "src"}})
    assert r["kept"] == b["code"] and r["role"] == "ST"
    kept = api.get(f"/third-parties/{b['code']}")
    assert (kept["role"], kept["lead"], kept["mail"]) == ("ST", 7, "ap@mergefreight.ie")
    assert sorted(l["full"] for l in kept["locations"]) == sorted([b["code"] + "A", b["code"] + "A2"])
    sup = api.get("/parts/MG1/suppliers")
    sup = sup.get("suppliers", sup) if isinstance(sup, dict) else sup
    assert [x.get("code") or x.get("supplier") for x in sup] == [b["code"]]
    gone = api.get(f"/third-parties/{a['code']}")
    assert (gone["fact"], gone["mrg_code"]) == (0, b["code"])
    assert all(x["code"] != a["code"] for x in api.get("/third-parties/lookalikes?name=Merge Freight"))
    assert "already merged" in api.fails("POST", "/third-parties/merge", {"src": a["code"], "dst": b["code"]})


def test_quote_prices_a_made_part_on_its_cost_times_the_margin(api):
    """5.1 #7: on a quotation, a made part is proposed at its cost x the coefficient of its pricing rule — the cost being
    its average cost in stock (WAP) when it has stock, else the estimate of BOM + routing for the quoted quantity (the
    set-up spread over it: a small quantity costs more a piece). Typed prices win; orders keep the usual rules."""
    api.get("/parts/MC1", ok=False)
    if api.status == 404:
        _mo_world(api)
    _made(api, "QF1", "Quoted frame")
    b = api.post("/boms", {"sku": "QF1"})
    api.put(f"/boms/{b['id']}/lines", [{"sku": "MC1", "qty": 1}])
    api.post(f"/boms/{b['id']}/action", {"action": "release"})
    r = api.post("/routings", {"sku": "QF1"})
    api.put(f"/routings/{r['id']}/ops", [{"name": "Machine", "ccn": "MOC", "setup": 2, "run": 0.5}])
    api.post(f"/routings/{r['id']}/action", {"action": "release"})
    grid = api.get("/pricing/rules")
    keep = [{k: g[k] for k in ("id", "brd", "ctg", "lvl", "ptyp", "base", "coef", "note")} | {"customer": g["customer"]} for g in grid]
    api.put("/pricing/rules", keep + [{"ptyp": "M", "base": "MC", "coef": 1.5}])
    try:
        p1 = api.get(f"/pricing/price?sku=QF1&loc_id={api.W1}&customer=CUS&quote=true&qty=1")
        p10 = api.get(f"/pricing/price?sku=QF1&loc_id={api.W1}&customer=CUS&quote=true&qty=10")
        assert p1["calc"]["basis"] == "EST" and p1["calc"]["coef"] == 1.5
        assert p1["price"] == round(p1["calc"]["cost"] * 1.5, 2) and p1["calc"]["margin"] == 33.3
        assert p1["calc"]["cost"] > p10["calc"]["cost"]                        # 2 h set-up on 1 piece vs 10
        qo = api.post("/sales", {"type": "QO", "customer": "CUS", "loc_id": api.W1})
        qo = api.post(f"/sales/{qo['id']}/lines", {"sku": "QF1", "qty": 10})
        assert qo["lines"][-1]["price"] == p10["price"]                          # empty price = the proposal
        qo = api.post(f"/sales/{qo['id']}/lines", {"sku": "QF1", "qty": 1, "price": 999})
        assert qo["lines"][-1]["price"] == 999                                   # typed: more margin
        # with stock, its average cost is the base
        api.post("/movements", {"type": "AI", "loc_id": api.W1, "note": "made earlier", "lines": [{"sku": "QF1", "qty": 2, "val": 40}]})
        pw = api.get(f"/pricing/price?sku=QF1&loc_id={api.W1}&customer=CUS&quote=true&qty=1")
        assert (pw["calc"]["basis"], pw["calc"]["cost"], pw["price"]) == ("WAP", 40, 60)
        # not a quote: the usual standard-cost rule
        assert "calc" not in api.get(f"/pricing/price?sku=QF1&loc_id={api.W1}&customer=CUS")
    finally:
        api.put("/pricing/rules", keep)
