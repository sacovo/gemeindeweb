"""What kind of day is it? The only place that answers this, for parents and for reservations."""

from datetime import date, timedelta

from .models import DayOff

ONE = timedelta(days=1)


def easter(year):
    """Gregorian computus (Meeus/Jones/Butcher)."""
    a, b, c = year % 19, year // 100, year % 100
    d, e = b // 4, b % 4
    g = (b - (b + 8) // 25 + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    m = (32 + 2 * e + 2 * i - h - k) % 7
    n = (a + 11 * h + 22 * m) // 451
    month, day = divmod(h + m - 7 * n + 114, 31)
    return date(year, month, day + 1)


# Which of them are kept differs by canton. This only works out the date of a name the commune uses.
FEASTS = {
    "Neujahr": lambda y: date(y, 1, 1),
    "Berchtoldstag": lambda y: date(y, 1, 2),
    "Karfreitag": lambda y: easter(y) - 2 * ONE,
    "Ostermontag": lambda y: easter(y) + ONE,
    "Tag der Arbeit": lambda y: date(y, 5, 1),
    "Auffahrt": lambda y: easter(y) + 39 * ONE,
    "Pfingstmontag": lambda y: easter(y) + 50 * ONE,
    "Fronleichnam": lambda y: easter(y) + 60 * ONE,
    "Nationalfeiertag": lambda y: date(y, 8, 1),
    "Mariä Himmelfahrt": lambda y: date(y, 8, 15),
    "Allerheiligen": lambda y: date(y, 11, 1),
    "Mariä Empfängnis": lambda y: date(y, 12, 8),
    "Weihnachten": lambda y: date(y, 12, 25),
    "Stephanstag": lambda y: date(y, 12, 26),
}


def feast_after(name, start):
    """The first date with this name from a day on, or None if we do not know the name."""
    rule = FEASTS.get(name)
    if not rule:
        return None
    return next(d for d in (rule(start.year), rule(start.year + 1)) if d >= start)


class SchoolDays:
    """All dates of one calendar, read once."""

    TERM, HOLIDAYS, PUBLIC, FREE = "term", "holidays", "public", "free"

    def __init__(self, calendar):
        self.calendar = calendar
        self.years = list(calendar.years.prefetch_related("days")) if calendar and calendar.pk else []
        self.entries = sorted(
            (entry for year in self.years for entry in year.days.all()), key=lambda e: (e.starts_on, e.ends_on)
        )
        self._off = {}
        rank = {DayOff.Kind.HOLIDAYS: 0, DayOff.Kind.FREE: 1, DayOff.Kind.PUBLIC: 2}
        for entry in sorted(self.entries, key=lambda e: rank[e.kind]):
            if entry.is_whole:
                for n in range(entry.days):
                    # A public holiday during the holidays counts as both, so both are kept.
                    self._off.setdefault(entry.starts_on + n * ONE, []).append(entry)

    @property
    def known_until(self):
        """After this day nobody has entered anything yet."""
        ends = [y.ends_on for y in self.years] + [e.ends_on for e in self.entries]
        return max(ends, default=None)

    def off(self, day):
        return self._off.get(day, [])

    def holidays_around(self, day):
        """The holidays a day belongs to, with the weekends before and after them."""
        if not hasattr(self, "_spans"):
            self._spans = [(*self.span(e), e) for e in self.entries if e.kind == DayOff.Kind.HOLIDAYS]
        return next((entry for first, last, entry in self._spans if first <= day <= last), None)

    def is_public_holiday(self, day):
        return any(e.kind == DayOff.Kind.PUBLIC for e in self.off(day))

    def in_school_year(self, day):
        return any(y.starts_on <= day <= y.ends_on for y in self.years)

    def is_known(self, day):
        return self.in_school_year(day) or bool(self.off(day))

    def has_school(self, day):
        return self.in_school_year(day) and day.weekday() < 5 and not self.off(day)

    def _idle(self, day):
        return day.weekday() >= 5 or bool(self.off(day))

    def span(self, entry):
        """First and last day without school. Weekends and free days right before and after belong to it."""
        first, last = entry.starts_on, entry.ends_on
        if not entry.is_whole:
            return first, last
        while self._idle(first - ONE):
            first -= ONE
        while self._idle(last + ONE):
            last += ONE
        return first, last

    def back_to_school(self, entry):
        """The first day with school afterwards, or None if that is not entered yet."""
        day = self.span(entry)[1] + ONE
        if not entry.is_whole:
            day = entry.starts_on + ONE
        if not self.in_school_year(day):
            day = min((y.starts_on for y in self.years if y.starts_on >= day), default=None)
        while day and not self.has_school(day):
            day += ONE
            if not self.is_known(day) and day.weekday() < 5:
                return None
        return day

    def next_holidays(self, today):
        """Holidays that are on, or the next ones."""
        rows = [e for e in self.entries if e.kind == DayOff.Kind.HOLIDAYS]
        return next((e for e in rows if self.span(e)[1] >= today), None)

    def year_of(self, day):
        """The school year a day belongs to. The summer holidays belong to the year before them."""
        started = [y for y in self.years if y.starts_on <= day]
        return started[-1] if started else (self.years[0] if self.years else None)
