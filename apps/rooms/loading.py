"""Rooms and invented reservations for load_commune."""

from datetime import time, timedelta

from django.conf import settings
from django.utils import timezone

from apps.core.loading import switch_on, to_date
from apps.directory.models import Department
from apps.school.models import SchoolCalendar
from apps.services.models import Service

from . import services
from .availability import span
from .dates import Clock
from .models import (
    Booking,
    Building,
    Closure,
    OpeningTime,
    RoomRequest,
    RoomSettings,
    Rule,
    Series,
    Space,
    Tariff,
    UserGroup,
    deletion_day,
)


def load_rooms(source):
    data = source.read("rooms", {})
    if not data:
        return
    switch_on("rooms")
    conf = data["settings"]
    conf["service"] = Service.objects.filter(slug=conf.pop("service", "")).first()
    conf["department"] = Department.objects.filter(slug=conf.pop("department", "")).first()
    conf["conditions"] = "\n".join(conf.get("conditions", []))
    RoomSettings.objects.update_or_create(pk=1, defaults=conf)
    groups = {}
    for position, row in enumerate(data["groups"]):
        key = row.pop("key")
        groups[key], _ = UserGroup.objects.update_or_create(
            name=row.pop("name"), defaults={"position": position, **row}
        )
    for position, row in enumerate(data["buildings"]):
        spaces = row.pop("spaces")
        building, _ = Building.objects.update_or_create(name=row.pop("name"), defaults={"position": position, **row})
        for number, space in enumerate(spaces):
            _space(space, building, None, number * 10, groups)
    if not Booking.objects.exists():
        _dates(data, groups)


def _space(row, building, parent, position, groups):
    parts, tariffs, hours = row.pop("parts", []), row.pop("tariffs", {}), row.pop("hours", [])
    allowed = [groups[key] for key in row.pop("allowed", [])]
    for name in ("equipment", "rules"):
        row[name] = "\n".join(row.get(name, []))
    values = {"building": building, "parent": parent, "position": position, **row}
    space, _ = Space.objects.update_or_create(slug=row.pop("slug"), defaults=values)
    space.groups.set(allowed)
    space.openings.all().delete()
    for weekdays, opens, closes in hours:
        for weekday in weekdays:
            OpeningTime.objects.create(
                space=space, weekday=weekday, opens=time.fromisoformat(opens), closes=time.fromisoformat(closes)
            )
    for key, (base, per_hour, note) in tariffs.items():
        values = {"base": base, "per_hour": per_hour, "note": note}
        Tariff.objects.update_or_create(space=space, group=groups[key], defaults=values)
    for number, part in enumerate(parts, 1):
        _space(part, building, space, position + number, groups)


def _dates(data, groups):
    # The public demo has no admin and stores nothing about people, also nothing invented.
    private = services.can_store()
    today, spaces = timezone.localdate(), {s.slug: s for s in Space.objects.all()}
    calendar = SchoolCalendar.default()
    year = calendar.years.filter(ends_on__gte=today).order_by("starts_on").first() if calendar else None
    first, last = (year.starts_on, year.ends_on) if year else (today, today + timedelta(days=180))
    for row in data.get("closures", []):
        building = Building.objects.filter(name=row.get("building")).first()
        start = to_date(row["from"])
        end = start + timedelta(days=row["days"] - 1)
        Closure.objects.create(building=building, starts_on=start, ends_on=end, reason=row["reason"])
    clock = Clock()
    for row in data.get("series", []):
        space = clock.house.spaces[spaces[row["space"]].pk]
        series = Series(
            **_common(row, space, groups),
            starts_on=min(first, today),
            ends_on=last,
            weekdays=row["weekdays"],
            interval=row.get("interval", 1),
            rule=row.get("rule", Rule.TERM),
            calendar=calendar,
            delete_on=deletion_day(last),
            begins=time.fromisoformat(row["begins"]),
            ends=time.fromisoformat(row["ends"]),
        )
        if private:
            series.data = row.get("contact", {})
        series.save()
        services.regenerate(series, clock)
    for row in data.get("bookings", []):
        day = to_date(row["day"])
        starts_at, ends_at = span(day, time.fromisoformat(row["begins"]), time.fromisoformat(row["ends"]))
        booking = Booking(
            **_common(row, spaces[row["space"]], groups),
            starts_at=starts_at,
            ends_at=ends_at,
            people=row.get("people"),
            delete_on=deletion_day(day),
        )
        if private:
            booking.data = row.get("contact", {})
        booking.save()
    if private and settings.ADMIN_ENABLED:
        for row in data.get("requests", []):
            _request(row, spaces, groups, calendar, last)


def _common(row, space, groups):
    return {
        "space": space,
        "group": groups[row["group"]],
        "setup_minutes": space.setup_minutes,
        "cleanup_minutes": space.cleanup_minutes,
        "is_public": bool(row.get("public_name")),
        "public_name": row.get("public_name", ""),
        "for_caretaker": row.get("for_caretaker", False),
    }


def _request(row, spaces, groups, calendar, last):
    day, repeats = to_date(row["day"]), row.get("repeats", False)
    request = RoomRequest(
        space=spaces[row["space"]],
        group=groups[row["group"]],
        people=row["people"],
        starts_on=day,
        ends_on=max(last, day + timedelta(days=28)) if repeats else day,
        weekdays=[day.weekday()],
        begins=time.fromisoformat(row["begins"]),
        ends=time.fromisoformat(row["ends"]),
        rule=Rule.TERM if repeats else Rule.ALWAYS,
        on_public_holidays=not repeats,
        calendar=calendar if repeats else None,
    )
    request.data = row["contact"]
    request.renew_link()
    request.delete_on = deletion_day(request.ends_on)
    request.save()
