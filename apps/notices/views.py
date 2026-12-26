from django.shortcuts import get_object_or_404, render
from django.utils import timezone

from .models import Notice


def index(request):
    kind = request.GET.get("art", "")
    notices = Notice.objects.public()
    if kind in Notice.Kind.values:
        notices = notices.filter(kind=kind)
    today = timezone.localdate()
    return render(
        request,
        "notices/index.html",
        {
            "running": notices.filter(deadline__gte=today).order_by("deadline"),
            "other": notices.exclude(deadline__gte=today),
            "kinds": Notice.Kind.choices,
            "kind": kind,
        },
    )


def detail(request, pk):
    return render(request, "notices/detail.html", {"notice": get_object_or_404(Notice.objects.public(), pk=pk)})
