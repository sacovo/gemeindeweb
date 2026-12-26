"""Entries of the sidebar. Whoever may edit forms does not automatically see what people entered."""

from django.urls import reverse

from .models import Submission


def _staff(request):
    return request.user.is_authenticated and request.user.is_staff


def can_view_submissions(request):
    return _staff(request) and request.user.has_perm("forms.view_submission")


def can_view_forms(request):
    return _staff(request) and any(
        request.user.has_perm(f"forms.{action}_formdefinition") for action in ("view", "change", "add")
    )


def can_view_log(request):
    return _staff(request) and request.user.has_perm("forms.view_accesslog")


def can_view_area(request):
    return can_view_submissions(request) or can_view_forms(request)


def entry_link(request):
    name = "submission" if can_view_submissions(request) else "formdefinition"
    return reverse(f"admin:forms_{name}_changelist")


def is_active(request):
    return request.path.startswith("/admin/forms/")


def badge(request):
    if not can_view_submissions(request):
        return ""
    return str(Submission.objects.live().filter(status="new").count() or "")
