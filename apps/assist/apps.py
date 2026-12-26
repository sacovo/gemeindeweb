from celery.schedules import crontab
from django.apps import AppConfig


class AssistConfig(AppConfig):
    name = "apps.assist"
    verbose_name = "KI-Hilfe"
    content_models = ["CalendarImport"]
    beat_schedule = {
        "assist-clean-up": {"task": "apps.assist.tasks.clean_up", "schedule": crontab(minute=40, hour=2)},
    }
