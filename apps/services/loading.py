from apps.core.loading import redirect, to_slug
from apps.directory.loading import department
from apps.directory.models import Department

from .models import Service, Topic


def load_services(source):
    """The steps and groups of a topic point to services, which point to topics."""
    _topics(source.read("topics"))
    _services(source.read("services"))
    _topic_details(source.read("topics"))


def _topics(rows):
    for i, row in enumerate(rows):
        old = row.pop("old", "")
        row.pop("steps", None)
        row.pop("groups", None)
        row["department"] = department(row.get("department"))
        obj, _ = Topic.objects.update_or_create(
            slug=row.pop("slug", to_slug(row["name"])), defaults={"position": i, **row}
        )
        redirect(old, obj)


def _services(rows):
    for row in rows:
        old, topics, dep = row.pop("old", ""), row.pop("topics", []), row.pop("department", None)
        routes = row.pop("routes", [])
        row["department"] = Department.objects.filter(slug=dep).first() if dep else None
        obj, _ = Service.objects.update_or_create(slug=row.pop("slug", to_slug(row["title"])), defaults=row)
        obj.topics.set(Topic.objects.filter(slug__in=topics))
        obj.routes.all().delete()
        for i, route in enumerate(routes):
            obj.routes.create(position=i, **route)
        redirect(old, obj)


def _topic_details(rows):
    for row in rows:
        topic = Topic.objects.get(slug=row.get("slug", to_slug(row["name"])))
        topic.steps.all().delete()
        topic.groups.all().delete()
        for i, step in enumerate(row.get("steps", [])):
            service, place = step.pop("service", None), step.pop("department", None)
            topic.steps.create(
                position=i,
                service=Service.objects.get(slug=service) if service else None,
                department=department(place),
                **step,
            )
        for i, group in enumerate(row.get("groups", [])):
            entry = topic.groups.create(position=i, name=group["name"])
            entry.services.set([Service.objects.get(slug=slug) for slug in group["services"]])
