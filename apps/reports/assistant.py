"""What assistants may know: category, street, state and the clerk's answer. Never the text of a resident."""

from django.urls import reverse

from apps.mcp.tools import READ_ONLY_ANNOTATIONS, abs_url, envelope, render_result

from .models import Category, Report

NOTE = (
    "Reports are published before anybody checked them. In an emergency call 117, 118, 144 or 112. "
    "Reporting is only possible on the website, by a person."
)


def tool_list_damage_reports(request, site, args):
    reports = [
        {
            "category": str(r.category),
            "street": r.street,
            "status": r.get_status_display(),
            "is_open": r.is_open,
            "reported_on": r.created_at.date().isoformat(),
            "answer": r.answer,
            "url": abs_url(request, r.public_path()),
        }
        for r in Report.objects.public().select_related("category")[:50]
    ]
    categories = [{"name": c.name, "examples": c.help_text} for c in Category.objects.filter(is_active=True)]
    payload = {"reports": reports, "categories": categories, "note": NOTE}
    payload["report_url"] = abs_url(request, reverse("report_new"))
    return render_result(envelope(request, site, payload, url_path=reverse("reports")), f"{len(reports)} Meldungen.")


TOOLS = [
    {
        "name": "list_damage_reports",
        "position": 170,
        "title": "Reported damage to public infrastructure",
        "description": (
            "List what residents reported (street lamps, potholes, litter) with category, street and status, and the "
            "address of the form. Texts and names of residents are never included."
        ),
        "german_summary": "Zeigt gemeldete Schäden mit Kategorie, Strasse und Stand. Nie, wer was geschrieben hat.",
        "requires_module": "reports",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "annotations": READ_ONLY_ANNOTATIONS,
        "handler": tool_list_damage_reports,
    },
]
