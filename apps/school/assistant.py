"""School holidays for AI assistants."""

from django.db.models import Q
from django.urls import reverse
from django.utils import timezone

from apps.core.modules import is_enabled
from apps.mcp.tools import READ_ONLY_ANNOTATIONS, ToolInputError, abs_url, envelope, render_result, str_arg

from .days import SchoolDays
from .models import SchoolCalendar
from .views import answer, row_of


def tool_school_holidays(request, site, args):
    wanted = str_arg(args, "calendar", max_length=80)
    today = timezone.localdate()
    schools = SchoolCalendar.objects.filter(is_public=True)
    chosen = schools.filter(Q(slug__iexact=wanted) | Q(name__icontains=wanted)) if wanted else schools
    if wanted and not chosen:
        names = ", ".join(schools.values_list("name", flat=True))
        raise ToolInputError(f"Unknown calendar '{wanted}'. Available calendars: {names or 'none'}.")
    calendars = []
    for school in chosen:
        days = SchoolDays(school)
        now = answer(days, today)
        rows = [row_of(days, entry) for entry in days.entries]
        calendars.append(
            {
                "name": school.name,
                "for": school.description,
                "holidays_now": now["state"] == "now",
                "next_holidays": now["entry"].name if "entry" in now else None,
                "days_off": [
                    {
                        "name": row["entry"].name,
                        "kind": row["entry"].get_kind_display(),
                        "first_day_off": row["first"].isoformat(),
                        "last_day_off": row["last"].isoformat(),
                        "part_of_day": row["entry"].get_part_display(),
                        "school_starts_again": row["back"].isoformat() if row["back"] else None,
                        "note": row["entry"].note,
                    }
                    for row in rows
                    if row["last"] >= today
                ],
                "entered_until": days.known_until.isoformat() if days.known_until else None,
                "source": school.source,
                "checked_on": school.checked_on.isoformat() if school.checked_on else None,
                "calendar_url": abs_url(request, reverse("school_calendar", args=[school.slug])),
                "url": abs_url(request, school.get_absolute_url()),
            }
        )
    note = "Later dates are not entered yet. Do not guess them. Schools in the same commune can differ."
    body = envelope(request, site, {"calendars": calendars, "note": note}, url_path=reverse("school"))
    return render_result(body, f"Schulferien und freie Tage von {len(calendars)} Schulen.")


def _school_hit(pk):
    school = SchoolCalendar.objects.filter(pk=pk, is_public=True).first() if is_enabled("school") else None
    return school and {"title": f"Schulferien {school.name}", "url": school.get_absolute_url()}


TOOLS = [
    {
        "name": "school_holidays",
        "position": 170,
        "title": "School holidays and days off",
        "description": (
            "Return current and coming school holidays, public holidays and single days off, with the first and last "
            "day off and the day school starts again. Calendars differ by school."
        ),
        "german_summary": "Nennt Schulferien, Feiertage und schulfreie Tage pro Schule.",
        "requires_module": "school",
        "inputSchema": {
            "type": "object",
            "properties": {
                "calendar": {"type": "string", "description": "Optional name or slug of one school."},
            },
            "additionalProperties": False,
        },
        "annotations": READ_ONLY_ANNOTATIONS,
        "handler": tool_school_holidays,
    },
]
SEARCH_HITS = {"school.schoolcalendar": _school_hit}
