from django.urls import path

from . import views

urlpatterns = [
    path("", views.home, name="home"),
    path("leben/", views.living, name="living"),
    path("theme.css", views.theme, name="theme"),
    path("robots.txt", views.robots, name="robots"),
    path("barrierefreiheit/", views.static_page, {"page": "accessibility"}, name="accessibility"),
    path("datenschutz/", views.static_page, {"page": "privacy"}, name="privacy"),
    path("prototyp/", views.static_page, {"page": "about"}, name="about"),
]
