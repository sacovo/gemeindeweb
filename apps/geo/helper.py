"""Suggestions for clerks who write a building notice. Fills nothing by itself and saves nothing."""

from django.contrib import admin
from django.core.exceptions import PermissionDenied
from django.http import Http404
from django.shortcuts import render
from django.urls import path
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_POST
from unfold.widgets import UnfoldAdminTextInputWidget

from apps.accounts.decorators import staff_verified_required
from apps.core.models import SiteConfig
from apps.core.modules import is_enabled

from . import hazards, oereb, parcels
from .models import Address, GeoState
from .search import search


class LocationWidget(UnfoldAdminTextInputWidget):
    """The normal text field with a small search below it. Without JavaScript only the field is there."""

    template_name = "admin/geo/location.html"

    class Media:
        js = ["js/geo-admin.js"]
        css = {"all": ["css/geo-admin.css"]}


def add_to(form):
    """Called by the notice admin. A published notice shows its location as text, so nothing is added there."""
    field = form.base_fields.get("location")
    if field and is_enabled("parcel") and GeoState.load().belongs_to(SiteConfig.load()):
        attrs = {k: v for k, v in field.widget.attrs.items() if k != "class"}
        field.widget = LocationWidget(attrs)
    return form


def _allowed(request):
    if not (request.user.has_perm("notices.change_notice") or request.user.has_perm("notices.add_notice")):
        raise PermissionDenied
    if not is_enabled("parcel") or not GeoState.load().belongs_to(SiteConfig.load()):
        raise Http404


@staff_verified_required
@require_POST
@never_cache
@sensitive_post_parameters("q", "address")
def suggest(request):
    """Three steps, so that the local part is there at once: addresses, then the parcel, then what the canton says."""
    _allowed(request)
    if "address" not in request.POST:
        query = request.POST.get("q", "").strip()
        return render(request, "admin/geo/addresses.html", {"found": search(query, limit=8), "query": query})
    try:
        address = Address.objects.get(pk=int(request.POST["address"]))
    except (ValueError, Address.DoesNotExist) as error:
        raise Http404 from error
    location = ", ".join(filter(None, [address.line, address.parcel and f"Parzelle {address.parcel}"]))
    context = {"address": address, "location": location[:200]}
    if request.POST.get("step") == "canton":
        return render(request, "admin/geo/canton.html", {**context, **_canton(address, location)})
    return render(request, "admin/geo/parcel.html", context)


def _canton(address, location):
    if not address.egrid:
        return {"problem": "Im Register fehlt das Grundstück zu dieser Adresse."}
    state = GeoState.load()
    row, problem = parcels.load(address.egrid)
    found = hazards.check(state, address.egrid, row.outline if row else [])
    result = {
        "problem": problem,
        "row": row,
        "hazards_known": found["known"],
        "checks": [{"name": f"Gefahrenkarte {h['name']}", "text": ", ".join(h["levels"])} for h in found["present"]],
        "unassessed": [name for h in found["open"] for name in h["names"]],
        "pdf_url": state.pdf_url(address.egrid),
    }
    if row:
        zones, sections = oereb.zones(row.data), oereb.sections(row.data)
        result["zones"] = zones
        if zones:
            result["location_with_zone"] = f"{location}, {', '.join(zones)}"[:200]
        result["checks"] += [
            {"name": e["text"], "text": sections[key]["title"]}
            for key in ("hazard", "contaminated", "heritage", "nature", "water", "lines")
            for e in sections[key]["entries"]
        ]
    return result


def urls():
    return [path("vorschlag/", admin.site.admin_view(suggest), name="geo_suggest")]
