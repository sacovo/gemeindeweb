from django.urls import path

from . import views

urlpatterns = [
    path("", views.index, name="departments"),
    path("<slug:slug>/", views.detail, name="department"),
]
