"""Waste collection for AI assistants."""

from datetime import timedelta

from django.db.models import Q
from django.urls import reverse
from django.utils import timezone

from apps.mcp.tools import READ_ONLY_ANNOTATIONS, ToolInputError, abs_url, envelope, int_arg, render_result, str_arg

from .models import CollectionDate, WasteType, Zone


def tool_next_collections(request, site, args):
    zone_input = str_arg(args, "zone", max_length=60)
    waste_input = str_arg(args, "waste_type", max_length=100)
    days = int_arg(args, "days", 30, min_value=1, max_value=90)
    limit = int_arg(args, "limit", 15, min_value=1, max_value=30)
    today = timezone.localdate()
    end = today + timedelta(days=days)

    zone = None
    if zone_input:
        zone = Zone.objects.filter(Q(slug__iexact=zone_input) | Q(name__iexact=zone_input)).first()
        if not zone:
            zones = list(Zone.objects.values_list("name", flat=True))
            raise ToolInputError(f"Unknown zone '{zone_input}'. Available zones: {', '.join(zones) or 'none'}.")

    qs = (
        CollectionDate.objects.for_zone(zone)
        .filter(date__gte=today, date__lte=end)
        .select_related("waste_type", "zone")
        .order_by("date", "waste_type__name")
    )
    if waste_input:
        qs = qs.filter(Q(waste_type__slug__iexact=waste_input) | Q(waste_type__name__icontains=waste_input))

    collections = [
        {
            "date": c.date.isoformat(),
            "waste_type": c.waste_type.name,
            "zone": c.zone.name if c.zone else "Ganze Gemeinde",
            "note": c.note,
            "url": abs_url(request, c.waste_type.get_absolute_url()),
        }
        for c in qs[:limit]
    ]
    available_zones = [{"name": z.name, "slug": z.slug, "description": z.description} for z in Zone.objects.all()]
    body = envelope(
        request,
        site,
        {
            "zone_filter": zone.name if zone else None,
            "available_zones": available_zones,
            "collections": collections,
            "calendar_url": abs_url(request, reverse("waste_calendar")),
        },
        url_path=reverse("waste"),
    )
    return render_result(body, f"{len(collections)} bevorstehende Sammeltage.")


def _waste_type_hit(pk):
    waste = WasteType.objects.filter(pk=pk).first()
    return waste and {"title": waste.name, "url": waste.get_absolute_url()}


TOOLS = [
    {
        "name": "next_collections",
        "position": 30,
        "title": "Next waste collection dates",
        "description": "List upcoming waste collection dates, optionally filtered by zone name/slug or waste type.",
        "german_summary": "Nennt die nächsten Abfuhrdaten, optional nach Zone oder Abfallart.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "zone": {"type": "string", "description": "Optional zone name or slug."},
                "waste_type": {"type": "string", "description": "Optional waste type (e.g. 'Papier', 'Kehricht')."},
                "days": {"type": "integer", "minimum": 1, "maximum": 90, "default": 30},
                "limit": {"type": "integer", "minimum": 1, "maximum": 30, "default": 15},
            },
            "additionalProperties": False,
        },
        "annotations": READ_ONLY_ANNOTATIONS,
        "handler": tool_next_collections,
    },
]
SEARCH_HITS = {"waste.wastetype": _waste_type_hit}
