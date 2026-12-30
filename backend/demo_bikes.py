"""Freyja — the bike demo: Hollin, a fictional bike maker, with five bikes, their options and their website.

    py demo_bikes.py              # writes data/bikes.db (refuses to overwrite)
    py demo_bikes.py --force      # rebuild it from scratch
    py demo_bikes.py --refresh    # newer options and pictures only: quotes, orders and sign-in stay

or double-click start-bike-demo.bat, which also starts Freyja and the website.
Sign in: user DEMO, password demo1234 (change it when asked). Your own data is not touched."""
import base64
import hashlib
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PICS = ROOT / "website" / "demo-pictures"
SITE = Path(os.environ.get("FREYJA_SITE_DATA") or ROOT / "data" / "website-demo")
VAT = 1.23

# part, name, supplier, cost
PARTS = [
    ("FRAME-S", "Steel frame and fork, raw, S", "TUBE", 690), ("FRAME-M", "Steel frame and fork, raw, M", "TUBE", 700),
    ("FRAME-L", "Steel frame and fork, raw, L", "TUBE", 715),
    ("PAINT-RED", "Painting, signal red", "PAINTER", 95), ("PAINT-BLU", "Painting, harbour blue", "PAINTER", 95),
    ("PAINT-WHT", "Painting, chalk white", "PAINTER", 95), ("PAINT-BLK", "Painting, workshop black", "PAINTER", 60),
    ("WHEEL-STD", "Wheelset, alloy, hand built", "PARTS", 260), ("WHEEL-DT", "Wheelset, DT Swiss", "PARTS", 640),
    ("WHEEL-ZIPP", "Wheelset, Zipp carbon", "PARTS", 1290),
    ("TYRE-BLK", "Tyre 700 x 45, black", "PARTS", 28), ("TYRE-TAN", "Tyre 700 x 45, tan", "PARTS", 33),
    *[(f"STEM-{c}-{n}", f"Stem, {t}, {n} mm", "PARTS", p) for c, t, p in (("BLK", "black alloy", 24), ("SIL", "polished silver", 41)) for n in (80, 100, 120)],
    ("BAR-DROP", "Handlebar, drop", "PARTS", 32), ("BAR-FLARE", "Handlebar, flared", "PARTS", 58), ("BAR-FLAT", "Handlebar, flat", "PARTS", 22),
    *[(f"{k}-{c}", f"{n}, {t}", "PARTS", p) for k, n, p in (("TAPE", "Bar tape", 11), ("GRIP", "Grips", 9)) for c, t in (("BLK", "black"), ("TAN", "tan"), ("RED", "red"))],
    ("SADDLE-BLK", "Saddle, black", "PARTS", 35), ("SADDLE-LTH", "Saddle, brown leather", "PARTS", 82),
    ("POST-ALU", "Seatpost, black alloy", "PARTS", 22), ("POST-SIL", "Seatpost, polished silver", "PARTS", 38),
    ("GEAR-12", "Groupset 1 x 12", "PARTS", 430), ("GEAR-24", "Groupset 2 x 12", "PARTS", 560), ("GEAR-ELE", "Groupset, electronic", "PARTS", 910),
    ("CRANK-BLK", "Crankset, black", "PARTS", 95), ("CRANK-SIL", "Crankset, silver", "PARTS", 110),
    ("PEDAL-FLT", "Flat pedals, pair", "PARTS", 21), ("GUARD-SET", "Mudguards, set", "PARTS", 44), ("RACK-STEEL", "Rear rack, steel", "PARTS", 58),
    ("BOTTLE-SET", "Bottle and cage", "PARTS", 9), ("BOX-SMALL", "Headset, bolts and cables", "PARTS", 46),
    # in every bike, whatever the choices
    ("BB-SET", "Bottom bracket", "PARTS", 24), ("CHAIN-12", "Chain, 12 speed", "PARTS", 29), ("CHAIN-CITY", "Chain, hub gear", "PARTS", 12),
    ("BRAKE-ROAD", "Disc brakes, road, set", "PARTS", 145), ("BRAKE-GRAV", "Disc brakes, gravel, set", "PARTS", 120),
    ("BRAKE-MTB", "Hydraulic brakes, four piston, set", "PARTS", 170), ("BRAKE-CITY", "Roller brakes, set", "PARTS", 62),
    ("TUBE-28", "Inner tube 700 x 28", "PARTS", 5), ("TUBE-45", "Inner tube 700 x 45", "PARTS", 6), ("SEALANT", "Tubeless sealant, 125 ml", "PARTS", 7),
    ("BELL", "Brass bell", "PARTS", 9), ("STAND", "Kickstand", "PARTS", 14),
    # the four other bikes
    *[(f"FRAME-{m}-{z}", f"{n}, raw, {z}", "TUBE", p + d) for m, n, p in (("R1", "Road frame and fork", 840), ("T1", "Touring frame and fork", 720), ("M1", "MTB frame", 690), ("C1", "City frame and fork", 460))
      for z, d in (("S", 0), ("M", 10), ("L", 25))],
    *[(f"PAINT-{c}", f"Painting, {n}", "PAINTER", 95) for c, n in (("YEL", "sun yellow"), ("GRN", "forest green"), ("SND", "sand"), ("ORG", "clay orange"), ("PUR", "purple"), ("MNT", "mint"), ("CRM", "cream"))],
    ("WHEEL-R-ALY", "Road wheelset, alloy", "PARTS", 290), ("WHEEL-R-CRB", "Road wheelset, carbon 40 mm", "PARTS", 980), ("WHEEL-R-DSC", "Road wheelset, rear disc", "PARTS", 1640),
    ("WHEEL-M-ALY", "MTB wheelset, alloy", "PARTS", 340), ("WHEEL-M-CRB", "MTB wheelset, carbon", "PARTS", 1050),
    ("TYRE-R-BLK", "Tyre 700 x 28, black", "PARTS", 34), ("TYRE-R-TAN", "Tyre 700 x 28, tan", "PARTS", 38),
    ("TYRE-M-BLK", "Tyre 29 x 2.4, black", "PARTS", 42), ("TYRE-M-TAN", "Tyre 29 x 2.4, tan", "PARTS", 46), ("TYRE-CRM", "Tyre 700 x 45, cream", "PARTS", 31),
    *[(f"STEM-R-{n}", f"Stem, road, {n} mm", "PARTS", 38) for n in (90, 110, 130)], ("STEM-MTB", "Stem, MTB, 45 mm", "PARTS", 36), ("STEM-CITY", "Stem, high, polished", "PARTS", 28),
    ("BAR-RISER", "Handlebar, riser", "PARTS", 39), ("BAR-SWEPT", "Handlebar, swept back", "PARTS", 34), ("GRIP-ORG", "Grips, orange", "PARTS", 9), ("GRIP-BRN", "Grips, brown leather", "PARTS", 19), ("GRIP-CRM", "Grips, cream", "PARTS", 11),
    ("FORK-120", "Suspension fork, 120 mm", "PARTS", 420), ("FORK-140", "Suspension fork, 140 mm, gold", "PARTS", 690), ("POST-DRP", "Dropper post, 150 mm", "PARTS", 165),
    ("GEAR-R24", "Groupset road 2 x 12", "PARTS", 620), ("GEAR-C5", "Hub gear, 5 speed", "PARTS", 145), ("GEAR-C8", "Hub gear, 8 speed", "PARTS", 260),
    ("CASE-BLK", "Crankset with chain case, black", "PARTS", 72), ("CASE-CRM", "Crankset with chain case, cream", "PARTS", 78),
    ("BAG-FRAME", "Frame bag, waxed canvas", "PARTS", 74), ("BAG-SEAT", "Saddle bag, waxed canvas", "PARTS", 68), ("BAG-ROLL", "Bar roll, waxed canvas", "PARTS", 59), ("BAG-PAN", "Panniers, waxed canvas, pair", "PARTS", 118),
    ("BASKET-WCK", "Front basket, wicker", "PARTS", 36), ("BASKET-STL", "Front basket, steel", "PARTS", 32), ("LIGHT-SET", "Dynamo lights, front and rear", "PARTS", 58)]


# What the parts are compared on (Parameters > Codes > Specs), and what each part is ("is") or accepts from the others.
SPEC_NAMES = [("RIM_DEPTH", "Rim depth (mm)"), ("TYRE_WIDTH", "Tyre width (mm)"), ("RIM_SIZE", "Wheel size"), ("BRAKE", "Brake"), ("AXLE", "Axles (mm)"),
              ("SPEEDS", "Speeds"), ("FORK_TRAVEL", "Fork travel (mm)")]


def _specs():
    out = {}

    def part(skus, _limits=(), **what):
        for s in skus.split():
            out[s] = [{"act": "IS", "spec": k, "val": str(v)} for k, v in what.items()] + [{"act": a, "spec": k, "val": str(v)} for a, k, v in _limits]
    sizes = lambda m: " ".join(f"{m}-{z}" for z in "SML")
    frame = lambda tyre, brake="DISC", axle="12X142": [("MAX", "TYRE_WIDTH", tyre), ("IN", "BRAKE", brake), ("IN", "AXLE", axle), ("IN", "RIM_SIZE", "700C")]
    part(sizes("FRAME-R1"), frame(32))
    part(sizes("FRAME"), frame(50))
    part(sizes("FRAME-T1"), frame(50))
    part(sizes("FRAME-M1"), [("MAX", "TYRE_WIDTH", 64), ("IN", "BRAKE", "DISC"), ("IN", "AXLE", "12X148"), ("IN", "RIM_SIZE", "29"), ("MAX", "FORK_TRAVEL", 140)])
    part(sizes("FRAME-C1"), [("MAX", "TYRE_WIDTH", 50), ("IN", "RIM_SIZE", "700C")])
    for sku, depth in (("WHEEL-STD", 25), ("WHEEL-DT", 30), ("WHEEL-ZIPP", 60), ("WHEEL-R-ALY", 25), ("WHEEL-R-CRB", 40), ("WHEEL-R-DSC", 60)):
        wide = sku in ("WHEEL-STD", "WHEEL-DT", "WHEEL-ZIPP")
        part(sku, [("MIN", "TYRE_WIDTH", 28 if wide else 25)], RIM_DEPTH=depth, RIM_SIZE="700C", BRAKE="DISC", AXLE="12X100; 12X142")
    part("WHEEL-M-ALY WHEEL-M-CRB", [("MIN", "TYRE_WIDTH", 50)], RIM_DEPTH=25, RIM_SIZE="29", BRAKE="DISC", AXLE="15X110; 12X148")
    part("TYRE-BLK TYRE-TAN TYRE-CRM", TYRE_WIDTH=45, RIM_SIZE="700C")
    part("TYRE-R-BLK TYRE-R-TAN", TYRE_WIDTH=28, RIM_SIZE="700C")
    part("TYRE-M-BLK TYRE-M-TAN", TYRE_WIDTH=61, RIM_SIZE="29")
    part("GUARD-SET", [("MAX", "RIM_DEPTH", 40), ("MAX", "TYRE_WIDTH", 47)])
    part("FORK-120", [("IN", "AXLE", "15X110")], FORK_TRAVEL=120)
    part("FORK-140", [("IN", "AXLE", "15X110")], FORK_TRAVEL=140)
    part("GEAR-12 GEAR-24 GEAR-ELE GEAR-R24", [("IN", "SPEEDS", "12")])
    part("CHAIN-12", SPEEDS=12)
    return out


SPECS = _specs()

# What a mechanic changes on a finished bike, and how many minutes it takes. Not here: size, colour, bars (cables), gears.
SWAP = {"WHL": 30, "TYR": 20, "SAD": 5, "PED": 10, "STM": 15, "LEN": 15, "PST": 10, "MUD": 40, "RCK": 25, "BSK": 20, "BTL": 5, "BGF": 5, "BGS": 5, "BGR": 5}

# Months of warranty, by how the part number starts. The bikes 2 years, a frame 10, what wears out none.
WARRANTY = [("FRAME-", 120), ("PAINT-", 60), ("TYRE-", 0), ("TUBE-", 0), ("TAPE-", 0), ("GRIP-", 0), ("SEALANT", 0), ("CHAIN-", 0), *[(b, 24) for b in ("R1", "G1", "T1", "M1", "C1")]]

# Bikes made before anybody asked, waiting in the workshop: model, serial number, what differs from the default choices.
FINISHED = [("G1", "HOL-26-0101", {"SIZE": "L", "COL": "BLU"}), ("G1", "HOL-26-0102", {"SIZE": "M", "COL": "BLK", "TYR": "TAN"}),
            ("R1", "HOL-26-0103", {"SIZE": "M", "COL": "RED"}), ("M1", "HOL-26-0104", {"SIZE": "L"})]


def ex(gross):
    """A price as the customer sees it, without the VAT."""
    return round(gross / VAT, 4)


def helpers(pic):
    """What every bike's list of options is written with."""
    def a(*skus, **kw):
        return [{"act": "A", "sku": s, **kw} for s in skus]

    def v(code, name, plus=0, lines=(), z=None, **kw):
        q = [{"file": pic(kw.pop("img")), "z": z}] if z is not None else []
        return {"code": code, "name": name, "price": ex(plus), "lines": list(lines), "pictures": kw.pop("pictures", q), **kw}

    def by(option, code, choices, z):
        return [{"file": pic(f"{code}-{c}"), "z": z, "wth": f"{option}={c}"} for c in choices]

    def o(code, name, group, values, **kw):
        return {"code": code, "name": name, "group": group, "values": values, "swap": code in SWAP, "minutes": SWAP.get(code), **kw}
    return a, v, by, o


def lift(h, *base):
    """The picture. Layers: 1 wheels, 2 tyres, 3 rack, guards, MTB fork, 4 frame, 5 seatpost, 6 saddle, 7 stem, 8 bar, 9 tape, 10 levers,
    11 cranks, bottle, bags, 12 pedals. A size lifts 5-6 and 7-10 by h, each along its own tube; base = (first, last, x, y), where a
    bike carries a picture it shares with another one. A stem length pushes 8-10. All in pixels of a 1000 x 640 drawing."""
    out = [{"first": 5, "last": 6, "x": -h * .025, "y": -h / 6.4}, {"first": 7, "last": 10, "x": h * .01, "y": -h / 6.4}] if h else []
    return out + [{"first": f, "last": t, "x": x / 10, "y": y / 6.4} for f, t, x, y in base]


def common(pic, m, colours, *base):
    """Size and colour, the same way on the four newer bikes."""
    a, v, by, o = helpers(pic)
    return [
        o("SIZE", "Size", "Frame", [v(c, n, 0, a(f"FRAME-{m}-{c}"), note=t, moves=lift(h, *base), default=c == "M")
                                    for c, n, t, h in (("S", "Small", "160 to 170 cm", -26), ("M", "Medium", "170 to 180 cm", 0), ("L", "Large", "180 to 192 cm", 28))], in_sku=True),
        o("COL", "Colour", "Frame", [v(c, n, p, a(f"PAINT-{c}"), pictures=by("SIZE", f"{m}-COL-{c}", "SML", 4), swatch=h, weeks=1 if p else None, default=k == 0)
                                     for k, (c, n, h, p) in enumerate(colours)], in_name=True)]


def road(pic):
    a, v, by, o = helpers(pic)
    drop = lambda b: [{"file": pic(f"BAR-{b}"), "z": 8}, {"file": pic(f"HOOD-{b}"), "z": 10}]
    return common(pic, "R1", (("RED", "Signal red", "#c9281e", 150), ("YEL", "Sun yellow", "#f2b90f", 150), ("BLK", "Workshop black", "#262522", 0)), (6, 6, -2, -12), (8, 10, 6, 8)) + [
        o("WHL", "Wheels", "Wheels", [v("ALY", "Alloy", 0, a("WHEEL-R-ALY"), 1, img="R1-WHL-ALY", default=True), v("CRB", "Carbon, 40 mm", 1250, a("WHEEL-R-CRB"), 1, img="R1-WHL-CRB"),
                                      v("DSC", "Carbon with rear disc", 2300, a("WHEEL-R-DSC"), 1, img="R1-WHL-DSC", weeks=2, note="For time trials")]),
        o("TYR", "Tyres", "Wheels", [v("BLK", "28 mm, black", 0, a("TYRE-R-BLK", qty=2), 2, img="R1-TYR-BLK", default=True), v("TAN", "28 mm, tan sidewall", 20, a("TYRE-R-TAN", qty=2), 2, img="R1-TYR-TAN")]),
        o("LEN", "Stem length", "Handlebar and stem", [v(str(n), f"{n} mm", 0, a(f"STEM-R-{n}"), 7, img=f"R1-STM-BLK-{n}", default=n == 110,
                                                         moves=[{"first": 8, "last": 10, "x": (n - 110) / 20, "y": 0}] if n != 110 else []) for n in (90, 110, 130)]),
        o("TAP", "Bar tape", "Handlebar and stem", [v(c, n, p, a("BAR-DROP", f"TAPE-{c}"), pictures=drop("DRP") + [{"file": pic(f"TAP-{c}-DRP"), "z": 9}], swatch=h, default=c == "BLK")
                                                    for c, n, h, p in (("BLK", "Black", "#2b2a28", 0), ("TAN", "Tan", "#b8763a", 15), ("RED", "Red", "#c9281e", 15))]),
        o("SAD", "Saddle", "Saddle", [v("BLK", "Black", 0, a("SADDLE-BLK"), 6, img="SAD-BLK", default=True), v("LTH", "Brown leather", 90, a("SADDLE-LTH"), 6, img="SAD-LTH")]),
        o("PST", "Seatpost", "Saddle", [v("ALU", "Black alloy", 0, a("POST-ALU"), 5, img="R1-PST-ALU", default=True), v("SIL", "Polished silver", 40, a("POST-SIL"), 5, img="R1-PST-SIL")]),
        o("GRP", "Gears", "Drivetrain", [v("24", "2 x 12 speed", 0, a("GEAR-R24"), default=True), v("ELE", "Electronic shifting", 850, a("GEAR-ELE"), weeks=1)]),
        o("CRK", "Cranks", "Drivetrain", [v("BLK", "Black", 0, a("CRANK-BLK"), 11, img="CRK-BLK", default=True), v("SIL", "Silver", 30, a("CRANK-SIL"), 11, img="CRK-SIL")]),
        o("BTL", "Bottle and cage", "Extras", [v("YES", "Bottle and cage", 25, a("BOTTLE-SET"), 11, img="BTL-YES")], required=False)]


def touring(pic):
    a, v, by, o = helpers(pic)
    return common(pic, "T1", (("GRN", "Forest green", "#2c5a45", 150), ("SND", "Sand", "#d9c49a", 150), ("BLU", "Harbour blue", "#1f4f7a", 150)), (5, 6, -1, 3), (7, 10, -2, -16)) + [
        o("BGF", "Frame bag", "Bags and racks", [v("YES", "Waxed canvas", 140, a("BAG-FRAME"), pictures=by("SIZE", "T1-FBG", "SML", 11))], required=False),
        o("BGS", "Saddle bag", "Bags and racks", [v("YES", "Waxed canvas", 130, a("BAG-SEAT"), 6, img="T1-SBG")], required=False),
        o("BGR", "Bar roll", "Bags and racks", [v("YES", "Waxed canvas", 110, a("BAG-ROLL"), 8, img="T1-RLL")], required=False),
        o("MUD", "Mudguards", "Bags and racks", [v("YES", "Full mudguards", 85, a("GUARD-SET"), 3, img="MUD-YES")], required=False),
        o("RCK", "Rear rack", "Bags and racks", [v("YES", "Steel rack", 110, a("RACK-STEEL"), 3, img="RCK-YES"),
                                                 v("PAN", "Steel rack and two panniers", 330, a("RACK-STEEL", "BAG-PAN"), pictures=[{"file": pic("RCK-YES"), "z": 3}, {"file": pic("RCK-PAN"), "z": 3}])], required=False),
        o("WHL", "Wheels", "Wheels", [v("STD", "Alloy, our own build", 0, a("WHEEL-STD"), 1, img="WHL-STD", default=True), v("DT", "DT Swiss", 700, a("WHEEL-DT"), 1, img="WHL-DT")]),
        o("TYR", "Tyres", "Wheels", [v("BLK", "Black", 0, a("TYRE-BLK", qty=2), 2, img="TYR-BLK", default=True), v("TAN", "Tan sidewall", 20, a("TYRE-TAN", qty=2), 2, img="TYR-TAN")]),
        o("STM", "Stem", "Handlebar and stem", [v("BLK", "Black alloy", 0, a("STEM-BLK-100"), 7, img="STM-BLK-100", default=True), v("SIL", "Polished silver", 40, a("STEM-SIL-100"), 7, img="STM-SIL-100")]),
        o("BAR", "Handlebar", "Handlebar and stem", [v(c, n, p, a(k), pictures=[{"file": pic(f"BAR-{c}"), "z": 8}, {"file": pic(f"HOOD-{c}"), "z": 10}], default=c == "FLR")
                                                     for c, n, p, k in (("FLR", "Flared bar", 0, "BAR-FLARE"), ("DRP", "Drop bar", -30, "BAR-DROP"))]),
        o("TAP", "Bar tape", "Handlebar and stem", [v(c, n, p, a(f"TAPE-{c}"), swatch=h, default=c == "BLK", pictures=[{"file": pic(f"TAP-{c}-{b}"), "z": 9, "wth": f"BAR={b}"} for b in ("DRP", "FLR")])
                                                    for c, n, h, p in (("BLK", "Black", "#2b2a28", 0), ("TAN", "Tan", "#b8763a", 15))]),
        o("SAD", "Saddle", "Saddle", [v("BLK", "Black", 0, a("SADDLE-BLK"), 6, img="SAD-BLK", default=True), v("LTH", "Brown leather", 90, a("SADDLE-LTH"), 6, img="SAD-LTH")]),
        o("PST", "Seatpost", "Saddle", [v("ALU", "Black alloy", 0, a("POST-ALU"), 5, img="PST-ALU", default=True), v("SIL", "Polished silver", 40, a("POST-SIL"), 5, img="PST-SIL")]),
        o("GRP", "Gears", "Drivetrain", [v("12", "1 x 12 speed", 0, a("GEAR-12"), default=True), v("24", "2 x 12 speed", 250, a("GEAR-24"))]),
        o("CRK", "Cranks", "Drivetrain", [v("BLK", "Black", 0, a("CRANK-BLK"), 11, img="CRK-BLK", default=True), v("SIL", "Silver", 30, a("CRANK-SIL"), 11, img="CRK-SIL")])]


def mtb(pic):
    a, v, by, o = helpers(pic)
    return common(pic, "M1", (("ORG", "Clay orange", "#e8622a", 150), ("PUR", "Purple", "#5a3d92", 150), ("BLK", "Workshop black", "#262522", 0)), (6, 6, -15, 9)) + [
        o("FRK", "Suspension fork", "Suspension", [v("120", "120 mm", 0, a("FORK-120"), 3, img="M1-FRK-120", default=True), v("140", "140 mm, gold legs", 450, a("FORK-140"), 3, img="M1-FRK-140")]),
        o("PST", "Seatpost", "Suspension", [v("FIX", "Fixed, black alloy", 0, a("POST-ALU"), 5, img="M1-PST-FIX", default=True), v("DRP", "Dropper, 150 mm", 260, a("POST-DRP"), 5, img="M1-PST-DRP", note="Lowers the saddle downhill")]),
        o("WHL", "Wheels", "Wheels", [v("ALY", "Alloy", 0, a("WHEEL-M-ALY"), 1, img="M1-WHL-ALY", default=True), v("CRB", "Carbon, orange", 1200, a("WHEEL-M-CRB"), 1, img="M1-WHL-CRB", weeks=1)]),
        o("TYR", "Tyres", "Wheels", [v("BLK", "2.4 inch, black", 0, a("TYRE-M-BLK", qty=2), 2, img="M1-TYR-BLK", default=True), v("TAN", "2.4 inch, tan sidewall", 20, a("TYRE-M-TAN", qty=2), 2, img="M1-TYR-TAN")]),
        o("BAR", "Handlebar", "Handlebar", [v(c, n, p, a("STEM-MTB", k), pictures=[{"file": pic("M1-STM"), "z": 7}, {"file": pic(f"M1-BAR-{c}"), "z": 8}], default=c == "RSR")
                                            for c, n, p, k in (("RSR", "Riser bar", 0, "BAR-RISER"), ("FLT", "Flat bar", -20, "BAR-FLAT"))]),
        o("GRI", "Grips", "Handlebar", [v(c, n, p, a(f"GRIP-{c}"), pictures=by("BAR", f"M1-GRP-{c}", ("RSR", "FLT"), 9), swatch=h, default=c == "BLK")
                                        for c, n, h, p in (("BLK", "Black", "#2f2e2b", 0), ("ORG", "Orange", "#e8622a", 10), ("TAN", "Tan", "#b8763a", 10))]),
        o("GRP", "Gears", "Drivetrain", [v("12", "1 x 12 speed", 0, a("GEAR-12"), default=True), v("ELE", "Electronic shifting", 900, a("GEAR-ELE"), weeks=1)]),
        o("SAD", "Saddle", "Extras", [v("BLK", "Black", 0, a("SADDLE-BLK", "CRANK-BLK"), pictures=[{"file": pic("SAD-BLK"), "z": 6}, {"file": pic("CRK-BLK"), "z": 11}], default=True)]),
        o("PED", "Pedals", "Extras", [v("FLT", "Flat pedals", 45, a("PEDAL-FLT"), 12, img="PED-FLT")], required=False),
        o("BTL", "Bottle and cage", "Extras", [v("YES", "Bottle and cage", 25, a("BOTTLE-SET"), 11, img="BTL-YES")], required=False)]


def city(pic):
    a, v, by, o = helpers(pic)
    return common(pic, "C1", (("MNT", "Mint", "#7fc4a8", 120), ("CRM", "Cream", "#f1e6c8", 120), ("BLK", "Workshop black", "#262522", 0)), (6, 6, 9, 13)) + [
        o("BSK", "Front basket", "To carry things", [v("WCK", "Wicker", 75, a("BASKET-WCK"), 12, img="C1-BSK-WCK"), v("STL", "Steel wire", 65, a("BASKET-STL"), 12, img="C1-BSK-STL")], required=False),
        o("RCK", "Rear rack", "To carry things", [v("YES", "Steel rack", 90, a("RACK-STEEL"), 3, img="RCK-YES")], required=False),
        o("LGT", "Lights", "Every day", [v("YES", "Dynamo lights", 115, a("LIGHT-SET"), 12, img="LGT-YES", note="No battery to charge")], required=False),
        o("MUD", "Mudguards", "Every day", [v("YES", "Full mudguards", 0, a("GUARD-SET"), 3, img="MUD-YES", default=True)], required=False),
        o("TYR", "Tyres", "Wheels", [v("BLK", "Black", 0, a("WHEEL-STD", "TYRE-BLK", "TYRE-BLK"), pictures=[{"file": pic("WHL-STD"), "z": 1}, {"file": pic("TYR-BLK"), "z": 2}], default=True), v("CRM", "Cream", 20, a("WHEEL-STD", "TYRE-CRM", "TYRE-CRM"), pictures=[{"file": pic("WHL-STD"), "z": 1}, {"file": pic("TYR-CRM"), "z": 2}]), v("TAN", "Tan sidewall", 20, a("WHEEL-STD", "TYRE-TAN", "TYRE-TAN"), pictures=[{"file": pic("WHL-STD"), "z": 1}, {"file": pic("TYR-TAN"), "z": 2}])]),
        o("BAR", "Handlebar", "Handlebar", [v(c, n, p, a("STEM-CITY", k), pictures=[{"file": pic("C1-STM"), "z": 7}, {"file": pic(f"C1-BAR-{c}"), "z": 8}], default=c == "SWP")
                                            for c, n, p, k in (("SWP", "Swept back", 0, "BAR-SWEPT"), ("FLT", "Straight", -15, "BAR-FLAT"))]),
        o("GRI", "Grips", "Handlebar", [v(c, n, p, a(f"GRIP-{c}"), pictures=by("BAR", f"C1-GRP-{c}", ("SWP", "FLT"), 9), swatch=h, default=c == "BLK")
                                        for c, n, h, p in (("BLK", "Black", "#2f2e2b", 0), ("BRN", "Brown leather", "#8a4b26", 25), ("CRM", "Cream", "#e6d9b8", 10))]),
        o("SAD", "Saddle", "Saddle", [v("BLK", "Black", 0, a("SADDLE-BLK", "POST-SIL"), pictures=[{"file": pic("C1-PST-SIL"), "z": 5}, {"file": pic("SAD-BLK"), "z": 6}], default=True),
                                      v("LTH", "Brown leather", 90, a("SADDLE-LTH", "POST-SIL"), pictures=[{"file": pic("C1-PST-SIL"), "z": 5}, {"file": pic("SAD-LTH"), "z": 6}])]),
        o("GRP", "Gears", "Drivetrain", [v("C5", "5 speed hub", 0, a("GEAR-C5"), default=True), v("C8", "8 speed hub", 190, a("GEAR-C8"))]),
        o("CRK", "Chain case", "Drivetrain", [v("BLK", "Black", 0, a("CASE-BLK"), 11, img="C1-CRK-BLK", default=True), v("CRM", "Cream", 15, a("CASE-CRM"), 11, img="C1-CRK-CRM")]),
        o("PED", "Pedals", "Drivetrain", [v("FLT", "Flat pedals", 0, a("PEDAL-FLT"), 12, img="PED-FLT", default=True)], required=False)]


def gravel(pic):
    a, v, by, o = helpers(pic)
    colours = (("RED", "Signal red", "#c9281e", 150), ("BLU", "Harbour blue", "#1f5f8f", 150), ("WHT", "Chalk white", "#e9e5d8", 150), ("BLK", "Workshop black", "#262522", 0))
    tapes = (("BLK", "Black", "#2b2a28", 0), ("TAN", "Tan", "#b8763a", 15), ("RED", "Red", "#c9281e", 15))
    stem = lambda c: [{"act": "A", "sku": f"STEM-{c}-{n}", "wth": f"LEN={n}"} for n in (80, 100, 120)]
    return [
        o("SIZE", "Size", "Frame", [v("S", "Small", 0, a("FRAME-S"), note="160 to 170 cm", moves=lift(-26)), v("M", "Medium", 0, a("FRAME-M"), note="170 to 180 cm", default=True),
                                    v("L", "Large", 0, a("FRAME-L"), note="180 to 192 cm", moves=lift(28))], in_sku=True),
        o("COL", "Colour", "Frame", [v(c, n, p, a(f"PAINT-{c}"), pictures=by("SIZE", f"COL-{c}", "SML", 4), swatch=h, weeks=1 if p else None, default=c == "RED") for c, n, h, p in colours], in_name=True),
        o("WHL", "Wheels", "Wheels", [v("STD", "Alloy, our own build", 0, a("WHEEL-STD"), 1, img="WHL-STD", default=True), v("DT", "DT Swiss", 700, a("WHEEL-DT"), 1, img="WHL-DT"),
                                      v("ZIPP", "Zipp, deep carbon", 1800, a("WHEEL-ZIPP"), 1, img="WHL-ZIPP", weeks=2)]),
        o("TYR", "Tyres", "Wheels", [v("BLK", "Black", 0, a("TYRE-BLK", qty=2), 2, img="TYR-BLK", default=True), v("TAN", "Tan sidewall", 20, a("TYRE-TAN", qty=2), 2, img="TYR-TAN")]),
        o("STM", "Stem", "Handlebar and stem", [v("BLK", "Black alloy", 0, stem("BLK"), pictures=by("LEN", "STM-BLK", ("80", "100", "120"), 7), default=True), v("SIL", "Polished silver", 40, stem("SIL"), pictures=by("LEN", "STM-SIL", ("80", "100", "120"), 7))]),
        o("LEN", "Stem length", "Handlebar and stem", [v(str(n), f"{n} mm", default=n == 100, moves=[{"first": 8, "last": 10, "x": (n - 100) / 20, "y": -(n - 100) / 60}] if n != 100 else []) for n in (80, 100, 120)]),
        o("BAR", "Handlebar", "Handlebar and stem", [v("DRP", "Drop bar", 0, a("BAR-DROP"), pictures=[{"file": pic("BAR-DRP"), "z": 8}, {"file": pic("HOOD-DRP"), "z": 10}], default=True), v("FLR", "Flared gravel bar", 60, a("BAR-FLARE"), pictures=[{"file": pic("BAR-FLR"), "z": 8}, {"file": pic("HOOD-FLR"), "z": 10}]),
                                                     v("FLT", "Flat bar", -120, a("BAR-FLAT"), 8, img="BAR-FLT", not_with=["GRP=ELE"])]),
        o("TAP", "Tape or grips", "Handlebar and stem", [v(c, n, p, [{"act": "A", "sku": f"TAPE-{c}", "wth": "BAR=DRP"}, {"act": "A", "sku": f"TAPE-{c}", "wth": "BAR=FLR"},
                                                                    {"act": "A", "sku": f"GRIP-{c}", "wth": "BAR=FLT"}], swatch=h, default=c == "BLK",
                                                           pictures=[{"file": pic(f"TAP-{c}-{b}"), "z": 9, "wth": f"BAR={b}"} for b in ("DRP", "FLR", "FLT")]) for c, n, h, p in tapes]),
        o("SAD", "Saddle", "Saddle", [v("BLK", "Black", 0, a("SADDLE-BLK"), 6, img="SAD-BLK", default=True), v("LTH", "Brown leather", 90, a("SADDLE-LTH"), 6, img="SAD-LTH")]),
        o("PST", "Seatpost", "Saddle", [v("ALU", "Black alloy", 0, a("POST-ALU"), 5, img="PST-ALU", default=True), v("SIL", "Polished silver", 40, a("POST-SIL"), 5, img="PST-SIL")]),
        o("GRP", "Gears", "Drivetrain", [v("12", "1 x 12 speed", 0, a("GEAR-12"), default=True), v("24", "2 x 12 speed", 250, a("GEAR-24")),
                                         v("ELE", "Electronic shifting", 900, a("GEAR-ELE"), weeks=1)]),
        o("CRK", "Cranks", "Drivetrain", [v("BLK", "Black", 0, a("CRANK-BLK"), 11, img="CRK-BLK", default=True), v("SIL", "Silver", 30, a("CRANK-SIL"), 11, img="CRK-SIL")]),
        o("PED", "Pedals", "Drivetrain", [v("FLT", "Flat pedals", 45, a("PEDAL-FLT"), 12, img="PED-FLT")], required=False),
        o("MUD", "Mudguards", "Extras", [v("YES", "Full mudguards", 85, a("GUARD-SET"), 3, img="MUD-YES")], required=False),
        o("RCK", "Rear rack", "Extras", [v("YES", "Steel rack", 110, a("RACK-STEEL"), 3, img="RCK-YES", not_with=["WHL=ZIPP"])], required=False),
        o("BTL", "Bottle and cage", "Extras", [v("YES", "Bottle and cage", 25, a("BOTTLE-SET"), 11, img="BTL-YES")], required=False)]


# The five bikes: number, name, what the website says, price with VAT, weeks, options, and the bill of materials: what is
# in the bike whatever is chosen. The options add the rest. Every one of them carries a serial number.
BIKES = [
    ("R1", "Hollin Road", "Light steel and narrow tyres, for long fast days", 3250, 6, road, [("BOX-SMALL", 1), ("BB-SET", 1), ("CHAIN-12", 1), ("BRAKE-ROAD", 1), ("TUBE-28", 2)]),
    ("G1", "Hollin Gravel", "Steel gravel bike, for the road and what comes after it", 3000, 6, gravel, [("BOX-SMALL", 1), ("BB-SET", 1), ("CHAIN-12", 1), ("BRAKE-GRAV", 1), ("TUBE-45", 2)]),
    ("T1", "Hollin Long Weekend", "A touring bike with room for a tent, a stove and three days of food", 3100, 6, touring, [("BOX-SMALL", 1), ("BB-SET", 1), ("CHAIN-12", 1), ("BRAKE-GRAV", 1), ("TUBE-45", 2), ("BELL", 1)]),
    ("M1", "Hollin MTB", "Wide tyres and a suspension fork, for roots and rocks", 3400, 7, mtb, [("BOX-SMALL", 1), ("BB-SET", 1), ("CHAIN-12", 1), ("BRAKE-MTB", 1), ("SEALANT", 2)]),
    ("C1", "Hollin City", "Easy to step on, with room for the shopping", 1950, 5, city, [("BOX-SMALL", 1), ("BB-SET", 1), ("CHAIN-CITY", 1), ("BRAKE-CITY", 1), ("TUBE-45", 2), ("BELL", 1), ("STAND", 1)])]


def catalogue(api, conn, loc):
    """The parts and the five bikes, whatever is there already: a new demo gets all of them, an older one what it lacks."""
    has = {r[0] for r in conn.execute("SELECT sku FROM par")}
    new = [p for p in PARTS if p[0] not in has]
    for sku, name, sup, cost in new:
        api.post("/parts", {"sku": sku, "name": name, "uni": "u"})
        api.post(f"/parts/{sku}/suppliers", {"supplier": sup, "price": cost, "cur": "EUR", "fdef": 1})
    # a small workshop: a few of the usual parts, none of the dear ones
    stock = [{"sku": s, "qty": 4 if c < 100 else 1, "val": c} for s, _n, _s, c in new if c < 450]
    if stock:
        api.post("/movements", {"type": "AI", "loc_id": loc, "note": "Opening stock", "lines": stock})
    if not conn.execute("SELECT 1 FROM cfg WHERE key = 'opt.name'").fetchone():
        api.put("/settings", {"opt_name": "Bike"})
    have = {r[0] for r in conn.execute("SELECT code FROM cod WHERE dom = 'par.spc'")}
    for code, name in SPEC_NAMES:
        if code not in have:
            api.post("/codes", {"dom": "par.spc", "code": code, "name": name})
    done = {r[0] for r in conn.execute("SELECT DISTINCT sku FROM psp")}      # an older demo: only where nobody typed any
    for sku, specs in SPECS.items():
        if sku not in done:
            api.put(f"/parts/{sku}/specs", specs)
    pic = uploader(api)
    for sku, name, text, price, weeks, opts, bom in BIKES:
        lines = [{"sku": s, "qty": q} for s, q in bom]
        if sku not in has:
            api.post("/parts", {"sku": sku, "name": name, "uni": "u", "ptyp": "M", "trk": "S", "lprc": ex(price), "des": text})
            b = api.post("/boms", {"sku": sku})
            api.put(f"/boms/{b['id']}/lines", lines)
            api.post(f"/boms/{b['id']}/action", {"action": "release"})
        else:
            # the gravel bike of the first demo: only what nobody has changed by hand
            p = conn.execute("SELECT name, des FROM par WHERE sku = ?", (sku,)).fetchone()
            if p["name"] == "Hollin G1":
                api.patch(f"/parts/{sku}", {"name": name})
            if p["des"] == "Steel gravel bike, built to order":
                api.patch(f"/parts/{sku}", {"des": text})
            revs = conn.execute("SELECT id, stat FROM bom WHERE sku = ?", (sku,)).fetchall()
            if len(revs) == 1 and revs[0]["stat"] == "RELEASED" and [r[0] for r in conn.execute("SELECT sku FROM bml WHERE bom = ?", (revs[0]["id"],))] == ["BOX-SMALL"]:
                b = api.post(f"/boms/{revs[0]['id']}/copy", {})
                api.put(f"/boms/{b['id']}/lines", lines)
                api.post(f"/boms/{revs[0]['id']}/action", {"action": "obsolete"})
                api.post(f"/boms/{b['id']}/action", {"action": "release"})
        api.put(f"/parts/{sku}/options", opts(pic))
        if sku not in has:
            api.put(f"/parts/{sku}/website", {"on": True, "weeks": weeks})
    finished(api, conn, loc)


def finished(api, conn, loc):
    """A mechanic with an hourly cost, a few finished bikes and a pair of good wheels: enough to sell a bike today and to
    swap its wheels. Once: what was sold since does not come back."""
    import partopts
    if not conn.execute("SELECT 1 FROM lab").fetchone():
        api.put("/mfg/labour", [{"code": "MECH", "name": "Mechanic", "rate": 34, "srate": 60}])
    if not conn.execute("SELECT 1 FROM par WHERE wmon IS NOT NULL").fetchone():
        for r in conn.execute("SELECT sku FROM par WHERE mdl IS NULL").fetchall():
            n = next((m for start, m in WARRANTY if r["sku"].startswith(start)), None)
            if n is not None:
                api.patch(f"/parts/{r['sku']}", {"wmon": n})
        for sku, _n, _s, cost in PARTS:                    # sold on their own over the counter and in the workshop
            if not conn.execute("SELECT 1 FROM prc WHERE side = 'S' AND sku = ?", (sku,)).fetchone():
                api.patch(f"/parts/{sku}", {"lprc": round(cost * 1.6, 2)})
    if not conn.execute("SELECT 1 FROM cfg WHERE key = 'web.stock'").fetchone():
        conn.execute("INSERT INTO cfg (key, val) VALUES ('web.stock', '1')")
        conn.commit()
    lines = []
    for model, num, choices in FINISHED:
        if conn.execute("SELECT 1 FROM mvn WHERE num = ?", (num,)).fetchone():
            continue
        ch = {o["code"]: v["code"] for o in partopts.options_of(conn, model) for v in o["values"] if v["default"]} | choices
        sku = partopts.build(conn, model, ch, None)
        lines.append({"sku": sku, "qty": 1, "val": round(partopts.cost_of(conn, model, ch, "EUR") or 0, 2), "nums": num})
        conn.commit()
    if lines and loc:
        if len(lines) == len(FINISHED):
            lines.append({"sku": "WHEEL-DT", "qty": 1, "val": next(p[3] for p in PARTS if p[0] == "WHEEL-DT")})
        api.post("/movements", {"type": "AI", "loc_id": loc, "note": "Finished bikes", "lines": lines})


def uploader(api):
    done = {}

    def pic(name):
        if name not in done:
            done[name] = api.post("/website/pictures", {"content": base64.b64encode((PICS / f"{name}.webp").read_bytes()).decode()})["file"]
        return done[name]
    return pic


def edition():
    """Changes with the bikes, their options or a picture of this demo: how an older demo is recognised."""
    seen = ["Bike", PARTS, SPEC_NAMES, SPECS, SWAP, FINISHED, WARRANTY] + [[*b[:5], b[5](lambda n: hashlib.sha256((PICS / f"{n}.webp").read_bytes()).hexdigest()), b[6]] for b in BIKES]
    return hashlib.sha256(json.dumps(seen, sort_keys=True).encode()).hexdigest()


def publish(conn):
    """Straight into the website's folder, so it is never empty or out of date when it is opened."""
    import mail
    import website
    cat, pics, _w = website.catalogue(conn)
    (SITE / "pics").mkdir(parents=True, exist_ok=True)
    for f in pics:
        (SITE / "pics" / f).write_bytes((website.PICS / f).read_bytes())
    js = json.dumps(cat, ensure_ascii=False).replace("<", "\\u003C").replace(">", "\\u003E")
    (SITE / "freyja-catalogue.js").write_text(f"window.FREYJA_CATALOGUE = {js};\n", encoding="utf-8")
    website._set(conn, pub=website.audit.now(), hash=website._hash(cat), base=website._still(cat))
    if not (SITE / "key.sha256").exists():
        (SITE / "key.sha256").write_text(hashlib.sha256(mail._dec(website._cfg(conn)["key"]).encode()).hexdigest())


def refresh(db):
    """An older demo gets today's bikes, options and pictures. Quotations, orders and users stay."""
    mark, new = SITE / "edition", edition()
    if mark.exists() and mark.read_text().strip() == new and (SITE / "freyja-catalogue.js").exists():
        print("  The bike demo is up to date.")
        return
    print("  Updating the bike demo: new bikes, options and pictures ...")
    os.environ.update(SM_DB=db, SM_NO_AUTO_PDF="1")
    import secrets
    from fastapi.testclient import TestClient
    import auth
    import main as app_main
    import partopts
    from demo import Api
    client, tok = TestClient(app_main.app), secrets.token_urlsafe(32)
    conn = app_main.get_conn()
    try:
        u = conn.execute("SELECT id, fchg FROM usr WHERE code = 'DEMO'").fetchone()
        if not u or not conn.execute("SELECT 1 FROM par WHERE sku = 'G1'").fetchone():
            raise SystemExit("\n  This is not the bike demo any more (no user DEMO or no bike G1). reset-bike-demo.bat rebuilds it.\n")
        conn.execute("UPDATE usr SET fchg = 0 WHERE id = ?", (u["id"],))
        conn.execute("INSERT INTO ses (usr, tok, dcre, dlast) VALUES (?, ?, ?, ?)", (u["id"], tok, auth.now(), auth.now()))
        conn.commit()
        try:
            loc = conn.execute("SELECT val FROM cfg WHERE key = 'web.loc'").fetchone()
            catalogue(Api(client, tok), conn, int(loc["val"]) if loc and loc["val"] else None)
        finally:
            conn.execute("DELETE FROM ses WHERE tok = ?", (tok,))
            conn.execute("UPDATE usr SET fchg = ? WHERE id = ?", (u["fchg"], u["id"]))
            conn.commit()
        m = conn.execute("SELECT sku, name FROM par WHERE sku = 'G1'").fetchone()
        for b in conn.execute("SELECT sku, name, opts FROM par WHERE mdl = 'G1'").fetchall():
            r = {"choices": json.loads(b["opts"] or "[]")}
            size, col = (next((c["vn"] for c in r["choices"] if c["o"] == k), "") for k in ("SIZE", "COL"))
            if b["name"] in (f"Hollin G1 {size}", f"Hollin G1 {size}, {col}"):               # not renamed by hand
                conn.execute("UPDATE par SET name = ? WHERE sku = ?", (partopts.name_of(conn, m, r), b["sku"]))
        publish(conn)
        conn.commit()
    finally:
        conn.close()
    mark.write_text(new)


def build(api, conn, port):
    api.put("/currencies", [{"code": "EUR", "name": "Euro", "sym": "€", "rate": 1, "fbase": 1}])
    api.post("/third-parties", {"code": "HOL", "name": "Hollin", "role": "O", "locations": [{"code": "WS", "name": "Workshop", "type": "PL", "cur": "EUR"}]})
    loc = next(l["id"] for l in api.get("/locations") if l["full"] == "HOLWS")
    for code, name, lead in (("TUBE", "Tube and Lug Works (example)", 21), ("PAINTER", "Paint shop (example)", 7), ("PARTS", "Bike Parts Trade (example)", 4)):
        api.post("/third-parties", {"code": code, "name": name, "role": "S", "lead": lead, "coef": 1.05})
    catalogue(api, conn, loc)
    # the website on this computer: it knows the fingerprint of the key Freyja has just made
    api.post("/website/key")
    api.put("/website", {"url": f"http://localhost:{port}/freyja/freyja-mailbox.php", "loc_id": loc, "auto": 1})


def main():
    db = str(ROOT / "data" / "bikes.db")
    args = [a for a in sys.argv[1:] if a not in ("--force", "--refresh")]
    db = os.path.abspath(args[0]) if args else db
    if "--refresh" in sys.argv and os.path.exists(db):
        return refresh(db)
    if os.path.exists(db) and "--force" not in sys.argv:
        raise SystemExit(f"\n  {db} is there already. Use --force to rebuild it.\n")
    os.makedirs(os.path.dirname(db), exist_ok=True)
    (SITE / "key.sha256").unlink(missing_ok=True)          # a new demo has a new key
    for x in ("", "-wal", "-shm"):
        if os.path.exists(db + x):
            os.remove(db + x)
    os.environ.update(SM_DB=db, SM_NO_AUTO_PDF="1", SM_FIRST_PASSWORD="demo-first-1")
    from fastapi.testclient import TestClient
    import auth
    import main as app_main
    from demo import Api
    c = TestClient(app_main.app)

    def sign_in(p):
        return c.post("/api/auth/login", json={"code": "ADMIN", "password": p}).json()["token"]
    c.post("/api/auth/password", json={"old": "demo-first-1", "new": "demo-build-1"}, headers={"x-token": sign_in("demo-first-1")})
    print("  Building Hollin, the bike maker ...")
    conn = app_main.get_conn()
    build(Api(c, sign_in("demo-build-1")), conn, int(os.environ.get("FREYJA_SITE_PORT") or 8090))
    try:
        publish(conn)
        (SITE / "edition").write_text(edition())
        uid = conn.execute("INSERT INTO usr (code, name, fprf, pwd, fact, fchg) VALUES ('DEMO', 'Demo admin', 0, ?, 1, 1)",
                           (auth.hash_password("demo1234"),)).lastrowid
        conn.execute("INSERT INTO prm (usr, dom, lvl) SELECT ?, code, 9 FROM cod WHERE dom = 'prm.dom'", (uid,))
        # nobody knows this one: DEMO is the way in
        conn.execute("UPDATE usr SET fact = 0 WHERE code = 'ADMIN'")
        conn.commit()
    finally:
        conn.close()
    print(f"\n  Ready: {db}\n  Sign in:  user DEMO, password demo1234 (you will set a new one).\n")


if __name__ == "__main__":
    main()
