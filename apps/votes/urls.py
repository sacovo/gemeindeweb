from django.urls import path

from . import views

urlpatterns = [
    path("", views.index, name="votes"),
    path("kalender.ics", views.calendar, name="votes_calendar"),
    path("<str:vote_date>/", views.day_detail, name="votes_day"),
    path("<str:vote_date>/<slug:slug>/", views.proposal_detail, name="votes_proposal"),
]
