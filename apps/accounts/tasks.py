from datetime import timedelta

from celery import shared_task
from django.utils import timezone

from .models import SecurityEvent


@shared_task
def purge_old_login_logs():
    """Delete login events older than 90 days."""
    cutoff = timezone.now() - timedelta(days=90)
    deleted, _ = SecurityEvent.objects.filter(kind__in=SecurityEvent.LOGIN_KINDS, created_at__lt=cutoff).delete()
    return deleted
