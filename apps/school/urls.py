from django.urls import path

from . import views

urlpatterns = [
    path("", views.index, name="school"),
    path("<slug:slug>/schulferien.ics", views.calendar, name="school_calendar"),
]
