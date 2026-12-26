"""Hazard maps of the cantons from geodienste.ch, loaded once a night for the whole commune.

Three answers are kept apart: there is a hazard, it was assessed without finding one, it was not (fully) assessed.
Anything unclear, missing or failed ends up as "not assessed" or "unknown", never as "none".
"""

import json
import time
from datetime import datetime

from django.db import transaction
from django.utils import timezone

from . import client
from .geometry import bbox, contains, covered, edges, inside, intersects, polygons
from .models import Address, HazardArea

SERVICE = "/db/gefahrenkarten_v1_3_0/deu"
EPSG = "urn:ogc:def:crs:EPSG::2056"
# The service allows ten requests a minute.
PAUSE = 7
MARGIN = 100
SURVEY = "erhebungsgebiet_gefahrenkartierung"
# The misspelt names are the real ones.
PROCESSES = {
    "water": {
        "layer": "gefahrengebiet_wasser",
        "name": "Hochwasser",
        "about": "Überschwemmung, Schlamm und Geröll aus Bächen, abgetragene Ufer",
        "parts": {
            "erhebungsstand_ueberschwemmung": "Überschwemmung",
            "erhebungsstand_uebermurung": "Übermurung (Schlamm und Geröll)",
            "erhebungsstand_ufererosion": "Ufererosion",
        },
    },
    "slide": {
        "layer": "gefahrengebiet_ruschtung",
        "name": "Rutschung",
        "about": "Hänge, die langsam oder plötzlich abrutschen",
        "parts": {
            "erhebungsstand_permanente_rutschung": "Dauernde Rutschung",
            "erhebungsstand_spontane_rutschung": "Plötzliche Rutschung",
            "erhebungsstand_hangmure": "Hangmure (rutschender Schlamm)",
        },
    },
    "rock": {
        "layer": "gefahrengebiet_sturz",
        "name": "Steinschlag und Sturz",
        "about": "Steine, Blöcke, Fels oder Eis",
        "parts": {
            "erhebungsstand_stein_blockschlag": "Stein- und Blockschlag",
            "erhebunsgstand_fels_bergsturz": "Fels- und Bergsturz",
            "erhebungsstand_eisschlag": "Eisschlag",
        },
    },
    "avalanche": {
        "layer": "gefahrengebiet_lawine",
        "name": "Lawine",
        "about": "Fliessender, stäubender oder gleitender Schnee",
        "parts": {
            "erhebungsstand_fliesslawine": "Fliesslawine",
            "erhebungsstand_staublawine": "Staublawine",
            "erhebungsstand_schneegleiten": "Schneegleiten",
        },
    },
}
# From worst to least. An area with "nicht_gefaehrdet" is no hazard, but alone it proves nothing either.
LEVELS = {
    "erheblich": "erhebliche Gefährdung",
    "mittel": "mittlere Gefährdung",
    "gering": "geringe Gefährdung",
    "restgefaehrdung": "Restgefährdung (sehr selten, aber möglich)",
}
SAFE = "nicht_gefaehrdet"
COMPLETE = "beurteilt_UND_vollstaendig"
OPEN = {
    "beurteilt_UND_nicht_vollstaendig": "nicht vollständig beurteilt",
    "beurteilt_UND_in_Abklaerung": "in Abklärung",
    "beurteilt": "beurteilt, aber ohne Angabe, ob vollständig",
    "nicht_beurteilt": "nicht beurteilt",
    "Beurteilung_nicht_noetig": "nicht beurteilt, laut Kanton nicht nötig",
}


def read_layer(body):
    """GeoJSON features. Refuses an answer that was cut short."""
    try:
        data = json.loads(body)
        features = data["features"]
        if data["type"] != "FeatureCollection" or data.get("numberMatched", len(features)) != len(features):
            raise client.SourceError("Die Gefahrenkarte kam unvollständig an.")
        return [(f["properties"], polygons(f["geometry"])) for f in features]
    except (ValueError, KeyError, TypeError) as error:
        raise client.SourceError("Die Gefahrenkarte ist unlesbar.") from error


def _areas(kind, features):
    for properties, shapes in features:
        for shape in shapes:
            west, south, east, north = bbox([shape])
            yield HazardArea(
                kind=kind,
                level=str(properties.get("gefahrenstufe") or "")[:40] if kind != "survey" else "",
                survey={k: str(v)[:60] for k, v in properties.items() if k.startswith("erheb")}
                if kind == "survey"
                else {},
                polygon=shape,
                west=west,
                south=south,
                east=east,
                north=north,
            )


@transaction.atomic
def store(layers):
    """layers: kind to features, all of them or none."""
    HazardArea.objects.all().delete()
    for kind, features in layers.items():
        HazardArea.objects.bulk_create(_areas(kind, features), batch_size=200)


def _download(kind, layer, box):
    west, south, east, north = box
    params = {
        "SERVICE": "WFS",
        "VERSION": "2.0.0",
        "REQUEST": "GetFeature",
        "TYPENAMES": f"ms:{layer}",
        "SRSNAME": EPSG,
        "OUTPUTFORMAT": "application/json; subtype=geojson",
        "BBOX": f"{west - MARGIN:.0f},{south - MARGIN:.0f},{east + MARGIN:.0f},{north + MARGIN:.0f},{EPSG}",
    }
    return read_layer(client.fetch(client.HAZARDS, SERVICE, params, timeout=90, limit=80_000_000).body)


def _published(state, canton):
    """Date of the canton's data. Not every canton gives it away."""
    params = {"base_topics": "gefahrenkarten", "cantons": canton, "language": "de"}
    try:
        services = json.loads(client.fetch(client.CATALOGUE, "/info/services.json", params).body)["services"]
        entry = next(s for s in services if s["canton"] == canton)
        updated = datetime.fromisoformat(entry["updated_at"]).date()
    except (ValueError, KeyError, TypeError, StopIteration) as error:
        raise client.SourceError("Für diesen Kanton gibt es auf geodienste.ch keine Gefahrenkarten.") from error
    if entry.get("publication_data") != "Frei erhältlich":
        raise client.SourceError("Der Kanton gibt die Gefahrenkarten auf geodienste.ch nicht frei heraus.")
    return updated


def update(state, canton):
    """Keeps the last good data when anything goes wrong."""
    state.hazards_checked_at = timezone.now()
    try:
        if not state.bbox:
            raise client.SourceError("Die Ausdehnung der Gemeinde ist noch nicht bekannt.")
        day = _published(state, canton)
        if day == state.hazards_date and HazardArea.objects.exists():
            state.hazards_error = ""
            state.save()
            return
        layers = {}
        for kind, layer in [("survey", SURVEY), *((k, p["layer"]) for k, p in PROCESSES.items())]:
            time.sleep(PAUSE)
            layers[kind] = _download(kind, layer, state.bbox)
        before, after = HazardArea.objects.count(), sum(len(shapes) for f in layers.values() for _, shapes in f)
        if not after:
            raise client.SourceError("Die Gefahrenkarte kam leer an.")
        if after < before / 2:
            raise client.SourceError("Die neue Gefahrenkarte ist viel kleiner als die alte. Die alte bleibt.")
    except client.SourceError as error:
        state.hazards_error = str(error)[:300]
        state.save()
        return
    with transaction.atomic():
        store(layers)
        state.hazards_date, state.hazards_error = day, ""
        state.save()


def _touching(kind, box):
    return HazardArea.objects.filter(
        kind=kind, west__lte=box[2], east__gte=box[0], south__lte=box[3], north__gte=box[1]
    )


def _level_name(level):
    return LEVELS.get(level.lower(), "Gefährdung ohne Angabe der Stufe")


def _rank(level):
    return list(LEVELS).index(level.lower()) if level.lower() in LEVELS else 0


def check(state, egrid, outline):
    """{"known", "present", "clear", "open"} for one parcel.

    Without an outline only the places of its buildings are known. They can show a hazard, never the absence of one.
    """
    result = {"known": False, "present": [], "clear": [], "open": [], "whole": bool(outline)}
    if not HazardArea.objects.exists():
        return result
    shapes = [[[tuple(p) for p in ring] for ring in polygon] for polygon in outline]
    points = list(Address.objects.filter(egrid=egrid).values_list("east", "north"))
    box = bbox(shapes) or bbox([[points]])
    if not box:
        return result
    result["known"] = True
    # Beyond the loaded extent nothing is known.
    west, south, east, north = state.bbox or box
    within = inside((west - MARGIN, south - MARGIN, east + MARGIN, north + MARGIN), box)

    unknown = {}
    surveys = [s for s in _touching("survey", box) if any(intersects(p, s.polygon) for p in shapes)]
    for kind, process in PROCESSES.items():
        levels = set()
        for area in _touching(kind, box):
            if area.level == SAFE or area.level in levels:
                continue
            if any(intersects(p, area.polygon) for p in shapes) or (
                not shapes and any(contains(edges(area.polygon), x, y) for x, y in points)
            ):
                levels.add(area.level)
        if levels:
            worst = sorted(levels, key=_rank)
            result["present"].append(
                {
                    "kind": kind,
                    "name": process["name"],
                    "about": process["about"],
                    "levels": list(dict.fromkeys(_level_name(level) for level in worst)),
                }
            )
        for column, part in process["parts"].items():
            stand = {s.survey.get(column, "") for s in surveys}
            complete = [s.polygon for s in surveys if s.survey.get(column) == COMPLETE]
            if stand == {COMPLETE} and within and shapes and all(covered(p, complete) for p in shapes):
                # The areas name the process, not the part. So next to a hazard no part is called free of it.
                if not levels:
                    result["clear"].append(part)
            else:
                reasons = [OPEN.get(s, "ohne Angabe") for s in sorted(stand - {COMPLETE})]
                fallback = "nicht für das ganze Grundstück beurteilt" if stand else "ohne Angabe"
                if not shapes:
                    reasons = ["Grenze des Grundstücks unbekannt"]
                unknown.setdefault(", ".join(dict.fromkeys(reasons)) or fallback, []).append(part)
    result["open"] = [{"reason": reason, "names": names} for reason, names in unknown.items()]
    return result
