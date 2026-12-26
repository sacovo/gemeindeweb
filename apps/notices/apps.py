from celery.schedules import crontab
from django.apps import AppConfig


class NoticesConfig(AppConfig):
    name = "apps.notices"
    verbose_name = "Amtliche Mitteilungen"
    content_models = ["Notice"]
    content_loader = "apps.notices.loading.load_notices"
    assistant = "apps.notices.assistant"
    beat_schedule = {
        "expire-notices": {"task": "apps.notices.tasks.purge_expired", "schedule": crontab(minute=5, hour=0)},
    }
    role_permissions = {
        "kanzlei": [
            "notices.view_notice",
            "notices.add_notice",
            "notices.change_notice",
            "notices.delete_notice",
            "notices.publish_notice",
        ],
    }
