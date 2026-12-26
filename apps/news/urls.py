from django.urls import path

from . import views

urlpatterns = [
    path("aktuelles/", views.articles, name="articles"),
    path("aktuelles/<int:pk>/", views.article, name="article"),
    path("veranstaltungen/", views.events, name="events"),
    path("veranstaltungen/<int:pk>/", views.event, name="event"),
]
