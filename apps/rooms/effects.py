"""What changed school dates and closures mean for reservations. The clerk sees this before anything is saved."""

from django.utils import timezone

from apps.school.hooks import Effect

from . import mails, services
from .dates import NOT_ENTERED, Clock
from .models import Booking, RoomRequest, Series


def _admin_url(name, pk):
    from django.conf import settings
    from django.urls import reverse

    return reverse(f"admin:rooms_{name}_change", args=[pk]) if settings.ADMIN_ENABLED else ""


def rewrite(rows, inform, clock=None):
    """Writes the dates of many series again, those with priority first. Nobody is displaced by this."""
    services.lock()
    clock, effects = clock or Clock(), []
    for series in rows.select_related("space", "group", "calendar", "request").order_by("group__position", "pk"):
        report = services.regenerate(series, clock)
        if not report.changes:
            continue
        lines = []
        if report.removed:
            days = services.short_days(sorted(b.series_date for b in report.removed))
            lines.append(f"Fällt weg ({len(report.removed)}): {days}")
        if report.added:
            lines.append(f"Kommt dazu ({len(report.added)}): {services.short_days(o.day for o in report.added)}")
        for clash in report.clashes:
            who = ", ".join(f"{b.group}, {b.space}, {b.when_text}" for b in clash.bookings)
            lines.append(f"Schon besetzt, wird ausgelassen: {clash.occurrence.text}. Belegt durch: {who}")
        # Whoever enters school dates may not be allowed to see who reserved a room.
        title = f"{series.space}: {series.neutral_name}, {series.time_text}"
        effects.append(Effect(title, lines, _admin_url("series", series.pk), bool(report.clashes)))
        if inform:
            _tell(series, report)
    return effects


def _tell(series, report):
    if series.request_id:
        mails.tell(series.request, "changed")
        return
    lines = [f"Fällt weg: {b.when_text}" for b in report.removed]
    lines += [f"Kommt dazu: {o.text}" for o in report.added]
    lines += [f"Nicht möglich, weil besetzt: {c.occurrence.text}" for c in report.clashes]
    mails.tell_holder(series.space, series.contact, "Termine Ihrer Reservation haben sich geändert", lines)


def after_school_dates(calendar, inform):
    today = timezone.localdate()
    return rewrite(Series.objects.filter(calendar=calendar, ends_on__gte=today), inform)


def after_closure(inform, cancel=()):
    """(effects, single bookings that lie in a closure and stay unless the clerk cancels them)"""
    services.lock()
    clock, today, open_bookings = Clock(), timezone.localdate(), []
    effects = rewrite(Series.objects.filter(ends_on__gte=today), inform, clock)
    singles = Booking.objects.filter(
        status=Booking.Status.CONFIRMED, series=None, starts_at__gt=timezone.now()
    ).select_related("space", "group", "request")
    for booking in singles:
        closure = clock.house.closure(clock.house.spaces[booking.space_id], timezone.localdate(booking.starts_at))
        if not closure:
            continue
        if booking.pk in cancel:
            services.cancel(booking, f"Der Raum ist geschlossen: {closure.reason}.", inform)
        open_bookings.append(booking)
    return effects, open_bookings


def series_without_school_year():
    """Series that go on, although nobody knows the holidays yet."""
    clock, found = Clock(), []
    for series in Series.objects.live().filter(ends_on__gte=timezone.localdate()).select_related("space", "calendar"):
        dates = clock.dates(series, first=timezone.localdate())
        missing = [day for day, reason in dates.left_out if reason == NOT_ENTERED]
        if missing:
            found.append((series, missing[0]))
    return found


def open_requests():
    return RoomRequest.objects.live().filter(status=RoomRequest.Status.NEW).count()
