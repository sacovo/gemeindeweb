"""Photos of residents. We keep two small copies made from the pixels, never the file itself.

So nothing that a phone writes into a photo survives: no place, no time, no device, no preview, no colour profile.
"""

import os
import subprocess
import sys
import time
from datetime import timedelta
from pathlib import Path

from django.core import signing
from django.utils import timezone

from apps.forms import crypto

from .models import ReportPhoto

MOST = 3
MOST_WAITING = 1000
SECONDS = 8
ACCEPT = "image/jpeg,image/png,image/webp"
SALT = "reports.photo"


class Unusable(Exception):
    """The text is for the person who sent the photo."""


def copies(file, until=None):
    """(small, large) as WebP. Raises Unusable. `until` (time.monotonic): all photos of a request share the time."""
    if file.too_large:
        raise Unusable(f"«{file.name}» ist zu gross. Möglich sind 10 MB pro Foto.")
    seconds = SECONDS if until is None else min(SECONDS, until - time.monotonic())
    slow = Unusable(f"«{file.name}» braucht zu lange. Bitte verkleinern Sie das Foto, oder senden Sie es ohne.")
    if seconds < 0.5:
        raise slow
    file.seek(0)
    try:
        done = subprocess.run(  # noqa: S603
            [sys.executable, "-P", str(Path(__file__).with_name("photo_child.py"))],
            input=file.read(),
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env={"PATH": os.defpath, "LANG": "C.UTF-8"},
            timeout=seconds,
        )
    except subprocess.TimeoutExpired:
        raise slow from None
    if done.returncode == 2:
        raise Unusable(f"«{file.name}» hat zu viele Bildpunkte. Bitte verkleinern Sie das Foto.")
    size = int.from_bytes(done.stdout[:4])
    if done.returncode or not size:
        raise Unusable(f"«{file.name}» können wir nicht lesen. Möglich sind Fotos als JPG, PNG oder WebP.")
    return done.stdout[4 : 4 + size], done.stdout[4 + size :]


def has_room():
    """Photos of forms that nobody sends are in the database for a day. They must not fill the disk."""
    return ReportPhoto.objects.filter(report=None).count() < MOST_WAITING


def keep(small, large):
    return ReportPhoto.objects.create(small_encrypted=crypto.encrypt(small), large_encrypted=crypto.encrypt(large))


# Photos that wait while somebody corrects the form. The key only works for the page it was made for.


def sign(photo, nonce):
    return signing.dumps([photo.pk, nonce], salt=SALT)


def waiting(keys, nonce):
    """The photos of this page that are still there."""
    found = []
    for key in keys[:MOST]:
        try:
            pk, owner = signing.loads(key, salt=SALT, max_age=24 * 60 * 60)
        except (signing.BadSignature, ValueError, TypeError):
            continue
        if owner == nonce:
            found.append(pk)
    day_ago = timezone.now() - timedelta(days=1)
    return list(ReportPhoto.objects.filter(pk__in=found, report=None, created_at__gt=day_ago).only("pk"))
