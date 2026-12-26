import logging
from datetime import date, time, timedelta
from functools import wraps

from django.core import signing
from django.core.exceptions import ObjectDoesNotExist
from django.db import transaction
from django.http import Http404
from django.shortcuts import redirect, render
from django.utils import timezone
from django.utils.cache import add_never_cache_headers
from django.utils.dateparse import parse_date
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_GET, require_http_methods

from apps.core.ics import calendar_response
from apps.core.modules import module_required
from apps.forms import crypto, spam
from apps.forms.answers import many_lines
from apps.school.models import SchoolCalendar

from . import services
from .availability import DAY, House, at, fits
from .dates import Clock
from .forms import RequestForm, SearchForm, duration
from .models import Booking, Building, RoomRequest, RoomSettings, hashed, span_text

logger = logging.getLogger(__name__)
HONEYPOT = "webseite"
REQUESTS_PER_HOUR, CHECKS_PER_HOUR = 15, 120
DAYS, FEED_DAYS = 14, 180
DEMO_SALT = "rooms.demo"


def base(**extra):
    conf = RoomSettings.load()
    return {"conf": conf, "department": conf.department, "demo": services.is_demo(), "honeypot": HONEYPOT, **extra}


# Free or occupied. Nobody is asked who they are, and nobody learns who else reserved.


@module_required("rooms")
@require_GET
def index(request):
    """Which room is free on this day? Without a date: all rooms."""
    house = House()
    asked = "datum" in request.GET
    form = SearchForm(request.GET if asked else None)
    rooms, day, wanted = house.public(), None, None
    rows = [{"space": s, "parent": house.spaces.get(s.parent_id)} for s in rooms]
    if asked and form.is_valid():
        day, wanted, people = form.cleaned_data["datum"], form.span, form.cleaned_data["personen"]
        start, end = wanted or (None, None)
        busy = house.busy(rooms, *_around(day))
        for row in rows:
            space = row["space"]
            row["fits"] = fits(space, people)
            row["closure"] = house.closure(space, day)
            row["parts"] = house.day_parts(space, day, busy[space.pk])
            if wanted:
                row["open"] = house.is_open(space, start, end) and end > timezone.now()
                row["free"] = row["open"] and house.is_free(space, start, end, busy[space.pk])
            else:
                row["free"] = any(p.is_free for p in row["parts"])
            row["ask"] = row["free"] and row["fits"] and _may_ask(space, day)
        rows.sort(key=lambda r: not (r["free"] and r["fits"]))
    context = base(form=form, asked=asked, rows=rows, day=day, wanted=wanted)
    context["found"] = sum(1 for r in rows if r.get("free") and r.get("fits"))
    return render(request, "rooms/index.html", context, status=422 if asked and not form.is_valid() else 200)


def _around(day):
    return at(day, time.min) - DAY, at(day + DAY, time.min) + DAY


def _may_ask(space, day):
    today = timezone.localdate()
    return space.may_request and today + space.min_days * DAY <= day <= today + space.max_days * DAY


def _public_room(house, slug):
    space = next((s for s in house.public() if s.slug == slug), None)
    if space is None:
        raise Http404
    return space


@module_required("rooms")
@require_GET
def room(request, slug):
    house = House()
    space, today = _public_room(house, slug), timezone.localdate()
    weekend = request.GET.get("tage") == "wochenende"
    first = _date(request.GET.get("ab"))
    late = bool(first and first > today + timedelta(days=1100))
    first = today if first is None or first < today or late else first
    count = 8 * 7 if weekend else DAYS
    days = [
        {"day": day, "closure": closure, "parts": parts, "ask": _may_ask(space, day)}
        for day, closure, parts in house.days(space, first, count)
        if not weekend or day.weekday() in (4, 5, 6)
    ]
    context = base(
        space=space,
        parent=house.spaces.get(space.parent_id),
        parts=[s for s in house.children.get(space.pk, []) if s.is_public],
        days=days,
        first=first,
        weekend=weekend,
        previous=max(first - count * DAY, today) if first > today else None,
        following=first + count * DAY,
        today=today,
        tariffs=space.tariffs.select_related("group"),
        shortest=duration(space.min_minutes),
        longest=duration(space.max_minutes),
        earliest=today + space.min_days * DAY,
    )
    context["department"] = space.contact
    return render(request, "rooms/room.html", context)


def _date(value):
    try:
        return parse_date(value or "")
    except ValueError:
        return None


@module_required("rooms")
@require_GET
def room_calendar(request, slug):
    """Occupied times. Names only where a clerk marked them."""
    house = House()
    space, now = _public_room(house, slug), timezone.now()
    busy = house.busy([space], now - DAY, now + FEED_DAYS * DAY)[space.pk]
    seen = {(b.begins, b.ends, b.name) for b in busy}
    events = [
        {
            "uid": f"room-{space.slug}-{begins:%Y%m%dT%H%M}-{n}",
            "title": name or "Besetzt",
            "start": begins,
            "end": ends,
            "location": f"{space.name}, {space.building}",
        }
        for n, (begins, ends, name) in enumerate(sorted(seen))
    ]
    return calendar_response(f"Belegung {space}", events, f"{space.slug}.ics", request.get_host().split(":")[0])


# Asking for a room


def private(view):
    """What people type, and links that work as a key: not for caches, search engines or other websites.

    Nobody is logged in here, so there is nothing a CSRF token could protect. A visitor who blocks cookies would only
    lose the input.
    """

    @csrf_exempt
    @sensitive_post_parameters()
    @module_required("rooms")
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        try:
            response = view(request, *args, **kwargs)
        except ObjectDoesNotExist:
            response = render(request, "rooms/gone.html", base(), status=410)
        except crypto.Unreadable:
            logger.error("A room request cannot be read. Check FORMS_KEY.")
            response = render(request, "rooms/unavailable.html", base(), status=503)
        add_never_cache_headers(response)
        response["Referrer-Policy"] = "no-referrer"
        response["X-Robots-Tag"] = "noindex, nofollow"
        return response

    return wrapper


class _Page:
    """What apps.forms.spam needs to know to sign the page a visitor opened."""

    def __init__(self, space):
        self.pk = f"rooms-{space.pk}"


@private
@require_http_methods(["GET", "HEAD", "POST"])
def request_room(request, slug):
    house = House()
    space = _public_room(house, slug)
    if not space.may_request:
        raise Http404
    page, post = _Page(space), request.POST
    if request.method != "POST":
        initial = {key: request.GET[key] for key in ("datum", "von", "bis", "personen") if request.GET.get(key)}
        form = RequestForm(space=space, house=house, initial={"wiederholen": "", "ferien": "term", **initial})
        return _show_form(request, space, form, spam.new_token(page, ""))

    known = spam.read_token(page, post.get("seite", ""))
    token = post["seite"] if known else spam.new_token(page, "", waited=True)
    form = RequestForm(post, space=space, house=house)
    problems = []
    if not known:
        problems.append("Diese Seite war lange offen. Bitte senden Sie nochmals ab.")
    elif known[2] < spam.MIN_SECONDS:
        problems.append("Das ging sehr schnell. Bitte senden Sie nochmals ab.")
    trapped = bool(post.get(HONEYPOT))
    if trapped:
        problems.append("Ein Feld, das leer bleiben muss, war ausgefüllt. Bitte senden Sie nochmals ab.")
    if spam.limited(request, "room-check", CHECKS_PER_HOUR):
        problems.append("Von Ihrem Internetanschluss kamen sehr viele Anfragen. Bitte warten Sie eine Stunde.")
        return _show_form(request, space, form, token, problems, 429, trapped)
    valid = form.is_valid()
    if not valid or problems or post.get("schritt") == "zurueck":
        return _show_form(request, space, form, token, problems, 422 if problems or not valid else 200, trapped)

    wish = form.request(SchoolCalendar.default())
    clock = Clock(house)
    dates = clock.dates(wish)
    taken = services.clashes(house, space, dates.wanted)
    free = [o for o in dates.wanted if o.day not in taken]
    if not free:
        return _show_form(request, space, form, token, problems, 409, taken=_taken(house, wish, dates))
    if post.get("schritt") != "senden":
        context = base(space=space, form=form, token=token, wish=wish, dates=dates, free=free)
        context["taken"] = [o for o in dates.wanted if o.day in taken]
        context["rivals"] = bool(services.rivals(wish, house))
        first = free[0]
        context["estimate"] = services.estimate(space, wish.group, first.starts_at, first.ends_at, len(free))
        return render(request, "rooms/check.html", context)
    if services.is_demo():
        # Nothing people typed about themselves is in this address, only the room and the time.
        facts = {name: _plain(getattr(wish, name)) for name in (*services.PATTERN, "people") if name != "calendar"}
        facts |= {"space": space.pk, "group": wish.group.pk}
        return redirect("room_request", token=f"demo-{signing.dumps(facts, salt=DEMO_SALT)}")
    if not crypto.available():
        logger.error("A room request was sent but FORMS_KEY is missing or wrong.")
        return render(request, "rooms/unavailable.html", base(), status=503)
    if spam.limited(request, "room-request", REQUESTS_PER_HOUR):
        problems.append("Von Ihrem Internetanschluss kamen sehr viele Anfragen. Bitte warten Sie eine Stunde.")
        return _show_form(request, space, form, token, problems, 429)
    wish.nonce = known[1]
    return redirect(services.submit(wish).private_path())


def _plain(value):
    return value.isoformat() if hasattr(value, "isoformat") else value


def _show_form(request, space, form, token, problems=(), status=200, trapped=False, taken=None):
    context = base(space=space, form=form, token=token, problems=problems, show_honeypot=trapped, taken=taken)
    context["department"] = space.contact
    return render(request, "rooms/ask.html", context, status=status)


def _taken(house, wish, dates):
    """The wanted time is gone. Offers the nearest free times and other rooms."""
    if not dates.wanted:
        return {"reason": "In dieser Zeit gibt es keinen möglichen Termin. Ferien und Feiertage fallen weg."}
    if not wish.is_single:
        return {"reason": "Alle Termine sind schon besetzt. Versuchen Sie eine andere Zeit oder einen anderen Tag."}
    start, end = dates.wanted[0].starts_at, dates.wanted[0].ends_at
    return {
        "reason": f"Diese Zeit ist schon besetzt: {span_text(start, end)}.",
        "times": [
            {"text": span_text(a, b), "start": timezone.localtime(a), "end": timezone.localtime(b)}
            for a, b in house.nearest(wish.space, start, end)
        ],
        "rooms": house.others(wish.space, start, end, wish.people, wish.group)[:4],
        "start": timezone.localtime(start),
        "end": timezone.localtime(end),
        "people": wish.people,
    }


# The private link


def opened(token, for_update=False):
    """The request behind a link. Links are compared by checksum, so timing tells nothing."""
    if services.is_demo():
        return _demo_request(token)
    rows = RoomRequest.objects.live().select_related("space", "group", "offer_space")
    if for_update:
        rows = rows.select_for_update(of=("self",))
    return rows.get(token_hash=hashed(token))


def _demo_request(token):
    """What the page would look like. Nothing was stored, so there is nothing to change either."""
    try:
        facts = signing.loads(token.removeprefix("demo-"), salt=DEMO_SALT, max_age=3600)
    except signing.BadSignature as error:
        raise ObjectDoesNotExist from error
    house = House()
    space = house.spaces.get(facts.pop("space"))
    if space is None:
        raise ObjectDoesNotExist
    for name in ("starts_on", "ends_on"):
        facts[name] = date.fromisoformat(facts[name])
    for name in ("begins", "ends"):
        facts[name] = time.fromisoformat(facts[name])
    wish = RoomRequest(space=space, group_id=facts.pop("group"), calendar=SchoolCalendar.default(), **facts)
    wish.token, wish.data = token, {}
    return wish


@private
@require_GET
def request_page(request, token):
    return show_request(request, opened(token))


def show_request(request, wish, status=200, problem=""):
    bookings = [] if services.is_demo() else services.bookings_of(wish)
    confirmed = [b for b in bookings if b.status == Booking.Status.CONFIRMED]
    context = base(
        wish=wish,
        confirmed=confirmed,
        dropped=[b for b in bookings if b.status != Booking.Status.CONFIRMED],
        can_withdraw=wish.is_open or any(not b.is_over for b in confirmed),
        offer=services.offer_of(wish),
        problem=problem,
        link=request.build_absolute_uri(wish.private_path()),
        dates=Clock().dates(wish).wanted if wish.is_open and not wish.is_single else [],
    )
    context["department"] = wish.space.contact
    return render(request, "rooms/request.html", context, status=status)


def _changing(view):
    """Locks the request, so that clerk and visitor never overwrite each other. The demo changes nothing."""

    @private
    @require_http_methods(["GET", "HEAD", "POST"])
    @wraps(view)
    def wrapper(request, token):
        if services.is_demo():
            return redirect(opened(token).private_path())
        with transaction.atomic():
            return view(request, opened(token, for_update=True))

    return wrapper


@_changing
def request_answer(request, wish):
    text = many_lines(request.POST.get("antwort", ""))[:2000]
    if request.method == "POST" and wish.status == RoomRequest.Status.ASKED:
        if not text:
            return show_request(request, wish, 422, "Bitte schreiben Sie eine Antwort.")
        services.clear_offer(wish)
        services.answer(wish, text)
    return redirect(wish.private_path())


@_changing
def request_offer(request, wish):
    offer = services.offer_of(wish)
    if request.method == "POST" and wish.status == RoomRequest.Status.ASKED and offer:
        house = House()
        space = house.spaces[wish.offer_space_id]
        if not house.is_free(space, offer["start"], offer["end"]) or offer["start"] <= timezone.now():
            text = "Diese Zeit ist inzwischen leider vergeben. Bitte schreiben Sie uns eine Antwort."
            return show_request(request, wish, 409, text)
        services.accept_offer(wish)
    return redirect(wish.private_path())


@_changing
def request_withdraw(request, wish):
    if request.method != "POST":
        return render(request, "rooms/withdraw.html", base(wish=wish))
    if wish.is_open or wish.status in (RoomRequest.Status.CONFIRMED, RoomRequest.Status.PARTLY):
        services.lock()
        services.withdraw(wish)
    return redirect(wish.private_path())


# The caretaker


def _caretaker_rows(token, first, count):
    building = Building.objects.get(feed_hash=hashed(token))
    start, end = _around(first)[0] + DAY, _around(first + (count - 1) * DAY)[1] - DAY
    rows = (
        Booking.objects.live()
        .filter(space__building=building, status=Booking.Status.CONFIRMED)
        .filter(starts_at__lt=end, ends_at__gt=start)
        .select_related("space", "group", "request", "series__request")
    )
    return building, list(rows)


def _prepared(booking):
    return booking.starts_at - timedelta(minutes=booking.setup_minutes), booking.ends_at + timedelta(
        minutes=booking.cleanup_minutes
    )


@private
@require_GET
def caretaker(request, token):
    today = timezone.localdate()
    first = _date(request.GET.get("ab")) or today
    if abs((first - today).days) > 400:
        first = today
    building, bookings = _caretaker_rows(token, first, DAYS)
    days = {first + n * DAY: [] for n in range(DAYS)}
    for b in bookings:
        opens, closes = _prepared(b)
        contact = b.contact if b.for_caretaker else {}
        row = {
            "booking": b,
            "name": b.neutral_name,
            "opens": opens if b.setup_minutes else None,
            "closes": closes if b.cleanup_minutes else None,
            "contact": ", ".join(filter(None, [contact.get("name"), contact.get("phone")])),
        }
        days.setdefault(max(timezone.localdate(b.starts_at), first), []).append(row)
    context = base(building=building, token=token, days=list(days.items()), first=first, last=first + (DAYS - 1) * DAY)
    context |= {"previous": first - DAYS * DAY, "following": first + DAYS * DAY}
    return render(request, "rooms/caretaker.html", context)


@private
@require_GET
def caretaker_calendar(request, token):
    """Calendars often live at another company, so contacts are only on the page."""
    building, bookings = _caretaker_rows(token, timezone.localdate(), FEED_DAYS)
    events = []
    for b in bookings:
        opens, closes = _prepared(b)
        notes = [f"Offen ab {timezone.localtime(opens):%H.%M} Uhr" if b.setup_minutes else ""]
        notes.append(f"Aufgeräumt bis {timezone.localtime(closes):%H.%M} Uhr" if b.cleanup_minutes else "")
        notes.append(f"{b.people} Personen" if b.people else "")
        events.append(
            {
                "uid": f"booking-{b.pk}",
                "title": f"{b.space}: {b.neutral_name}",
                "start": b.starts_at,
                "end": b.ends_at,
                "location": str(building),
                "description": ". ".join(filter(None, notes)),
            }
        )
    return calendar_response(f"Belegung {building}", events, "belegung.ics", request.get_host().split(":")[0])
