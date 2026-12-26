from django.urls import path

from . import views

urlpatterns = [
    path("", views.index, name="rooms"),
    path("anfrage/<str:token>/", views.request_page, name="room_request"),
    path("anfrage/<str:token>/antworten/", views.request_answer, name="room_request_answer"),
    path("anfrage/<str:token>/vorschlag/", views.request_offer, name="room_request_offer"),
    path("anfrage/<str:token>/zurueckziehen/", views.request_withdraw, name="room_request_withdraw"),
    path("hauswart/<str:token>/", views.caretaker, name="rooms_caretaker"),
    path("hauswart/<str:token>/termine.ics", views.caretaker_calendar, name="rooms_caretaker_calendar"),
    path("<slug:slug>/", views.room, name="room"),
    path("<slug:slug>/anfragen/", views.request_room, name="room_ask"),
    path("<slug:slug>/belegung.ics", views.room_calendar, name="room_calendar"),
]
