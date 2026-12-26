"""Small geometry helpers. Coordinates are LV95 metres unless a name says otherwise."""

import math

import numpy as np
from PIL import Image, ImageDraw


def to_wgs84(e, n):
    """Approximate formulas of swisstopo, good to about a metre. Returns longitude and latitude."""
    y, x = (e - 2_600_000) / 1e6, (n - 1_200_000) / 1e6
    lon = 2.6779094 + 4.728982 * y + 0.791484 * y * x + 0.1306 * y * x * x - 0.0436 * y**3
    lat = 16.9023892 + 3.238272 * x - 0.270978 * y * y - 0.002528 * x * x - 0.0447 * y * y * x - 0.0140 * x**3
    return lon * 100 / 36, lat * 100 / 36


def to_mercator(e, n):
    """Position on the square web map, from 0 to 1."""
    lon, lat = to_wgs84(e, n)
    s = math.sin(math.radians(lat))
    return lon / 360 + 0.5, 0.5 - math.log((1 + s) / (1 - s)) / (4 * math.pi)


def rings(geometry):
    polygons = geometry["coordinates"] if geometry["type"] == "MultiPolygon" else [geometry["coordinates"]]
    return [[(p[0], p[1]) for p in ring] for polygon in polygons for ring in polygon]


def bounds(outline):
    points = np.array([p for ring in outline for p in ring])
    return (*points.min(0), *points.max(0))


def area(outline):
    """In square metres. Holes run the other way round and are subtracted."""
    total = 0.0
    for ring in outline:
        a = np.array(ring)
        total += (a[:-1, 0] * a[1:, 1] - a[1:, 0] * a[:-1, 1]).sum() / 2
    return abs(total)


def inside(outline, points):
    points = np.atleast_2d(np.asarray(points, float))
    x, y = points[:, 0], points[:, 1]
    result = np.zeros(len(points), bool)
    for ring in outline:
        for (x1, y1), (x2, y2) in zip(ring, ring[1:], strict=False):
            if y1 != y2:
                result ^= ((y1 > y) != (y2 > y)) & (x < (x2 - x1) * (y - y1) / (y2 - y1) + x1)
    return result


def raster(outline, bbox, size, margin=0):
    """Which pixels belong to the commune, as a boolean array with north at the top."""
    w, h = size
    sx, sy = w / (bbox[2] - bbox[0]), h / (bbox[3] - bbox[1])
    result = np.zeros((h, w), bool)
    for ring in outline:
        image = Image.new("1", size)
        points = [((e - bbox[0]) * sx, (bbox[3] - n) * sy) for e, n in ring]
        ImageDraw.Draw(image).polygon(points, fill=1)
        result ^= np.asarray(image)
    if margin:
        image = Image.fromarray(result)
        draw = ImageDraw.Draw(image)
        for ring in outline:
            points = [((e - bbox[0]) * sx, (bbox[3] - n) * sy) for e, n in ring]
            draw.line(points, fill=1, width=margin * 2 + 1, joint="curve")
        result = np.asarray(image)
    return result


def simplify(ring, tolerance):
    """Douglas-Peucker. The border has far more points than anyone can see."""
    points = np.array(ring, float)
    keep = np.zeros(len(points), bool)
    middle = len(points) // 2
    keep[[0, middle, -1]] = True
    stack = [(0, middle), (middle, len(points) - 1)]
    while stack:
        a, b = stack.pop()
        if b - a < 2:
            continue
        line, rest = points[b] - points[a], points[a + 1 : b] - points[a]
        length = math.hypot(*line)
        distance = np.abs(line[0] * rest[:, 1] - line[1] * rest[:, 0]) / length if length else np.hypot(*rest.T)
        i = int(distance.argmax())
        if distance[i] > tolerance:
            keep[a + 1 + i] = True
            stack += [(a, a + 1 + i), (a + 1 + i, b)]
    return points[keep]
