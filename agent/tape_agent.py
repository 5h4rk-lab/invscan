#!/usr/bin/env python3
"""Print InvenTree labels on a Brother PT-P750W (24 mm tape) plugged into this machine.

InvenTree usually cannot reach a USB printer on another computer, so this asks it instead: every few seconds it looks for
finished label PDFs made from templates named "invscan Tape ..." (from the invscan app or from InvenTree's own Print
button) and sends them to a local CUPS queue. Only outgoing connections; nothing listens. Standard library, plus the
`gs` and `lp` commands.

    INVENTREE_URL=... INVENTREE_TOKEN=... python3 tape_agent.py             # run as the agent
    python3 tape_agent.py --file label.pdf                                   # print one label PDF, no server needed
    add --dry-dir DIR to either to write the print job there instead of printing
"""
import argparse
import json
import math
import os
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
import zlib
from pathlib import Path

DPI = 180
PAGE_PX, ROW_BYTES, PAGE_PT = 170, 22, 68     # the page across the tape, as the driver's 24 mm size defines it
# Measured on this printer: the driver sends page column c to head pin 121 - c, so columns 1..114 print, centred.
BAND, SHIFT, SLACK = 114, 1, 2                # printable dots (16 mm), first column, rounding rows tolerated
MAX_LABELS = 30                               # one job; stops a "print everything" click from emptying the cassette
TRIES = 5
MAX_MM = 100                                  # the designs are 75 mm; anything much longer is a mistake that eats tape
MAX_PX = int(MAX_MM / 25.4 * DPI)
MAX_WAITING = 5                               # jobs already waiting in the CUPS queue before we stop adding more
BUSY_PAUSE = 30                               # seconds to wait before looking at a busy queue again


class PrintUncertain(ValueError):
    """lp did not answer: CUPS may already hold the job, so it must not be sent again."""


class QueueBusy(Exception):
    """The printer queue already has jobs waiting (printer off or stuck). Keep the label and try again later."""


class QueueMissing(OSError):
    """No CUPS queue with that name (or CUPS is not running yet): retried a few times, then given up."""


def read_pgm(data: bytes) -> tuple[int, int, bytes]:
    """Width, height and pixels of a binary 8-bit PGM, which is what Ghostscript writes."""
    fields, i = [], 0
    while len(fields) < 4:
        while data[i:i + 1].isspace():
            i += 1
        if data[i:i + 1] == b"#":
            i = data.index(b"\n", i)
            continue
        j = i
        while not data[j:j + 1].isspace():
            j += 1
        fields.append(data[i:j])
        i = j
    if fields[0] != b"P5" or fields[3] != b"255":
        raise ValueError("not an 8-bit binary PGM")
    w, h = int(fields[1]), int(fields[2])
    return w, h, data[i + 1:i + 1 + w * h]


def tape_page(w: int, h: int, pixels: bytes) -> bytes:
    """Turn a label (w along the tape, h across it) into a packed 1-bit page, PAGE_PX wide and w tall."""
    if h > BAND + SLACK:
        raise ValueError(f"label is {h / DPI * 25.4:.0f} mm across; 24 mm tape prints 16 mm. Use an 'invscan Tape' template")
    rows = bytearray(b"\xff" * (ROW_BYTES * w))       # 1 = white
    first = SHIFT + max(0, (BAND - h) // 2)
    for y in range(min(h, BAND)):
        col = first + y
        byte, bit = col // 8, 0x80 >> col % 8
        for x in range(w):
            if pixels[y * w + x] < 150:
                rows[(w - 1 - x) * ROW_BYTES + byte] &= 0xFF ^ bit
    return bytes(rows)


def length_pt(w: int) -> int:
    return max(36, math.ceil(w * 72 / DPI))           # 36 pt is the shortest page the driver accepts


def make_pdf(pages: list[bytes], w: int) -> bytes:
    """A PDF with one 1-bit image per page, placed dot for dot."""
    length, image_pt = length_pt(w), w * 72 / DPI
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>",
            b"<< /Type /Pages /Count %d /Kids [%s] >>" % (len(pages), b" ".join(b"%d 0 R" % (3 + 3 * n) for n in range(len(pages))))]

    def stream(head: bytes, body: bytes) -> bytes:
        return b"<< %s /Length %d >>\nstream\n%s\nendstream" % (head, len(body), body)

    for n, page in enumerate(pages):
        base = 3 + 3 * n
        objs.append(b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %d %d] /Contents %d 0 R "
                    b"/Resources << /XObject << /Im %d 0 R >> >> >>" % (PAGE_PT, length, base + 1, base + 2))
        objs.append(stream(b"", b"q %d 0 0 %.2f 0 %.2f cm /Im Do Q" % (PAGE_PT, image_pt, length - image_pt)))
        objs.append(stream(b"/Type /XObject /Subtype /Image /Width %d /Height %d /ColorSpace /DeviceGray "
                           b"/BitsPerComponent 1 /Filter /FlateDecode" % (PAGE_PX, w), zlib.compress(page)))
    out, offsets = bytearray(b"%PDF-1.4\n"), []
    for i, body in enumerate(objs, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (i, body)
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, xref)
    return bytes(out)


def unfinished(rows: list[dict], start: int, prefix: str = "invscan Tape") -> set[int]:
    """Tape labels that were still being made when we started (pk <= start): they print when they finish."""
    return {r["pk"] for r in rows if r["pk"] <= start and r.get("output_type") == "label" and r.get("plugin") == "inventreelabel"
            and (r.get("template_name") or "").lower().startswith(prefix.lower()) and not r.get("complete") and not r.get("errors")}


def pick(rows: list[dict], start: int, handled: set[int], prefix: str = "invscan Tape",
         resume: frozenset | set = frozenset()) -> tuple[list[dict], list[dict]]:
    """From InvenTree's list of generated files: (labels ready to print, oldest first; labels InvenTree failed to make)."""
    ready, failed = [], []
    for r in sorted(rows, key=lambda r: r["pk"]):
        if (r["pk"] <= start and r["pk"] not in resume) or r["pk"] in handled or r.get("output_type") != "label" \
                or r.get("plugin") != "inventreelabel":
            continue
        if not (r.get("template_name") or "").lower().startswith(prefix.lower()):
            continue
        if r.get("errors"):
            failed.append(r)
        elif r.get("complete") and r.get("output"):
            ready.append(r)
    return ready, failed


def media_url(base: str, output: str) -> str:
    """The file's address on our own server, or ValueError. The token is only ever sent to the configured host, whatever
    the record says: the path must start with /media/ and may not climb, double a slash, or carry a user name."""
    if not isinstance(output, str) or not output or "@" in output or "\\" in output or any(ord(c) < 32 or ord(c) == 127 for c in output):
        raise ValueError("the file address looks wrong")
    b, u = urllib.parse.urlparse(base), urllib.parse.urlparse(output)
    if u.scheme or u.netloc:
        if (u.scheme, u.netloc) != (b.scheme, b.netloc):
            raise ValueError("the file is on another server")
    path = urllib.parse.unquote(u.path)
    if not u.path.startswith("/media/") or "//" in u.path or "//" in path or ".." in path.split("/") or "." in path.split("/") \
            or "\\" in path:
        raise ValueError("the file address is not under /media/")
    return urllib.parse.urlunparse((b.scheme, b.netloc, b.path.rstrip("/") + urllib.parse.quote(u.path, safe="/%"), "", "", ""))


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None                                    # following one would carry the token with it


class Server:
    def __init__(self, url: str, token: str):
        self.url, self.token = url.rstrip("/"), token
        self.opener = urllib.request.build_opener(_NoRedirect)

    def fetch(self, url: str) -> bytes:
        req = urllib.request.Request(url, headers={"Authorization": f"Token {self.token}", "User-Agent": "invscan-tape-agent"})
        with self.opener.open(req, timeout=30) as r:
            return r.read()

    def outputs(self) -> list[dict]:
        data = json.loads(self.fetch(f"{self.url}/api/data-output/?ordering=-pk&limit=50"))
        rows = data.get("results") if isinstance(data, dict) else data
        if not isinstance(rows, list):
            raise ValueError("InvenTree gave an answer without a list of results")
        return [r for r in rows if isinstance(r, dict) and isinstance(r.get("pk"), int)]


def check_queue(printer: str) -> None:
    """Before sending: the CUPS queue must exist, and must not already hold a pile of waiting jobs (printer off or stuck:
    CUPS would keep every job and print them all when it comes back, however old)."""
    r = subprocess.run(["lpstat", "-p", printer], timeout=20, capture_output=True)
    if r.returncode != 0:
        raise QueueMissing(f"there is no CUPS queue called {printer} (or CUPS is not running)")
    r = subprocess.run(["lpstat", "-o", printer], timeout=20, capture_output=True)
    waiting = len([ln for ln in r.stdout.decode(errors="replace").splitlines() if ln.strip()])
    if waiting > MAX_WAITING:
        raise QueueBusy(f"{waiting} jobs are already waiting on {printer}; is the printer on? Not adding more")


def print_pdf(label_pdf: bytes, title: str, printer: str, dry_dir: str | None) -> int:
    """Render a label PDF for the tape and hand it to CUPS (or write it to dry_dir). Returns the number of labels."""
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp, "label.pdf")
        src.write_bytes(label_pdf)
        try:
            subprocess.run(["gs", "-q", "-dSAFER", "-dBATCH", "-dNOPAUSE", "-sDEVICE=pgmraw", f"-r{DPI}", "-dTextAlphaBits=4",
                            "-dGraphicsAlphaBits=4", f"-dLastPage={MAX_LABELS + 1}", "-o", f"{tmp}/p%04d.pgm", str(src)],
                           check=True, timeout=120, capture_output=True)
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as e:   # trying again will not turn it into a PDF
            raise ValueError("Ghostscript could not read it as a PDF") from e
        images = [read_pgm(p.read_bytes()) for p in sorted(Path(tmp).glob("p*.pgm"))]
        if not images:
            raise ValueError("the PDF has no pages")
        if len(images) > MAX_LABELS:
            raise ValueError(f"more than {MAX_LABELS} labels in one job; print them in smaller batches")
        if len({w for w, _, _ in images}) > 1:
            raise ValueError("labels of different lengths in one job")
        w = images[0][0]
        if w > MAX_PX:
            raise ValueError(f"label is {w / DPI * 25.4:.0f} mm long; the longest allowed is {MAX_MM} mm (too long: it would waste tape)")
        if any(not any(b < 150 for b in px) for _, _, px in images):
            raise ValueError("a label is blank; nothing to print")
        job = make_pdf([tape_page(*im) for im in images], w)
        out = Path(dry_dir or tmp, f"{title}.pdf")
        out.write_bytes(job)
        size = f"Custom.{PAGE_PT}x{length_pt(w)}"
        if dry_dir:
            print(f"dry run: {out} ({len(images)} label(s), {size})", flush=True)
        else:
            check_queue(printer)
            try:
                subprocess.run(["lp", "-d", printer, "-o", f"PageSize={size}", "-t", title, str(out)], check=True, timeout=60,
                               capture_output=True)
            except subprocess.TimeoutExpired:
                raise PrintUncertain("lp did not answer in 60 s; CUPS may already hold the job. Check the printer queue "
                                     "(lpstat -o) before printing it again") from None
    return len(images)


def run(server: Server, printer: str, dry_dir: str | None, poll: float) -> None:
    start, handled, tries, resume = None, set(), {}, set()
    while True:
        try:
            rows = server.outputs()
            if start is None:                          # never print what was made while we were not running
                start = max((r["pk"] for r in rows), default=0)
                resume = unfinished(rows, start)       # ...except those still being made: they print when finished
                print(f"watching {server.url} for tape labels newer than #{start}; printer {printer}"
                      + (f"; also waiting for {sorted(resume)}" if resume else ""), flush=True)
            ready, failed = pick(rows, start, handled, resume=resume)
            for r in failed:
                handled.add(r["pk"])
                print(f"#{r['pk']}: InvenTree could not make it: {r['errors']}", flush=True)
            for r in ready:
                pk = r["pk"]
                try:
                    n = print_pdf(server.fetch(media_url(server.url, r["output"])), f"invscan-{pk}", printer, dry_dir)
                    handled.add(pk)
                    print(f"#{pk}: sent {n} label(s) of '{r['template_name']}'", flush=True)
                except QueueBusy as e:                 # keep the label; look again later, oldest first
                    print(f"#{pk}: holding off: {e}", flush=True)
                    time.sleep(BUSY_PAUSE)
                    break
                except ValueError as e:                # will not get better by trying again (also PrintUncertain)
                    handled.add(pk)
                    print(f"#{pk}: not printed: {e}", flush=True)
                except (OSError, subprocess.SubprocessError) as e:
                    tries[pk] = tries.get(pk, 0) + 1
                    if tries[pk] >= TRIES:
                        handled.add(pk)
                    detail = getattr(e, "stderr", b"") or b""
                    print(f"#{pk}: attempt {tries[pk]}/{TRIES} failed: {e} {detail.decode(errors='replace')[:200]}", flush=True)
        except (OSError, ValueError) as e:             # server unreachable or answering nonsense: wait and carry on
            print(f"cannot reach InvenTree: {e}", flush=True)
            time.sleep(15)
        time.sleep(poll)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--file", help="print this label PDF and exit")
    ap.add_argument("--dry-dir", help="write print jobs here instead of printing")
    ap.add_argument("--printer", default=os.environ.get("TAPE_PRINTER", "PT_P750W"))
    ap.add_argument("--poll", type=float, default=3.0)
    args = ap.parse_args()
    if args.file:
        try:
            n = print_pdf(Path(args.file).read_bytes(), "invscan-file", args.printer, args.dry_dir)
        except (ValueError, OSError, subprocess.SubprocessError) as e:
            print(f"not printed: {e}", file=sys.stderr)
            return 1
        print(f"sent {n} label(s)")
        return 0
    try:
        server = Server(os.environ["INVENTREE_URL"], os.environ["INVENTREE_TOKEN"])
    except KeyError as e:
        print(f"set {e.args[0]}", file=sys.stderr)
        return 2
    run(server, args.printer, args.dry_dir, args.poll)
    return 0


if __name__ == "__main__":
    sys.exit(main())
