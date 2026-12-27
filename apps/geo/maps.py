"""Maps of the commune for other pages: a fixed grid of images, fetched once and then served by us.

The browser never talks to swisstopo. Because only the views of this grid exist, nobody can use us to load any other
map. A view covers 720 x 480 pixels at one of a few scales, and neighbouring views overlap by half.
"""

import io
import math
from dataclasses import dataclass
from datetime import timedelta

from django.core.cache import cache
from django.db import IntegrityError, transaction
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from apps.core.models import SiteConfig
from apps.core.modules import is_enabled

from . import client, parcels
from .models import Address, GeoState, MapSheet

SIZE = (720, 480)
SCALES = (0.5, 1.5, 4.5, 13.5, 40.5)  # Metres per pixel. The number of a level is its place in this list.
AERIAL, MAP = "ch.swisstopo.swissimage", "ch.swisstopo.pixelkarte-farbe"
USERS = ("parcel", "reports")  # Modules that need the addresses and maps of the commune
KEEP = timedelta(days=180)
MOST_SHEETS = 4000
NEAR_STREET = 150
LOCK = 782_4083
PAUSED, PAUSE = "geo:maps-paused", 60


def is_used():
    return any(is_enabled(key) for key in USERS)


@dataclass(frozen=True)
class View:
    level: int
    column: int
    row: int
    box: tuple  # west, south, east, north

    @property
    def key(self):
        return f"{self.level}-{self.column}-{self.row}"

    @property
    def url(self):
        return reverse("map_view", args=[self.level, self.column, self.row])

    @property
    def middle(self):
        west, south, east, north = self.box
        return (west + east) / 2, (south + north) / 2

    @property
    def is_aerial(self):
        return self.level == 0

    def pixel(self, east, north):
        """Where a point lies on the image, or None if it is not on it."""
        x, y = (east - self.box[0]) / SCALES[self.level], (self.box[3] - north) / SCALES[self.level]
        return (round(x), round(y)) if 0 <= x <= SIZE[0] and 0 <= y <= SIZE[1] else None

    def point(self, x, y):
        """The point in LV95 behind a click on the image."""
        x, y = min(max(x, 0), SIZE[0]), min(max(y, 0), SIZE[1])
        return self.box[0] + x * SCALES[self.level], self.box[3] - y * SCALES[self.level]


class Area:
    """The part of the country our maps show."""

    def __init__(self, box, shift=(0, 0)):
        self.box, self.shift = tuple(box), tuple(shift)
        width, height = box[2] - box[0], box[3] - box[1]
        fitting = (i for i, s in enumerate(SCALES) if width <= SIZE[0] * s and height <= SIZE[1] * s)
        self.top = next(fitting, len(SCALES) - 1)

    @classmethod
    def load(cls):
        """None as long as we do not know the commune. Pages then ask for a description of the place."""
        state = GeoState.load()
        box = state.map_box or state.bbox
        if not box or not is_used() or not state.belongs_to(SiteConfig.load()):
            return None
        return cls(box, state.map_shift or (0, 0))

    def _axis(self, axis, level):
        """(start, step, count) of the views along one axis."""
        length = SIZE[axis] * SCALES[level]
        start, whole = self.box[axis], self.box[axis + 2] - self.box[axis]
        if whole <= length:
            return start - (length - whole) / 2, length / 2, 1
        return start, length / 2, math.ceil((whole - length) / (length / 2)) + 1

    def view(self, level, column=0, row=0):
        if not 0 <= level <= self.top:
            return None
        (west, step_x, columns), (south, step_y, rows) = self._axis(0, level), self._axis(1, level)
        if not (0 <= column < columns and 0 <= row < rows):
            return None
        west, south = west + column * step_x, south + row * step_y
        box = (west, south, west + 2 * step_x, south + 2 * step_y)
        return View(level, column, row, tuple(round(v, 2) for v in box))

    def view_at(self, level, east, north):
        """The view with this point nearest to its middle."""
        level = min(max(level, 0), self.top)
        place = []
        for axis, value in ((0, east), (1, north)):
            start, step, count = self._axis(axis, level)
            place.append(min(max(round((value - start) / step) - 1, 0), count - 1))
        return self.view(level, *place)

    def read(self, key):
        """A view from its key in a form or an address. Anything unknown gives the whole area."""
        try:
            level, column, row = (int(part) for part in (key or "").split("-"))
        except ValueError:
            return self.whole
        return self.view(level, column, row) or self.whole

    @property
    def whole(self):
        west, south, east, north = self.box
        return self.view_at(self.top, (west + east) / 2, (south + north) / 2)

    def around(self, view):
        """The neighbours of a view and the views closer and further away, or None at an edge."""
        return {
            "north": self.view(view.level, view.column, view.row + 1),
            "west": self.view(view.level, view.column - 1, view.row),
            "east": self.view(view.level, view.column + 1, view.row),
            "south": self.view(view.level, view.column, view.row - 1),
            "closer": self.view_at(view.level - 1, *view.middle) if view.level else None,
            "wider": self.view_at(view.level + 1, *view.middle) if view.level < self.top else None,
        }

    def contains(self, east, north):
        return self.box[0] <= east <= self.box[2] and self.box[1] <= north <= self.box[3]

    def place(self, address):
        """Where an address lies on our maps."""
        return round(address.east + self.shift[0]), round(address.north + self.shift[1])

    def street(self, east, north):
        """The name of the street next to a point, never with a house number, or ""."""
        east, north = east - self.shift[0], north - self.shift[1]
        near = Address.objects.exclude(street="").filter(
            east__range=(east - NEAR_STREET, east + NEAR_STREET),
            north__range=(north - NEAR_STREET, north + NEAR_STREET),
        )
        rows = near.values_list("street", "east", "north")
        distance, street = min(((math.hypot(e - east, n - north), s) for s, e, n in rows), default=(NEAR_STREET, ""))
        return street if distance < NEAR_STREET else ""


def from_wgs84(latitude, longitude):
    """What a phone knows about its position, in LV95. The formula of swisstopo, exact to about a metre."""
    phi, lam = (latitude * 3600 - 169028.66) / 10000, (longitude * 3600 - 26782.5) / 10000
    east = 2600072.37 + 211455.93 * lam - 10938.51 * lam * phi - 0.36 * lam * phi**2 - 44.54 * lam**3
    north = 1200147.07 + 308807.95 * phi + 3745.25 * lam**2 + 76.63 * phi**2
    north += -194.56 * lam**2 * phi + 119.79 * phi**3
    return east, north


# Images


def stored(view):
    """The image of a view, if we have it. The demo brings larger sheets, a part of them is cut out."""
    west, south, east, north = view.box
    sheet = MapSheet.objects.filter(
        level=view.level, west__lte=west + 0.1, south__lte=south + 0.1, east__gte=east - 0.1, north__gte=north - 0.1
    ).first()
    if sheet is None:
        return None
    if (sheet.east - sheet.west) - (east - west) < 1:
        return bytes(sheet.image)
    # Cutting takes a quarter of a second, and everybody looks at the same few views.
    key = f"geo:map:{sheet.pk}:{view.key}"
    if part := cache.get(key):
        return part
    left, top = round((west - sheet.west) / SCALES[view.level]), round((sheet.north - north) / SCALES[view.level])
    with Image.open(io.BytesIO(bytes(sheet.image))) as whole:
        part = _webp(whole.crop((left, top, left + SIZE[0], top + SIZE[1])))
    cache.set(key, part, 24 * 60 * 60)
    return part


def _webp(image):
    out = io.BytesIO()
    image.convert("RGB").save(out, "WEBP", quality=60, method=4)
    return out.getvalue()


def question(box, size, layer):
    """What to ask the map service (WMS) of the federation."""
    return {
        "SERVICE": "WMS",
        "VERSION": "1.3.0",
        "REQUEST": "GetMap",
        "LAYERS": layer,
        "STYLES": "",
        "CRS": "EPSG:2056",
        "BBOX": ",".join(map(str, box)),
        "WIDTH": size[0],
        "HEIGHT": size[1],
        "FORMAT": "image/jpeg",
    }


def read_answer(body):
    """The map as WebP, which is about half the size. Raises SourceError: errors come as text with status 200."""
    try:
        return _webp(Image.open(io.BytesIO(body), formats=["JPEG"]))
    except OSError as error:
        raise client.SourceError("Die Antwort ist keine Karte.") from error


def layer(level):
    return MAP if level else AERIAL


def fetch(view):
    """The image of a view from swisstopo, or None. Kept for the next person. The demo never gets here.

    One at a time, and a pause after a failure: a slow service there must not keep all of our own processes waiting.
    """
    try:
        if cache.get(PAUSED):
            return None
        with parcels.one_at_a_time(LOCK, wait=1):
            # Somebody else may have asked for the same view, or waited in vain, in the meantime.
            if cache.get(PAUSED):
                return None
            if found := stored(view):
                return found
            params = question(view.box, SIZE, layer(view.level))
            content = read_answer(client.fetch(client.MAPS, "/", params, timeout=6, limit=1_500_000).body)
    except client.Unreachable:
        cache.set(PAUSED, True, PAUSE)
        return None
    except client.SourceError:
        return None
    if MapSheet.objects.count() >= MOST_SHEETS:
        # Otherwise nothing new would be kept, and every visitor would ask swisstopo again.
        MapSheet.objects.filter(pk__in=MapSheet.objects.order_by("fetched_at").values("pk")[:1]).delete()
    west, south, east, north = view.box
    try:
        with transaction.atomic():
            MapSheet.objects.create(level=view.level, west=west, south=south, east=east, north=north, image=content)
    except IntegrityError:
        pass  # Somebody else was faster
    return content


def forget_old():
    """Maps change slowly. Called every night."""
    if not GeoState.load().is_invented:
        MapSheet.objects.filter(fetched_at__lt=timezone.now() - KEEP).delete()
