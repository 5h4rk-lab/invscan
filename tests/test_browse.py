import pytest
from invscan.browse import compute_facets, natural_key
from invscan.categories import digikey_path, ensure_category_path
from tests.test_ingest import Fake

DK_CAP = {"Category": {"Name": "Capacitors", "ChildCategories": [{"Name": "Aluminum - Polymer Capacitors", "ChildCategories": []}]}}
DK_ZENER = {"Category": {"Name": "Discrete Semiconductor Products", "ChildCategories": [{"Name": "Diodes", "ChildCategories": [
    {"Name": "Zener", "ChildCategories": [{"Name": "Single Zener Diodes", "ChildCategories": []}]}]}]}}


def test_digikey_category_path():
    assert digikey_path(DK_CAP) == ["Capacitors", "Aluminum - Polymer Capacitors"]
    assert digikey_path(DK_ZENER) == ["Discrete Semiconductor Products", "Diodes", "Zener", "Single Zener Diodes"]
    assert digikey_path({"Category": {"Name": "Resistors"}}) == ["Resistors"]       # Mouser results are flat
    assert digikey_path({}) == [] and digikey_path(None) == []


def test_ensure_category_path_builds_the_tree_once():
    inv = Fake()
    leaf = ensure_category_path(inv, ["Capacitors", "Aluminum - Polymer Capacitors"])
    assert [c["name"] for c in inv.cats] == ["Capacitors", "Aluminum - Polymer Capacitors"]
    assert inv.cats[1]["parent"] == inv.cats[0]["pk"] and leaf == inv.cats[1]["pk"]
    assert ensure_category_path(inv, ["capacitors", "ALUMINUM - POLYMER CAPACITORS"]) == leaf      # same place, no duplicates
    assert len(inv.cats) == 2
    leaf2 = ensure_category_path(inv, ["Capacitors", "Ceramic Capacitors"])
    assert len(inv.cats) == 3 and leaf2 != leaf and inv.cats[2]["parent"] == inv.cats[0]["pk"]
    assert ensure_category_path(inv, ["Bad/Name"]) and "/" not in inv.cats[-1]["name"]              # '/' is the path separator
    assert ensure_category_path(inv, []) is None


def test_natural_sort_orders_numbers_like_a_person():
    assert sorted(["100 uF", "22 uF", "4.7 uF", "220 uF"], key=natural_key) == ["4.7 uF", "22 uF", "100 uF", "220 uF"]


ITEMS = [
    {"id": 1, "params": {"Capacitance": "220 µF", "Voltage": "16 V", "Package": "TH"}},
    {"id": 2, "params": {"Capacitance": "220 µF", "Voltage": "25 V", "Package": "SMD"}},
    {"id": 3, "params": {"Capacitance": "100 µF", "Voltage": "16 V", "Package": "SMD"}},
    {"id": 4, "params": {"Capacitance": "100 µF", "Voltage": "16 V", "Package": "SMD"}},
    {"id": 5, "params": {"Only": "on one part"}},
]


def test_facets_list_values_with_counts_and_skip_useless_ones():
    ids, facets = compute_facets(ITEMS, {})
    assert ids == [1, 2, 3, 4, 5]
    names = [f["name"] for f in facets]
    assert "Capacitance" in names and "Voltage" in names and "Only" not in names     # one value / rare: not useful
    cap = next(f for f in facets if f["name"] == "Capacitance")
    assert {v["value"]: v["count"] for v in cap["values"]} == {"220 µF": 2, "100 µF": 2}


def test_selecting_values_filters_and_keeps_other_options_visible():
    ids, facets = compute_facets(ITEMS, {"Voltage": ["16 V"]})
    assert ids == [1, 3, 4]
    volt = next(f for f in facets if f["name"] == "Voltage")
    # the facet you are filtering still shows the other voltages (so you can switch), counted without its own filter
    assert {v["value"]: v["count"] for v in volt["values"]} == {"16 V": 3, "25 V": 1}
    assert [v["value"] for v in volt["values"] if v["selected"]] == ["16 V"]
    pkg = next(f for f in facets if f["name"] == "Package")
    assert {v["value"]: v["count"] for v in pkg["values"]} == {"TH": 1, "SMD": 2}              # counted within the 16 V result
    ids2, _ = compute_facets(ITEMS, {"Voltage": ["16 V"], "Package": ["SMD"]})
    assert ids2 == [3, 4]
    ids3, _ = compute_facets(ITEMS, {"Voltage": ["16 V", "25 V"], "Package": ["SMD"]})        # values within a facet are OR
    assert ids3 == [2, 3, 4]


def test_natural_sort_handles_names_that_start_with_a_digit_or_a_letter():
    # numbers sort before words, numbers by value; mixing the two must not raise
    got = sorted(["Equipment", "4939", "LM317T", "3SMAJ5939B-TP", "100 uF"], key=natural_key)
    assert got == ["3SMAJ5939B-TP", "100 uF", "4939", "Equipment", "LM317T"]


def test_a_new_part_is_filed_in_its_digikey_category_not_unsorted():
    from invscan.ingest import ingest
    from invscan.parser import Scan

    class DK:
        ambiguous = []
        def lookup(self, mpn, sku=None, manufacturer=None):
            return {"ManufacturerProductNumber": mpn, "Manufacturer": {"Name": "Acme"}, "Description": {"ProductDescription": "x"},
                    "ProductVariations": [], "Parameters": [], **DK_CAP}

    inv = Fake()
    r = ingest(inv, Scan(mpn="C1", qty=1), 7, dk=DK(), description="cap")
    assert r.status == "created"
    assert [c["name"] for c in inv.cats] == ["Capacitors", "Aluminum - Polymer Capacitors"]     # no "Unsorted" created
    assert inv.parts[0]["category"] == inv.cats[1]["pk"]


def test_hand_added_part_with_no_supplier_match_goes_to_miscellaneous():
    from invscan.ingest import add_manual
    inv = Fake()
    r = add_manual(inv, None, "ThinkPad T60", "IBM laptop", 1, 7, None)
    assert r.status == "created"
    assert [c["name"] for c in inv.cats] == ["Miscellaneous"]            # not Unsorted
    assert inv.parts[0]["category"] == inv.cats[0]["pk"]


def test_hand_added_part_can_be_filed_where_you_choose():
    from invscan.ingest import add_manual
    inv = Fake()
    cat = ensure_category_path(inv, ["Equipment", "Laptops"])
    r = add_manual(inv, None, "ThinkPad T60", "IBM laptop", 1, 7, None, category=cat)
    assert r.status == "created" and inv.parts[0]["category"] == cat
    assert "Miscellaneous" not in [c["name"] for c in inv.cats]          # no needless category


def test_scanned_bags_that_cannot_be_sorted_yet_stay_in_unsorted_for_a_retry():
    from invscan.ingest import ingest
    from invscan.parser import Scan
    inv = Fake()
    ingest(inv, Scan(mpn="X1", vendor="digikey", sales_order="1", load_id="2", qty=1), 7)   # DigiKey gave no data
    assert [c["name"] for c in inv.cats] == ["Unsorted"]


def test_new_part_request_accepts_a_category():
    from invscan.server import NewPartIn
    assert NewPartIn(name="x", qty=1, category=5).category == 5
    assert NewPartIn(name="x", qty=1).category is None


def _scan(order):
    from invscan.parser import Scan
    return Scan(mpn="WIDGET-1", vendor="digikey", sales_order=order, load_id=order + "1", qty=5)


def test_a_second_bag_of_the_same_part_reports_where_you_already_keep_it():
    from invscan.ingest import ingest
    inv = Fake()
    first = ingest(inv, _scan("100"), 5)
    assert first.status == "created" and first.others == []                    # nothing elsewhere yet
    inv.stock[0]["location_detail"] = {"pathstring": "Cabinet A/Drawer 3/Bin 2"}
    second = ingest(inv, _scan("200"), 9)
    assert second.status == "created" and not second.new_part
    assert len(second.others) == 1
    o = second.others[0]
    assert o["path"] == "Cabinet A/Drawer 3/Bin 2" and o["qty"] == 5 and o["stock_id"] == inv.stock[0]["pk"]


def test_other_parts_are_not_reported():
    from invscan.ingest import ingest
    from invscan.parser import Scan
    inv = Fake()
    ingest(inv, _scan("100"), 5)
    r = ingest(inv, Scan(mpn="OTHER-9", vendor="digikey", sales_order="300", load_id="301", qty=1), 9)
    assert r.others == []


def test_damaged_label_entry_keeps_lot_and_date_code_in_the_notes():
    from invscan.ingest import add_manual
    inv = Fake()
    r = add_manual(inv, None, "WIDGET-9", "", 1, 7, None, lot_code="2408_REV5", date_code="2408")
    assert r.status == "created"
    n = inv.stock[0]["notes"]
    assert "lot 2408_REV5" in n and "date code 2408" in n


def test_new_part_request_takes_lot_and_date_code():
    from invscan.server import NewPartIn
    m = NewPartIn(name="x", qty=1, lot_code="L1", date_code="2408")
    assert (m.lot_code, m.date_code) == ("L1", "2408")


def test_enrichment_replaces_the_placeholder_description_but_keeps_one_you_typed():
    from invscan.enrich import enrich_part

    class Inv(Fake):
        def __init__(self, desc):
            super().__init__(); self.desc, self.patches = desc, []
        def get(self, path, **_):
            return {"description": self.desc, "keywords": "x", "link": "http://l", "image": "i", "category_name": "Equipment"}
        def patch(self, path, **b):
            self.patches.append(b)
    prod = {"ManufacturerProductNumber": "M1", "Manufacturer": {"Name": "Acme"}, "Description": {"ProductDescription": "EVAL BOARD"},
            "ProductVariations": [], "Parameters": []}
    for placeholder in ("Added by hand", "Imported from DigiKey scan", "Imported from Mouser scan", ""):
        inv = Inv(placeholder)
        enrich_part(inv, 1, prod)
        assert any(b.get("description") == "EVAL BOARD" for b in inv.patches), placeholder
    inv = Inv("My own words")
    enrich_part(inv, 1, prod)
    assert not any("description" in b for b in inv.patches)


class BrowseInv:
    """A few parts with specs, shaped like InvenTree's answers."""

    def __init__(self, n=14):
        self.parts = [{"pk": i, "name": f"R{i}", "description": "res", "thumbnail": None, "total_in_stock": i, "category_name": "Resistors",
                       "category": 5, "creation_date": "2026-11-01"} for i in range(1, n + 1)]
        self.params = []
        for i in range(1, n + 1):  # 14 distinct resistances, 2 tolerances, one spec only some parts have
            self.params += [{"template": 1, "model_id": i, "data": f"{i * 10} Ohms"}, {"template": 2, "model_id": i, "data": "1%" if i % 2 else "5%"}]
            if i < 3:
                self.params.append({"template": 3, "model_id": i, "data": "AEC-Q200"})

    def list(self, path, **q):
        return [{"pk": 1, "name": "Resistance"}, {"pk": 2, "name": "Tolerance"}, {"pk": 3, "name": "Qualification"}]

    def get(self, path, **q):
        if path == "parameter/":
            return {"results": self.params, "next": None}
        return {"results": self.parts}


def test_wide_browse_lists_every_value_and_gives_the_table_its_columns():
    from invscan.browse import browse, invalidate
    invalidate()
    narrow = browse(BrowseInv(), 5, "", "", {})
    assert len(next(f for f in narrow["facets"] if f["name"] == "Resistance")["values"]) == 12  # a phone sheet shows 12
    invalidate()
    wide = browse(BrowseInv(), 5, "", "", {}, wide=True)
    assert len(next(f for f in wide["facets"] if f["name"] == "Resistance")["values"]) == 14  # the panel scrolls, so it gets them all
    assert wide["columns"][:2] == ["Resistance", "Tolerance"]  # the specs most parts have come first
    row = next(p for p in wide["parts"] if p["id"] == 1)
    assert row["cols"]["Resistance"] == "10 Ohms" and row["cols"]["Tolerance"] == "1%"
    assert next(p for p in wide["parts"] if p["id"] == 9)["cols"].get("Qualification", "") == ""  # missing spec: empty cell


# ---- search fixes from the Dev tester (D-01 .. D-06) ----

class SearchInv:
    """InvenTree-shaped answers for /api/find and /api/peek: template part 1 has no stock itself, its variants do."""
    url = "https://inventree.example.test"

    def __init__(self):
        self.parts = [
            {"pk": 1, "name": "LRS-350", "description": "power supply", "is_template": True, "category": 5, "category_name": "PSU", "total_in_stock": 0},
            {"pk": 2, "name": "LRS-350 24V", "description": "", "variant_of": 1, "category": 5, "category_name": "PSU", "total_in_stock": 0},
            {"pk": 3, "name": "LRS-350 12V", "description": "", "variant_of": 1, "category": 5, "category_name": "PSU", "total_in_stock": 0},
            {"pk": 4, "name": "RC0603FR-0710KL", "description": "RES 10K OHM 1% 1/10W 0603", "category": 6, "category_name": "R", "total_in_stock": 0},
            {"pk": 5, "name": "CL10B104KB8NNNC", "description": "CAP CER 0.1UF 50V X7R 0603", "category": 7, "category_name": "C", "total_in_stock": 0},
        ]
        self.stock = [{"pk": 10, "part": 2, "quantity": 3, "location": 1, "location_detail": {"pathstring": "Shelf"}},
                      {"pk": 11, "part": 3, "quantity": 2, "location": 1, "location_detail": {"pathstring": "Shelf"}},
                      {"pk": 12, "part": 4, "quantity": 100, "location": 1, "location_detail": {"pathstring": "Shelf"}}]
        self.searches = []

    def _stock_for(self, q):
        ids = {q["part"]}
        if q.get("include_variants"):
            ids |= {p["pk"] for p in self.parts if p.get("variant_of") == q["part"]}
        return [s for s in self.stock if s["part"] in ids]

    def list(self, path, **q):
        if path == "stock/":
            if "part" in q:
                return self._stock_for(q)
            return []
        if path == "part/":
            self.searches.append(q.get("search"))
            s = (q.get("search") or "").lower()
            return [p for p in self.parts if s in (p["name"] + " " + p["description"]).lower()][: q.get("limit", 100)]
        if path == "stock/location/":
            return []
        return []

    def get(self, path, **q):
        if path.startswith("part/") and path.endswith("/") and path.count("/") == 2:
            return next(p for p in self.parts if p["pk"] == int(path.split("/")[1]))
        return {"results": []}


@pytest.fixture
def search_app(monkeypatch):
    from fastapi.testclient import TestClient
    from invscan import server
    inv = SearchInv()
    monkeypatch.setattr(server, "inv", lambda: inv)
    monkeypatch.setenv("SCAN_PIN", "4321")
    c = TestClient(server.app)
    c.headers["x-pin"] = "4321"
    return c, inv


def test_d02_find_counts_the_stock_of_a_template_parts_variants(search_app):
    c, inv = search_app
    r = c.get("/api/find", params={"q": "LRS-350", "meta": 1}).json()["results"]
    tpl = next(p for p in r if p["id"] == 1)
    assert tpl["total"] == 5 and len(tpl["where"]) == 2          # was 0 and no places
    assert next(p for p in r if p["id"] == 2)["total"] == 3


def test_d01_peek_stock_is_fresh_and_never_cached(search_app):
    c, inv = search_app
    first = c.get("/api/peek/part/4")
    assert first.json()["total"] == 100 and "no-store" in first.headers["cache-control"]
    inv.stock[2]["quantity"] = 40                                 # someone used 60 resistors
    assert c.get("/api/peek/part/4").json()["total"] == 40
    assert c.get("/api/peek/part/1").json()["total"] == 5         # template: its variants count
    assert "no-store" in c.get("/api/find", params={"q": "LRS"}).headers["cache-control"]


def test_d01_peek_total_counts_more_than_the_20_places_it_lists(search_app):
    c, inv = search_app
    inv.stock += [{"pk": 100 + i, "part": 4, "quantity": 1, "location": 1, "location_detail": {"pathstring": "Shelf"}} for i in range(30)]
    d = c.get("/api/peek/part/4").json()
    assert d["total"] == 130 and len(d["where"]) == 20


import pytest
from invscan.browse import expand_query, parse_value, value_key


@pytest.mark.parametrize("a,b", [("10k", "10K"), ("10k", "10 kohm"), ("10k", "10kΩ"), ("10k", "10 kOhms"),
                                 ("100nF", "0.1uF"), ("100n", "100nF"), ("100nF", "0.1 µF"), ("0.1uF", "100n")])
def test_d03_unit_spellings_expand_to_a_shared_search_term(a, b):
    ea = {x.lower() for x in expand_query(a)}
    eb = {x.lower() for x in expand_query(b)}
    assert ea & eb, (a, b, ea, eb)


def test_d03_expansion_is_small_and_keeps_the_original_first():
    for q in ("10k", "100nF", "4.7k", "1M", "LRS-350", "10 kohm", "0603", "", "  "):
        out = expand_query(q)
        assert len(out) <= 6 and (not q.strip() or out[0] == q.strip())
    assert expand_query("LRS-350") == ["LRS-350"]                 # not a value: untouched
    assert expand_query("0603") == ["0603"] and expand_query("10") == ["10"]


def test_d03_find_returns_a_10k_resistor_for_every_spelling(search_app):
    c, inv = search_app
    for q in ("10k", "10K", "10 kohm", "10kΩ", "10k ohm"):
        ids = [p["id"] for p in c.get("/api/find", params={"q": q}).json()]
        assert 4 in ids, q
    for q in ("100nF", "0.1uF", "100n", "0.1 µF"):
        assert 5 in [p["id"] for p in c.get("/api/find", params={"q": q}).json()], q


def test_d05_values_sort_by_number_with_units():
    vals = ["10 kOhms", "1 MOhms", "100 Ohms", "1 kOhms", "4.7 kOhms", "220 Ohms"]
    assert sorted(vals, key=value_key) == ["100 Ohms", "220 Ohms", "1 kOhms", "4.7 kOhms", "10 kOhms", "1 MOhms"]
    caps = ["1 µF", "100 nF", "0.1 µF", "10 pF", "4.7 µF", "1000 pF", "1 nF"]
    assert sorted(caps, key=value_key) == ["10 pF", "1 nF", "1000 pF", "0.1 µF", "100 nF", "1 µF", "4.7 µF"]
    assert parse_value("100nF") == parse_value("0.1uF") == pytest.approx(1e-7)
    assert parse_value("16 V") == 16 and parse_value("±1%") == 1 and parse_value("1/4W") == 0.25
    assert parse_value("10k") == 10_000 and parse_value("1M") == 1_000_000 and parse_value("100 mA") == pytest.approx(0.1)
    assert parse_value("SMD") is None and parse_value("") is None
    assert sorted(["SMD", "10 V", "5 V"], key=value_key) == ["5 V", "10 V", "SMD"]      # words last, numbers first


class UnitInv(BrowseInv):
    def __init__(self):
        super().__init__(0)
        vals = ["10 kOhms", "1 kOhms", "1 MOhms", "100 Ohms", "4.7 kOhms"]
        stocks = [5, 0, 7, 0, 2]
        self.parts = [{"pk": i + 1, "name": f"R{i + 1}", "description": "", "thumbnail": None, "total_in_stock": stocks[i], "category_name": "R",
                       "category": 5, "creation_date": "2026-11-01"} for i in range(5)]
        self.params = [{"template": 1, "model_id": i + 1, "data": v} for i, v in enumerate(vals)]
        self.params += [{"template": 2, "model_id": i + 1, "data": "1%" if i < 3 else "5%"} for i in range(5)]


def test_d05_browse_sorts_a_spec_by_value_either_way():
    from invscan.browse import browse, invalidate
    invalidate()
    up = browse(UnitInv(), 5, "", "spec:Resistance", {})
    assert [r["cols"]["Resistance"] for r in up["parts"]] == ["100 Ohms", "1 kOhms", "4.7 kOhms", "10 kOhms", "1 MOhms"]
    down = browse(UnitInv(), 5, "", "-spec:Resistance", {})
    assert [r["cols"]["Resistance"] for r in down["parts"]][0] == "1 MOhms"
    assert up["parts"][0]["num"]["Resistance"] == 100               # the page can sort its table by this too
    vals = [v["value"] for v in next(f for f in up["facets"] if f["name"] == "Resistance")["values"]]
    assert vals == ["100 Ohms", "1 kOhms", "4.7 kOhms", "10 kOhms", "1 MOhms"]   # same count: ordered by value, not text


def test_d06_filter_counts_follow_the_in_stock_switch():
    from invscan.browse import browse, invalidate
    invalidate()
    allp = browse(UnitInv(), 5, "", "", {}, in_stock=False)
    tol = {v["value"]: v["count"] for v in next(f for f in allp["facets"] if f["name"] == "Tolerance")["values"]}
    assert tol == {"1%": 3, "5%": 2} and allp["total"] == 5
    stocked = browse(UnitInv(), 5, "", "", {}, in_stock=True)
    tol = {v["value"]: v["count"] for v in next(f for f in stocked["facets"] if f["name"] == "Tolerance")["values"]}
    assert tol == {"1%": 2, "5%": 1} and stocked["total"] == 3       # counts only what the table will show
    res = {v["value"]: v["count"] for v in next(f for f in stocked["facets"] if f["name"] == "Resistance")["values"]}
    assert "1 kOhms" not in res and res["10 kOhms"] == 1


def test_d02_browse_counts_variant_stock_on_a_template():
    from invscan.browse import browse, invalidate
    invalidate()

    class Inv(UnitInv):
        def __init__(self):
            super().__init__()
            self.parts.append({"pk": 20, "name": "TPL", "description": "", "is_template": True, "total_in_stock": 0, "category": 5, "category_name": "R", "creation_date": ""})
            self.parts.append({"pk": 21, "name": "TPL a", "description": "", "variant_of": 20, "total_in_stock": 4, "category": 5, "category_name": "R", "creation_date": ""})
    r = browse(Inv(), 5, "", "stock", {})
    assert next(p for p in r["parts"] if p["id"] == 20)["total"] == 4
    assert next(p for p in browse(Inv(), 5, "", "", {}, in_stock=True)["parts"] if p["id"] == 20)
