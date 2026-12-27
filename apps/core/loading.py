"""What the content loaders of all apps share, and the loader for the municipality itself.

A loader reads JSON files of one folder and may run again at any time: it updates what is there.
"""

import json
from datetime import date, time, timedelta
from pathlib import Path

from django.utils import timezone
from django.utils.text import slugify

from apps.search.engine import fold

from .models import LegacyRedirect, OpeningHours, SiteConfig

WEEKDAYS = ["mo", "di", "mi", "do", "fr", "sa", "so"]


class Source:
    """The folder of a commune."""

    def __init__(self, folder):
        self.folder = Path(folder)
        self.reading = "site.json"  # for error messages

    def read(self, name, default=()):
        """The content of a file, new for every call, because loaders take it apart. Most files are optional."""
        path = self.folder / f"{name}.json"
        self.reading = path.name
        return json.loads(path.read_text()) if path.exists() else default


def to_date(value):
    """ISO date, or relative to today for examples: 12, or "12 sa" for the first Saturday from then on."""
    if isinstance(value, int):
        return timezone.localdate() + timedelta(days=value)
    days, _, weekday = value.partition(" ")
    if weekday:
        day = timezone.localdate() + timedelta(days=int(days))
        return day + timedelta(days=(WEEKDAYS.index(weekday) - day.weekday()) % 7)
    return date.fromisoformat(value)


def to_slug(text):
    return slugify(fold(text))[:100]


def redirect(old, obj):
    """The address on the previous website leads to the new page."""
    if old:
        LegacyRedirect.objects.update_or_create(old_path=old, defaults={"new_path": obj.get_absolute_url()})


def pick(model, value, field="slug"):
    """The object that a file refers to. Files are written by hand, so a wrong name gets a helpful answer."""
    found = model.objects.filter(**{field: value}).first()
    if not found:
        known = ", ".join(model.objects.order_by(field).values_list(field, flat=True)) or "keine"
        raise ValueError(f"{model._meta.verbose_name} «{value}» gibt es nicht. Vorhanden: {known}")
    return found


def switch_on(module):
    site = SiteConfig.load()
    if module not in site.modules:
        site.modules = [*site.modules, module]
        site.save(update_fields=["modules"])


def load_site(source):
    data = source.read("site")
    hours = data.pop("hours", [])
    data.pop("building_department", None)  # apps.directory sets it, once there are departments
    site, _ = SiteConfig.objects.update_or_create(pk=1, defaults=data)
    site.clean()  # the colour has to be readable on white
    site.hours.all().delete()
    for weekday, opens, closes in hours:
        OpeningHours.objects.create(
            site=site, weekday=weekday, opens=time.fromisoformat(opens), closes=time.fromisoformat(closes)
        )
