"""1.0.1: one test per bug fixed after the first release."""
import threading

import pytest

from test_flows import deliver, so_with


def _part(api, sku, uni="u", qty=100):
    api.post("/parts", {"sku": sku, "name": sku, "uni": uni})
    api.post("/movements", {"type": "AI", "loc_id": api.W1, "note": "opening", "lines": [{"sku": sku, "qty": qty, "val": 5}]})


def _sold(api, sku, qty, price, *extra, uni="u", invoice=True):
    """Ordered, delivered, invoiced: (order, order line id, invoice)."""
    _part(api, sku, uni)
    so = so_with(api, "CUS", [{"ltyp": "P", "sku": sku, "qty": qty, "price": price}, *extra])
    o = so["lines"][0]["id"]
    deliver(api, "CUS", o, qty)
    return so, o, api.post(f"/sales/{so['id']}/invoice") if invoice else None


def _back(api, orl, qty):
    return deliver(api, "CUS", orl, qty, type="RC", rret="RF")["credits"]


def test_fixed_discount_comes_back_with_the_goods(api):
    so, o, inv = _sold(api, "V1FD", 10, 10, {"ltyp": "D", "price": 20})
    assert inv["total_net"] == 80
    assert [c["total_net"] for c in _back(api, o, 5)] == [40]       # half the goods, half the discount
    assert [c["total_net"] for c in _back(api, o, 3)] == [24]
    assert [c["total_net"] for c in _back(api, o, 2)] == [16]       # 80 in all, to the cent


def test_fixed_discount_is_given_once_even_after_a_partial_return(api):
    _part(api, "V1ON")
    so = so_with(api, "CUS", [{"ltyp": "P", "sku": "V1ON", "qty": 10, "price": 10}, {"ltyp": "D", "price": 20}])
    o = so["lines"][0]["id"]
    deliver(api, "CUS", o, 5)
    assert api.post(f"/sales/{so['id']}/invoice")["total_net"] == 30
    assert [c["total_net"] for c in _back(api, o, 1)] == [6]
    deliver(api, "CUS", o, 5)
    assert api.post(f"/sales/{so['id']}/invoice")["total_net"] == 50


def test_kg_credited_with_three_decimals(api):
    so, o, inv = _sold(api, "V1KG", 1.125, 1000, uni="kg")
    c = _back(api, o, 0.004)
    assert (c[0]["lines"][0]["qty"], c[0]["total_net"]) == (0.004, 4)
    c = _back(api, o, 1.121)
    assert (c[0]["lines"][0]["qty"], c[0]["total_net"]) == (1.121, 1121)


def test_kg_several_deliveries_invoiced_in_full(api):
    _part(api, "V1K3", "kg")
    so = so_with(api, "CUS", [{"ltyp": "P", "sku": "V1K3", "qty": 3.375, "price": 1000}])
    for _ in range(3):
        deliver(api, "CUS", so["lines"][0]["id"], 1.125)
    assert [l["qty"] for l in api.post(f"/sales/{so['id']}/invoice")["lines"]] == [1.125] * 3
    assert api.get(f"/sales/{so['id']}/billing")["to_invoice"] == []


@pytest.mark.parametrize("extra,sku,total", [((), "V1C1", 100), (({"ltyp": "D", "price": 20},), "V1C2", 80),
                                             (({"ltyp": "D", "dpct": 10},), "V1C3", 90)])
def test_invoice_never_credited_for_more_than_it_was(api, extra, sku, total):
    so, o, inv = _sold(api, sku, 10, 10, *extra)
    assert inv["total_net"] == total
    first = _back(api, o, 2)[0]["total_net"]
    rest = api.post(f"/customer-invoices/{inv['id']}/credit")["total_net"]
    assert round(first + rest, 2) == total
    again = api.post(f"/sales/{so['id']}/invoice")
    assert again["lines"][0]["qty"] == 8                            # what the customer really kept


def test_invoice_fully_returned_has_nothing_left_to_credit(api):
    so, o, inv = _sold(api, "V1C4", 10, 10)
    _back(api, o, 10)
    assert "already been credited" in api.fails("POST", f"/customer-invoices/{inv['id']}/credit")


def _together(api, url, body, n=4):
    out, gate = [], threading.Barrier(n)

    def go():
        gate.wait()
        try:
            out.append(api.c.request("POST", "/api" + url, json=body, headers=api.h).status_code)
        except Exception as e:                                      # an internal error of the app
            out.append(repr(e))
    ts = [threading.Thread(target=go) for _ in range(n)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    return sorted(out, key=str)


def test_same_instant_posts_once(api):
    _part(api, "V1RC", qty=1000)
    for _ in range(12):
        so = so_with(api, "CUS", [{"ltyp": "P", "sku": "V1RC", "qty": 5, "price": 10}])
        o = so["lines"][0]["id"]
        body = {"customer": "CUS", "loc_id": api.W1, "lines": [{"orl": o, "qty": 5}]}
        assert _together(api, "/deliveries", body) == [201, 400, 400, 400]
        assert _together(api, f"/sales/{so['id']}/invoice", {}) == [201, 400, 400, 400]


def test_same_instant_receipt_once(api):
    for _ in range(8):
        po = api.post("/purchase-orders", {"supplier": "SUP", "own": "OWN"})
        po = api.post(f"/purchase-orders/{po['id']}/lines", {"sku": "P300", "qty": 5, "price": 10, "loc_id": api.W1})
        po = api.post(f"/purchase-orders/{po['id']}/action", {"action": "send"})
        body = {"supplier": "SUP", "loc_id": api.W1, "lines": [{"orl": po["lines"][0]["id"], "qty": 5}]}
        assert _together(api, "/receipts", body) == [201, 400, 400, 400]


def test_delivery_checks_total_customer_and_warehouse(api):
    _part(api, "V1DL")
    so = so_with(api, "CUS", [{"ltyp": "P", "sku": "V1DL", "qty": 5, "price": 10}])
    o = so["lines"][0]["id"]
    d = {"customer": "CUS", "loc_id": api.W1, "lines": [{"orl": o, "qty": 5}, {"orl": o, "qty": 5}]}
    assert "still to deliver" in api.fails("POST", "/deliveries", d)
    one = [{"orl": o, "qty": 5}]
    assert "not an order of EUC" in api.fails("POST", "/deliveries", {"customer": "EUC", "loc_id": api.W1, "lines": one})
    assert "does not ship from" in api.fails("POST", "/deliveries", {"customer": "CUS", "loc_id": api.W2, "lines": one})
    api.post("/deliveries", {"customer": "CUS", "loc_id": api.W1, "lines": [{"orl": o, "qty": 2}, {"orl": o, "qty": 3}]})


def test_accepted_quote_stays_accepted(api):
    _part(api, "V1QO")
    q = api.post("/sales", {"type": "QO", "customer": "CUS", "loc_id": api.W1})
    api.post(f"/sales/{q['id']}/lines", {"ltyp": "P", "sku": "V1QO", "qty": 1, "price": 10})
    so = api.post(f"/sales/{q['id']}/action", {"action": "accept"})["order"]
    for act in ("reject", "expire", "cancel", "reopen", "accept"):
        api.fails("POST", f"/sales/{q['id']}/action", {"action": act})
    assert "confirm the sales order" in api.fails("POST", f"/sales/{so['id']}/action", {"action": "send"})


def test_delivered_line_keeps_its_price(api):
    so, o, inv = _sold(api, "V1PR", 5, 10)
    api.fails("PATCH", f"/sales/{so['id']}/lines/1", {"fshrt": 0, "price": 1})
    assert api.get(f"/sales/{so['id']}")["lines"][0]["price"] == 10
    api.patch(f"/sales/{so['id']}/lines/1", {"fshrt": 1})


def test_wrong_dates_are_refused(api):
    _part(api, "V1DT")
    line = [{"sku": "V1DT", "qty": 1}]
    for bad in ("31/12/2026", "2026-02-30", "20261231"):
        assert "YYYY-MM-DD" in api.fails("POST", "/movements", {"type": "AI", "loc_id": api.W1, "ddoc": bad, "note": "x", "lines": line})
        assert api.status == 400
    api.post("/movements", {"type": "AI", "loc_id": api.W1, "ddoc": "", "note": "x", "lines": line})
    for url in ("/mfg/capacity?start=abc", "/mfg/load?start=abc"):
        api.fails("GET", url)
        assert api.status == 400
    assert api.get("/sop/compare?ids=99999")["scenarios"] == []
