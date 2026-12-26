"""News and events for AI assistants. Only entries where somebody said that they hold no personal data."""

from django.urls import reverse

from apps.mcp.tools import READ_ONLY_ANNOTATIONS, abs_url, envelope, int_arg, plain_text, render_result

from .models import Article, Event


def tool_list_events(request, site, args):
    limit = int_arg(args, "limit", 15, min_value=1, max_value=30)
    events_qs = Event.objects.upcoming().filter(personal_data="no")[:limit]
    events = [
        {
            "title": e.title,
            "starts_on": e.starts_on.isoformat(),
            "ends_on": e.ends_on.isoformat() if e.ends_on else None,
            "location": e.location,
            "organiser": e.organiser,
            "description": plain_text(e.description, max_length=600),
            "url": abs_url(request, e.get_absolute_url()),
        }
        for e in events_qs
    ]
    body = envelope(
        request,
        site,
        {"events": events},
        url_path=reverse("events"),
    )
    return render_result(body, f"{len(events)} Veranstaltungen gefunden.")


def tool_list_news(request, site, args):
    limit = int_arg(args, "limit", 10, min_value=1, max_value=20)
    articles_qs = Article.objects.published().filter(personal_data="no")[:limit]
    articles = [
        {
            "title": a.title,
            "published_on": a.published_on.isoformat(),
            "text": plain_text(a.body, max_length=800),
            "url": abs_url(request, a.get_absolute_url()),
        }
        for a in articles_qs
    ]
    body = envelope(
        request,
        site,
        {"articles": articles},
        url_path=reverse("articles"),
    )
    return render_result(body, f"{len(articles)} Neuigkeiten gefunden.")


def _article_hit(pk):
    article = Article.objects.published().filter(personal_data="no").filter(pk=pk).first()
    return article and {
        "title": article.title,
        "date": article.published_on.isoformat(),
        "url": article.get_absolute_url(),
    }


def _event_hit(pk):
    event = Event.objects.upcoming().filter(personal_data="no").filter(pk=pk).first()
    return event and {
        "title": event.title,
        "summary": event.location,
        "date": event.starts_on.isoformat(),
        "url": event.get_absolute_url(),
    }


TOOLS = [
    {
        "name": "list_events",
        "position": 40,
        "title": "List upcoming events",
        "description": "List upcoming public events without personal data.",
        "german_summary": "Listet kommende Veranstaltungen ohne Personendaten.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "minimum": 1, "maximum": 30, "default": 15},
            },
            "additionalProperties": False,
        },
        "annotations": READ_ONLY_ANNOTATIONS,
        "handler": tool_list_events,
    },
    {
        "name": "list_news",
        "position": 50,
        "title": "List latest news",
        "description": "List latest published municipal news articles without personal data.",
        "german_summary": "Listet aktuelle Neuigkeiten ohne Personendaten.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "minimum": 1, "maximum": 20, "default": 10},
            },
            "additionalProperties": False,
        },
        "annotations": READ_ONLY_ANNOTATIONS,
        "handler": tool_list_news,
    },
]
SEARCH_HITS = {"news.article": _article_hit, "news.event": _event_hit}
