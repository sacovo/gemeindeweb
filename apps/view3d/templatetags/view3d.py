from datetime import date

from django import template
from django.urls import reverse

from apps.core.models import SiteConfig
from apps.core.modules import is_enabled
from apps.view3d import data

register = template.Library()


@register.simple_tag
def view3d_commune():
    """Name of the commune to look at, or nothing as long as the module is off or has no data."""
    if not is_enabled("view3d"):
        return ""
    manifest = data.current(SiteConfig.load().bfs_number)
    return manifest["name"] if manifest else ""


@register.filter
def thousands(number):
    """Swiss style from five digits on: 4845, 12’400."""
    return f"{number:,}".replace(",", "’") if number > 9999 else str(number)


@register.filter
def metres(number):
    return f"{thousands(number)} m"


@register.filter
def isodate(text):
    day = date.fromisoformat(text)
    return f"{day.day}.{day.month}.{day.year}"


@register.simple_tag
def valley_link():
    """Address of the start page «Tal», or nothing if this website has none."""
    from apps.view3d.landing import terrain

    return reverse("valley") if terrain() else ""
