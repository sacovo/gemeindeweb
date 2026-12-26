from itertools import groupby

from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, render

from .models import Service, Topic

FOLD = str.maketrans("ÄÖÜ", "AOU")


def index(request):
    services = Service.objects.published()
    online = request.GET.get("online") == "1"
    if online:
        services = services.filter(action__in=["portal", "external", "form"])
    ordered = sorted(services, key=lambda s: s.title.upper().translate(FOLD))
    groups = [
        (letter, list(items)) for letter, items in groupby(ordered, key=lambda s: s.title[0].upper().translate(FOLD))
    ]
    topics = Topic.objects.annotate(count=Count("services", filter=Q(services__is_published=True)))
    return render(
        request, "services/index.html", {"groups": groups, "total": len(ordered), "topics": topics, "online": online}
    )


def topic(request, slug):
    obj = get_object_or_404(Topic, slug=slug)
    return render(request, "services/topic.html", {"topic": obj, "services": obj.services.published()})


def detail(request, slug):
    service = get_object_or_404(Service.objects.published().select_related("department"), slug=slug)
    related = Service.objects.published().filter(topics__in=service.topics.all()).exclude(pk=service.pk).distinct()[:4]
    return render(request, "services/detail.html", {"service": service, "related": related})
