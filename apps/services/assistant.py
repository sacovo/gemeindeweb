"""Services for AI assistants."""

from django.urls import reverse

from apps.core.modules import is_enabled
from apps.mcp.tools import (
    READ_ONLY_ANNOTATIONS,
    ToolInputError,
    abs_url,
    department_facts,
    envelope,
    plain_text,
    render_result,
    str_arg,
)
from apps.search.engine import search as site_search

from .models import Service, Topic


def tool_get_service(request, site, args):
    slug = str_arg(args, "slug", max_length=160)
    query = str_arg(args, "query", max_length=160)
    if not slug and not query:
        raise ToolInputError("Provide either 'slug' or 'query'.")
    qs = Service.objects.published().select_related("department").prefetch_related("routes", "topics")
    service = qs.filter(slug=slug).first() if slug else None
    if service is None and query:
        service = qs.filter(title__iexact=query).first()
        if service is None:
            for hit in site_search(query, limit=10):
                if hit.model == "services.service":
                    service = qs.filter(pk=hit.object_id).first()
                    if service:
                        break
    if service is None:
        raise ToolInputError("No published service found for the given slug or query.")

    action_url = ""
    if service.online_form:
        action_url = abs_url(request, service.online_form.get_absolute_url())
    elif is_enabled("rooms") and service.room_settings.exists():
        action_url = abs_url(request, reverse("rooms"))
    elif is_enabled("reports") and service.report_settings.exists():
        action_url = abs_url(request, reverse("reports"))
    elif service.action_url:
        action_url = service.action_url

    routes = [
        {
            "kind": r.get_kind_display(),
            "title": r.title,
            "note": r.note,
            "requirements": r.requirement_list,
            "cost": r.cost,
            "duration": r.duration,
        }
        for r in service.routes.all()
    ]
    data = {
        "slug": service.slug,
        "title": service.title,
        "summary": service.summary,
        "description": plain_text(service.description),
        "requirements": service.requirement_list,
        "cost": service.cost,
        "duration": service.duration,
        "action": service.get_action_display(),
        "action_url": action_url,
        "routes": routes,
        "topics": [t.name for t in service.topics.all()],
        "department": department_facts(request, service.department),
        "reviewed_on": service.reviewed_on.isoformat() if service.reviewed_on else None,
        "url": abs_url(request, service.get_absolute_url()),
    }
    body = envelope(
        request,
        site,
        {"service": data},
        url_path=service.get_absolute_url(),
        data_date=service.reviewed_on,
    )
    return render_result(body, f"Dienstleistung: {service.title}")


def _service_hit(pk):
    service = Service.objects.published().filter(pk=pk).first()
    return service and {
        "title": service.title,
        "summary": service.summary,
        "date": service.reviewed_on.isoformat() if service.reviewed_on else None,
        "url": service.get_absolute_url(),
    }


def _topic_hit(pk):
    topic = Topic.objects.in_use().filter(pk=pk).first()
    return topic and {"title": topic.name, "summary": topic.intro, "url": topic.get_absolute_url()}


TOOLS = [
    {
        "name": "get_service",
        "position": 20,
        "title": "Get municipal service details",
        "description": (
            "Fetch requirements, fees, duration, routes, online form/portal links, and responsible department "
            "for a published municipal service by slug or German search query."
        ),
        "german_summary": "Zeigt Unterlagen, Kosten, Dauer, Kontakt und Link zu einer Dienstleistung.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "slug": {"type": "string", "description": "Service slug from search results."},
                "query": {"type": "string", "description": "Service name in German (if slug is unknown)."},
            },
            "additionalProperties": False,
        },
        "annotations": READ_ONLY_ANNOTATIONS,
        "handler": tool_get_service,
    },
]
SEARCH_HITS = {"services.service": _service_hit, "services.topic": _topic_hit}
