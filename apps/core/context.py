from .models import SiteConfig


def site(request):
    if request.path.startswith("/admin/"):
        return {}
    config = SiteConfig.load()
    return {"site": config, "opening": config.opening_status(), "hours": config.hours.all() if config.pk else []}
