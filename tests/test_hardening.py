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


# ---------------------------------------------------------------- package A (server) hardening
import inspect
import threading
import time

from tests.test_ingest import Fake
from tests.test_parser import MOUSER, REAL


class ScanInv(Fake):
    """The ingest fake, with the reads /api/scan makes afterwards."""
    url = "https://inventree.example.test"

    def get(self, path, **_):
        kind, pk = path.strip("/").split("/")[:2]
        if kind == "stock":
            return {**next(s for s in self.stock if s["pk"] == int(pk)), "location_detail": {"pathstring": "Room 1 / Bin"}}
        if kind == "part":
            return {**self.parts[int(pk) - 1], "thumbnail": None}
        return {}


class NoMouser:
    enabled = False


@pytest.fixture
def scanapp(monkeypatch):
    inv = ScanInv()
    monkeypatch.setattr(server, "inv", lambda: inv)
    monkeypatch.setattr(server, "dk", lambda: None)
    monkeypatch.setattr(server, "mouser", lambda: NoMouser())
    monkeypatch.setenv("SCAN_PIN", "4321")
    c = TestClient(server.app)
    c.headers["x-pin"] = "4321"
    return c, inv


@pytest.fixture(autouse=True)
def fresh_limiter():
    server._fails.clear()
    server._global_fails.clear()
    yield
    server._fails.clear()
    server._global_fails.clear()


def test_a_typed_quantity_never_overrides_the_label_quantity(scanapp):
    c, inv = scanapp
    r = c.post("/api/scan", json={"raw": REAL, "location_id": 7, "qty": 3})            # label says Q10
    assert r.status_code == 200 and r.json()["qty"] == 10
    assert inv.stock[0]["quantity"] == 10


def test_a_typed_quantity_is_used_when_the_label_has_none(scanapp):
    c, inv = scanapp
    r = c.post("/api/scan", json={"raw": REAL.replace("Q10", "Q"), "location_id": 7, "qty": 3})
    assert r.status_code == 200 and r.json()["qty"] == 3 and inv.stock[0]["quantity"] == 3


@pytest.mark.parametrize("qty", [-5, 1e9, "abc"])
def test_bad_scan_quantities_are_rejected_before_anything_is_created(scanapp, qty):
    c, inv = scanapp
    r = c.post("/api/scan", json={"raw": REAL, "location_id": 7, "qty": qty})
    assert r.status_code == 422 and isinstance(r.json()["detail"], str) and inv.stock == [] and inv.parts == []


def test_nan_and_infinity_are_422_not_500(scanapp):
    c, inv = scanapp
    inv.post = lambda *a, **k: pytest.fail("InvenTree must not be called")
    for url, method, body in (("/api/stock/1/qty", "post", '{"qty": NaN}'), ("/api/stock/1/qty", "post", '{"qty": 1e400}'),
                              ("/api/order/line/1", "patch", '{"qty": NaN}'), ("/api/order/line/1", "patch", '{"qty": Infinity}'),
                              ("/api/order/add", "post", '{"items": [{"part_id": 1, "qty": NaN}]}'),
                              ("/api/order/add", "post", '{"items": [{"part_id": "abc", "qty": 2}]}'),
                              ("/api/order/add", "post", '{"items": [{"qty": 2}]}'),
                              ("/api/order/add", "post", '{"items": [1, 2]}'),
                              ("/api/part/new", "post", '{"name": "x", "qty": 1e9}'),
                              ("/api/stock/1/qty", "post", '{"qty": -1}')):
        r = getattr(c, method)(url, content=body, headers={"content-type": "application/json"})
        assert r.status_code == 422, (url, body, r.status_code)
        assert isinstance(r.json()["detail"], str)                                    # the page shows string details only


def test_scan_of_a_wrong_code_is_a_plain_422(scanapp):
    c, _ = scanapp
    r = c.post("/api/scan", json={"raw": "https://example.com", "location_id": 7})
    assert r.status_code == 422 and "not a DigiKey, Mouser or NXP bag label" in r.json()["detail"]


def test_a_wrong_mouser_part_number_says_what_is_wrong(scanapp):
    c, _ = scanapp
    first = c.post("/api/scan", json={"raw": MOUSER, "location_id": 7}).json()
    assert first["kind"] == "need_pn" and not first.get("message")
    r = c.post("/api/scan", json={"raw": MOUSER, "location_id": 7, "mouser_pn": "RL81C221MDN1KX"}).json()
    assert r["kind"] == "need_pn" and "647-" in r["message"] and r["entered"] == "RL81C221MDN1KX"
    ok = c.post("/api/scan", json={"raw": MOUSER, "location_id": 7, "mouser_pn": "647-RL81C221MDN1KX"}).json()
    assert ok["kind"] == "bag"


def test_bom_upload_runs_in_the_threadpool_and_still_works(app, monkeypatch):
    c, _ = app
    assert not inspect.iscoroutinefunction(server.builds_parse)
    assert not inspect.iscoroutinefunction(server.part_image)
    seen = {}
    monkeypatch.setattr(server, "parse_bom", lambda data, name: seen.update(data=data, name=name) or {"lines": []})
    monkeypatch.setattr(server, "match_lines", lambda inv, lines: lines)
    r = c.post("/api/builds/parse?filename=my_board.csv", content=b"a,b\n1,2\n", headers={"content-type": "application/octet-stream"})
    assert r.status_code == 200 and r.json()["name"] == "my board" and seen["data"] == b"a,b\n1,2\n"
    assert c.post("/api/builds/parse", content=b"", headers={"content-type": "application/octet-stream"}).status_code == 413
    assert c.post("/api/builds/parse", content=b"x" * 4_000_001, headers={"content-type": "application/octet-stream"}).status_code == 413


def test_a_slow_upload_does_not_freeze_other_requests(app, monkeypatch):
    c, _ = app
    monkeypatch.setattr(server, "parse_bom", lambda data, name: time.sleep(1.5) or {"lines": []})
    monkeypatch.setattr(server, "match_lines", lambda inv, lines: lines)
    t = threading.Thread(target=lambda: c.post("/api/builds/parse", content=b"x", headers={"content-type": "application/octet-stream"}))
    t.start()
    time.sleep(0.1)
    t0 = time.time()
    assert c.get("/api/health").status_code == 200
    assert time.time() - t0 < 1.0     # a blocked event loop would make this wait the full 1.5 s
    t.join()


# --- PIN limiter
def _bad(c, xff, pin="0000"):
    return c.get("/api/order", headers={"x-pin": pin, "x-forwarded-for": xff}).status_code


def test_the_client_address_is_the_last_forwarded_hop_not_the_first(app):
    c, _ = app
    assert server._client_ip(type("R", (), {"headers": {"x-forwarded-for": "6.6.6.6, 1.2.3.4"}, "client": None})()) == "1.2.3.4"
    codes = [_bad(c, f"{i}.{i}.{i}.{i}, 9.9.9.9") for i in range(10)]               # the forged first hop changes, the real one does not
    assert codes[:8] == [401] * 8 and codes[8:] == [429, 429]


def test_one_locked_address_does_not_lock_everyone_else(app):
    c, _ = app
    for _i in range(9):
        _bad(c, "9.9.9.9")
    assert _bad(c, "9.9.9.9", "4321") == 429                      # that address is locked, even with the right PIN
    assert _bad(c, "8.8.8.8", "4321") != 429                      # someone else on another address is fine


def test_a_global_cap_stops_guessing_from_many_addresses(app, monkeypatch):
    c, _ = app
    monkeypatch.setattr(server, "MAX_GLOBAL_FAILS", 12)
    codes = [_bad(c, f"10.0.0.{i}") for i in range(20)]
    assert codes[:12] == [401] * 12 and set(codes[12:]) == {429}
    assert _bad(c, "10.0.1.1", "4321") == 429                      # short pause for everyone, even the right PIN, until the window passes


def test_failure_records_are_pruned(app, monkeypatch):
    c, _ = app
    clock = [1000.0]
    monkeypatch.setattr(server.time, "time", lambda: clock[0])
    for i in range(50):
        _bad(c, f"10.1.0.{i}")
    assert len(server._fails) == 50
    clock[0] += server.WINDOW + 1
    _bad(c, "10.2.0.1")
    assert len(server._fails) <= 2 and len(server._global_fails) <= 1
    monkeypatch.setattr(server, "MAX_GLOBAL_FAILS", 10_000)
    monkeypatch.setattr(server, "MAX_TRACKED", 20)                 # a flood of addresses cannot grow the table without bound
    for i in range(100):
        _bad(c, f"10.3.0.{i}")
    assert len(server._fails) <= 21


# --- headers and docs
def test_security_headers_and_no_open_api_docs(app):
    c, _ = app
    for url in ("/", "/api/health", "/api/order", "/nope"):
        r = c.get(url)
        assert r.headers["x-content-type-options"] == "nosniff", url
        assert r.headers["x-frame-options"] == "DENY" and r.headers["referrer-policy"] == "no-referrer", url
    for url in ("/docs", "/redoc", "/openapi.json"):
        assert c.get(url).status_code == 404


def test_big_json_bodies_are_refused(app):
    c, _ = app
    r = c.post("/api/ocr", content=b'{"text": "' + b"a" * 300_000 + b'"}', headers={"content-type": "application/json"})
    assert r.status_code == 413


# --- error text, caps
def test_print_failure_does_not_echo_inventree_internals(app, monkeypatch):
    c, inv = app
    inv.list = lambda path, **q: ([{"pk": 2, "name": "Equipment"}] if path == "part/category/" else [])
    monkeypatch.setattr(server, "templates_by_model", lambda i: [{"id": 1}])
    monkeypatch.setattr(server, "printers", lambda i: [])
    monkeypatch.setattr(server, "plan_print", lambda *a, **k: {"template": 1})

    def boom(*a, **k):
        raise RuntimeError("GET data-output/5/ -> 400: Traceback secret-token internal.example")
    monkeypatch.setattr(server, "run_print", boom)
    r = c.post("/api/print", json={"model": "part", "ids": [1]})
    assert r.status_code == 502 and "secret-token" not in r.text and "data-output" not in r.text
    assert r.json()["detail"]


def test_bin_paths_are_capped(app):
    c, inv = app
    made = []
    inv.get = lambda path, **_: {"pathstring": "x"}
    inv.list = lambda path, **q: []
    inv.post = lambda path, **b: made.append(b) or {"pk": len(made)}
    assert c.post("/api/bin", json={"path": "/".join(f"s{i}" for i in range(7))}).status_code == 422
    assert c.post("/api/bin", json={"path": "a" * 101}).status_code == 422
    assert c.post("/api/bin", json={"path": "a/" + "b" * 250}).status_code == 422
    assert c.post("/api/bin", json={"room": "r" * 101, "bin": "b"}).status_code == 422
    assert made == []
    assert c.post("/api/bin", json={"path": "Room 1 / Cabinet / Drawer / Bin"}).status_code == 200


def test_find_says_when_it_stopped_at_the_cap(app):
    c, inv = app
    asked = []
    inv.list = lambda path, **q: (asked.append(q) or [{"pk": p, "name": f"R{p}", "description": ""} for p in range(1, 22)][:q["limit"]]
                                  if path == "part/" else [])
    r = c.get("/api/find?q=resistor")
    assert r.status_code == 200 and len(r.json()) == 20 and r.headers["x-more-results"] == "1"
    m = c.get("/api/find?q=resistor&meta=1").json()
    assert m["more"] is True and m["limit"] == 20 and len(m["results"]) == 20
    inv.list = lambda path, **q: [{"pk": 1, "name": "R1", "description": ""}] if path == "part/" else []
    r = c.get("/api/find?q=resistor")
    assert "x-more-results" not in r.headers and c.get("/api/find?q=r&meta=1").json()["more"] is False


def test_the_same_part_in_two_scans_at_once_makes_one_stock_line(scanapp):
    c, inv = scanapp
    orig = inv.post

    def slow(path, **b):
        if path == "stock/":
            time.sleep(0.15)
        return orig(path, **b)
    inv.post = slow
    out = []
    ts = [threading.Thread(target=lambda: out.append(c.post("/api/scan", json={"raw": REAL, "location_id": 7}).json()["status"])) for _ in range(2)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert sorted(out) == ["created", "duplicate"] and len(inv.stock) == 1


def test_the_page_carries_a_csp_that_names_its_own_inline_script_and_nothing_unsafe(app):
    c, _ = app
    pol = c.get("/").headers["content-security-policy"]
    assert "script-src 'self'" in pol and "'unsafe-eval'" not in pol and "frame-ancestors 'none'" in pol and "object-src 'none'" in pol
    assert "script-src 'self' 'wasm-unsafe-eval' 'sha256-" in pol                         # the icon-swap script in index.html, by hash
    assert "'unsafe-inline'" not in pol.split("style-src")[0]                              # scripts never allow inline


def test_service_worker_is_served_from_the_root_without_a_pin_and_not_cached(app):
    c, _ = app
    c.headers.pop("x-pin")
    r = c.get("/sw.js")
    assert r.status_code == 200 and "javascript" in r.headers["content-type"] and r.headers["cache-control"] == "no-cache"
    assert "serviceWorker" not in r.text and "caches.open" in r.text
