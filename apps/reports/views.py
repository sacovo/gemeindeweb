import logging
import time
from functools import wraps

from django.core import signing
from django.core.exceptions import ObjectDoesNotExist
from django.core.paginator import Paginator
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.cache import add_never_cache_headers
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from apps.core.modules import module_required
from apps.forms import crypto, spam, uploads
from apps.geo import maps
from apps.geo.links import address_search
from apps.rooms.models import hashed

from . import photos, services
from .forms import DetailsForm, Place
from .models import Category, Report, ReportSettings

logger = logging.getLogger(__name__)
HONEYPOT = "webseite"
REPORTS_PER_HOUR, STEPS_PER_HOUR, PHOTOS_PER_HOUR = 10, 300, 60
ON_PAGE = 20
DEMO_SALT = "reports.demo"
DEMO_TOKEN = "demo-"


def base(**extra):
    conf = ReportSettings.load()
    return {"conf": conf, "department": conf.department, "demo": services.is_demo(), "honeypot": HONEYPOT, **extra}


# What everybody sees


@module_required("reports")
@require_GET
def index(request):
    """The latest reports, numbered, and the same numbers on the map."""
    state = request.GET.get("stand", "")
    rows = Report.objects.public().select_related("category")
    if state == "offen":
        rows = rows.filter(status__in=Report.OPEN)
    elif state == "erledigt":
        rows = rows.exclude(status__in=Report.OPEN)
    else:
        state = ""
    page = Paginator(rows, ON_PAGE).get_page(request.GET.get("seite"))
    reports, area = list(page), maps.Area.load()
    pins, view = [], None
    for number, report in enumerate(reports, page.start_index()):
        report.number = number
    if area:
        view = area.read(request.GET.get("ansicht"))
        pins = _pins(view, reports)
    context = base(page=page, reports=reports, state=state, area=area, view=view, pins=pins)
    context["around"] = area.around(view) if area else None
    return render(request, "reports/index.html", context)


def _pins(view, reports):
    """From north to south, so that a pin in front covers the one behind it."""
    found = [(r, view.pixel(*r.public_point)) for r in reports if r.is_on_map]
    return sorted(((r, *place) for r, place in found if place), key=lambda row: row[2])


def _map_of(report, exact=False):
    """Exact only behind the private link."""
    area = maps.Area.load()
    if not area or not report.is_on_map:
        return {}
    point = (report.east, report.north) if exact else report.public_point
    view = area.view_at(1, *point)
    return {"view": view, "pin": view.pixel(*point), "area": area}


def _public(pk):
    return get_object_or_404(Report.objects.public().select_related("category__department"), pk=pk)


@module_required("reports")
@never_cache
@require_GET
def detail(request, pk):
    report = _public(pk)
    context = base(report=report, photos=report.photos.filter(is_public=True).only("pk"), **_map_of(report))
    context["department"] = report.category.office
    context["thanks"] = request.GET.get("danke") == "1"
    return render(request, "reports/detail.html", context)


@csrf_exempt
@module_required("reports")
@require_POST
def also_seen(request, pk):
    """Counts, and keeps nothing about who it was. One per report, hour and internet connection."""
    report = _public(pk)
    if not services.is_demo() and report.is_open and not spam.limited(request, f"report-seen-{pk}", 1):
        services.also_seen(report)
    return redirect(f"{report.public_path()}?danke=1")


def photo_response(row, size):
    """Only our own small copies leave the database, and no cache may keep them longer than we do."""
    if row is None or size not in ("klein", "gross"):
        raise Http404
    content = crypto.decrypt(row.small_encrypted if size == "klein" else row.large_encrypted)
    response = HttpResponse(content, content_type="image/webp")
    response["X-Content-Type-Options"] = "nosniff"
    response["Content-Security-Policy"] = "default-src 'none'; frame-ancestors 'none'; sandbox"
    response["Cache-Control"] = "private, no-store"
    response["X-Robots-Tag"] = "noindex, noarchive"
    return response


@module_required("reports")
@require_GET
def photo(request, pk, photo, size):
    try:
        return photo_response(_public(pk).photos.filter(pk=photo, is_public=True).first(), size)
    except crypto.Unreadable as error:
        raise Http404 from error


# Reporting


def private(view):
    """What people type, and links that work as a key: not for caches, search engines or other websites.

    Nobody is logged in here, so there is nothing a CSRF token could protect. A visitor who blocks cookies would only
    lose the input.
    """

    @csrf_exempt
    @sensitive_post_parameters()
    @module_required("reports")
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        try:
            response = view(request, *args, **kwargs)
        except ObjectDoesNotExist:
            response = render(request, "reports/gone.html", base(), status=410)
        except crypto.Unreadable:
            logger.error("A report cannot be read. Check FORMS_KEY.")
            response = render(request, "reports/unavailable.html", base(), status=503)
        add_never_cache_headers(response)
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault("X-Robots-Tag", "noindex, nofollow")
        return response

    return wrapper


class _Page:
    """What apps.forms.spam needs to know to sign the page a visitor opened."""

    pk = "reports"


@private
@require_http_methods(["GET", "HEAD", "POST"])
def new(request):
    """Three steps on one address: what and where, already reported?, describe and send."""
    if request.method != "POST":
        place = Place({"kategorie": request.GET.get("kategorie", "")})
        return _show_place(request, place, spam.new_token(_Page, ""))
    # Has to happen before anything touches request.POST.
    request.upload_handlers = [uploads.LimitedUploadHandler(request)]
    post, known = request.POST, spam.read_token(_Page, request.POST.get("seite", ""))
    token = post["seite"] if known else spam.new_token(_Page, "", waited=True)
    place = Place(post)
    if spam.limited(request, "report-step", STEPS_PER_HOUR):
        return _show_place(request, place, token, 429, [_TOO_MANY])
    if place.act(post) or post.get("schritt") == "zurueck":
        return _show_place(request, place, token)
    if not place.is_valid():
        return _show_place(request, place, token, 422)
    if post.get("schritt") == "senden":
        return _receive(request, place, token, known)
    if post.get("schritt") != "neu" and place.point:
        found = services.nearby(*place.point, place.category)
        if found:
            return render(request, "reports/nearby.html", base(place=place, token=token, found=found))
    return _show_details(request, place, token, DetailsForm())


_TOO_MANY = "Von Ihrem Internetanschluss kamen sehr viele Meldungen. Bitte warten Sie eine Stunde oder rufen Sie an."


def _show_place(request, place, token, status=200, problems=()):
    context = base(place=place, token=token, problems=problems, addresses=address_search() if place.area else "")
    context["example_map"] = bool(place.area)
    response = render(request, "reports/place.html", context, status=status)
    # The only page that may ask for the position, and only after a click.
    response["Permissions-Policy"] = "camera=(), microphone=(), geolocation=(self)"
    return response


def _show_details(request, place, token, form, problems=(), status=200, trapped=False, kept=()):
    context = base(
        place=place, token=token, form=form, problems=problems, kept=kept, show_honeypot=trapped, accept=photos.ACCEPT
    )
    context["most_photos"] = photos.MOST
    return render(request, "reports/details.html", context, status=status)


def _receive(request, place, token, known):
    form, conf, dry = DetailsForm(request.POST), ReportSettings.load(), services.is_demo()
    if not dry and not crypto.available():
        logger.error("A report was sent but FORMS_KEY is missing or wrong.")
        return render(request, "reports/unavailable.html", base(), status=503)
    problems = []
    if not known:
        problems.append("Diese Seite war lange offen. Bitte senden Sie nochmals ab.")
    elif known[2] < spam.MIN_SECONDS:
        problems.append("Das ging sehr schnell. Bitte senden Sie nochmals ab.")
    trapped = bool(request.POST.get(HONEYPOT))
    if trapped:
        problems.append("Ein Feld, das leer bleiben muss, war ausgefüllt. Bitte senden Sie nochmals ab.")

    nonce = (known or spam.read_token(_Page, token))[1]
    earlier = known and not dry and Report.objects.live().filter(nonce=nonce).first()
    if earlier:
        return redirect(earlier.private_path())
    waiting = photos.waiting(request.POST.getlist("foto"), nonce) if conf.takes_photos else []
    new_photos, photo_problems = [], []
    if conf.takes_photos and not problems:
        new_photos, photo_problems = _read_photos(request, len(waiting))
    elif conf.takes_photos and any(f.name for f in request.FILES.getlist("fotos")):
        # Work and space only for those who passed the checks above.
        photo_problems.append("Bitte wählen Sie die Fotos nochmals.")
    failed = problems or photo_problems or not form.is_valid()
    if not failed and not dry and spam.limited(request, "report", REPORTS_PER_HOUR):
        failed, problems = True, [_TOO_MANY]
    if not dry:
        waiting += [photos.keep(*pair) for pair in new_photos]
    if failed:
        if dry and new_photos:
            photo_problems.append("Die Demo behält keine Fotos. Wählen Sie sie bitte nochmals.")
        kept = [(row, photos.sign(row, nonce)) for row in waiting]
        return _show_details(request, place, token, form, [*problems, *photo_problems], 422, trapped, kept)

    if dry:
        # Nothing anybody typed is in this address, only what would be public at once.
        facts = [place.category.pk, *(place.point or (None, None))]
        return redirect("report_status", token=f"{DEMO_TOKEN}{signing.dumps(facts, salt=DEMO_SALT)}")
    report = place.report()
    report.nonce = nonce
    report.data = {"text": form.cleaned_data["beschreibung"], "place": place.text}
    report.all_contact = form.contact
    return redirect(services.submit(report, waiting).private_path())


def _read_photos(request, already):
    files = [f for f in request.FILES.getlist("fotos") if f.name]
    if already + len(files) > photos.MOST:
        return [], [f"Möglich sind höchstens {photos.MOST} Fotos. Bitte wählen Sie weniger aus."]
    if files and not services.is_demo() and not photos.has_room():
        return [], ["Im Moment können wir keine Fotos annehmen. Senden Sie die Meldung bitte ohne."]
    found, problems, until = [], [], time.monotonic() + photos.SECONDS
    for file in files:
        if spam.limited(request, "report-photo", PHOTOS_PER_HOUR):
            return found, [*problems, "Das waren sehr viele Fotos. Bitte warten Sie eine Stunde, oder senden Sie ohne."]
        try:
            found.append(photos.copies(file, until))
        except photos.Unusable as error:
            problems.append(str(error))
    return found, problems


# The private link


def opened(token):
    """The report behind a link. Links are compared by checksum, so timing tells nothing."""
    if services.is_demo():
        return _demo_report(token)
    return Report.objects.live().select_related("category__department").get(token_hash=hashed(token))


def _demo_report(token):
    """What the page would look like. Nothing was stored."""
    try:
        category, east, north = signing.loads(token.removeprefix(DEMO_TOKEN), salt=DEMO_SALT, max_age=3600)
    except signing.BadSignature as error:
        raise ObjectDoesNotExist from error
    area = maps.Area.load()
    report = Report(category=Category.objects.get(pk=category), is_public=ReportSettings.load().show_at_once)
    if area and east is not None:
        report.east, report.north, report.street = east, north, area.street(east, north)
    report.token = token
    return report


@private
@require_GET
def status(request, token):
    report = opened(token)
    context = base(report=report, **_map_of(report, exact=True))
    context["department"] = report.category.office
    if not services.is_demo():
        context["photos"] = report.photos.only("pk", "is_public")
        context["link"] = request.build_absolute_uri(report.private_path())
        context["is_visible"] = Report.objects.public().filter(pk=report.pk).exists()
    return render(request, "reports/status.html", context)


@private
@require_GET
def own_photo(request, token, photo, size):
    if services.is_demo():
        raise Http404
    return photo_response(opened(token).photos.filter(pk=photo).first(), size)


@private
@require_http_methods(["GET", "HEAD", "POST"])
def withdraw(request, token):
    """Only as long as nobody works on it. Afterwards the office needs the report, and a call is the better way."""
    report = opened(token)
    if services.is_demo() or report.status != Report.Status.NEW:
        return redirect(report.private_path())
    if request.method != "POST":
        return render(request, "reports/withdraw.html", base(report=report))
    services.withdraw(report)
    return render(request, "reports/withdrawn.html", base())
