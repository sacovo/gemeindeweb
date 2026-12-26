from celery.schedules import crontab
from django.apps import AppConfig
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured


class CoreConfig(AppConfig):
    name = "apps.core"
    verbose_name = "Gemeinde"
    content_models = ["SiteConfig", "OpeningHours", "LegacyRedirect"]
    content_loader = "apps.core.loading.load_site"
    assistant = "apps.core.assistant"
    beat_schedule = {
        "erase-personal-data": {
            "task": "apps.core.tasks.erase_personal_data",
            "schedule": crontab(minute=2, hour="0,6"),
        },
    }
    if settings.DEMO_FOLDER:
        beat_schedule["reset-demo"] = {"task": "apps.core.tasks.reset_demo", "schedule": crontab(minute=1, hour=0)}
    role_permissions = {
        "kanzlei": [
            "core.view_erasure",
        ],
        "administration": [
            "core.view_siteconfig",
            "core.change_siteconfig",
            "core.view_openinghours",
            "core.add_openinghours",
            "core.change_openinghours",
            "core.delete_openinghours",
            "core.view_legacyredirect",
            "core.add_legacyredirect",
            "core.change_legacyredirect",
            "core.delete_legacyredirect",
            "core.view_erasure",
        ],
    }

    def ready(self):
        from config.celery import app

        from .registration import declared

        schedule = {}
        for config, entries in declared("beat_schedule"):
            # The nightly deletion of personal data is among them, so none may silently replace another.
            if twice := schedule.keys() & entries.keys():
                raise ImproperlyConfigured(f"{config.name}: {twice} is already in the schedule of another app.")
            schedule |= entries
        app.conf.beat_schedule = schedule
