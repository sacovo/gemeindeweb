"""Addresses that work as a key must not get into the logs of the proxy in deploy/ansible."""

import re
from pathlib import Path

from django.urls import URLPattern, get_resolver
from django.urls.converters import IntConverter, UUIDConverter

DEFAULTS = Path(__file__).parent.parent / "deploy/ansible/roles/proxy/defaults/main.yml"

# Parts of an address that everybody may know, by their name in the pattern.
HARMLESS = {"slug", "name", "size", "vote_date", "what"}
# Whole addresses without a secret. The admin needs a login and a second factor, whatever the address is.
PUBLIC = {"page", "media_file", "business", "view3d_file"}


def patterns(resolver=None, prefix="", converters=None):
    for entry in (resolver or get_resolver()).url_patterns:
        found = {**(converters or {}), **entry.pattern.converters}
        if isinstance(entry, URLPattern):
            yield prefix + str(entry.pattern), found, entry
        elif prefix + str(entry.pattern) != "admin/":
            yield from patterns(entry, prefix + str(entry.pattern), found)


def example(route, secret):
    """The address with a short secret, so that the rule for long ones does not hide a missing entry."""
    known = {"int": "7", "uuid": "0b3c"}
    return "/" + re.sub(
        r"<(?:(\w+):)?(\w+)>", lambda m: "etwas" if m[2] in HARMLESS else known.get(m[1], secret), route
    )


def masked(address):
    block = re.search(r"^proxy_secret_paths:\n((?:  - .+\n)+)", DEFAULTS.read_text(), re.M)[1]
    paths = [line.removeprefix("  - ") for line in block.splitlines()]
    # The same expression as in Caddyfile.j2 and mask.sed.j2
    return re.sub(rf"(/({'|'.join(paths)})/)[^/?]+", r"\1***", address)


def test_every_private_link_is_masked():
    """A new address with free text in it either goes into the list of the proxy or, if it is no secret, into PUBLIC."""
    forgotten, checked = [], set()
    for route, converters, entry in patterns():
        harmless = {k for k, c in converters.items() if isinstance(c, IntConverter | UUIDConverter)} | HARMLESS
        if route.startswith("admin/") or entry.name in PUBLIC or not set(converters) - harmless:
            continue
        checked.add(entry.name)
        if "GEHEIM" in masked(example(route, "GEHEIM")):
            forgotten.append(route)
    assert not forgotten, f"Add to proxy_secret_paths in {DEFAULTS}: {forgotten}"
    # That the search finds something at all
    assert {"permit_pdf", "room_request", "rooms_caretaker", "report_status", "page_shared", "form_done"} <= checked


def test_public_names_still_exist():
    assert {entry.name for _, _, entry in patterns()} >= PUBLIC


def test_ordinary_addresses_stay_readable():
    for address in ("/schaden-melden/neu/", "/schaden-melden/meldung/7/", "/raeume/sporthalle/", "/baugesuch/"):
        assert masked(address) == address


def test_simple_server_setup_writes_no_addresses():
    """compose.production.yaml has no list. It keeps no access log and drops the request from errors."""
    text = (DEFAULTS.parents[5] / "compose.production.yaml").read_text()
    # Outside of the global log settings, "log" switches the access log on.
    assert re.findall(r"^\s*log\b.*", text, re.M) == ["        log default {"]
    assert "request delete" in text
