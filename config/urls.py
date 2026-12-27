from django.conf import settings
from django.contrib import admin
from django.urls import include, path

from apps.view3d.landing import valley

urlpatterns = [
    path("", include("apps.core.urls")),
    path("leben/3d/", include("apps.view3d.urls")),
    path("tal/", valley, name="valley"),
    path("suche/", include("apps.search.urls")),
    path("dienstleistungen/", include("apps.services.urls")),
    path("entsorgung/", include("apps.waste.urls")),
    path("politik/abstimmungen/", include("apps.votes.urls")),
    path("politik/", include("apps.politics.urls")),
    path("mitteilungen/ausgaben/", include("apps.publications.urls")),
    path("mitteilungen/", include("apps.notices.urls")),
    path("verwaltung/", include("apps.directory.urls")),
    path("formulare/", include("apps.forms.urls")),
    path("grundstueck/", include("apps.geo.urls")),
    path("baugesuch/vorpruefung/", include("apps.precheck.urls")),
    path("baugesuch/", include("apps.permits.urls")),
    path("raeume/", include("apps.rooms.urls")),
    path("schaden-melden/", include("apps.reports.urls")),
    path("schulferien/", include("apps.school.urls")),
    path("", include("apps.news.urls")),
    path("", include("apps.mcp.urls")),
    path("", include("apps.pages.urls")),
]
if settings.ADMIN_ENABLED:
    urlpatterns.insert(0, path("admin/", admin.site.urls))
    urlpatterns.insert(0, path("admin/", include("apps.accounts.urls")))
