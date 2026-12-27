from django.urls import reverse

from apps.core.admin_nav import _has_any_model_perm
from apps.core.modules import is_enabled

from .models import Report


def _staff(request):
    return request.user.is_authenticated and request.user.is_staff and is_enabled("reports")


def can_view_reports(request):
    return _staff(request) and request.user.has_perm("reports.view_report")


def can_view_categories(request):
    return _staff(request) and _has_any_model_perm(request, "reports", "category")


def can_view_settings(request):
    return _staff(request) and _has_any_model_perm(request, "reports", "reportsettings")


def can_view_area(request):
    return can_view_reports(request) or can_view_categories(request) or can_view_settings(request)


def entry_link(request):
    if can_view_reports(request):
        return reverse("admin:reports_report_changelist")
    name = "category" if can_view_categories(request) else "reportsettings"
    return reverse(f"admin:reports_{name}_changelist")


def is_active(request):
    return request.path.startswith("/admin/reports/")


def badge(request):
    """How many nobody has looked at yet."""
    return (
        str(Report.objects.live().filter(status=Report.Status.NEW).count() or "") if can_view_reports(request) else ""
    )
