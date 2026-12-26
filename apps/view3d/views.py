import gzip

from django.conf import settings
from django.http import FileResponse, Http404, HttpResponse, HttpResponseNotModified
from django.shortcuts import render
from django.urls import reverse
from django.views.decorators.http import require_safe

from apps.core.models import SiteConfig
from apps.core.modules import module_required

from . import data
from .models import Description, Place

DIRECTIONS = {"sueden": "Süden", "osten": "Osten", "norden": "Norden", "westen": "Westen"}
SCRIPT_BYTES = 145_000  # the viewer itself, compressed
TYPES = {"webp": "image/webp", "bin": "application/octet-stream", "json": "application/json"}
FOR_GOOD = "public, max-age=31536000, immutable"


@require_safe
@module_required("view3d")
def page(request):
    site = SiteConfig.load()
    manifest = data.current(site.bfs_number)
    if not manifest:
        return render(request, "view3d/page.html")
    base = reverse("view3d_file", args=[manifest["bfs"], manifest["version"], "x"])[:-1]
    start = manifest.get("start", {}).get("azimuth", 0)
    stills = [{**s, "title": DIRECTIONS[s["direction"]]} for s in manifest["stills"]]
    default = min(stills, key=lambda s: abs((s["azimuth"] - start + 180) % 360 - 180))
    maps = manifest["maps"]
    places = [p.as_dict() for p in Place.objects.all()] or manifest["places"]
    text = Description.objects.first()
    context = {
        "data": manifest,
        "base": base,
        "label": example_label(site, manifest),
        "stills": stills,
        "still": next((s for s in stills if s["direction"] == request.GET.get("blick")), default),
        "maps": maps,
        "map": next((m for m in maps if str(m["year"]) == request.GET.get("jahr")), maps[0]),
        "places": places,
        "description": text.text if text else manifest["description"],
        "megabytes": (manifest["load"] + SCRIPT_BYTES) / 1e6,
        "viewer": {"base": base, "scene": manifest["scene"]["file"], "places": places, "start": start},
    }
    return render(request, "view3d/page.html", context)


def example_label(site, manifest):
    """For _example_place.html: the data may show another commune than the one of this website."""
    if manifest["bfs"] != site.bfs_number:
        return {"example_place": manifest["name"], "name": site.name}
    return {"example_place": site.example_place, "name": site.name}


@require_safe
@module_required("view3d")
def file(request, number, version, name):
    """Names contain a checksum, so browsers may keep the files for good."""
    folder = settings.VIEW3D_ROOT / number / version
    manifest = data.read(folder / "manifest.json")
    files = manifest["files"] if manifest else {}
    packed = f"{name}.gz" in files
    if not packed and name not in files:
        raise Http404
    headers = {"Cache-Control": FOR_GOOD, "ETag": f'"{name}"'}
    if packed:
        headers["Vary"] = "Accept-Encoding"
    if request.headers.get("If-None-Match") == headers["ETag"]:
        return HttpResponseNotModified(headers=headers)
    kind = TYPES.get(name.rpartition(".")[2], "application/octet-stream")
    if not packed:
        return FileResponse((folder / name).open("rb"), content_type=kind, headers=headers)
    path = folder / f"{name}.gz"
    if "gzip" in request.headers.get("Accept-Encoding", ""):
        return FileResponse(path.open("rb"), content_type=kind, headers={**headers, "Content-Encoding": "gzip"})
    return HttpResponse(gzip.decompress(path.read_bytes()), content_type=kind, headers=headers)
