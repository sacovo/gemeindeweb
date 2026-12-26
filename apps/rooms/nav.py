from django.urls import reverse

from apps.core.admin_nav import _has_any_model_perm
from apps.core.modules import is_enabled

from .effects import open_requests


def _staff(request):
    return request.user.is_authenticated and request.user.is_staff and is_enabled("rooms")


def can_view_requests(request):
    return _staff(request) and request.user.has_perm("rooms.view_roomrequest")


def can_view_bookings(request):
    return _staff(request) and request.user.has_perm("rooms.view_booking")


def can_view_rooms(request):
    return _staff(request) and _has_any_model_perm(request, "rooms", "space", "building", "usergroup")


def can_view_settings(request):
    return _staff(request) and _has_any_model_perm(request, "rooms", "roomsettings")


def can_view_area(request):
    return can_view_requests(request) or can_view_bookings(request) or can_view_rooms(request)


def entry_link(request):
    if can_view_requests(request):
        return reverse("admin:rooms_roomrequest_changelist")
    return reverse("admin:rooms_plan" if can_view_bookings(request) else "admin:rooms_space_changelist")


def is_active(request):
    return request.path.startswith("/admin/rooms/")


def badge(request):
    return str(open_requests() or "") if can_view_requests(request) else ""
