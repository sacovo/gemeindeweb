"""Links to a parcel that say nothing about it.

The address of a page ends up in access logs, in the history of a shared computer and in messages. So it holds
an encrypted token that only this website can read and that expires after a day. Nothing is stored for it.
"""

import base64
import hashlib

from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings

MAX_AGE = 24 * 60 * 60


def _box():
    digest = hashlib.sha256(b"apps.geo.tokens" + settings.SECRET_KEY.encode()).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def make(egrid):
    return _box().encrypt(egrid.encode()).decode().rstrip("=")


def read(token):
    """The E-GRID, or None if the link is too old or not from us."""
    try:
        return _box().decrypt((token + "=" * (-len(token) % 4)).encode(), ttl=MAX_AGE).decode()
    except (InvalidToken, ValueError):
        return None
