import logging
from datetime import timedelta

from celery import shared_task
from django.core.mail import EmailMessage
from django.db import transaction
from django.utils import timezone

from apps.forms import crypto

logger = logging.getLogger(__name__)


def queue(pk):
    """The mail is in the database already. If the queue is down, send_open_mails finds it."""
    try:
        send_mail.apply_async((pk,), retry=False)
    except Exception as error:
        logger.warning("Queue not reachable, room mail %s follows later: %s", pk, type(error).__name__)


@shared_task
def send_mail(pk):
    from .models import Mail

    try:
        with transaction.atomic():
            mail = Mail.objects.filter(pk=pk, sent_at=None).select_for_update(skip_locked=True).first()
            if not mail:
                return
            content = mail.content
            reply = [content["reply"]] if content.get("reply") else None
            EmailMessage(content["title"], content["text"], to=[content["to"]], reply_to=reply).send()
            mail.content, mail.sent_at = {}, timezone.now()
            mail.save()
    except crypto.Unreadable:
        logger.error("Room mail %s cannot be read. Check FORMS_KEY.", pk)
    except Exception as error:  # The text of mail errors contains addresses, so only the kind is logged.
        logger.error("Room mail %s failed and will be tried again: %s", pk, type(error).__name__)


@shared_task
def send_open_mails():
    from .models import Mail

    before = timezone.now() - timedelta(minutes=5)
    for pk in Mail.objects.filter(sent_at=None, created_at__lt=before).values_list("pk", flat=True):
        send_mail(pk)


@shared_task
def nightly():
    """Deletes what is due. One failure must not keep the rest from being done."""
    from apps.core.personal_data import erase

    from .models import Booking, Mail, RoomRequest, Series

    today, count = timezone.localdate(), 0
    # Requests first: their series and bookings go along. Single dates of a series wait for the series.
    own = Booking.objects.filter(request=None, series=None)
    for rows in (RoomRequest.objects.all(), Series.objects.filter(request=None), own):
        for obj in rows.filter(delete_on__lte=today):
            try:
                erase(obj)
                count += 1
            except Exception:
                logger.exception("Could not erase %s %s", type(obj).__name__, obj.pk)
    Mail.objects.filter(created_at__lt=timezone.now() - timedelta(days=30)).delete()
    return count
