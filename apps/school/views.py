from datetime import timedelta

from django.shortcuts import get_object_or_404, render
from django.utils import timezone
from django.utils.formats import date_format

from apps.core.ics import calendar_response
from apps.core.modules import module_required

from .days import ONE, SchoolDays
from .models import DayOff, SchoolCalendar


def until_text(first, last):
    """30. Januar bis 14. Februar 2027. The first year only shows if it is another one."""
    if first == last:
        return date_format(first, "l, j. F Y")
    start = date_format(first, "j. F" if first.year == last.year else "j. F Y")
    return f"{start} bis {date_format(last, 'j. F Y')}"


def answer(days, today):
    """What parents want to know first: are there holidays now, and when are the next ones?"""
    entry = days.next_holidays(today)
    if entry is None:
        return {"state": "unknown", "known_until": days.known_until}
    first, last = days.span(entry)
    found = {"entry": entry, "first": first, "last": last, "text": until_text(first, last)}
    found["back"] = days.back_to_school(entry)
    if first <= today:
        return found | {"state": "now", "left": (last - today).days}
    return found | {"state": "next", "wait": (first - today).days}


def row_of(days, entry):
    first, last = days.span(entry) if entry.kind == DayOff.Kind.HOLIDAYS else (entry.starts_on, entry.ends_on)
    return {
        "calendar": days.calendar,
        "entry": entry,
        "first": first,
        "last": last,
        "text": until_text(first, last),
        "back": days.back_to_school(entry) if entry.kind == DayOff.Kind.HOLIDAYS else None,
    }


def shared(rows):
    """Days off that all rows have in common, as (first, last), or None."""
    first, last = max(r["first"] for r in rows), min(r["last"] for r in rows)
    return (first, last) if first <= last else None


def sections(all_days, today):
    """The current and the next school year. Entries with the same name stand together, whatever their dates."""
    starts = sorted({y.starts_on.year for days in all_days for y in days.years})
    current = {days.year_of(today) for days in all_days} - {None}
    begin = min((y.starts_on.year for y in current), default=None)
    result = []
    for number in [n for n in starts if begin is not None and begin <= n <= begin + 1]:
        groups, missing, facts = {}, [], []
        for days in all_days:
            year = next((y for y in days.years if y.starts_on.year == number), None)
            if year is None:
                missing.append(days.calendar)
                continue
            facts.append({"calendar": days.calendar, "year": year})
            for entry in year.days.all():
                same = groups.setdefault((entry.kind, entry.name, entry.part), {})
                same.setdefault(days.calendar.pk, []).append(row_of(days, entry))
        entries = []
        for (kind, name, part), by_calendar in groups.items():
            # A name can come twice in a year ("Weiterbildung der Lehrpersonen"). The first belongs to the first.
            for n in range(max(len(rows) for rows in by_calendar.values())):
                rows = [r[n] for r in by_calendar.values() if n < len(r)]
                entries.append(_group(kind, name, part, rows, len(all_days), len(facts), today))
        entries.sort(key=lambda e: (e["date"], e["name"]))
        result.append(
            {
                "label": f"{number}/{(number + 1) % 100:02d}",
                "facts": facts,
                "missing": missing,
                "holidays": [e for e in entries if e["is_holidays"]],
                "single": [e for e in entries if not e["is_holidays"]],
            }
        )
    return result


def _group(kind, name, part, rows, calendars, entered, today):
    same = len({(r["first"], r["last"]) for r in rows}) == 1
    both = shared(rows) if len(rows) > 1 and not same else None
    return {
        "name": name,
        "kind": DayOff.Kind(kind).label,
        "is_holidays": kind == DayOff.Kind.HOLIDAYS,
        "part": "" if part == DayOff.Part.ALL else DayOff.Part(part).label,
        "date": min(r["first"] for r in rows),
        "is_over": max(r["last"] for r in rows) < today,
        "rows": rows[:1] if same else rows,
        "is_same": same and len(rows) > 1,
        "only": rows[0]["calendar"] if calendars > 1 and len(rows) == 1 and entered > 1 else None,
        "shared": until_text(*both) if both else "",
        "is_apart": len(rows) > 1 and not same and not both,
    }


@module_required("school")
def index(request):
    calendars = list(SchoolCalendar.objects.filter(is_public=True))
    wanted = set(request.GET.getlist("k"))
    chosen = [c for c in calendars if c.slug in wanted] or calendars[:2]
    today = timezone.localdate()
    all_days = [SchoolDays(c) for c in chosen]
    years = sections(all_days, today)
    current = {days.calendar.pk: days.year_of(today) for days in all_days}
    context = {
        "calendars": calendars,
        "chosen": chosen,
        "answers": [{"calendar": days.calendar, **answer(days, today)} for days in all_days],
        "years": years,
        "next_missing": [
            days.calendar
            for days in all_days
            if current[days.calendar.pk] and days.years[-1] == current[days.calendar.pk]
        ],
        "today": today,
    }
    return render(request, "school/index.html", context)


@module_required("school")
def calendar(request, slug):
    obj = get_object_or_404(SchoolCalendar, slug=slug, is_public=True)
    days, since = SchoolDays(obj), timezone.localdate() - timedelta(days=60)
    events = []
    for entry in days.entries:
        row = row_of(days, entry)
        if row["last"] < since:
            continue
        title = entry.name if entry.is_whole else f"{entry.name} ({entry.get_part_display()})"
        back = f"Schule wieder ab {date_format(row['back'], 'l, j. F Y')}." if row["back"] else ""
        events.append(
            {
                "uid": f"school-{obj.slug}-{entry.pk}",
                "title": title,
                "start": row["first"],
                "end": row["last"] + ONE,
                "description": " ".join(filter(None, [entry.note, back])),
            }
        )
    host = request.get_host().split(":")[0]
    return calendar_response(f"Schulferien {obj}", events, f"schulferien-{obj.slug}.ics", host)
