"""Reads the official extract (federal XML format, version 2) into plain data and sorts it for readers.

What the extract does not say is never turned into "none": a topic can have entries, be free of entries,
have no data yet, or not appear at all.
"""

import re
import xml.etree.ElementTree as ET
from datetime import datetime
from urllib.parse import urlsplit

from apps.search.engine import fold

from .address import SourceError

LIMIT = 5_000_000


def safe_url(value):
    """Only web links. Some cantons put several into one field, separated by semicolons."""
    url = str(value or "").split(";")[0].strip()
    if len(url) > 500 or re.search(r"[\s\x00-\x1f\x7f\\]", url):
        return ""
    try:
        parts = urlsplit(url)
    except ValueError:
        return ""
    return url if parts.scheme in ("http", "https") and parts.hostname and "@" not in parts.netloc else ""


def _name(node):
    return node.tag.rpartition("}")[2]


def _all(node, name):
    return [child for child in node if _name(child) == name] if node is not None else []


def _one(node, *path):
    for name in path:
        node = next(iter(_all(node, name)), None)
    return node


def _value(node, *path):
    found = _one(node, *path)
    return " ".join((found.text or "").split()) if found is not None else ""


def _text(node, *path, limit=4000):
    """Texts come in several languages. German first, otherwise whatever there is."""
    found = _one(node, *path)
    if found is None:
        return ""
    texts = {}
    for entry in found.iter():
        if _name(entry) == "LocalisedText":
            texts.setdefault(_value(entry, "Language"), _value(entry, "Text"))
    return (texts.get("de") or next(filter(None, texts.values()), ""))[:limit]


def _number(node, name):
    try:
        value = float(_value(node, name))
    except ValueError:
        return None
    return value if 0 <= value < 1e12 else None


def _day(text):
    try:
        return datetime.fromisoformat(re.sub(r"(\.\d{6})\d+", r"\1", text)).date().isoformat()
    except ValueError:
        return ""


def _theme(node):
    return {"code": _value(node, "Code")[:120], "subcode": _value(node, "SubCode")[:120], "text": _text(node, "Text")}


def _document(node):
    return {
        "kind": _value(node, "Type", "Code"),
        "title": _text(node, "Title", limit=300),
        "number": _text(node, "OfficialNumber", limit=60),
        "url": safe_url(_text(node, "TextAtWeb")),
        "in_force": _value(node, "Lawstatus", "Code") in ("", "inForce"),
    }


def _restriction(node):
    return {
        "theme": _theme(_one(node, "Theme")),
        "text": _text(node, "LegendText", limit=300),
        "type_code": _value(node, "TypeCode")[:60],
        "in_force": _value(node, "Lawstatus", "Code") == "inForce",
        "status": _text(node, "Lawstatus", "Text", limit=100),
        "area": _number(node, "AreaShare"),
        "length": _number(node, "LengthShare"),
        "points": _number(node, "NrOfPoints"),
        "percent": _number(node, "PartInPercent"),
        "office": _text(node, "ResponsibleOffice", "Name", limit=200),
        "office_url": safe_url(_text(node, "ResponsibleOffice", "OfficeAtWeb")),
        "documents": [_document(d) for d in _all(node, "LegalProvisions")[:60]],
    }


def parse(body, egrid):
    """Takes only the fields listed here. An extract that is incomplete or about another parcel is refused."""
    try:
        text = body.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise SourceError("Der Auszug ist unlesbar.") from error
    # Entities need a document type, and a real extract has none. So nothing can be loaded or blown up.
    if "<!DOCTYPE" in text or "<!ENTITY" in text:
        raise SourceError("Der Auszug ist nicht im erwarteten Format.")
    try:
        root = ET.fromstring(text)
    except (ET.ParseError, ValueError) as error:
        raise SourceError("Der Auszug ist unlesbar.") from error
    extract = _one(root, "Extract")
    estate = _one(extract, "RealEstate")
    if _name(root) != "GetExtractByIdResponse" or estate is None:
        raise SourceError("Der Auszug ist nicht im erwarteten Format.")
    if _value(estate, "EGRID") != egrid:
        raise SourceError("Der Auszug gehört zu einem anderen Grundstück.")
    themes = {
        "concerned": [_theme(t) for t in _all(extract, "ConcernedTheme")],
        "clear": [_theme(t) for t in _all(extract, "NotConcernedTheme")],
        "no_data": [_theme(t) for t in _all(extract, "ThemeWithoutData")],
    }
    restrictions = [_restriction(r) for r in _all(estate, "RestrictionOnLandownership")[:500]]
    if not themes["concerned"] + themes["clear"]:
        raise SourceError("Der Auszug ist unvollständig.")
    listed = {(r["theme"]["code"], r["theme"]["subcode"]) for r in restrictions}
    # The two parts of an extract must agree. Otherwise entries are missing, and we would hide them.
    if any(t["code"] not in {code for code, _ in listed} for t in themes["concerned"]):
        raise SourceError("Der Auszug ist unvollständig.")
    authority = _one(extract, "PLRCadastreAuthority")
    return {
        "egrid": egrid,
        "number": _value(estate, "Number")[:40],
        "kind": _text(estate, "Type", "Text", limit=100),
        "area": _number(estate, "LandRegistryArea"),
        "created": _day(_value(extract, "CreationDate")),
        "survey": _day(_value(extract, "UpdateDateCS")),
        "themes": themes,
        "restrictions": restrictions,
        "general": [t for t in (_text(g, limit=6000) for g in _all(extract, "GeneralInformation")) if t]
        or [_text(extract, "GeneralInformation", limit=6000)],
        "disclaimers": [
            {"title": _text(d, "Title", limit=300), "text": _text(d, "Content", limit=6000)}
            for d in _all(extract, "Disclaimer")
        ],
        "authority": _text(authority, "Name", limit=200),
        "authority_url": safe_url(_text(authority, "OfficeAtWeb")),
    }


# Key, heading, short explanation, and the words in the theme that belong to it. The first match counts.
TOPICS = [
    (
        "zone",
        "Zone und Nutzung",
        "Die Zone legt fest, wofür der Boden bestimmt ist, zum Beispiel zum Wohnen, für Gewerbe oder Landwirtschaft. "
        "Was sie im Einzelnen erlaubt, steht in der Bau- und Nutzungsordnung.",
        r"nutzungsplan|planungszone|quartier|gestaltungsplan|bausperre",
    ),
    (
        "lines",
        "Baulinien und Abstände",
        "Baulinien halten Platz frei, etwa für Strassen, Bahnen, Leitungen, Gewässer oder Wald.",
        r"baulinie|projektierungszone|abstandslinie|gewaesserraum|gewaesserabstand|waldgrenze",
    ),
    (
        "water",
        "Schutz des Grundwassers",
        "Schutzzonen und Schutzbereiche bewahren das Trinkwasser vor Verschmutzung.",
        r"grundwasser|gewaesserschutz",
    ),
    (
        "nature",
        "Schutz von Natur und Landschaft",
        "Geschützt sind zum Beispiel seltene Lebensräume, Waldreservate oder besondere Landschaften.",
        r"natur(?!gefahr)|biodivers|botanisch|geologisch|waldreservat|landschaft",
    ),
    (
        "heritage",
        "Schutz von Gebäuden und Fundstellen",
        "Betrifft Gebäude, Ortsbilder und archäologische Fundstellen von besonderem Wert.",
        r"denkmal|kulturobjekt|bauinventar|archaeolog|ortsbild",
    ),
    (
        "noise",
        "Lärm",
        "Die Empfindlichkeitsstufe sagt, wie viel Lärm hier zulässig ist: Stufe I ist die ruhigste, Stufe IV die "
        "lauteste.",
        r"laerm",
    ),
    (
        "contaminated",
        "Belastete Standorte",
        "Das sind Orte mit Abfällen oder Schadstoffen im Boden, zum Beispiel frühere Deponien und Betriebe. "
        "Ein Eintrag heisst nicht automatisch, dass etwas saniert werden muss.",
        r"belastet",
    ),
    ("hazard", "Naturgefahren", "", r"naturgefahr|gefahrengebiet|gefahrenkarte|ueberflutung"),
    ("other", "Weitere Einträge", "", r""),
]
ORDER = ["hazard", "contaminated", "noise", "lines", "water", "heritage", "nature", "zone", "other"]
PATTERNS = {key: re.compile(pattern) for key, _, _, pattern in TOPICS}
IN_LEGEND = {
    "hazard": re.compile(r"gefahrenzone|gefahrengebiet|naturgefahr|hochwasser|\bhwz\b|ueberflut"),
    "lines": re.compile(r"baulinie|gewaesserraum|waldgrenze"),
    "heritage": re.compile(
        r"kulturobjekt|kulturgut|kulturdenkmal|denkmal|substanzschutz|volumenschutz|ortsbild|archaeolog|schuetzenswert"
        r"|erhaltenswert"
    ),
    "nature": re.compile(r"naturobjekt|naturschutz|landschaftsschutz"),
}


def topic(theme, legend=""):
    words = fold(f"{theme['code']} {theme['subcode']} {theme['text']}")
    key = next(k for k in ORDER if PATTERNS[k].search(words))
    if key in ("zone", "nature") and legend:
        # Many cantons keep protected buildings, building lines or flood zones in the zoning plan.
        return next((k for k, pattern in IN_LEGEND.items() if pattern.search(fold(legend))), key)
    return key


def is_base_zone(restriction):
    """The zone itself, as opposed to rules laid over it. First digit 1 to 4 in the federal code for land use."""
    if restriction["theme"]["subcode"]:
        return "grundnutzung" in restriction["theme"]["subcode"].lower()
    return bool(re.match(r"[A-Z]?[1-4]\d{3,}", restriction["type_code"]))


def extent(restriction, total):
    """How much of the parcel is concerned, in one short sentence."""
    area, percent = restriction["area"], restriction["percent"]
    if percent is None and area is not None and total:
        percent = area / total * 100
    if percent is not None:
        if percent >= 99.95:
            return "Gilt für das ganze Grundstück."
        if percent >= 99:
            return "Gilt für fast das ganze Grundstück."
        if percent < 1:
            size = f"{area:.0f} m², " if area else ""
            return f"Gilt für {size}weniger als 1 % der Fläche."
        return f"Gilt für rund {percent:.0f} % der Fläche."
    if area is not None:
        return f"Gilt für {area:.0f} m²."
    if restriction["length"] is not None:
        return f"Verläuft auf {restriction['length']:.0f} m über das Grundstück."
    if restriction["points"] is not None:
        return "Im Plan als Punkt eingetragen."
    return "Betrifft dieses Grundstück."


def _provisions(documents):
    """One link per title: the documents that define the restriction, not the general laws."""
    found = {}
    for d in documents:
        if d["kind"] == "LegalProvision" and d["url"]:
            found.setdefault(d["title"] or "Dokument", d)
    return list(found.values())


def sections(data):
    """The extract by topic, for the page. Hazards are left to the page, because a second source adds to them."""
    result = {
        key: {"key": key, "title": title, "about": about, "entries": [], "clear": [], "no_data": [], "unlisted": False}
        for key, title, about, _ in TOPICS
    }
    for restriction in data["restrictions"]:
        entry = {
            **restriction,
            "text": restriction["text"] or restriction["theme"]["text"],
            "extent": extent(restriction, data["area"]),
            "base": is_base_zone(restriction),
            "links": _provisions(restriction["documents"]),
        }
        result[topic(restriction["theme"], restriction["text"])]["entries"].append(entry)
    for state in ("clear", "no_data"):
        for theme in data["themes"][state]:
            texts = result[topic(theme)][state]
            if theme["text"] and theme["text"] not in texts:
                texts.append(theme["text"])
    for section in result.values():
        section["entries"].sort(key=lambda e: (not e["base"], -(e["area"] or 0)))
        section["unlisted"] = not (section["entries"] or section["clear"] or section["no_data"])
    # Some cantons only name the layer ("Grundnutzung"), not the zone.
    named = [e for e in result["zone"]["entries"] if e["base"] and "grundnutzung" not in e["text"].lower()]
    result["zone"]["vague"] = bool(result["zone"]["entries"]) and not named
    return result


def laws(data):
    """Every document of the extract once."""
    found = {}
    for restriction in data["restrictions"]:
        for d in restriction["documents"]:
            if d["url"]:
                found.setdefault(d["url"], d)
    return sorted(found.values(), key=lambda d: (d["kind"] == "Law", d["title"]))


def zones(data):
    """Names of the zones, largest first, for the clerk."""
    entries = sections(data)["zone"]["entries"]
    names = [
        e["text"]
        for e in entries
        if e["base"] and "grundnutzung" not in e["text"].lower() and "weniger als 1 %" not in e["extent"]
    ]
    return list(dict.fromkeys(names))
