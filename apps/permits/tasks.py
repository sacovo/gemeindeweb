import logging
from datetime import timedelta

from celery import shared_task
from django.db import transaction
from django.utils import timezone

from apps.forms import crypto

from .models import REMIND_DAYS, Dossier, DossierFile, Mail, PreparedDraft

logger = logging.getLogger(__name__)
WARN_DAYS = 14


def queue(pk):
    """The mail is in the database already. If the queue is down, send_open_mails finds it."""
    try:
        send_mail.apply_async((pk,), retry=False)
    except Exception as error:
        logger.warning("Queue not reachable, permit mail %s follows later: %s", pk, type(error).__name__)


@shared_task
def send_mail(pk):
    from .mails import build

    try:
        with transaction.atomic():
            rows = Mail.objects.filter(pk=pk, sent_at=None).select_for_update(skip_locked=True, of=("self",))
            mail = rows.select_related("dossier").first()
            if not mail:
                return
            message = build(mail)
            if message:
                message.send()
            Mail.objects.filter(pk=pk).update(sent_at=timezone.now())
    except crypto.Unreadable:
        logger.error("Dossier of mail %s cannot be read. Check FORMS_KEY.", pk)
    except Exception as error:  # The text of mail errors contains addresses, so only the kind is logged.
        logger.error("Permit mail %s failed and will be tried again: %s", pk, type(error).__name__)


@shared_task
def send_open_mails():
    before = timezone.now() - timedelta(minutes=5)
    for pk in Mail.objects.filter(sent_at=None, created_at__lt=before).values_list("pk", flat=True):
        send_mail(pk)


@shared_task
def nightly():
    """Reminds, warns and deletes. One failure must not keep the rest from being done."""
    from apps.core.personal_data import erase

    from . import storage
    from .services import tell

    now, today = timezone.now(), timezone.localdate()
    soon = Dossier.objects.live().filter(reminded_at=None)
    drafts = soon.filter(status=Dossier.Status.DRAFT, delete_on__lte=today + timedelta(days=REMIND_DAYS))
    forgotten = soon.filter(downloaded_at=None, delete_on__lte=today + timedelta(days=WARN_DAYS)).exclude(
        status=Dossier.Status.DRAFT
    )
    for rows, kind in ((drafts, Mail.Kind.REMINDER), (forgotten, Mail.Kind.NOT_DOWNLOADED)):
        for dossier in rows:
            with transaction.atomic():
                tell(dossier, kind)
                Dossier.objects.filter(pk=dossier.pk).update(reminded_at=now)
    count = 0
    for dossier in Dossier.objects.filter(delete_on__lte=today):
        try:
            erase(dossier)
            count += 1
        except Exception:
            logger.exception("Could not erase dossier %s", dossier.pk)
    for file in DossierFile.objects.filter(is_complete=False, created_at__lt=now - timedelta(days=2)).select_related(
        "dossier"
    ):
        storage.remove(file)
        file.delete()
    PreparedDraft.objects.filter(expires_at__lte=now).delete()
    storage.remove_orphans(lambda: {str(room) for room in Dossier.objects.values_list("room", flat=True)})
    return count
