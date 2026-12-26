from apps.core.modules import is_enabled


def can_view_places(request):
    """The entry only appears where the module is in use."""
    user = request.user
    return user.is_staff and user.has_perm("view3d.view_place") and is_enabled("view3d")
