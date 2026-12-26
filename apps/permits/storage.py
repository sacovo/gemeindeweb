"""Plans and photos on disk, encrypted in parts, outside the media folder.

Every file has a key of its own, which the database keeps encrypted with FORMS_KEY. Each part is bound to its file and
its place, so parts cannot be swapped, and a missing one is noticed. Names on disk are random and say nothing.
"""

import os
import shutil
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from django.conf import settings

from apps.forms.crypto import Unreadable

PART = 2 * 1024 * 1024
NONCE = 12


class Full(Exception):
    """No room left. What is there already stays."""


def new_key():
    return AESGCM.generate_key(256)


def root():
    return Path(settings.PRIVATE_ROOT) / "permits"


def folder(room):
    return root() / str(room)


def _place(file):
    return folder(file.dossier.room) / str(file.pk)


def _bound(file, index):
    return f"{file.pk}:{index}".encode()


def parts_of(size):
    return max(1, -(-size // PART))


def part_size(size, index):
    return min(PART, size - index * PART)


def has_room(size):
    """Leaves space for the database and everything else on this disk."""
    root().mkdir(parents=True, exist_ok=True, mode=0o700)
    return shutil.disk_usage(root()).free - size > settings.PERMITS_KEEP_FREE


def write(file, index, data):
    place = _place(file)
    nonce = os.urandom(NONCE)
    sealed = nonce + AESGCM(file.key).encrypt(nonce, data, _bound(file, index))
    target, half = place / str(index), place / f"{index}.half"
    try:
        place.mkdir(parents=True, exist_ok=True, mode=0o700)
        with open(half, "wb") as out:
            out.write(sealed)
            out.flush()
            os.fsync(out.fileno())
        os.replace(half, target)
    except OSError as error:
        half.unlink(missing_ok=True)
        raise Full from error


def read(file):
    """Yields the content part by part, so that a large plan never sits in memory as a whole."""
    cipher = AESGCM(file.key)
    for index in range(parts_of(file.size)):
        try:
            sealed = (_place(file) / str(index)).read_bytes()
            yield cipher.decrypt(sealed[:NONCE], sealed[NONCE:], _bound(file, index))
        except (OSError, InvalidTag) as error:
            raise Unreadable from error


def is_whole(file):
    """Cheap check before a download starts, because an error in the middle cannot be shown any more."""
    file.key  # noqa: B018 raises Unreadable when no key fits
    return all((_place(file) / str(index)).is_file() for index in range(parts_of(file.size)))


def remove(file):
    shutil.rmtree(_place(file), ignore_errors=True)


def remove_all(room):
    shutil.rmtree(folder(room), ignore_errors=True)


def remove_orphans(known):
    """Folders whose dossier is gone, for example after a crash between database and disk.

    `known` is a function, asked after looking at the disk: a dossier that starts right now is not lost.
    """
    if not root().is_dir():
        return 0
    there = list(root().iterdir())
    names = known()
    lost = [p for p in there if p.name not in names]
    for path in lost:
        shutil.rmtree(path, ignore_errors=True)
    return len(lost)
