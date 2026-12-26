from django.shortcuts import render

from .engine import search


def results(request):
    query = request.GET.get("q", "").strip()[:100]
    live = request.htmx and request.htmx.target == "suchvorschlaege"
    found = search(query, limit=6 if live else 30) if len(query) >= 2 else []
    return render(
        request, "search/_suggestions.html" if live else "search/index.html", {"query": query, "results": found}
    )
