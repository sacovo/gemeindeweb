import logging

from celery import shared_task

from apps.core.personal_data import forget_traces

from .models import Media

logger = logging.getLogger(__name__)


@shared_task
def remove_unfinished_uploads():
    """Files whose question about personal data was never answered. They were never public."""
    count = 0
    for media in Media.objects.unfinished():
        try:
            forget_traces(media)
            media.erase()
            count += 1
        except Exception:
            logger.exception("Could not remove upload %s", media.pk)
    return count
