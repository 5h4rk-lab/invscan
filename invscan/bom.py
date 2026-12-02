"""Builds: read a BOM spreadsheet (KiCad's CSV or XLSX export, or any similar sheet), match its lines to parts in InvenTree,
create the build (an InvenTree assembly with a BOM) and say whether the parts on hand are enough."""
import csv
import io
import json
import logging
import math
import re
import zipfile
from concurrent.futures import ThreadPoolExecutor

from .categories import digikey_path, ensure_category_path, misc_category
from .enrich import add_supplier_part, enrich_part, ensure_manufacturer_part
from .ingest import find_part
from .parser import DK_PN, Scan

log = logging.getLogger("invscan")
BUILDS = "Builds"
MAX_LINES = 400
MAX_BYTES = 4_000_000  # the biggest upload (server.py refuses more)
MAX_ROWS = 5000  # a BOM is a few hundred lines: stop reading a sheet here
MAX_CELLS = 200_000
MAX_COLS = 60
MAX_UNZIPPED = 50_000_000  # an .xlsx is a zip: what it unpacks to
MAX_BUILD_LINES = 2000
SKIP_TAG = "INVSCAN-SKIPPED:"  # the first line of the assembly's notes that remembers lines left out


class BomError(ValueError):
    """Something wrong with the sheet or the request: the message is safe to show."""


# header names people and tools use, per field. KiCad: Reference/Refs, Value, Footprint, Qty, DNP, plus any custom fields.
ALIASES = {
    "qty": {"qty", "quantity", "count", "qty per", "quantity per", "qnty", "amount", "qty per board", "quantity per board", "qty board",
            "quantity board", "item qty", "item quantity", "q ty", "qty each", "quantity each", "qty required", "quantity required",
            "required", "pcs", "qty pcs", "per board", "qty unit", "units"},
    "refs": {"reference", "references", "refs", "designator", "designators", "ref", "reference s", "ref des", "refdes", "reference designator",
             "reference designators", "ref designator", "ref designators", "reference des", "ref s", "position", "positions", "location"},
    "mpn": {"mpn", "manufacturer part number", "manufacturer part no", "manufacturer part", "mfr part number", "mfr part", "mfr part no",
            "mfg part number", "mfg part no", "mfg part", "manufacturer pn", "mfr pn", "mfg pn", "part number", "partnumber", "pn",
            "part no", "part", "manufacturerpartnumber", "manufacturer part number mpn", "mpn manufacturer part number"},
    "dkpn": {"digikey", "digi key", "digikey part number", "digi key part number", "digikey pn", "dk pn", "digikey part", "digikey part no",
             "digikey_pn", "supplier part number", "supplier pn", "supplier part no", "supplier part", "spn", "dk part number", "dk part no"},
    "maker": {"manufacturer", "mfr", "mfg", "manufacturer name", "mfr name", "maker", "manufacturer 1"},
    "value": {"value", "val", "comment"},
    "footprint": {"footprint", "package", "pattern"},
    "desc": {"description", "desc"},
    "dnp": {"dnp", "do not populate", "do not place", "dnf", "do not fit", "exclude from bom"},
    "fit": {"populate", "fitted", "fit", "populated"},
}
TRUE = {"yes", "y", "true", "1", "x", "dnp", "dnf", "do not place", "do not fit", "do not populate"}
FALSE = {"no", "n", "false", "0", "", "-", "dnp"}


def _norm(h: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9#]+", " ", (h or "").lower().replace("(s)", "s"))).strip()


def _field(header: str) -> str | None:
    n = _norm(header)
    for f, names in ALIASES.items():
        if n in names:
            return f
    if "digi" in n and "key" in n:
        return "dkpn"
    if ("manufacturer" in n or "mfr" in n or "mfg" in n) and ("part" in n or "number" in n or n.endswith((" pn", " p n"))):
        return "mpn"
    if n in {"mfr p n", "mfg p n", "manufacturer p n", "mpn #", "mfr part #", "mfg part #", "manufacturer part #", "p n"}:
        return "mpn"
    return None


def _is_maker_column(header: str) -> bool:
    n = _norm(header)
    return "manufacturer" in n or "mfr" in n or "mfg" in n


def _too_big() -> BomError:
    return BomError(f"That sheet is too big (more than {MAX_ROWS:,} rows or {MAX_CELLS:,} cells). A BOM is a few hundred lines: "
                    "delete the empty rows below it and any other tables, then upload it again.")


def _cell_text(c) -> str:
    return ("" if c is None else (str(int(c)) if isinstance(c, float) and c == int(c) else str(c))).strip()


def _xlsx_rows(data: bytes) -> list[list[str]]:
    """Rows of the first sheet that has a header row (or of the first sheet). Reading stops at MAX_ROWS rows / MAX_CELLS cells
    and a workbook that unpacks to more than MAX_UNZIPPED bytes is refused."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            unpacked = sum(i.file_size for i in zf.infolist())
    except zipfile.BadZipFile:
        raise BomError("Could not open that spreadsheet (it is not a real .xlsx). Try saving it again as .xlsx or .csv.")
    if unpacked > MAX_UNZIPPED:
        raise BomError("That spreadsheet is too big once unpacked. Remove pictures and extra sheets, or save just the BOM as .csv.")
    try:
        from openpyxl import load_workbook
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception as e:  # a corrupt or password-protected file
        raise BomError(f"Could not open that spreadsheet ({e.__class__.__name__}). Try saving it again as .xlsx or .csv.")
    first: list[list[str]] | None = None
    cells = 0
    try:
        for ws in wb.worksheets:
            rows: list[list[str]] = []
            for r in ws.iter_rows(values_only=True, max_col=MAX_COLS):
                rows.append([_cell_text(c) for c in r])
                cells += len(r)
                if len(rows) >= MAX_ROWS or cells > MAX_CELLS:
                    if any(any(x) for x in rows[-100:]):  # real data past the limit, not just formatted empty rows
                        raise _too_big()
                    break
            while rows and not any(rows[-1]):
                rows.pop()
            if _header(rows)[0] is not None:
                return rows
            if first is None:
                first = rows
    finally:
        wb.close()
    return first or []


def _decode(data: bytes) -> str:
    if data[:5] == b"%PDF-":
        raise BomError("That is a PDF, not a spreadsheet. Export the BOM as .csv or .xlsx from your design tool (KiCad: Tools > Generate BOM) "
                       "or copy the table into Excel and save it as .xlsx.")
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):  # Excel's "Unicode Text"
        return data.decode("utf-16", errors="replace")
    head = data[:4096]
    nul = head.count(b"\x00")
    if nul:
        if nul * 4 < len(head):
            raise BomError("That does not look like a spreadsheet (it has binary content). Save the BOM as .xlsx or .csv and try again.")
        return data.decode("utf-16-le" if head[1:2] == b"\x00" else "utf-16-be", errors="replace")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("latin-1")


def _best_delimiter(text: str) -> str:
    """The delimiter that makes the header row make sense. Only the first lines are looked at, so a long list of references
    (C1, C2, C3, ...) in the data can never outvote the real separator."""
    head = "\n".join(text.splitlines()[:60])
    best, score = None, 0
    for d in (",", ";", "\t"):
        try:
            rows = [[c.strip() for c in r] for r in csv.reader(io.StringIO(head), delimiter=d)]
        except csv.Error:
            continue
        at, cols = _header(rows)
        if at is not None and len(cols) > score:
            best, score = d, len(cols)
    if best:
        return best
    first = next((ln for ln in head.splitlines() if ln.strip()), "")  # no header found: the separator count of the first line only
    return max(",;\t", key=first.count) if first.strip() else ","


def read_table(data: bytes, filename: str = "") -> list[list[str]]:
    """Rows of text from an .xlsx, .csv or .tsv upload. A workbook gives the first sheet that has a header row."""
    name = (filename or "").lower()
    if len(data) > MAX_BYTES:
        raise BomError("That file is bigger than 4 MB. A BOM is much smaller: save only the BOM sheet as .xlsx or .csv.")
    if name.endswith((".xls", ".ods", ".numbers")) or data[:4] == b"\xd0\xcf\x11\xe0":
        raise BomError("Save the sheet as .xlsx or .csv first (Excel: File > Save As. Google Sheets: File > Download).")
    if name.endswith((".pdf", ".doc", ".docx", ".pages", ".rtf", ".odt")):
        raise BomError("That is a PDF or Word file, not a spreadsheet. Export the BOM as .csv or .xlsx from your design tool "
                       "(KiCad: Tools > Generate BOM) or copy the table into Excel and save it as .xlsx.")
    if name.endswith((".xlsx", ".xlsm")) or data[:2] == b"PK":
        return _xlsx_rows(data)
    text = _decode(data)
    try:
        rows = [[c.strip() for c in r] for r in csv.reader(io.StringIO(text), delimiter=_best_delimiter(text))]
    except csv.Error as e:
        raise BomError(f"Could not read that file as a table ({e}). Save it again as .xlsx or .csv.")
    if len(rows) > MAX_ROWS and any(any(x) for x in rows[MAX_ROWS:]):
        raise _too_big()
    return rows[:MAX_ROWS]


def _header(rows: list[list[str]]):
    """(row index, {column: field}) of the header row: the first rows that name a quantity or references plus something to identify a part."""
    for i, r in enumerate(rows[:40]):
        cols = {}
        for j, cell in enumerate(r):
            f = _field(cell)
            if f == "mpn" and "mpn" in cols.values() and "mpn2" not in cols.values():
                first = next(k for k, v in cols.items() if v == "mpn")  # two part number columns: the one named Manufacturer... is the MPN
                if _is_maker_column(cell) and not _is_maker_column(r[first]):
                    cols[first], cols[j] = "mpn2", "mpn"
                else:
                    cols[j] = "mpn2"
            elif f and f not in cols.values():
                cols[j] = f
        found = set(cols.values()) - {"mpn2"}
        if len(found) >= 2 and found & {"qty", "refs"} and found & {"mpn", "dkpn", "value", "desc"}:
            return i, cols
    return None, {}


def _qty(text: str) -> float | None:
    t = (text or "").strip()
    m = re.match(r"^(\d{1,3}(?:,\d{3})+)(?:\.\d+)?(?!\d)", t)  # 1,000 is a thousand
    if m:
        return float(m.group(0).replace(",", ""))
    m = re.match(r"^\s*(\d+(?:[.,]\d+)?)", text or "")
    return float(m.group(1).replace(",", ".")) if m else None


def parse_bom(data: bytes, filename: str = "") -> dict:
    rows = read_table(data, filename)
    at, cols = _header(rows)
    if at is None:
        raise BomError("Could not find the columns. The sheet needs a header row with a quantity (Qty) and a part number "
                       "(MPN or Digi-Key part number) or a value. KiCad: Tools > Generate BOM, or the BOM export in the schematic editor.")
    lines: dict[tuple, dict] = {}
    skipped, warnings, no_pn = 0, [], []
    for n, r in enumerate(rows[at + 1:], start=at + 2):
        if not any(c for c in r):
            continue
        cell = {f: (r[j] if j < len(r) else "") for j, f in cols.items()}
        if (cell.get("dnp", "").strip().lower() in TRUE and cell.get("dnp")) or (cell.get("fit") and cell["fit"].strip().lower() in {"no", "n", "false", "0", "dnp"}):
            skipped += 1
            continue
        refs = [x for x in re.split(r"[,\s;]+", cell.get("refs", "")) if x]
        qty = _qty(cell.get("qty", "")) if cell.get("qty") else None
        if qty is None and refs:
            qty = float(len(refs))
        mpn, alt, dk = cell.get("mpn", "").strip(), cell.get("mpn2", "").strip(), cell.get("dkpn", "").strip()
        if not DK_PN.match(dk):
            dk = next((t for c in r for t in re.split(r"[\s,;]+", c) if len(t) <= 60 and DK_PN.match(t)), "")  # a Digi-Key number anywhere in the row
        if DK_PN.match(mpn):  # the "part number" column holds a Digi-Key number
            dk, mpn = mpn, ""
        if DK_PN.match(alt):
            dk, alt = dk or alt, ""
        if not mpn and alt:
            mpn, alt = alt, ""
        if alt.lower() == mpn.lower():
            alt = ""
        if not (mpn or dk or cell.get("value") or cell.get("desc")):
            if refs or cell.get("qty"):
                no_pn.append(n)  # it has a quantity but nothing says which part: a person must hear about it
            continue  # otherwise a heading, a total, a note
        if not qty or qty <= 0:
            warnings.append(f"Row {n}: no quantity, left out.")
            continue
        ln = {"row": n, "qty": qty, "refs": refs, "mpn": mpn, "mpn_alt": alt, "dk_pn": dk if DK_PN.match(dk) else "", "maker": cell.get("maker", ""),
              "value": cell.get("value", ""), "footprint": cell.get("footprint", ""), "desc": cell.get("desc", "")}
        key = (ln["dk_pn"].lower() or ln["mpn"].lower() or (ln["value"].lower(), ln["footprint"].lower()))
        if key in lines:  # the same part on several rows: one line, quantities added
            lines[key]["qty"] += qty
            lines[key]["refs"] += refs
        else:
            lines[key] = ln
    head = []
    if no_pn:
        shown = ", ".join(str(x) for x in no_pn[:8]) + (" ..." if len(no_pn) > 8 else "")
        head.append(f"{len(no_pn)} {'row has' if len(no_pn) == 1 else 'rows have'} no part number or value and {'was' if len(no_pn) == 1 else 'were'} left out (Row {shown}).")
    unknown = [c for c in rows[at] if c.strip() and _field(c) is None and not re.fullmatch(r"[#\d. ]*", c)]
    if unknown and (no_pn or not {"mpn", "dkpn"} & set(cols.values())):
        head.append("Columns not understood: " + ", ".join(dict.fromkeys(unknown[:12])) + ". Name a column MPN, Digi-Key Part Number, Qty or Reference so it is used.")
    warnings = head + warnings
    if not lines:
        raise BomError("No parts found under the header row." + (" " + " ".join(warnings[:2]) if warnings else ""))
    if len(lines) > MAX_LINES:
        raise BomError(f"That BOM has {len(lines)} lines; the limit is {MAX_LINES}. Split it into smaller files (for example one per board "
                       "or per side) and upload them one after another.")
    return {"lines": list(lines.values()), "skipped": skipped, "warnings": warnings[:20]}


def _tokens(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+(?:\.[a-z0-9]+)*", (text or "").lower()))


def _match_one(inv, ln: dict) -> dict:
    pid, how = None, ""
    if ln["dk_pn"]:
        sp = inv.list("company/part/", SKU=ln["dk_pn"], limit=5)
        if sp:
            pid, how = sp[0]["part"], "Digi-Key number"
    # KiCad often puts the part number in the Value field (U1: MSP430F2012TN), so try that as a part number too
    for text, label in ((ln["mpn"], "manufacturer part number"), (ln.get("mpn_alt", ""), "manufacturer part number"), (ln["value"], "value")):
        if pid or not text:
            continue
        mp = inv.list("company/part/manufacturer/", MPN=text, limit=10)
        if mp:
            pid, how = mp[0]["part"], label
            break
        for p in inv.list("part/", search=text, limit=20):
            if text.lower() in (p["name"].lower(), (p.get("IPN") or "").lower()):
                pid, how = p["pk"], "part name" if label != "value" else "value"
                break
    out = {**ln, "part_id": pid, "how": how, "part_name": "", "thumbnail": None, "candidates": []}
    if pid:
        p = inv.get(f"part/{pid}/")
        out.update(part_name=p["name"], thumbnail=p.get("thumbnail"))
    else:  # no match: suggest parts that look like it (a 10k resistor for "10k"), for the person to pick
        seen: dict[int, tuple[int, dict]] = {}
        for text in (ln["mpn"], ln.get("mpn_alt", ""), ln["value"], ln["desc"]):
            if text.strip() and sum(1 for r, _ in seen.values() if r == 0) < 5:
                want = _tokens(text)
                for p in inv.list("part/", search=text.strip(), limit=20):
                    # a whole-token match first: 1uF must not suggest 0.1uF before the real 1uF
                    rank = 0 if want and want <= _tokens(f"{p['name']} {p.get('description', '')} {p.get('IPN') or ''}") else 1
                    if p["pk"] not in seen or rank < seen[p["pk"]][0]:
                        seen[p["pk"]] = (rank, {"id": p["pk"], "name": p["name"], "description": p.get("description", "")})
        out["candidates"] = [c for _, c in sorted(seen.values(), key=lambda t: t[0])][:5]
    return out


def match_lines(inv, lines: list[dict]) -> list[dict]:
    with ThreadPoolExecutor(6) as ex:
        return list(ex.map(lambda ln: _match_one(inv, ln), lines))


def create_component(inv, dk, mpn: str, maker: str = "", desc: str = "", dk_pn: str = "") -> tuple[int, bool]:
    """A part for this manufacturer part number, or for a Digi-Key number alone (made with DigiKey's details if they can
    be found). (id, newly created)."""
    product = None
    if dk and dk_pn:
        product = dk.lookup(dk_pn, dk_pn)
        if product:
            mpn = product["ManufacturerProductNumber"]
    if not mpn:
        raise BomError(f"{dk_pn} is not known at DigiKey, so there is no part number to create it from.")
    scan = Scan(mpn=mpn, manufacturer=maker or "")
    product = product or (dk.lookup(mpn, None, maker or None) if dk else None)
    pid, _ = find_part(inv, scan, product)
    if pid:
        return pid, False
    category = ensure_category_path(inv, digikey_path(product)) or misc_category(inv)
    pid = inv.post("part/", name=mpn, IPN=mpn, category=category, component=True, purchaseable=True,
                   description=(desc or "Added from a BOM")[:250])["pk"]
    if product:
        enrich_part(inv, pid, product)
    elif maker:
        ensure_manufacturer_part(inv, pid, maker, mpn)
    return pid, True


def _num(v, what: str, i: int, required: bool = True) -> float:
    try:
        if isinstance(v, bool):
            raise ValueError
        q = float(v)
    except (TypeError, ValueError):
        if required:
            raise BomError(f"Line {i}: the quantity must be a number above zero.")
        return 0.0
    if not math.isfinite(q) or q <= 0 or q > 1_000_000:
        if required:
            raise BomError(f"Line {i}: the quantity must be a number above zero (and at most 1,000,000).")
        return 0.0
    return q


def _check_lines(lines) -> list[dict]:
    """Every line is checked before anything is created, so a bad line never leaves a half-made assembly behind."""
    if not isinstance(lines, list):
        raise BomError("The lines of the build are missing.")
    if len(lines) > MAX_BUILD_LINES:
        raise BomError(f"Too many lines ({len(lines)}); the limit is {MAX_BUILD_LINES}.")
    out = []
    for i, ln in enumerate(lines, start=1):
        if not isinstance(ln, dict):
            raise BomError(f"Line {i} is not understood.")
        text = lambda k: str(ln.get(k) or "").strip()[:250]
        refs = ln.get("refs") or []
        if not isinstance(refs, list) or len(refs) > 2000 or not all(isinstance(x, (str, int)) for x in refs):
            raise BomError(f"Line {i}: the references must be a list.")
        pid = ln.get("part_id")
        if pid not in (None, "", 0):
            try:
                pid = int(pid)
                if isinstance(ln.get("part_id"), bool) or pid <= 0:
                    raise ValueError
            except (TypeError, ValueError):
                raise BomError(f"Line {i}: part_id must be a part number.")
        else:
            pid = None
        create = bool(ln.get("create")) and bool(text("mpn") or text("dk_pn"))
        keep = not ln.get("skip") and bool(pid or create)
        out.append({"i": i, "keep": keep, "part_id": pid, "create": create and not pid, "qty": _num(ln.get("qty"), "qty", i, required=keep),
                    "refs": [str(x) for x in refs], "name": text("name"), "mpn": text("mpn"), "dk_pn": text("dk_pn"), "maker": text("maker"),
                    "desc": text("desc"), "value": text("value"), "footprint": text("footprint")})
    return out


def _skipped_entry(ln: dict) -> dict:
    return {"name": ln["name"] or ln["mpn"] or ln["value"] or ln["dk_pn"] or ln["desc"] or "(unnamed line)", "qty": ln["qty"], "refs": ln["refs"][:20]}


def _left_out(notes: str | None, description: str | None) -> tuple[int, list[dict]]:
    """(how many BOM lines were left out, the first of them), read from the assembly's notes; old builds have none."""
    m = re.search(rf"^{re.escape(SKIP_TAG)}[ \t]*(.*)$", notes or "", re.M)
    if m:
        try:
            d = json.loads(m.group(1))
            lines = [{"name": str(x.get("name", "")), "qty": float(x.get("qty") or 0), "refs": [str(r) for r in (x.get("refs") or [])]}
                     for x in d.get("lines", []) if isinstance(x, dict)]
            return max(int(d.get("n", 0)), len(lines)), lines
        except (ValueError, TypeError, AttributeError):
            pass
    m = re.search(r"\[(\d+) BOM lines? left out\]", description or "")  # the same fact in the description, if the notes cannot be saved
    return (int(m.group(1)) if m else 0), []


def create_build(inv, dk, name: str, lines: list[dict]) -> dict:
    """lines: [{part_id | create: true + mpn, qty, refs, value, footprint, skip, name}]. Lines are checked first, parts are settled,
    then the assembly is made. Lines left out are remembered on the assembly (see build_status)."""
    name = " ".join((name or "").split())[:100]
    if not name:
        raise BomError("Give the build a name, for example Little Foot rev F.")
    checked = _check_lines(lines)
    if any(p["name"].lower() == name.lower() for p in inv.list("part/", search=name, limit=50)):
        raise BomError(f'"{name}" already exists. Use a new name for a new revision, for example "{name} rev B".')
    resolved, created, left = [], [], []
    for ln in checked:
        if not ln["keep"]:
            left.append(_skipped_entry(ln))
            continue
        pid = ln["part_id"]
        if not pid and ln["create"]:
            pid, new = create_component(inv, dk, ln["mpn"], ln["maker"], ln["desc"], ln["dk_pn"])
            if new:
                created.append(ln["mpn"] or ln["dk_pn"])
        if not pid:
            left.append(_skipped_entry(ln))
            continue
        resolved.append((pid, ln))
    if not resolved:
        raise BomError("None of the lines has a part to use yet. Pick a part for each line, or create it from its part number.")
    description = f"Build: {name}" + (f" [{len(left)} BOM {'line' if len(left) == 1 else 'lines'} left out]" if left else "")
    asm = inv.post("part/", name=name, IPN=name, description=description[:250], assembly=True, component=False,
                   category=ensure_category_path(inv, [BUILDS]))["pk"]
    merged: dict[int, dict] = {}
    for pid, ln in resolved:  # two lines resolved to the same part are one BOM line
        e = merged.setdefault(pid, {"qty": 0.0, "refs": [], "note": ""})
        e["qty"] += ln["qty"]
        e["refs"] += ln["refs"]
        e["note"] = e["note"] or " ".join(x for x in (ln["value"], ln["footprint"]) if x)
    for pid, e in merged.items():
        inv.post("bom/", part=asm, sub_part=pid, quantity=e["qty"], reference=", ".join(e["refs"])[:5000], note=e["note"][:100])
    saved = True
    if left:  # remember what was left out, so the build never claims to be complete
        try:
            inv.patch(f"part/{asm}/", notes=f"{SKIP_TAG} " + json.dumps({"n": len(left), "lines": left[:100]}, separators=(",", ":")))
        except Exception as e:  # the description still says how many
            saved = False
            log.warning("could not save the left-out lines on build %s: %s", asm, e.__class__.__name__)
    return {"id": asm, "name": name, "lines": len(merged), "created_parts": created, "skipped": len(left), "incomplete": len(left),
            "skipped_lines": left[:100], "notes_saved": saved}


def _verdict(n: int, can: int, missing: int, short: int, incomplete: int) -> str:
    boards = f"{n} {'board' if n == 1 else 'boards'}"
    if incomplete:
        tail = (f"The parts that are tracked are all on hand for {boards}." if not missing else
                f"{short} tracked {'part is' if short == 1 else 'parts are'} short." if short else "The tracked parts are covered once the order arrives.")
        return f"Not the whole BOM: {incomplete} BOM {'line was' if incomplete == 1 else 'lines were'} left out when this build was made. {tail}"
    if not missing:
        return f"You have the parts for {boards}."
    return f"Missing parts for {boards}." if short else "Covered once the order arrives."


def build_status(inv, pk: int, n: int = 1) -> dict:
    """Can this build be made n times from what is on hand? Per line: needed, available, on order, short.
    short is what is still missing after what is on order; lack is what is missing from stock alone."""
    asm = inv.get(f"part/{pk}/")
    incomplete, skipped = _left_out(asm.get("notes"), asm.get("description"))
    out, can = [], None
    for r in inv.list("bom/", part=pk, sub_part_detail="true", limit=1000):
        per = float(r["quantity"])
        sub = r.get("sub_part_detail") or {}
        have = float(r.get("available_stock") or 0) + float(r.get("available_substitute_stock") or 0) + float(r.get("available_variant_stock") or 0)
        need, ordered = per * n, float(r.get("on_order") or 0)
        lack = max(0.0, need - have)
        short = max(0.0, need - have - ordered)
        optional = bool(r.get("optional"))
        status = "ok" if lack <= 0 else ("optional" if optional else ("ordered" if short <= 0 else "short"))
        if not optional and per > 0:
            c = math.floor(have / per)
            can = c if can is None else min(can, c)
        out.append({"bom_id": r["pk"], "part_id": r["sub_part"], "name": sub.get("name", "?"), "description": sub.get("description", ""),
                    "thumbnail": sub.get("thumbnail"), "refs": r.get("reference", ""), "note": r.get("note", ""), "per": per, "need": need,
                    "have": have, "on_order": ordered, "lack": lack, "short": short, "status": status, "optional": optional})
    out.sort(key=lambda x: ({"short": 0, "ordered": 1, "ok": 2, "optional": 3}[x["status"]], x["name"].lower()))
    missing = [x for x in out if x["status"] in ("short", "ordered")]
    nshort = sum(1 for x in out if x["status"] == "short")
    return {"id": pk, "name": asm["name"], "description": asm.get("description", ""), "n": n, "lines": out, "can_build": can or 0,
            "complete": not missing and not incomplete, "missing": len(missing), "short": nshort,
            "incomplete": incomplete, "skipped": skipped, "verdict": _verdict(n, can or 0, len(missing), nshort, incomplete)}


def list_builds(inv) -> list[dict]:
    """Every assembly that has a BOM, with how many boards the parts on hand would make."""
    asms = [p for p in inv.list("part/", assembly="true", limit=500) if not p.get("is_template")]
    with ThreadPoolExecutor(6) as ex:
        stats = list(ex.map(lambda p: build_status(inv, p["pk"], 1), asms))
    return [{"id": s["id"], "name": s["name"], "lines": len(s["lines"]), "can_build": s["can_build"], "missing": s["missing"],
             "incomplete": s["incomplete"]}
            for s in sorted(stats, key=lambda s: s["name"].lower()) if s["lines"]]
