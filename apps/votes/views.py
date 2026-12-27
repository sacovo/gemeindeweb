from datetime import date
from itertools import groupby

from django.http import Http404
from django.shortcuts import get_object_or_404, render
from django.utils import timezone

from apps.core.ics import calendar_response
from apps.core.modules import module_required

from .models import BFS_ATTRIBUTION, DATASETS, Proposal, VoteDay
from .queries import group_proposals, latest_vote_day, proposals_for_day, published_proposals_qs, upcoming_vote_days

LEVEL_ORDER = (
    (Proposal.Level.NATIONAL, "Eidgenössische Vorlagen"),
    (Proposal.Level.CANTONAL, "Kantonale Vorlagen"),
    (Proposal.Level.MUNICIPAL, "Kommunale Vorlagen"),
)


def _group_by_level(proposals):
    sections = []
    for level_key, label in LEVEL_ORDER:
        items = [p for p in proposals if p.level == level_key]
        if items:
            sections.append({"level": level_key, "label": label, "groups": group_proposals(items)})
    return sections


def _origin(proposals):
    """Which sources and remarks a page needs. In a demo, real and invented results can share a page."""
    levels = {p.level for p in proposals if p.source == Proposal.Source.BFS}
    return {
        "is_provisional": any(p.is_provisional for p in proposals),
        "attribution": BFS_ATTRIBUTION if levels else "",
        "datasets": [data for level, data in DATASETS.items() if level in levels],
        "is_demo_data": any(p.is_invented for p in proposals),
        "show_example_place": bool(levels),
    }


def _latest_timestamp(proposals):
    stamps = [p.data_timestamp for p in proposals if p.data_timestamp]
    return max(stamps) if stamps else None


@module_required("votes")
def index(request):
    today = timezone.localdate()
    latest = latest_vote_day()
    latest_proposals = proposals_for_day(latest) if latest else []
    latest_sections = _group_by_level(latest_proposals)
    latest_is_interim = any(p.is_interim for p in latest_proposals)
    latest_ts = _latest_timestamp(latest_proposals)
    # A communal vote on another Sunday must not hide the last national and cantonal results.
    official = latest_vote_day(source=Proposal.Source.BFS)
    if official and official.date == latest.date:
        official = None

    outcome = request.GET.get("ergebnis", "").strip()
    level = request.GET.get("ebene", "").strip()
    year_raw = request.GET.get("jahr", "").strip()

    all_published = list(
        published_proposals_qs()
        .filter(results__isnull=False)
        .distinct()
        .order_by("-day__date", "level", "position", "pk")
    )
    years = sorted({p.day.date.year for p in all_published}, reverse=True)

    filtered = []
    for p in all_published:
        if level and p.level != level:
            continue
        if year_raw and str(p.day.date.year) != year_raw:
            continue
        if outcome and p.outcome_filter_key != outcome:
            continue
        filtered.append(p)

    history_years = [(yr, list(items)) for yr, items in groupby(filtered, key=lambda p: p.day.date.year)]

    context = {
        "latest_day": latest,
        "latest_sections": latest_sections,
        "latest_is_interim": latest_is_interim,
        "latest_timestamp": latest_ts,
        "upcoming": upcoming_vote_days(today)[:4],
        "history_years": history_years,
        "history_count": len(filtered),
        "years": years,
        "outcome": outcome,
        "level": level,
        "year": year_raw,
        "levels": Proposal.Level.choices,
        "official_day": official,
        "official_sections": _group_by_level(proposals_for_day(official)) if official else [],
        **_origin(all_published),
    }
    partial = request.htmx and request.htmx.target == "abstimmungen-archiv"
    return render(request, "votes/_history.html" if partial else "votes/index.html", context)


@module_required("votes")
def day_detail(request, vote_date):
    try:
        parsed = date.fromisoformat(vote_date)
    except ValueError as exc:
        raise Http404 from exc
    day = get_object_or_404(VoteDay, date=parsed)
    proposals = proposals_for_day(day)
    sections = _group_by_level(proposals)
    is_interim = any(p.is_interim for p in proposals)
    return render(
        request,
        "votes/day.html",
        {
            "day": day,
            "sections": sections,
            "proposals": proposals,
            "is_interim": is_interim,
            "data_timestamp": _latest_timestamp(proposals),
            **_origin(proposals),
        },
    )


@module_required("votes")
def proposal_detail(request, vote_date, slug):
    try:
        parsed = date.fromisoformat(vote_date)
    except ValueError as exc:
        raise Http404 from exc
    proposal = get_object_or_404(
        published_proposals_qs(),
        day__date=parsed,
        slug=slug,
    )
    main = proposal.main_proposal if proposal.main_proposal_id else proposal
    package = [main, *published_proposals_qs().filter(main_proposal=main).order_by("position", "pk")]
    if len(package) == 1:
        package = []
    results = [r for r in (proposal.commune_result, proposal.canton_result, proposal.national_result) if r]
    return render(
        request,
        "votes/proposal.html",
        {
            "proposal": proposal,
            "day": proposal.day,
            "results": results,
            "package": package,
            **_origin([proposal]),
        },
    )


@module_required("votes")
def calendar(request):
    today = timezone.localdate()
    days = upcoming_vote_days(today)
    events = [
        {
            "uid": f"vote-{d.date:%Y%m%d}",
            "title": "Abstimmungstag",
            "start": d.date,
            "description": f"{d.description}.",
        }
        for d in days
    ]
    return calendar_response("Abstimmungen", events, "abstimmungen.ics", request.get_host().split(":")[0])
