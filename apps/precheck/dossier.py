"""The comparison as an optional step of a building application. The dossier keeps the numbers and what was known about
the parcel. The result is worked out again each time, until sending freezes it.
"""

import logging

from apps.core.modules import is_enabled

from . import engine
from .models import Zone

logger = logging.getLogger(__name__)
STEP = "vorpruefung"
TITLE = "Vorprüfung"
KEY = "precheck"
# What the person already wrote in the description
PREFILL = {"hoehe": "hoehe", "grundflaeche": "flaeche"}


def is_offered():
    """No switch of its own: a commune that entered no zone has nothing to compare with."""
    return is_enabled("permits") and Zone.objects.exists()


def basis_of(dossier):
    fields = dossier.data.get("fields", {})
    return [fields.get("strasse") or "", fields.get("parzelle") or "", dossier.data.get("kind")]


def stored(dossier):
    return dossier.data.get(KEY) or {}


def is_outdated(dossier):
    """The numbers were for another place or another kind of project."""
    return bool(stored(dossier)) and stored(dossier)["basis"] != basis_of(dossier)


def site_of(dossier, allowed):
    """`allowed` is called only when a parcel is found, and says whether the canton may be asked."""
    street, parcel, _ = basis_of(dossier)
    if not is_enabled("parcel"):
        return engine.NO_SITE
    from apps.geo.facts import clear_match, facts

    state, egrid = clear_match(street, parcel)
    if state == "several":
        return engine.SEVERAL
    return facts(egrid, allowed(egrid)) if state == "found" else engine.NO_SITE


def prefilled(dossier):
    fields = dossier.data.get("fields", {})
    return {key: fields.get(source) or "" for key, source in PREFILL.items()}


def keep(dossier, basis, site, zone, entry, fingerprint):
    """`basis` is what the site was looked up for. Somebody else may have changed the address since."""
    dossier.data[KEY] = {
        "basis": basis,
        "site": site,
        "zone": zone,
        "answers": entry.raw,
        "sum": fingerprint,
    }


def for_sending(dossier, kind):
    """Sending must work whatever happens here."""
    try:
        return result(dossier, kind)
    except (LookupError, ValueError, TypeError, ArithmeticError, AttributeError) as error:
        logger.error("No comparison in the dossier: %s", type(error).__name__)
        return None


def forget(dossier):
    dossier.data.pop(KEY, None)


def result(dossier, kind):
    """The comparison with the rules of this moment, or None."""
    data = stored(dossier)
    if not data or not kind or is_outdated(dossier) or not is_offered():
        return None
    place = engine.locate(data["site"], kind, data["zone"])
    if place.must_choose:
        place.reason = "Die gewählte Zone gibt es hier nicht mehr."
    asked = engine.questions(place)
    known = {q.key for q in asked}
    # The rules may ask for something else by now. Then the numbers typed before still reach the office.
    entry = engine.Numbers(asked, data["answers"])
    found = engine.compare(place, kind, entry)
    if left := {k: v for k, v in data["answers"].items() if k not in known}:
        found["lines"] += engine.unasked(left)
        found["counts"][engine.OFFICE] = sum(r["state"] == engine.OFFICE for r in found["lines"])
    found["rules_changed"] = found["sum"] != data["sum"]
    return found
