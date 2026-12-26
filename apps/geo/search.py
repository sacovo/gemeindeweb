"""Address search in the commune's own database. What people type is neither stored nor sent anywhere."""

import re
import unicodedata

from django.contrib.postgres.search import TrigramSimilarity, TrigramWordSimilarity
from django.db.models import Q
from django.db.models.functions import Greatest

from apps.search.engine import fold

from .models import Address

STREET = re.compile(r"str(?:asse|aße)?\b\.?")
PARCEL = re.compile(r"(?:(?:parzelle|parz|grundstueck|grundstuecksnummer|liegenschaft|nr|nummer)\s+)*(.+)")
NUMBER = r"\d+(?:\s?[a-z])?(?:\s\d+)?"
WITH_NUMBER = re.compile(rf"(?P<street>\D.*?)\s(?P<number>{NUMBER})(?:\s(?P<rest>.*))?")
NUMBER_FIRST = re.compile(rf"(?P<number>{NUMBER})\s(?P<street>[a-z].{{2,}})")


def normalise(text):
    """Büelstrasse, BUELSTR. and Bueelstr become close or equal."""
    text = fold(text or "").replace("ß", "ss")
    text = "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))
    text = STREET.sub("str ", text)
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text).split())


def normalise_number(text):
    """12 A and 12a are the same house, 1.1 and 1 1 too."""
    return re.sub(r"(\d) ([a-z])\b", r"\1\2", normalise(text))


def normalise_parcel(text):
    """Parcel 0012 and 12 are the same."""
    return normalise(text).replace(" ", "").lstrip("0")


def natural(number):
    return [int(p) if p.isdigit() else p for p in re.split(r"(\d+)", number)]


def _by_parcel(text):
    words = PARCEL.fullmatch(text)
    number = normalise_parcel(words[1]) if words else ""
    if not re.search(r"\d", number):
        return []
    if re.fullmatch(r"ch\d{12}", number):
        found = Address.objects.filter(egrid=number.upper())
    else:
        found = Address.objects.filter(parcel_search=number).exclude(egrid="")
    parcels = {}
    for address in found.order_by("egid", "entrance"):
        parcels.setdefault(address.egrid, []).append(address)
    rows = []
    for egrid, addresses in parcels.items():
        lines = list(dict.fromkeys(a.line for a in addresses if a.line))
        more = f" und {len(lines) - 3} weitere" if len(lines) > 3 else ""
        rows.append(
            {
                "title": f"Grundstück Nr. {addresses[0].parcel}",
                "note": (", ".join(lines[:3]) + more) or "Ohne Adresse",
                "egrid": egrid,
                "address": addresses[0],
            }
        )
    return rows


def _streets(text, limit=5):
    """The most similar street names. A typo in a short word is hard to tell from another word."""
    rows = (
        Address.objects.exclude(street_search="")
        .values("street_search")
        .distinct()
        .annotate(
            likeness=Greatest(
                TrigramSimilarity("street_search", text), TrigramWordSimilarity(text, "street_search") * 0.95
            )
        )
        .filter(Q(street_search__startswith=text) | Q(likeness__gte=0.42 if len(text) > 4 else 0.7))
    )
    ranked = sorted(
        rows,
        key=lambda r: (r["street_search"] != text, not r["street_search"].startswith(text), -r["likeness"]),
    )
    if ranked and ranked[0]["street_search"] == text:
        return [text]
    # Far worse candidates only distract.
    best = max((r["likeness"] for r in ranked), default=0)
    return [r["street_search"] for r in ranked if r["likeness"] >= best * 0.6 or r["street_search"].startswith(text)][
        :limit
    ]


def _split(text):
    """(street, house number). Postcode and place are not needed, the register holds one commune."""
    places = Address.objects.exclude(place="").values_list("postcode", "place").distinct()
    codes = {code for code, _ in places if code}
    match = re.fullmatch(rf"(.*?)\s*\b(?:{'|'.join(codes)})\b.*", text) if codes else None
    if match and re.search("[a-z]", match[1]):
        text = match[1]
    match = WITH_NUMBER.fullmatch(text) or NUMBER_FIRST.fullmatch(text)
    if match:
        return match["street"], normalise_number(match["number"])
    for place in sorted({normalise(name) for _, name in places}, key=len, reverse=True):
        for name in (place, place.rsplit(" ", 1)[0]):
            if text.endswith(f" {name}"):
                return text.removesuffix(f" {name}"), ""
    return text, ""


def search(query, limit=60):
    """{"rows", "more", "missing"}: missing is a house number we do not know, the rows then show the street."""
    text = normalise(query[:100])
    nothing = {"rows": [], "more": False, "missing": ""}
    if not re.search(r"\w", text):
        return nothing
    if parcels := _by_parcel(text):
        return {**nothing, "rows": parcels[:limit], "more": len(parcels) > limit}
    street, number = _split(text)
    if len(street) < 2 or not re.search("[a-z]", street):
        return nothing
    streets = _streets(street)
    if not streets:
        return nothing
    order = {name: i for i, name in enumerate(streets)}
    found = Address.objects.filter(street_search__in=streets)
    missing = ""
    if number:
        exact = found.filter(number_search=number)
        # "12" may mean 12a. It must not mean 120.
        close = exact if exact.exists() else found.filter(number_search__regex=rf"^{number}(?![0-9])")
        if close.exists():
            found = close
        else:
            missing, found = number, found.filter(street_search=streets[0])
    addresses = {}
    for a in found:
        addresses.setdefault((a.street, a.number, a.postcode, a.egrid), a)
    ranked = sorted(addresses.values(), key=lambda a: (order[a.street_search], _sortable(a.number_search)))
    rows = [
        {
            "title": a.line,
            "note": f"{a.postcode} {a.place}".strip() + (f", Grundstück Nr. {a.parcel}" if a.parcel else ""),
            "egrid": a.egrid,
            "address": a,
        }
        for a in ranked[:limit]
    ]
    return {"rows": rows, "more": len(ranked) > limit, "missing": missing}


def _sortable(number):
    return [(0, p, "") if isinstance(p, int) else (1, 0, p) for p in natural(number) if p != ""]
