"""The website's search for AI assistants. Every hit is checked again by the app it comes from."""

from django.urls import reverse

from apps.core.registration import declared_modules
from apps.mcp.tools import READ_ONLY_ANNOTATIONS, abs_url, envelope, int_arg, render_result, str_arg

from .engine import search


def _verified(request, hit):
    """The index may be out of date and does not know every rule. A kind that no app vouches for is left out."""
    checks = {}
    for module in declared_modules("assistant"):
        checks |= getattr(module, "SEARCH_HITS", {})
    check = checks.get(hit.model)
    facts = check(hit.object_id) if check else None
    if facts is None:
        return None
    return {
        "kind": hit.kind,
        "title": facts["title"],
        "summary": facts.get("summary", hit.summary),
        "date": facts.get("date", hit.date.isoformat() if hit.date else None),
        "url": abs_url(request, facts["url"]),
    }


def tool_search(request, site, args):
    query = str_arg(args, "query", required=True, max_length=200)
    limit = int_arg(args, "limit", 10, min_value=1, max_value=20)
    results = []
    for hit in search(query, limit=30):
        item = _verified(request, hit)
        if item:
            results.append(item)
        if len(results) >= limit:
            break
    body = envelope(request, site, {"query": query, "results": results}, url_path=reverse("search"))
    return render_result(body, f"{len(results)} Treffer für die Suche.")


TOOLS = [
    {
        "name": "search",
        "position": 10,
        "title": "Search municipal website",
        "description": (
            "Search published public content of the municipality (services, topics, pages, news, events, "
            "council business, waste types, departments, public notices without personal data). "
            "German queries work best."
        ),
        "german_summary": "Durchsucht veröffentlichte Inhalte der Gemeinde ohne Personendaten.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Search term in German (e.g. 'Umzug melden', 'Hund')."},
                "limit": {"type": "integer", "minimum": 1, "maximum": 20, "default": 10},
            },
            "required": ["query"],
            "additionalProperties": False,
        },
        "annotations": READ_ONLY_ANNOTATIONS,
        "handler": tool_search,
    },
]
