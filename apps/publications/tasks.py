import logging

from celery import shared_task
from django.db.models import Q
from django.utils import timezone

from .models import Document
from .services import erase_document

logger = logging.getLogger(__name__)


@shared_task
def erase_attachments():
    """They are already hidden by then. Issue, number and checksum stay."""
    today, count = timezone.localdate(), 0
    due = Document.objects.filter(position__gt=0, erased_at=None).filter(
        Q(public_until__lt=today) | Q(notice__public_until__lt=today) | Q(notice=None)
    )
    for document in due:
        try:
            erase_document(document)
            count += 1
        except Exception:
            logger.exception("Could not erase attachment %s", document.pk)
    return count
