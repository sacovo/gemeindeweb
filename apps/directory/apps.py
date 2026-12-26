from django.apps import AppConfig


class DirectoryConfig(AppConfig):
    name = "apps.directory"
    verbose_name = "Verwaltung"
    content_models = ["Department"]
    content_loader = "apps.directory.loading.load_departments"
    assistant = "apps.directory.assistant"
    role_permissions = {
        "redaktion": [
            "directory.view_department",
            "directory.change_department",
        ],
    }
