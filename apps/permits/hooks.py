"""Where other modules connect."""

_parcel_lookup = None
_address_search = None


def register_parcel_lookup(function):
    """For the parcel module: call this in AppConfig.ready().

    `function(street, parcel)` gets what the person typed and returns {"label": ..., "url": ...} for a page of this
    website that explains what applies to this parcel, or None. It must be quick, must not raise and must not store or
    send the values anywhere. It must not say whether something may be built.
    """
    global _parcel_lookup
    _parcel_lookup = function


def parcel_link(street, parcel):
    return _parcel_lookup(street, parcel) if _parcel_lookup and (street or parcel) else None


def register_address_search(function):
    """For the parcel module: `function()` returns the address static/js/addresses.js asks, or "" if it is off."""
    global _address_search
    _address_search = function


def address_search():
    return _address_search() if _address_search else ""
