"""Invented calendars for load_commune. Dates are weeks of the year, so the demo fits every season."""

from datetime import date, timedelta

from django.utils import timezone

from apps.core.loading import switch_on

from .days import ONE, easter, feast_after
from .models import DayOff, SchoolCalendar

FIRST_WEEK = 33


def current_year(today):
    """The calendar year in which the current school year began."""
    return today.year if today >= date.fromisocalendar(today.year, FIRST_WEEK, 1) else today.year - 1


def monday(year, week):
    """Weeks from the start of school until December, or in the following year."""
    return date.fromisocalendar(year if week >= FIRST_WEEK else year + 1, week, 1)


def load_school(source):
    data = source.read("school", {})
    if not data:
        return
    switch_on("school")
    first = current_year(timezone.localdate())
    for position, row in enumerate(data["calendars"]):
        years = row.pop("years")
        content = {key: row.pop(key, []) for key in ("holidays", "feasts", "free")}
        row["checked_on"] = timezone.localdate() + timedelta(days=row["checked_on"])
        calendar, _ = SchoolCalendar.objects.update_or_create(
            slug=row.pop("slug"), defaults={"position": position, **row}
        )
        calendar.years.all().delete()
        for number in range(first, first + years):
            load_year(calendar, number, content)


def load_year(calendar, number, content):
    start = date.fromisocalendar(number, FIRST_WEEK, 1)
    summer = next(h for h in content["holidays"] if h["name"] == "Sommerferien")
    year = calendar.years.create(starts_on=start, ends_on=monday(number, summer["week"]) - 3 * ONE)
    rows = []
    for h in content["holidays"]:
        begin = monday(number, h["week"])
        rows.append((DayOff.Kind.HOLIDAYS, h["name"], begin - 2 * ONE, begin + (7 * h["weeks"] - 1) * ONE, "all", ""))
    for name in content["feasts"]:
        day = feast_after(name, start)
        rows.append((DayOff.Kind.PUBLIC, name, day, day, "all", ""))
    for f in content["free"]:
        if "easter" in f:
            day = easter(number + 1) + f["easter"] * ONE
        else:
            day = monday(number, f["week"]) + f["weekday"] * ONE
        rows.append((DayOff.Kind.FREE, f["name"], day, day, f.get("part", "all"), f.get("note", "")))
    DayOff.objects.bulk_create(
        DayOff(year=year, kind=kind, name=name, starts_on=begin, ends_on=end, part=part, note=note)
        for kind, name, begin, end, part, note in rows
    )
