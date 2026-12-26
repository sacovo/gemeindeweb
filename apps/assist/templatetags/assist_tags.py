from django import template
from django.urls import reverse
from django.utils.html import format_html

from apps.assist.waste.checks import day_text
from apps.assist.waste.groups import iso

register = template.Library()


@register.filter
def iso_day(value):
    return day_text(iso(value))


@register.simple_tag
def page_picture(entry, pages, lines):
    """The page of a scan next to the days that were read from it."""
    number = next((line.page for line in lines if line.page in pages), pages[0])
    url = reverse("admin:assist_calendarimport_page", args=[entry.pk, number])
    return format_html(
        '<a href="{}" target="_blank" rel="noopener"><img src="{}" alt="Seite {} des Dokuments" loading="lazy"></a>',
        url,
        url,
        number,
    )
