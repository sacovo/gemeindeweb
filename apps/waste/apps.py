from celery.schedules import crontab
from django.apps import AppConfig


class WasteConfig(AppConfig):
    name = "apps.waste"
    verbose_name = "Entsorgung"
    content_models = ["Zone", "WasteType"]
    content_loader = "apps.waste.loading.load_waste"
    assistant = "apps.waste.assistant"
    beat_schedule = {
        "waste-dates": {
            "task": "apps.waste.tasks.extend_calendars",
            "schedule": crontab(minute=0, hour=3, day_of_week=1),
        },
    }
    roles = [
        {
            "slug": "entsorgung",
            "position": 30,
            "name": "Entsorgung",
            "description": "Pflegt Abfallarten, Sammelpläne, Ausnahmen, Sammeltage und Zonen.",
        },
    ]
    role_permissions = {
        "entsorgung": [
            "waste.view_wastetype",
            "waste.add_wastetype",
            "waste.change_wastetype",
            "waste.delete_wastetype",
            "waste.view_schedule",
            "waste.add_schedule",
            "waste.change_schedule",
            "waste.delete_schedule",
            "waste.view_scheduleexception",
            "waste.add_scheduleexception",
            "waste.change_scheduleexception",
            "waste.delete_scheduleexception",
            "waste.view_collectiondate",
            "waste.add_collectiondate",
            "waste.change_collectiondate",
            "waste.delete_collectiondate",
            "waste.view_zone",
            "waste.add_zone",
            "waste.change_zone",
            "waste.delete_zone",
        ],
    }
