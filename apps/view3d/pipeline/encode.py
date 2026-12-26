"""The compact files that the browser reads. static/js/view3d-scene.js is the other half of this format."""

import gzip
import hashlib
import json

import numpy as np

UNIT = 0.5  # metres: the step to which the corners of buildings are rounded


def heights(z, mask):
    """Decimetres as differences to the neighbour in the west, then one bit per point: does it belong?

    Differences wrap around at 16 bits, which the browser undoes. Points outside repeat their neighbour."""
    dm = np.round(np.asarray(z, float) * 10).astype(np.int64)
    dm = np.where(mask, dm, 0)
    index = np.maximum.accumulate(np.where(mask, np.arange(mask.size).reshape(mask.shape), 0), axis=1)
    filled = dm.ravel()[index]
    filled = np.where(np.logical_or.accumulate(mask, axis=1), filled, 0)
    delta = np.diff(filled.ravel(), prepend=0).astype(np.uint16)
    low, high = (delta & 255).astype(np.uint8), (delta >> 8).astype(np.uint8)
    return low.tobytes() + high.tobytes() + np.packbits(mask.ravel(), bitorder="little").tobytes()


def decode_heights(data, rows, cols):
    n = rows * cols
    low, high = np.frombuffer(data, np.uint8, n), np.frombuffer(data, np.uint8, n, n)
    values = np.cumsum(low.astype(np.uint16) | high.astype(np.uint16) << 8, dtype=np.uint16)
    mask = np.unpackbits(np.frombuffer(data, np.uint8, offset=2 * n), count=n, bitorder="little").astype(bool)
    return values.reshape(rows, cols) / 10, mask.reshape(rows, cols)


def roof(triangles):
    """A building as its roof only. The browser lets the walls down from the edges of the roof.

    Returns the corner, the height of the ground, the points and the triangles, or None for the smallest sheds."""
    t = np.asarray(triangles, float).reshape(-1, 3, 3)
    ground = t[:, :, 2].min()
    a, b, c = t[:, 0], t[:, 1], t[:, 2]
    normal = (b[:, 0] - a[:, 0]) * (c[:, 1] - a[:, 1]) - (b[:, 1] - a[:, 1]) * (c[:, 0] - a[:, 0])
    top = (np.abs(normal) > 0.1) & (t[:, :, 2].mean(1) > ground + 0.8)
    if np.abs(normal[top]).sum() / 2 < 20:
        return None
    faces = np.where((normal[top] < 0)[:, None, None], t[top][:, ::-1], t[top])
    corner = np.floor(faces.reshape(-1, 3).min(0)[:2])
    grid = np.round((faces - [*corner, ground]) / UNIT).astype(np.int64).reshape(-1, 3)
    points, index = np.unique(grid, axis=0, return_inverse=True)
    index = index.reshape(-1, 3)
    index = index[(index[:, 0] != index[:, 1]) & (index[:, 1] != index[:, 2]) & (index[:, 0] != index[:, 2])]
    if not len(index) or len(points) > 65535 or points.max() > 65535:
        return None
    return corner, ground, points, index


def buildings(roofs, origin):
    """Values of the same kind stand together, because that compresses best."""
    corners = np.array([r[0] for r in roofs], float).reshape(-1, 2) - origin[:2]
    counts = np.array([[len(r[2]), len(r[3])] for r in roofs], "<u2").reshape(-1, 2)
    points = np.concatenate([r[2] for r in roofs]) if roofs else np.zeros((0, 3))
    index = np.concatenate([r[3] for r in roofs]) if roofs else np.zeros((0, 3))
    head = np.array([len(roofs), len(points), len(index)], "<u4")
    parts = [head, corners.astype("<i4").T, counts.T, points.astype("<u2").T, index.astype("<u2").T]
    return b"".join(np.ascontiguousarray(p).tobytes() for p in parts)


def store(folder, name, data):
    """Writes a file whose name contains its checksum, so that browsers may keep it for good."""
    if isinstance(data, dict | list):
        data = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode()
    stem, _, suffix = name.rpartition(".")
    checksum = hashlib.sha256(data).hexdigest()
    packed = suffix in ("bin", "json")
    file = f"{stem}.{checksum[:12]}.{suffix}"
    body = gzip.compress(data, 9, mtime=0) if packed else data
    (folder / (file + ".gz" if packed else file)).write_bytes(body)
    return {"file": file, "bytes": len(body), "sha256": checksum}
