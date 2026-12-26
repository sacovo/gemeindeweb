"""Just enough geometry in LV95 metres. A polygon is a list of rings, a ring a list of (east, north)."""


def bbox(polygons):
    points = [p for polygon in polygons for ring in polygon for p in ring]
    if not points:
        return None
    east, north = [p[0] for p in points], [p[1] for p in points]
    return (min(east), min(north), max(east), max(north))


def overlap(a, b):
    return a[0] <= b[2] and b[0] <= a[2] and a[1] <= b[3] and b[1] <= a[3]


def inside(outer, inner):
    return outer[0] <= inner[0] and outer[1] <= inner[1] and outer[2] >= inner[2] and outer[3] >= inner[3]


def edges(polygon, box=None):
    """All edges, or only those that can matter for points in the box: next to it or to the right of it."""
    for ring in polygon:
        for i, (x2, y2) in enumerate(ring):
            x1, y1 = ring[i - 1]
            if box and (max(y1, y2) < box[1] or min(y1, y2) > box[3] or max(x1, x2) < box[0]):
                continue
            yield x1, y1, x2, y2


def contains(lines, x, y):
    """Even-odd rule, so holes count as outside."""
    within = False
    for x1, y1, x2, y2 in lines:
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            within = not within
    return within


def _side(ax, ay, bx, by, px, py):
    return (bx - ax) * (py - ay) - (by - ay) * (px - ax)


def _cross(a, b):
    if max(a[0], a[2]) < min(b[0], b[2]) or max(b[0], b[2]) < min(a[0], a[2]):
        return False
    if max(a[1], a[3]) < min(b[1], b[3]) or max(b[1], b[3]) < min(a[1], a[3]):
        return False
    return _side(*a, b[0], b[1]) * _side(*a, b[2], b[3]) <= 0 and _side(*b, a[0], a[1]) * _side(*b, a[2], a[3]) <= 0


def intersects(a, b):
    """Whether two polygons share any point. Touching counts: for hazards the careful answer is yes."""
    box_a, box_b = bbox([a]), bbox([b])
    if not box_a or not box_b or not overlap(box_a, box_b):
        return False
    lines_a, lines_b = list(edges(a)), list(edges(b, box_a))
    if any(contains(lines_b, *p) for p in a[0]) or any(
        contains(lines_a, x, y) for x, y, *_ in lines_b if box_a[0] <= x <= box_a[2] and box_a[1] <= y <= box_a[3]
    ):
        return True
    return any(_cross(i, j) for j in lines_b for i in lines_a)


def covered(polygon, areas, step=10):
    """Whether the areas cover the whole polygon. In doubt, no."""
    box = bbox([polygon])
    if not box:
        return False
    prepared = [list(edges(area, box)) for area in areas]
    for x1, y1, x2, y2 in edges(polygon):
        parts = max(1, int(max(abs(x2 - x1), abs(y2 - y1)) / step))
        for i in range(parts):
            x, y = x1 + (x2 - x1) * i / parts, y1 + (y2 - y1) * i / parts
            if not any(contains(lines, x, y) for lines in prepared):
                return False
    # A gap in the middle of the polygon leaves corners of an area inside it.
    own = list(edges(polygon))
    return not any(
        contains(own, x, y) and not any(contains(o, x, y) for o in prepared if o is not lines)
        for lines in prepared
        for x, y, *_ in lines
        if box[0] < x < box[2] and box[1] < y < box[3]
    )


def polygons(geometry):
    """GeoJSON to a list of polygons, without heights. Raises ValueError for anything unexpected."""
    kind, coordinates = (geometry or {}).get("type"), (geometry or {}).get("coordinates")
    if kind not in ("Polygon", "MultiPolygon"):
        raise ValueError(f"unexpected geometry {kind}")
    try:
        shapes = [coordinates] if kind == "Polygon" else coordinates
        found = [[[(round(float(p[0]), 2), round(float(p[1]), 2)) for p in ring] for ring in s] for s in shapes]
    except (TypeError, IndexError) as error:
        raise ValueError("unreadable coordinates") from error
    if not found or any(not shape or len(shape[0]) < 3 for shape in found):
        raise ValueError("empty polygon")
    return found
