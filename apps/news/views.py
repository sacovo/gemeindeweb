from django.core.paginator import Paginator
from django.shortcuts import get_object_or_404, render

from .models import Article, Event


def articles(request):
    page = Paginator(Article.objects.published(), 20).get_page(request.GET.get("seite"))
    return render(request, "news/articles.html", {"page": page})


def article(request, pk):
    return render(request, "news/article.html", {"article": get_object_or_404(Article.objects.published(), pk=pk)})


def events(request):
    page = Paginator(Event.objects.starting(), 25).get_page(request.GET.get("seite"))
    context = {"page": page, "rows": [e.agenda_row for e in page], "running": Event.objects.running()}
    return render(request, "news/events.html", context)


def event(request, pk):
    return render(request, "news/event.html", {"event": get_object_or_404(Event, pk=pk)})
