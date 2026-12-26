from celery.schedules import crontab
from django.apps import AppConfig


class SearchConfig(AppConfig):
    name = "apps.search"
    verbose_name = "Suche"
    content_models = ["Synonym"]
    content_loader = "apps.search.loading.load_synonyms"
    assistant = "apps.search.assistant"
    beat_schedule = {
        "rebuild-search": {"task": "apps.search.tasks.rebuild", "schedule": crontab(minute=30, hour=3)},
    }
    role_permissions = {
        "redaktion": [
            "search.view_synonym",
            "search.add_synonym",
            "search.change_synonym",
            "search.delete_synonym",
        ],
    }

    def ready(self):
        from . import signals  # noqa: F401
