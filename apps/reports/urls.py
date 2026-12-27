from django.urls import path

from . import views

urlpatterns = [
    path("", views.index, name="reports"),
    path("neu/", views.new, name="report_new"),
    path("meldung/<int:pk>/", views.detail, name="report"),
    path("meldung/<int:pk>/gesehen/", views.also_seen, name="report_seen"),
    path("meldung/<int:pk>/foto/<int:photo>/<str:size>/", views.photo, name="report_photo"),
    path("stand/<str:token>/", views.status, name="report_status"),
    path("stand/<str:token>/foto/<int:photo>/<str:size>/", views.own_photo, name="report_own_photo"),
    path("stand/<str:token>/zurueckziehen/", views.withdraw, name="report_withdraw"),
]
