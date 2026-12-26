import logging
from datetime import timedelta

from celery import shared_task
from django.conf import settings
from django.core.mail import EmailMessage
from django.db import transaction
from django.db.models import Q
from django.urls import reverse
from django.utils import timezone

from . import crypto
from .models import AccessLog, Submission, Upload, purge

logger = logging.getLogger(__name__)


def _notify(entry):
    to = entry.form.recipient
    if not to:
        return
    path = reverse("admin:forms_submission_change", args=[entry.pk]) if settings.ADMIN_ENABLED else ""
    EmailMessage(
        f"Neuer Eintrag {entry}: {entry.definition['title']}",
        f"Im Formular «{entry.definition['title']}» ist ein neuer Eintrag eingegangen.\n\n"
        f"Referenznummer: {entry}\n"
        f"Ansehen: {settings.SITE_URL}{path}\n\n"
        f"Der Eintrag wird am {entry.delete_on:%d.%m.%Y} gelöscht.\n",
        to=[to],
    ).send()


def _confirm(entry):
    to = entry.confirmation_address
    if not to:
        return
    department = entry.form.department
    contact = [department.name, department.phone, department.email] if department else []
    EmailMessage(
        f"Wir haben Ihre Angaben erhalten ({entry})",
        f"Guten Tag\n\nIhr Formular «{entry.definition['title']}» ist bei uns angekommen.\n\n"
        f"Referenznummer: {entry}\n\n{entry.form.confirmation}\n\n" + "\n".join(filter(None, contact)) + "\n",
        to=[to],
        reply_to=[department.email] if department and department.email else None,
    ).send()


@shared_task
def send_mails(pk):
    """Each mail is marked once it is out. What fails stays open and is tried again by send_open_mails."""
    for name, send in (("notified_at", _notify), ("confirmed_at", _confirm)):
        try:
            with transaction.atomic():
                rows = Submission.objects.live().filter(pk=pk, **{name: None})
                entry = rows.select_for_update(skip_locked=True).first()
                if entry:
                    send(entry)
                    Submission.objects.filter(pk=pk).update(**{name: timezone.now()})
        except crypto.Unreadable:
            logger.error("Entry %s cannot be read. Check FORMS_KEY.", pk)
        except Exception as error:  # The text of mail errors contains addresses, so only the kind is logged.
            logger.error("Mail for entry %s failed and will be tried again: %s", pk, type(error).__name__)


@shared_task
def send_open_mails():
    before = timezone.now() - timedelta(minutes=5)
    rows = Submission.objects.live().filter(Q(notified_at=None) | Q(confirmed_at=None), created_at__lt=before)
    for pk in rows.values_list("pk", flat=True):
        send_mails(pk)


@shared_task
def delete_old():
    """Nightly. Entries, files nobody sent, and the access log after a year."""
    now = timezone.now()
    Upload.objects.filter(submission=None, created_at__lt=now - timedelta(days=1)).delete()
    AccessLog.objects.filter(at__lt=now - timedelta(days=365)).delete()
    return purge()
