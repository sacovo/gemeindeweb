from django.http import Http404
from django.shortcuts import get_object_or_404, render
from django.utils import timezone

from apps.core.ics import calendar_response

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
            "running": [n.agenda_row for n in notices.filter(deadline__gte=today).order_by("deadline")],
            "other": notices.exclude(deadline__gte=today),
            "kinds": Notice.Kind.choices,
            "kind": kind,
        },
    )


def detail(request, pk):
    return render(request, "notices/detail.html", {"notice": get_object_or_404(Notice.objects.public(), pk=pk)})


def calendar(request, pk):
    """The deadline as an all-day entry. Names of applicants stay out of it."""
    notice = get_object_or_404(Notice.objects.public(), pk=pk)
    if not notice.deadline:
        raise Http404
    event = {
        "uid": f"notice-{notice.pk}",
        "title": f"{notice.deadline_label.removesuffix(' bis')}: {notice.title}",
        "start": notice.deadline,
        "description": request.build_absolute_uri(notice.get_absolute_url()),
    }
    return calendar_response(notice.title, [event], "frist.ics", request.get_host().split(":")[0])
