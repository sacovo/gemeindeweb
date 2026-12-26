"""From a commune number to the files of the 3D view. Every download is kept until the next yearly run."""

import csv
import hashlib
import http.server
import io
import json
import queue
import re
import shutil
import subprocess
import tempfile
import threading
import zipfile
from datetime import date
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter

from . import encode, geo
from .fetch import API, STAC, Fetcher, run

FORMAT = 1
CELLS = 220_000  # points of the terrain inside the commune: what a phone draws without effort
TEXTURE = 3000  # pixels along the longer side
FINEST = 2.0  # metres per pixel. The aerial images are published at 10 cm; nobody needs to see that here
DETAIL = 3000  # metres along the side of a close-up
YEARS = [1864, 1890, 1920, 1950, 1980, 2021]
DIRECTIONS = {"sueden": 0, "osten": 90, "norden": 180, "westen": 270}
SWISSTOPO = "© swisstopo"
ALTIREGIO = (
    "Bundesamt für Landestopografie swisstopo; Tarquini S., I. Isola, M. Favalli, A. Battistini, G. Dotta (2023). "
    "TINITALY, a digital elevation model of Italy with a 10 meters cell size (Version 1.1). Istituto Nazionale di "
    "Geofisica e Vulcanologia (INGV). https://doi.org/10.13127/tinitaly/1.1; DGM Österreich, geoland.at; DGM1, "
    "Bayerische Vermessungsverwaltung – www.geodaten.bayern.de; DGM 1 Baden-Württemberg: LGL, www.lgl-bw.de, "
    "dl-de/by-2-0; RGEAlti, Institut National de l’information géographique et forestière, données originales "
    "téléchargées sur https://geoservices.ign.fr/rgealti#telechargement5m, mise à jour du juillet 2023"
)
HEIGHTS_URL = "https://data.geo.admin.ch/ch.swisstopo.swissaltiregio/swissaltiregio/swissaltiregio_2056_5728.tif"
WMS = (
    "https://wms.geo.admin.ch/?SERVICE=WMS&VERSION=1.3.0&REQUEST=GetMap&LAYERS=ch.swisstopo.swissimage&STYLES="
    "&CRS=EPSG:2056&FORMAT=image/jpeg&BBOX={},{},{},{}&WIDTH={}&HEIGHT={}"
)
WMTS = "https://wmts.geo.admin.ch/1.0.0/ch.swisstopo.zeitreihen/default/{}1231/3857/{}/{}/{}.png"


class Builder:
    def __init__(self, number, root, texts=None, log=print, static=None):
        self.number, self.root, self.log = number, Path(root) / str(number), log
        self.texts = texts or {}
        self.static = static
        self.work = self.root / "work"
        self.get = Fetcher(self.work, log=log)
        self.sources = []

    def build(self):
        self.version = date.today().isoformat()
        self.out = Path(tempfile.mkdtemp(prefix="neu-", dir=self.root))
        self.out.chmod(0o755)
        for step in (
            self.commune,
            self.names,
            self.terrain,
            self.buildings,
            self.pictures,
            self.close_ups,
            self.maps,
            self.scene,
            self.stills,
            self.finish,
        ):
            self.log(f"{step.__name__} …")
            step()
        return self.root / self.version

    # Commune and names

    def commune(self):
        layer = "ch.swisstopo.swissboundaries3d-gemeinde-flaeche.fill"
        url = f"{API}/api/MapServer/{layer}/{self.number}?geometryFormat=geojson&sr=2056"
        feature = self.get.json("commune.json", url)["feature"]
        self.name = re.sub(r"\s*\([A-Z]{2}\)$", "", feature["properties"]["gemname"])
        self.outline = geo.rings(feature["geometry"])
        e0, n0, e1, n1 = geo.bounds(self.outline)
        self.area = geo.area(self.outline)
        share = self.area / ((e1 - e0) * (n1 - n0))
        steps = [10, 20, 30, 40, 50, 60, 80, 100]  # whole multiples of the 10 m of a close-up
        self.res = next(r for r in steps if (e1 - e0) * (n1 - n0) * share / r**2 <= CELLS)
        r = self.res
        self.bbox = ((e0 // r - 1) * r, (n0 // r - 1) * r, (e1 // r + 2) * r, (n1 // r + 2) * r)
        self.width, self.depth = self.bbox[2] - self.bbox[0], self.bbox[3] - self.bbox[1]
        self.source("Gemeindegrenze (swissBOUNDARIES3D)", feature["properties"]["jahr"], SWISSTOPO)

    def names(self):
        """Official names. They suggest places as long as nobody has chosen any."""
        items = self.get.pages("names", f"{STAC}/ch.swisstopo.swissnames3d/items?limit=100")
        newest = max(items, key=lambda i: i["id"])
        url = next(a["href"] for a in newest["assets"].values() if a["href"].endswith(".csv.zip"))
        archive = self.get.file(f"{newest['id']}.zip", url)
        rows = []
        with zipfile.ZipFile(archive) as z:
            for part in ("PKT", "PLY"):
                with z.open(f"swissNAMES3D_{part}.csv") as raw:
                    for row in csv.DictReader(io.TextIOWrapper(raw, "utf-8-sig"), delimiter=";"):
                        e, n = float(row["E"]), float(row["N"])
                        if self.bbox[0] < e < self.bbox[2] and self.bbox[1] < n < self.bbox[3]:
                            rows.append((row["OBJEKTART"], row["NAME"], e, n, float(row["Z"] or 0)))
        belongs = geo.inside(self.outline, [r[2:4] for r in rows]) if rows else []
        self.official = [r for r, yes in zip(rows, belongs, strict=True) if yes]
        self.source("Namen (swissNAMES3D)", newest["id"][-4:], SWISSTOPO)

    def places(self):
        if self.texts.get("places"):
            return self.texts["places"]
        return suggest(self.name, self.official)

    # Terrain

    def heights(self, name, bbox, res):
        """Reads only the needed window of the national file."""
        raw = self.get.path(f"{name}.bin")
        if not raw.exists():
            self.get.wait()
            tif = self.get.path(f"{name}.tif")
            options = "--config GDAL_HTTP_MAX_RETRY 5 --config GDAL_HTTP_RETRY_DELAY 10".split()
            extent = ["-te", *bbox, "-tr", res, res, "-r", "average" if res > 10 else "bilinear"]
            run("gdalwarp", "-q", "-overwrite", *options, *extent, "-ot", "Float32", f"/vsicurl/{HEIGHTS_URL}", tif)
            part = raw.with_suffix(".part")
            run("gdal_translate", "-q", "-of", "ENVI", tif, part)
            part.rename(raw)
        rows, cols = round((bbox[3] - bbox[1]) / res), round((bbox[2] - bbox[0]) / res)
        return np.fromfile(raw, "<f4").reshape(rows, cols)

    def grid_box(self, bbox, res):
        """The window whose cell centres are the points of the grid, corner points included."""
        half = res / 2
        return (bbox[0] - half, bbox[1] - half, bbox[2] + half, bbox[3] + half)

    def terrain(self):
        self.z = self.heights("heights", self.grid_box(self.bbox, self.res), self.res)
        rows, cols = self.z.shape
        mask = geo.raster(self.outline, self.grid_box(self.bbox, self.res), (cols, rows), margin=2)
        inner = geo.raster(self.outline, self.grid_box(self.bbox, self.res), (cols, rows))
        self.mask, self.inner = mask, inner
        data = encode.heights(self.z, mask)
        self.grid = {"rows": rows, "cols": cols, "res": self.res, **encode.store(self.out, "gelaende.bin", data)}
        # The points of the model are averages. The lowest and highest point come from the full resolution.
        fine = self.heights("full", self.grid_box(self.bbox, 10), 10)
        full = fine[geo.raster(self.outline, self.grid_box(self.bbox, 10), fine.shape[::-1])]
        self.low, self.high = float(full.min()), float(full.max())
        item = self.get.json("altiregio.json", f"{STAC}/ch.swisstopo.swissaltiregio/items/swissaltiregio")
        self.source("Gelände (swissALTIRegio)", item["properties"]["datetime"][:4], ALTIREGIO)

    # Buildings

    def buildings(self):
        a, b = geo.to_wgs84(*self.bbox[:2]), geo.to_wgs84(*self.bbox[2:])
        box = ",".join(f"{v:.5f}" for v in (*a, *b))
        items = self.get.pages("tiles", f"{STAC}/ch.swisstopo.swissbuildings3d_3_0/items?bbox={box}&limit=100")
        newest = {}
        for item in items:
            sheet = item["id"].rsplit("_", 1)[1]
            url = next((x["href"] for x in item["assets"].values() if x["href"].endswith(".gdb.zip")), None)
            year = item["properties"]["datetime"][:4]
            if url and "-" in sheet and year > newest.get(sheet, ("",))[0]:
                newest[sheet] = (year, url)
        roofs, seen = [], set()
        for i, (sheet, (_, url)) in enumerate(sorted(newest.items()), 1):
            self.log(f"  Gebäude, Blatt {i} von {len(newest)}")
            for key, triangles in self.solids(sheet, url):
                if key in seen:
                    continue
                seen.add(key)
                middle = triangles[:, :, :2].reshape(-1, 2).mean(0)
                if geo.inside(self.outline, middle)[0]:
                    made = encode.roof(triangles)
                    if made:
                        roofs.append(made)
        self.roofs = sorted(roofs, key=lambda r: (r[0][1] // 100, r[0][0]))
        data = encode.buildings(self.roofs, self.bbox)
        self.building_file = encode.store(self.out, "gebaeude.bin", data)
        self.source("Gebäude (swissBUILDINGS3D 3.0)", years(y for y, _ in newest.values()), SWISSTOPO)

    def solids(self, sheet, url):
        """Outer surfaces of one map sheet, kept as numbers so that the large archive can go."""
        kept = self.get.path(f"buildings/{sheet}.npz")
        if not kept.exists():
            archive = self.get.file(f"buildings/{sheet}.zip", url, timeout=900)
            with tempfile.TemporaryDirectory(dir=self.work) as folder:
                with zipfile.ZipFile(archive) as z:
                    z.extractall(folder)
                gdb = next(Path(folder).rglob("*.gdb"))
                table = Path(folder) / "solid.csv"
                run("ogr2ogr", "-f", "CSV", "-lco", "GEOMETRY=AS_WKT", "-select", "UUID", table, gdb, "Building_solid")
                keys, sizes, corners = [], [], []
                csv.field_size_limit(10**9)
                with table.open() as rows:
                    reader = csv.reader(rows)
                    next(reader)
                    for wkt, key in reader:
                        faces = re.findall(r"\(([^()]+)\)", wkt)
                        points = [c.split()[:3] for f in faces for c in f.split(",")[:3]]
                        if faces and len(points) == 3 * len(faces):
                            keys.append(key)
                            sizes.append(len(faces))
                            corners.append(np.array(points, float).reshape(-1, 3, 3))
            faces = np.concatenate(corners) if corners else np.zeros((0, 3, 3))
            part = kept.with_name(f"{sheet}.part.npz")
            np.savez_compressed(part, keys=np.array(keys, str), sizes=np.array(sizes, int), faces=faces)
            part.rename(kept)
            archive.unlink()
        with np.load(kept) as data:
            keys, sizes, faces = data["keys"], data["sizes"], data["faces"]
        return zip(keys, np.split(faces, np.cumsum(sizes)[:-1]), strict=True) if len(keys) else []

    # Aerial images

    def aerial(self, name, bbox, size):
        """In four parts, because one large request takes the server too long."""
        w, h = size
        image = Image.new("RGB", size)
        for row in range(2):
            for col in range(2):
                x0, x1, y0, y1 = col * (w // 2), [w // 2, w][col], row * (h // 2), [h // 2, h][row]
                east, north = (bbox[2] - bbox[0]) / w, (bbox[3] - bbox[1]) / h
                part = (bbox[0] + x0 * east, bbox[3] - y1 * north, bbox[0] + x1 * east, bbox[3] - y0 * north)
                url = WMS.format(*(round(v, 2) for v in part), x1 - x0, y1 - y0)
                image.paste(Image.open(self.get.file(f"{name}-{w}x{h}-{row}{col}.jpg", url)), (x0, y0))
        return image

    def save_picture(self, name, image, bbox, quality):
        """Only the commune itself. What lies around it becomes one colour, which costs next to nothing."""
        mask = Image.fromarray(geo.raster(self.outline, bbox, image.size, margin=6)).convert("L")
        mask = mask.filter(ImageFilter.GaussianBlur(2))
        small = np.asarray(image.resize((64, 64)))
        flat = Image.new("RGB", image.size, tuple(int(v) for v in small.reshape(-1, 3).mean(0)))
        image = Image.composite(ImageEnhance.Color(image).enhance(1.08), flat, mask)
        out = io.BytesIO()
        image.save(out, "WEBP", quality=quality, method=6)
        return encode.store(self.out, f"{name}.webp", out.getvalue())

    def pictures(self):
        scale = max(max(self.width, self.depth) / TEXTURE, FINEST)
        size = (round(self.width / scale), round(self.depth / scale))
        self.scale = self.finest = scale
        self.image = self.aerial("aerial", self.bbox, size)
        self.picture = self.save_picture("luftbild", self.image, self.bbox, 78)
        a, b = geo.to_wgs84(*self.bbox[:2]), geo.to_wgs84(*self.bbox[2:])
        box = ",".join(f"{v:.5f}" for v in (*a, *b))
        items = self.get.pages("images", f"{STAC}/ch.swisstopo.swissimage-dop10/items?bbox={box}&limit=100")
        newest = {}
        for item in items:
            tile, year = item["id"].rsplit("_", 1)[1], item["properties"]["datetime"][:4]
            newest[tile] = max(year, newest.get(tile, ""))
        self.source("Luftbild (SWISSIMAGE)", years(newest.values()), SWISSTOPO)

    def close_ups(self):
        """In a large commune one image is too coarse for a village. These are only loaded on the way there."""
        self.details = []
        if self.scale < 4:
            return
        side = round(DETAIL / self.res) * self.res
        for place in self.places():
            e = self.bbox[0] + round((place["east"] - side / 2 - self.bbox[0]) / self.res) * self.res
            n = self.bbox[1] + round((place["north"] - side / 2 - self.bbox[1]) / self.res) * self.res
            e = min(max(e, self.bbox[0]), self.bbox[2] - side)
            n = min(max(n, self.bbox[1]), self.bbox[3] - side)
            box = (e, n, e + side, n + side)
            overlaps = any(
                box[0] < d["bbox"][2] and d["bbox"][0] < box[2] and box[1] < d["bbox"][3] and d["bbox"][1] < box[3]
                for d in self.details
            )
            if overlaps or place.get("distance", 0) > DETAIL * 2:
                continue
            key = f"nah-{len(self.details) + 1}"
            res = 10
            z = self.heights(key, self.grid_box(box, res), res).copy()
            self.fit_edges(z, box, res)
            rows, cols = z.shape
            mask = geo.raster(self.outline, self.grid_box(box, res), (cols, rows), margin=2)
            pixels = round(side / FINEST)
            pixels = min(pixels, 1408)
            image = self.aerial(key, box, (pixels, pixels))
            self.finest = min(self.finest, side / pixels)
            self.details.append(
                {
                    "bbox": box,
                    "grid": {
                        "rows": rows,
                        "cols": cols,
                        "res": res,
                        **encode.store(self.out, f"{key}.bin", encode.heights(z, mask)),
                    },
                    "image": self.save_picture(key, image, box, 70),
                }
            )

    def fit_edges(self, z, box, res):
        """The border of a close-up follows the coarse terrain, so that no gap opens between the two."""
        step = self.res // res
        col = round((box[0] - self.bbox[0]) / self.res)
        row = round((self.bbox[3] - box[3]) / self.res)
        n = (len(z) - 1) // step
        coarse = np.round(self.z[row : row + n + 1, col : col + n + 1], 1)
        fine, known = np.arange(n * step + 1) / step, np.arange(n + 1)
        z[0], z[-1] = np.interp(fine, known, coarse[0]), np.interp(fine, known, coarse[-1])
        z[:, 0], z[:, -1] = np.interp(fine, known, coarse[:, 0]), np.interp(fine, known, coarse[:, -1])

    # Historical maps

    def maps(self):
        """The same frame for every year, with today's border."""
        corners = [geo.to_mercator(e, n) for e in self.bbox[::2] for n in self.bbox[1::2]]
        x0, x1 = min(c[0] for c in corners), max(c[0] for c in corners)
        y0, y1 = min(c[1] for c in corners), max(c[1] for c in corners)
        zoom = next(z for z in range(8, 17) if (x1 - x0) * 256 * 2**z >= 1000 or z == 16)
        n = 2**zoom
        border = [[geo.to_mercator(*p) for p in ring] for ring in self.outline]
        self.map_list = []
        for year in YEARS:
            left, top, right, bottom = int(x0 * n), int(y0 * n), int(x1 * n), int(y1 * n)
            sheet = Image.new("RGB", ((right - left + 1) * 256, (bottom - top + 1) * 256), "white")
            self.get.pause = 0.25
            for x in range(left, right + 1):
                for y in range(top, bottom + 1):
                    tile = self.get.file(f"maps/{year}/{zoom}-{x}-{y}.png", WMTS.format(year, zoom, x, y))
                    sheet.paste(Image.open(tile).convert("RGB"), ((x - left) * 256, (y - top) * 256))
            self.get.pause = 0.5
            draw = ImageDraw.Draw(sheet)
            for ring in border:
                line = [((x * n - left) * 256, (y * n - top) * 256) for x, y in ring]
                draw.line(line, fill="white", width=7, joint="curve")
                draw.line(line, fill=(190, 24, 24), width=3, joint="curve")
            frame = tuple(round(v) for v in ((x0 * n - left) * 256, (y0 * n - top) * 256))
            size = round((x1 - x0) * n * 256), round((y1 - y0) * n * 256)
            sheet = sheet.crop((*frame, frame[0] + size[0], frame[1] + size[1]))
            self.map_list.append({"year": year, **self.both_sizes(f"karte-{year}", sheet, 1100, 640, 50)})
        self.source("Historische Karten (Zeitreise)", f"{YEARS[0]}–{YEARS[-1]}", SWISSTOPO)

    def both_sizes(self, name, image, large, small, quality):
        """One size for wide screens, one for phones."""
        result = {}
        for key, width in (("large", large), ("small", small)):
            width = min(width, image.width)
            made = image.resize((width, round(image.height * width / image.width)), Image.LANCZOS)
            out = io.BytesIO()
            made.save(out, "WEBP", quality=quality, method=6)
            stored = encode.store(self.out, f"{name}-{key}.webp", out.getvalue())
            result[key] = {"width": made.width, "height": made.height, **stored}
        return result

    # The scene, its pictures and the list of everything

    def scene(self):
        tolerance = max(self.scale, 2)
        outline = [(geo.simplify(ring, tolerance) - self.bbox[:2]).round(1).ravel().tolist() for ring in self.outline]
        inside = self.z[self.inner]
        self.scene_data = {
            "bbox": self.bbox,
            "low": round(float(inside.min()), 1),
            "high": round(float(inside.max()), 1),
            "outline": outline,
            "grid": self.grid,
            "image": self.picture,
            "buildings": self.building_file,
            "details": self.details,
            "start": self.texts.get("start", {}),
        }
        self.scene_file = encode.store(self.out, "szene.json", self.scene_data)

    def stills(self):
        """The same model, photographed by a browser without a window. The page sends its pictures back."""
        self.still_list = []
        turns = DIRECTIONS
        with PhotoServer(self.out, self.static) as server, tempfile.TemporaryDirectory() as profile:
            query = f"scene={self.scene_file['file']}&" + "&".join(f"azimuth={a}" for a in turns.values())
            options = "--headless=new --no-sandbox --disable-dev-shm-usage --use-angle=swiftshader"
            browser = subprocess.Popen(
                [
                    "chromium",
                    *options.split(),
                    "--enable-unsafe-swiftshader",
                    "--enable-logging=stderr",
                    f"--user-data-dir={profile}",
                    f"{server.address}/?{query}",
                ],
                stdout=subprocess.DEVNULL,
                stderr=(self.work / "browser.log").open("w"),
            )
            try:
                shots = [server.pictures.get(timeout=300) for _ in turns]
            except queue.Empty:
                raise RuntimeError(f"Keine Standbilder erhalten, siehe {self.work / 'browser.log'}") from None
            finally:
                browser.terminate()
                browser.wait(30)
        shots = [Image.open(io.BytesIO(shot)).convert("RGBA") for shot in shots]
        used = np.any([np.asarray(image)[:, :, 3] > 0 for image in shots], axis=0)
        if used.mean() < 0.1:
            raise RuntimeError("Die Standbilder sind leer.")
        # The same frame for all four, so that the page does not jump.
        rows = np.flatnonzero(used.any(1))
        frame = (0, max(0, rows[0] - 16), shots[0].width, min(shots[0].height, rows[-1] + 16))
        for (direction, azimuth), shot in zip(turns.items(), shots, strict=True):
            image = shot.crop(frame)
            sizes = self.both_sizes(f"blick-{direction}", image, 1440, 800, 72)
            self.still_list.append({"direction": direction, "azimuth": azimuth, **sizes})

    def relief(self):
        """In which direction the land rises, for people who cannot see the picture."""
        rows, cols = np.nonzero(self.inner)
        z = self.z[self.inner]
        east = np.polyfit((cols - cols.mean()) / cols.std(), z, 1)[0]
        south = np.polyfit((rows - rows.mean()) / rows.std(), z, 1)[0]
        names = ["Norden", "Nordosten", "Osten", "Südosten", "Süden", "Südwesten", "Westen", "Nordwesten"]
        return names[round(np.degrees(np.arctan2(east, -south)) / 45) % 8]

    def finish(self):
        load = sum(f["bytes"] for f in (self.scene_file, self.grid, self.picture, self.building_file))
        files = sorted(p for p in self.out.iterdir())
        manifest = {
            "format": FORMAT,
            "bfs": self.number,
            "name": self.name,
            "version": self.version,
            "description": self.texts.get("description", ""),
            "facts": {
                "area": round(self.area / 1e6, 1),
                "low": int(round(self.low, -1)),
                "high": int(round(self.high, -1)),
                "rises": self.relief(),
                "buildings": len(self.roofs),
            },
            "start": self.texts.get("start", {}),
            "places": self.places(),
            "bbox": self.bbox,
            "metres_per_pixel": round(self.finest, 1),
            "scene": self.scene_file,
            "load": load,
            "stills": self.still_list,
            "maps": self.map_list,
            "sources": self.sources,
            "files": {p.name: {"bytes": p.stat().st_size, "sha256": sha256(p)} for p in files},
        }
        (self.out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1))
        final = self.root / self.version
        if final.exists():
            shutil.rmtree(final)
        self.out.rename(final)

    def source(self, name, state, credit):
        self.sources.append({"name": name, "state": str(state), "credit": credit})


def years(values):
    values = sorted(set(values))
    return values[0] if len(values) == 1 else f"{values[0]}–{values[-1]}"


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def suggest(name, official):
    """Public places with an official name: village, stations, schools, highest summit, largest lakes."""

    def pick(kinds, limit, **camera):
        chosen = {}
        for kind, title, e, n, _ in sorted(official, key=lambda r: -r[4]):
            if kind in kinds:
                chosen.setdefault(title, {"name": title, "east": round(e), "north": round(n), **camera})
        return list(chosen.values())[:limit]

    villages = [p for p in pick(["Ort"], 200, distance=1600) if p["name"].startswith(name)]
    schools = {}
    for school in pick(["Schul- und Hochschulareal"], 50, distance=700):
        if "privat" not in school["name"].lower():
            title = school["name"].removesuffix(f", {name}")
            schools.setdefault((school["east"], school["north"]), {**school, "name": title})
    stops = pick(["Haltestelle Bahn"], 20, distance=700)
    stations = [p for p in stops if p["name"].startswith(name)] or stops
    stations = [{**min(stations, key=lambda p: len(p["name"])), "name": "Bahnhof"}] if stations else []
    nature = pick(["Alpiner Gipfel"], 1, distance=6000) + pick(["See"], 1, distance=3000)
    return villages[:1] + stations + list(schools.values())[:3] + nature


class PhotoServer:
    """A web server for this computer only, as long as the pictures are being taken."""

    def __init__(self, data, static):
        data, static = Path(data), Path(static)
        self.pictures = pictures = queue.Queue()

        class Handler(http.server.SimpleHTTPRequestHandler):
            def do_GET(self):
                path = self.path.partition("?")[0]
                name = path.removeprefix("/daten/")
                packed = data / f"{name}.gz"
                if path == "/":
                    source, kind = Path(__file__).with_name("still.html"), "text/html; charset=utf-8"
                elif name != path:
                    source, kind = packed if packed.exists() else data / name, "application/octet-stream"
                else:
                    source, kind = static / path.removeprefix("/static/"), "text/javascript"
                if not source.is_file():
                    return self.send_error(404)
                body = source.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(body)))
                if source == packed:
                    self.send_header("Content-Encoding", "gzip")
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                pictures.put(self.rfile.read(int(self.headers["Content-Length"])))
                self.send_response(204)
                self.end_headers()

            def log_message(self, *args):
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.address = f"http://127.0.0.1:{self.server.server_address[1]}"

    def __enter__(self):
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *args):
        self.server.shutdown()
        self.server.server_close()
