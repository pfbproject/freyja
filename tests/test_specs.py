"""1.1: part specs — what a part is, what it accepts, and the builds that are refused, greyed out or flagged."""
import json
import os
import shutil
import subprocess
from itertools import product

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
M = "SPBIKE"


def I(spec, val):
    return {"act": "IS", "spec": spec, "val": str(val)}


def L(act, spec, val):
    return {"act": act, "spec": spec, "val": str(val)}


OPTS = [
    {"code": "WHL", "name": "Wheels", "values": [
        {"code": "LOW", "name": "Low", "default": True},
        {"code": "DEEP", "name": "Deep carbon", "lines": [{"act": "R", "old": "SP-LOW", "sku": "SP-DEEP"}]},
        {"code": "NEW", "name": "New", "lines": [{"act": "R", "old": "SP-LOW", "sku": "SP-NEW"}]},
        {"code": "RIM", "name": "Rim brake", "lines": [{"act": "R", "old": "SP-LOW", "sku": "SP-RIM"}]}]},
    {"code": "TYR", "name": "Tyres", "values": [{"code": str(w), "name": f"{w} mm", "default": w == 35, "lines": [{"sku": f"SP-T{w}", "qty": 2}]} for w in (25, 35, 42)]},
    {"code": "MUD", "name": "Mudguards", "required": False, "values": [{"code": "YES", "name": "Full", "lines": [
        {"sku": "SP-GUARD", "wth": "KIND=STD"}, {"sku": "SP-GWIDE", "wth": "KIND=WIDE"}]}]},
    {"code": "KIND", "name": "Guard kind", "values": [{"code": "STD", "name": "Standard", "default": True}, {"code": "WIDE", "name": "Wide"}]},
]


@pytest.fixture(scope="module")
def bike(api):
    for c, n in (("RIMD", "Rim depth (mm)"), ("BRK", "Brake"), ("TYRW", "Tyre width (mm)")):
        api.post("/codes", {"dom": "par.spc", "code": c, "name": n})
    for s in ("SP-FRAME", "SP-LOW", "SP-DEEP", "SP-NEW", "SP-RIM", "SP-T25", "SP-T35", "SP-T42", "SP-GUARD", "SP-GWIDE"):
        api.post("/parts", {"sku": s, "name": s.title(), "uni": "u"})
        api.post(f"/parts/{s}/suppliers", {"supplier": "SUP", "price": 10, "cur": "EUR", "fdef": 1})
    for s, x in {"SP-FRAME": [L("IN", "BRK", "disc"), L("MAX", "TYRW", 42)], "SP-LOW": [I("RIMD", 25), I("BRK", "DISC"), L("MIN", "TYRW", 28)],
                 "SP-DEEP": [I("RIMD", 60), I("BRK", "disc; center lock")], "SP-NEW": [I("BRK", "DISC")], "SP-RIM": [I("RIMD", 25), I("BRK", "RIM")],
                 "SP-T25": [I("TYRW", 25)], "SP-T35": [I("TYRW", 35)], "SP-T42": [I("TYRW", 42)],
                 "SP-GUARD": [L("MAX", "RIMD", 40), L("MAX", "TYRW", 38)], "SP-GWIDE": [L("MAX", "RIMD", 40), L("MAX", "TYRW", 50)]}.items():
        api.put(f"/parts/{s}/specs", x)
    api.post("/parts", {"sku": M, "name": "Spec bike", "uni": "u", "ptyp": "M", "lprc": 1000})
    b = api.post("/boms", {"sku": M})
    api.put(f"/boms/{b['id']}/lines", [{"sku": "SP-FRAME", "qty": 1}, {"sku": "SP-LOW", "qty": 1}])
    api.post(f"/boms/{b['id']}/action", {"action": "release"})
    api.put(f"/parts/{M}/options", OPTS)
    yield api
    api.put(f"/parts/{M}/website", {"on": False})


def C(**kw):
    return {"WHL": "LOW", "TYR": "35", "KIND": "STD", **kw}


def _try(api, ch):
    d = api._do("POST", f"/parts/{M}/configure", {"choices": ch}, ok=False)
    return (True, d["gaps"]) if api.status == 200 else (False, d["detail"])


def test_typing(bike):
    put = lambda *x: bike.put("/parts/SP-NEW/specs", list(x))["specs"]
    assert put(I("RIMD", " 40,50 "))[0]["val"] == "40.5"                      # a decimal comma
    assert put(I("BRK", "disc;  center  lock, Disc"))[0]["val"] == "DISC; CENTER LOCK"
    bad = lambda *x: bike.fails("PUT", "/parts/SP-NEW/specs", list(x))
    assert "not in the list" in bad(I("NOPE", 1))
    assert "one number" in bad(L("MAX", "RIMD", "40 mm"))
    assert "twice" in bad(I("BRK", "DISC"), I("BRK", "RIM"))
    assert "type a value" in bad(I("BRK", " ; "))
    assert "more than" in bad(L("MIN", "RIMD", 50), L("MAX", "RIMD", 40))
    assert len(bike.get("/parts/SP-NEW/specs")["specs"]) == 1                 # what is refused changes nothing
    put(I("BRK", "DISC"))
    assert "part spec" in bike.fails("DELETE", "/codes/par.spc/RIMD")
    import core
    conn = core.get_conn()
    log = conn.execute("SELECT 1 FROM log WHERE tbl = 'psp' AND sku = 'SP-NEW'").fetchone()
    conn.close()
    assert log                                                                # in the part's History


def test_what_does_not_fit_is_refused(bike):
    assert _try(bike, C()) == (True, [])
    assert _try(bike, C(MUD="YES")) == (True, [])
    ok, why = _try(bike, C(WHL="DEEP", MUD="YES"))
    assert not ok and "rim depth (mm) is 60, 40 at most" in why and "SP-GUARD" in why and "SP-DEEP" in why
    assert _try(bike, C(WHL="DEEP"))[0]                                       # fine without mudguards
    assert "brake is RIM, needs DISC" in _try(bike, C(WHL="RIM"))[1]          # against a part of the bill of materials
    assert "28 at least" in _try(bike, C(TYR="25"))[1]                        # the wheel that is always there
    assert _try(bike, C(WHL="DEEP", TYR="25"))[0]                             # … until another one replaces it
    assert not _try(bike, C(TYR="42", MUD="YES"))[0] and _try(bike, C(TYR="42", MUD="YES", KIND="WIDE"))[0]


def test_a_missing_spec_is_allowed_and_said(bike):
    ok, gaps = _try(bike, C(WHL="NEW", MUD="YES"))
    assert ok and len(gaps) == 1 and "rim depth" in gaps[0] and "SP-NEW" in gaps[0]
    assert _try(bike, C(WHL="NEW")) == (True, [])                             # nothing limits it without mudguards
    q = bike.post("/sales", {"type": "QO", "customer": "CUS", "loc_id": bike.W1})
    d = bike.post(f"/sales/{q['id']}/lines", {"sku": M, "qty": 1, "options": C(WHL="NEW", MUD="YES")})
    assert d["lines"][0]["fit"]["bad"] is None and "SP-NEW" in d["lines"][0]["fit"]["gaps"][0]
    bike.put("/parts/SP-NEW/specs", [I("BRK", "DISC"), I("RIMD", "deep")])    # a word cannot be compared with 40
    assert "SP-NEW" in _try(bike, C(WHL="NEW", MUD="YES"))[1][0]
    bike.put("/parts/SP-NEW/specs", [I("BRK", "DISC")])


def test_checked_again_when_accepted(bike):
    """Specs filled in after the quotation: no part number and no bill of materials for a bike nobody can build."""
    q = bike.post("/sales", {"type": "QO", "customer": "CUS", "loc_id": bike.W1})
    bike.post(f"/sales/{q['id']}/lines", {"sku": M, "qty": 1, "options": C(WHL="NEW", MUD="YES")})
    bike.put("/parts/SP-NEW/specs", [I("BRK", "DISC"), I("RIMD", 55)])
    before = len(bike.get(f"/parts/{M}/options")["builds"])
    assert "rim depth" in bike.get(f"/sales/{q['id']}")["lines"][0]["fit"]["bad"]
    assert "rim depth" in bike.fails("POST", f"/sales/{q['id']}/action", {"action": "accept"})
    assert len(bike.get(f"/parts/{M}/options")["builds"]) == before
    so = bike.post("/sales", {"type": "SO", "customer": "CUS", "loc_id": bike.W1})
    assert "rim depth" in bike.fails("POST", f"/sales/{so['id']}/lines", {"sku": M, "qty": 1, "options": C(WHL="NEW", MUD="YES")})
    bike.put("/parts/SP-NEW/specs", [I("BRK", "DISC")])


def _cat(warn=False):
    import core
    import website
    conn = core.get_conn()
    try:
        cat, _p, w = website.catalogue(conn)
    finally:
        conn.close()
    m = next(x for x in cat["models"] if x["code"] == M)
    return (m, w) if warn else m


def test_the_website_gets_no_part_number(bike):
    bike.put(f"/parts/{M}/website", {"on": True, "weeks": 6})
    m, warn = _cat(True)
    assert "SP-" not in json.dumps(m) and m["fit"]["names"]["RIMD"] == "Rim depth (mm)"
    assert any("rim depth" in w and "SP-NEW" in w for w in warn)
    bike.patch("/codes/par.spc/RIMD", {"fact": 0})                           # a retired spec is no longer compared
    assert _try(bike, C(WHL="DEEP", MUD="YES"))[0] and "RIMD" not in _cat()["fit"]["names"]
    bike.patch("/codes/par.spc/RIMD", {"fact": 1})


@pytest.mark.skipif(not shutil.which("node"), reason="no node on this computer")
@pytest.mark.parametrize("page", ["freyja-block.html", "demo/index.html"])
def test_page_and_freyja_agree(bike, page):
    """The same question to both: every combination, clashes() of the page against Freyja's own answer."""
    bike.put(f"/parts/{M}/website", {"on": True, "weeks": 6})
    src = open(os.path.join(ROOT, "website", page), encoding="utf-8").read()
    fn = src[src.index("  function clashes("):src.index("  function misfit(")]
    combos = [{k: v for k, v in zip(("WHL", "TYR", "MUD", "KIND"), c) if v}
              for c in product(("LOW", "DEEP", "NEW", "RIM"), ("25", "35", "42"), ("", "YES"), ("STD", "WIDE"))]
    js = f"const M = {json.dumps(_cat())};\n{fn}\nconsole.log(JSON.stringify({json.dumps(combos)}.map(c => clashes(c).length === 0)));"
    out = json.loads(subprocess.run(["node", "-e", js], capture_output=True, text=True, encoding="utf-8", check=True).stdout)
    assert out == [_try(bike, c)[0] for c in combos] and 5 < sum(out) < len(out)


def test_a_quotation_line_can_be_edited(bike):
    q = bike.post("/sales", {"type": "QO", "customer": "CUS", "loc_id": bike.W1})
    u = f"/sales/{q['id']}/lines"
    a = bike.post(u, {"sku": M, "qty": 1, "options": C()})["lines"][0]
    bike.post(u, {"ltyp": "D", "dpct": 10}); bike.post(u, {"ltyp": "T", "txt": "Hello"}); bike.post(u, {"ltyp": "D", "price": 50, "txt": "Code EXTRA50"})
    n = len(bike.get(f"/parts/{M}/options")["builds"])
    line = lambda i: bike.get(f"/sales/{q['id']}")["lines"][i]
    bike.patch(f"{u}/1", {"options": C(MUD="YES", TYR="35"), "qty": 2, "dneed": "2027-05-01"})
    b = line(0)
    assert json.loads(b["opts"])["MUD"] == "YES" and "Full" in b["conf"] and b["conf"] != a["conf"]
    assert b["qty"] == 2 and b["dneed"] == "2027-05-01" and b["sku"] == M and b["price"] is not None
    bike.patch(f"{u}/1", {"options": C(), "price": 777})                     # the price agreed wins
    assert line(0)["price"] == 777 and "MUD" not in {k for k, v in json.loads(line(0)["opts"]).items() if v}
    assert "rim depth" in bike.fails("PATCH", f"{u}/1", {"options": C(WHL="DEEP", MUD="YES")}) and line(0)["price"] == 777
    assert len(bike.get(f"/parts/{M}/options")["builds"]) == n               # editing a quotation makes no part
    bike.patch(f"{u}/2", {"dpct": 5}); assert line(1)["dpct"] == 5 and line(1)["txt"] == "Discount 5%"
    bike.patch(f"{u}/2", {"price": 30}); assert not line(1)["dpct"] and line(1)["price"] == -30 and line(1)["txt"] in ("Discount", "Discount 5%")
    bike.patch(f"{u}/4", {"dpct": 3}); assert line(3)["dpct"] == 3 and line(3)["txt"] == "Code EXTRA50"
    bike.patch(f"{u}/3", {"txt": "Bye"}); assert line(2)["txt"] == "Bye"
    assert "text" in bike.fails("PATCH", f"{u}/3", {"txt": " "}).lower()
    assert "no options" in bike.fails("PATCH", f"{u}/3", {"options": {}})
    bike.post(f"/sales/{q['id']}/action", {"action": "send"})
    import core
    conn = core.get_conn(); conn.execute("UPDATE orl SET pic = '[\"old\"]' WHERE orh = ? AND line = 1", (q["id"],)); conn.commit(); conn.close()
    bike.patch(f"{u}/1", {"options": C(MUD="YES")})
    assert line(0)["pic"] != ["old"]                                         # already sent: the new bike is drawn


def test_models_are_the_parts_with_options(bike):
    got = {m["sku"] for m in bike.get("/models")}
    assert M in got and "SP-DEEP" not in got and "SP-FRAME" not in got       # specs do not make a model, options do
    so = bike.post("/sales", {"type": "SO", "customer": "CUS", "loc_id": bike.W1})
    made = bike.post(f"/sales/{so['id']}/lines", {"sku": M, "qty": 1, "options": C()})["lines"][0]["sku"]
    assert made != M and made not in {m["sku"] for m in bike.get("/models")}  # a build is sold like any part
    assert "30 characters" in bike.fails("PUT", "/settings", {"opt_name": "x" * 31})
    assert bike.put("/settings", {"opt_name": " Bike "})["opt.name"] == "Bike"
    bike.put("/settings", {"opt_name": ""})


def test_specs_from_excel(bike):
    from test_flows import _xl
    api = bike
    h = ["Part number", "Kind", "Spec", "Value"]
    send = lambda step, rows: api.post(f"/import/SPC/{step}", {"filename": "t.xlsx", "content": _xl(h, rows)})
    r = send("check", [["SP-T25", "is", "Tyre width (mm)", 25], ["SP-BOX9", "is", "RIMD", 1], ["SP-GUARD", "at most", "RIMD", "deep"], ["SP-GWIDE", "is", "BRK", "disc; rim"]])
    assert [x["action"] for x in r["lines"]] == ["same", "new"] and len(r["errors"]) == 2, r
    send("run", [["SP-GWIDE", "is", "BRK", "disc; rim"], ["SP-GWIDE", "at most", "rimd", 45]])
    got = {(s["act"], s["spec"]): s["val"] for s in api.get("/parts/SP-GWIDE/specs")["specs"]}
    assert got[("IS", "BRK")] == "DISC; RIM" and got[("MAX", "RIMD")] == "45" and ("MAX", "TYRW") in got
    api.put("/parts/SP-GWIDE/specs", [L("MAX", "RIMD", 40), L("MAX", "TYRW", 50)])
