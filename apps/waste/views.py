from itertools import groupby

from django.shortcuts import get_object_or_404, render
from django.utils import timezone

from apps.core.ics import calendar_response

from .models import CollectionDate, WasteType, Zone


def current_zone(request):
    slug = request.GET.get("zone", request.COOKIES.get("zone", ""))
    return Zone.objects.filter(slug=slug).first() if slug else None


def index(request):
    zone = current_zone(request)
    upcoming = (
        CollectionDate.objects.for_zone(zone)
        .filter(date__gte=timezone.localdate())
        .select_related("waste_type", "zone")
    )
    show_all = request.GET.get("alle") == "1"
    rows = list(upcoming if show_all else upcoming[:14])
    months = [
        (items[0].date, [d.agenda_row for d in items])
        for items in (list(g) for _, g in groupby(rows, key=lambda d: (d.date.year, d.date.month)))
    ]
    context = {
        "zones": Zone.objects.all(),
        "zone": zone,
        "months": months,
        "show_all": show_all,
        "types": WasteType.objects.all(),
    }
    partial = request.htmx and request.htmx.target == "sammeltage"
    response = render(request, "waste/_dates.html" if partial else "waste/index.html", context)
    if "zone" in request.GET:
        response.set_cookie("zone", zone.slug if zone else "", max_age=365 * 86400, samesite="Lax", httponly=True)
    return response


def detail(request, slug):
    waste_type = get_object_or_404(WasteType, slug=slug)
    zone = current_zone(request)
    dates = waste_type.dates.for_zone(zone).filter(date__gte=timezone.localdate()).select_related("zone")[:8]
    rows = [{**d.agenda_row, "title": d.agenda_row["meta"], "meta": "", "url": ""} for d in dates]
    return render(request, "waste/detail.html", {"type": waste_type, "dates": rows, "zone": zone})


def calendar(request):
    zone = Zone.objects.filter(slug=request.GET.get("zone", "")).first()
    dates = CollectionDate.objects.for_zone(zone).filter(date__gte=timezone.localdate())
    events = [
        {
            "uid": f"waste-{d.date:%Y%m%d}-{d.waste_type.slug}-{d.zone.slug if d.zone else 'alle'}",
            "title": d.waste_type.name + (f" ({d.zone})" if d.zone and not zone else ""),
            "start": d.date,
            "description": d.note,
        }
        for d in dates.select_related("waste_type", "zone")
    ]
    name = f"Entsorgung {zone}" if zone else "Entsorgung"
    return calendar_response(name, events, "entsorgung.ics", request.get_host().split(":")[0])
