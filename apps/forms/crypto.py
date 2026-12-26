"""Entries are unreadable without FORMS_KEY, also in a copy of the database.

FORMS_KEY holds one or more Fernet keys, separated by commas. The first one encrypts, all of them decrypt.
"""

import base64
import hashlib
import json

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured


class Unreadable(Exception):
    """None of the keys fits."""


def _box():
    keys = [k.strip() for k in settings.FORMS_KEY.split(",") if k.strip()]
    if not keys and settings.DEBUG:
        keys = [base64.urlsafe_b64encode(hashlib.sha256(settings.SECRET_KEY.encode()).digest())]
    if not keys:
        raise ImproperlyConfigured("FORMS_KEY is missing. Forms cannot store entries without it.")
    try:
        return MultiFernet([Fernet(k) for k in keys])
    except ValueError as error:
        raise ImproperlyConfigured("FORMS_KEY is not a valid Fernet key.") from error


def available():
    try:
        _box()
    except ImproperlyConfigured:
        return False
    return True


def encrypt(data: bytes) -> bytes:
    return _box().encrypt(data)


def decrypt(token: bytes) -> bytes:
    try:
        return _box().decrypt(bytes(token))
    except (InvalidToken, ImproperlyConfigured) as error:
        raise Unreadable from error


def encrypt_json(value) -> bytes:
    return encrypt(json.dumps(value).encode())


def decrypt_json(token):
    return json.loads(decrypt(token))
