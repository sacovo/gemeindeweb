from django.shortcuts import render

from apps.services.models import Service, Topic

from .engine import search


def results(request):
    query = request.GET.get("q", "").strip()[:100]
    live = request.htmx and request.htmx.target == "suchvorschlaege"
    found = search(query, limit=6 if live else 30) if len(query) >= 2 else []
    context = {"query": query, "results": found}
    if live:
        return render(request, "search/_suggestions.html", context)
    if not found:
        context["top_services"] = Service.objects.top()[:8]
        context["topics"] = Topic.objects.in_use()
    return render(request, "search/index.html", context)
