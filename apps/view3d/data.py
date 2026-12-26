"""The prepared data on disk. The website only reads it.

VIEW3D_ROOT/current.json              which data set is shown
VIEW3D_ROOT/<BFS number>/<date>/      one finished data set with its manifest.json
VIEW3D_ROOT/view3d-….tar.gz           the same as an archive for another server
"""

import hashlib
import json
import re
import shutil
import tarfile
import tempfile
from functools import lru_cache
from pathlib import Path

from django.conf import settings

FORMAT = 1
KEPT = 2  # versions: visitors with an open page still need the files of the last one


class DataError(Exception):
    pass


@lru_cache(maxsize=4)
def _read(path, _changed):
    return json.loads(Path(path).read_text())


def read(path):
    """None if the file is missing or broken: the page then says that there is nothing yet."""
    try:
        # Not mtime: files from an archive always carry the same one, even when corrected.
        return _read(str(path), path.stat().st_ctime_ns)
    except (OSError, ValueError):
        return None


def current(fallback=None):
    """The data set on show. It names its commune itself, whatever the website is about."""
    root = settings.VIEW3D_ROOT
    pointer = read(root / "current.json") or {}
    number, version = pointer.get("bfs"), pointer.get("version")
    if not number and fallback:
        number = fallback
        version = next(iter(versions(root / str(fallback))), None)
    if not number or not version:
        return None
    manifest = read(root / str(number) / str(version) / "manifest.json")
    return manifest if manifest and manifest.get("format") == FORMAT else None


def versions(folder):
    """Newest first."""
    found = [p.name for p in folder.glob("*") if (p / "manifest.json").exists()] if folder.exists() else []
    return sorted(found, reverse=True)


def activate(number, version):
    root = settings.VIEW3D_ROOT
    part = root / "current.json.part"
    part.write_text(json.dumps({"bfs": number, "version": version}))
    part.replace(root / "current.json")
    folder = root / str(number)
    for old in versions(folder)[KEPT:]:
        if old != version:
            shutil.rmtree(folder / old)


def sha256(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def pack(folder):
    """One archive per data set, always the same bytes for the same files."""
    number, version = folder.parent.name, folder.name
    archive = folder.parent.parent / f"view3d-{number}-{version}.tar.gz"

    def plain(entry):
        entry.uid = entry.gid = entry.mtime = 0
        entry.uname = entry.gname = ""
        entry.mode = 0o755 if entry.isdir() else 0o644
        return entry

    with tarfile.open(archive, "w:gz", compresslevel=1) as tar:
        tar.add(folder, arcname=f"{number}/{version}", filter=plain)
    checksum = sha256(archive)
    archive.with_name(archive.name + ".sha256").write_text(f"{checksum}  {archive.name}\n")
    return archive, checksum


def install(archive, checksum):
    """Checks the archive and every file in it before anything becomes visible."""
    if sha256(archive) != checksum.lower():
        raise DataError("Die Prüfsumme stimmt nicht. Es wurde nichts verändert.")
    root = settings.VIEW3D_ROOT
    root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=root, prefix="neu-") as folder:
        try:
            with tarfile.open(archive) as tar:
                tar.extractall(folder, filter="data")
        except tarfile.TarError as error:
            raise DataError(f"Das Archiv lässt sich nicht öffnen: {error}") from error
        found = list(Path(folder).glob("*/*/manifest.json"))
        if len(found) != 1:
            raise DataError("Das Archiv enthält keinen Datensatz.")
        source = found[0].parent
        manifest = json.loads(found[0].read_text())
        number, version = str(manifest["bfs"]), manifest["version"]
        if not (number.isdigit() and re.fullmatch(r"\d{4}-\d\d-\d\d", version)):
            raise DataError("Das Archiv enthält keinen gültigen Datensatz.")
        if manifest["format"] != FORMAT:
            raise DataError("Der Datensatz passt nicht zu dieser Version der Website.")
        for name, entry in manifest["files"].items():
            if not (source / name).is_file() or sha256(source / name) != entry["sha256"]:
                raise DataError(f"Die Datei {name} ist beschädigt.")
        target = root / number / version
        target.parent.mkdir(exist_ok=True)
        if target.exists():
            shutil.rmtree(target)
        source.rename(target)
    activate(int(number), version)
    return manifest
