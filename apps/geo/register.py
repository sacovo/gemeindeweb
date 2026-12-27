"""Nightly import of the federal register of buildings and dwellings (GWR), one small file per commune."""

import contextlib
import io
import json
import re
import sqlite3
import tempfile
import zipfile
import zlib
from datetime import date
from pathlib import Path

from django.db import transaction
from django.utils import timezone

from . import client
from .geometry import bbox, polygons
from .models import Address, GeoState, HazardArea, MapSheet, ParcelExtract
from .oereb import safe_url
from .search import normalise, normalise_number, normalise_parcel

EGRID = re.compile(r"CH\d{12}")
# Planned, approved, under construction, existing. Not: abandoned, demolished, never built.
STATUS = "1001, 1002, 1003, 1004"
ZIP_LIMIT = 100_000_000
FILE_LIMIT = 400_000_000
KEEP_SHARE = 0.9
QUERY = f"""
SELECT e.EGID, e.EDID, e.STRNAME, e.DEINR, e.DPLZ4, e.DPLZNAME, e.DKODE, e.DKODN,
       b.GKODE, b.GKODN, b.EGRID, b.LPARZ, b.GEXPDAT
FROM entrance e JOIN building b ON b.EGID = e.EGID
WHERE b.GGDENR = ? AND b.GSTAT IN ({STATUS})
ORDER BY e.EGID, e.EDID, e.STRSP
"""  # noqa: S608


def in_switzerland(east, north):
    return 2_480_000 < east < 2_840_000 and 1_070_000 < north < 1_300_000


def to_address(row, anywhere=False):
    """Returns None for rows that lead nowhere: neither a street nor a parcel, or no place on the map."""
    egid, entrance, street, number, postcode, place, east, north, b_east, b_north, egrid, parcel = row[:12]
    east, north = east or b_east, north or b_north
    street, number, parcel = (str(v or "").strip() for v in (street, number, parcel))
    egrid = egrid if EGRID.fullmatch(str(egrid or "")) else ""
    if not east or not north or not (street or egrid) or not (anywhere or in_switzerland(east, north)):
        return None
    return Address(
        egid=egid,
        entrance=entrance,
        street=street[:120],
        number=number[:20],
        postcode=str(postcode or "")[:4],
        place=str(place or "").strip()[:80],
        east=east,
        north=north,
        egrid=egrid,
        parcel=parcel[:20],
        street_search=normalise(street)[:160],
        number_search=normalise_number(number)[:20],
        parcel_search=normalise_parcel(parcel)[:20],
    )


def read(archive, bfs):
    """(addresses, date of the file). Opens the file read-only and takes only the columns we need."""
    try:
        with zipfile.ZipFile(io.BytesIO(archive)) as box, tempfile.TemporaryDirectory() as folder:
            entry = box.getinfo("data.sqlite")
            if entry.file_size > FILE_LIMIT:
                raise client.SourceError("Die Adressdatei ist zu gross.")
            path = Path(folder) / "data.sqlite"
            with box.open(entry) as source, path.open("wb") as target:
                size = 0
                while chunk := source.read(1 << 20):
                    size += len(chunk)
                    if size > FILE_LIMIT:
                        raise client.SourceError("Die Adressdatei ist zu gross.")
                    target.write(chunk)
            with contextlib.closing(sqlite3.connect(f"file:{path}?mode=ro", uri=True)) as db:
                db.execute("PRAGMA trusted_schema = OFF")
                rows = db.execute(QUERY, [bfs]).fetchall()
    except (zipfile.BadZipFile, KeyError, zlib.error, EOFError, sqlite3.Error, RuntimeError) as error:
        raise client.SourceError("Die Adressdatei ist unlesbar.") from error
    found, day = {}, None
    for row in rows:
        # Places with two languages list an entrance twice.
        address = to_address(row) if row[:2] not in found else None
        if address:
            found[row[:2]] = address
            day = max(filter(None, [day, str(row[12] or "")]), default=None)
    try:
        day = date.fromisoformat(day) if day else None
    except ValueError:
        day = None
    return list(found.values()), day


def forget(state):
    """Everything belongs to one commune. Used when the BFS number changes and when real data replaces a demo."""
    for model in (Address, HazardArea, ParcelExtract, MapSheet):
        model.objects.all().delete()
    keep = state.service_override if not state.is_invented else ""
    GeoState.objects.all().delete()
    return GeoState(service_override=keep)


@transaction.atomic
def replace(state, addresses, day):
    Address.objects.all().delete()
    Address.objects.bulk_create(addresses, batch_size=1000)
    state.register_date = day
    state.register_error = ""
    state.save()


def update(state, bfs):
    """Keeps yesterday's addresses unless the new ones are complete."""
    state.register_checked_at = timezone.now()
    etag = state.register_etag if Address.objects.exists() else ""
    try:
        answer = client.fetch(client.REGISTER, f"/{int(bfs)}.zip", timeout=120, limit=ZIP_LIMIT, etag=etag)
        if answer.status == 304:
            state.register_error = ""
            state.save()
            return
        addresses, day = read(answer.body, bfs)
        before = Address.objects.count()
        if not addresses:
            raise client.SourceError("Die Adressdatei enthält keine Adressen dieser Gemeinde.")
        if len(addresses) < before * KEEP_SHARE:
            raise client.SourceError(
                f"Die neue Datei hat nur {len(addresses)} statt {before} Adressen. Die bisherigen bleiben."
            )
    except client.SourceError as error:
        state.register_error = str(error)[:300]
        state.save()
        return
    state.register_etag = answer.headers.get("etag", "")[:200]
    replace(state, addresses, day)


def update_place(state, bfs):
    """The extent of the commune and the address of the cantonal service, both from the federation."""
    layer = "/rest/services/api/MapServer/ch.swisstopo.swissboundaries3d-gemeinde-flaeche.fill"
    try:
        answer = client.fetch(
            client.FEDERAL,
            f"{layer}/{int(bfs)}",
            {"returnGeometry": "true", "geometryFormat": "geojson", "sr": 2056},
            timeout=30,
            limit=20_000_000,
        )
        commune = json.loads(answer.body)["feature"]
        state.bbox = bbox(polygons(commune["geometry"]))
        state.canton = str((commune.get("properties") or commune.get("attributes"))["kanton"])[:2]
        point = Address.objects.exclude(egrid="").order_by("egid").first()
        if point:
            state = _read_service(state, point)
        state.service_error = ""
    except client.SourceError as error:
        state.service_error = str(error)[:300]
    except (ValueError, KeyError, TypeError):
        state.service_error = "Der Bund hat eine unerwartete Antwort geschickt."
    state.save()


def _read_service(state, point):
    e, n = point.east, point.north
    params = {
        "geometry": f"{e},{n}",
        "geometryType": "esriGeometryPoint",
        "sr": 2056,
        "lang": "de",
        "returnGeometry": "false",
        "imageDisplay": "500,500,96",
        "mapExtent": f"{e - 100},{n - 100},{e + 100},{n + 100}",
        "tolerance": 0,
        "layers": "all:ch.swisstopo-vd.stand-oerebkataster",
    }
    answer = client.fetch(client.FEDERAL, "/rest/services/all/MapServer/identify", params)
    results = json.loads(answer.body)["results"]
    if not results:
        raise client.SourceError("Der Bund kennt für diese Gemeinde keinen Dienst.")
    values = results[0]["attributes"]
    url = str(values.get("oereb_webservice") or "").rstrip("/")
    client.check_address(url)
    if "?" in url:
        raise client.SourceError("Die Adresse des Dienstes ist ungültig.")
    state.service_url = url[:300]
    state.viewer_url = safe_url(values.get("url_oereb"))
    state.office_name = str(values.get("firmenname") or "")[:200]
    state.office_phone = str(values.get("telefon") or "")[:40]
    return state
