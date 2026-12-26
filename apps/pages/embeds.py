"""Videos and maps from other providers.

A clerk pastes a link or an embed code. Only the address in it is read, and only for the hosts below. Everything that
reaches a page is built here from checked parts, so nothing pasted is ever repeated. To add a provider, subclass
Provider and decorate it with @provider: read() returns the link to store, frame() the address for the frame. Both must
accept what read() returned. No models are imported here, because the settings of the commune need the list.
"""

import math
import re
from dataclasses import dataclass
from html.parser import HTMLParser
from urllib.parse import parse_qsl, quote, urlencode

MAX_LENGTH = 6000
TOO_LONG = "Das ist zu lang für eine Adresse."
# Letters, digits, dots and hyphens only: no user info, no port, no escapes and no international names.
ADDRESS = re.compile(
    r"(?:https?:)?(?://)?([a-z0-9.-]+)(/[^\s?#\\]*)?(?:\?([^\s#\\]*))?(?:#([^\s\\]*))?", re.IGNORECASE | re.ASCII
)
SHORT = {"s.geo.admin.ch", "maps.app.goo.gl", "goo.gl", "osm.org"}

PROVIDERS = {}


class EmbedError(ValueError):
    """The message is for the clerk."""


@dataclass(frozen=True)
class Address:
    path: str
    query: dict
    fragment: str


class Provider:
    key = name = owner = ""
    hosts = ()  # where the ordinary link and the embed code may point to
    frame_host = ""  # the only host the frame may load from
    is_video = False
    is_default = True
    privacy_url = ""
    also = ""  # who else learns of it, as a sentence
    referrer = "no-referrer"
    how = "Kopieren Sie die Adresse der Seite, auf der nur dieser Inhalt zu sehen ist."

    @property
    def source(self):
        """For frame-src."""
        return f"https://{self.frame_host}"

    def read(self, address):
        raise NotImplementedError

    def frame(self, link):
        raise NotImplementedError

    def page(self, link):
        """Where visitors go who prefer the website of the provider."""
        return link


@dataclass(frozen=True)
class Embed:
    provider: Provider
    link: str  # what is stored
    page: str
    src: str


def provider(cls):
    PROVIDERS[cls.key] = cls()
    return cls


def default_providers():
    return [p.key for p in PROVIDERS.values() if p.is_default]


class _FrameFinder(HTMLParser):
    src = None

    def handle_starttag(self, tag, attrs):
        if tag == "iframe" and self.src is None:
            self.src = dict(attrs).get("src") or ""


def _split(url):
    match = ADDRESS.fullmatch(url)
    if not match:
        raise EmbedError("Das ist keine Adresse, die wir lesen können. Kopieren Sie sie noch einmal aus dem Browser.")
    host, path, query, fragment = match.groups()
    return host.lower(), Address(path or "/", dict(parse_qsl(query or "")), fragment or "")


def read(pasted):
    """What was pasted as an Embed. Raises EmbedError."""
    text = (pasted or "").strip()
    if len(text) > MAX_LENGTH:
        raise EmbedError(TOO_LONG)
    if "<" in text:
        finder = _FrameFinder()
        finder.feed(text)
        if finder.src is None:
            raise EmbedError("In diesem Code steckt keine Adresse. Kopieren Sie die Adresse aus dem Browser.")
        text = finder.src.strip()
    host, address = _split(text)
    if host in SHORT:
        raise EmbedError("Kurze Links gehen nicht. Öffnen Sie den Link und kopieren Sie dann die Adresse im Browser.")
    found = next((p for p in PROVIDERS.values() if host in p.hosts), None)
    if not found:
        raise EmbedError(
            "Von diesem Anbieter können wir nichts einbetten. Nehmen Sie dafür den Abschnitt «Links und Dokumente»."
        )
    link = found.read(address)
    if not link:
        raise EmbedError(f"Auf dieser Seite von {found.name} fanden wir nichts zum Einbetten. {found.how}")
    if len(link) > MAX_LENGTH:
        raise EmbedError(TOO_LONG)
    return Embed(found, link, found.page(link), found.frame(_split(link)[1]))


def _seconds(value):
    match = re.fullmatch(r"(?:(\d{1,2})h)?(?:(\d{1,4})m)?(?:(\d{1,6})s?)?", value or "")
    hours, minutes, seconds = (int(part or 0) for part in match.groups()) if match else (0, 0, 0)
    return hours * 3600 + minutes * 60 + seconds


@provider
class YouTube(Provider):
    key, name, owner = "youtube", "YouTube", "Google, USA"
    hosts = ("www.youtube.com", "youtube.com", "m.youtube.com", "youtu.be", "www.youtube-nocookie.com")
    frame_host = "www.youtube-nocookie.com"
    is_video = True
    privacy_url = "https://policies.google.com/privacy?hl=de"
    referrer = "strict-origin"  # Without it the player refuses to start.

    def read(self, address):
        match = re.fullmatch(r"/(?:(?:embed|shorts|live)/)?([\w-]{11})/?", address.path, re.ASCII)
        video = address.query.get("v", "") if address.path == "/watch" else match[1] if match else ""
        # These two have the length of a video, but stand for a playlist and a channel.
        if not re.fullmatch(r"[\w-]{11}", video, re.ASCII) or video in ("videoseries", "live_stream"):
            return None
        start = _seconds(address.query.get("t") or address.query.get("start"))
        return f"https://www.youtube.com/watch?v={video}" + (f"&t={start}s" if start else "")

    def frame(self, link):
        start = _seconds(link.query.get("t"))
        return f"https://{self.frame_host}/embed/{link.query['v']}?rel=0" + (f"&start={start}" if start else "")


@provider
class Vimeo(Provider):
    key, name, owner = "vimeo", "Vimeo", "USA"
    hosts = ("vimeo.com", "www.vimeo.com", "player.vimeo.com")
    frame_host = "player.vimeo.com"
    is_video = True
    privacy_url = "https://vimeo.com/privacy"
    referrer = "strict-origin"  # Owners can limit a video to certain websites.
    PATH = re.compile(
        r"/(?:video/|manage/videos/|channels/[\w-]+/|groups/[\w-]+/videos/|showcase/\d+/video/)?"
        r"(\d{1,12})(?:/([0-9a-f]{6,20}))?/?",
        re.ASCII,
    )

    def read(self, address):
        match = self.PATH.fullmatch(address.path)
        if not match:
            return None
        secret = match[2] or address.query.get("h", "")
        return f"https://vimeo.com/{match[1]}" + (f"/{secret}" if re.fullmatch(r"[0-9a-f]{6,20}", secret) else "")

    def frame(self, link):
        video, secret = self.PATH.fullmatch(link.path).groups()
        return f"https://{self.frame_host}/video/{video}?" + (f"h={secret}&" if secret else "") + "dnt=1"


@provider
class SrfPlay(Provider):
    key, name, owner = "srf", "Play SRF", "Schweizer Radio und Fernsehen, Schweiz"
    hosts = ("www.srf.ch", "srf.ch")
    frame_host = "www.srf.ch"
    is_video = True
    privacy_url = "https://www.srf.ch/datenschutz"
    also = "Auch Messdienste im Ausland erhalten diese Angaben."
    VIDEO = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"

    def read(self, address):
        if not address.path.startswith("/play/"):
            return None
        known = address.query.get("urn", "").removeprefix("urn:srf:video:") or address.query.get("id", "")
        if match := re.fullmatch(rf"/play/tv/redirect/detail/({self.VIDEO})", address.path):
            known = match[1]
        return f"https://www.srf.ch/play/tv/redirect/detail/{known}" if re.fullmatch(self.VIDEO, known) else None

    def frame(self, link):
        return f"https://{self.frame_host}/play/embed?urn=urn:srf:video:{link.path.rsplit('/', 1)[1]}"


@provider
class SwissMap(Provider):
    key, name, owner = "geoadmin", "map.geo.admin.ch", "Bundesamt für Landestopografie, Schweiz"
    hosts = ("map.geo.admin.ch",)
    frame_host = "map.geo.admin.ch"
    privacy_url = "https://www.geo.admin.ch/de/allgemeine-nutzungsbedingungen-bgdi"
    how = "Öffnen Sie die Karte und kopieren Sie die Adresse im Browser."
    NUMBER = r"\d{1,8}(?:\.\d+)?"
    ALLOWED = {
        "lang": r"de|fr|it|rm|en",
        "center": rf"{NUMBER},{NUMBER}",
        "z": NUMBER,
        "topic": r"[a-z]{2,20}",
        "bgLayer": r"[\w.-]{1,120}",
        "timeSlider": r"\d{4}",
        "crosshair": rf"[a-z]{{4,10}}(?:,{NUMBER},{NUMBER})?",
        "swisssearch": r"[^<>|]{1,120}",
        "swisssearch_autoselect": r"true|false",
        "featureInfo": r"default|bottomPanel|bottompanel|tooltip|none",
        "compareRatio": r"[01](?:\.\d+)?",
    }
    LAYER = re.compile(r"[\w.-]{1,120}(?:@[\w]+=[\w.:,/-]*)*(?:,[\w.]*){0,2}", re.ASCII)
    DRAWING = re.compile(
        r"KML\|(https://public\.geo\.admin\.ch/api/kml/files/[\w-]+)((?:@\w+=[\w-]*)*)((?:,[\w.]*){0,2})"
    )

    def read(self, address):
        if address.path not in ("/", "/embed.html", "/index.html"):
            return None
        given = address.query
        if address.fragment:
            route, _, query = address.fragment.partition("?")
            if route not in ("/map", "/embed", "/"):
                return None
            given = dict(parse_qsl(query))
        if {"E", "N", "X", "Y"} & set(given):
            return None  # Addresses from before 2024. Opened in a browser, they turn into a new one.
        kept = {k: given[k] for k, form in self.ALLOWED.items() if re.fullmatch(form, given.get(k, ""), re.ASCII)}
        if layers := [self.layer(entry) for entry in given.get("layers", "").split(";") if entry]:
            kept["layers"] = ";".join(layers)
        return f"https://map.geo.admin.ch/#/map?{self.encode({'lang': 'de', **kept})}"

    def layer(self, entry):
        if self.LAYER.fullmatch(entry):
            return entry
        if match := self.DRAWING.fullmatch(entry):
            # The address in the browser of whoever drew it carries "@adminId", with which anybody could change it.
            return f"KML|{match[1]}{match[3]}"
        raise EmbedError(
            "Diese Karte zeigt eine Ebene, die nicht von map.geo.admin.ch kommt. Entfernen Sie die Ebene in der Karte."
        )

    @staticmethod
    def encode(values):
        return urlencode(values, quote_via=quote, safe=",;:@=/")

    def frame(self, link):
        return f"https://{self.frame_host}/#/embed?{link.fragment.partition('?')[2]}"


@provider
class OpenStreetMap(Provider):
    key, name, owner = "osm", "OpenStreetMap", "OpenStreetMap Foundation, Grossbritannien"
    hosts = ("www.openstreetmap.org", "openstreetmap.org")
    frame_host = "www.openstreetmap.org"
    privacy_url = "https://osmfoundation.org/wiki/Privacy_Policy"
    how = "Verschieben Sie die Karte ein wenig und kopieren Sie dann die Adresse im Browser."
    WIDTH, HEIGHT = 760, 570  # pixels that the frame should cover at the zoom of the link

    @staticmethod
    def numbers(text, count, separator=","):
        parts = text.split(separator)
        if len(parts) != count or not all(re.fullmatch(r"-?\d{1,3}(?:\.\d{1,20})?", p, re.ASCII) for p in parts):
            return None
        return [float(p) for p in parts]

    def read(self, address):
        query = address.query
        if address.path == "/export/embed.html":
            box = self.numbers(query.get("bbox", ""), 4)
            if not box or box[2] <= box[0]:
                return None
            zoom = round(math.log2(360 * self.WIDTH / 256 / (box[2] - box[0])))
            place = [zoom, (box[1] + box[3]) / 2, (box[0] + box[2]) / 2]
            marker = self.numbers(query.get("marker", ""), 2)
        elif re.fullmatch(r"/(?:search|(?:node|way|relation)/\d+)?", address.path, re.ASCII):
            place = self.numbers(dict(parse_qsl(address.fragment)).get("map", ""), 3, "/")
            marker = self.numbers(f"{query.get('mlat')},{query.get('mlon')}", 2)
            place = place or (marker and [16, *marker])
        else:
            return None
        if not place or not all(abs(lat) <= 85 and abs(lon) <= 180 for lat, lon in filter(None, (place[1:], marker))):
            return None
        zoom = min(19, max(1, round(place[0])))
        pin = f"?mlat={marker[0]:.5f}&mlon={marker[1]:.5f}" if marker else ""
        return f"https://www.openstreetmap.org/{pin}#map={zoom}/{place[1]:.5f}/{place[2]:.5f}"

    def frame(self, link):
        zoom, lat, lon = self.numbers(link.fragment.removeprefix("map="), 3, "/")
        width = 360 * self.WIDTH / 256 / 2**zoom
        height = width * self.HEIGHT / self.WIDTH * math.cos(math.radians(lat))
        box = ",".join(f"{v:.5f}" for v in (lon - width / 2, lat - height / 2, lon + width / 2, lat + height / 2))
        values = {"bbox": box, "layer": "mapnik"}
        if "mlat" in link.query:
            values["marker"] = f"{link.query['mlat']},{link.query['mlon']}"
        return f"https://{self.frame_host}/export/embed.html?{urlencode(values, safe=',')}"


@provider
class GoogleMaps(Provider):
    """Works without a key only with the address from the embed code. An ordinary link cannot be turned into one."""

    key, name, owner = "googlemaps", "Google Maps", "Google, USA"
    hosts = ("www.google.com", "google.com", "www.google.ch", "maps.google.com")
    frame_host = "www.google.com"
    is_default = False
    privacy_url = "https://policies.google.com/privacy?hl=de"
    how = "Wählen Sie dort «Teilen», dann «Karte einbetten», und fügen Sie den Code hier ein."

    def read(self, address):
        view = address.query.get("pb", "")
        if address.path != "/maps/embed" or not re.fullmatch(r"![^\x00-\x1f<>]{1,3000}", view):
            return None
        return f"https://www.google.com/maps/embed?pb={quote(view, safe='!:')}" if self.centre(view) else None

    @staticmethod
    def centre(view):
        return re.search(r"!2d(-?\d{1,3}(?:\.\d+)?)!3d(-?\d{1,2}(?:\.\d+)?)", view, re.ASCII)

    def page(self, link):
        lon, lat = self.centre(link).groups()
        return f"https://www.google.com/maps/search/?api=1&query={lat},{lon}"

    def frame(self, link):
        return f"https://{self.frame_host}/maps/embed?pb={quote(link.query['pb'], safe='!:')}"
