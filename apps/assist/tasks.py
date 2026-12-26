from datetime import timedelta

from celery import shared_task
from django.utils import timezone

from .models import Call


@shared_task
def read_calendar(pk, step, **options):
    from .waste.imports import work

    work(pk, step, **options)


@shared_task
def suggest_summary(pk, user_pk, token):
    from .summary import work

    work(pk, user_pk, token)


@shared_task
def clean_up():
    """Nightly. The list of requests is kept for 400 days, so that a year can be compared."""
    from .waste.imports import clean_up as clean_imports

    clean_imports()
    Call.objects.filter(at__lt=timezone.now() - timedelta(days=400)).delete()
