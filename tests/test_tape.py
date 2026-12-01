import re
import zlib

import pytest

from agent import tape_agent as ta


def pgm(w, h, black=()):
    px = bytearray(b"\xff" * (w * h))
    for x, y in black:
        px[y * w + x] = 0
    return b"P5\n# made by a test\n%d %d\n255\n" % (w, h) + bytes(px)


def ink(rows, height):
    """Black pixels of a packed 1-bit page, as (column, row)."""
    return {(x, y) for y in range(height) for x in range(ta.PAGE_PX) if not rows[y * ta.ROW_BYTES + x // 8] & (0x80 >> x % 8)}


def test_label_is_turned_to_run_along_the_tape_and_shifted_into_the_printable_band():
    # measured on the PT-P750W: only page columns 1..114 come out centred on 24 mm tape
    w, h, px = ta.read_pgm(pgm(4, 114, black=[(0, 0), (3, 113)]))
    rows = ta.tape_page(w, h, px)
    assert ink(rows, w) == {(1, 3), (114, 0)}


def test_a_shorter_label_is_centred_and_a_rounding_pixel_is_trimmed():
    w, h, px = ta.read_pgm(pgm(2, 100, black=[(0, 0)]))
    assert ink(ta.tape_page(w, h, px), w) == {(8, 1)}      # 7 blank dots each side, then the 1 column offset
    w, h, px = ta.read_pgm(pgm(2, 115, black=[(0, 114)]))
    assert ink(ta.tape_page(w, h, px), w) == set()         # the extra row falls off, nothing spills outside the band


def test_a_label_made_for_other_media_is_refused_before_any_tape_is_used():
    w, h, px = ta.read_pgm(pgm(440, 213))                  # a 62 x 30 mm label
    with pytest.raises(ValueError, match="16 mm"):
        ta.tape_page(w, h, px)


def test_pdf_has_one_page_per_label_at_the_size_the_driver_expects():
    page = ta.tape_page(*ta.read_pgm(pgm(496, 114, black=[(0, 0)])))
    pdf = ta.make_pdf([page, page], 496)
    assert pdf.startswith(b"%PDF-1.") and pdf.rstrip().endswith(b"%%EOF")
    assert len(re.findall(rb"/MediaBox \[0 0 68 199\]", pdf)) == 2
    stream = pdf.split(b"/FlateDecode", 1)[1].split(b"stream\n", 1)[1].split(b"\nendstream", 1)[0]   # the first image
    assert zlib.decompress(stream) == page
    xref = int(pdf.rsplit(b"startxref\n", 1)[1].split()[0])
    assert pdf[xref:xref + 4] == b"xref"


def row(pk, **over):
    return {"pk": pk, "output_type": "label", "plugin": "inventreelabel", "template_name": "invscan Tape Part (24mm)",
            "complete": True, "output": "/media/data_output/x.pdf", "errors": None, **over}


def test_only_new_finished_tape_labels_are_printed_oldest_first():
    rows = [row(12), row(11), row(10), row(9),                      # 9 existed before the agent started
            row(13, template_name="invscan Part Label (62x30)"),    # the other printer's design
            row(14, complete=False, output=None),                   # still rendering: ask again later
            row(15, plugin="inventreelabelmachine"),
            row(16, output_type="report"),
            row(17, complete=False, output=None, errors={"error": "boom"})]
    ready, failed = ta.pick(rows, start=9, handled={10})
    assert [r["pk"] for r in ready] == [11, 12]
    assert [r["pk"] for r in failed] == [17]


def test_download_only_ever_goes_to_the_configured_server():
    base = "https://inv.example.test:8443"
    assert ta.media_url(base, "/media/data_output/a.pdf") == base + "/media/data_output/a.pdf"
    assert ta.media_url(base, "https://elsewhere.example/media/a.pdf") == base + "/media/a.pdf"


def test_app_offers_the_tape_printer_and_keeps_tape_designs_off_other_outputs():
    from invscan.printing import plan_print, with_tape_printer
    tpls = {"part": [{"id": 1, "name": "invscan Tape Part (24mm)"}, {"id": 2, "name": "invscan Part Label (62x30)"}]}
    ql = [{"id": "m1", "name": "Brother", "ok": True}]
    assert [p["id"] for p in with_tape_printer(ql, tpls)] == ["m1", "tape"]
    assert with_tape_printer(ql, {"part": [tpls["part"][1]]}) == ql
    p = plan_print("part", tpls, ql, "tape", 2)                    # a 62 mm design asked for on the tape printer
    assert (p["plugin"], p["machine"], p["template"], p["tape"]) == ("inventreelabel", None, 1, True)
    for machine in (None, "m1"):
        assert plan_print("part", tpls, ql, machine, None)["template"] == 2
        assert plan_print("part", tpls, ql, machine, 1)["template"] == 2    # tape design never goes to the QL
    assert plan_print("part", tpls, [], None, 1)["template"] == 2           # nor to a PDF, which the agent would print
    assert plan_print("stockitem", {"stockitem": []}, ql, "tape", None)["template"] is None


class Shelf:
    """A tiny InvenTree: Equipment is category 2; parts 5 and 6 are equipment, 14 is a resistor."""
    def list(self, path, **q):
        if path == "part/category/":
            return [{"pk": 40, "name": "Equipment cables"}, {"pk": 2, "name": "equipment "}]
        if path == "part/":
            assert q["category"] == 2 and q["cascade"] == "true"        # sub-categories count as equipment
            return [{"pk": 5}, {"pk": 6}]
        if path == "stock/":
            assert q["category"] == 2
            return [{"pk": 3}, {"pk": 4}]
        raise AssertionError(path)


def test_the_expensive_tape_is_for_equipment_only():
    from invscan.printing import tape_allowed, with_tape_printer
    inv = Shelf()
    assert tape_allowed(inv, "part", [5, 6])
    assert not tape_allowed(inv, "part", [5, 14])                  # one resistor in the batch is enough to refuse
    assert tape_allowed(inv, "stockitem", [3, 4])
    assert not tape_allowed(inv, "stockitem", [3, 9])
    assert not tape_allowed(inv, "stocklocation", [1])             # nor places
    assert not tape_allowed(inv, "part", [])

    class NoEquipment:
        def list(self, path, **q):
            return [{"pk": 1, "name": "Resistors"}] if path == "part/category/" else []
    assert not tape_allowed(NoEquipment(), "part", [5])            # no Equipment category: nothing may use the tape
    tpls = {"part": [{"id": 1, "name": "invscan Tape Part (24mm)"}]}
    assert with_tape_printer([], tpls, allowed=False) == []


def test_server_refuses_tape_for_a_resistor_even_if_asked_directly(monkeypatch):
    from fastapi.testclient import TestClient
    from invscan import server
    monkeypatch.setattr(server, "inv", lambda: Shelf())
    monkeypatch.setenv("SCAN_PIN", "4321")
    r = TestClient(server.app).post("/api/print", headers={"x-pin": "4321"}, json={"model": "part", "ids": [14], "machine": "tape"})
    assert r.status_code == 403 and "equipment only" in r.json()["detail"]
