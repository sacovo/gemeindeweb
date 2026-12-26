from django.urls import path

from . import views

urlpatterns = [
    path("", views.index, name="notices"),
    path("<int:pk>/", views.detail, name="notice"),
]
