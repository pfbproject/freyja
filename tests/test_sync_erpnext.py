"""The ERPNext connector, against a fake ERPNext that behaves like the Frappe REST API
(token auth, /api/resource lists with filters, inserts, a Journal Entry that must balance,
party only on receivable / payable accounts, cost centre required on income / expense,
the Payment Ledger filled on submit). Nothing leaves the machine.

Runs after test_flows.py (file order) and puts the finance settings back as it found them.
"""
import json
import urllib.parse
from datetime import date

import pytest

from test_flows import _po_received, deliver, inv_post, so_with


class FakeERPNext:
    """Just enough ERPNext for the connector."""

    def __init__(self, key="k1", secret="s1"):
        self.token = f"token {key}:{secret}"
        self.docs = {"Company": {"Test Co Ltd": {"name": "Test Co Ltd", "abbr": "TC", "default_currency": "EUR"}},
                     "Account": {}, "Cost Center": {"Main - TC": {"name": "Main - TC", "company": "Test Co Ltd", "is_group": 0},
                                                    "Workshop - TC": {"name": "Workshop - TC", "company": "Test Co Ltd", "is_group": 0}},
                     "Customer": {}, "Supplier": {}, "Journal Entry": {}, "Payment Ledger Entry": {}}
        self.n = {"JE": 0, "PE": 0, "PLE": 0, "CUST": 0, "SUPP": 0}
        self.calls = []
        self.down = False

    # ── what the tests do on the ERPNext side ──
    def add_account(self, name, root, atype=""):
        self.docs["Account"][name] = {"name": name, "company": "Test Co Ltd", "root_type": root, "account_type": atype,
                                      "is_group": 0, "disabled": 0}

    def je_of(self, sm_num):
        return next(d for d in self.docs["Journal Entry"].values() if d.get("cheque_no") == sm_num)

    def pay(self, je_name, amount, ptype="Customer"):
        """A payment allocated against one journal entry (amount positive = reduces what is owed)."""
        self.n["PE"] += 1
        pe = f"ACC-PAY-{self.n['PE']:04d}"
        self._ple(pe, "Payment Entry", je_name, -amount)
        return pe

    def unpay(self, pe):
        for p in self.docs["Payment Ledger Entry"].values():
            if p["voucher_no"] == pe:
                p["delinked"] = 1

    def _ple(self, voucher, vtype, against, amount):
        self.n["PLE"] += 1
        n = f"PLE{self.n['PLE']}"
        self.docs["Payment Ledger Entry"][n] = {"name": n, "voucher_type": vtype, "voucher_no": voucher,
                                                "against_voucher_type": "Journal Entry", "against_voucher_no": against,
                                                "amount": round(amount, 2), "posting_date": date.today().isoformat(),
                                                "delinked": 0}

    # ── the HTTP side ──
    def __call__(self, method, url, headers, data, timeout):
        if self.down:
            raise OSError("connection refused")
        self.calls.append((method, url))
        if headers.get("Authorization") != self.token:
            return 401, json.dumps({"exc_type": "AuthenticationError", "message": "Invalid token"}).encode()
        u = urllib.parse.urlparse(url)
        q = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
        path = urllib.parse.unquote(u.path)
        if path == "/api/method/frappe.auth.get_logged_user":
            return 200, json.dumps({"message": "freyja@test.ie"}).encode()
        parts = path.split("/")[3:]                      # /api/resource/<dt>[/<name>]
        dt = parts[0]
        store = self.docs[dt]
        if method == "GET" and len(parts) == 2:
            d = store.get(parts[1])
            return (200, json.dumps({"data": d}).encode()) if d else \
                (404, json.dumps({"exc_type": "DoesNotExistError", "message": f"{dt} {parts[1]} not found"}).encode())
        if method == "GET":
            rows = [d for d in store.values() if self._match(d, json.loads(q.get("filters", "[]")))]
            fields = json.loads(q.get("fields", '["name"]'))
            return 200, json.dumps({"data": [{f: r.get(f) for f in fields} for r in rows]}).encode()
        if method == "POST":
            return self._insert(dt, json.loads(data))
        return 405, b"{}"

    @staticmethod
    def _match(d, filters):
        for f, op, v in filters:
            x = d.get(f)
            if op == "=" and x != v:
                return False
            if op == "<" and not (x < v):
                return False
            if op == "in" and x not in v:
                return False
        return True

    def _err(self, msg, status=417):
        return status, json.dumps({"exc_type": "ValidationError",
                                   "_server_messages": json.dumps([json.dumps({"message": msg})])}).encode()

    def _insert(self, dt, doc):
        if dt in ("Customer", "Supplier"):
            k = "CUST" if dt == "Customer" else "SUPP"
            self.n[k] += 1
            doc["name"] = f"{k}-{self.n[k]:05d}"
            self.docs[dt][doc["name"]] = doc
            return 200, json.dumps({"data": doc}).encode()
        if dt != "Journal Entry":
            return 403, b"{}"
        dr = round(sum(a["debit_in_account_currency"] for a in doc["accounts"]), 2)
        cr = round(sum(a["credit_in_account_currency"] for a in doc["accounts"]), 2)
        if dr != cr:
            return self._err(f"Total Debit must be equal to Total Credit. The difference is {dr - cr}")
        for a in doc["accounts"]:
            acc = self.docs["Account"].get(a["account"])
            if not acc:
                return self._err(f"Account {a['account']} does not exist", 404)
            if a.get("party") and acc["account_type"] not in ("Receivable", "Payable"):
                return self._err(f"Party Type and Party can only be set for Receivable / Payable account {a['account']}")
            if acc["account_type"] in ("Receivable", "Payable") and not a.get("party"):
                return self._err(f"Party Type and Party is required for Receivable / Payable account {a['account']}")
            if a.get("party") and a["party"] not in self.docs[a["party_type"]]:
                return self._err(f"{a['party_type']} {a['party']} does not exist", 404)
            if acc["root_type"] in ("Income", "Expense") and not a.get("cost_center"):
                return self._err(f"Cost Center is required for 'Profit and Loss' account {a['account']}")
        self.n["JE"] += 1
        doc["name"] = f"ACC-JV-2026-{self.n['JE']:05d}"
        doc.setdefault("docstatus", 0)
        self.docs["Journal Entry"][doc["name"]] = doc
        if doc["docstatus"] == 1:
            for a in doc["accounts"]:
                at = self.docs["Account"][a["account"]]["account_type"]
                if at in ("Receivable", "Payable"):
                    amt = a["debit_in_account_currency"] - a["credit_in_account_currency"]
                    self._ple(doc["name"], "Journal Entry", doc["name"], amt if at == "Receivable" else -amt)
        return 200, json.dumps({"data": doc}).encode()


ROOT = {"A": "Asset", "L": "Liability", "Q": "Equity", "I": "Income", "X": "Expense"}


@pytest.fixture
def erp(api):
    import erpnext
    fake = FakeERPNext()
    old = erpnext.TRANSPORT
    erpnext.TRANSPORT = fake
    setup = api.get("/finance/setup")
    yield fake
    erpnext.TRANSPORT = old
    api.put("/finance/erpnext/settings", {"on": False})
    api.put("/finance/settings", {"perpetual": True, "auto": False, "jnl": setup["jnl"], "dims": setup["dims"], "sep": ","})


def _inv(api, items):
    so = so_with(api, "CUS", items)
    for l in so["lines"]:
        deliver(api, "CUS", l["id"], l["qty"])
    return api.post(f"/sales/{so['id']}/invoice")


def _sm_entry(api, snum):
    return [e for e in api.get(f"/finance/journal?q={snum}&limit=50")["entries"] if e["snum"] == snum]


def test_erpnext_invoices_out_payments_back(api, erp):
    """Invoices go to ERPNext as balanced journal entries (customer / supplier created, party on the debtor /
    creditor line only, cost centre on every line), once only — even when the answer was lost. A payment
    in ERPNext ticks the invoice paid only when nothing is left; a cancelled payment takes the tick back.
    A cash invoice ticked at the counter but still open in ERPNext is listed, never unticked."""
    import erpnext
    from core import get_conn
    today = date.today().isoformat()
    setup = api.get("/finance/setup")

    # the connector only sends invoices: refused while the stock is perpetual
    assert "Periodic" in api.fails("PUT", "/finance/erpnext/settings",
                                   {"on": True, "url": "https://erp.test", "key": "k1", "secret": "s1", "dfrom": today})
    api.put("/finance/settings", {"perpetual": False, "jnl": setup["jnl"], "dims": setup["dims"], "sep": ","})
    assert "API secret" in api.fails("PUT", "/finance/erpnext/settings",
                                     {"on": True, "url": "https://erp.test", "key": "k1", "dfrom": today})
    s = api.put("/finance/erpnext/settings", {"on": True, "url": "https://erp.test/", "key": "k1", "secret": "s1",
                                              "dfrom": today, "every": 15})
    assert (s["on"], s["url"], s["secret_set"]) == (True, "https://erp.test", True) and "secret" not in s
    # the secret never reaches the change log
    logged = api.get("/log?tbl=cfg&limit=500")["lines"]
    assert any(l["rec"] == "fin.erp.secret" for l in logged) and all("s1" != (l.get("new") or "") for l in logged)
    # and going back to perpetual is refused while it is on
    assert "ERPNext" in api.fails("PUT", "/finance/settings", {"perpetual": True, "jnl": setup["jnl"], "dims": setup["dims"]})

    t = api.post("/finance/erpnext/test")
    assert t["user"] == "freyja@test.ie" and t["companies"][0]["name"] == "Test Co Ltd" and t["warnings"] == []

    # the documents
    inv = _inv(api, [{"sku": "P100", "qty": 2, "price": 50}])                 # 100 + 23 % = 123
    [(rc_id, mvl)] = _po_received(api, "ERP1", 4, 10, [4])
    si = inv_post(api, {"type": "SI", "trd": "SUP", "ref": "SUP-778", "cur": "EUR", "amt": 40,
                                "lines": [{"mvl": mvl, "qty": 4, "price": 10}]})

    # map what is used: company, its cost centre, every account of the invoices
    ov = api.get("/finance/erpnext")
    maps = [{"kind": "CO", "code": "OWN", "ext": "Test Co Ltd"}, {"kind": "CC", "code": "OWN", "ext": "Main - TC"}]
    kinds = {a["code"]: a["kind"] for a in setup["accounts"]}
    for a in ov["accounts"]:
        name = f"{a['code']} - {a['name']} - TC"
        erp.add_account(name, ROOT[kinds.get(a["code"], "X")],
                        {"1100": "Receivable", "2100": "Payable"}.get(a["code"], ""))
        if a["code"] != "4000":                                                # one left out on purpose
            maps.append({"kind": "ACC", "code": a["code"], "ext": name})
    api.put("/finance/erpnext/maps", maps)

    r = api.post("/finance/erpnext/run")
    assert r["error"] is None and r["errors"] >= 1                             # the sale has no ERPNext account
    ov = api.get("/finance/erpnext")
    err = [e for e in ov["errors"] if e["snum"] == inv["num"]]
    assert err and "4000" in err[0]["erpe"]
    # the supplier invoice went: supplier created, party only on the creditor line, cost centre everywhere
    je = erp.je_of(_sm_entry(api, si["num"])[0]["num"])
    assert je["company"] == "Test Co Ltd" and je["docstatus"] == 1 and je["bill_no"] == "SUP-778"
    cred = [a for a in je["accounts"] if a.get("party")]
    assert len(cred) == 1 and cred[0]["party_type"] == "Supplier" and cred[0]["credit_in_account_currency"] == 49.2
    assert erp.docs["Supplier"][cred[0]["party"]]["supplier_name"] == "Supplier"
    assert all(a.get("cost_center") == "Main - TC" for a in je["accounts"])

    # fixed: the sale goes on the next run, the customer is created once
    api.put("/finance/erpnext/maps", [{"kind": "ACC", "code": "4000", "ext": "4000 - Sales — parts and goods - TC"}])
    r = api.post("/finance/erpnext/run")
    assert r["error"] is None and not [e for e in api.get("/finance/erpnext")["errors"] if e["snum"] == inv["num"]]
    jci = erp.je_of(_sm_entry(api, inv["num"])[0]["num"])
    deb = [a for a in jci["accounts"] if a.get("party")][0]
    assert (deb["party_type"], deb["debit_in_account_currency"]) == ("Customer", 123.0)
    cust = deb["party"]
    assert erp.docs["Customer"][cust]["customer_name"] == "Customer" and jci["due_date"]

    # a second run sends nothing again
    n_je = len(erp.docs["Journal Entry"])
    assert api.post("/finance/erpnext/run")["sent"] == 0 and len(erp.docs["Journal Entry"]) == n_je
    # an answer lost on the way: the entry is found by its reference and linked, not created twice
    conn = get_conn()
    try:
        conn.execute("UPDATE jeh SET erp = NULL WHERE snum = ?", (inv["num"],))
        conn.commit()
    finally:
        conn.close()
    r = api.post("/finance/erpnext/run")
    assert r["linked"] == 1 and r["sent"] == 0 and len(erp.docs["Journal Entry"]) == n_je

    # payments: half -> still open, the rest -> paid; cancelled -> back to open
    def paid(inh_id):
        conn = get_conn()
        try:
            return dict(conn.execute("SELECT fpay, perp, eout, pref FROM inh WHERE id = ?", (inh_id,)).fetchone())
        finally:
            conn.close()

    erp.pay(jci["name"], 60)
    api.post("/finance/erpnext/run")
    assert paid(inv["id"]) | {"pref": None} == {"fpay": 0, "perp": 0, "eout": 63.0, "pref": None}
    pe = erp.pay(jci["name"], 63)
    r = api.post("/finance/erpnext/run")
    p = paid(inv["id"])
    assert r["ticked"] >= 1 and (p["fpay"], p["perp"], p["eout"]) == (1, 1, 0.0) and pe in p["pref"]
    erp.unpay(pe)
    r = api.post("/finance/erpnext/run")
    assert r["unticked"] == 1 and paid(inv["id"])["fpay"] == 0
    erp.pay(jci["name"], 63)
    api.post("/finance/erpnext/run")
    assert paid(inv["id"])["fpay"] == 1

    # the supplier invoice paid in ERPNext
    jsi = erp.je_of(_sm_entry(api, si["num"])[0]["num"])
    erp.pay(jsi["name"], 49.2)
    api.post("/finance/erpnext/run")
    assert paid(si["id"])["fpay"] == 1

    # a cash sale ticked at the counter, the till not booked in ERPNext yet: listed, never unticked
    cash = _inv(api, [{"sku": "P100", "qty": 1, "price": 10}])
    api.post(f"/invoices/{cash['id']}/paid", {"paid": True, "pref": "cash"})
    r = api.post("/finance/erpnext/run")
    assert [o["num"] for o in r["open_counter"]] == [cash["num"]] and paid(cash["id"])["fpay"] == 1
    assert paid(cash["id"])["perp"] == 0

    # ERPNext down: the run says so, nothing breaks, the entry waits
    erp.down = True
    other = _inv(api, [{"sku": "P100", "qty": 1, "price": 15}])
    r = api.post("/finance/erpnext/run")
    assert "not reachable" in r["error"]
    erp.down = False
    assert api.post("/finance/erpnext/run")["error"] is None
    assert _sm_entry(api, other["num"])[0]["num"] in {d["cheque_no"] for d in erp.docs["Journal Entry"].values()}

    # due every N minutes once switched on
    conn = get_conn()
    try:
        from datetime import datetime, timedelta
        assert not erpnext.due(conn, datetime.utcnow())
        assert erpnext.due(conn, datetime.utcnow() + timedelta(minutes=16))
    finally:
        conn.close()


def test_erpnext_two_customers_same_name_are_linked_by_hand(api, erp):
    """Two ERPNext customers with the name of ours: nothing is guessed — the entry waits with the reason,
    finance links the right one, the next run sends it to that one."""
    today = date.today().isoformat()
    setup = api.get("/finance/setup")
    api.put("/finance/settings", {"perpetual": False, "jnl": setup["jnl"], "dims": setup["dims"], "sep": ","})
    api.post("/third-parties", {"code": "TWIN", "name": "Twin Motors", "role": "C"})
    api.put("/finance/erpnext/settings", {"on": True, "url": "https://erp.test", "key": "k1", "secret": "s1", "dfrom": today})
    so = so_with(api, "TWIN", [{"sku": "P100", "qty": 1, "price": 20}])
    deliver(api, "TWIN", so["lines"][0]["id"], 1)
    inv = api.post(f"/sales/{so['id']}/invoice")
    ov = api.get("/finance/erpnext")
    kinds = {a["code"]: a["kind"] for a in setup["accounts"]}
    maps = [{"kind": "CO", "code": "OWN", "ext": "Test Co Ltd"}, {"kind": "CC", "code": "OWN", "ext": "Main - TC"}]
    for a in ov["accounts"]:
        name = f"{a['code']} - TC"
        erp.add_account(name, ROOT[kinds.get(a["code"], "X")], {"1100": "Receivable", "2100": "Payable"}.get(a["code"], ""))
        maps.append({"kind": "ACC", "code": a["code"], "ext": name})
    api.put("/finance/erpnext/maps", maps)
    for n in ("CUST-90001", "CUST-90002"):
        erp.docs["Customer"][n] = {"name": n, "customer_name": "Twin Motors"}
    api.post("/finance/erpnext/run")
    e = [x for x in api.get("/finance/erpnext")["errors"] if x["snum"] == inv["num"]]
    assert e and "link TWIN" in e[0]["erpe"]
    api.put("/finance/erpnext/parties/TWIN", {"erpc": "CUST-90002"})
    api.post("/finance/erpnext/run")
    je = erp.je_of(_sm_entry(api, inv["num"])[0]["num"])
    assert [a["party"] for a in je["accounts"] if a.get("party")] == ["CUST-90002"]
    assert len([c for c in erp.docs["Customer"].values() if c.get("customer_name") == "Twin Motors"]) == 2
