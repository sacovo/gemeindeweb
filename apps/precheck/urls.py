from django.urls import path

from . import views

urlpatterns = [
    path("", views.index, name="precheck"),
    # The same encrypted token as for the page of a parcel. It says nothing and ends after a day.
    path("grundstueck/<str:token>/", views.index, name="precheck_parcel"),
]
