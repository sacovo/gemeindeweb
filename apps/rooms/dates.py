"""Turns a pattern (a series or a regular request) into dates."""

from dataclasses import dataclass
from datetime import date, datetime, timedelta

from apps.school.days import SchoolDays

from .availability import House, span
from .models import Rule, span_text

WEEK = timedelta(days=7)
NOT_ENTERED = "Schuljahr noch nicht erfasst"


@dataclass(frozen=True)
class Occurrence:
    day: date  # The day the pattern means
    starts_at: datetime
    ends_at: datetime

    @property
    def text(self):
        return span_text(self.starts_at, self.ends_at)


@dataclass
class Dates:
    wanted: list
    left_out: list  # [(day, reason)]

    @property
    def is_incomplete(self):
        """Some dates cannot be known yet, because nobody has entered that school year."""
        return any(reason == NOT_ENTERED for _, reason in self.left_out)


class Clock:
    """Calendars and closures, read once for many series."""

    def __init__(self, house=None):
        self.house, self._days = house or House(), {}

    def days(self, calendar):
        if calendar.pk not in self._days:
            self._days[calendar.pk] = SchoolDays(calendar)
        return self._days[calendar.pk]

    def reason_against(self, pattern, day):
        """Why the pattern leaves out this day, or an empty text."""
        closure = self.house.closure(pattern.space, day)
        if closure:
            return closure.reason
        if pattern.is_single or not pattern.calendar:
            return ""
        days = self.days(pattern.calendar)
        off = days.off(day)
        if days.is_public_holiday(day) and not pattern.on_public_holidays:
            return next(e.name for e in off if e.kind == "public")
        if pattern.rule == Rule.ALWAYS:
            return ""
        holidays = days.holidays_around(day)
        if holidays:
            return holidays.name
        if pattern.rule == Rule.SCHOOL and off:
            return off[0].name
        return "" if days.is_known(day) else NOT_ENTERED

    def dates(self, pattern, first=None):
        """All dates from a day on."""
        wanted, left_out = [], []
        week = pattern.starts_on - timedelta(days=pattern.starts_on.weekday())
        while week <= pattern.ends_on:
            for weekday in sorted(set(pattern.weekdays)):
                day = week + timedelta(days=weekday)
                if not pattern.starts_on <= day <= pattern.ends_on or (first and day < first):
                    continue
                reason = self.reason_against(pattern, day)
                if reason:
                    left_out.append((day, reason))
                else:
                    wanted.append(Occurrence(day, *span(day, pattern.begins, pattern.ends)))
            week += pattern.interval * WEEK
        return Dates(wanted, left_out)
