"""An alternative start page: a flight through the commune's own terrain, along its water, down to the village."""

from django.http import Http404
from django.shortcuts import render
from django.urls import reverse
from django.views.decorators.http import require_safe

from apps.core.models import SiteConfig
from apps.core.modules import is_enabled, module_required
from apps.core.views import agenda, next_collection
from apps.services.models import Service
from apps.votes.queries import latest_vote_day, proposals_for_day
from apps.waste.views import current_zone

from . import data
from .flights import flight
from .views import SCRIPT_BYTES, example_label


def terrain():
    """The data and the route through it, or None: then there is no such page."""
    manifest = data.current(SiteConfig.load().bfs_number) if is_enabled("view3d") else None
    way = flight(manifest["bfs"]) if manifest else None
    return (manifest, way) if way else None


@require_safe
@module_required("view3d")
def valley(request):
    site = SiteConfig.load()
    found = terrain()
    if not found:
        raise Http404
    manifest, way = found
    base = reverse("view3d_file", args=[manifest["bfs"], manifest["version"], "x"])[:-1]
    zone = current_zone(request)
    vote_day = latest_vote_day() if is_enabled("votes") else None
    # The collection has its own place in the village.
    dates = [row for row in agenda(zone, limit=6) if row["kind"] != "Entsorgung"][:3]
    context = {
        "data": manifest,
        "base": base,
        "label": example_label(site, manifest),
        "still": next((s for s in manifest["stills"] if s["direction"] == "osten"), manifest["stills"][0]),
        "megabytes": (manifest["load"] + SCRIPT_BYTES) / 1e6,
        "services": Service.objects.top()[:6],
        "vote_day": vote_day,
        "proposals": proposals_for_day(vote_day)[:3] if vote_day else [],
        "dates": dates,
        "collection": next_collection(zone),
        "viewer": {"base": base, "scene": manifest["scene"]["file"], "flight": way},
    }
    return render(request, "view3d/valley.html", context)
