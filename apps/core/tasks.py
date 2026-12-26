from celery import shared_task
from django.conf import settings
from django.core.management import call_command


@shared_task
def reset_demo():
    """Dates in the demo are relative to today, so it is loaded afresh every night."""
    if settings.DEMO_FOLDER:
        call_command("load_commune", settings.DEMO_FOLDER, reset=True)
