from datetime import timedelta

from celery import shared_task
from django.utils import timezone

from .models import CollectionDate, Schedule


@shared_task
def generate_schedule(pk):
    schedule = Schedule.objects.filter(pk=pk).first()
    if schedule:
        schedule.generate()


@shared_task
def extend_calendars():
    """Weekly: rewrite running schedules and drop dates older than a year."""
    today = timezone.localdate()
    for schedule in Schedule.objects.filter(ends_on__gte=today):
        schedule.generate()
    CollectionDate.objects.filter(date__lt=today - timedelta(days=365)).delete()
