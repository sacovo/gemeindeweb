"""Loads the invented parcels of the demo from files in the same formats as the real sources.

Afterwards GeoState.is_invented blocks every request to canton and federation, whatever the settings say.
"""

from datetime import date
from html import escape

from . import hazards, oereb
from .models import Address, GeoState, MapSheet, ParcelExtract
from .parcels import MAP_SIZE, map_box
from .register import forget, to_address

COLUMNS = (
    "EGID",
    "EDID",
    "STRNAME",
    "DEINR",
    "DPLZ4",
    "DPLZNAME",
    "DKODE",
    "DKODN",
    "DKODE",
    "DKODN",
    "EGRID",
    "LPARZ",
)


def load_parcels(source):
    """Real communes have no such file, they load real data with geo_update."""
    data, folder = source.read("geo", {}), source.folder / "geo"
    if not data:
        return
    forget(GeoState.load())
    day = date.fromisoformat(data["date"])
    state = GeoState(
        is_invented=True,
        canton=data["canton"],
        bbox=data["bbox"],
        service_url=data["service"],
        viewer_url=data["viewer"],
        office_name=data["office"],
        register_date=day,
        hazards_date=day,
    )
    load_maps(state, source.read("maps", {}), folder)
    addresses = [to_address([row[c] for c in COLUMNS], anywhere=True) for row in data["addresses"]]
    Address.objects.bulk_create(addresses)
    layers = {"survey": hazards.SURVEY, **{k: p["layer"] for k, p in hazards.PROCESSES.items()}}
    hazards.store({k: hazards.read_layer((folder / f"{name}.geojson").read_bytes()) for k, name in layers.items()})
    egrids = {a.parcel: a.egrid for a in addresses}
    for number, outline in data["outlines"].items():
        file = folder / f"auszug-{number}.xml"
        # One parcel has no extract, to show what the page then says.
        if file.exists():
            box = map_box([outline])
            ParcelExtract.objects.create(
                egrid=egrids[number],
                data=oereb.parse(file.read_bytes(), egrids[number]),
                outline=[outline],
                map_box=box,
                map_image=plan(box, data, addresses).encode(),
                map_type="image/svg+xml",
            )
    state.save()


def load_maps(state, data, folder):
    """Real maps of the example commune, saved with snapshot_maps, because the demo never asks outside."""
    if not data:
        return
    state.map_box, state.map_shift = data["box"], data["shift"]
    for sheet in data["sheets"]:
        west, south, east, north = sheet["box"]
        MapSheet.objects.create(
            level=sheet["level"],
            west=west,
            south=south,
            east=east,
            north=north,
            image=(folder / sheet["file"]).read_bytes(),
        )


def plan(box, data, addresses):
    """An invented plan in the style of the official survey."""
    west, _, east, north = box
    scale = MAP_SIZE[0] / (east - west)

    def place(x, y):
        return f"{(x - west) * scale:.1f} {(north - y) * scale:.1f}"

    def shapes(rings, attributes):
        return [f'<path d="M{"L".join(place(*p) for p in ring)}Z" {attributes}/>' for ring in rings]

    def text(x, y, words, size=14):
        left, top = place(x, y).split()
        return f'<text x="{left}" y="{top}" font-family="sans-serif" font-size="{size}">{escape(words)}</text>'

    houses = [
        [(a.east - 6, a.north - 5), (a.east + 6, a.north - 5), (a.east + 6, a.north + 5), (a.east - 6, a.north + 5)]
        for a in addresses
    ]
    rings = data["outlines"]
    parts = [
        *shapes(data["plan"]["streets"], 'fill="#dcdcdc"'),
        *shapes(data["plan"]["water"], 'fill="#9cc3f0"'),
        *shapes([r[0] for r in rings.values()], 'fill="none" stroke="#000" stroke-width="2"'),
        *shapes(houses, 'fill="#ffc8c8" stroke="#000"'),
        *(text(r[0][0][0] + 2, r[0][2][1] - 6, number) for number, r in rings.items()),
        *(text(*name) for name in data["plan"]["names"]),
    ]
    width, height = MAP_SIZE
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" width="{width}" height="{height}">'
        f'<rect width="100%" height="100%" fill="#fff"/>{"".join(parts)}</svg>'
    )
