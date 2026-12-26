from django.urls import path

from . import views

urlpatterns = [
    path("mcp", views.mcp_endpoint, name="mcp_endpoint"),
    path("ki-zugang/", views.info, name="mcp_info"),
]
