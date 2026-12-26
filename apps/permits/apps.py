from celery.schedules import crontab
from django.apps import AppConfig


class PermitsConfig(AppConfig):
    name = "apps.permits"
    verbose_name = "Baugesuche"
    content_models = ["Dossier", "ProjectKind", "PermitSettings"]
    content_loader = "apps.permits.loading.load_permits"
    load_after = ["apps.precheck"]  # one of the example dossiers is compared with the rules
    beat_schedule = {
        "permits-nightly": {"task": "apps.permits.tasks.nightly", "schedule": crontab(minute=20, hour="0,6")},
        "permits-mail": {"task": "apps.permits.tasks.send_open_mails", "schedule": crontab(minute="5-59/10")},
    }
    roles = [
        {
            "slug": "bauamt",
            "position": 50,
            "name": "Bauamt",
            "description": "Bearbeitet Voranfragen und Baugesuche und entwirft dazu amtliche Mitteilungen.",
        },
    ]
    role_permissions = {
        "bauamt": [
            "permits.view_dossier",
            "permits.change_dossier",
            "permits.view_projectkind",
            "permits.add_projectkind",
            "permits.change_projectkind",
            "permits.delete_projectkind",
            "permits.view_requirement",
            "permits.add_requirement",
            "permits.change_requirement",
            "permits.delete_requirement",
            "permits.view_permitsettings",
            "permits.change_permitsettings",
            "notices.view_notice",
            "notices.add_notice",
            "notices.change_notice",
        ],
    }

    def ready(self):
        from . import checks  # noqa: F401
