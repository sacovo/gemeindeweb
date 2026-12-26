"""Everything that changes reservations. Views and the admin only talk to these functions.

Previews are not calculated separately: rehearse() really does the change and rolls it back. What the clerk sees is
therefore exactly what happens. Two clerks at the same moment wait for each other in lock(), and even without it the
database refuses a second booking of the same time (see Slot).
"""

from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import timedelta

from django.conf import settings
from django.db import IntegrityError, OperationalError, connection, transaction
from django.utils import timezone
from django.utils.formats import date_format

from apps.forms import crypto

from . import mails
from .availability import House, minutes, span
from .dates import Clock
from .models import Booking, RoomRequest, Series, Slot, deletion_day

LOCK = 7_266_100  # Any fixed number, only used by this module
CONFIRMED, CANCELLED, SKIPPED = Booking.Status.CONFIRMED, Booking.Status.CANCELLED, Booking.Status.SKIPPED


class Taken(Exception):
    """Somebody else has this time. The text is shown to the clerk."""


class Rollback(Exception):
    pass


def is_demo():
    return bool(settings.DEMO_FOLDER)


def can_store():
    return not is_demo() and crypto.available()


def lock():
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(%s)", [LOCK])


def rehearse(function):
    """Does it, returns the result and undoes it."""
    result = None
    try:
        with transaction.atomic():
            result = function()
            raise Rollback
    except Rollback:
        return result


@contextmanager
def refused_by_database():
    try:
        with transaction.atomic():
            yield
    except (IntegrityError, OperationalError) as error:
        # Two bookings written at once can also wait for each other. PostgreSQL then stops one of them.
        if "rooms_no_double_booking" not in str(error) and getattr(error.__cause__, "sqlstate", "") != "40P01":
            raise
        raise Taken("Diese Zeit wurde soeben vergeben. Bitte prüfen Sie die Anfrage nochmals.") from error


# Conflicts


@dataclass
class Clash:
    """Somebody already has this time."""

    occurrence: object
    bookings: list

    def priority(self, group):
        """Help for the clerk, never a decision."""
        best = min(b.group.position for b in self.bookings)
        names = ", ".join(dict.fromkeys(str(b.group) for b in self.bookings))
        if group.position < best:
            return f"Vorrang hat die neue Reservation: {group} vor {names}."
        if group.position > best:
            return f"Vorrang hat die bestehende Reservation: {names} vor {group}."
        return "Beide haben den gleichen Rang."


def clashes(house, space, occurrences, setup=None, cleanup=None, ignore=()):
    """{day: Clash} for a list of dates, in one query."""
    if not occurrences:
        return {}
    before = minutes(space.setup_minutes if setup is None else setup)
    after = minutes(space.cleanup_minutes if cleanup is None else cleanup)
    first = min(o.starts_at for o in occurrences) - before
    last = max(o.ends_at for o in occurrences) + after
    slots = (
        Slot.objects.filter(unit__in=house.units(space), during__overlap=(first, last))
        .exclude(booking__in=ignore)
        .values_list("booking", "during")
    )
    busy = sorted({(during.lower, during.upper, pk) for pk, during in slots})
    found = {}
    for o in occurrences:
        for start, end, pk in busy:
            if start < o.ends_at + after and end > o.starts_at - before:
                found.setdefault(o, dict())[pk] = True
    related = ("space", "group", "request", "series__request")
    rows = Booking.objects.select_related(*related).in_bulk({pk for pks in found.values() for pk in pks})
    return {o.day: Clash(o, [rows[pk] for pk in pks]) for o, pks in found.items()}


# Bookings


def cancel(booking, reason="", inform=True):
    """The row stays, so that the person sees what happened and a series does not bring the date back."""
    booking.status, booking.reason = CANCELLED, reason
    booking.save()
    if inform:
        return inform_holder(booking, "Ihr Termin fällt aus", [booking.when_text], reason)
    return False


def move(booking, space, starts_at, ends_at, inform=True):
    before = f"Bisher: {booking.when_text}, {booking.space}"
    booking.space, booking.starts_at, booking.ends_at = space, starts_at, ends_at
    booking.is_moved, booking.status = bool(booking.series_id), CONFIRMED
    if not booking.series_id and not booking.request_id:
        booking.delete_on = deletion_day(timezone.localdate(ends_at))
    with refused_by_database():
        booking.save()
    if booking.request_id or booking.series_id:
        settle(booking.request or booking.series)
    if inform:
        now = f"Neu: {booking.when_text}, {booking.space}"
        return inform_holder(booking, "Ihr Termin wurde verschoben", [before, now])
    return False


def inform_holder(booking, title, lines, reason=""):
    """True if a mail goes out. Without an address the clerk has to call."""
    holder = booking.holder
    if isinstance(holder, RoomRequest):
        return mails.tell(holder, "changed")
    return mails.tell_holder(booking.space, holder.contact, title, lines, reason)


def settle(holder):
    """Personal data goes a while after the last date, also when dates were moved or the series got longer."""
    request = holder if isinstance(holder, RoomRequest) else holder.request
    if request:
        last = [timezone.localdate(b.ends_at) for b in _bookings_of(request)]
        last += [s.ends_on for s in request.series.all()]
        if request.is_open:
            last.append(request.ends_on)
        due = deletion_day(max(last, default=timezone.localdate()))
        RoomRequest.objects.filter(pk=request.pk).update(delete_on=due)
        request.delete_on = due
        Booking.objects.filter(request=request).update(delete_on=due)
        Series.objects.filter(request=request).update(delete_on=due)
        Booking.objects.filter(series__request=request).update(delete_on=due)
    else:
        moved = [timezone.localdate(b.ends_at) for b in holder.bookings.filter(is_moved=True)]
        due = deletion_day(max([holder.ends_on, *moved]))
        Series.objects.filter(pk=holder.pk).update(delete_on=due)
        holder.bookings.update(delete_on=due)
        holder.delete_on = due


def _bookings_of(request):
    return [*request.bookings.filter(status=CONFIRMED), *Booking.objects.filter(series__request=request, is_moved=True)]


def bookings_of(request):
    """All dates of a request, in order. For the person who asked."""
    rows = Booking.objects.select_related("space")
    found = [*rows.filter(request=request), *rows.filter(series__request=request)]
    return sorted(found, key=lambda b: b.starts_at)


# Series


@dataclass
class Report:
    """What writing the dates of a series meant."""

    series: Series
    added: list = field(default_factory=list)  # Occurrence
    removed: list = field(default_factory=list)  # Booking
    clashes: list = field(default_factory=list)  # Clash, the date is left out
    displaced: list = field(default_factory=list)  # Booking of somebody else
    left_out: list = field(default_factory=list)  # (day, reason)
    kept: int = 0
    not_reached: list = field(default_factory=list)  # Displaced without an address

    @property
    def changes(self):
        return bool(self.added or self.removed or self.clashes or self.displaced)


def _same(booking, series, occurrence):
    return (
        (booking.starts_at, booking.ends_at) == (occurrence.starts_at, occurrence.ends_at)
        and booking.space_id == series.space_id
        and (booking.setup_minutes, booking.cleanup_minutes) == (series.setup_minutes, series.cleanup_minutes)
    )


def regenerate(series, clock=None, displace=(), only=None, reason=""):
    """Writes the future dates of a series. Dates in the past, single changes and cancelled dates stay.

    A date that is already taken is left out, unless the clerk chose to cancel exactly those bookings (displace).
    only: the days somebody confirmed; the others are kept as "ausgelassen".
    """
    clock, now = clock or Clock(), timezone.now()
    today = timezone.localdate()
    dates = clock.dates(series, first=today)
    wanted = {o.day: o for o in dates.wanted if o.ends_at > now}
    report = Report(series, left_out=dates.left_out)
    rows = {b.series_date: b for b in series.bookings.filter(series_date__gte=today)}
    for day, booking in rows.items():
        booking.series = series
        if day in wanted and booking.status != SKIPPED and (booking.is_moved or booking.status == CANCELLED):
            del wanted[day]
            continue
        if day in wanted and _same(booking, series, wanted[day]):
            report.kept += booking.status == CONFIRMED
            del wanted[day]
            continue
        if booking.starts_at <= now and booking.status == CONFIRMED:  # On right now
            wanted.pop(day, None)
            continue
        if booking.status == CONFIRMED and (day not in wanted or booking.is_moved):
            report.removed.append(booking)
        booking_pk = booking.pk
        booking.delete()
        booking.pk = booking_pk

    ordered = [wanted[day] for day in sorted(wanted)]
    chosen = [o for o in ordered if only is None or o.day in only]
    found = clashes(clock.house, series.space, chosen, series.setup_minutes, series.cleanup_minutes)
    new, displace = [], set(displace)
    for o in ordered:
        clash, status = found.get(o.day), CONFIRMED
        if o not in chosen:
            status = SKIPPED
        elif clash and all(b.pk in displace for b in clash.bookings):
            for booking in clash.bookings:
                if booking.status == CONFIRMED and booking not in report.displaced:
                    if not cancel(booking, reason):
                        report.not_reached.append(booking)
                    report.displaced.append(booking)
        elif clash:
            report.clashes.append(clash)
            status = SKIPPED
        if status == CONFIRMED:
            report.added.append(o)
        new.append(_date_of(series, o, status))
    with refused_by_database():
        Booking.objects.bulk_create(new)
    series.bookings.update(
        group=series.group,
        is_public=series.is_public,
        public_name=series.public_name,
        for_caretaker=series.for_caretaker,
    )
    settle(series)
    return report


def _date_of(series, occurrence, status):
    return Booking(
        space=series.space,
        group=series.group,
        series=series,
        series_date=occurrence.day,
        starts_at=occurrence.starts_at,
        ends_at=occurrence.ends_at,
        setup_minutes=series.setup_minutes,
        cleanup_minutes=series.cleanup_minutes,
        people=series.request.people if series.request_id else None,
        status=status,
        is_public=series.is_public,
        public_name=series.public_name,
        for_caretaker=series.for_caretaker,
        delete_on=series.delete_on,
    )


# Requests


def confirm(request, chosen, displace=(), reason="", message="", **shown):
    """Makes the chosen dates of a request binding. Raises Taken if one of them is not free and not cleared.

    shown: is_public, public_name, for_caretaker.
    """
    lock()
    clock = Clock()
    request.space = clock.house.spaces[request.space_id]
    common = {
        "request": request,
        "space": request.space,
        "group": request.group,
        "setup_minutes": request.space.setup_minutes,
        "cleanup_minutes": request.space.cleanup_minutes,
        "delete_on": request.delete_on,
        **shown,
    }
    dates = [o for o in clock.dates(request, first=timezone.localdate()).wanted if o.ends_at > timezone.now()]
    chosen = {o.day for o in dates} & set(chosen)
    if not chosen:
        raise Taken("Kein Termin gewählt. Oder die Zeit ist schon vorbei, oder der Raum ist dann geschlossen.")
    found = clashes(clock.house, request.space, [o for o in dates if o.day in chosen])
    for clash in found.values():
        if any(b.pk not in displace for b in clash.bookings):
            raise Taken(f"Schon besetzt: {clash.occurrence.text}. Entscheiden Sie, was gelten soll.")
    not_reached = []
    if request.is_single:
        for clash in found.values():
            not_reached += [b for b in clash.bookings if not cancel(b, reason)]
        booking = Booking(starts_at=dates[0].starts_at, ends_at=dates[0].ends_at, people=request.people, **common)
        with refused_by_database():
            booking.save()
    else:
        pattern = {f.name: getattr(request, f.name) for f in RoomRequest._meta.fields if f.name in PATTERN}
        series = Series(**pattern, **common)
        series.save()
        report = regenerate(series, clock, displace, only=chosen, reason=reason)
        if report.clashes:
            raise Taken("Ein Termin ist inzwischen besetzt.")
        not_reached = report.not_reached
    whole = len(chosen) == len(dates)
    request.status = RoomRequest.Status.CONFIRMED if whole else RoomRequest.Status.PARTLY
    _say(request, "office", message)
    clear_offer(request)
    request.save()
    settle(request)
    mails.tell(request, "confirmed" if whole else "partly")
    return not_reached


PATTERN = {"starts_on", "ends_on", "weekdays", "interval", "begins", "ends", "rule", "on_public_holidays", "calendar"}


def _say(request, who, text):
    if text:
        request.talk = [*request.talk, [who, text, timezone.localdate().isoformat()]]


def clear_offer(request):
    request.offer_space = request.offer_on = request.offer_begins = request.offer_ends = None


def decline(request, message):
    request.status = RoomRequest.Status.DECLINED
    _say(request, "office", message)
    clear_offer(request)
    request.save()
    settle(request)
    mails.tell(request, "declined")


def ask(request, message, offer=None):
    """A question, or another time: offer is (space, day, begins, ends)."""
    request.status = RoomRequest.Status.ASKED
    _say(request, "office", message)
    clear_offer(request)
    if offer:
        request.offer_space, request.offer_on, request.offer_begins, request.offer_ends = offer
    request.save()
    mails.tell(request, "offered" if offer else "asked")


def answer(request, message):
    request.status = RoomRequest.Status.NEW
    _say(request, "person", message)
    request.save()
    mails.tell_office(request, "Antwort auf Ihre Rückfrage")


def accept_offer(request):
    """The request now asks for the offered time. It still needs a clerk to become binding."""
    request.space, day = request.offer_space, request.offer_on
    request.starts_on = request.ends_on = day
    request.weekdays, request.begins, request.ends = [day.weekday()], request.offer_begins, request.offer_ends
    clear_offer(request)
    request.status = RoomRequest.Status.NEW
    _say(request, "person", f"Vorschlag angenommen: {request.when_text}, {request.space}")
    request.save()
    settle(request)
    mails.tell_office(request, "Vorschlag angenommen")


def withdraw(request):
    """By the person. Dates that are over stay, all others become free at once."""
    now = timezone.now()
    for booking in bookings_of(request):
        if booking.status == CONFIRMED and booking.starts_at > now:
            cancel(booking, "Zurückgezogen", inform=False)
    # Later school years must not bring dates back.
    request.series.filter(ends_on__gt=timezone.localdate()).update(ends_on=_yesterday_or_start(request))
    request.status = RoomRequest.Status.WITHDRAWN
    clear_offer(request)
    request.save()
    RoomRequest.objects.filter(pk=request.pk).update(delete_on=deletion_day(timezone.localdate()))
    mails.tell_office(request, "Zurückgezogen")


def _yesterday_or_start(request):
    return max(request.starts_on, timezone.localdate() - timedelta(days=1))


def submit(request):
    """Stores a new request and tells both sides. Sending twice finds the first one again."""
    with transaction.atomic():
        lock()
        earlier = request.nonce and RoomRequest.objects.live().filter(nonce=request.nonce).first()
        if earlier:
            return earlier
        while RoomRequest.objects.filter(reference=request.reference).exists():
            request.reference = RoomRequest._meta.get_field("reference").get_default()
        request.renew_link()
        request.delete_on = deletion_day(request.ends_on)
        request.save()
        mails.tell(request, "received")
        mails.tell_office(request, "Neue Raumanfrage")
    return request


def rivals(request, house=None):
    """Other open requests for the same time. The clerk decides, the order of the groups helps."""
    house = house or House()
    space = house.spaces[request.space_id]
    clock, near = Clock(house), {s.pk for s in house.related(space)}
    others = (
        RoomRequest.objects.live()
        .filter(status__in=RoomRequest.OPEN, space__in=near)
        .filter(starts_on__lte=request.ends_on, ends_on__gte=request.starts_on)
        .exclude(pk=request.pk)
        .select_related("space", "group")
    )
    own, found = clock.dates(request).wanted, []
    for other in others:
        days = [
            o for o in own for p in clock.dates(other).wanted if o.starts_at < p.ends_at and p.starts_at < o.ends_at
        ]
        if days:
            found.append((other, days))
    return sorted(found, key=lambda row: row[0].group.position)


def estimate(space, group, starts_at, ends_at, times=1):
    """What it will probably cost, or None if there is no tariff. Not binding."""
    tariff = space.tariffs.filter(group=group).first()
    if tariff is None:
        return None
    hours = (ends_at - starts_at).total_seconds() / 3600
    each = tariff.base + tariff.per_hour * round(hours * 4) / 4
    return {"tariff": tariff, "each": each, "times": times, "total": each * times}


def short_days(days, limit=12):
    """Di 3.2., Di 10.2. and so on, for lists in the admin."""
    days = list(days)
    text = ", ".join(date_format(d, "D j.n.y") for d in days[:limit])
    return f"{text} und {len(days) - limit} weitere" if len(days) > limit else text


def offer_of(request):
    if not request.offer_space:
        return None
    start, end = span(request.offer_on, request.offer_begins, request.offer_ends)
    return {"space": request.offer_space, "start": start, "end": end}
