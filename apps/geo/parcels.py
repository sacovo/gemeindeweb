"""One parcel: the official extract, its outline and its map, each asked for once and then kept for a day."""

import json
import logging
import time
from contextlib import contextmanager
from datetime import timedelta

from django.db import connection
from django.utils import timezone

from . import client, oereb
from .geometry import bbox, polygons
from .models import GeoState, ParcelExtract

logger = logging.getLogger(__name__)
FRESH = timedelta(hours=24)
KEEP = timedelta(days=7)
PAUSE = timedelta(minutes=1)
LONG_PAUSE = timedelta(minutes=15)
LOCK = 782_4082
WAIT = 2
MAP_SIZE = (640, 400)


class Busy(client.SourceError):
    pass


class NoExtract(client.SourceError):
    pass


@contextmanager
def one_at_a_time(lock=LOCK, wait=WAIT):
    """At most one request to the canton. Also keeps a slow canton from blocking the whole website.

    Another service takes a lock of its own.
    """
    until = time.monotonic() + wait
    with connection.cursor() as cursor:
        while True:
            cursor.execute("SELECT pg_try_advisory_lock(%s)", [lock])
            if cursor.fetchone()[0]:
                break
            if time.monotonic() > until:
                raise Busy("Gerade fragen viele Personen gleichzeitig.")
            time.sleep(0.2)
    try:
        yield
    finally:
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_unlock(%s)", [lock])


def _pause(state, error):
    """A service that is down or asks for less is left alone for a while."""
    pause = LONG_PAUSE if error.status in (403, 429, 503) else PAUSE
    GeoState.objects.filter(pk=1).update(paused_until=timezone.now() + pause, service_error=str(error)[:300])


def cached(egrid):
    row = ParcelExtract.objects.filter(egrid=egrid).first()
    if row and (GeoState.load().is_invented or row.fetched_at > timezone.now() - FRESH):
        return row
    return None


def load(egrid, allowed=True):
    """(extract or None, problem or None). An older copy comes together with the problem."""
    if row := cached(egrid):
        return row, None
    old = ParcelExtract.objects.filter(egrid=egrid, fetched_at__gt=timezone.now() - KEEP).first()
    state = GeoState.load()
    try:
        if state.is_invented:
            raise NoExtract("Für dieses erfundene Grundstück gibt es keinen Auszug.")
        if not allowed:
            raise Busy("Sie haben in kurzer Zeit viele Grundstücke angeschaut.")
        if state.paused_until and state.paused_until > timezone.now():
            raise client.SourceError("Der Dienst des Kantons antwortet im Moment nicht.")
        with one_at_a_time():
            # Somebody else may have asked for the same parcel in the meantime.
            return cached(egrid) or _fetch(state, egrid), None
    except client.Unreachable as error:
        _pause(state, error)
        return old, error
    except client.SourceError as error:
        return old, error


def _fetch(state, egrid):
    params = {"EGRID": egrid, "LANG": "de", "GEOMETRY": "false"}
    answer = client.fetch_service(state, "/extract/xml/", params, limit=oereb.LIMIT)
    if answer.status == 204 or not answer.body.strip():
        raise NoExtract("Der Kanton hat für dieses Grundstück keinen Auszug.")
    data = oereb.parse(answer.body, egrid)
    outline = _outline(egrid)
    values = {
        "data": data,
        "outline": outline,
        "map_box": map_box(outline),
        "fetched_at": timezone.now(),
        "map_image": None,
        "map_type": "",
    }
    row, _ = ParcelExtract.objects.update_or_create(egrid=egrid, defaults=values)
    if state.service_error:
        GeoState.objects.filter(pk=1).update(service_error="", paused_until=None)
    return row


def _outline(egrid):
    """From the official survey. The page also works without it."""
    params = {
        "layer": "ch.swisstopo-vd.amtliche-vermessung",
        "searchField": "egris_egrid",
        "searchText": egrid,
        "contains": "false",
        "returnGeometry": "true",
        "geometryFormat": "geojson",
        "sr": 2056,
    }
    try:
        answer = client.fetch(client.FEDERAL, "/rest/services/api/MapServer/find", params, timeout=6)
        found = []
        for result in json.loads(answer.body)["results"]:
            if (result.get("properties") or {}).get("egris_egrid", egrid) == egrid:
                found += polygons(result["geometry"])
        return found
    except (client.SourceError, ValueError, KeyError, TypeError, AttributeError) as error:
        logger.warning("No outline: %s", type(error).__name__)
        return []


def map_box(outline):
    """The parcel with some of its surroundings, in the shape of the image."""
    box = bbox(outline)
    if not box:
        return []
    ratio = MAP_SIZE[0] / MAP_SIZE[1]
    height = max((box[3] - box[1]) * 1.5, (box[2] - box[0]) * 1.5 / ratio, 90)
    east, north = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    return [
        round(v, 1)
        for v in (east - height * ratio / 2, north - height / 2, east + height * ratio / 2, north + height / 2)
    ]


def path(row):
    """The outline as an SVG path on the image."""
    if not row.map_box:
        return ""
    west, _, east, north = row.map_box
    scale = MAP_SIZE[0] / (east - west)
    return " ".join(
        "M" + "L".join(f"{(x - west) * scale:.1f} {(north - y) * scale:.1f}" for x, y in ring) + "Z"
        for polygon in row.outline
        for ring in polygon
    )


def map_image(row):
    """(image, type) or None. Fetched when a browser asks for it for the first time."""
    if row.map_image:
        return bytes(row.map_image), row.map_type
    if not row.map_box:
        return None
    # Parcel numbers and buildings are only readable from close by.
    wide = row.map_box[2] - row.map_box[0] > 1500
    params = {
        "SERVICE": "WMS",
        "VERSION": "1.3.0",
        "REQUEST": "GetMap",
        "LAYERS": "ch.swisstopo.pixelkarte-farbe" if wide else "ch.kantone.cadastralwebmap-farbe",
        "STYLES": "",
        "CRS": "EPSG:2056",
        "BBOX": ",".join(map(str, row.map_box)),
        "WIDTH": MAP_SIZE[0],
        "HEIGHT": MAP_SIZE[1],
        "FORMAT": "image/jpeg",
    }
    try:
        answer = client.fetch(client.MAPS, "/", params, timeout=6, limit=1_000_000)
    except client.SourceError:
        return None
    # Errors come as text with status 200.
    if not answer.body.startswith(b"\xff\xd8\xff"):
        return None
    row.map_image, row.map_type = answer.body, "image/jpeg"
    row.save(update_fields=["map_image", "map_type"])
    return answer.body, "image/jpeg"
