"""What other apps may ask: a link to the page about one parcel."""

from django.urls import reverse

from apps.core.modules import is_enabled

from . import maps, tokens
from .search import _split, normalise, search


def parcel_page(street, parcel):
    """Only for a clear match. A link to the wrong parcel would be worse than none."""
    if not is_enabled("parcel"):
        return None
    if not _split(normalise(street))[1]:
        street = ""  # A whole street, even if we know only one parcel there.
    for text in filter(None, (parcel, street)):
        found = search(text)
        egrids = {row["egrid"] for row in found["rows"]}
        # A street without a number, an unknown number or a long list is not a clear match.
        if len(egrids) == 1 and "" not in egrids and not found["more"] and not found["missing"]:
            url = reverse("parcel_detail", args=[tokens.make(*egrids)])
            return {"label": "Was gilt für dieses Grundstück?", "url": url}
    return None


def address_search():
    return reverse("address_suggestions") if maps.is_used() else ""
