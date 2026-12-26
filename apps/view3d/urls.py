from django.urls import path, re_path

from . import views

urlpatterns = [
    path("", views.page, name="view3d"),
    re_path(
        r"^daten/(?P<number>\d{1,4})/(?P<version>\d{4}-\d\d-\d\d)/(?P<name>[a-z0-9.-]+)$",
        views.file,
        name="view3d_file",
    ),
]
