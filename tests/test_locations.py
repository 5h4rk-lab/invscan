from invscan.locations import location_contents, parse_label


class Inv:
    def get(self, path, **_):
        if path.endswith("/18/"):
            return {"pk": 18, "name": "Room 127", "pathstring": "Room 127", "parent": None}
        return {"pk": 19, "name": "Cabinet #3", "pathstring": "Room 127/Cabinet #3", "parent": 18}

    def list(self, path, **q):
        if path == "stock/":
            assert q["location"] == 19 and q["cascade"] == "true" and q["in_stock"] == "true"  # the whole cabinet, drawers included
            d = lambda n: {"name": n, "description": n + " desc", "thumbnail": None}
            return [
                {"pk": 1, "part": 7, "quantity": 5, "location": 20, "notes": "", "part_detail": d("MC9S08"), "location_detail": {"pathstring": "Room 127/Cabinet #3/Drawer 1"}},
                {"pk": 2, "part": 7, "quantity": 3, "location": 19, "notes": "NOTE: loose in the front\n", "part_detail": d("MC9S08"), "location_detail": {"pathstring": "Room 127/Cabinet #3"}},
                {"pk": 3, "part": 4, "quantity": 25, "location": 20, "notes": "", "part_detail": d("ERA-8AHD150V"), "location_detail": {"pathstring": "Room 127/Cabinet #3/Drawer 1"}},
                {"pk": 4, "part": 9, "quantity": 0, "location": 20, "notes": "", "part_detail": d("EMPTY"), "location_detail": {"pathstring": "x"}},
            ]
        return [{"pk": 20, "name": "Drawer 1", "pathstring": "Room 127/Cabinet #3/Drawer 1", "items": 2, "sublocations": 0}]


def test_contents_group_lines_by_part_and_include_sublocations():
    d = location_contents(Inv(), 19)
    assert [p["name"] for p in d["parts"]] == ["ERA-8AHD150V", "MC9S08"]  # no zero-quantity lines, sorted by name
    mc = d["parts"][1]
    assert mc["total"] == 8 and [l["here"] for l in mc["lines"]] == [False, True] and mc["lines"][1]["note"] == "loose in the front"
    assert d["lines"] == 3 and d["ancestors"] == [{"id": 18, "name": "Room 127"}]
    assert d["children"] == [{"id": 20, "name": "Drawer 1", "path": "Room 127/Cabinet #3/Drawer 1", "items": 2, "places": 0}]


def test_every_form_of_a_place_label_is_understood():
    assert parse_label("INVSCAN:LOC:21") == 21 and parse_label("INV-SL21") == 21  # printed before, still scan
    assert parse_label("https://invscan-eight.vercel.app/#loc/21") == 21  # the QR on the new cabinet labels
    assert parse_label("http://192.168.0.5:8800/#loc/7 ") == 7
    assert parse_label("https://example.com/#part/21") is None and parse_label("hello") is None


import pytest

from invscan.locations import add_room, ensure_path


class Tree:
    """A tiny stock-location tree: a top-level "127" (with a cabinet and maybe loose stock) next to a real "Room 127"."""
    def __init__(self, loose_stock=False, patch_works=True, transfer_works=True):
        self.locs = {1: {"pk": 1, "name": "127", "parent": None, "pathstring": "127"},
                     2: {"pk": 2, "name": "Cabinet A", "parent": 1, "pathstring": "127/Cabinet A"},
                     3: {"pk": 3, "name": "Room 127", "parent": None, "pathstring": "Room 127"}}
        self.stock = [{"pk": 50, "location": 1, "quantity": 7}] if loose_stock else []
        self.patch_works, self.transfer_works, self.deleted = patch_works, transfer_works, []

    def get(self, path, **_):
        return dict(self.locs[int(path.strip("/").split("/")[-1])])

    def list(self, path, **q):
        if path == "stock/":
            return [s for s in self.stock if s["location"] == q["location"]]
        rows = list(self.locs.values())
        if "parent" in q:
            rows = [l for l in rows if l["parent"] == q["parent"]]
        if "search" in q:
            rows = [l for l in rows if q["search"].lower() in l["name"].lower()]
        return rows

    def patch(self, path, **b):
        if not self.patch_works:
            return {}
        self.locs[int(path.strip("/").split("/")[-1])].update(b)
        return {}

    def post(self, path, **b):
        if path == "stock/transfer/":
            if not self.transfer_works:
                raise RuntimeError("POST stock/transfer/ -> 400")
            for it in b["items"]:
                next(s for s in self.stock if s["pk"] == it["pk"])["location"] = b["location"]
            return {}
        raise AssertionError(path)

    def _req(self, method, path, **kw):
        assert method == "DELETE"
        self.deleted.append(int(path.strip("/").split("/")[-1]))


def test_add_room_merges_an_empty_duplicate_and_deletes_it():
    t = Tree()
    add_room(t, 2, "Room 127")
    assert t.locs[2]["parent"] == 3 and t.deleted == [1]


def test_add_room_moves_loose_stock_before_deleting_the_duplicate():
    t = Tree(loose_stock=True)
    add_room(t, 2, "Room 127")
    assert t.stock[0]["location"] == 3 and t.deleted == [1]        # the stock followed the room, then the empty copy went


def test_add_room_never_deletes_a_duplicate_that_still_holds_stock():
    t = Tree(loose_stock=True, transfer_works=False)
    with pytest.raises(ValueError):
        add_room(t, 2, "Room 127")
    assert t.deleted == [] and t.stock[0]["location"] == 1


def test_add_room_never_deletes_a_duplicate_with_children_it_did_not_move():
    t = Tree(patch_works=False)
    try:
        add_room(t, 2, "Room 127")
    except ValueError:
        pass
    assert t.deleted == []


def test_paths_are_capped():
    class Never:
        def list(self, *a, **k): raise AssertionError("must refuse before touching InvenTree")
    for bad in ("/".join(["x"] * 7), "a" * 101, "/".join(["abcdefghij" * 3] * 6) + "/" + "z" * 30, "a/" + "b" * 200):
        with pytest.raises(ValueError):
            ensure_path(Never(), bad)
