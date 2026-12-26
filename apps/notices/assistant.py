"""Official notices for AI assistants.

Owner decision: a notice with personal data never appears in the search, and the list names only its kind, the place
without parcel and house number, the deadline and the link.
"""

import re

from django.urls import reverse

from apps.mcp.tools import (
    READ_ONLY_ANNOTATIONS,
    ToolInputError,
    abs_url,
    envelope,
    int_arg,
    plain_text,
    render_result,
    str_arg,
)

from .models import Notice

_PARCEL_RE = re.compile(
    r"\b(?:Parzelle|Parz\.?|Grundbuch|GB|Kataster|E-GRID)\s*[:.]?\s*[A-Za-z0-9./-]+",
    re.IGNORECASE,
)
_HOUSE_NUM_RE = re.compile(r"\b(?:Nr\.?\s*)?\d+[a-zA-Z]?(?:\s*[-/]\s*\d+[a-zA-Z]?)?\b")


def strip_location_details(location, fallback=""):
    """Keep only street or area name: strip parcel numbers, E-GRIDs, and house numbers."""
    text = _PARCEL_RE.sub("", location or "")
    text = _HOUSE_NUM_RE.sub("", text)
    parts = [re.sub(r"\s+", " ", part).strip(" ,;-–./") for part in text.split(",")]
    cleaned = ", ".join(part for part in parts if part and len(part) > 1)
    return cleaned or fallback


def tool_list_notices(request, site, args):
    kind = str_arg(args, "kind", max_length=20)
    limit = int_arg(args, "limit", 20, min_value=1, max_value=30)
    qs = Notice.objects.public()
    if kind:
        valid_kinds = {k for k, _ in Notice.Kind.choices}
        if kind not in valid_kinds:
            raise ToolInputError(f"Unknown notice kind '{kind}'. Valid values: {', '.join(sorted(valid_kinds))}.")
        qs = qs.filter(kind=kind)

    items = []
    for n in qs[:limit]:
        if n.contains_personal_data:
            # Owner decision: only kind, stripped place (no parcel/house number), deadline, and link.
            items.append(
                {
                    "kind": n.get_kind_display(),
                    "place": strip_location_details(n.location, fallback=site.name),
                    "published_on": n.published_on.isoformat() if n.published_on else None,
                    "deadline": n.deadline.isoformat() if n.deadline else None,
                    "contains_personal_data": True,
                    "note": "Details mit Personendaten werden nicht ausgegeben. Öffnen Sie den Link.",
                    "url": abs_url(request, n.get_absolute_url()),
                }
            )
        else:
            items.append(
                {
                    "kind": n.get_kind_display(),
                    "title": n.title,
                    "place": n.location,
                    "text": plain_text(n.body, max_length=800),
                    "published_on": n.published_on.isoformat() if n.published_on else None,
                    "deadline": n.deadline.isoformat() if n.deadline else None,
                    "contains_personal_data": False,
                    "url": abs_url(request, n.get_absolute_url()),
                }
            )
    body = envelope(
        request,
        site,
        {"notices": items},
        url_path=reverse("notices"),
    )
    return render_result(body, f"{len(items)} aktuelle amtliche Mitteilungen.")


def _notice_hit(pk):
    notice = Notice.objects.public().filter(pk=pk, contains_personal_data=False).first()
    return notice and {
        "title": notice.title,
        "summary": notice.get_kind_display(),
        "date": notice.published_on.isoformat(),
        "url": notice.get_absolute_url(),
    }


TOOLS = [
    {
        "name": "list_notices",
        "position": 80,
        "title": "List active official notices",
        "description": (
            "List currently public official notices and deadlines. For notices flagged as containing personal data, "
            "only notice kind, general area (no parcel or house number), deadline, and website link are returned."
        ),
        "german_summary": (
            "Listet aktuelle amtliche Mitteilungen; bei Personendaten nur Art, Gebiet ohne Parzellen- oder "
            "Hausnummer, Frist und Link."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "kind": {
                    "type": "string",
                    "description": "Optional filter: baugesuch, beschluss, abstimmung, verkehr, andere.",
                },
                "limit": {"type": "integer", "minimum": 1, "maximum": 30, "default": 20},
            },
            "additionalProperties": False,
        },
        "annotations": READ_ONLY_ANNOTATIONS,
        "handler": tool_list_notices,
    },
]
SEARCH_HITS = {"notices.notice": _notice_hit}
