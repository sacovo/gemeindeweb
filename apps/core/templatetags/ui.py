import re
from itertools import groupby
from urllib.parse import urlsplit

from django import template
from django.urls import reverse
from django.utils import timezone
from django.utils.html import escape, format_html
from django.utils.safestring import mark_safe

register = template.Library()
MONTHS = ["Jan", "Feb", "März", "Apr", "Mai", "Juni", "Juli", "Aug", "Sept", "Okt", "Nov", "Dez"]
PHONE = re.compile(r"\+41(?: \d{2,3}){1,2}(?: \d{2}){2}")
DAYS = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"]


@register.filter
def dateblock(value):
    """Tear-off calendar date, readable by screen readers as one date."""
    return format_html(
        '<time class="day" datetime="{}"><span class="day-w">{}</span> <span class="day-d">{}.</span> '
        '<span class="day-m">{}</span></time>',
        value.isoformat(),
        DAYS[value.weekday()],
        value.day,
        MONTHS[value.month - 1],
    )


@register.inclusion_tag("_agenda.html")
def agenda(rows, lead=True, years=True, kinds=False, empty="Im Moment nichts."):
    """A list of dates. Rows are dicts with date, title, url and optional kind, meta, note.

    The first row stands out (lead). Kinds are only shown where they are mixed.
    A year is named as soon as it is not the current one.
    """
    this_year = timezone.localdate().year
    groups = [(year if years and year != this_year else "", list(g)) for year, g in groupby(rows, _year)]
    return {"groups": groups, "lead": lead, "kinds": kinds, "empty": empty}


def _year(row):
    return row["date"].year


@register.filter
def tel(phone):
    return "tel:" + "".join(c for c in phone if c.isdigit() or c == "+")


@register.filter
def phone_links(text):
    """Swiss phone numbers in plain text become links."""
    return mark_safe(PHONE.sub(lambda m: f'<a href="{tel(m[0])}">{m[0]}</a>', escape(text)))


@register.filter
def target(url):
    """Addresses at example.org stand for systems the demo does not have, and lead to an explanation."""
    return reverse("about") + "#ende" if urlsplit(url).hostname == "example.org" else url


@register.filter
def host(url):
    return urlsplit(url).netloc.removeprefix("www.")


@register.filter
def rich(html):
    """Only for HtmlField values, which are sanitised when saved."""
    return mark_safe(html)


@register.simple_tag(takes_context=True)
def section(context, *prefixes):
    """Marks the menu entry of the current section."""
    return (
        mark_safe('aria-current="true"')
        if (context.get("nav_path") or context["request"].path).startswith(prefixes)
        else ""
    )
