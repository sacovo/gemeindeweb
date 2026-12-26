from apps.core.loading import redirect, to_slug
from apps.core.models import SiteConfig

from .models import Department


def department(slug):
    return Department.objects.get(slug=slug) if slug else None


def load_departments(source):
    for row in source.read("departments"):
        old = row.pop("old", "")
        obj, _ = Department.objects.update_or_create(slug=row.pop("slug", to_slug(row["name"])), defaults=row)
        redirect(old, obj)
    SiteConfig.objects.update(building_department=department(source.read("site").get("building_department")))
