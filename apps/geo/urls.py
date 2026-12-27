from django.urls import path

from . import views

urlpatterns = [
    path("", views.search_page, name="parcel"),
    path("adressen/", views.suggestions, name="address_suggestions"),
    path("auszug/<str:token>/", views.detail, name="parcel_detail"),
    path("plan/<str:token>/", views.map_image, name="parcel_map"),
    path("karte/<int:level>/<int:column>/<int:row>/", views.map_view, name="map_view"),
]
