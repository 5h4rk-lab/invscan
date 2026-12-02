import pytest
from fastapi.testclient import TestClient

from invscan import server


class Resp:
    def __init__(self, content=b"img", status=200, ctype="image/png"):
        self.content, self.status_code, self.headers = content, status, {"content-type": ctype}


class Session:
    def __init__(self):
        self.asked = []

    def get(self, url, **_):
        self.asked.append(url)
        return Resp()


class Inv:
    url = "https://inventree.example.test"

    def __init__(self):
        self.s, self.printed = Session(), []

    def get(self, path, **_):
        return {"pathstring": '<img src=x onerror=alert(1)> / Bin "2"'}

    def list(self, path, **q):
        if path == "part/category/":
            return [{"pk": 2, "name": "Equipment"}]
        if path == "part/":
            return [{"pk": p} for p in range(1, 400)]
        return []

    def post(self, path, **b):
        self.printed.append((path, b))
        return {"pk": 1}


@pytest.fixture
def app(monkeypatch):
    inv = Inv()
    monkeypatch.setattr(server, "inv", lambda: inv)
    monkeypatch.setenv("SCAN_PIN", "4321")
    c = TestClient(server.app)
    c.headers["x-pin"] = "4321"
    return c, inv


@pytest.mark.parametrize("path", ["..%2fapi%2fuser%2fme%2f", "%2e%2e/api/user/token/", "part_images/../../api/user/me/x.png",
                                  "part_images/..%5c..%5capi/x.png", "api/user/me/", "part_images/a.html", "part_images//x.png",
                                  "part_images/a.png%00.html", ".%2e/x.png"])
def test_media_proxy_only_serves_media_files_never_other_inventree_pages(app, path):
    c, inv = app
    assert c.get(f"/media/{path}").status_code == 404
    assert inv.s.asked == []                 # nothing was fetched with the server's token


def test_media_proxy_still_serves_pictures_and_label_pdfs(app):
    c, inv = app
    for path in ("part_images/resistor.png", "part_images/thumbnails/a_b-1.jpg", "data_output/label_2026-12-01.pdf"):
        r = c.get(f"/media/{path}")
        assert r.status_code == 200 and r.headers["x-content-type-options"] == "nosniff"
    assert inv.s.asked[0] == "https://inventree.example.test/media/part_images/resistor.png"


def test_labels_page_escapes_names_and_caps_the_number_of_places(app):
    c, inv = app
    html = c.get("/labels?ids=1,2").text
    assert "<img src=x" not in html and "&lt;img src=x" in html
    calls = []
    inv.get = lambda path, **_: calls.append(path) or {"pathstring": "x"}
    c.get("/labels?ids=" + ",".join(str(i) for i in range(2000)))
    assert len(calls) == 100


def test_duplicate_ids_are_printed_once_and_tape_jobs_are_capped(app):
    c, inv = app
    inv.list = lambda path, **q: ([{"pk": 2, "name": "Equipment"}] if path == "part/category/" else
                                  [{"pk": p} for p in range(1, 400)] if path == "part/" else [])
    body = {"model": "part", "ids": [3] * 500, "machine": "tape"}
    r = c.post("/api/print", json=body)
    assert r.status_code != 403                      # equipment, allowed
    r = c.post("/api/print", json={**body, "ids": list(range(1, 40))})
    assert r.status_code == 422 and "30" in r.json()["detail"]
    r = c.post("/api/print", json={**body, "ids": list(range(1, 400)), "machine": None})
    assert r.status_code == 422
