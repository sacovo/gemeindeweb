"""The clerk's pages: reserve, decide about a request, change a date, close a room, see the week.

Each page that changes several things at once shows them first. The seal makes sure that a click on "speichern" only
counts for exactly what was on the screen.
"""

import hashlib
from datetime import time, timedelta

from django import forms
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import HttpResponseRedirect
from django.template.response import TemplateResponse
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.utils.http import urlencode
from unfold.widgets import CHECKBOX_CLASSES, INPUT_CLASSES, RADIO_CLASSES, SELECT_CLASSES, TEXTAREA_CLASSES

from apps.core.models import WEEKDAYS
from apps.forms import crypto
from apps.forms.models import AccessLog
from apps.pii.check import check_text
from apps.school.models import SchoolCalendar

from . import effects, services
from .availability import House, span
from .dates import Clock, Occurrence
from .forms import ClockField
from .models import Booking, Building, Closure, RoomRequest, Rule, Series, Space, UserGroup, deletion_day

UNREADABLE = "Nicht lesbar, weil der Schlüssel fehlt"
CONTACT = {"occasion": "Anlass", "name": "Name", "organisation": "Verein", "email": "E-Mail", "phone": "Telefon"}


def seal(*parts):
    return hashlib.sha256(repr(parts).encode()).hexdigest()


def content(data):
    skip = {"csrfmiddlewaretoken", "gesehen", "absagen", "absagen_alle", "grund", "informieren", "schritt"}
    return sorted((k, data.getlist(k)) for k in data if k not in skip)


def numbers(values):
    return {int(v) for v in values if v.isdigit() and len(v) < 18}


def label_of(obj):
    """For staff. A missing key must not take the whole plan down."""
    try:
        contact = obj.contact
    except crypto.Unreadable:
        return UNREADABLE
    return contact.get("organisation") or contact.get("occasion") or contact.get("name") or str(obj.group)


def page(model_admin, request, template, **context):
    request.current_app = model_admin.admin_site.name
    everywhere = {**model_admin.admin_site.each_context(request), "opts": model_admin.opts}
    return TemplateResponse(request, f"admin/rooms/{template}.html", everywhere | context)


class NameLooksPrivate(forms.ValidationError):
    """Only a hint. The clerk decides, and says so by sending the same name once more."""


def check_name(request, data):
    name = data["public_name"].strip()
    if data["is_public"] and request.POST.get("name_geprueft") != seal(name) and _looks_private(name):
        raise NameLooksPrivate(
            f"«{name}» sieht nach dem Namen einer Person aus und stünde öffentlich im Kalender. "
            "Ist es der Name eines Vereins oder Anlasses? Dann senden Sie nochmals ab."
        )


def _looks_private(name):
    return check_text(name).level == "warning"


def _explain(error, request, context):
    """The text of a problem, and what the page needs to go on."""
    if isinstance(error, NameLooksPrivate):
        context["name_seal"] = seal(request.POST.get("public_name", "").strip())
    return error.message if isinstance(error, forms.ValidationError) else str(error)


def need(request, *permissions):
    if not all(request.user.has_perm(f"rooms.{p}") for p in permissions):
        raise PermissionDenied


def style(form):
    """The look of Unfold for ordinary form fields."""
    for field in form.fields.values():
        widget = field.widget
        if isinstance(widget, forms.CheckboxSelectMultiple | forms.CheckboxInput):
            classes = CHECKBOX_CLASSES
        elif isinstance(widget, forms.RadioSelect):
            classes = RADIO_CLASSES
        elif isinstance(widget, forms.Select):
            classes = SELECT_CLASSES
        elif isinstance(widget, forms.Textarea):
            classes = TEXTAREA_CLASSES
        else:
            classes = INPUT_CLASSES
        widget.attrs["class"] = " ".join(classes)


def day_field(label, **kwargs):
    return forms.DateField(label=label, widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}), **kwargs)


def clock_field(label, **kwargs):
    return ClockField(label=label, widget=forms.TimeInput(format="%H:%M", attrs={"type": "time"}), **kwargs)


class SpaceField(forms.ModelChoiceField):
    def __init__(self, **kwargs):
        super().__init__(queryset=Space.objects.select_related("building"), **kwargs)

    def label_from_instance(self, space):
        return f"{space.building}: {space}"


# Reserve: one date or a series


class ReserveForm(forms.Form):
    space = SpaceField(label="Raum", empty_label=None)
    group = forms.ModelChoiceField(label="Nutzergruppe", queryset=UserGroup.objects.all(), empty_label=None)
    occasion = forms.CharField(label="Anlass", max_length=100, help_text="Nur für die Verwaltung.")
    people = forms.IntegerField(label="Personen", required=False, min_value=1, max_value=9999)
    interval = forms.ChoiceField(
        label="Wie oft?", choices=[("0", "Einmal"), ("1", "Jede Woche"), ("2", "Alle zwei Wochen")]
    )
    starts_on = day_field("Datum, bei einer Serie erstmals am")
    begins = clock_field("Von")
    ends = clock_field("Bis")
    weekdays = forms.TypedMultipleChoiceField(
        label="Wochentage",
        choices=WEEKDAYS,
        coerce=int,
        required=False,
        widget=forms.CheckboxSelectMultiple,
        help_text="Leer: der Wochentag des ersten Datums.",
    )
    ends_on = day_field("Letztmals am", required=False)
    rule = forms.ChoiceField(label="Ferien", choices=Rule.choices, initial=Rule.TERM)
    on_public_holidays = forms.BooleanField(label="Auch an Feiertagen", required=False)
    calendar = forms.ModelChoiceField(
        label="Schulkalender", queryset=SchoolCalendar.objects.all(), required=False, empty_label="Keiner"
    )
    setup_minutes = forms.IntegerField(
        label="Einrichten (Minuten)", required=False, min_value=0, max_value=720, help_text="Leer: wie beim Raum."
    )
    cleanup_minutes = forms.IntegerField(
        label="Aufräumen (Minuten)", required=False, min_value=0, max_value=720, help_text="Leer: wie beim Raum."
    )
    is_public = forms.BooleanField(label="Name öffentlich zeigen", required=False)
    public_name = forms.CharField(
        label="Öffentlicher Name",
        max_length=100,
        required=False,
        help_text="Name des Vereins oder Anlasses, nie der einer Privatperson. Sonst steht nur «Besetzt».",
    )
    name = forms.CharField(label="Kontaktperson", max_length=100, required=False)
    organisation = forms.CharField(label="Verein oder Firma", max_length=100, required=False)
    email = forms.EmailField(
        label="E-Mail", required=False, help_text="Damit wir melden können, wenn ein Termin ausfällt."
    )
    phone = forms.CharField(label="Telefon", max_length=30, required=False)
    for_caretaker = forms.BooleanField(label="Hauswart sieht Name und Telefon", required=False)
    message = forms.CharField(label="Notiz", required=False, max_length=2000, widget=forms.Textarea(attrs={"rows": 3}))

    PATTERN = ["space", "group", "starts_on", "ends_on", "weekdays", "begins", "ends", "rule", "on_public_holidays"]
    PATTERN += ["calendar", "setup_minutes", "cleanup_minutes", "is_public", "public_name", "for_caretaker"]
    SECRET = ["occasion", "name", "organisation", "email", "phone", "message"]

    def __init__(self, *args, series=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.series = series
        if series:
            self.fields["interval"].choices = self.fields["interval"].choices[1:]
            if series.request_id:  # The contact belongs to the person who asked
                for name in self.SECRET:
                    del self.fields[name]
        if not crypto.available():
            for name in set(self.SECRET) & set(self.fields):
                self.fields[name].disabled, self.fields[name].required = True, False
        style(self)

    def clean(self):
        data = super().clean()
        first, last = data.get("starts_on"), data.get("ends_on")
        if data.get("is_public") and not data.get("public_name", "").strip():
            self.add_error("public_name", "Welcher Name soll öffentlich stehen?")
        if data.get("interval") == "0":
            if first and first < timezone.localdate():
                self.add_error("starts_on", "Dieser Tag ist schon vorbei.")
            return data
        if not last and "ends_on" not in self.errors:
            self.add_error("ends_on", "Eine Serie braucht ein Ende, zum Beispiel den letzten Schultag.")
        elif first and last and last <= first:
            self.add_error("ends_on", "Das Ende liegt nicht nach dem Anfang.")
        elif first and last and (last - first).days > 1100:
            self.add_error("ends_on", "Höchstens drei Jahre.")
        if data.get("rule") != Rule.ALWAYS and not data.get("calendar"):
            self.add_error("calendar", "Ohne Kalender wissen wir nicht, wann Ferien sind.")
        if first and not data.get("weekdays"):
            data["weekdays"] = [first.weekday()]
        space = data.get("space")
        for name in ("setup_minutes", "cleanup_minutes"):
            if space and data.get(name) is None:
                data[name] = getattr(space, name)
        return data

    def secret(self):
        return {name: self.cleaned_data.get(name, "") for name in self.SECRET}


def _series_initial(series):
    initial = {name: getattr(series, name) for name in ReserveForm.PATTERN} | {"interval": str(series.interval)}
    if not series.request_id:
        initial |= {k: v for k, v in series.data.items() if k in ReserveForm.SECRET}
    return initial


def reserve(model_admin, request, series=None):
    """Adds a booking or a series, or changes a series."""
    need(request, "change_series" if series else "add_booking", *([] if series else ["add_series"]))
    if request.method != "POST":
        calendar = SchoolCalendar.default()
        initial = {"calendar": calendar, "interval": "0"} | {k: v for k, v in request.GET.items() if k != "weekdays"}
        try:
            initial = _series_initial(series) if series else initial
        except crypto.Unreadable:
            messages.error(request, f"{UNREADABLE}.")
            return HttpResponseRedirect(reverse("admin:rooms_series_changelist"))
        return _reserve_page(model_admin, request, ReserveForm(initial=initial, series=series), series)

    form = ReserveForm(request.POST, series=series)
    if not form.is_valid():
        return _reserve_page(model_admin, request, form, series)
    single = form.cleaned_data["interval"] == "0"
    warnings = _warnings(form.cleaned_data, single)
    displace, reason = numbers(request.POST.getlist("absagen")), request.POST.get("grund", "").strip()[:500]
    inform = bool(request.POST.get("informieren")) or "gesehen" not in request.POST
    write = _write_single if single else _write_series
    context = {"warnings": warnings, "inform": inform, "reason": reason}
    try:
        with transaction.atomic():
            services.lock()
            preview = services.rehearse(lambda: write(form, series, (), "", False))
            facts = seal(content(request.POST), warnings, preview["facts"])
            if "absagen_alle" in request.POST:  # The seal below makes sure that these are the ones on the screen
                displace |= {b.pk for c in preview["clashes"] for b in c.bookings}
            open_clashes = [c for c in preview["clashes"] if not all(b.pk in displace for b in c.bookings)]
            seen = request.POST.get("gesehen", "") == facts
            asks = warnings or preview["clashes"] or not single
            if (asks and not seen) or (single and open_clashes):
                context |= {"preview": preview, "seal": facts, "stuck": seen and single and open_clashes}
                context["displace"] = displace
                if single and open_clashes:
                    context["other"] = _other_ways(form.cleaned_data)
                return _reserve_page(model_admin, request, form, series, **context)
            result = write(form, series, displace, reason, inform)
            obj = result["obj"]
            log = model_admin.log_change if series else model_admin.log_addition
            log(request, obj, "Gespeichert" if series else "Reserviert")
    except services.Taken as error:
        messages.error(request, str(error))
        return _reserve_page(model_admin, request, form, series, **context)
    messages.success(request, result["text"])
    _name_not_reached(request, result["not_reached"])
    if single:
        week = urlencode({"gebaeude": obj.space.building_id, "ab": form.cleaned_data["starts_on"]})
        return HttpResponseRedirect(f"{reverse('admin:rooms_plan')}?{week}")
    return HttpResponseRedirect(reverse("admin:rooms_series_change", args=[obj.pk]))


def _name_not_reached(request, bookings):
    if bookings:
        names = ", ".join(f"{label_of(b)} ({b.when_text})" for b in bookings)
        messages.warning(request, f"Ohne E-Mail, bitte selbst informieren: {names}")


def _reserve_page(model_admin, request, form, series, **context):
    if series:
        title, subtitle = str(series.space), series.when_text
        rows = series.bookings.filter(starts_at__gte=timezone.now() - timedelta(days=1)).select_related("space")
        context |= {"dates": rows, "label": label_of(series), "may_change": True}
    else:
        title, subtitle = "Raum reservieren", "Ein Termin oder eine Serie"
    context.setdefault("inform", True)
    return page(model_admin, request, "reserve", form=form, series=series, title=title, subtitle=subtitle, **context)


def _warnings(data, single):
    space, found = data["space"], []
    house = House()
    space = house.spaces[space.pk]
    if single:
        start, end = span(data["starts_on"], data["begins"], data["ends"])
        closure = house.closure(space, data["starts_on"])
        if closure:
            found.append(f"An diesem Tag ist geschlossen: {closure.reason}.")
        elif not house.is_open(space, start, end):
            found.append("Diese Zeit liegt ausserhalb der Benutzungszeiten des Raums.")
    else:
        outside = {
            weekday
            for weekday in data["weekdays"]
            for day in [data["starts_on"] + timedelta(days=(weekday - data["starts_on"].weekday()) % 7)]
            if not any(
                a <= span(day, data["begins"], data["ends"])[0] and span(day, data["begins"], data["ends"])[1] <= b
                for a, b in house.opening(space, day)
            )
        }
        if outside:
            names = ", ".join(dict(WEEKDAYS)[d] for d in sorted(outside))
            found.append(f"Diese Zeit liegt ausserhalb der Benutzungszeiten des Raums: {names}.")
    if data.get("people") and space.capacity and data["people"] > space.capacity:
        found.append(f"Der Raum fasst nur {space.capacity} Personen.")
    if data["is_public"] and _looks_private(data["public_name"]):
        found.append(
            f"«{data['public_name']}» sieht nach dem Namen einer Person aus. Er stünde öffentlich im Kalender."
        )
    return found


def _write_single(form, series, displace, reason, inform):
    data = form.cleaned_data
    starts_at, ends_at = span(data["starts_on"], data["begins"], data["ends"])
    space, house = data["space"], House()
    setup, cleanup = (
        getattr(space, name) if data[name] is None else data[name] for name in ("setup_minutes", "cleanup_minutes")
    )
    occurrence = Occurrence(data["starts_on"], starts_at, ends_at)
    found = list(services.clashes(house, space, [occurrence], setup, cleanup).values())
    facts = [b.pk for c in found for b in c.bookings]
    booking = Booking(
        space=space,
        group=data["group"],
        starts_at=starts_at,
        ends_at=ends_at,
        setup_minutes=setup,
        cleanup_minutes=cleanup,
        people=data["people"],
        is_public=data["is_public"],
        public_name=data["public_name"].strip(),
        for_caretaker=data["for_caretaker"],
        delete_on=deletion_day(timezone.localdate(ends_at)),
    )
    not_reached = []
    for other in [b for c in found for b in c.bookings]:
        if other.pk not in displace:
            return {"clashes": found, "facts": facts, "obj": None}
        if not services.cancel(other, reason, inform):
            not_reached.append(other)
    if crypto.available():
        booking.data = form.secret()
    with services.refused_by_database():
        booking.save()
    text = f"Reserviert: {booking}."
    return {"clashes": found, "facts": facts, "obj": booking, "text": text, "not_reached": not_reached}


def _write_series(form, series, displace, reason, inform):
    data = form.cleaned_data
    obj = Series.objects.select_related("request").get(pk=series.pk) if series else Series()
    for name in ReserveForm.PATTERN:
        setattr(obj, name, data[name])
    obj.interval, obj.public_name = int(data["interval"]), data["public_name"].strip()
    if "occasion" in form.fields and crypto.available():
        obj.data = form.secret()
    obj.delete_on = deletion_day(obj.ends_on)
    obj.save()
    report = services.regenerate(obj, displace=displace, reason=reason)
    if series and inform and (report.added or report.removed):
        effects._tell(obj, report)
    count = report.kept + len(report.added)
    facts = [[o.day for o in report.added], [b.pk for b in report.removed], [c.occurrence.day for c in report.clashes]]
    facts += [[b.pk for c in report.clashes for b in c.bookings], report.left_out]
    text = f"Gespeichert. {count} Termine sind reserviert."
    if report.clashes:
        text += f" {len(report.clashes)} besetzte Termine sind ausgelassen."
    return {
        "clashes": report.clashes,
        "report": report,
        "facts": facts,
        "obj": obj,
        "text": text,
        "count": count,
        "incomplete": Clock().dates(obj, first=timezone.localdate()).is_incomplete,
        "not_reached": report.not_reached if inform else report.displaced,
    }


def _other_ways(data):
    house = House()
    space = house.spaces[data["space"].pk]
    start, end = span(data["starts_on"], data["begins"], data["ends"])
    times = [(a, b) for a, b in house.nearest(space, start, end)]
    return {"times": times, "rooms": house.others(space, start, end, data.get("people"))}


# Requests


class DecisionForm(forms.Form):
    is_public = forms.BooleanField(label="Name öffentlich zeigen", required=False)
    public_name = forms.CharField(
        label="Öffentlicher Name",
        max_length=100,
        required=False,
        help_text="Name des Vereins oder Anlasses, nie der einer Privatperson. Sonst steht nur «Besetzt».",
    )
    for_caretaker = forms.BooleanField(label="Hauswart sieht Name und Telefon", required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        style(self)

    def clean(self):
        data = super().clean()
        if data.get("is_public") and not data.get("public_name", "").strip():
            self.add_error("public_name", "Welcher Name soll öffentlich stehen?")
        return data


class OfferForm(forms.Form):
    space = SpaceField(label="Raum", empty_label=None)
    day = day_field("Datum")
    begins = clock_field("Von")
    ends = clock_field("Bis")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, prefix="offer", **kwargs)
        style(self)


def decide(model_admin, request, pk):
    """Everything about one request on one page."""
    need(request, "view_roomrequest")
    rows = RoomRequest.objects.live().select_related("space", "space__building", "group", "offer_space")
    wish = rows.filter(pk=pk).first()
    if wish is None:
        return model_admin._get_obj_does_not_exist_redirect(request, model_admin.opts, pk)
    try:
        wish.data, wish.talk, wish.note, wish.token  # noqa: B018 (reads all of it once)
    except crypto.Unreadable:
        messages.error(request, "Diese Anfrage ist nicht lesbar: Der Schlüssel FORMS_KEY passt nicht.")
        return HttpResponseRedirect(reverse("admin:rooms_roomrequest_changelist"))
    problem, extra = "", {}
    decision = DecisionForm(initial={"public_name": wish.data.get("organisation", "")})
    offer = OfferForm(initial={"space": wish.space, "day": wish.starts_on, "begins": wish.begins, "ends": wish.ends})
    if request.method == "POST":
        need(request, "change_roomrequest")
        decision, offer = _bound(request, decision, offer)
        try:
            with transaction.atomic():
                fresh = rows.select_for_update(of=("self",)).get(pk=wish.pk)
                _act(request, fresh, decision, offer)
                model_admin.log_change(request, fresh, f"Stand: {fresh.get_status_display()}")
            return HttpResponseRedirect(reverse("admin:rooms_roomrequest_change", args=[wish.pk]))
        except (services.Taken, forms.ValidationError) as error:
            problem = _explain(error, request, extra)
    else:
        AccessLog.record(request.user, AccessLog.Action.OPENED, [wish])
    context = _request_context(wish)
    context["conflict_count"] = sum(1 for d in context["dates"] if d["clash"])
    chosen, displace = request.POST.getlist("tage"), numbers(request.POST.getlist("absagen"))
    for row in context["dates"]:
        row["chosen"] = row["value"] in chosen if request.method == "POST" else not row["clash"]
    return page(
        model_admin,
        request,
        "request",
        title=f"Anfrage {wish}",
        subtitle=wish.get_status_display(),
        original=wish,
        wish=wish,
        problem=problem,
        decision=decision,
        offer_form=offer,
        displace=displace,
        may_change=request.user.has_perm("rooms.change_roomrequest"),
        log=AccessLog.objects.filter(reference=wish.reference)[:20],
        **context,
        **extra,
    )


def _bound(request, decision, offer):
    step = request.POST.get("schritt")
    if step == "bestaetigen":
        decision = DecisionForm(request.POST)
    if step == "vorschlagen":
        offer = OfferForm(request.POST)
    return decision, offer


def _request_context(wish):
    house = House()
    clock, space = Clock(house), house.spaces[wish.space_id]
    now = timezone.now()
    dates = clock.dates(wish)
    found = services.clashes(house, space, dates.wanted) if wish.is_open else {}
    rows = []
    for o in dates.wanted:
        clash = found.get(o.day)
        rows.append(
            {
                "occurrence": o,
                "value": o.day.isoformat(),
                "clash": clash,
                "priority": clash.priority(wish.group) if clash else "",
                "bookings": [(b, label_of(b)) for b in clash.bookings] if clash else [],
                "is_over": o.ends_at <= now,
            }
        )
    context = {"dates": rows, "left_out": dates.left_out, "incomplete": dates.is_incomplete}
    context["bookings"] = [] if wish.is_open else services.bookings_of(wish)
    context["offer"] = services.offer_of(wish)
    if wish.is_open:
        context["rivals"] = [
            {"request": r, "label": label_of(r), "days": days, "priority": _rank(wish.group, r.group)}
            for r, days in services.rivals(wish, house)
        ]
    if wish.is_open and wish.is_single and rows:
        o = rows[0]["occurrence"]
        context["estimate"] = services.estimate(space, wish.group, o.starts_at, o.ends_at)
        if found:
            context["times"] = house.nearest(space, o.starts_at, o.ends_at)
            context["rooms"] = house.others(space, o.starts_at, o.ends_at, wish.people)
    elif rows:
        o = rows[0]["occurrence"]
        context["estimate"] = services.estimate(space, wish.group, o.starts_at, o.ends_at, len(rows))
    return context


def _rank(own, other):
    if own.position == other.position:
        return "gleicher Rang"
    return "hat Vorrang vor dieser Anfrage" if other.position < own.position else "steht hinter dieser Anfrage"


def _act(request, wish, decision, offer):
    post, step = request.POST, request.POST.get("schritt")
    message = post.get("nachricht", "").strip()[:2000]
    if step == "notiz":
        wish.note = post.get("notiz", "")[:4000]
        wish.save()
        messages.success(request, "Notiz gespeichert.")
        return
    if step == "link":
        from . import mails

        wish.renew_link()
        wish.save()
        mails.tell(wish, "link")
        messages.success(request, "Neuer Link gesendet. Der alte gilt nicht mehr.")
        return
    if not wish.is_open:
        raise services.Taken("Diese Anfrage ist schon entschieden. Laden Sie die Seite neu.")
    if step == "bestaetigen":
        if not decision.is_valid():
            raise forms.ValidationError("Noch nicht bestätigt. Welcher Name soll öffentlich stehen?")
        check_name(request, decision.cleaned_data)
        displace = numbers(post.getlist("absagen"))
        chosen = {wish.starts_on} if wish.is_single else {row["day"] for row in _chosen(wish, post, displace)}
        reason = post.get("grund", "").strip()[:500]
        if displace and not reason:
            raise forms.ValidationError("Schreiben Sie einen Satz für die Person, deren Termin Sie absagen.")
        not_reached = services.confirm(wish, chosen, displace, reason, message, **decision.cleaned_data)
        messages.success(request, "Bestätigt. Die Person erhält eine E-Mail mit ihrem Link.")
        _name_not_reached(request, not_reached)
    elif step in ("ablehnen", "fragen", "vorschlagen"):
        if step == "vorschlagen":
            _offer(wish, offer, message)
        elif not message:
            raise forms.ValidationError("Bitte schreiben Sie der Person einen Satz dazu.")
        elif step == "ablehnen":
            services.decline(wish, message)
        else:
            services.ask(wish, message)
        messages.success(request, "Gesendet. Die Person erhält eine E-Mail mit ihrem Link.")


def _chosen(wish, post, displace):
    """Ticked dates, and dates for which the clerk cancels everything that is in the way."""
    clock, ticked = Clock(), set(post.getlist("tage"))
    wanted = clock.dates(wish, first=timezone.localdate()).wanted
    found = services.clashes(clock.house, clock.house.spaces[wish.space_id], wanted)
    for o in wanted:
        clash = found.get(o.day)
        if all(b.pk in displace for b in clash.bookings) if clash else o.day.isoformat() in ticked:
            yield {"day": o.day}


def _offer(wish, offer, message):
    if not wish.is_single:
        raise forms.ValidationError("Bei regelmässigen Terminen schreiben Sie bitte eine Nachricht.")
    if not offer.is_valid():
        raise forms.ValidationError("Bitte prüfen Sie Raum, Datum und Zeit des Vorschlags.")
    data, house = offer.cleaned_data, House()
    space = house.spaces[data["space"].pk]
    start, end = span(data["day"], data["begins"], data["ends"])
    if start <= timezone.now():
        raise forms.ValidationError("Diese Zeit ist schon vorbei.")
    if not house.is_free(space, start, end):
        raise forms.ValidationError("Auch diese Zeit ist besetzt. Wählen Sie eine andere.")
    services.ask(wish, message, (space, data["day"], data["begins"], data["ends"]))


# One date


class MoveForm(forms.Form):
    space = SpaceField(label="Raum", empty_label=None)
    day = day_field("Datum")
    begins = clock_field("Von")
    ends = clock_field("Bis")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        style(self)


def change_booking(model_admin, request, pk):
    need(request, "view_booking")
    rows = Booking.objects.live().select_related("space", "group", "request", "series__request", "series__calendar")
    booking = rows.filter(pk=pk).first()
    if booking is None:
        return model_admin._get_obj_does_not_exist_redirect(request, model_admin.opts, pk)
    start, end = timezone.localtime(booking.starts_at), timezone.localtime(booking.ends_at)
    form = MoveForm(initial={"space": booking.space, "day": start.date(), "begins": start.time(), "ends": end.time()})
    shown = DecisionForm(
        initial={name: getattr(booking, name) for name in ("is_public", "public_name", "for_caretaker")}
    )
    context, inform = {}, bool(request.POST.get("informieren"))
    if request.method == "POST":
        need(request, "change_booking")
        step = request.POST.get("schritt")
        try:
            with transaction.atomic():
                services.lock()
                if step == "absagen" and booking.status == Booking.Status.CONFIRMED:
                    reason = request.POST.get("grund", "").strip()[:500]
                    told = services.cancel(booking, reason, inform)
                    messages.success(request, "Abgesagt. Die Zeit ist wieder frei.")
                    if inform and not told:
                        _name_not_reached(request, [booking])
                elif step == "verschieben":
                    form = MoveForm(request.POST)
                    if not form.is_valid():
                        raise forms.ValidationError("Bitte prüfen Sie Raum, Datum und Zeit.")
                    told = _move(booking, form.cleaned_data, inform)
                    messages.success(request, f"Verschoben: {booking}.")
                    if inform and not told:
                        _name_not_reached(request, [booking])
                elif step == "anzeige":
                    shown = DecisionForm(request.POST)
                    if not shown.is_valid():
                        raise forms.ValidationError("Welcher Name soll öffentlich stehen?")
                    _show(request, booking, shown.cleaned_data)
                else:
                    raise services.Taken("Dieser Termin ist schon abgesagt.")
                model_admin.log_change(request, booking, "Termin geändert")
            return HttpResponseRedirect(reverse("admin:rooms_booking_change", args=[booking.pk]))
        except (services.Taken, forms.ValidationError) as error:
            context["problem"] = _explain(error, request, context)
            booking = rows.get(pk=pk)
    try:
        contact = [(label, booking.contact.get(key)) for key, label in CONTACT.items() if booking.contact.get(key)]
        reason = booking.reason
    except crypto.Unreadable:
        contact, reason = [("Kontakt", UNREADABLE)], ""
    if request.user.has_perm("news.add_event") and booking.shown_name:
        # The form of the events asks the usual question about personal data. Nothing is published from here.
        facts = {"title": booking.shown_name, "starts_on": f"{start:%d.%m.%Y}", "location": str(booking.space)}
        context["event_url"] = f"{reverse('admin:news_event_add')}?{urlencode(facts)}"
    return page(
        model_admin,
        request,
        "booking",
        title=str(booking.space),
        subtitle=booking.when_text,
        original=booking,
        booking=booking,
        form=form,
        shown=shown,
        contact=contact,
        reason=reason,
        may_change=request.user.has_perm("rooms.change_booking") and not booking.is_over,
        **context,
    )


def _move(booking, data, inform):
    house = House()
    space = house.spaces[data["space"].pk]
    starts_at, ends_at = span(data["day"], data["begins"], data["ends"])
    if starts_at <= timezone.now():
        raise services.Taken("Diese Zeit ist schon vorbei.")
    occurrence = Occurrence(data["day"], starts_at, ends_at)
    setup, cleanup = booking.setup_minutes, booking.cleanup_minutes
    found = services.clashes(house, space, [occurrence], setup, cleanup, ignore=[booking.pk])
    if found:
        who = ", ".join(f"{label_of(b)}, {b.when_text}" for b in found[data["day"]].bookings)
        raise services.Taken(f"Dann ist schon besetzt: {who}. Der Termin bleibt, wie er war.")
    return services.move(booking, space, starts_at, ends_at, inform)


def _show(request, booking, data):
    check_name(request, data)
    booking.is_public, booking.for_caretaker = data["is_public"], data["for_caretaker"]
    booking.public_name = data["public_name"].strip()
    booking.save()
    messages.success(request, "Gespeichert.")


# Closures


class ClosureForm(forms.ModelForm):
    starts_on = day_field("Erster Tag")
    ends_on = day_field("Letzter Tag")

    class Meta:
        model = Closure
        fields = ["reason", "building", "space", "starts_on", "ends_on"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        style(self)

    def clean(self):
        data = super().clean()
        if data.get("starts_on") and data.get("ends_on") and data["ends_on"] < data["starts_on"]:
            self.add_error("ends_on", "Das Ende liegt vor dem Anfang.")
        if data.get("space"):
            data["building"] = data["space"].building
        return data


def close(model_admin, request, closure=None):
    """Adds, changes or deletes a closure and shows what it means for reservations."""
    need(request, "change_closure" if closure else "add_closure")
    context = {"inform": True}
    form = ClosureForm(instance=closure)
    if request.method == "POST":
        deleting = request.POST.get("schritt") == "loeschen" and closure is not None
        if deleting:
            need(request, "delete_closure")
        form = ClosureForm(request.POST, instance=closure)
        inform = bool(request.POST.get("informieren")) or "gesehen" not in request.POST
        if deleting or form.is_valid():
            pk = closure.pk if closure else None

            def write(cancel=(), inform=False):
                if deleting:
                    Closure.objects.filter(pk=pk).delete()
                else:
                    obj = form.save(commit=False)
                    obj.pk, obj._state.adding = pk, pk is None
                    obj.save()
                return effects.after_closure(inform, cancel)

            with transaction.atomic():
                services.lock()
                shown, singles = services.rehearse(write)
                facts = seal(content(request.POST), deleting, shown, [b.pk for b in singles])
                if not (shown or singles) or request.POST.get("gesehen") == facts:
                    write(numbers(request.POST.getlist("absagen")), inform)
                    messages.success(request, "Schliessung gelöscht." if deleting else "Schliessung gespeichert.")
                    return HttpResponseRedirect(reverse("admin:rooms_closure_changelist"))
            context = {"effects": shown, "singles": [(b, label_of(b)) for b in singles], "seal": facts}
            context |= {"deleting": deleting, "inform": inform}
    return page(
        model_admin,
        request,
        "closure",
        title="Schliessung" if closure else "Schliessung erfassen",
        subtitle="",
        original=closure,
        form=form,
        **context,
    )


# The week


def plan(model_admin, request):
    """All rooms of a building over one week. A plain table: easy to read, to print and to use with a screen reader."""
    need(request, "view_booking")
    buildings = list(Building.objects.all())
    chosen = next(
        (b for b in buildings if str(b.pk) == request.GET.get("gebaeude")), buildings[0] if buildings else None
    )
    try:
        day = parse_date(request.GET.get("ab") or "") or timezone.localdate()
    except ValueError:
        day = timezone.localdate()
    monday = day - timedelta(days=day.weekday())
    week = [monday + timedelta(days=n) for n in range(7)]
    house = House()
    spaces = [s for s in house.spaces.values() if chosen and s.building_id == chosen.pk]
    start, end = span(monday, time.min, time.min)[0], span(week[-1], time.min, time.min)[1]
    cells = {(s.pk, d): [] for s in spaces for d in week}
    units = {s.pk: house.units(s) for s in spaces}
    rows = (
        Booking.objects.live()
        .filter(space__in=spaces, starts_at__lt=end, ends_at__gt=start)
        .exclude(status=Booking.Status.SKIPPED)
        .select_related("space", "group", "request", "series__request")
    )
    for b in rows:
        cell = cells.get((b.space_id, max(timezone.localdate(b.starts_at), monday)))
        if cell is not None:
            state = "cancelled" if b.status == Booking.Status.CANCELLED else "booked"
            url = reverse("admin:rooms_booking_change", args=[b.pk])
            cell.append({"start": b.starts_at, "end": b.ends_at, "label": label_of(b), "state": state, "url": url})
        if cell is not None and b.status == Booking.Status.CONFIRMED:
            # The whole hall blocks its parts and the other way round.
            for s in spaces:
                if s.pk != b.space_id and units[s.pk] & units[b.space_id]:
                    other = cells[s.pk, max(timezone.localdate(b.starts_at), monday)]
                    other.append({"start": b.starts_at, "end": b.ends_at, "label": str(b.space), "state": "blocked"})
    if request.user.has_perm("rooms.view_roomrequest"):
        clock = Clock(house)
        wishes = RoomRequest.objects.live().filter(
            status__in=RoomRequest.OPEN, space__in=spaces, starts_on__lte=week[-1], ends_on__gte=monday
        )
        for r in wishes.select_related("space", "group", "calendar"):
            for o in clock.dates(r, first=monday).wanted:
                cell = cells.get((r.space_id, o.day))
                if cell is not None:
                    url = reverse("admin:rooms_roomrequest_change", args=[r.pk])
                    cell.append(
                        {"start": o.starts_at, "end": o.ends_at, "label": label_of(r), "state": "asked", "url": url}
                    )
    table = [
        {
            "space": s,
            "days": [
                {
                    "day": d,
                    "closure": house.closure(s, d),
                    "items": sorted(cells[s.pk, d], key=lambda i: i["start"]),
                }
                for d in week
            ],
        }
        for s in spaces
    ]
    return page(
        model_admin,
        request,
        "plan",
        title="Wochenplan",
        subtitle=str(chosen or ""),
        buildings=buildings,
        building=chosen,
        week=week,
        table=table,
        today=timezone.localdate(),
        previous=monday - timedelta(days=7),
        following=monday + timedelta(days=7),
        may_add=request.user.has_perm("rooms.add_booking"),
    )
