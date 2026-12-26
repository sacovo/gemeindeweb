from django.urls import path

from . import views

urlpatterns = [
    path("", views.index, name="services"),
    path("thema/<slug:slug>/", views.topic, name="topic"),
    path("<slug:slug>/", views.detail, name="service"),
]
