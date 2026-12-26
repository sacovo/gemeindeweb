from django.urls import path

from . import views

urlpatterns = [
    path("", views.start, name="permits"),
    path("beginnen/<slug:what>/", views.begin, name="permit_begin"),
    path("vorbereitet/<str:token>/", views.prepared, name="permit_prepared"),
    path("d/<str:token>/", views.overview, name="permit"),
    path("d/<str:token>/link/", views.renew, name="permit_renew"),
    path("d/<str:token>/loeschen/", views.discard, name="permit_discard"),
    path("d/<str:token>/dossier.pdf", views.document, name="permit_pdf"),
    path("d/<str:token>/datei/", views.upload, name="permit_upload"),
    path("d/<str:token>/datei/beginnen/", views.upload_begin, name="permit_upload_begin"),
    path("d/<str:token>/datei/<uuid:pk>/", views.file, name="permit_file"),
    path("d/<str:token>/datei/<uuid:pk>/entfernen/", views.file_remove, name="permit_file_remove"),
    path("d/<str:token>/datei/<uuid:pk>/<int:index>/", views.upload_part, name="permit_upload_part"),
    path("d/<str:token>/nachreichen/", views.supplement, name="permit_supplement"),
    path("d/<str:token>/<slug:name>/", views.step, name="permit_step"),
]
