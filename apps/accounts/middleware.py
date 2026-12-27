import time
from urllib.parse import urlencode

from django.conf import settings
from django.contrib.auth import logout
from django.http import HttpResponse, HttpResponseRedirect

from .models import AccountSecurity
from .services import get_confirmed_totp_device

LOGIN_AT_SESSION_KEY = "accounts_login_at"
RECOVERY_SESSION_KEY = "accounts_recovery_codes_once"
RECOVERY_CREATED_AT_KEY = "accounts_recovery_codes_at"
RECOVERY_SESSION_MAX_AGE = 600

ALLOWLIST_PATHS = {
    "/admin/login/",
    "/admin/logout/",
    "/admin/2fa/setup/",
    "/admin/2fa/verify/",
    "/admin/2fa/recovery/",
}


def _is_htmx(request):
    return request.headers.get("HX-Request") == "true" or bool(getattr(request, "htmx", False))


def _redirect_or_htmx(request, target, status=403):
    if _is_htmx(request):
        return HttpResponse(status=status, headers={"HX-Redirect": target})
    return HttpResponseRedirect(target)


def purge_expired_recovery_codes(session, now=None):
    """Drop unviewed plaintext recovery codes from the session after 10 minutes."""
    if RECOVERY_SESSION_KEY not in session:
        return
    created_at = session.get(RECOVERY_CREATED_AT_KEY)
    current = time.time() if now is None else now
    if not isinstance(created_at, (int, float)) or (current - created_at) > RECOVERY_SESSION_MAX_AGE:
        session.pop(RECOVERY_SESSION_KEY, None)
        session.pop(RECOVERY_CREATED_AT_KEY, None)
        session.pop("accounts_recovery_next", None)


def require_verified_staff_response(request, *, require_login=False):
    """Return a redirect/403 response if the request lacks valid session epoch or 2FA."""
    login_url = settings.LOGIN_URL
    next_query = urlencode({"next": request.get_full_path()})

    if not request.user.is_authenticated or not request.user.is_staff:
        if require_login:
            return _redirect_or_htmx(request, f"{login_url}?{next_query}")
        return None

    security = AccountSecurity.objects.filter(user_id=request.user.pk).first()
    session_epoch = request.session.get("accounts_epoch")
    is_ended = security is not None and session_epoch is not None and session_epoch != security.session_epoch
    # Django counts from the last change to a session, so working would prolong it. Without a time it is an old one.
    is_expired = time.time() - request.session.get(LOGIN_AT_SESSION_KEY, 0) > settings.SESSION_COOKIE_AGE
    if is_ended or is_expired:
        logout(request)
        target = f"{login_url}?{next_query}" if require_login else login_url
        return _redirect_or_htmx(request, target)

    if settings.ADMIN_REQUIRE_2FA:
        if not require_login and request.path_info in ALLOWLIST_PATHS:
            return None
        device = get_confirmed_totp_device(request.user)
        is_verified = callable(getattr(request.user, "is_verified", None)) and request.user.is_verified()
        if not (device and is_verified):
            base = "/admin/2fa/verify/" if device else "/admin/2fa/setup/"
            return _redirect_or_htmx(request, f"{base}?{next_query}")

    return None


class Admin2FAMiddleware:
    """Enforce session revocation and mandatory TOTP on every /admin/ endpoint."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if RECOVERY_SESSION_KEY in request.session:
            purge_expired_recovery_codes(request.session)

        # Not request.path: that also holds a prefix which the server, or a header it trusts, puts in front.
        if request.path_info.startswith("/admin/") and request.user.is_authenticated:
            guard = require_verified_staff_response(request, require_login=False)
            if guard is not None:
                return guard

        return self.get_response(request)
