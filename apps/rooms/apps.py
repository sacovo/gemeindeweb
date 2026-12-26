from celery.schedules import crontab
from django.apps import AppConfig


class RoomsConfig(AppConfig):
    name = "apps.rooms"
    verbose_name = "Räume und Hallen"
    content_models = ["RoomSettings", "Building", "UserGroup", "Mail"]
    content_loader = "apps.rooms.loading.load_rooms"
    assistant = "apps.rooms.assistant"
    beat_schedule = {
        "rooms-nightly": {"task": "apps.rooms.tasks.nightly", "schedule": crontab(minute=25, hour="0,6")},
        "rooms-mail": {"task": "apps.rooms.tasks.send_open_mails", "schedule": crontab(minute="8-59/10")},
    }
    roles = [
        {
            "slug": "raeume",
            "position": 60,
            "name": "Räume",
            "description": "Bearbeitet Raumanfragen, Reservationen und Serien, pflegt Räume, Tarife und Schulkalender.",
        },
    ]
    role_permissions = {
        "raeume": [
            "rooms.view_roomrequest",
            "rooms.change_roomrequest",
            "rooms.view_booking",
            "rooms.add_booking",
            "rooms.change_booking",
            "rooms.view_series",
            "rooms.add_series",
            "rooms.change_series",
            "rooms.view_closure",
            "rooms.add_closure",
            "rooms.change_closure",
            "rooms.delete_closure",
            "rooms.view_building",
            "rooms.add_building",
            "rooms.change_building",
            "rooms.delete_building",
            "rooms.view_space",
            "rooms.add_space",
            "rooms.change_space",
            "rooms.delete_space",
            "rooms.view_openingtime",
            "rooms.add_openingtime",
            "rooms.change_openingtime",
            "rooms.delete_openingtime",
            "rooms.view_tariff",
            "rooms.add_tariff",
            "rooms.change_tariff",
            "rooms.delete_tariff",
            "rooms.view_usergroup",
            "rooms.add_usergroup",
            "rooms.change_usergroup",
            "rooms.delete_usergroup",
            "rooms.view_roomsettings",
            "rooms.change_roomsettings",
            "directory.view_department",
            "services.view_service",
            "school.view_schoolcalendar",
            "school.change_schoolcalendar",
            "school.view_schoolyear",
            "school.add_schoolyear",
            "school.change_schoolyear",
            "school.view_dayoff",
            "school.add_dayoff",
            "school.change_dayoff",
            "school.delete_dayoff",
        ],
    }

    def ready(self):
        from apps.school import hooks

        from . import checks  # noqa: F401
        from .effects import after_school_dates

        hooks.follow(after_school_dates)
