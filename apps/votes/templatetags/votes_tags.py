from django import template

register = template.Library()


@register.simple_tag(takes_context=True)
def vote_origin(context, proposal, short=False):
    """Whose result this is, for demos that mix real and invented ones."""
    return proposal.origin(context["site"], short=short)


@register.filter
def ch_int(value):
    """Format an integer with Swiss apostrophe thousands separator."""
    if value is None or value == "":
        return "–"
    try:
        return f"{int(value):,}".replace(",", "'")
    except (TypeError, ValueError):
        return value


@register.filter
def ch_pct(value):
    """Format a percentage with one decimal place."""
    if value is None or value == "":
        return "–"
    try:
        return f"{float(value):.1f}\u00a0%"
    except (TypeError, ValueError):
        return value
