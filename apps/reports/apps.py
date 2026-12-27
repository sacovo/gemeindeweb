from celery.schedules import crontab
from django.apps import AppConfig


class ReportsConfig(AppConfig):
    name = "apps.reports"
    verbose_name = "Schadenmeldungen"
    content_models = ["ReportSettings", "Category", "Report", "ReportPhoto"]
    content_loader = "apps.reports.loading.load_reports"
    assistant = "apps.reports.assistant"
    beat_schedule = {
        "reports-nightly": {"task": "apps.reports.tasks.nightly", "schedule": crontab(minute=35, hour="0,6")},
    }
    roles = [
        {
            "slug": "meldungen",
            "position": 65,
            "name": "Schadenmeldungen",
            "description": "Bearbeitet Schadenmeldungen, gibt Texte und Fotos frei, pflegt Kategorien.",
        },
    ]
    role_permissions = {
        "meldungen": [
            "reports.view_report",
            "reports.change_report",
            "reports.view_category",
            "reports.add_category",
            "reports.change_category",
            "reports.delete_category",
            "reports.view_reportsettings",
            "reports.change_reportsettings",
            "directory.view_department",
            "services.view_service",
        ],
    }

    def ready(self):
        from . import checks, signals  # noqa: F401
