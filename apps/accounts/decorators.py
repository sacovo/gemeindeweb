from functools import wraps

from .middleware import require_verified_staff_response


def staff_verified_required(view_func):
    """Require an authenticated staff member with a verified second factor. For staff pages outside /admin/."""

    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        guard = require_verified_staff_response(request, require_login=True)
        if guard is not None:
            return guard
        return view_func(request, *args, **kwargs)

    return wrapper
