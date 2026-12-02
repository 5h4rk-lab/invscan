"""Label printing through InvenTree's label API: a machine (e.g. Brother QL) if usable, else a PDF."""
import logging
import os
import time

log = logging.getLogger("invscan.printing")

MODELS = ("stocklocation", "part", "stockitem")
TAPE = "tape"  # the pseudo printer served by agent/tape_agent.py, which prints PDFs made from "invscan Tape ..." designs


def is_tape(template: dict) -> bool:
    return template["name"].lower().startswith("invscan tape")


EQUIPMENT_CATEGORY = os.environ.get("EQUIPMENT_CATEGORY", "Equipment")


def pick_equipment(categories: list[dict]) -> int | None:
    """The one Equipment category: the top-level one if there is one. Two candidates at the same level are ambiguous, and
    the tape is expensive, so then there is none (nothing gets tape) until someone renames one."""
    name = EQUIPMENT_CATEGORY.strip().lower()
    same = [c for c in categories if (c.get("name") or "").strip().lower() == name]
    top = [c for c in same if not c.get("parent")]
    found = top or same
    if len(found) == 1:
        return found[0]["pk"]
    if not found:
        log.warning("No '%s' category in InvenTree: the tape printer stays off until it exists.", EQUIPMENT_CATEGORY)
    else:
        log.warning("%d categories are called '%s': the tape printer stays off until only one is left.", len(found), EQUIPMENT_CATEGORY)
    return None


def equipment_category(inv) -> int | None:
    return pick_equipment(inv.list("part/category/", search=EQUIPMENT_CATEGORY, limit=50))


def tape_allowed(inv, model: str, ids: list[int]) -> bool:
    """The tape is expensive, so it is for equipment only: parts in the Equipment category (sub-categories included) and
    their stock. Never for ordinary parts, and not for places."""
    cat = equipment_category(inv)
    if cat is None or model not in ("part", "stockitem") or not ids:
        return False
    if model == "part":
        ok = {p["pk"] for p in inv.list("part/", category=cat, cascade="true", limit=1000)}
    else:
        ok = {s["pk"] for s in inv.list("stock/", category=cat, limit=1000)}
    return set(ids) <= ok


def with_tape_printer(machines: list[dict], templates: dict, allowed: bool = True) -> list[dict]:
    """The machines, plus the tape printer when InvenTree has designs for it and these items may use it."""
    if not allowed or not any(is_tape(t) for ts in templates.values() for t in ts):
        return machines
    return machines + [{"id": TAPE, "name": "Tape printer (24 mm)", "ok": True, "error": ""}]


def templates_by_model(inv) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for t in inv.list("label/template/", enabled="true", limit=200):
        if t["model_type"] in MODELS:
            out.setdefault(t["model_type"], []).append(
                {"id": t["pk"], "name": t["name"], "size": f"{t['width']:g}x{t['height']:g} mm"})
    return out


def printers(inv) -> list[dict]:
    res = []
    for m in inv.list("machine/"):
        if m.get("machine_type") != "label-printer":
            continue
        errs = m.get("machine_errors") or []
        ok = bool(m.get("active") and m.get("is_driver_available") and not errs)
        res.append({"id": m["pk"], "name": m["name"], "ok": ok, "error": "; ".join(errs)})
    return res


def plan_print(model: str, templates: dict, machines: list[dict], machine: str | None, template: int | None) -> dict:
    """Decide template + output. Uses the printer that was asked for when it is healthy, otherwise (or with none) a PDF."""
    every = templates.get(model, [])
    if machine == TAPE:
        avail = [t for t in every if is_tape(t)]
        if not any(t["id"] == template for t in avail):
            template = avail[0]["id"] if avail else None
        return {"plugin": "inventreelabel", "machine": None, "template": template, "fallback": "", "tape": True}
    # a tape design never goes anywhere else: even as a "PDF" it would be picked up and printed on tape
    if any(t["id"] == template and is_tape(t) for t in every):
        template = None
    avail = [t for t in every if not is_tape(t)]
    if template is None and avail:
        # our own design shows the whole place (room, cabinet, drawer); else a QR + text label is handy on bins
        pref = ([t for t in avail if t["name"].lower().startswith("invscan")]
                or [t for t in avail if "QR + Text" in t["name"]] or avail)
        template = pref[0]["id"]
    # no machine asked for means a PDF: only an explicit printer id (the app always sends one) is ever used
    chosen = next((m for m in machines if m["id"] == machine), None) if machine else None
    if chosen and chosen["ok"]:
        return {"plugin": "inventreelabelmachine", "machine": chosen["id"], "template": template, "fallback": ""}
    why = ""
    if chosen:
        why = f'{chosen["name"]} is not available ({chosen["error"] or "inactive"}). Made a PDF instead.'
    elif machine:
        why = "That printer was not found. Made a PDF instead."
    return {"plugin": "inventreelabel", "machine": None, "template": template, "fallback": why}


def run_print(inv, model: str, ids: list[int], plan: dict, timeout: float = 25.0) -> dict:
    """Make the labels. What InvenTree says when it fails goes to the log, never to the phone."""
    mode = "printer" if plan["machine"] or plan.get("tape") else "pdf"
    body = {"template": plan["template"], "plugin": plan["plugin"], "items": ids}
    if plan["machine"]:
        body["machine"] = plan["machine"]
    try:
        job = inv.post("label/print/", **body)
        deadline = time.time() + timeout
        while time.time() < deadline:
            j = inv.get(f"data-output/{job['pk']}/")
            if j.get("errors"):
                log.warning("label job %s failed in InvenTree: %s", job["pk"], j["errors"])
                return {"ok": False, "mode": mode, "message": "InvenTree could not make the label. Try again, or choose PDF."}
            if j.get("complete"):
                if plan.get("tape"):
                    return {"ok": True, "mode": "printer", "queued": True, "message": (
                        "Queued for the tape printer. It prints in a few seconds. No label? Check that the printer is on "
                        "and its Editor Lite light is off.")}
                if plan["machine"]:
                    return {"ok": True, "mode": "printer", "message": "Sent to the printer."}
                return {"ok": True, "mode": "pdf", "url": j.get("output"), "message": plan["fallback"] or "PDF ready."}
            time.sleep(0.5)
    except RuntimeError as e:
        log.warning("label print failed: %s", e)
        raise RuntimeError("InvenTree could not print the labels. Try again, or choose PDF.") from None
    if plan["machine"]:
        return {"ok": False, "mode": "printer", "message": (
            "The printer did not answer. InvenTree is still trying to reach it. Check that it is on, and that its "
            "IP address in InvenTree (Admin Center > Machines) is current and reachable from the InvenTree server. "
            "Choose PDF to print another way.")}
    if plan.get("tape"):
        return {"ok": False, "mode": "printer", "message": (
            "InvenTree is slow. The label may still be made and printed on the tape in a minute: check the printer "
            "before trying again.")}
    return {"ok": False, "mode": "pdf", "message": "Timed out waiting for InvenTree."}
