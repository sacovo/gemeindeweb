from django.apps import AppConfig


class SearchConfig(AppConfig):
    name = "apps.search"
    verbose_name = "Suche"

    def ready(self):
        from . import signals  # noqa: F401
