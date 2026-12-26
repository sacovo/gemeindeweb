def can_read_calendar(request):
    return request.user.is_active and request.user.is_staff and request.user.has_perm("waste.change_schedule")


def is_superuser(request):
    return request.user.is_active and request.user.is_staff and request.user.is_superuser
