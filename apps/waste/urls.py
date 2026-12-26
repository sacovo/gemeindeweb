from django.urls import path

from . import views

urlpatterns = [
    path("", views.index, name="waste"),
    path("kalender.ics", views.calendar, name="waste_calendar"),
    path("<slug:slug>/", views.detail, name="waste_type"),
]
