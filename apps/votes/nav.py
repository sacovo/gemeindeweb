from django.urls import reverse

from apps.core.admin_nav import _has_any_model_perm

from .models import Proposal


def can_view_days(request):
    return _has_any_model_perm(request, "votes", "voteday")


def can_view_proposals(request):
    return _has_any_model_perm(request, "votes", "proposal")


def can_view_sources(request):
    return _has_any_model_perm(request, "votes", "votesource")


def can_view_area(request):
    return can_view_proposals(request) or can_view_days(request) or can_view_sources(request)


def entry_link(request):
    if can_view_proposals(request):
        return reverse("admin:votes_proposal_changelist")
    if can_view_days(request):
        return reverse("admin:votes_voteday_changelist")
    return reverse("admin:votes_votesource_changelist")


def is_active(request):
    return request.path.startswith("/admin/votes/")


def review_badge(request):
    if not can_view_proposals(request):
        return ""
    count = Proposal.objects.needing_review().count()
    return str(count) if count else ""
