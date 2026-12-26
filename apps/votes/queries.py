from datetime import timedelta

from django.db.models import Exists, OuterRef, Prefetch
from django.utils import timezone

from apps.core.modules import is_enabled

from .models import Proposal, VoteDay, VoteResult


def published_proposals_qs():
    return (
        Proposal.objects.published()
        .select_related("day", "main_proposal")
        .prefetch_related(Prefetch("results", queryset=VoteResult.objects.order_by("scope")))
    )


def latest_vote_day(**conditions):
    """Latest VoteDay that has at least one published proposal with results."""
    has_results = Proposal.objects.published().filter(day=OuterRef("pk"), results__isnull=False, **conditions)
    return VoteDay.objects.filter(Exists(has_results)).order_by("-date").first()


def home_vote_day(today=None):
    """Show the latest vote result on the home page on vote Sunday and 3 days after."""
    if not is_enabled("votes"):
        return None
    today = today or timezone.localdate()
    day = latest_vote_day()
    if day and day.date <= today <= day.date + timedelta(days=3):
        return day
    return None


def upcoming_vote_days(today=None):
    today = today or timezone.localdate()
    return VoteDay.objects.filter(date__gte=today).order_by("date")


def group_proposals(proposals):
    """Group counterproposals and tie-break questions beneath their main proposal."""
    items = list(proposals)
    by_id = {p.pk: p for p in items}
    related = {}
    roots = []
    for p in items:
        if p.main_proposal_id and p.main_proposal_id in by_id:
            related.setdefault(p.main_proposal_id, []).append(p)
        else:
            roots.append(p)
    order = {Proposal.Relation.MAIN: 0, Proposal.Relation.COUNTERPROPOSAL: 1, Proposal.Relation.TIEBREAK: 2}
    groups = []
    for root in roots:
        children = sorted(related.get(root.pk, []), key=lambda c: (order.get(c.relation, 9), c.position, c.pk))
        groups.append({"proposal": root, "related": children})
    return groups


def proposals_for_day(day):
    return list(published_proposals_qs().filter(day=day).order_by("level", "position", "pk"))
