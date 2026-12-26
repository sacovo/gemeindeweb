from django.apps import AppConfig


class SchoolConfig(AppConfig):
    name = "apps.school"
    verbose_name = "Schulkalender"
    content_models = ["SchoolCalendar"]
    content_loader = "apps.school.loading.load_school"
    assistant = "apps.school.assistant"
    roles = [
        {
            "slug": "schule",
            "position": 70,
            "name": "Schulkalender",
            "description": "Erfasst Schuljahre, Ferien und schulfreie Tage.",
        },
    ]
    role_permissions = {
        "schule": [
            "school.view_schoolcalendar",
            "school.add_schoolcalendar",
            "school.change_schoolcalendar",
            "school.delete_schoolcalendar",
            "school.view_schoolyear",
            "school.add_schoolyear",
            "school.change_schoolyear",
            "school.delete_schoolyear",
            "school.view_dayoff",
            "school.add_dayoff",
            "school.change_dayoff",
            "school.delete_dayoff",
        ],
    }
