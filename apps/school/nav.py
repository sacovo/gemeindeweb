from django.urls import reverse

from apps.core.admin_nav import _has_any_model_perm

from .editor import next_year_missing


def can_view(request):
    """Also without the public page: reservations of rooms follow these dates."""
    return _has_any_model_perm(request, "school", "schoolcalendar", "schoolyear")


def entry_link(request):
    return reverse("admin:school_schoolyear_changelist")


def is_active(request):
    return request.path.startswith("/admin/school/")


def badge(request):
    if not can_view(request):
        return ""
    return str(len(next_year_missing()) or "")


def reminders(request):
    """For the overview: calendars that need the next school year."""
    if not request.user.has_perm("school.add_schoolyear"):
        return []
    rows = []
    for calendar, last in next_year_missing():
        text = f"erfasst bis {last:%d.%m.%Y}" if last else "noch nichts erfasst"
        url = f"{reverse('admin:school_schoolyear_add')}?kalender={calendar.pk}"
        rows.append({"title": f"{calendar}: nächstes Schuljahr erfassen", "text": text, "url": url})
    return rows
