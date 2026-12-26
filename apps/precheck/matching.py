"""Finds the zone of the commune for what the official extract says. Exactly one, or none.

The extract gives a code and a text such as "Wohnzone 2 [W2]". Spelling may differ, but every part has to lead to the
same zone. Whatever remains unclear is for the building office.
"""

import re

from apps.search.engine import fold

ROMAN = {"i": "1", "ii": "2", "iii": "3", "iv": "4", "v": "5"}


def norm(text):
    """Wohnzone II, WOHNZONE 2 and wohnzone-2 are the same."""
    words = re.findall(r"[a-z]+|[0-9]+", fold(text or "").replace("ß", "ss"))
    return "".join(ROMAN.get(w, w) for w in words)


def type_codes(zone):
    return {norm(c) for c in re.split(r"[,;\s]+", zone.type_codes) if norm(c)}


def names(zone):
    """Every spelling that means this zone."""
    name, code = norm(zone.name), norm(zone.code)
    found = {name, code, *map(norm, zone.aliases.splitlines())}
    if code:
        # "Wohnzone 2 [W2]", "W2 Wohnzone 2", "Zone W2" and "Wohnzone W2"
        found |= {name + code, code + name, "zone" + code, name.rstrip("0123456789") + code}
    return found - {""}


def overlap(a, b):
    return bool(names(a) & names(b) or type_codes(a) & type_codes(b))


def _by_text(text, zones):
    whole = [z for z in zones if norm(text) in names(z)]
    if whole:
        return whole
    parts = [norm(p) for p in re.split(r"[\[\](){}]", text) if norm(p)]
    if len(parts) < 2:
        return []
    # "Wohnzone 2 [W2a]" is not W2: a part that nobody knows makes the whole text unknown.
    hits = [[z for z in zones if part in names(z)] for part in parts]
    return list({z.pk: z for zones_of_part in hits for z in zones_of_part}.values()) if all(hits) else []


def _contradicts(text, zone):
    """True when a text we do not know names another number or another short form than the zone of its code."""
    known = names(zone)
    digits = set(re.findall(r"\d+", " ".join(known)))
    if set(re.findall(r"\d+", norm(text))) - digits:
        return True
    short = re.findall(r"\[([^\]]+)\]|\(([^)]+)\)|\b([A-Z][A-Za-z]{0,3}\d+[a-z]?|[A-Z]{2,5})\b", text)
    return any(norm(part) not in known for parts in short for part in parts if part)


def match(text, type_code, zones):
    """The zone, or None."""
    by_text = _by_text(text, zones)
    code = norm(type_code)
    by_code = [z for z in zones if code and code in type_codes(z)]
    if by_code:
        zone = by_code[0]
        clear = [z.pk for z in by_text] == [zone.pk] or (not by_text and not _contradicts(text, zone))
        return zone if len(by_code) == 1 and clear else None
    # The office entered codes for this zone, and this one is not among them.
    if code and any(type_codes(z) for z in by_text):
        return None
    return by_text[0] if len(by_text) == 1 else None
