"""The only way out of this app. Requests go to known hosts over HTTPS, never follow redirects and stay small.

Nothing here logs an address, a parcel or a full URL.
"""

import http.client
import ipaddress
import logging
import socket
import ssl
import time
from dataclasses import dataclass, field
from urllib.parse import urlencode

from .address import SourceError, check_address
from .models import GeoState

logger = logging.getLogger(__name__)
REGISTER = "public.madd.bfs.admin.ch"
FEDERAL = "api3.geo.admin.ch"
MAPS = "wms.geo.admin.ch"
HAZARDS = "geodienste.ch"
CATALOGUE = "www.geodienste.ch"
HOSTS = {REGISTER, FEDERAL, MAPS, HAZARDS, CATALOGUE}
HEADERS = {"User-Agent": "Gemeindewebsite/1.0", "Accept-Encoding": "identity"}


class Unreachable(SourceError):
    """No connection, no answer in time, or an error instead of an answer."""


class Offline(SourceError):
    """Invented data is loaded. Nothing may be asked outside."""


@dataclass
class Answer:
    status: int
    body: bytes = b""
    headers: dict = field(default_factory=dict)


NAT64 = ipaddress.ip_network("64:ff9b::/96")


def is_public(value):
    ip = ipaddress.ip_address(value.partition("%")[0])
    if ip.version == 6 and ip in NAT64:
        ip = ipaddress.ip_address(int(ip) & 0xFFFFFFFF)  # Stands for the IPv4 address in its last part
    ip = getattr(ip, "ipv4_mapped", None) or ip
    return ip.is_global and not ip.is_multicast and not ip.is_reserved


def connect_public(address, timeout, source_address=None):
    """Looks the name up once, checks what came back and connects to exactly that, so nothing inside is ever touched."""
    host, port = address
    found = list(dict.fromkeys(row[4][0] for row in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)))
    if not found or not all(is_public(ip) for ip in found):
        raise OSError("not a public address")
    for number, ip in enumerate(found, 1):
        try:
            return socket.create_connection((ip, port), timeout, source_address)
        except OSError:
            if number == len(found):
                raise


def _send(host, path, headers, timeout, limit):
    """One GET request. Tests replace this function."""
    deadline = time.monotonic() + timeout
    connection = http.client.HTTPSConnection(host, timeout=timeout, context=ssl.create_default_context())
    connection._create_connection = connect_public
    try:
        connection.request("GET", path, headers=headers)
        # The time counts for the whole request, not for each piece of it.
        connection.sock.settimeout(max(0.1, deadline - time.monotonic()))
        response = connection.getresponse()
        body = bytearray()
        while chunk := response.read1(65536):
            body += chunk
            if len(body) > limit:
                raise SourceError("Die Antwort ist zu gross.")
            if time.monotonic() > deadline:
                raise TimeoutError
        return Answer(response.status, bytes(body), {k.lower(): v for k, v in response.getheaders()})
    finally:
        connection.close()


def fetch(host, path, params=None, *, timeout=10, limit=2_000_000, etag=""):
    state = GeoState.load()
    if state.is_invented:
        raise Offline("Es sind erfundene Daten geladen.")
    known = HOSTS | ({check_address(state.service)[0]} if state.service else set())
    if host not in known:
        raise SourceError("Diese Quelle ist nicht eingerichtet.")
    query = f"{path}?{urlencode(params)}" if params else path
    check_address(f"https://{host}{query}")
    headers = {**HEADERS, **({"If-None-Match": etag} if etag else {})}
    try:
        answer = _send(host, query, headers, timeout, limit)
    except SourceError:
        raise
    except TimeoutError as error:
        raise Unreachable(f"{host} antwortet nicht rechtzeitig.") from error
    except (OSError, http.client.HTTPException) as error:
        logger.warning("%s: %s", host, type(error).__name__)
        raise Unreachable(f"{host} ist nicht erreichbar.") from error
    if answer.status not in (200, 204, 304):
        logger.warning("%s: status %s", host, answer.status)
        raise Unreachable(f"{host} meldet Fehler {answer.status}.", answer.status)
    return answer


def fetch_service(state, path, params, **options):
    """The ÖREB service of the canton. Its address may have a path of its own."""
    if not state.service:
        raise SourceError("Der Dienst des Kantons ist noch nicht eingerichtet.")
    host, base = check_address(state.service)
    return fetch(host, base.rstrip("/") + path, params, **options)
