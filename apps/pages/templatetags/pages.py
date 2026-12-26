from django import template
from django.utils.html import format_html, urlize
from django.utils.safestring import mark_safe

from apps.core.templatetags.ui import PHONE, phone_links
from apps.pages.blocks import render_list
from apps.pages.embeds import PROVIDERS
from apps.pages.models import Media, Page, PageVersion

register = template.Library()


@register.simple_tag
def picture(media, sizes="(min-width: 56rem) 47rem, 92vw", lazy=True):
    """Alt text comes from the library. Decorative images stay silent."""
    if not media:
        return ""
    return format_html(
        '<img src="{}" srcset="{}" sizes="{}" width="{}" height="{}" alt="{}"{} decoding="async">',
        media.url_for(f"{media.sizes[min(1, len(media.sizes) - 1)][0]}.webp"),
        media.srcset,
        sizes,
        media.width,
        media.height,
        media.alt,
        mark_safe(' loading="lazy"') if lazy else "",
    )


@register.filter
def plain_text(text):
    """Text from a plain field: paragraphs, and links for addresses and phone numbers."""
    parts = [p.strip() for p in text.replace("\r\n", "\n").split("\n\n") if p.strip()]
    html = []
    for part in parts:
        linked = phone_links(part) if PHONE.search(part) else urlize(part, autoescape=True)
        html.append(f"<p>{linked.replace(chr(10), '<br>')}</p>")
    return mark_safe("".join(html))


@register.inclusion_tag("pages/_section.html")
def section_pages(section):
    """The pages at the top of a section, for its overview."""
    return {"rows": public_rows(Page.objects.filter(section=section, parent=None))}


def public_rows(queryset):
    """Title, text and address as published. The draft may already say something else."""
    pages = list(queryset.public().order_by("position", "path"))
    versions = PageVersion.objects.in_bulk([p.live_id for p in pages])
    rows = [{"position": p.position, "url": p.path, **versions[p.live_id].content} for p in pages]
    for row in rows:
        row["name"] = row["menu_title"] or row["title"]
    return sorted(rows, key=lambda r: (r["position"], r["name"].lower()))


@register.filter
def is_media(value):
    return isinstance(value, Media)


@register.simple_tag
def providers_in_use():
    """Other providers whose content is embedded on a page that is public today."""
    pages = Page.objects.public().filter(versions__content__blocks__contains=[{"type": "embed"}]).distinct()
    versions = PageVersion.objects.filter(pk__in=[p.live_id for p in pages])
    blocks = [b for v in versions for b in v.content["blocks"] if b["type"] == "embed"]
    found = {b["data"]["embed"].provider for b in render_list(blocks) if b["data"]["is_on"]}
    return [p for p in PROVIDERS.values() if p in found]
