from django.urls import path

from . import views

urlpatterns = [
    path("seiten/<path:path>/", views.page, name="page"),
    path("dateien/<slug:token>/<str:name>", views.media_file, name="media_file"),
    path("vorschau/entwurf/<int:pk>/", views.preview, name="page_preview"),
    path("vorschau/<str:token>/", views.shared, name="page_shared"),
]
