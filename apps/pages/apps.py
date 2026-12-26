from celery.schedules import crontab
from django.apps import AppConfig


class PagesConfig(AppConfig):
    name = "apps.pages"
    verbose_name = "Seiten"
    content_models = ["Media", "Page"]
    content_loader = "apps.pages.loading.load_pages"
    before_reset = "apps.pages.loading.remove_files"
    assistant = "apps.pages.assistant"
    beat_schedule = {
        "remove-unfinished-uploads": {
            "task": "apps.pages.tasks.remove_unfinished_uploads",
            "schedule": crontab(minute=3, hour=0),
        },
    }
    role_permissions = {
        "redaktion": [
            "pages.view_page",
            "pages.add_page",
            "pages.change_page",
            "pages.view_media",
            "pages.add_media",
            "pages.change_media",
        ],
        "kanzlei": [
            "pages.view_page",
            "pages.add_page",
            "pages.change_page",
            "pages.publish_page",
            "pages.view_media",
            "pages.add_media",
            "pages.change_media",
            "pages.delete_media",
        ],
    }
