"""One parcel for assistants: open data only, the same as on the page. Owners are in no source we use."""

import logging

from django.core.cache import cache
from django.urls import reverse

from apps.core.models import SiteConfig
from apps.forms.spam import limited
from apps.mcp.tools import READ_ONLY_ANNOTATIONS, envelope, render_result, str_arg

from . import parcels
from .facts import facts
from .models import GeoState
from .search import search

logger = logging.getLogger(__name__)
# New extracts per hour. Many people share the address of one assistant, and the canton must not get flooded.
PER_CALLER, FOR_ALL = 60, 200
NOTE = (
    "Diese Angaben sagen nicht, ob etwas gebaut werden darf. Rechtlich massgebend sind die Pläne und Vorschriften. "
    "Fragen beantwortet die Bauverwaltung."
)


def _may_look_up(request, egrid):
    if parcels.cached(egrid) is not None:
        return True
    if limited(request, "geo-assistant", PER_CALLER):
        return False
    try:
        cache.add("geo:assistants", 0, 60 * 60)
        return cache.incr("geo:assistants") <= FOR_ALL
    except Exception as error:
        logger.warning("Limit for assistants skipped: %s", type(error).__name__)
        return True


def parcel_facts(request, query):
    """A clear match gives the facts, anything else a list to choose from."""
    state = GeoState.load()
    if not state.belongs_to(SiteConfig.load()):
        return {"parcel": None, "choices": [], "note": "Die Adressen der Gemeinde sind noch nicht geladen."}
    found = search(query, limit=10)
    rows = [r for r in found["rows"] if r["egrid"]]
    egrids = {r["egrid"] for r in rows}
    if len(egrids) != 1 or found["more"] or found["missing"]:
        choices = [f"{r['title']}, {r['note']}" for r in rows]
        note = "Mehrere Treffer. Bitte genauer fragen." if choices else "Nichts gefunden, zum Beispiel unbebautes Land."
        return {"parcel": None, "choices": choices, "note": note}
    egrid = egrids.pop()
    known = facts(egrid, _may_look_up(request, egrid))
    parcel = {
        "number": known["number"],
        "egrid": egrid,
        "area_m2": known["area"],
        "extract_date": known["date"],
        "zones": [z["text"] for z in known["zones"]],
        "restrictions": [{"what": c["title"], "extent": c["text"]} for c in known["concerns"]],
        "problem": known["problem"],
    }
    return {"parcel": parcel, "choices": [], "note": NOTE}


def tool_get_parcel(request, site, args):
    query = str_arg(args, "address_or_number", required=True, max_length=100)
    payload = parcel_facts(request, query)
    body = envelope(request, site, payload, url_path=reverse("parcel"))
    return render_result(body, "Angaben zum Grundstück." if payload["parcel"] else payload["note"])


TOOLS = [
    {
        "name": "get_parcel",
        "position": 140,
        "title": "What applies to a parcel",
        "description": (
            "Return zone, area, public-law restrictions and natural hazards of one parcel from official open data. "
            "Never owners, and never whether something may be built."
        ),
        "german_summary": "Zeigt Zone, Einschränkungen und Naturgefahren eines Grundstücks. Nie, wem es gehört.",
        "requires_module": "parcel",
        "inputSchema": {
            "type": "object",
            "properties": {
                "address_or_number": {"type": "string", "description": "Street and house number, or parcel number."}
            },
            "required": ["address_or_number"],
            "additionalProperties": False,
        },
        "annotations": READ_ONLY_ANNOTATIONS,
        "handler": tool_get_parcel,
    },
]
