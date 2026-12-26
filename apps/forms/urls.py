from django.urls import path

from . import views

urlpatterns = [
    path("<slug:slug>/", views.form, name="form"),
    path("<slug:slug>/gesendet/<str:token>/", views.form_done, name="form_done"),
]
