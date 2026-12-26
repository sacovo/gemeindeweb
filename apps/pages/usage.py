"""Where a file is used: in drafts, in what is or will be public, and in council business."""

from django.urls import reverse

from apps.politics.models import BusinessDocument

from .blocks import media_ids
from .models import Page


def _pages():
    """(page, ids in the draft, ids in published versions that are or can still become public)"""
    for page in Page.objects.prefetch_related("versions"):
        live = page.live_version()
        shown = [v for v in (live, page.next_version()) if v]
        yield page, media_ids(page.blocks), set().union(*(media_ids(v.content["blocks"]) for v in shown))


def usage_map():
    """{media id: [{"object", "title", "note", "url"}]}, for lists."""
    found = {}
    for page, draft, public in _pages():
        for pk in draft | public:
            note = "Entwurf und öffentlich" if pk in draft & public else "öffentlich" if pk in public else "Entwurf"
            url = reverse("admin:pages_page_change", args=[page.pk])
            found.setdefault(pk, []).append({"object": page, "title": page.title, "note": note, "url": url})
    for document in BusinessDocument.objects.exclude(file=None).select_related("business"):
        url = reverse("admin:politics_business_change", args=[document.business_id])
        title = f"{document.business}: {document.title}"
        found.setdefault(document.file_id, []).append(
            {"object": document, "title": title, "note": "Politik", "url": url}
        )
    return found


def usage_of(media):
    return usage_map().get(media.pk, [])


def pages_with_gone_files():
    """Pages that still refer to a deleted file. Visitors see the page without it."""
    from .models import Media

    existing = set(Media.objects.not_expired().values_list("pk", flat=True))
    result = []
    for page, draft, public in _pages():
        gone = (draft | public) - existing
        if gone:
            result.append({"page": page, "count": len(gone), "url": reverse("admin:pages_page_change", args=[page.pk])})
    return result
