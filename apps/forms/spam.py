"""Protection without puzzles or outside services. Whoever is stopped by mistake keeps the input and is told why."""

import ipaddress
import logging
import secrets
import time

from django.conf import settings
from django.core import signing
from django.core.cache import cache
from django.utils.crypto import salted_hmac

logger = logging.getLogger(__name__)
SALT = "forms.page"
MIN_SECONDS = 3
MAX_AGE = 24 * 60 * 60
HOUR = 60 * 60
ENTRIES_PER_HOUR = 20
POSTS_PER_HOUR = 120


def new_token(form, version, waited=False):
    """Signed, one per page: which form, which version of it, and since when. No cookie is needed."""
    started = time.time() - (MIN_SECONDS if waited else 0)
    return signing.dumps([form.pk, version, secrets.token_urlsafe(16), int(started)], salt=SALT)


def read_token(form, token):
    """(version, nonce, seconds since the page was opened), or None if it is not from us or too old."""
    try:
        pk, version, nonce, started = signing.loads(token or "", salt=SALT, max_age=MAX_AGE)
    except (signing.BadSignature, ValueError, TypeError):
        return None
    return (version, nonce, time.time() - started) if pk == form.pk else None


def address(request):
    """Behind a proxy all visitors share one address, unless TRUST_PROXY_HEADER says that its header is reliable."""
    value = request.META.get("REMOTE_ADDR", "")
    if settings.TRUST_PROXY_HEADER:
        # Only the last entry comes from our own proxy. Everything before it can be made up.
        value = request.headers.get("X-Forwarded-For", "").split(",")[-1].strip() or value
    return grouped(value)


def grouped(value):
    """One connection has a whole network of IPv6 addresses, so the network counts. None if it is no address."""
    try:
        ip = ipaddress.ip_address(value)
    except ValueError:
        return None
    if ip.version == 6:
        ip = ip.ipv4_mapped or ipaddress.ip_network((ip, 64), strict=False).network_address
    return str(ip)


def _count(request, what):
    return f"forms:{what}:{salted_hmac('forms.address', address(request) or '').hexdigest()}"


def used_up(request, what, limit):
    """Whether limited() has counted this often. Counts nothing itself."""
    try:
        return (cache.get(_count(request, what)) or 0) >= limit
    except Exception as error:
        logger.warning("Rate limit skipped: %s", type(error).__name__)
        return False


def limited(request, what, limit):
    """Counts per hour. Without a working cache nobody is stopped."""
    if not address(request):
        return False
    key = _count(request, what)
    try:
        cache.add(key, 0, HOUR)
        return cache.incr(key) > limit
    except Exception as error:
        logger.warning("Rate limit skipped: %s", type(error).__name__)
        return False
