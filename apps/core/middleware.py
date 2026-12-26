import base64
import binascii
import hmac

from django.conf import settings
from django.http import HttpResponse, HttpResponsePermanentRedirect

from .models import LegacyRedirect, SiteConfig

CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self'; font-src 'self'; img-src 'self' data:; "
    "connect-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'; manifest-src 'self'"
)


def csp(frames=(), ancestors="'none'"):
    """The policy of a page that may load frames from these hosts, or be shown in a frame itself."""
    policy = CSP.replace("frame-ancestors 'none'", f"frame-ancestors {ancestors}")
    return f"{policy}; frame-src {' '.join(frames)}" if frames else policy


class SitePasswordMiddleware:
    """Keeps a prototype private: HTTP basic auth with any user name."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if settings.SITE_PASSWORD and not self.allowed(request):
            return HttpResponse(
                "Passwort nötig",
                status=401,
                content_type="text/plain; charset=utf-8",
                headers={"WWW-Authenticate": 'Basic realm="Prototyp", charset="UTF-8"'},
            )
        return self.get_response(request)

    @staticmethod
    def allowed(request):
        scheme, _, value = request.headers.get("Authorization", "").partition(" ")
        if scheme.lower() != "basic":
            return False
        try:
            password = base64.b64decode(value).partition(b":")[2]
        except (binascii.Error, ValueError):
            return False
        return hmac.compare_digest(password, settings.SITE_PASSWORD.encode())


class PublicHeadersMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        if not request.path.startswith("/admin/"):
            response.headers.setdefault("Content-Security-Policy", CSP)
            response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        if not request.path.startswith("/static/") and SiteConfig.load().is_prototype:
            response.headers["X-Robots-Tag"] = "noindex, nofollow"
        return response


class LegacyRedirectMiddleware:
    """Old addresses keep working. Only consulted when a page was not found."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        if response.status_code == 404:
            target = LegacyRedirect.objects.filter(old_path=request.path.rstrip("/") or "/").first()
            if target:
                return HttpResponsePermanentRedirect(target.new_path)
        return response
