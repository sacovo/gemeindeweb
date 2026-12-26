"""Which addresses we would ever ask. Used when somebody types one in, and again before every request."""

import re
from urllib.parse import urlsplit


class SourceError(Exception):
    """The source gave no usable answer. The message is safe to show and names no parcel."""

    def __init__(self, message, status=0):
        super().__init__(message)
        self.status = status


def check_address(url):
    """Returns (host, path). Refuses everything that is not a plain public HTTPS address."""
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError as error:
        raise SourceError("Die Adresse ist ungültig.") from error
    host = (parts.hostname or "").lower()
    if parts.scheme != "https":
        raise SourceError("Sie muss mit https:// beginnen.")
    if parts.username is not None or parts.password is not None or port not in (None, 443) or parts.fragment:
        raise SourceError("Sie darf kein Passwort, keinen Port und kein # enthalten.")
    if not re.fullmatch(r"(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z][a-z0-9-]*[a-z0-9]", host):
        raise SourceError("Sie braucht einen Namen wie geo.example.org.")
    if re.search(r"[\s\\\x00-\x1f\x7f-￿]", url):
        raise SourceError("Sie enthält unerlaubte Zeichen.")
    return host, (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
