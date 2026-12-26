"""When is a room free? The only place that answers this: for the website, for requests and for assistants.

Nothing here reads who has a booking. Only names a clerk marked as public are passed on.
"""

from dataclasses import dataclass, field
from datetime import UTC, datetime, time, timedelta

from django.utils import timezone

from .models import Closure, OpeningTime, Slot, Space

DAY = timedelta(days=1)


def minutes(n):
    return timedelta(minutes=n)


def at(day, clock):
    """Local time. Python counts wall clock time within a zone, so everything is compared and added in UTC."""
    return timezone.make_aware(datetime.combine(day, clock)).astimezone(UTC)


def span(day, begins, ends):
    """An end that is not after the begin belongs to the next day."""
    return at(day, begins), at(day + DAY if ends <= begins else day, ends)


@dataclass(frozen=True)
class Busy:
    start: datetime
    end: datetime
    name: str = ""  # Only if a clerk marked it as public
    begins: datetime | None = None
    ends: datetime | None = None


@dataclass
class Part:
    """A piece of a day: free, or occupied."""

    start: datetime
    end: datetime
    is_free: bool
    names: list = field(default_factory=list)
    parts: list = field(default_factory=list)  # Parts of a hall that are free although the whole is not

    @property
    def text(self):
        start, end = timezone.localtime(self.start), timezone.localtime(self.end)
        return f"{start:%H.%M} bis {end:%H.%M}"

    @property
    def day(self):
        return timezone.localdate(self.start)


class House:
    """All rooms with their parts, opening times and closures, read once per request."""

    def __init__(self):
        rows = Space.objects.select_related("building", "department").prefetch_related("groups")
        self.spaces = {space.pk: space for space in rows}
        self.children, self.hours = {}, {}
        for space in self.spaces.values():
            self.children.setdefault(space.parent_id, []).append(space)
        for row in OpeningTime.objects.all():
            self.hours.setdefault(row.space_id, []).append(row)
        self.closures = list(Closure.objects.filter(ends_on__gte=timezone.localdate() - DAY))

    def public(self):
        return [s for s in self.spaces.values() if s.is_public]

    def units(self, space):
        """The smallest parts of a room. Same rule as rooms_units() in the database."""
        parts = self.children.get(space.pk)
        return {u for part in parts for u in self.units(part)} if parts else {space.pk}

    def opening(self, space, day):
        while space.pk not in self.hours and space.parent_id:
            space = self.spaces[space.parent_id]
        return [span(day, h.opens, h.closes) for h in self.hours.get(space.pk, []) if h.weekday == day.weekday()]

    def closure(self, space, day):
        for closure in self.closures:
            if closure.starts_on <= day <= closure.ends_on and self.covers(closure, space):
                return closure
        return None

    def covers(self, closure, space):
        if closure.space_id:
            return bool(self.units(self.spaces[closure.space_id]) & self.units(space))
        return closure.building_id in (None, space.building_id)

    # Occupied

    def busy(self, spaces, start, end):
        """{space pk: [Busy]} in one query, however many rooms."""
        units = {space.pk: self.units(space) for space in spaces}
        rows = (
            Slot.objects.filter(unit__in=set().union(*units.values()), during__overlap=(start, end))
            .order_by("during")
            .values_list(
                "unit",
                "during",
                "booking__is_public",
                "booking__public_name",
                "booking__starts_at",
                "booking__ends_at",
            )
        )
        by_unit = {}
        for unit, during, is_public, name, begins, ends in rows:
            by_unit.setdefault(unit, []).append(
                Busy(during.lower, during.upper, name if is_public else "", begins, ends)
            )
        return {
            pk: sorted({b for unit in own for b in by_unit.get(unit, [])}, key=lambda b: (b.start, b.end, b.name))
            for pk, own in units.items()
        }

    # Free

    def day_parts(self, space, day, busy, now=None):
        """The opening time of one day, cut into free and occupied. Whatever is called free can really be requested.

        Setting up and cleaning up count, so a pause that is too short is not free.
        """
        now = now or timezone.now()
        if self.closure(space, day):
            return []
        before, after = minutes(space.setup_minutes), minutes(space.cleanup_minutes)
        parts = []
        for start, end in self.opening(space, day):
            start = max(start, _next_quarter(now))
            cursor, blocks = start, []
            for b in busy:
                low, high = max(b.start - after, start), min(b.end + before, end)
                if low >= high:
                    continue
                # Too short to be used counts as occupied, without a reason.
                if low - cursor >= minutes(space.min_minutes):
                    blocks.append(Part(cursor, low, True))
                    cursor = low
                if blocks and not blocks[-1].is_free:
                    blocks[-1].end = max(blocks[-1].end, high)
                elif high > cursor:
                    blocks.append(Part(cursor, high, False))
                if b.name and b.begins and b.ends > start and blocks and b.name not in blocks[-1].names:
                    blocks[-1].names.append(b.name)
                cursor = max(cursor, high)
            if end - cursor >= minutes(space.min_minutes):
                blocks.append(Part(cursor, end, True))
            elif end > cursor:
                if blocks and not blocks[-1].is_free:
                    blocks[-1].end = end
                else:
                    blocks.append(Part(cursor, end, False))
            parts += blocks
        return parts

    def days(self, space, first, count):
        """[(day, closure, parts)] for the public list of a room."""
        now = timezone.now()
        family = [space, *self.below(space)]
        busy = self.busy(family, at(first, time.min) - DAY, at(first + count * DAY, time.min) + DAY)
        result = []
        for n in range(count):
            day = first + n * DAY
            parts = self.day_parts(space, day, busy[space.pk], now)
            for part in parts:
                if not part.is_free:
                    part.parts = [
                        child
                        for child in self.children.get(space.pk, [])
                        if child.is_public
                        and any(
                            p.is_free and p.start <= part.start and p.end >= part.end
                            for p in self.day_parts(child, day, busy[child.pk], now)
                        )
                    ]
            result.append((day, self.closure(space, day), parts))
        return result

    def below(self, space):
        return [s for child in self.children.get(space.pk, []) for s in (child, *self.below(child))]

    def related(self, space):
        """Everything that is occupied together with a room: itself, its parts and what it is part of."""
        own = self.units(space)
        return [s for s in self.spaces.values() if self.units(s) & own]

    def is_open(self, space, start, end):
        """Within the opening time of the day it begins, or of the night before."""
        day = timezone.localdate(start)
        for candidate in (day, day - DAY):
            if not self.closure(space, candidate):
                if any(a <= start and end <= b for a, b in self.opening(space, candidate)):
                    return True
        return False

    def is_free(self, space, start, end, busy=None):
        before, after = minutes(space.setup_minutes), minutes(space.cleanup_minutes)
        if busy is None:
            busy = self.busy([space], start - before, end + after)[space.pk]
        return not any(b.start < end + after and b.end > start - before for b in busy)

    # Alternatives

    def nearest(self, space, start, end, count=3, days=10):
        """Free times of the same length, closest to the wanted one."""
        length, day = end - start, timezone.localdate(start)
        first = max(day - days * DAY, timezone.localdate() + space.min_days * DAY)
        last = min(day + days * DAY, timezone.localdate() + space.max_days * DAY)
        if last < first:
            return []
        busy = self.busy([space], at(first, time.min) - DAY, at(last, time.max) + DAY)[space.pk]
        found = []
        for n in range((last - first).days + 1):
            for part in self.day_parts(space, first + n * DAY, busy):
                if part.is_free and part.end - part.start >= length:
                    # On another day the same time of day is best.
                    wish = at(first + n * DAY, timezone.localtime(start).time())
                    begin = min(max(wish, part.start), part.end - length)
                    shift = abs((part.day - day).days)
                    found.append((shift * 24 + abs(begin - wish) / timedelta(hours=1), begin))
        found.sort()
        return [(begin, begin + length) for _, begin in found[:count]]

    def others(self, space, start, end, people=None, group=None):
        """Other rooms that are free at the wanted time."""
        rooms = [s for s in self.requestable(group) if s.pk != space.pk and fits(s, people)]
        if not rooms:
            return []
        busy = self.busy(rooms, start - DAY, end + DAY)
        return [s for s in rooms if self.is_open(s, start, end) and self.is_free(s, start, end, busy[s.pk])]

    def requestable(self, group=None):
        return [s for s in self.public() if s.may_request and (group is None or allows(s, group))]


def fits(space, people):
    return not people or space.capacity is None or space.capacity >= people


def allows(space, group):
    allowed = [g.pk for g in space.groups.all()]
    return not allowed or group.pk in allowed


def _next_quarter(now):
    now = now.astimezone(UTC).replace(second=0, microsecond=0)
    return now + minutes(-now.minute % 15)
