from celery.schedules import crontab
from django.apps import AppConfig


class PublicationsConfig(AppConfig):
    name = "apps.publications"
    verbose_name = "Amtliche Ausgaben"
    content_models = ["Issue"]
    content_loader = "apps.publications.loading.load_issues"
    beat_schedule = {
        "erase-attachments": {
            "task": "apps.publications.tasks.erase_attachments",
            "schedule": crontab(minute=4, hour="0,6"),
        },
    }
    role_permissions = {
        "kanzlei": [
            "publications.view_issue",
            "publications.add_issue",
            "publications.change_issue",
            "publications.delete_issue",
            "publications.publish_issue",
        ],
    }
