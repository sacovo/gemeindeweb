from urllib.parse import urlsplit

from django import template
from django.utils.html import format_html
from django.utils.safestring import mark_safe

register = template.Library()
MONTHS = ["Jan", "Feb", "März", "Apr", "Mai", "Juni", "Juli", "Aug", "Sept", "Okt", "Nov", "Dez"]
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
    return mark_safe('aria-current="true"') if context["request"].path.startswith(prefixes) else ""
