import time
from datetime import UTC, date, datetime

from django.conf import settings
from django.contrib.auth.views import redirect_to_login
from django.core import signing
from django.core.exceptions import PermissionDenied
from django.core.files.storage import default_storage
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, render
from django.utils.cache import patch_cache_control
from django.utils.text import slugify
from django.views.decorators.clickjacking import xframe_options_sameorigin

from apps.accounts.middleware import require_verified_staff_response
from apps.core.middleware import csp
from apps.core.personal_data import keep_out_of_archives
from apps.directory.models import Department

from .blocks import frame_sources, render_list
from .models import PREFIX, Media, Page, PageVersion
from .templatetags.pages import public_rows

SHARE_SALT = "pages.share"
SHARE_SECONDS = 7 * 24 * 60 * 60
NAV_PATHS = {Page.Section.LIVING: "/leben/", Page.Section.ADMINISTRATION: "/verwaltung/"}


def render_page(request, page, content, **extra):
    """One template for the public page and every preview, so that they cannot differ."""
    names = {row["url"]: row for row in public_rows(Page.objects.filter(pk__in=[a.pk for a in page.ancestors()]))}
    crumbs = [names[a.path] for a in page.ancestors() if a.path in names]
    blocks = render_list(content["blocks"])
    frames = frame_sources(blocks)
    context = {
        "page": content,
        "section": page.section,
        "crumbs": crumbs,
        "blocks": blocks,
        "has_frames": bool(frames),
        "department": Department.objects.filter(pk=content["department"]).first(),
        "reviewed_on": date.fromisoformat(content["reviewed_on"]) if content["reviewed_on"] else None,
        "children": public_rows(page.children.all()),
        "nav_path": NAV_PATHS.get(page.section, ""),
        **extra,
    }
    response = render(request, "pages/page.html", context)
    response["Content-Security-Policy"] = csp(frames, "'self'" if extra.get("in_frame") else "'none'")
    if any(b["key"] == "embed" for b in blocks):
        # Without this, browsers may look up the hosts of ordinary links in advance.
        response["X-DNS-Prefetch-Control"] = "off"
    return response


def page(request, path):
    obj = get_object_or_404(Page.objects.public(), path=f"{PREFIX}{path}/")
    version = PageVersion.objects.get(pk=obj.live_id)
    return keep_out_of_archives(render_page(request, obj, version.content), version.personal_data == "yes")


# Previews


def share_token(page):
    return signing.dumps([page.pk, int(time.time())], salt=SHARE_SALT)


def _private(response):
    patch_cache_control(response, private=True, no_store=True)
    response["X-Robots-Tag"] = "noindex, nofollow"
    return response


def _current_or_404(pk):
    return get_object_or_404(Page.objects.not_expired(), pk=pk)


@xframe_options_sameorigin
def preview(request, pk):
    """The draft, or an older version, for staff. Shown inside a frame in the admin."""
    user = request.user
    if not (user.is_active and user.is_staff):
        if user.is_authenticated or not settings.ADMIN_ENABLED:
            raise PermissionDenied
        return redirect_to_login(request.get_full_path(), "admin:login")
    # Outside /admin/, so the second factor has to be asked for here.
    if guard := require_verified_staff_response(request, require_login=True):
        return guard
    if not (user.has_perm("pages.view_page") or user.has_perm("pages.change_page")):
        raise PermissionDenied
    obj, content = _current_or_404(pk), None
    if request.GET.get("version", "").isdigit():
        content = get_object_or_404(PageVersion.objects.not_expired(), page=obj, pk=request.GET["version"]).content
    return _private(render_page(request, obj, content or obj.content, in_frame=True))


def shared(request, token):
    """The draft for people without an account. The link carries its own end."""
    try:
        pk, sent = signing.loads(token, salt=SHARE_SALT, max_age=SHARE_SECONDS)
    except signing.SignatureExpired:
        return _private(render(request, "pages/link_expired.html", status=410))
    except signing.BadSignature as error:
        raise Http404 from error
    obj = _current_or_404(pk)
    response = _private(
        render_page(request, obj, obj.content, shared_until=datetime.fromtimestamp(sent + SHARE_SECONDS, UTC))
    )
    # Otherwise links on the page would hand the address of the draft to other websites.
    response["Referrer-Policy"] = "no-referrer"
    return response


# Files

FILE_CSP = "default-src 'none'; object-src 'self'; frame-ancestors 'none'"


def media_file(request, token, name):
    """The type comes from our own check at upload, never from the name, and nothing in a file can run."""
    return file_response(get_object_or_404(Media.objects.not_expired(), token=token), name)


def file_response(media, name):
    if name not in media.file_names() or not default_storage.exists(media.path(name)):
        raise Http404
    kind, ending = ("image/webp", "webp") if media.is_image else ("application/pdf", "pdf")
    response = FileResponse(
        default_storage.open(media.path(name)),
        content_type=kind,
        filename=f"{slugify(media.title) or 'datei'}.{ending}",
    )
    response["X-Content-Type-Options"] = "nosniff"
    response["Content-Security-Policy"] = f"{FILE_CSP}; sandbox" if media.is_image else FILE_CSP
    if media.personal_data != "no":
        # A copy in somebody else's cache would outlive the date.
        patch_cache_control(response, private=True, no_store=True)
    else:
        patch_cache_control(response, public=True, max_age=86400)
    return response
