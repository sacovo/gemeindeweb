from django.core.paginator import Paginator
from django.db.models import Prefetch, Q
from django.shortcuts import get_object_or_404, render

from apps.core.ics import calendar_response
from apps.core.modules import is_enabled
from apps.core.personal_data import keep_out_of_archives
from apps.votes.queries import latest_vote_day, proposals_for_day, upcoming_vote_days

from .models import Business, BusinessDocument, Session


def index(request):
    vote_day = None
    vote_proposals = []
    next_vote_day = None
    if is_enabled("votes"):
        vote_day = latest_vote_day()
        vote_proposals = proposals_for_day(vote_day)[:4] if vote_day else []
        next_vote_day = upcoming_vote_days().first()
    return render(
        request,
        "politics/index.html",
        {
            "upcoming": [s.agenda_row for s in Session.objects.upcoming()],
            "past": Session.objects.past()[:8],
            "business": Business.objects.not_expired()[:8],
            "latest_vote_day": vote_day,
            "latest_vote_proposals": vote_proposals,
            "next_vote_day": next_vote_day,
        },
    )


def session(request, pk):
    obj = get_object_or_404(
        Session.objects.prefetch_related(Prefetch("business", Business.objects.not_expired())), pk=pk
    )
    return render(request, "politics/session.html", {"session": obj})


def business_list(request):
    query, kind = request.GET.get("q", "").strip(), request.GET.get("art", "")
    items = Business.objects.not_expired()
    if query:
        items = items.filter(Q(title__icontains=query) | Q(number__startswith=query))
    if kind:
        items = items.filter(kind=kind)
    page = Paginator(items, 20).get_page(request.GET.get("seite"))
    context = {
        "page": page,
        "query": query,
        "kind": kind,
        "kinds": Business.objects.not_expired().order_by("kind").values_list("kind", flat=True).distinct(),
    }
    partial = request.htmx and request.htmx.target == "geschaefte"
    return render(request, "politics/_business.html" if partial else "politics/business_list.html", context)


def business(request, number):
    obj = get_object_or_404(
        Business.objects.not_expired().prefetch_related(
            Prefetch("documents", BusinessDocument.objects.not_expired().select_related("file")), "sessions"
        ),
        number=number,
    )
    sessions = sorted(obj.sessions.all(), key=lambda s: s.starts_at)
    context = {
        "business": obj,
        "coming": [s.agenda_row for s in sessions if not s.is_past],
        "past": [s.agenda_row for s in sessions if s.is_past],
    }
    return keep_out_of_archives(render(request, "politics/business.html", context), obj.personal_data == "yes")


def calendar(request):
    events = [
        {"uid": f"session-{s.pk}", "title": s.title, "start": s.starts_at, "location": s.location}
        for s in Session.objects.upcoming()
    ]
    return calendar_response("Sitzungen", events, "sitzungen.ics", request.get_host().split(":")[0])
