import logging
from datetime import timedelta

from celery import shared_task
from django.utils import timezone

logger = logging.getLogger(__name__)


@shared_task
def nightly():
    """Deletes what is due. One failure must not keep the rest from being done."""
    from apps.core.personal_data import erase

    from .models import Report, ReportPhoto

    today, count = timezone.localdate(), 0
    for report in Report.objects.filter(delete_on__lte=today):
        try:
            erase(report)
            count += 1
        except Exception:
            logger.exception("Could not erase report %s", report.pk)
    # update() and not save(): this also works without the key.
    Report.objects.filter(contact_until__lte=today).exclude(contact_encrypted=b"").update(contact_encrypted=b"")
    ReportPhoto.objects.filter(report=None, created_at__lt=timezone.now() - timedelta(days=1)).delete()
    return count
