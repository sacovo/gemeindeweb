from django.contrib import admin
from django.urls import include, path

urlpatterns = [
    path("admin/", admin.site.urls),
    path("", include("apps.core.urls")),
    path("suche/", include("apps.search.urls")),
    path("dienstleistungen/", include("apps.services.urls")),
    path("entsorgung/", include("apps.waste.urls")),
    path("politik/", include("apps.politics.urls")),
    path("mitteilungen/", include("apps.notices.urls")),
    path("verwaltung/", include("apps.directory.urls")),
    path("", include("apps.news.urls")),
]
