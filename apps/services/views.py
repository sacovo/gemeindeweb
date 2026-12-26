from itertools import groupby

from django.db.models import Prefetch, Q
from django.shortcuts import get_object_or_404, render

from .models import Service, Topic, TopicGroup

FOLD = str.maketrans("ÄÖÜ", "AOU")


def index(request):
    services = Service.objects.published()
    online = request.GET.get("online") == "1"
    shown = services.filter(action__in=Service.ONLINE) if online else services
    ordered = sorted(shown, key=lambda s: s.title.upper().translate(FOLD))
    groups = [
        (letter, list(items)) for letter, items in groupby(ordered, key=lambda s: s.title[0].upper().translate(FOLD))
    ]
    context = {
        "groups": groups,
        "total": services.count(),
        "total_online": services.filter(action__in=Service.ONLINE).count(),
        "topics": Topic.objects.in_use(),
        "online": online,
    }
    return render(request, "services/index.html", context)


def published_groups(topic):
    """The situations of a topic, without empty ones."""
    services = Prefetch("services", Service.objects.published(), to_attr="shown")
    return [g for g in TopicGroup.objects.filter(topic=topic).prefetch_related(services) if g.shown]


def topic(request, slug):
    obj = get_object_or_404(Topic.objects.select_related("department"), slug=slug)
    groups = published_groups(obj)
    grouped = {s.pk for g in groups for s in g.shown}
    context = {
        "topic": obj,
        "steps": obj.steps.select_related("service", "department"),
        "groups": groups,
        "rest": [s for s in Service.objects.published().in_topic(obj) if s.pk not in grouped],
    }
    return render(request, "services/topic.html", context)


def detail(request, slug):
    service = get_object_or_404(
        Service.objects.published().select_related("department", "form").prefetch_related("routes"), slug=slug
    )
    # Visitors who come from a topic keep it: the way back and the related services belong to their situation.
    topics = list(Topic.objects.filter(Q(services=service) | Q(groups__services=service)).distinct())
    topics.sort(key=lambda t: (t.slug != request.GET.get("thema"), t.position))
    came_from = topics[0] if topics else None
    group = next((g for g in published_groups(came_from) if service in g.shown), None) if came_from else None
    context = {
        "service": service,
        "topic": came_from,
        "group": group,
        "related": [s for s in group.shown if s != service][:5] if group else [],
    }
    return render(request, "services/detail.html", context)
