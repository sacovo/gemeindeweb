"""Pages for AI assistants: the published version, and only if it holds no personal data."""

from django.urls import reverse

from apps.directory.models import Department
from apps.mcp.tools import (
    READ_ONLY_ANNOTATIONS,
    ToolInputError,
    abs_url,
    department_facts,
    envelope,
    int_arg,
    plain_text,
    render_result,
    str_arg,
)

from .blocks import text_of
from .models import PREFIX, Page, PageVersion


def _live_page_version(page):
    if not getattr(page, "live_id", None):
        return None
    return PageVersion.objects.filter(pk=page.live_id).filter(personal_data="no").first()


def tool_list_pages(request, site, args):
    section = str_arg(args, "section", max_length=20)
    limit = int_arg(args, "limit", 20, min_value=1, max_value=30)
    qs = Page.objects.public().filter(personal_data="no").in_tree_order()
    if section:
        valid = {k for k, _ in Page.Section.choices}
        if section not in valid:
            raise ToolInputError(f"Unknown section '{section}'. Valid values: {', '.join(sorted(valid))}.")
        qs = qs.filter(section=section)
    pages = []
    for page in qs:
        version = _live_page_version(page)
        if not version:
            continue
        pages.append(
            {
                "title": version.content.get("title", page.title),
                "summary": version.content.get("summary", ""),
                "section": page.get_section_display(),
                "path": page.path,
                "reviewed_on": version.content.get("reviewed_on"),
                "url": abs_url(request, page.get_absolute_url()),
            }
        )
        if len(pages) >= limit:
            break
    body = envelope(request, site, {"pages": pages}, url_path=reverse("living"))
    return render_result(body, f"{len(pages)} veröffentlichte Seiten gefunden.")


def tool_get_page(request, site, args):
    raw_path = str_arg(args, "path", max_length=260)
    slug = str_arg(args, "slug", max_length=80)
    if not raw_path and not slug:
        raise ToolInputError("Provide either 'path' or 'slug'.")
    qs = Page.objects.public().filter(personal_data="no")
    page = None
    if raw_path:
        normalized = "/" + raw_path.strip("/") + "/"
        if not normalized.startswith(PREFIX):
            normalized = f"{PREFIX}{raw_path.strip('/')}/"
        page = qs.filter(path=normalized).first()
    elif slug:
        page = qs.filter(slug=slug).first()
    if page is None:
        raise ToolInputError("No published page found without personal data for the given path or slug.")
    version = _live_page_version(page)
    if not version:
        raise ToolInputError("No published page version available without personal data.")

    content = version.content
    dept = Department.objects.filter(pk=content.get("department")).first() if content.get("department") else None
    reviewed = content.get("reviewed_on")
    data = {
        "title": content.get("title", page.title),
        "summary": content.get("summary", ""),
        "text": plain_text(text_of(content.get("blocks", [])), max_length=4000),
        "section": page.get_section_display(),
        "path": page.path,
        "reviewed_on": reviewed,
        "department": department_facts(request, dept),
        "url": abs_url(request, page.get_absolute_url()),
    }
    body = envelope(request, site, {"page": data}, url_path=page.get_absolute_url(), data_date=reviewed)
    return render_result(body, f"Seite: {data['title']}")


def _page_hit(pk):
    page = Page.objects.public().filter(personal_data="no").filter(pk=pk).first()
    version = _live_page_version(page) if page else None
    return version and {
        "title": version.content.get("title", page.title),
        "summary": version.content.get("summary", ""),
        "date": version.content.get("reviewed_on"),
        "url": page.get_absolute_url(),
    }


TOOLS = [
    {
        "name": "list_pages",
        "position": 110,
        "title": "List published information pages",
        "description": "List published CMS information pages without personal data.",
        "german_summary": "Listet veröffentlichte Informationsseiten ohne Personendaten.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "section": {"type": "string", "description": "Optional section: leben, verwaltung, ohne."},
                "limit": {"type": "integer", "minimum": 1, "maximum": 30, "default": 20},
            },
            "additionalProperties": False,
        },
        "annotations": READ_ONLY_ANNOTATIONS,
        "handler": tool_list_pages,
    },
    {
        "name": "get_page",
        "position": 120,
        "title": "Get published information page",
        "description": "Fetch the live published version of a CMS information page (without personal data).",
        "german_summary": "Gibt die veröffentlichte Version einer Informationsseite ohne Personendaten zurück.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Page path (e.g. '/seiten/portraet/')."},
                "slug": {"type": "string", "description": "Page slug (e.g. 'portraet')."},
            },
            "additionalProperties": False,
        },
        "annotations": READ_ONLY_ANNOTATIONS,
        "handler": tool_get_page,
    },
]
SEARCH_HITS = {"pages.page": _page_hit}
