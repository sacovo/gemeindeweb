from django.conf import settings

from .models import SiteConfig


def site(request):
    if request.path.startswith("/admin/"):
        return {}
    config = SiteConfig.load()
    return {
        "site": config,
        "modules": config.modules,
        "source_url": settings.SOURCE_URL,
        "opening": config.opening_status(),
        "hours": config.hours.all() if config.pk else [],
    }
