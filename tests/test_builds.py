import io

import pytest

from invscan.bom import BomError, build_status, create_build, match_lines, parse_bom

KICAD = (b'"Refs","Value","Footprint","Qty","DNP"\n'
         b'"C1, C2, C3","100nF","C_0603","3",""\n'
         b'"R1","10k","R_0603","1",""\n'
         b'"U1","MSP430F2012TN","DIP-14","1",""\n'
         b'"TP1","TestPoint","TP","1","DNP"\n')


def test_kicad_csv_is_read_and_do_not_populate_rows_are_left_out():
    r = parse_bom(KICAD, "little_foot_rev_f.csv")
    assert [l["value"] for l in r["lines"]] == ["100nF", "10k", "MSP430F2012TN"] and r["skipped"] == 1
    assert r["lines"][0]["qty"] == 3 and r["lines"][0]["refs"] == ["C1", "C2", "C3"]


def test_columns_are_found_by_name_with_title_rows_above_and_semicolons():
    sheet = (b"Little Foot rev F;;;;\nExported 2026-11-18;;;;\nDesignator;Quantity;Manufacturer;Manufacturer Part Number;Digi-Key Part Number\n"
             b"R1;2;Panasonic;ERA-8AHD150V;P15BQCT-ND\nU1;1;NXP;MC9S08PA60AVLF;\nU2;1;NXP;MC9S08PA60AVLF;\n")
    r = parse_bom(sheet, "bom.csv")
    a, b = r["lines"]
    assert (a["qty"], a["dk_pn"], a["mpn"], a["maker"]) == (2, "P15BQCT-ND", "ERA-8AHD150V", "Panasonic")
    assert b["mpn"] == "MC9S08PA60AVLF" and b["qty"] == 2 and b["refs"] == ["U1", "U2"]  # the same part on two rows: one line


def test_a_digikey_number_in_the_part_number_column_or_any_column_is_noticed():
    r = parse_bom(b"Qty,Part Number,Notes\n5,296-19733-5-ND,\n2,LM358DR,order 1528-4939-ND\n", "b.csv")
    assert r["lines"][0]["dk_pn"] == "296-19733-5-ND" and r["lines"][0]["mpn"] == ""
    assert r["lines"][1]["dk_pn"] == "1528-4939-ND" and r["lines"][1]["mpn"] == "LM358DR"


def test_quantity_is_counted_from_the_references_when_missing():
    r = parse_bom(b"Reference,Value,Qty\n\"R1,R2,R3\",10k,\n", "b.csv")
    assert r["lines"][0]["qty"] == 3


def test_xlsx_workbooks_are_read():
    from openpyxl import Workbook
    wb = Workbook(); ws = wb.active
    ws.append(["Project", "Little Foot"]); ws.append([])
    ws.append(["Reference", "Qty", "MPN"]); ws.append(["U1", 1, "MSP430F2012TN"]); ws.append(["R1, R2", 2.0, "ERA-8AHD150V"])
    buf = io.BytesIO(); wb.save(buf)
    r = parse_bom(buf.getvalue(), "bom.xlsx")
    assert [(l["mpn"], l["qty"]) for l in r["lines"]] == [("MSP430F2012TN", 1), ("ERA-8AHD150V", 2)]


def test_bad_sheets_say_what_to_do():
    with pytest.raises(BomError, match="xlsx or .csv"):
        parse_bom(b"x", "bom.xls")
    with pytest.raises(BomError, match="find the columns"):
        parse_bom(b"hello,world\n1,2\n", "bom.csv")
    with pytest.raises(BomError, match="No parts"):
        parse_bom(b"Qty,MPN\n", "bom.csv")


class Inv:
    """Parts, supplier parts, manufacturer parts and a BOM, shaped like InvenTree's answers."""

    def __init__(self):
        self.parts = {1: {"pk": 1, "name": "MSP430F2012TN", "IPN": "", "thumbnail": None, "description": "MCU"},
                      2: {"pk": 2, "name": "ERA-8AHD150V", "IPN": "", "thumbnail": "t.png", "description": "res"},
                      3: {"pk": 3, "name": "100nF 0603 cap", "IPN": "", "thumbnail": None, "description": "cap 100nF"}}
        self.posted, self.bom, self.patched = [], [], []

    def patch(self, path, **b):
        self.patched.append((path, b))
        pk = int(path.strip("/").split("/")[1])
        self.parts[pk].update(b)
        return self.parts[pk]

    def list(self, path, **q):
        if path == "company/part/":
            return [{"part": 2}] if q.get("SKU") == "P15BQCT-ND" else []
        if path == "company/part/manufacturer/":
            return [{"part": 1}] if q.get("MPN") == "MSP430F2012TN" else []
        if path == "part/":
            if q.get("assembly"):
                return []
            s = q.get("search", "").lower()
            return [p for p in self.parts.values() if s in p["name"].lower() or s in p["description"].lower()]
        if path == "bom/":
            return self.bom
        return []

    def get(self, path, **_):
        return self.parts[int(path.strip("/").split("/")[1])] if path.startswith("part/") else {}

    def post(self, path, **b):
        self.posted.append((path, b))
        pk = 100 + len(self.posted)
        if path == "part/" and b.get("assembly"):
            self.parts[pk] = {"pk": pk, "name": b["name"], "description": b.get("description", ""), "IPN": "", "thumbnail": None}
        return {"pk": pk}


def test_lines_are_matched_by_digikey_number_then_part_number_and_the_rest_get_suggestions():
    lines = parse_bom(b"Qty,MPN,Digi-Key Part Number,Value\n2,,P15BQCT-ND,15\n1,MSP430F2012TN,,\n3,,,100nF\n", "b.csv")["lines"]
    a, b, c = match_lines(Inv(), lines)
    assert (a["part_id"], a["how"]) == (2, "Digi-Key number") and a["part_name"] == "ERA-8AHD150V"
    assert (b["part_id"], b["how"]) == (1, "manufacturer part number")
    assert c["part_id"] is None and [x["name"] for x in c["candidates"]] == ["100nF 0603 cap"]  # a person picks it


def test_kicad_puts_the_part_number_in_the_value_column_and_that_still_matches():
    lines = parse_bom(b"Refs,Value,Footprint,Qty\nU1,MSP430F2012TN,DIP-14,1\n", "b.csv")["lines"]
    (a,) = match_lines(Inv(), lines)
    assert a["part_id"] == 1 and a["how"] == "value" and a["part_name"] == "MSP430F2012TN"


def test_creating_a_build_makes_an_assembly_with_one_bom_line_per_part():
    inv = Inv()
    r = create_build(inv, None, "Little Foot rev F", [
        {"part_id": 1, "qty": 1, "refs": ["U1"], "value": "MSP430"}, {"part_id": 3, "qty": 2, "refs": ["C1", "C2"]},
        {"part_id": 3, "qty": 1, "refs": ["C3"]}, {"skip": True, "qty": 1}, {"qty": 4}])
    assert r["lines"] == 2 and r["skipped"] == 2
    asm = next(b for p, b in inv.posted if p == "part/" and b.get("assembly"))
    assert asm["name"] == "Little Foot rev F" and asm["assembly"] is True
    boms = [b for p, b in inv.posted if p == "bom/"]
    assert {(b["sub_part"], b["quantity"], b["reference"]) for b in boms} == {(1, 1.0, "U1"), (3, 3.0, "C1, C2, C3")}


def test_a_build_name_cannot_be_reused_and_needs_at_least_one_part():
    inv = Inv()
    inv.parts[9] = {"pk": 9, "name": "Little Foot rev F", "IPN": "", "thumbnail": None, "description": ""}
    with pytest.raises(BomError, match="already exists"):
        create_build(inv, None, "little foot rev f", [{"part_id": 1, "qty": 1}])
    with pytest.raises(BomError, match="None of the lines"):
        create_build(Inv(), None, "New", [{"skip": True, "qty": 1}])
    with pytest.raises(BomError, match="name"):
        create_build(Inv(), None, "  ", [{"part_id": 1, "qty": 1}])


def bom_row(pk, sub, name, per, have, on_order=0, optional=False):
    return {"pk": pk, "sub_part": sub, "quantity": per, "available_stock": have, "available_substitute_stock": 0, "available_variant_stock": 0,
            "on_order": on_order, "optional": optional, "reference": "R1", "note": "", "sub_part_detail": {"name": name, "description": "", "thumbnail": None}}


def test_build_status_says_how_many_boards_the_parts_on_hand_make_and_what_is_missing():
    inv = Inv()
    inv.parts[50] = {"pk": 50, "name": "Little Foot", "description": ""}
    inv.bom = [bom_row(1, 1, "MCU", 1, 3), bom_row(2, 2, "Resistor", 4, 9), bom_row(3, 3, "Cap", 2, 1, on_order=10), bom_row(4, 4, "Spare", 1, 0, optional=True)]
    s = build_status(inv, 50, 1)
    assert s["can_build"] == 0 and s["complete"] is False  # one cap on hand, two needed
    assert [(l["name"], l["status"]) for l in s["lines"]] == [("Cap", "ordered"), ("MCU", "ok"), ("Resistor", "ok"), ("Spare", "optional")]
    assert s["missing"] == 1 and s["short"] == 0  # the cap is already on an order
    s3 = build_status(inv, 50, 3)  # three boards: 12 resistors, 6 caps, 3 MCUs
    assert {l["name"]: l["short"] for l in s3["lines"]} == {"MCU": 0, "Resistor": 3, "Cap": 0, "Spare": 3}  # 10 caps are on order, 5 are missing
    assert next(l for l in s3["lines"] if l["name"] == "Cap")["lack"] == 5
    assert next(l for l in s3["lines"] if l["name"] == "Resistor")["status"] == "short" and s3["short"] == 1
    inv.bom = [bom_row(1, 1, "MCU", 1, 3), bom_row(2, 2, "Resistor", 4, 9)]
    ok = build_status(inv, 50, 2)
    assert ok["can_build"] == 2 and ok["complete"] and ok["missing"] == 0  # floor(9/4) = 2 boards


# ---------------- package B fixes (user-team review: Priya B-xx, Alex S-xx) ----------------
import json

from invscan.bom import MAX_LINES, read_table


def _xlsx(rows, sheets=None):
    from openpyxl import Workbook
    wb = Workbook(); ws = wb.active
    for r in rows:
        ws.append(r)
    for title, rr in (sheets or {}).items():
        w = wb.create_sheet(title)
        for r in rr:
            w.append(r)
    buf = io.BytesIO(); wb.save(buf)
    return buf.getvalue()


def test_b02_delimiter_comes_from_the_header_line_so_long_reference_lists_do_not_confuse_it():
    refs = lambda p, n: ", ".join(f"{p}{i}" for i in range(1, n + 1))
    semi = f"Reference;Value;Footprint;Qty\n{refs('C', 12)};100nF;C_0603;12\nU1;MSP430F2012TN;DIP-14;1\n".encode()
    tab = f"Reference\tValue\tFootprint\tQty\n{refs('R', 9)}\t10k\tR_0603\t9\nU1\tMSP430F2012TN\tDIP-14\t1\n".encode()
    for data in (semi, tab):
        r = parse_bom(data, "k.csv")
        assert [l["qty"] for l in r["lines"]] == [r["lines"][0]["qty"], 1] and r["lines"][0]["qty"] >= 9 and len(r["lines"][0]["refs"]) >= 9
    assert len(parse_bom(f'Reference,Value,Qty\n"{refs("R", 8)}",10k,8\n'.encode(), "k.csv")["lines"]) == 1  # a comma file still works


def test_b03_odd_headers_are_understood_and_rows_without_a_part_number_are_warned_about():
    from invscan.bom import _field
    for h, f in [("Mfr P/N", "mpn"), ("Manufacturer P/N", "mpn"), ("Mfg P/N", "mpn"), ("Reference Designator", "refs"),
                 ("Quantity (per board)", "qty"), ("Item Qty", "qty"), ("Q'ty", "qty"), ("DigiKey #", "dkpn"), ("Mfr. Part #", "mpn")]:
        assert _field(h) == f, h
    data = _xlsx([["Reference Designator", "Quantity (per board)", "Mfr P/N", "DigiKey #"], ["U1", 1, "LM358DR", ""], ["R1, R2", 2, "", ""], ["C1", 1, "", "P15BQCT-ND"]])
    r = parse_bom(data, "b.xlsx")
    assert [l["mpn"] or l["dk_pn"] for l in r["lines"]] == ["LM358DR", "P15BQCT-ND"]
    assert any("Row 3" in w and "no part number" in w for w in r["warnings"])  # R1, R2 have nothing to identify them
    r = parse_bom(b"Reference,Qty,Gizmo,MPN\nU1,1,x,LM358DR\nR1,2,y,\n", "b.csv")
    assert any("not understood" in w and "Gizmo" in w for w in r["warnings"])


def test_b04_pdf_and_word_files_are_refused_by_name_utf16_works_and_the_limit_is_said():
    for name in ("bom.pdf", "bom.docx", "bom.doc"):
        with pytest.raises(BomError, match="(?i)pdf|word"):
            parse_bom(b"%PDF-1.7 whatever", name)
    with pytest.raises(BomError, match="(?i)pdf"):
        parse_bom(b"%PDF-1.7\n" + bytes(range(256)), "bom.csv")  # a PDF under another name
    with pytest.raises(BomError):  # binary junk is a message, never a crash
        parse_bom(b"\x00\x01\x02" * 400, "bom.csv")
    u16 = "Reference\tValue\tQty\nU1\tMSP430F2012TN\t1\n".encode("utf-16")  # Excel's "Unicode Text"
    assert parse_bom(u16, "bom.txt")["lines"][0]["value"] == "MSP430F2012TN"
    with pytest.raises(BomError, match="4 MB"):
        parse_bom(b"a" * 4_000_001, "bom.csv")


def test_b04_csv_errors_are_caught(monkeypatch):
    import csv as _csv
    big = ("Qty,MPN\n1," + "x" * 200_000 + "\n").encode()
    with pytest.raises(BomError):
        parse_bom(big, "bom.csv")


def test_b05_short_is_need_minus_have_minus_on_order_and_the_lack_is_kept():
    inv = Inv(); inv.parts[50] = {"pk": 50, "name": "X", "description": ""}
    inv.bom = [bom_row(1, 1, "Chip", 1, 0, on_order=2.5)]
    s = build_status(inv, 50, 7)
    (l,) = s["lines"]
    assert (l["need"], l["lack"], l["short"], l["status"]) == (7, 7, 4.5, "short")
    inv.bom = [bom_row(1, 1, "Chip", 1, 0, on_order=7)]
    (l,) = build_status(inv, 50, 7)["lines"]
    assert (l["short"], l["status"]) == (0, "ordered")


def test_b06_a_second_part_number_column_is_kept_and_the_manufacturer_one_comes_first():
    r = parse_bom(b"Quantity,Part Number,Manufacturer Part Number\n1,SOMEONE-9-ND,MSP430F2012TN\n2,LM358DR,\n", "dk.csv")
    a, b = r["lines"]
    assert a["mpn"] == "MSP430F2012TN" and a["dk_pn"] == "SOMEONE-9-ND"
    assert b["mpn"] == "LM358DR" and b["dk_pn"] == ""  # the only number there is
    (m,) = match_lines(Inv(), [a])
    assert m["part_id"] == 1  # the Digi-Key number is unknown, the MPN column still finds the part


def test_b07_only_the_first_sheet_with_a_header_is_read():
    data = _xlsx([["Reference", "Qty", "MPN"], ["U1", 1, "LM358DR"]], {"Old rev E": [["Reference", "Qty", "MPN"], ["U1", 1, "LM358DR"], ["U2", 1, "OLDPART"]]})
    r = parse_bom(data, "b.xlsx")
    assert [(l["mpn"], l["qty"]) for l in r["lines"]] == [("LM358DR", 1)]
    # a cover sheet without a header does not hide the real one
    data = _xlsx([["Cover page"], ["Little Foot"]], {"BOM": [["Reference", "Qty", "MPN"], ["U1", 1, "LM358DR"]]})
    assert parse_bom(data, "b.xlsx")["lines"][0]["mpn"] == "LM358DR"


def test_b12_quantities_with_thousands_and_whole_token_suggestions():
    assert parse_bom(b"Qty,MPN\n\"1,000\",LM358DR\n", "q.csv")["lines"][0]["qty"] == 1000
    assert parse_bom(b"Qty,MPN\n2.5,LM358DR\n", "q.csv")["lines"][0]["qty"] == 2.5
    inv = Inv()
    inv.parts[7] = {"pk": 7, "name": "0.1uF 0603 cap", "IPN": "", "thumbnail": None, "description": "cap 0.1uf"}
    inv.parts[8] = {"pk": 8, "name": "1uF 0603 cap", "IPN": "", "thumbnail": None, "description": "cap 1uf"}
    (m,) = match_lines(inv, parse_bom(b"Qty,Value\n1,1uF\n", "q.csv")["lines"])
    assert m["candidates"][0]["name"] == "1uF 0603 cap"  # the whole token first, the 0.1uF cap after it


def test_s03_a_huge_sheet_is_stopped_early_and_an_unzipped_bomb_is_refused(monkeypatch):
    rows = [["Reference", "Qty", "MPN"]] + [[f"R{i}", 1, f"PART{i}"] for i in range(6000)]
    with pytest.raises(BomError, match="(?i)rows"):
        parse_bom(_xlsx(rows), "big.xlsx")
    monkeypatch.setattr("invscan.bom.MAX_UNZIPPED", 1000)
    with pytest.raises(BomError, match="(?i)too big"):
        parse_bom(_xlsx([["Reference", "Qty", "MPN"], ["U1", 1, "x" * 5000]]), "b.xlsx")


def test_s03_wide_sheets_stop_at_the_cell_cap(monkeypatch):
    monkeypatch.setattr("invscan.bom.MAX_CELLS", 500)
    rows = [["Reference", "Qty", "MPN"]] + [["R%d" % i, 1, "P%d" % i] for i in range(300)]
    with pytest.raises(BomError, match="(?i)cells|rows"):
        read_table(_xlsx(rows), "b.xlsx")


def test_the_400_line_limit_says_what_to_do():
    rows = "Qty,MPN\n" + "".join(f"1,PART{i}\n" for i in range(MAX_LINES + 1))
    with pytest.raises(BomError, match="(?i)split"):
        parse_bom(rows.encode(), "b.csv")


PatchInv = Inv


def test_b01_a_build_made_with_skipped_lines_remembers_them_and_never_says_complete():
    inv = PatchInv()
    r = create_build(inv, None, "Little Foot rev F", [
        {"part_id": 1, "qty": 1, "refs": ["U1"]},
        {"skip": True, "qty": 3, "refs": ["C1", "C2", "C3"], "value": "100nF"},
        {"skip": True, "qty": 1, "mpn": "ERA-8AHD150V"},
        {"qty": 2, "refs": ["R1", "R2"], "value": "10k"}])  # no part chosen: also left out
    assert r["incomplete"] == 3 and r["skipped"] == 3
    assert [x["name"] for x in r["skipped_lines"]] == ["100nF", "ERA-8AHD150V", "10k"]
    asm = r["id"]
    inv.bom = [bom_row(1, 1, "MCU", 1, 5)]
    s = build_status(inv, asm, 1)
    assert s["incomplete"] == 3 and len(s["skipped"]) == 3 and s["complete"] is False
    assert s["skipped"][0] == {"name": "100nF", "qty": 3.0, "refs": ["C1", "C2", "C3"]}
    assert "You have the parts" not in s["verdict"] and "3" in s["verdict"] and "left out" in s["verdict"]
    assert s["can_build"] == 5


def test_b01_old_builds_without_the_note_still_work_and_a_complete_build_says_so():
    inv = Inv(); inv.parts[50] = {"pk": 50, "name": "Old build", "description": "Build: Old build"}
    inv.bom = [bom_row(1, 1, "MCU", 1, 5)]
    s = build_status(inv, 50, 1)
    assert s["incomplete"] == 0 and s["skipped"] == [] and s["complete"] is True and "You have the parts" in s["verdict"]
    inv.parts[50]["notes"] = "SKIPPED: {not json"  # garbage never breaks the page
    assert build_status(inv, 50, 1)["incomplete"] == 0


def test_b01_the_list_of_builds_carries_the_incomplete_count():
    from invscan.bom import list_builds

    class L(PatchInv):
        def list(self, path, **q):
            if path == "part/" and q.get("assembly"):
                return [self.parts[k] for k in self.parts if self.parts[k].get("name") == "Little Foot rev F"]
            return super().list(path, **q)
    inv = L()
    r = create_build(inv, None, "Little Foot rev F", [{"part_id": 1, "qty": 1}, {"skip": True, "qty": 1, "value": "10k"}])
    inv.bom = [bom_row(1, 1, "MCU", 1, 5)]
    (row,) = list_builds(inv)
    assert row["incomplete"] == 1 and row["id"] == r["id"]


def test_s11_every_line_is_checked_before_anything_is_created():
    inv = PatchInv()
    for bad in ({"part_id": 1, "qty": "abc"}, {"part_id": 1}, {"part_id": 1, "qty": -2}, {"part_id": 1, "qty": float("nan")},
                {"part_id": 1, "qty": 1, "refs": "R1"}, "not a dict", {"part_id": "x", "qty": 1}):
        with pytest.raises(BomError):
            create_build(inv, None, "New build", [{"part_id": 3, "qty": 1}, bad])
        assert inv.posted == []  # no assembly, no part, nothing
    with pytest.raises(BomError, match="(?i)too many"):
        create_build(inv, None, "New build", [{"skip": True, "qty": 1}] * 2001)
    assert inv.posted == []
