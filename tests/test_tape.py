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
    assert ta.media_url(base, base + "/media/a.pdf") == base + "/media/a.pdf"       # the same host, spelled out
    with pytest.raises(ValueError):
        ta.media_url(base, "https://elsewhere.example/media/a.pdf")                  # another host is refused, not rewritten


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


# ---- package D (printing): Sam S-01, Lee L-01..L-09 -----------------------------------------------------------------

def test_no_machine_means_a_pdf_never_the_first_healthy_printer():
    from invscan.printing import plan_print
    tpls = {"part": [{"id": 2, "name": "invscan Part Label (62x30)"}]}
    ql = [{"id": "m1", "name": "Brother", "ok": True}]
    p = plan_print("part", tpls, ql, None, None)
    assert (p["plugin"], p["machine"], p["template"]) == ("inventreelabel", None, 2)
    p = plan_print("part", tpls, ql, "m1", None)                                   # an explicit printer is still used
    assert (p["plugin"], p["machine"]) == ("inventreelabelmachine", "m1")
    p = plan_print("part", tpls, ql, "gone", None)                                 # an unknown id falls back to a PDF, and says so
    assert p["machine"] is None and p["fallback"]


class Job:
    """A fake InvenTree label job: .get() returns what the test set."""
    def __init__(self, data=None, fail=None):
        self.data, self.fail = data or {}, fail

    def post(self, path, **body):
        if self.fail:
            raise RuntimeError(self.fail)
        return {"pk": 9}

    def get(self, path, **q):
        if self.fail == "get":
            raise RuntimeError("GET data-output/9/ -> 400: secret internals")
        return self.data


def test_tape_result_says_queued_not_sent_and_errors_do_not_echo_inventree():
    from invscan.printing import run_print
    plan = {"plugin": "inventreelabel", "machine": None, "template": 1, "fallback": "", "tape": True}
    r = run_print(Job({"complete": True, "output": "/media/x.pdf"}), "part", [5], plan)
    assert r["ok"] and "queued" in r["message"].lower() and "sent" not in r["message"].lower()
    r = run_print(Job({"errors": {"error": "Traceback /srv/inventree/secret.py line 3"}}), "part", [5], plan)
    assert not r["ok"] and "secret" not in r["message"] and "Traceback" not in r["message"]
    for fail in ("POST label/print/ -> 500: db password xyz", "get"):
        with pytest.raises(RuntimeError) as e:
            run_print(Job(fail=fail), "part", [5], plan)
        assert "xyz" not in str(e.value) and "internals" not in str(e.value) and "->" not in str(e.value)
    r = run_print(Job({}), "part", [5], plan, timeout=0)                          # a timeout: it may still print
    assert not r["ok"] and r["mode"] == "printer" and "check" in r["message"].lower()


def test_equipment_category_prefers_the_top_level_one(caplog):
    from invscan.printing import equipment_category, pick_equipment

    class Inv:
        def __init__(self, cats):
            self.cats = cats

        def list(self, path, **q):
            return self.cats
    nested_first = [{"pk": 7, "name": "Equipment", "parent": 3}, {"pk": 2, "name": "Equipment", "parent": None}]
    assert equipment_category(Inv(nested_first)) == 2                              # "Passives/Equipment" listed first must not win
    assert pick_equipment([{"pk": 2, "name": "Equipment", "parent": None}, {"pk": 5, "name": "equipment", "parent": None}]) is None   # two: refuse
    assert pick_equipment([{"pk": 7, "name": "Equipment", "parent": 3}]) == 7      # only one, nested: fine
    assert pick_equipment([{"pk": 7, "name": "Equipment", "parent": 3}, {"pk": 8, "name": "Equipment", "parent": 4}]) is None
    with caplog.at_level("WARNING"):
        assert pick_equipment([{"pk": 1, "name": "Resistors", "parent": None}]) is None
    assert "Equipment" in caplog.text


def test_install_labels_uses_the_same_equipment_rule(monkeypatch, capsys):
    import importlib.util
    from pathlib import Path
    monkeypatch.setenv("INVENTREE_URL", "http://inv.test")
    monkeypatch.setenv("INVENTREE_TOKEN", "t")
    spec = importlib.util.spec_from_file_location("install_labels", Path(__file__).parent.parent / "scripts" / "install_labels.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    class R:
        def __init__(self, rows):
            self.rows = rows

        def json(self):
            return {"results": self.rows}
    rows = [{"pk": 7, "name": "Equipment", "parent": 3}, {"pk": 2, "name": "Equipment", "parent": None}]
    monkeypatch.setattr(mod.requests, "get", lambda *a, **k: R(rows))
    assert mod.equipment_filter("part__") == "part__category=2"
    monkeypatch.setattr(mod.requests, "get", lambda *a, **k: R([{"pk": 1, "name": "Resistors", "parent": None}]))
    assert mod.equipment_filter("") == ""
    assert "WARNING" in capsys.readouterr().err


def test_agent_refuses_overlong_and_blank_labels(tmp_path, monkeypatch):
    long_pdf = pgm(1500, 114, black=[(0, 0)])           # about 211 mm along the tape
    blank = pgm(300, 114)
    for data, word in ((long_pdf, "long"), (blank, "blank")):
        monkeypatch.setattr(ta.subprocess, "run", lambda cmd, d=data, **k: _fake_gs(cmd, d))
        with pytest.raises(ValueError, match=word):
            ta.print_pdf(b"%PDF fake", "t", "Q", str(tmp_path))
    ok = pgm(300, 114, black=[(1, 1)])
    monkeypatch.setattr(ta.subprocess, "run", lambda cmd, **k: _fake_gs(cmd, ok))
    assert ta.print_pdf(b"%PDF fake", "t", "Q", str(tmp_path)) == 1


def _fake_gs(cmd, data):
    """Stands in for Ghostscript: writes one page to the -o pattern."""
    assert cmd[0] == "gs"
    pattern = cmd[cmd.index("-o") + 1]
    from pathlib import Path
    Path(pattern % 1).write_bytes(data)

    class P:
        returncode, stdout, stderr = 0, b"", b""
    return P()


class FakeCups:
    """subprocess.run replacement: gs writes a page, lpstat answers from the test, lp is recorded (it is never really run)."""
    def __init__(self, data, waiting=0, exists=True, lp_timeout=False):
        self.data, self.waiting, self.exists, self.lp_timeout, self.calls = data, waiting, exists, lp_timeout, []

    def __call__(self, cmd, **k):
        self.calls.append(cmd)
        if cmd[0] == "gs":
            return _fake_gs(cmd, self.data)

        class P:
            returncode, stdout, stderr = 0, b"", b""
        p = P()
        if cmd[0] == "lpstat":
            if "-p" in cmd:
                p.returncode = 0 if self.exists else 1
                p.stdout = b"printer Q is idle.  enabled since today\n" if self.exists else b""
            else:
                p.stdout = b"".join(b"Q-%d user 1024 today\n" % i for i in range(self.waiting))
            return p
        if cmd[0] == "lp":
            if self.lp_timeout:
                raise ta.subprocess.TimeoutExpired(cmd, 60)
            return p
        raise AssertionError(cmd)

    def lp_calls(self):
        return [c for c in self.calls if c[0] == "lp"]


def test_agent_does_not_retry_an_lp_timeout_and_does_not_flood_a_held_queue(tmp_path, monkeypatch):
    page = pgm(300, 114, black=[(1, 1)])
    fake = FakeCups(page, lp_timeout=True)
    monkeypatch.setattr(ta.subprocess, "run", fake)
    with pytest.raises(ta.PrintUncertain):               # CUPS may already hold the job: never send it again
        ta.print_pdf(b"%PDF fake", "t", "Q", None)
    assert len(fake.lp_calls()) == 1
    assert issubclass(ta.PrintUncertain, ValueError)     # so the agent loop marks it handled, no retry

    fake = FakeCups(page, waiting=6)
    monkeypatch.setattr(ta.subprocess, "run", fake)
    with pytest.raises(ta.QueueBusy):
        ta.print_pdf(b"%PDF fake", "t", "Q", None)
    assert fake.lp_calls() == []
    fake = FakeCups(page, waiting=5)                     # up to 5 waiting is fine
    monkeypatch.setattr(ta.subprocess, "run", fake)
    assert ta.print_pdf(b"%PDF fake", "t", "Q", None) == 1 and len(fake.lp_calls()) == 1
    fake = FakeCups(page, exists=False)
    monkeypatch.setattr(ta.subprocess, "run", fake)
    with pytest.raises(ta.QueueMissing, match="queue"):
        ta.print_pdf(b"%PDF fake", "t", "Q", None)
    assert fake.lp_calls() == []
    fake = FakeCups(page, waiting=50, exists=False)      # a dry run touches no queue at all
    monkeypatch.setattr(ta.subprocess, "run", fake)
    assert ta.print_pdf(b"%PDF fake", "t", "Q", str(tmp_path)) == 1
    assert all(c[0] == "gs" for c in fake.calls)


@pytest.mark.parametrize("bad", [
    "@evil.example/x.pdf", "media/a.pdf", "/api/user/token/", "/media/../api/user/token/", "/media/%2e%2e/api/x",
    "//evil.example/media/a.pdf", "/media//a.pdf", "/media\\..\\a.pdf", "/media/a@b.pdf", "https://user@inv.example.test/media/a.pdf",
    "https://elsewhere.example/media/a.pdf", "http://inv.example.test:8443/media/a.pdf", "", "javascript:alert(1)"])
def test_media_url_is_strict(bad):
    with pytest.raises(ValueError):
        ta.media_url("https://inv.example.test:8443", bad)


def test_media_url_accepts_the_normal_shapes():
    base = "https://inv.example.test:8443"
    assert ta.media_url(base, "/media/data_output/a b.pdf") == base + "/media/data_output/a%20b.pdf"
    assert ta.media_url(base + "/", "/media/data_output/a.pdf?x=1") == base + "/media/data_output/a.pdf"


def test_the_agent_survives_a_bad_response_and_a_non_pdf_file(tmp_path, monkeypatch, capsys):
    srv = ta.Server("https://inv.test", "t")
    monkeypatch.setattr(srv, "fetch", lambda url: b'{"detail": "no results here"}')
    with pytest.raises(ValueError):                      # not a KeyError: the loop catches ValueError and waits
        srv.outputs()
    monkeypatch.setattr(srv, "fetch", lambda url: b'[{"pk": 1}]')
    assert srv.outputs() == [{"pk": 1}]
    # --file with something that is not a PDF: a message and exit code 1, not a traceback
    def boom(cmd, **k):
        raise ta.subprocess.CalledProcessError(1, cmd, stderr=b"Error: /syntaxerror")
    monkeypatch.setattr(ta.subprocess, "run", boom)
    f = tmp_path / "x.pdf"
    f.write_bytes(b"not a pdf")
    monkeypatch.setattr(ta.sys, "argv", ["tape_agent.py", "--file", str(f), "--dry-dir", str(tmp_path)])
    assert ta.main() == 1
    assert "not printed" in capsys.readouterr().err


def test_a_job_still_rendering_when_the_agent_starts_is_printed_when_it_finishes():
    rows = [row(10), row(9, complete=False, output=None), row(8, complete=False, output=None, template_name="Other"),
            row(7, complete=False, output=None, errors={"e": 1})]
    resume = ta.unfinished(rows, start=10)
    assert resume == {9}                                  # only tape labels still rendering, not failed or foreign ones
    ready, _ = ta.pick([row(10), row(9)], start=10, handled=set(), resume=resume)
    assert [r["pk"] for r in ready] == [9]               # it finished: now it prints, though pk <= start
    ready, _ = ta.pick([row(10), row(9)], start=10, handled={9}, resume=resume)
    assert ready == []


def test_run_holds_off_and_keeps_the_job_when_the_queue_is_busy(monkeypatch, capsys):
    calls = []

    class S:
        url = "https://inv.test"

        def outputs(self):
            return [row(11), row(10)]

        def fetch(self, url):
            return b"%PDF"
    state = {"n": 0}

    def fake_print(pdf, title, printer, dry):
        calls.append(title)
        state["n"] += 1
        if state["n"] == 1:
            raise ta.QueueBusy("6 jobs are waiting")
        return 1

    class Stop(Exception):
        pass
    sleeps = []

    def fake_sleep(s):
        sleeps.append(s)
        if len(sleeps) > 3:
            raise Stop
    monkeypatch.setattr(ta, "print_pdf", fake_print)
    monkeypatch.setattr(ta.time, "sleep", fake_sleep)
    srv = S()
    srv.outputs = lambda calls=iter([[row(10)], [row(10), row(11)], [row(10), row(11)]]): next(calls, [row(10), row(11)])
    with pytest.raises(Stop):
        ta.run(srv, "Q", None, 0)
    assert calls[:2] == ["invscan-11", "invscan-11"]      # the busy job was kept and tried again, not dropped
    assert "waiting" in capsys.readouterr().out


def test_label_designs_fit_long_names_and_owner_marks_are_not_squashed():
    from pathlib import Path
    root = Path(__file__).parent.parent / "label_templates"
    for name in ("invscan_tape_part.html", "invscan_tape_stock.html"):
        css = (root / name).read_text()
        owner = next(l for l in css.splitlines() if l.startswith(".mark.owner"))
        assert "width: auto" in owner and "object-fit: contain" in owner
    bin_label = (root / "invscan_bin_label.html").read_text()
    assert "pathstring|length" in bin_label               # the band is sized by how long the path is
    for cls in (".band.b2", ".band.b3", ".band.b4"):
        assert cls in bin_label
    assert "max-height" in bin_label                       # the big name cannot run into the hint text


def test_install_script_will_not_replace_the_env_file_with_an_empty_one(tmp_path):
    import os
    import subprocess
    from pathlib import Path
    fakebin = tmp_path / "bin"
    fakebin.mkdir()
    log = tmp_path / "ssh.log"
    (fakebin / "ssh").write_text(f"#!/bin/sh\necho \"$@\" >> {log}\ncat > /dev/null\nexit 0\n")
    (fakebin / "ssh").chmod(0o755)
    envfile = tmp_path / "env"
    envfile.write_text("SCAN_PIN=1234\nOTHER=x\n")                  # no INVENTREE_ lines
    script = Path(__file__).parent.parent / "agent" / "install.sh"
    env = {**os.environ, "PATH": f"{fakebin}:{os.environ['PATH']}"}
    r = subprocess.run(["sh", str(script), "fake-host", str(envfile)], env=env, capture_output=True, text=True)
    assert r.returncode != 0 and "INVENTREE_URL" in r.stderr
    assert not log.exists()                                          # it stopped before touching the host
    text = script.read_text()
    assert "env.new" in text and "mv " in text                       # written aside, then moved into place
