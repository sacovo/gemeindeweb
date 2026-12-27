"""Optional parts of the website. Each commune switches on what it needs.

A new one gets an entry in MODULES. Protect its views with module_required, link to them only inside
`{% if "key" in modules %}`, and include `_example_place.html` on pages that show data from outside: the demo uses real
data of another commune, and nobody may take it for that commune's website. What else an app can bring along is in
registration.py.
"""

from functools import wraps

from django.http import Http404

MODULES = {
    "votes": ("Abstimmungsresultate", "Holt eidgenössische und kantonale Resultate der Gemeinde automatisch."),
    "parcel": ("Was gilt für mein Grundstück?", "Zeigt Zonen, Schutzgebiete und Naturgefahren aus amtlichen Quellen."),
    "permits": ("Baugesuche online vorbereiten", "Voranfragen und Baugesuche mit Unterlagen, Prüfung und PDF."),
    "view3d": ("3D-Ansicht", "Zeigt die Gemeinde mit Gelände und Gebäuden, dazu historische Karten."),
    "rooms": ("Räume und Hallen", "Zeigt, wann Räume frei sind, nimmt Anfragen an und verwaltet Reservationen."),
    "school": ("Schulferien", "Ferien, Feiertage und schulfreie Tage für Eltern, auch als Kalender zum Abonnieren."),
    "reports": ("Schaden melden", "Nimmt Meldungen zu Strassen, Lampen oder Spielplätzen an und zeigt ihren Stand."),
    "assistants": (
        "Zugang für KI-Assistenten",
        "Öffentlicher Lesezugang für KI-Assistenten über das MCP-Protokoll (/mcp).",
    ),
}
BFS_MODULES = {"votes", "parcel", "view3d", "reports"}


def is_enabled(key):
    from .models import SiteConfig

    return key in SiteConfig.load().modules


def module_required(key):
    """The page does not exist as long as the module is off."""

    def decorator(view):
        @wraps(view)
        def wrapper(request, *args, **kwargs):
            if not is_enabled(key):
                raise Http404
            return view(request, *args, **kwargs)

        return wrapper

    return decorator
