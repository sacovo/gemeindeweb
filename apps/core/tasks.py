import logging

from celery import shared_task
from django.apps import apps
from django.conf import settings
from django.core.management import call_command
from django.utils import timezone

from .personal_data import PersonalData, erase

logger = logging.getLogger(__name__)


@shared_task
def reset_demo():
    """Dates in the demo are relative to today, so it is loaded afresh every night."""
    if settings.DEMO_FOLDER:
        call_command("load_commune", settings.DEMO_FOLDER, reset=True)


@shared_task
def erase_personal_data():
    """Nightly. One failure must not keep the rest from being erased."""
    count = 0
    for model in apps.get_models():
        if not issubclass(model, PersonalData):
            continue
        for obj in model._base_manager.filter(personal_data="yes", delete_on__lte=timezone.localdate()):
            try:
                if not obj.ready_to_erase():
                    continue
                erase(obj)
                count += 1
            except Exception:
                logger.exception("Could not erase %s %s", model._meta.label, obj.pk)
    return count
