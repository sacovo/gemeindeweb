"""What the extract and the hazard maps say about one parcel, as plain data for the comparison of building rules.

Anything special about a parcel is a concern. Its scope says how far it reaches: "all" means that ordinary limits may
not apply at all, "distance" touches distances only, "extra" is one more point for the building office.
"""

import re

from .hazards import OPEN, check
from .models import Address, GeoState
from .oereb import sections
from .parcels import load
from .search import _by_parcel, _split, normalise

# Drawing two maps on top of each other leaves strips that are no second zone.
SLIVER_AREA, SLIVER_PERCENT = 5, 1
NOT_NEEDED = OPEN["Beurteilung_nicht_noetig"]
SCOPES = {
    "zone": "all",
    "heritage": "all",
    "hazard": "all",
    "lines": "distance",
    "water": "extra",
    "nature": "extra",
    "contaminated": "extra",
    "other": "extra",
}


def _is_sliver(entry, total):
    area = entry["area"]
    if area is None or area >= SLIVER_AREA:
        return False
    share = area / total * 100 if total else entry["percent"]
    return share is not None and share < SLIVER_PERCENT


def _concern(scope, title, text):
    return {"scope": scope, "title": title, "text": text}


def facts(egrid, allowed=True):
    """{"status": "ok" or "none", "number", "area", "date", "zones", "concerns", "asks"}. Holds no address."""
    number = Address.objects.filter(egrid=egrid).values_list("parcel", flat=True).first() or ""
    row, problem = load(egrid, allowed)
    concerns = _hazards(egrid, row)
    if not row:
        return {
            "status": "none",
            "problem": str(problem),
            "number": number,
            "area": None,
            "date": "",
            "zones": [],
            "concerns": concerns,
            "asks": "special",
        }
    found = sections(row.data)
    vague, zones = found["zone"]["vague"], []
    for key, scope in SCOPES.items():
        for entry in found[key]["entries"]:
            if key == "zone" and entry["base"]:
                if _is_sliver(entry, row.data["area"]):
                    continue
                if not vague:
                    zones.append({"text": entry["text"], "type_code": entry["type_code"]})
                if not entry["in_force"]:
                    text = "Diese Zone ist noch nicht in Kraft."
                    concerns.append(_concern("all", entry["text"], text))
                continue
            concerns.append(_concern(scope, entry["text"], entry["extent"]))
    for key, name in (("zone", "Besondere Pläne"), ("lines", "Baulinien und Gewässerraum")):
        missing = found[key]["no_data"]
        if missing or found[key]["unlisted"]:
            what = f"{name}: {', '.join(missing)}" if missing else name
            concerns.append(_concern("extra", what, "Dazu hat der Kanton im Auszug keine Daten."))
    heritage = found["heritage"]
    unknown = not heritage["entries"] and (heritage["no_data"] or heritage["unlisted"])
    return {
        "status": "ok",
        "problem": "",
        "number": number or row.data["number"],
        "area": row.data["area"],
        "date": row.data["created"] or row.fetched_at.date().isoformat(),
        "zones": [z for i, z in enumerate(zones) if z not in zones[:i]],
        "concerns": [c for i, c in enumerate(concerns) if c not in concerns[:i]],
        # Without a named zone nobody knows either whether there are two.
        "asks": "special" if not zones else "protected" if unknown else "",
    }


def _hazards(egrid, row):
    found = check(GeoState.load(), egrid, row.outline if row else [])
    if found["present"]:
        names = ", ".join(h["name"] for h in found["present"])
        return [_concern("all", f"Naturgefahren: {names}", "Betrifft mindestens einen Teil des Grundstücks.")]
    if not found["known"] or any(h["reason"] != NOT_NEEDED for h in found["open"]):
        text = "Hier ist nicht oder nicht fertig beurteilt, ob eine Gefahr besteht."
        return [_concern("extra", "Naturgefahren", text)]
    return []


def clear_match(street, parcel):
    """("found", E-GRID), ("several", "") when more than one parcel is meant, or ("unknown", "").

    The search page forgives slips, because people see what they choose. Here nobody looks, so words have to be equal.
    """
    if len([p for p in re.split(r"[,;/&+\n]|\bund\b", parcel or "") if re.search(r"\d", p)]) > 1:
        return "several", ""
    name, number = _split(normalise(street or ""))
    by_street = set()
    if name and number:
        rows = Address.objects.filter(street_search=name, number_search=number)
        by_street = set(rows.values_list("egrid", flat=True))
    by_parcel = {row["egrid"] for row in _by_parcel(normalise(parcel or ""))}
    found = by_parcel if (parcel or "").strip() else by_street
    if len(found) != 1 or "" in found or (by_street and by_street != found):
        return "unknown", ""
    return "found", found.pop()
