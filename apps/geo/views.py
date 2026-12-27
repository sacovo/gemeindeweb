from datetime import date
from functools import wraps

from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.debug import sensitive_post_parameters, sensitive_variables
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from apps.core.models import SiteConfig
from apps.core.modules import module_required
from apps.forms.spam import limited

from . import hazards, maps, oereb, parcels, tokens
from .models import Address, GeoState
from .search import search

# Parcels per visitor and hour that are not in our cache yet, so that nobody uses us to query the canton.
LOOKUPS = 30
# Every pause while typing counts as a search.
SEARCHES = 1200
# Map images per visitor and hour that we would have to ask swisstopo for.
MAPS = 200


def private(view):
    """What somebody looks up concerns nobody else: not for search engines, not for shared caches."""

    @wraps(view)
    def wrapper(request, *args, **kwargs):
        response = view(request, *args, **kwargs)
        response["X-Robots-Tag"] = "noindex, nofollow, noarchive"
        response["Referrer-Policy"] = "same-origin"
        return response

    return never_cache(wrapper)


def with_links(rows):
    return [{**r, "token": tokens.make(r["egrid"]) if r["egrid"] else ""} for r in rows]


# Typed text comes by POST, so it is in no address and no access log. Nothing is changed, so no CSRF cookie is needed.
@module_required("parcel")
@csrf_exempt
@sensitive_post_parameters("q")
@sensitive_variables("query", "found", "rows")
@private
@require_http_methods(["GET", "HEAD", "POST"])
def search_page(request):
    query = request.POST.get("q", "").strip()[:100]
    live = bool(request.htmx) and request.method == "POST"
    state, site = GeoState.load(), SiteConfig.load()
    ready = state.belongs_to(site) and Address.objects.exists()
    slow_down = request.method == "POST" and limited(request, "geo-search", SEARCHES)
    found = search(query, limit=8 if live else 60) if ready and len(query) >= 2 and not slow_down else None
    rows = with_links(found["rows"]) if found else []
    if live:
        return render(request, "geo/_suggestions.html", {"found": found, "rows": rows})
    if found and len(rows) == 1 and rows[0]["token"] and not found["missing"]:
        return redirect("parcel_detail", token=rows[0]["token"])
    context = {
        "geo": state,
        "ready": ready,
        "query": query,
        "asked": request.method == "POST",
        "slow_down": slow_down,
        "found": found,
        "rows": rows,
    }
    return render(request, "geo/index.html", context)


@csrf_exempt
@sensitive_post_parameters("q")
@sensitive_variables("query", "found")
@private
@require_POST
def suggestions(request):
    """Addresses for the fields of other forms, see static/js/addresses.js."""
    if not maps.is_used():
        raise Http404
    query, state = request.POST.get("q", "").strip()[:100], GeoState.load()
    found = {"rows": [], "missing": ""}
    if len(query) >= 2 and state.belongs_to(SiteConfig.load()) and not limited(request, "geo-search", SEARCHES):
        found = search(query, limit=8)
    rows = [
        {"value": r["address"].line, "note": r["note"], "parcel": r["address"].parcel}
        for r in found["rows"]
        if r.get("address") and r["address"].street
    ]
    return JsonResponse({"rows": rows, "missing": found["missing"] if rows else ""})


def expired(request):
    return render(request, "geo/expired.html", status=410)


def read_token(token):
    """Only parcels of this commune, also if the data was exchanged since."""
    egrid = tokens.read(token)
    known = egrid and GeoState.load().belongs_to(SiteConfig.load()) and Address.objects.filter(egrid=egrid).exists()
    return egrid if known else None


def may_look_up(request, egrid):
    """Counts only what we do not have yet."""
    return parcels.cached(egrid) is not None or not limited(request, "geo-lookup", LOOKUPS)


@module_required("parcel")
@private
@require_GET
@sensitive_variables("egrid", "addresses", "row", "context")
def detail(request, token):
    from apps.precheck.dossier import is_offered

    egrid = read_token(token)
    if not egrid:
        return expired(request)
    row, problem = parcels.load(egrid, may_look_up(request, egrid))
    state = GeoState.load()
    addresses = list(Address.objects.filter(egrid=egrid).order_by("street_search", "egid", "entrance"))
    lines = list(dict.fromkeys(a.line for a in addresses if a.line))
    context = {
        "geo": state,
        "token": token,
        "problem": problem,
        "number": addresses[0].parcel,
        "place": f"{addresses[0].postcode} {addresses[0].place}".strip(),
        "lines": lines[:3],
        "more_lines": len(lines) - 3,
        "pdf_url": state.pdf_url(egrid),
        "hazards": hazards.check(state, egrid, row.outline if row else []),
        "row": row,
        "precheck": is_offered(),
    }
    if row:
        sections = oereb.sections(row.data)
        context |= {
            "data": row.data,
            "created": date.fromisoformat(row.data["created"]) if row.data["created"] else None,
            "path": parcels.path(row),
            "map_size": parcels.MAP_SIZE,
            "sections": [
                s
                for s in sections.values()
                if s["key"] not in ("hazard", "other") or (s["key"] == "other" and (s["entries"] or s["no_data"]))
            ],
            "hazard_section": sections["hazard"],
            "laws": oereb.laws(row.data),
        }
    return render(request, "geo/detail.html", context)


@module_required("parcel")
@private
@require_GET
def map_image(request, token):
    egrid = read_token(token)
    row = parcels.cached(egrid) if egrid else None
    image = parcels.map_image(row) if row else None
    if not image:
        raise Http404
    return HttpResponse(image[0], content_type=image[1])


@require_GET
def map_view(request, level, column, row):
    """One image of the grid in maps.py. It says nothing about the person or what they are looking for."""
    area = maps.Area.load()
    view = area.view(level, column, row) if area else None
    if view is None:
        raise Http404
    image = maps.stored(view)
    if image is None and not limited(request, "map", MAPS):
        image = maps.fetch(view)
    if image is None:
        return HttpResponse("Diese Karte ist im Moment nicht da.", status=503, content_type="text/plain; charset=utf-8")
    response = HttpResponse(image, content_type="image/webp")
    response["Cache-Control"] = "public, max-age=86400"
    return response
