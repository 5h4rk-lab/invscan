"""Browse parts by category with DigiKey-style filters built from the specs stored as InvenTree parameters."""
import re
import time

HIDDEN = {"Last Scanned", "Category lookup"}  # our own bookkeeping, not specs
_cache: dict = {"t": 0.0, "idx": {}}
TTL = 30.0
COLUMNS = 5  # spec columns in the results table


def natural_key(s: str):
    """'4.7 uF' < '22 uF' < '100 uF': numbers compare as numbers. Every chunk is (kind, number, text) so a name that
    starts with a digit and one that starts with a letter can still be compared."""
    return [(0, float(x), "") if re.fullmatch(r"\d+(?:\.\d+)?", x) else (1, 0.0, x.lower())
            for x in re.split(r"(\d+(?:\.\d+)?)", s) if x != ""]


_PREFIX = {"p": 1e-12, "n": 1e-9, "u": 1e-6, "µ": 1e-6, "μ": 1e-6, "m": 1e-3, "k": 1e3, "K": 1e3, "M": 1e6, "G": 1e9}
_UNITS = {"ohm", "ohms", "ω", "v", "a", "w", "f", "h", "hz", "r", "%", "va"}
_VALUE = re.compile(r"^\s*[±+~]?\s*(\d+(?:[.,]\d+)?)(?:\s*/\s*(\d+))?\s*([A-Za-zµμΩ%]*)")


def parse_value(text: str) -> float | None:
    """'10 kOhms' -> 10000, '100nF' and '0.1 µF' -> 1e-07, '16 V' -> 16, '1/4W' -> 0.25; None when it does not start with a number."""
    m = _VALUE.match(text or "")
    if not m:
        return None
    num = float(m.group(1).replace(",", "."))
    if m.group(2) and int(m.group(2)):
        num /= int(m.group(2))
    tok, factor = m.group(3), 1.0
    if tok and tok.lower() not in _UNITS and tok[0] in _PREFIX and tok[1:].lower() in _UNITS | {""}:
        factor = _PREFIX[tok[0]]
    return float(f"{num * factor:.12g}")


def value_key(s: str):
    """Sort key: values with units by size ('100 Ohms' < '1 kOhms' < '1 MOhms'), then words; ties by natural text order."""
    v = parse_value(s)
    return (0, v, natural_key(s)) if v is not None else (1, 0.0, natural_key(s))


_QUERY_VALUE = re.compile(r"^(\d+(?:[.,]\d+)?)\s*([pnuµμkKMmG]?)\s*(ohms?|Ω|r|f|farads?|h|henrys?)?$", re.I)
_SMALL = (("p", 1e-12), ("n", 1e-9), ("u", 1e-6))


def _n(x: float) -> str:
    return f"{x:.6g}"


def expand_query(q: str) -> list[str]:
    """The search as typed first, then other ways the same value is written: '10k' also tries '10 kohm' and '10kΩ',
    '100nF' also tries '0.1uF' and '0.1 µF'. At most 6 terms; anything that is not a value comes back untouched."""
    q = q.strip()
    m = _QUERY_VALUE.match(q)
    if not m:
        return [q]
    num, pre, unit = float(m.group(1).replace(",", ".")), m.group(2), (m.group(3) or "").lower()
    if not pre and not unit:
        return [q]                                      # a bare number could be anything
    pre = pre if pre in ("K", "M", "G") else pre.lower() if pre != "µ" else "u"
    if pre == "μ":
        pre = "u"
    factor = {"u": 1e-6}.get(pre) or _PREFIX.get(pre, 1.0)
    if pre == "m" and not unit:
        return [q]                                      # '1m' is milli or mega: do not guess
    value, out = num * factor, [q]
    if unit in ("ohm", "ohms", "ω", "r") or (not unit and pre in ("k", "K", "M", "G")):
        for sym, scale in (("M", 1e6), ("k", 1e3), ("", 1.0)):
            if value >= scale:
                n = _n(value / scale)
                if sym == "k" or not sym:
                    out.append(f"{n}{sym}" if sym else f"{n} ohm")
                if sym == "k" and "." in n:
                    out.append(n.replace(".", "k"))      # 4.7k is also written 4k7
                out += [f"{n} {sym}ohm", f"{n}{sym}Ω"]
                break
    elif unit in ("f", "farad", "farads", "h", "henry", "henrys") or (not unit and pre in ("p", "n", "u")):
        letter = "h" if unit.startswith("h") else "f"
        for sym, scale in _SMALL:
            n = value / scale
            if 1 <= n < 1000 or (sym == "u" and 0.01 <= n < 1):
                out += [f"{_n(n)}{sym}{letter}", f"{_n(n)} {'µ' if sym == 'u' else sym}{letter}"]
    seen, res = set(), []
    for t in out:
        if t.lower() not in seen:
            seen.add(t.lower())
            res.append(t)
    return res[:6]


def param_index(inv, force: bool = False) -> dict[int, dict[str, str]]:
    """{part id: {spec name: value}} for every part (InvenTree cannot return parts with their specs, so fetch them
    all and keep them for a few seconds)."""
    if not force and time.time() - _cache["t"] < TTL and _cache["idx"]:
        return _cache["idx"]
    names = {t["pk"]: t["name"] for t in inv.list("parameter/template/", limit=1000)}
    idx: dict[int, dict[str, str]] = {}
    offset = 0
    while True:
        page = inv.get("parameter/", model_type="part.part", limit=1000, offset=offset)
        rows = page["results"] if isinstance(page, dict) else page
        for r in rows:
            n = names.get(r["template"])
            if n and n not in HIDDEN and (r.get("data") or "").strip():
                idx.setdefault(r["model_id"], {})[n] = r["data"].strip()
        offset += 1000
        if not isinstance(page, dict) or not page.get("next") or not rows:
            break
    _cache.update(t=time.time(), idx=idx)
    return idx


def invalidate() -> None:
    _cache.update(t=0.0, idx={})


def compute_facets(items: list[dict], selected: dict[str, list[str]], max_facets: int = 8, max_values: int = 12):
    """Filter `items` ([{'id', 'params': {name: value}}]) by the selected facet values and list the facets that are
    still worth showing. Values inside one facet are OR, different facets are AND. Each facet's counts ignore its own
    selection, so you can switch to another value without clearing it first."""
    def ok(it, skip=None):
        return all(it["params"].get(n) in vals for n, vals in selected.items() if vals and n != skip)

    ids = [it["id"] for it in items if ok(it)]
    names: dict[str, int] = {}
    for it in items:
        for n in it["params"]:
            names[n] = names.get(n, 0) + 1
    facets = []
    for n, covered in names.items():
        distinct = {it["params"][n] for it in items if n in it["params"]}
        keep = n in selected and selected[n]
        if not keep and (len(distinct) < 2 or covered / max(1, len(items)) < 0.3):
            continue
        counts: dict[str, int] = {}
        for it in items:
            if n in it["params"] and ok(it, skip=n):
                counts[it["params"][n]] = counts.get(it["params"][n], 0) + 1
        for v in selected.get(n, []):
            counts.setdefault(v, 0)
        vals = sorted(counts.items(), key=lambda kv: (-kv[1], value_key(kv[0])))
        shown = vals[:max_values] + [kv for kv in vals[max_values:] if kv[0] in selected.get(n, [])]
        facets.append({"name": n, "coverage": covered, "values": [
            {"value": v, "count": c, "selected": v in selected.get(n, [])} for v, c in shown]})
    facets.sort(key=lambda f: (not any(v["selected"] for v in f["values"]), -f["coverage"], f["name"]))
    return ids, facets[:max_facets] + [f for f in facets[max_facets:] if any(v["selected"] for v in f["values"])]


def part_totals(parts: list[dict]) -> dict[int, float]:
    """Stock per part, with a template part counting its variants (InvenTree can report a template as 0 while its variants hold the stock)."""
    by_template: dict[int, float] = {}
    for p in parts:
        if p.get("variant_of"):
            by_template[p["variant_of"]] = by_template.get(p["variant_of"], 0) + (p.get("total_in_stock") or 0)
    out = {}
    for p in parts:
        own, var = p.get("total_in_stock") or 0, by_template.get(p["pk"], 0)
        out[p["pk"]] = own if own >= var else own + var
    return out


def search_parts(inv, query: dict, q: str) -> list[dict]:
    """Parts matching q (each spelling of a value, see expand_query), without repeats, in the order found."""
    seen: dict[int, dict] = {}
    for term in (expand_query(q) if q else [""]):
        page = inv.get("part/", **({**query, "search": term} if term else query))
        for p in (page["results"] if isinstance(page, dict) else page):
            seen.setdefault(p["pk"], p)
    return list(seen.values())


def browse(inv, category: int | None, q: str, sort: str, selected: dict[str, list[str]], wide: bool = False, in_stock: bool = False) -> dict:
    """wide: every filter and every value (for the filter panel and table), not just the handful a phone sheet can hold.
    in_stock: only parts you have; the filter counts are worked out on those too, so they match the table.
    sort: name, stock, newest, or 'spec:Resistance' / '-spec:Resistance' (by value with units, not by text)."""
    query = {"limit": 1000}
    if category:
        query.update(category=category, cascade="true")
    parts = search_parts(inv, query, q)
    totals = part_totals(parts)
    if in_stock:
        parts = [p for p in parts if totals[p["pk"]] > 0]
    idx = param_index(inv)
    ids, facets = compute_facets([{"id": p["pk"], "params": idx.get(p["pk"], {})} for p in parts], selected,
                                 max_facets=40 if wide else 8, max_values=300 if wide else 12)
    keep = set(ids)
    coverage: dict[str, int] = {}  # which specs most of the results have: they become the table's columns
    for p in parts:
        if p["pk"] in keep:
            for n in idx.get(p["pk"], {}):
                coverage[n] = coverage.get(n, 0) + 1
    columns = [n for n, _ in sorted(coverage.items(), key=lambda kv: (-kv[1], kv[0]))][:COLUMNS]
    rows = []
    for p in parts:
        if p["pk"] not in keep:
            continue
        specs = idx.get(p["pk"], {})
        shown = [n for n in selected if n in specs] + [n for n in specs if n not in selected]
        cols = {n: specs.get(n, "") for n in columns}
        rows.append({"id": p["pk"], "name": p["name"], "description": p["description"], "thumbnail": p.get("thumbnail"),
                     "total": totals[p["pk"]], "category": p.get("category_name"), "category_id": p.get("category"),
                     "created": p.get("creation_date") or "", "specs": [{"name": n, "value": specs[n]} for n in shown[:3]],
                     "cols": cols, "num": {n: v for n, v in ((n, parse_value(x)) for n, x in cols.items()) if v is not None}})
    if sort == "name":
        rows.sort(key=lambda r: natural_key(r["name"]))
    elif sort == "stock":
        rows.sort(key=lambda r: -r["total"])
    elif sort == "newest":
        rows.sort(key=lambda r: r["created"], reverse=True)
    elif sort.lstrip("-").startswith("spec:"):
        name, down = sort.lstrip("-")[5:], sort.startswith("-")
        have = [r for r in rows if r["cols"].get(name)]
        rest = [r for r in rows if r not in have]  # parts without that spec always come last
        have.sort(key=lambda r: value_key(r["cols"][name]), reverse=down)
        rows = have + rest
    return {"total": len(rows), "parts": rows[:1000 if wide else 200], "facets": facets, "columns": columns}
