"""Barcodes: scan lookup, part barcodes, labels (Code 128)."""
import barcodes


def test_code128_matches_the_standard():
    # "Freyja" in set B, checked against the published algorithm (start B=104, check, stop)
    w = barcodes.code128_widths("Freyja")
    assert sum(w) == 11 * (1 + 6 + 1) + 13          # start + 6 chars + check = 11 modules each, stop 13
    assert w[:6] == [2, 1, 1, 2, 1, 4]              # start B
    assert w[-7:] == [2, 3, 3, 1, 1, 1, 2]          # stop
    try:
        barcodes.code128_widths("é")
        assert False
    except ValueError:
        pass


def _part(api, sku="SCAN-1"):
    api.post("/parts", {"sku": sku, "name": "Scanned part", "uni": "u"})
    return sku


def test_scan_finds_part_by_number_barcode_and_bins(api):
    sku = _part(api)
    assert api.get(f"/scan?code={sku.lower()}")["sku"] == sku
    api.post(f"/parts/{sku}/barcodes", {"code": "5012345678900", "kind": "EAN"})
    r = api.get("/scan?code=5012345678900")
    assert r["kind"] == "part" and r["sku"] == sku and r["via"] == "barcode"
    assert api.get("/scan?code=BIN:A-01-02") == {"kind": "bin", "bin": "A-01-02", "code": "BIN:A-01-02"}
    assert "Unknown barcode" in api.fails("GET", "/scan?code=NOPE-999")
    # one barcode, one part
    _part(api, "SCAN-2")
    assert "already belongs" in api.fails("POST", "/parts/SCAN-2/barcodes", {"code": "5012345678900"})
    api.delete(f"/parts/{sku}/barcodes/5012345678900")
    assert api.get(f"/parts/{sku}/barcodes") == []


def test_labels_print(api):
    sku = _part(api, "LBL-1")
    t = api.h["x-token"]
    r = api.c.get(f"/print/labels/parts?skus={sku}&copies=3&fmt=a4&token={t}")
    assert r.status_code == 200 and r.text.count('class="lbl"') == 3 and "<svg" in r.text
    r = api.c.get(f"/print/labels/bins?bins=A1,A2&fmt=roll&token={t}")
    assert r.status_code == 200 and r.text.count('class="lbl"') == 2 and "BIN:A1" in r.text
