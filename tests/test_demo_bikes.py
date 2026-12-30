"""The bike demo: every picture is there, every part named by an option or a bill of materials exists."""
import demo_bikes as d


def test_specs_are_on_parts_that_exist():
    parts, names = {p[0] for p in d.PARTS}, {c for c, _n in d.SPEC_NAMES}
    assert set(d.SPECS) <= parts
    assert {x["spec"] for s in d.SPECS.values() for x in s} == names


def test_five_bikes_are_complete():
    parts, seen = {p[0] for p in d.PARTS}, set()

    def pic(name):
        assert (d.PICS / f"{name}.webp").exists(), name
        seen.add(name)
        return name
    assert [b[0] for b in d.BIKES] == ["R1", "G1", "T1", "M1", "C1"]
    for sku, _name, text, price, weeks, opts, bom in d.BIKES:
        assert text and price and weeks and {s for s, _q in bom} <= parts, sku
        assert (d.ROOT / "website" / "demo" / "bikes" / f"{sku}.webp").exists()
        options = opts(pic)
        codes = {o["code"]: {v["code"] for v in o["values"]} for o in options}
        for o in options:
            assert sum(bool(v.get("default")) for v in o["values"]) == (1 if o.get("required", True) else sum(bool(v.get("default")) for v in o["values"])), (sku, o["code"])
            for v in o["values"]:
                assert {ln["sku"] for ln in v["lines"]} <= parts, (sku, o["code"], v["code"])
                for w in [x["wth"] for x in v["lines"] + v["pictures"] if x.get("wth")] + v.get("not_with", []):
                    a, b = w.split("=")
                    assert b in codes[a], (sku, w)
