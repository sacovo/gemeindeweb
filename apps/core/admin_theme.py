from apps.core.models import SiteConfig


def site_title(request):
    return SiteConfig.load().full_name


def site_header(request):
    return SiteConfig.load().name


def site_subheader(request):
    return "Redaktion"


def environment_callback(request):
    config = SiteConfig.load()
    if config.emergency_message:
        return ["Notfallmeldung aktiv", "danger"]
    if config.is_prototype:
        return ["Prototyp", "info"]
    return None
