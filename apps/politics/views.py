from django.core.paginator import Paginator
from django.db.models import Q
from django.shortcuts import get_object_or_404, render

from apps.core.ics import calendar_response

from .models import Business, Session


def index(request):
    return render(
        request,
        "politics/index.html",
        {
            "upcoming": [s.agenda_row for s in Session.objects.upcoming()],
            "past": Session.objects.past()[:8],
            "business": Business.objects.all()[:8],
        },
    )


def session(request, pk):
    obj = get_object_or_404(Session.objects.prefetch_related("business"), pk=pk)
    return render(request, "politics/session.html", {"session": obj})


def business_list(request):
    query, kind = request.GET.get("q", "").strip(), request.GET.get("art", "")
    items = Business.objects.all()
    if query:
        items = items.filter(Q(title__icontains=query) | Q(number__startswith=query))
    if kind:
        items = items.filter(kind=kind)
    page = Paginator(items, 20).get_page(request.GET.get("seite"))
    context = {
        "page": page,
        "query": query,
        "kind": kind,
        "kinds": Business.objects.order_by("kind").values_list("kind", flat=True).distinct(),
    }
    partial = request.htmx and request.htmx.target == "geschaefte"
    return render(request, "politics/_business.html" if partial else "politics/business_list.html", context)


def business(request, number):
    obj = get_object_or_404(Business.objects.prefetch_related("documents", "sessions"), number=number)
    sessions = sorted(obj.sessions.all(), key=lambda s: s.starts_at)
    context = {
        "business": obj,
        "coming": [s.agenda_row for s in sessions if not s.is_past],
        "past": [s.agenda_row for s in sessions if s.is_past],
    }
    return render(request, "politics/business.html", context)


def calendar(request):
    events = [
        {"uid": f"session-{s.pk}", "title": s.title, "start": s.starts_at, "location": s.location}
        for s in Session.objects.upcoming()
    ]
    return calendar_response("Sitzungen", events, "sitzungen.ics", request.get_host().split(":")[0])
