from celery.schedules import crontab
from django.apps import AppConfig


class FormsConfig(AppConfig):
    name = "apps.forms"
    verbose_name = "Formulare"
    content_models = ["FormDefinition"]
    content_loader = "apps.forms.loading.load_forms"
    assistant = "apps.forms.assistant"
    beat_schedule = {
        "forms-delete": {"task": "apps.forms.tasks.delete_old", "schedule": crontab(minute=10, hour="0,6")},
        "forms-mail": {"task": "apps.forms.tasks.send_open_mails", "schedule": crontab(minute="*/10")},
    }
    roles = [
        {
            "slug": "formulare",
            "position": 40,
            "name": "Formulare",
            "description": "Liest und erledigt, was über Formulare eingeht.",
        },
    ]
    role_permissions = {
        "redaktion": [
            "forms.view_formdefinition",
            "forms.add_formdefinition",
            "forms.change_formdefinition",
            "forms.view_formfield",
            "forms.add_formfield",
            "forms.change_formfield",
            "forms.delete_formfield",
        ],
        "formulare": [
            "forms.view_formdefinition",
            "forms.view_submission",
            "forms.change_submission",
        ],
    }

    def ready(self):
        from . import checks  # noqa: F401
