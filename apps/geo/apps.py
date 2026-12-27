from celery.schedules import crontab
from django.apps import AppConfig


class GeoConfig(AppConfig):
    name = "apps.geo"
    verbose_name = "Grundstücke"
    content_models = ["GeoState", "Address", "HazardArea", "ParcelExtract", "MapSheet"]
    content_loader = "apps.geo.demo.load_parcels"
    assistant = "apps.geo.assistant"
    beat_schedule = {
        "geo": {"task": "apps.geo.tasks.nightly", "schedule": crontab(minute=20, hour=4)},
    }
    role_permissions = {
        "administration": [
            "geo.view_geostate",
            "geo.change_geostate",
        ],
    }

    def ready(self):
        from apps.permits.hooks import register_address_search, register_parcel_lookup

        from . import signals  # noqa: F401
        from .links import address_search, parcel_page

        register_parcel_lookup(parcel_page)
        register_address_search(address_search)
