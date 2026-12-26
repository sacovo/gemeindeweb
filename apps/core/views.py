from django.http import HttpResponse
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone

from apps.core.modules import is_enabled
from apps.news.models import Article, Event
from apps.notices.models import Notice
from apps.politics.models import Session
from apps.services.models import Service, Topic
from apps.votes.queries import home_vote_day, proposals_for_day, upcoming_vote_days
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
    collection = next_collection(zone)
    deadlines = Notice.objects.public().filter(deadline__gte=timezone.localdate()).order_by("deadline")[:3]
    next_vote = (
        {
            "date": d.date,
            "kind": "Abstimmung",
            "title": "Abstimmungstag",
            "meta": d.description,
            "url": reverse("votes"),
        }
        for d in (upcoming_vote_days()[:1] if is_enabled("votes") else [])
    )
    items = [
        *([collection] if collection else []),
        *next_vote,
        *(
            {**n.agenda_row, "kind": "Frist", "meta": f"{n.get_kind_display()}, {n.time_left.replace('Noch', 'noch')}"}
            for n in deadlines
        ),
        *(s.agenda_row for s in Session.objects.upcoming()[:1]),
        *(e.agenda_row for e in Event.objects.starting()[:3]),
    ]
    return sorted(items, key=lambda i: i["date"])[:limit]


def home(request):
    zone = current_zone(request)
    vote_day = home_vote_day()
    vote_proposals = proposals_for_day(vote_day)[:4] if vote_day else []
    return render(
        request,
        "home.html",
        {
            "is_home": True,
            "top_services": Service.objects.top()[:8],
            "agenda": agenda(zone),
            "zone": zone,
            "topics": Topic.objects.in_use(),
            "articles": Article.objects.published()[:4],
            "recent_vote_day": vote_day,
            "recent_vote_proposals": vote_proposals,
        },
    )


def living(request):
    zone = current_zone(request)
    collection = next_collection(zone)
    context = {
        "collection_rows": [collection] if collection else [],
        "zone": zone,
        "events": [e.agenda_row for e in Event.objects.starting()[:8]],
    }
    return render(request, "living.html", context)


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
