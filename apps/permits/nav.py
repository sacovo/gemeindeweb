from django.urls import reverse

from apps.core.admin_nav import _has_any_model_perm
from apps.core.modules import is_enabled

from .models import Dossier


def _staff(request):
    return request.user.is_authenticated and request.user.is_staff and is_enabled("permits")


def can_view_dossiers(request):
    return _staff(request) and request.user.has_perm("permits.view_dossier")


def can_view_kinds(request):
    return _staff(request) and _has_any_model_perm(request, "permits", "projectkind")


def can_view_settings(request):
    return _staff(request) and _has_any_model_perm(request, "permits", "permitsettings")


def can_view_zones(request):
    return _staff(request) and _has_any_model_perm(request, "precheck", "zone")


def can_view_measures(request):
    return _staff(request) and _has_any_model_perm(request, "precheck", "measure")


def can_view_area(request):
    return any(f(request) for f in (can_view_dossiers, can_view_kinds, can_view_settings, can_view_zones))


def entry_link(request):
    for allowed, name in (
        (can_view_dossiers, "permits_dossier"),
        (can_view_kinds, "permits_projectkind"),
        (can_view_zones, "precheck_zone"),
    ):
        if allowed(request):
            return reverse(f"admin:{name}_changelist")
    return reverse("admin:permits_permitsettings_changelist")


def is_active(request):
    return request.path.startswith(("/admin/permits/", "/admin/precheck/"))


def badge(request):
    if not can_view_dossiers(request):
        return ""
    return str(Dossier.objects.received().filter(status="new").count() or "")
