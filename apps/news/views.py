from django.core.paginator import Paginator
from django.shortcuts import get_object_or_404, render

from apps.core.personal_data import keep_out_of_archives

from .models import Article, Event


def articles(request):
    page = Paginator(Article.objects.published(), 20).get_page(request.GET.get("seite"))
    return render(request, "news/articles.html", {"page": page})


def article(request, pk):
    obj = get_object_or_404(Article.objects.published(), pk=pk)
    return keep_out_of_archives(render(request, "news/article.html", {"article": obj}), obj.personal_data == "yes")


def events(request):
    page = Paginator(Event.objects.starting(), 25).get_page(request.GET.get("seite"))
    context = {"page": page, "rows": [e.agenda_row for e in page], "running": Event.objects.running()}
    return render(request, "news/events.html", context)


def event(request, pk):
    obj = get_object_or_404(Event.objects.not_expired(), pk=pk)
    return keep_out_of_archives(render(request, "news/event.html", {"event": obj}), obj.personal_data == "yes")
