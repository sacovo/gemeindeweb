"""What AI assistants may ask about the municipality itself."""

from django.urls import reverse

from apps.mcp.tools import READ_ONLY_ANNOTATIONS, envelope, render_result


def tool_opening_hours(request, site, args):
    status = site.opening_status()
    hours = [
        {
            "weekday": h.get_weekday_display(),
            "opens": h.opens.strftime("%H:%M"),
            "closes": h.closes.strftime("%H:%M"),
        }
        for h in (site.hours.all() if site.pk else [])
    ]
    data = {
        "open_now": status["open"],
        "status_text": status["text"],
        "hours": hours,
        "address": f"{site.address}, {site.city}".strip(", "),
        "phone": site.phone,
        "email": site.email,
    }
    if site.emergency_message:
        data["emergency_message"] = site.emergency_message
    body = envelope(request, site, data, url_path=reverse("home"))
    return render_result(body, f"Schalter: {status['text']}")


TOOLS = [
    {
        "name": "opening_hours",
        "position": 100,
        "title": "Get opening hours and contact",
        "description": (
            "Return whether the municipal counter is open right now, weekly opening hours, and contact info."
        ),
        "german_summary": "Zeigt, ob der Schalter jetzt offen ist, sowie Öffnungszeiten und Kontakt.",
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
        },
        "annotations": READ_ONLY_ANNOTATIONS,
        "handler": tool_opening_hours,
    },
]
