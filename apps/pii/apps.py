from celery.schedules import crontab
from django.apps import AppConfig
from django.conf import settings


class PiiConfig(AppConfig):
    name = "apps.pii"
    verbose_name = "Personendaten"
    content_models = ["Hint", "Confirmation"]
    if settings.ADMIN_ENABLED:
        beat_schedule = {
            "hint-personal-data": {
                "task": "apps.pii.tasks.scan_public_content",
                "schedule": crontab(minute=30, hour=2),
            },
        }
