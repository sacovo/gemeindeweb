"""Council business and sessions for AI assistants. Only entries that hold no personal data."""

from django.db.models import Prefetch, Q
from django.urls import reverse
from django.utils import timezone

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
from apps.pii.check import check_text

from .models import Business, BusinessDocument, Session


def _agenda(session):
    """Nobody is asked whether an agenda names private people, so our own check decides here."""
    text = plain_text(session.agenda, max_length=1500)
    if check_text(session.agenda).level in ("warning", "unread"):
        return "Die Traktanden stehen auf der Website."
    return text


def tool_list_council_business(request, site, args):
    query = str_arg(args, "query", max_length=160)
    kind = str_arg(args, "kind", max_length=60)
    limit = int_arg(args, "limit", 15, min_value=1, max_value=20)
    docs_qs = BusinessDocument.objects.not_expired().filter(personal_data="no")
    qs = (
        Business.objects.not_expired()
        .filter(personal_data="no")
        .prefetch_related(
            Prefetch("documents", queryset=docs_qs),
            "sessions",
        )
    )
    if query:
        qs = qs.filter(Q(title__icontains=query) | Q(number__startswith=query))
    if kind:
        qs = qs.filter(kind__iexact=kind)
    items = []
    for b in qs[:limit]:
        items.append(
            {
                "number": b.number,
                "title": b.title,
                "kind": b.kind,
                "date": b.date.isoformat(),
                "summary": plain_text(b.summary, max_length=600),
                "documents": [{"title": d.title} for d in b.documents.all()],
                "url": abs_url(request, b.get_absolute_url()),
            }
        )
    body = envelope(
        request,
        site,
        {"business": items},
        url_path=reverse("business_list"),
    )
    return render_result(body, f"{len(items)} Geschäfte gefunden.")


def tool_get_session(request, site, args):
    session_id = args.get("session_id")
    if session_id is not None:
        if isinstance(session_id, bool) or not isinstance(session_id, int):
            raise ToolInputError("Parameter 'session_id' must be an integer.")
        session = Session.objects.filter(pk=session_id, is_cancelled=False).first()
    else:
        session = Session.objects.upcoming().first()
    if session is None:
        body = envelope(
            request,
            site,
            {"session": None, "message": "Zurzeit ist keine kommende Sitzung erfasst."},
            url_path=reverse("politics"),
        )
        return render_result(body, "Keine kommende Sitzung erfasst.")

    business_items = [
        {
            "number": b.number,
            "title": b.title,
            "kind": b.kind,
            "summary": plain_text(b.summary, max_length=400),
            "url": abs_url(request, b.get_absolute_url()),
        }
        for b in session.business.not_expired().filter(personal_data="no")
    ]
    local_dt = timezone.localtime(session.starts_at)
    body = envelope(
        request,
        site,
        {
            "session": {
                "id": session.pk,
                "title": session.title,
                "starts_at": local_dt.isoformat(),
                "date": local_dt.date().isoformat(),
                "time": local_dt.strftime("%H.%M"),
                "location": session.location,
                "agenda": _agenda(session),
                "business": business_items,
                "url": abs_url(request, session.get_absolute_url()),
            },
            "calendar_url": abs_url(request, reverse("politics_calendar")),
        },
        url_path=session.get_absolute_url(),
        data_date=local_dt.date(),
    )
    return render_result(body, f"Sitzung: {session.title} ({local_dt:%d.%m.%Y}).")


def _business_hit(pk):
    business = Business.objects.not_expired().filter(personal_data="no").filter(pk=pk).first()
    return business and {
        "title": business.title,
        "summary": f"{business.kind} {business.number}",
        "date": business.date.isoformat(),
        "url": business.get_absolute_url(),
    }


def _session_hit(pk):
    session = Session.objects.filter(pk=pk, is_cancelled=False).first()
    return session and {
        "title": str(session),
        "summary": session.location,
        "date": session.local_date.isoformat(),
        "url": session.get_absolute_url(),
    }


TOOLS = [
    {
        "name": "list_council_business",
        "position": 60,
        "title": "List council business",
        "description": "List municipal council/assembly business items without personal data.",
        "german_summary": "Listet Ratsgeschäfte ohne Personendaten.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Optional title substring or business number."},
                "kind": {"type": "string", "description": "Optional business type."},
                "limit": {"type": "integer", "minimum": 1, "maximum": 20, "default": 15},
            },
            "additionalProperties": False,
        },
        "annotations": READ_ONLY_ANNOTATIONS,
        "handler": tool_list_council_business,
    },
    {
        "name": "get_session",
        "position": 70,
        "title": "Get council/assembly session",
        "description": (
            "Return the next upcoming council or municipal assembly session (or a specific session by ID) "
            "including agenda and linked public business items without personal data."
        ),
        "german_summary": "Zeigt die nächste Sitzung oder Gemeindeversammlung mit Traktanden.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "session_id": {"type": "integer", "description": "Optional session ID."},
            },
            "additionalProperties": False,
        },
        "annotations": READ_ONLY_ANNOTATIONS,
        "handler": tool_get_session,
    },
]
SEARCH_HITS = {"politics.business": _business_hit, "politics.session": _session_hit}
