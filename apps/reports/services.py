"""Everything that changes a report. Views and the admin only talk to these functions."""

import math
from datetime import timedelta

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import F, Q
from django.urls import reverse
from django.utils import timezone

from apps.core.personal_data import erase
from apps.forms import crypto
from apps.rooms import mails

from .models import PUBLIC_GRID, Report, ReportPhoto, ReportSettings

NEARBY = 100  # Metres


def is_demo():
    return bool(settings.DEMO_FOLDER)


def can_store():
    return not is_demo() and crypto.available()


def submit(report, photos=()):
    """Stores a new report and tells both sides. Sending twice finds the first one again."""
    conf = ReportSettings.load()
    report.is_public = conf.show_at_once
    report.contact_until = timezone.localdate() + timedelta(days=conf.contact_days)
    try:
        with transaction.atomic():
            while Report.objects.filter(reference=report.reference).exists():
                report.reference = Report._meta.get_field("reference").get_default()
            report.renew_link()
            report.save()
            ReportPhoto.objects.filter(pk__in=[p.pk for p in photos], report=None).update(report=report)
            if report.contact.get("email"):
                _tell(report, "Ihre Meldung ist angekommen")
            _tell_office(report, "Neue Schadenmeldung")
    except IntegrityError:
        earlier = report.nonce and Report.objects.live().filter(nonce=report.nonce).first()
        if not earlier:
            raise
        return earlier
    return report


def set_status(report, status, answer=None):
    """Closing starts the time until deletion, opening again stops it. The person hears about it if they want to."""
    before = report.status, report.answer
    report.status = status
    if answer is not None:
        report.answer = answer
    if report.is_open:
        report.closed_on = report.delete_on = None
    elif report.closed_on is None:
        report.closed_on = timezone.localdate()
        report.delete_on = report.closed_on + timedelta(days=ReportSettings.load().keep_days)
    if (report.status, report.answer) == before:
        return False
    report.save()
    return _tell(report, f"Ihre Meldung: {report.get_status_display()}")


def pass_to(report, category):
    """Another category, and with it maybe another office."""
    if category == report.category:
        return
    report.category = category
    report.save()
    _tell_office(report, "Schadenmeldung für Sie")


def release(report, text, photos):
    """The clerk has looked at the text and at each photo."""
    report.public_text = text
    report.save()
    report.photos.update(is_public=False)
    report.photos.filter(pk__in=photos).update(is_public=True)


def withdraw(report):
    """By the person who reported it. Everything goes at once."""
    report.delete_on = timezone.localdate()
    erase(report)


def also_seen(report):
    Report.objects.filter(pk=report.pk).update(seen_count=F("seen_count") + 1)


def nearby(east, north, category=None):
    """[(report, metres)] of what is public around a point: the same category first, then the closest.

    Measured to the public point. Otherwise a few questions from different places would give the exact one away.
    """
    reach = NEARBY + PUBLIC_GRID
    box = Q(east__range=(east - reach, east + reach), north__range=(north - reach, north + reach))
    rows = []
    for report in Report.objects.public().filter(box).select_related("category"):
        distance = math.dist(report.public_point, (east, north))
        if distance <= NEARBY:
            rows.append((report, round(distance / PUBLIC_GRID) * PUBLIC_GRID))
    return sorted(rows, key=lambda row: (row[0].category != category, row[1]))[:8]


# Mails carry the reference and the link, nothing anybody typed.


def _tell(report, title):
    office = report.category.office
    if not report.contact.get("email"):
        return False
    contact = [office.name, office.phone, office.email] if office else []
    text = (
        f"Guten Tag\n\nIhre Meldung {report} hat den Stand «{report.get_status_display()}».\n\n"
        f"Hier sehen Sie sie:\n{report.link}\n\n"
        "Bewahren Sie den Link gut auf. Wer ihn hat, kann Ihre Meldung lesen.\n\n"
        + "\n".join(filter(None, contact))
        + "\n"
    )
    return mails.send(report.contact["email"], f"{title} ({report})", text, office)


def _tell_office(report, title):
    path = reverse("admin:reports_report_change", args=[report.pk]) if settings.ADMIN_ENABLED else ""
    text = f"Kategorie: {report.category}\nReferenznummer: {report}\nAnsehen: {settings.SITE_URL}{path}\n"
    return mails.send(report.category.recipient, f"{title} ({report})", text)
