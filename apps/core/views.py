from django.http import HttpResponse
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone

from apps.news.models import Article, Event
from apps.notices.models import Notice
from apps.politics.models import Session
from apps.services.models import Service, Topic
from apps.waste.models import CollectionDate
from apps.waste.views import current_zone

from .models import SiteConfig


def next_collection(zone):
    """The next collection day as one entry, however many things are collected."""
    dates = CollectionDate.objects.for_zone(zone).filter(date__gte=timezone.localdate())
    first = dates.first()
    if not first:
        return None
    same_day = list(dates.filter(date=first.date).select_related("waste_type", "zone"))
    places = dict.fromkeys(d.zone.name if d.zone else "Ganze Gemeinde" for d in same_day)
    notes = dict.fromkeys(d.note for d in same_day if d.note)
    return {
        "date": first.date,
        "kind": "Entsorgung",
        "title": ", ".join(dict.fromkeys(d.waste_type.name for d in same_day)),
        "meta": ", ".join([*places, *notes]),
        "url": reverse("waste"),
    }


def agenda(zone, limit=7):
    """What is coming up, across all departments, in one list."""
    today = timezone.localdate()
    items = []
    collection = next_collection(zone)
    if collection:
        items.append(collection)
    for n in Notice.objects.public().filter(deadline__gte=today).order_by("deadline")[:3]:
        items.append(
            {
                "date": n.deadline,
                "kind": "Frist",
                "title": n.title,
                "meta": f"{n.get_kind_display()}, Frist läuft ab",
                "url": n.get_absolute_url(),
            }
        )
    for s in Session.objects.upcoming()[:1]:
        items.append(
            {
                "date": timezone.localdate(s.starts_at),
                "kind": "Politik",
                "title": s.title,
                "meta": f"{timezone.localtime(s.starts_at):%H.%M} Uhr, {s.location}".rstrip(", "),
                "url": s.get_absolute_url(),
            }
        )
    for e in Event.objects.starting()[:3]:
        items.append(
            {
                "date": e.starts_on,
                "kind": "Veranstaltung",
                "title": e.title,
                "meta": e.location,
                "url": e.get_absolute_url(),
            }
        )
    return sorted(items, key=lambda i: i["date"])[:limit]


def home(request):
    zone = current_zone(request)
    return render(
        request,
        "home.html",
        {
            "is_home": True,
            "top_services": Service.objects.published().filter(top_position__isnull=False).order_by("top_position")[:8],
            "agenda": agenda(zone),
            "zone": zone,
            "topics": Topic.objects.all(),
            "articles": Article.objects.published()[:4],
        },
    )


def living(request):
    zone = current_zone(request)
    return render(
        request,
        "living.html",
        {"collection": next_collection(zone), "zone": zone, "events": Event.objects.starting()[:8]},
    )


def theme(request):
    accent = SiteConfig.load().accent
    return HttpResponse(
        f":root{{--accent-base:{accent}}}", content_type="text/css", headers={"Cache-Control": "public, max-age=300"}
    )


def robots(request):
    rule = "Disallow: /" if SiteConfig.load().is_prototype else "Disallow: /admin/"
    return HttpResponse(f"User-agent: *\n{rule}\n", content_type="text/plain")


def static_page(request, page):
    return render(request, f"pages/{page}.html")
