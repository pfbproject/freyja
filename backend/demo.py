"""Freyja — a demo database to try everything.

Builds a small fictional company, Rossaveel Marine Parts, with real data put in
THROUGH the software's own API — so every stock figure, cost and invoice is one
the program worked out itself, exactly as a user would get. Use it to click
around, show the ERP, or test, without touching your real data.

    cd backend
    py demo.py                      # writes data/demo.db (refuses to overwrite)
    py demo.py --force              # rebuild it from scratch
    SM_DB=data/demo.db py -m uvicorn main:app --reload   # then open it

Sign in: user DEMO, password demo1234 (change it when asked). Everything it
does is in the change log, so you can see how each document was built.

It exercises: third parties with roles and addresses, parts (bought, made, a
kit, lot- and serial-tracked), supplier packs, opening stock, pricing rules and
customer quantity breaks, purchase orders, receipts, supplier and cost invoices
(three-way match and landed cost), sales orders, deliveries and customer
invoices, a manufacturing order with a subcontracted operation (components sent
out and an invoice price difference), reorder rules and a DDMRP buffer, and the
finance posting.
"""
import os
import sys
from datetime import date, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def today(offset=0):
    return (date.today() + timedelta(days=offset)).isoformat()


class Api:
    """The same thin client the tests use: api.post('/sales', {...}) -> json."""

    def __init__(self, client, token):
        self.c, self.h = client, {"x-token": token}

    def _do(self, method, url, body=None):
        r = self.c.request(method, "/api" + url, json=body, headers=self.h)
        if r.status_code >= 300:
            raise SystemExit(f"\n  {method} {url} -> {r.status_code}: {r.text}\n")
        return r.json() if r.headers.get("content-type", "").startswith("application/json") else r.text

    def get(self, u): return self._do("GET", u)
    def post(self, u, b=None): return self._do("POST", u, b)
    def put(self, u, b=None): return self._do("PUT", u, b)
    def patch(self, u, b=None): return self._do("PATCH", u, b)


def inv_post(api, body):
    """A supplier document carries the VAT printed on it — use what the software calculates."""
    c = api.post("/invoices/vat-calc", {"type": body["type"], "trd": body["trd"], "lines": body.get("lines", [])})
    return api.post("/invoices", {**body, "vat": c["charged"]})


def build(api):
    W = {}
    # ───────── company, warehouses, partners ─────────
    api.put("/currencies", [{"code": "EUR", "name": "Euro", "sym": "€", "rate": 1, "fbase": 1},
                            {"code": "GBP", "name": "Pound sterling", "sym": "£", "rate": 1.17, "fbase": 0}])
    api.post("/third-parties", {"code": "RMP", "name": "Rossaveel Marine Parts", "role": "O", "locations": [
        {"code": "GAL", "name": "Galway store", "type": "WH", "cur": "EUR"},
        {"code": "BEL", "name": "Belfast store", "type": "WH", "cur": "GBP"},
        {"code": "WRK", "name": "Workshop", "type": "PL", "cur": "EUR"}]})
    api.patch("/third-parties/RMP/locations/GAL", {"adr1": "Harbour Road", "city": "Rossaveel, Co. Galway",
                                                   "ctry": "IE", "dins": "Deliveries 8:00-16:00, ask for the store"})
    api.patch("/third-parties/RMP/locations/BEL", {"adr1": "12 Dock Street", "city": "Belfast", "ctry": "GB"})
    locs = {l["full"]: l["id"] for l in api.get("/locations")}
    W["GAL"], W["BEL"], W["WRK"] = locs["RMPGAL"], locs["RMPBEL"], locs["RMPWRK"]

    api.post("/third-parties", {"code": "VOLVO", "name": "Volvo Penta Distribution", "role": "S", "lead": 7,
                                "coef": 1.15, "pter": "N30", "pmet": "TR", "inco": "DAP", "incp": "Galway"})
    api.post("/third-parties", {"code": "SEAL", "name": "SealPro Hydraulics", "role": "S", "lead": 4, "coef": 1.1})
    api.post("/third-parties", {"code": "FASTN", "name": "FastenAll Ireland", "role": "S", "lead": 3, "coef": 1.05})
    api.post("/third-parties", {"code": "GALV", "name": "West Coast Galvanising", "role": "M", "lead": 3})   # subcontractor
    api.post("/third-parties", {"code": "DPD", "name": "DPD Ireland", "role": "T"})
    api.patch("/third-parties/VOLVO", {"pcar": "DPD"})
    api.post("/third-parties", {"code": "ATLANTIC", "name": "Atlantic Charters Ltd", "role": "C", "pday": 30,
                                "disc": 5})
    api.post("/third-parties", {"code": "KILLARY", "name": "Killary Boat Hire", "role": "C", "pday": 30})
    api.post("/third-parties", {"code": "MACDUFF", "name": "MacDuff Trawlers (UK)", "role": "C", "vreg": "EU"})
    # a contact who receives the POs (for the printed order's "Attn.")
    api.post("/third-parties/VOLVO/contacts", {"name": "Erik Lund", "job": "Sales", "mail": "orders@volvopd.example",
                                               "docs": "PO"})

    # ───────── parts ─────────
    bought = [("IMP-500", "Impeller 500", "VOLVO", 24.0, "u", None, None),
              ("OIL-15W40", "Marine oil 15W-40 (209 L)", "VOLVO", 410.0, "u", None, None),
              ("FILT-OIL", "Oil filter", "VOLVO", 9.5, "u", None, None),
              ("HOSE-38", "Hydraulic hose 38mm", "SEAL", 6.2, "m", None, None),
              ("SEAL-KIT", "Seal kit", "SEAL", 18.0, "u", None, None),
              ("BOLT-M10", "Bolt M10 (box of 100)", "FASTN", 12.0, "u", "BOX", 100),
              ("ANODE-Z", "Zinc anode", "FASTN", 7.0, "u", None, None),
              ("STEEL-BAR", "Steel bar 2m", "FASTN", 15.0, "u", None, None)]
    for sku, name, sup, price, uni, puni, pfac in bought:
        api.post("/parts", {"sku": sku, "name": name, "uni": uni})
        body = {"supplier": sup, "price": price, "cur": "EUR", "fdef": 1}
        if puni:
            body.update({"puni": puni, "pfac": pfac})
        api.post(f"/parts/{sku}/suppliers", body)
    # a second supplier for a part (shows the "cheaper" flag and choice)
    api.post("/parts/FILT-OIL/suppliers", {"supplier": "FASTN", "price": 8.9, "cur": "EUR"})

    # lot- and serial-tracked parts
    api.post("/parts", {"sku": "BATT-110", "name": "Marine battery 110Ah", "uni": "u"})
    api.post("/parts/BATT-110/suppliers", {"supplier": "VOLVO", "price": 95.0, "cur": "EUR", "fdef": 1})
    api.patch("/parts/BATT-110", {"trk": "S"})                                  # serial
    api.post("/parts", {"sku": "GREASE", "name": "Waterproof grease (tub)", "uni": "u"})
    api.post("/parts/GREASE/suppliers", {"supplier": "SEAL", "price": 4.5, "cur": "EUR", "fdef": 1})
    api.patch("/parts/GREASE", {"trk": "L"})                                    # lot

    # a made part (galvanised bracket) and a kit (service pack)
    api.post("/parts", {"sku": "BRKT-GAL", "name": "Galvanised engine bracket", "uni": "u", "ptyp": "M"})
    api.post("/parts", {"sku": "SVC-250", "name": "250 h service kit", "uni": "u", "ptyp": "K", "lprc": 180})

    # ───────── opening stock (posted as adjustments, with the tracked numbers) ─────────
    api.post("/movements", {"type": "AI", "loc_id": W["GAL"], "note": "Opening stock", "lines": [
        {"sku": "IMP-500", "qty": 40, "val": 26}, {"sku": "OIL-15W40", "qty": 12, "val": 430},
        {"sku": "FILT-OIL", "qty": 120, "val": 9}, {"sku": "HOSE-38", "qty": 200, "val": 6.5},
        {"sku": "SEAL-KIT", "qty": 30, "val": 19}, {"sku": "BOLT-M10", "qty": 500, "val": 0.13},
        {"sku": "ANODE-Z", "qty": 80, "val": 7.2}, {"sku": "STEEL-BAR", "qty": 60, "val": 15.5},
        {"sku": "GREASE", "qty": 100, "val": 4.6, "nums": "L2601:100", "dexp": today(400)}]})
    api.post("/movements", {"type": "AI", "loc_id": W["GAL"], "note": "Opening stock — batteries", "lines": [
        {"sku": "BATT-110", "qty": 6, "val": 98, "nums": "BAT-0001, BAT-0002, BAT-0003, BAT-0004, BAT-0005, BAT-0006"}]})
    api.post("/movements", {"type": "AI", "loc_id": W["BEL"], "note": "Opening stock Belfast", "lines": [
        {"sku": "IMP-500", "qty": 10, "val": 24}, {"sku": "FILT-OIL", "qty": 40, "val": 9}]})
    api.post("/movements", {"type": "AI", "loc_id": W["WRK"], "note": "Workshop raw material", "lines": [
        {"sku": "STEEL-BAR", "qty": 20, "val": 15.5}, {"sku": "BOLT-M10", "qty": 200, "val": 0.13}]})

    # ───────── pricing: a default rule, and customer quantity breaks ─────────
    api.put("/pricing/rules", [{"base": "LC", "coef": 1.6},                      # landed cost x 1.6 by default
                               {"base": "LC", "coef": 1.45, "qmin": 10},          # from 10: a better margin
                               {"base": "LC", "coef": 1.4, "ptyp": "M"}])         # made parts
    # list price with breaks on the impeller, and Atlantic's own prices
    api.post("/parts/IMP-500/sales-prices", {"price": 48})
    api.post("/parts/IMP-500/sales-prices", {"price": 44, "qmin": 10})
    api.post("/parts/IMP-500/sales-prices", {"price": 39, "qmin": 50})
    api.post("/parts/IMP-500/sales-prices", {"customer": "ATLANTIC", "price": 42})
    api.post("/parts/IMP-500/sales-prices", {"customer": "ATLANTIC", "price": 36, "qmin": 50})
    api.post("/parts/FILT-OIL/sales-prices", {"price": 17})
    api.post("/parts/FILT-OIL/sales-prices", {"price": 14, "qmin": 24})

    # ───────── purchasing: reorder -> PO -> receipt -> invoices ─────────
    api.put(f"/parts/IMP-500/rules/{W['GAL']}", {"res": 31, "par1": 20, "par2": 60})   # MIN/MAX
    api.put(f"/parts/FILT-OIL/rules/{W['GAL']}", {"res": 31, "par1": 50, "par2": 150})
    po = api.post("/purchase-orders/from-reorder", {"lines": [
        {"sku": "IMP-500", "loc_id": W["GAL"], "qty": 30, "supplier": "VOLVO"},
        {"sku": "FILT-OIL", "loc_id": W["GAL"], "qty": 60, "supplier": "VOLVO"}]})
    pid = po["created"][0]
    api.post(f"/purchase-orders/{pid}/action", {"action": "send"})
    rc = api.post("/receipts", {"supplier": "VOLVO", "loc_id": W["GAL"],
                                "lines": [{"orl": l["id"], "qty": l["qty"]} for l in api.get(f"/purchase-orders/{pid}")["lines"]
                                          if l["ltyp"] == "P"]})
    mvls = {r["sku"]: r["mvl"] for r in rc["lines"]}
    inv_post(api, {"type": "SI", "trd": "VOLVO", "ref": "VP-88031", "cur": "EUR",
                   "lines": [{"mvl": mvls["IMP-500"], "qty": 30, "price": 24.4},
                             {"mvl": mvls["FILT-OIL"], "qty": 60, "price": 9.5}]})
    inv_post(api, {"type": "CI", "trd": "DPD", "ref": "DPD-5521", "cur": "EUR",
                   "lines": [{"amt": 45, "ctype": "FR"}],
                   "alloc": [{"mvl": mvls["IMP-500"], "amt": 30}, {"mvl": mvls["FILT-OIL"], "amt": 15}]})

    # a battery PO so there are serials coming through purchasing too
    pb = api.post("/purchase-orders", {"supplier": "VOLVO", "own": "RMP"})
    api.post(f"/purchase-orders/{pb['id']}/lines", {"sku": "BATT-110", "loc_id": W["GAL"], "qty": 4})
    api.post(f"/purchase-orders/{pb['id']}/action", {"action": "send"})
    api.post("/receipts", {"supplier": "VOLVO", "loc_id": W["GAL"], "lines": [
        {"orl": api.get(f"/purchase-orders/{pb['id']}")["lines"][0]["id"], "qty": 4,
         "nums": "BAT-1001, BAT-1002, BAT-1003, BAT-1004"}]})

    # ───────── sales: quotation and orders, deliveries, invoices ─────────
    q = api.post("/sales", {"type": "QO", "customer": "ATLANTIC", "loc_id": W["GAL"]})
    api.post(f"/sales/{q['id']}/lines", {"ltyp": "P", "sku": "IMP-500", "qty": 50})   # hits their 50+ price
    api.post(f"/sales/{q['id']}/lines", {"ltyp": "P", "sku": "FILT-OIL", "qty": 24})

    so = api.post("/sales", {"type": "SO", "customer": "ATLANTIC", "loc_id": W["GAL"]})
    for ln in ({"ltyp": "P", "sku": "IMP-500", "qty": 12}, {"ltyp": "P", "sku": "FILT-OIL", "qty": 24},
               {"ltyp": "P", "sku": "GREASE", "qty": 10}, {"ltyp": "P", "sku": "BATT-110", "qty": 2}):
        api.post(f"/sales/{so['id']}/lines", ln)
    api.post(f"/sales/{so['id']}/action", {"action": "confirm"})
    lines = {l.get("sku"): l["id"] for l in api.get(f"/sales/{so['id']}")["lines"]}
    api.post("/deliveries", {"customer": "ATLANTIC", "loc_id": W["GAL"], "lines": [
        {"orl": lines["IMP-500"], "qty": 12}, {"orl": lines["FILT-OIL"], "qty": 24},
        {"orl": lines["GREASE"], "qty": 10},
        {"orl": lines["BATT-110"], "qty": 2, "nums": "BAT-0001, BAT-0002"}]})
    api.post(f"/sales/{so['id']}/invoice")

    so2 = api.post("/sales", {"type": "SO", "customer": "KILLARY", "loc_id": W["GAL"]})
    api.post(f"/sales/{so2['id']}/lines", {"ltyp": "P", "sku": "SEAL-KIT", "qty": 4})
    api.post(f"/sales/{so2['id']}/lines", {"ltyp": "P", "sku": "HOSE-38", "qty": 20})
    api.post(f"/sales/{so2['id']}/action", {"action": "confirm"})

    # ───────── manufacturing: a bracket, galvanised outside (subcontracting) ─────────
    res = api.get("/mfg/resources")
    api.put("/mfg/cost-centres", [{k: c[k] for k in ("id", "code", "name", "nmach", "hshift", "nshift", "eff", "rate")}
                                  for c in res["ccn"]] +
            [{"code": "CUT", "name": "Cutting & drilling", "rate": 55, "loc": None},
             {"code": "GALV-FU", "name": "Galvanising follow-up", "rate": 0}])
    api.put("/mfg/labour", [{k: c[k] for k in ("id", "code", "name", "rate", "srate", "npeop", "hday")} for c in res["lab"]] +
            [{"code": "FITTER", "name": "Fitter", "rate": 38, "srate": 65}])
    b = api.post("/boms", {"sku": "BRKT-GAL"})
    api.put(f"/boms/{b['id']}/lines", [{"sku": "STEEL-BAR", "qty": 1, "opr": 10}, {"sku": "BOLT-M10", "qty": 4, "opr": 20}])
    api.post(f"/boms/{b['id']}/action", {"action": "release"})
    r = api.post("/routings", {"sku": "BRKT-GAL"})
    api.put(f"/routings/{r['id']}/ops", [
        {"name": "Cut & drill", "ccn": "CUT", "setup": 0.5, "run": 0.2, "labour": [{"lab": "FITTER", "run": 0.2}]},
        {"name": "Galvanise", "ccn": "GALV-FU", "sub": "GALV", "sprice": 6, "slead": 3}])
    api.post(f"/routings/{r['id']}/action", {"action": "release"})
    mo = api.post("/mo", {"sku": "BRKT-GAL", "qty": 10, "loc_id": W["WRK"], "due": today(10)})
    mid = mo["id"]
    api.post(f"/mo/{mid}/action", {"action": "release"})
    comps = {c["sku"]: c["id"] for c in api.get(f"/mo/{mid}")["components"]}
    api.post(f"/mo/{mid}/issue", {"lines": [{"orl": comps["STEEL-BAR"], "qty": 10}]})   # issue the steel for cutting
    api.post(f"/mo/{mid}/report", {"opr": 10, "qgood": 10})        # cutting done
    api.post(f"/mo/{mid}/subcontract/send", {"opr": 20})          # the bolts go to the galvaniser with the brackets
    sub = api.post(f"/mo/{mid}/subcontract", {"opr": 20})          # the subcontract PO
    api.post(f"/purchase-orders/{sub['po']['id']}/action", {"action": "send"})
    api.post(f"/mo/{mid}/report", {"opr": 20, "qgood": 10})        # back from galvanising, received into stock
    # their invoice came in a little dearer than the PO -> the difference lands on the MO
    subl = [x for x in api.get("/invoices/subcontract-lines?supplier=GALV") if x["po"] == sub["po"]["id"]][0]
    inv_post(api, {"type": "SI", "trd": "GALV", "ref": "WCG-311", "cur": "EUR",
                   "lines": [{"orl": subl["orl"], "qty": 10, "price": 6.5}]})

    # ───────── a DDMRP buffer, to show the reordering traffic light ─────────
    api.put(f"/parts/HOSE-38/rules/{W['GAL']}", {"res": 60, "par1": 1})

    # ───────── post everything to the finance ledger ─────────
    posted = api.post("/finance/post")
    return {"posted": posted.get("posted"), "problems": posted.get("problems", [])}


def main():
    force = "--force" in sys.argv
    db = os.environ.get("SM_DB") or os.path.join(ROOT, "data", "demo.db")
    os.environ["SM_DB"] = db
    os.environ.setdefault("SM_NO_AUTO_PDF", "1")
    os.environ["SM_FIRST_PASSWORD"] = "demo-first-1"           # builder only; DEMO is the login to use
    fresh = not os.path.exists(db) or os.path.getsize(db) == 0
    if not fresh and not force:
        sys.exit(f"\n  {db} already exists. Use --force to rebuild it, or point SM_DB at a new file.\n")
    if not fresh and force:
        os.remove(db)
    if os.path.basename(db) == "stock.db":
        sys.exit("\n  Refusing to build the demo over stock.db — use data/demo.db.\n")

    import main as app_main                                        # creates and upgrades the empty DB
    from fastapi.testclient import TestClient
    import auth
    c = TestClient(app_main.app)
    tok = c.post("/api/auth/login", json={"code": "ADMIN", "password": "demo-first-1"}).json()["token"]
    c.post("/api/auth/password", json={"old": "demo-first-1", "new": "demo-build-1"}, headers={"x-token": tok})
    tok = c.post("/api/auth/login", json={"code": "ADMIN", "password": "demo-build-1"}).json()["token"]
    api = Api(c, tok)
    print("  Building Rossaveel Marine Parts ...")
    out = build(api)
    # a friendly DEMO admin to sign in with (must change the password at first sign-in)
    conn = app_main.get_conn()
    try:
        uid = conn.execute("INSERT INTO usr (code, name, fprf, pwd, fact, fchg) VALUES ('DEMO', 'Demo admin', 0, ?, 1, 1)",
                           (auth.hash_password("demo1234"),)).lastrowid
        for dom in ("PAR", "PSU", "RES", "REO", "PO", "RCV", "MOV", "INV", "TRD", "SAL",
                    "DEL", "USR", "SET", "CNT", "LOG", "RPT", "MFG", "SOP", "FIN"):
            if conn.execute("SELECT 1 FROM cod WHERE dom = 'prm.dom' AND code = ?", (dom,)).fetchone():
                conn.execute("INSERT INTO prm (usr, dom, lvl) VALUES (?, ?, 9)", (uid, dom))
        conn.commit()
    finally:
        conn.close()
    print(f"\n  Demo database ready: {db}")
    print(f"  Finance: {out['posted']} journal entries posted" +
          (f", problems: {out['problems']}" if out["problems"] else ", all balanced."))
    print("\n  Run it:   SM_DB=\"" + db + "\" py -m uvicorn main:app --reload")
    print("  Sign in:  user DEMO, password demo1234 (you will set a new one).\n")


if __name__ == "__main__":
    main()
