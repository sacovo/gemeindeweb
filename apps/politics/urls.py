from django.urls import path

from . import views

urlpatterns = [
    path("", views.index, name="politics"),
    path("kalender.ics", views.calendar, name="politics_calendar"),
    path("sitzungen/<int:pk>/", views.session, name="session"),
    path("geschaefte/", views.business_list, name="business_list"),
    path("geschaefte/<str:number>/", views.business, name="business"),
]
