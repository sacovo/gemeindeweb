"""One page to enter or change a whole school year. Nothing is saved before the clerk has seen what follows from it."""

import hashlib
from datetime import date, timedelta

from django import forms
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.forms import inlineformset_factory
from django.http import HttpResponseRedirect
from django.template.response import TemplateResponse
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format
from unfold.widgets import CHECKBOX_CLASSES, INPUT_CLASSES, SELECT_CLASSES

from . import hooks
from .days import FEASTS, feast_after
from .models import DayOff, SchoolCalendar, SchoolYear

MORE_ROWS = 5
# Typical names, for the very first year of a commune.
FIRST_NAMES = [
    ("holidays", "Herbstferien"),
    ("holidays", "Weihnachtsferien"),
    ("holidays", "Sportferien"),
    ("holidays", "Frühlingsferien"),
    ("holidays", "Sommerferien"),
    ("public", "Karfreitag"),
    ("public", "Ostermontag"),
    ("public", "Auffahrt"),
    ("public", "Pfingstmontag"),
]


def day_input(**attrs):
    return forms.DateInput(format="%Y-%m-%d", attrs={"type": "date", "class": " ".join(INPUT_CLASSES), **attrs})


def text_input(**attrs):
    return forms.TextInput(attrs={"class": " ".join(INPUT_CLASSES), **attrs})


def select(**attrs):
    return forms.Select(attrs={"class": " ".join(SELECT_CLASSES), **attrs})


def checkbox(**attrs):
    return forms.CheckboxInput(attrs={"class": " ".join(CHECKBOX_CLASSES), **attrs})


class YearForm(forms.ModelForm):
    class Meta:
        model = SchoolYear
        fields = ["starts_on", "ends_on"]
        widgets = {"starts_on": day_input(), "ends_on": day_input()}

    def clean(self):
        data = super().clean()
        start, end = data.get("starts_on"), data.get("ends_on")
        if not start or not end:
            return data
        if end <= start:
            self.add_error("ends_on", "Der letzte Schultag liegt vor dem ersten.")
            return data
        others = SchoolYear.objects.filter(calendar=self.instance.calendar).exclude(pk=self.instance.pk)
        clash = others.filter(starts_on__lte=end, ends_on__gte=start).first()
        if clash:
            self.add_error("starts_on", f"Diese Zeit überschneidet sich mit dem Schuljahr {clash.label}.")
        return data


class DayOffForm(forms.ModelForm):
    class Meta:
        model = DayOff
        fields = ["kind", "name", "starts_on", "ends_on", "part", "note"]
        widgets = {
            "kind": select(),
            "name": text_input(),
            "starts_on": day_input(),
            "ends_on": day_input(),
            "part": select(),
            "note": text_input(),
        }

    last_year = ""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["ends_on"].required = False
        self.fields["kind"].choices = DayOff.Kind.choices
        self.last_year = self.initial.get("last_year", "")
        for name, field in self.fields.items():
            field.widget.attrs["aria-label"] = field.label if name != "ends_on" else "Letzter freier Tag, leer: ein Tag"

    def has_changed(self):
        """A row counts as soon as it has a date. Names alone are only suggestions."""
        return bool(self.instance.pk or self.data.get(self.add_prefix("starts_on")))

    def clean(self):
        data = super().clean()
        start = data.get("starts_on")
        if start and not data.get("ends_on") and "ends_on" not in self.errors:
            data["ends_on"] = self.instance.ends_on = start
        end = data.get("ends_on")
        if start and end and end < start:
            self.add_error("ends_on", "Das Ende liegt vor dem Anfang.")
        elif start and end and end != start and data.get("part") != DayOff.Part.ALL:
            self.add_error("part", "Ein halber Tag kann nicht mehrere Tage dauern.")
        return data


def formset_class(extra):
    return inlineformset_factory(SchoolYear, DayOff, form=DayOffForm, extra=extra, can_delete=True)


def suggestions(calendar, after=None):
    """Names of the year before, with its dates beside them. Only public holidays get a date: that one is certain."""
    before = calendar.years.order_by("-starts_on").first()
    rows = []
    # The summer holidays end where the new year starts, so public holidays are looked up from there.
    start = after or (before.ends_on + timedelta(days=30) if before else timezone.localdate())
    entries = (
        [(d.kind, d.name, d) for d in before.days.all()]
        if before
        else [(kind, name, None) for kind, name in FIRST_NAMES]
    )
    for kind, name, old in entries:
        row = {"kind": kind, "name": name, "part": old.part if old else DayOff.Part.ALL}
        if old:
            row["last_year"] = span_text(old.starts_on, old.ends_on)
        day = feast_after(name, start) if kind == DayOff.Kind.PUBLIC else None
        if day:
            row |= {"starts_on": day, "ends_on": day}
        rows.append(row)
    return rows


def span_text(start, end):
    if start == end:
        return date_format(start, "D, j. M Y")
    return f"{date_format(start, 'D, j. M')} bis {date_format(end, 'D, j. M Y')}"


def problems(year, entries):
    """(errors, warnings) about the rows as a whole. entries: unsaved or saved DayOff."""
    errors, warnings = [], []
    entries = sorted(entries, key=lambda e: (e.starts_on, e.ends_on))
    holidays = [e for e in entries if e.kind == DayOff.Kind.HOLIDAYS]
    for one, two in zip(holidays, holidays[1:], strict=False):
        if two.starts_on <= one.ends_on:
            errors.append(f"«{one}» und «{two}» überschneiden sich.")
    single = {}
    for entry in entries:
        if entry.kind == DayOff.Kind.HOLIDAYS:
            if entry.days > 45:
                warnings.append(f"«{entry}» dauert {entry.days} Tage. Stimmt das?")
            elif entry.days < 4:
                warnings.append(f"«{entry}» dauert nur {entry.days} {'Tag' if entry.days == 1 else 'Tage'}.")
        elif entry.days > 4:
            warnings.append(f"«{entry}» dauert {entry.days} Tage. Sind das Ferien?")
        if entry.kind != DayOff.Kind.HOLIDAYS:
            if entry.starts_on in single:
                warnings.append(f"«{single[entry.starts_on]}» und «{entry}» liegen auf dem gleichen Tag.")
            single[entry.starts_on] = entry
        if entry.starts_on < year.starts_on or entry.starts_on > year.ends_on + timedelta(days=60):
            text = span_text(entry.starts_on, entry.ends_on)
            errors.append(f"«{entry}» ({text}) liegt nicht in diesem Schuljahr. Stimmt die Jahreszahl?")
        rule = FEASTS.get(entry.name)
        if rule and entry.starts_on != rule(entry.starts_on.year):
            warnings.append(
                f"«{entry}» ist {entry.starts_on.year} am {date_format(rule(entry.starts_on.year), 'j. F')}."
            )
    length = (year.ends_on - year.starts_on).days
    if not 280 <= length <= 345:
        warnings.append(f"Vom ersten bis zum letzten Schultag sind es {length // 7} Wochen. Üblich sind 41 bis 49.")
    if year.starts_on.weekday() > 4:
        warnings.append("Der erste Schultag liegt auf einem Wochenende.")
    if holidays and holidays[-1].ends_on <= year.ends_on:
        warnings.append("Nach dem letzten Schultag sind keine Ferien erfasst. Fehlen die Sommerferien?")
    if not holidays:
        warnings.append("Es sind keine Ferien erfasst.")
    nxt = SchoolYear.objects.filter(calendar_id=year.calendar_id, starts_on__gt=year.ends_on).order_by("starts_on")
    following = nxt.exclude(pk=year.pk).first()
    if following and holidays and holidays[-1].ends_on >= following.starts_on:
        errors.append(f"«{holidays[-1]}» reicht in das Schuljahr {following.label} hinein.")
    return errors, warnings


class _Rehearsal(Exception):
    pass


def seal(*parts):
    return hashlib.sha256(repr(parts).encode()).hexdigest()


def edit_year(model_admin, request, object_id=None):
    year = model_admin.get_object(request, object_id) if object_id else None
    if object_id and year is None:
        return model_admin._get_obj_does_not_exist_redirect(request, model_admin.opts, object_id)
    allowed = model_admin.has_change_permission(request, year) if year else model_admin.has_add_permission(request)
    may_look = year and model_admin.has_view_permission(request, year)
    if not allowed and (not may_look or request.method == "POST"):
        raise PermissionDenied
    if year is None:
        chosen = request.POST.get("kalender") or request.GET.get("kalender", "")
        calendars = SchoolCalendar.objects.all()
        calendar = calendars.filter(pk=chosen).first() if chosen.isdigit() else None
        calendar = calendar or SchoolCalendar.default()
        if calendar is None:
            messages.info(request, "Legen Sie zuerst einen Kalender an.")
            return HttpResponseRedirect(reverse("admin:school_schoolcalendar_add"))
        year = SchoolYear(calendar=calendar)
    calendar, is_new = year.calendar, year.pk is None

    context = {"warnings": [], "errors": [], "effects": [], "names_only": [], "inform": True}
    if request.method == "POST":
        done = _receive(request, year, context, is_new, model_admin)
        if done:
            return done
    else:
        rows = suggestions(calendar) if is_new else []
        context["form"] = YearForm(instance=year)
        context["formset"] = formset_class(len(rows) + (3 if is_new else MORE_ROWS))(instance=year, initial=rows)

    title = f"Schuljahr {year.label}" if not is_new else "Schuljahr erfassen"
    context |= {
        **model_admin.admin_site.each_context(request),
        "title": title,
        "subtitle": str(calendar),
        "opts": model_admin.opts,
        "original": None if is_new else year,
        "is_new": is_new,
        "calendar": calendar,
        "calendars": SchoolCalendar.objects.all() if is_new else [],
        "may_change": allowed,
        "may_delete": not is_new and model_admin.has_delete_permission(request, year),
        "has_last_year": is_new and calendar.years.exists(),
    }
    request.current_app = model_admin.admin_site.name
    return TemplateResponse(request, "admin/school/year.html", context)


def _receive(request, year, context, is_new, model_admin):
    step = request.POST.get("schritt", "")
    context["inform"] = inform = bool(request.POST.get("informieren")) or "gesehen" not in request.POST
    data = request.POST.copy()
    if step == "zeilen":
        data["days-TOTAL_FORMS"] = min(int(data.get("days-TOTAL_FORMS") or 0), 80) + MORE_ROWS
        context["form"] = YearForm(data, instance=year)
        context["formset"] = formset_class(0)(data, instance=year)
        context["only_rows"] = True
        return None
    deleting = step == "loeschen"
    if deleting and (is_new or not model_admin.has_delete_permission(request, year)):
        raise PermissionDenied
    pk, calendar, label = year.pk, year.calendar, "" if is_new else year.label
    form = context["form"] = YearForm(data, instance=year)
    formset = context["formset"] = formset_class(0)(data, instance=year)
    context["deleting"] = deleting
    if not deleting:
        valid = form.is_valid()
        if not (formset.is_valid() and valid):
            context["invalid"] = True
            return None
        entries = [
            row.instance for row in formset.forms if row.has_changed() and not row.cleaned_data.get("DELETE", False)
        ]
        context["errors"], context["warnings"] = problems(year, entries)
        context["names_only"] = [
            name
            for row in formset.forms
            if not row.has_changed() and (name := data.get(row.add_prefix("name"), "").strip())
        ]
        if context["errors"]:
            return None

    seen = request.POST.get("gesehen", "")
    try:
        with transaction.atomic():
            if deleting:
                year.delete()
            else:
                form.save()
                formset.save()
            context["effects"] = effects = hooks.changed(calendar, inform)
            facts = seal(deleting, context["warnings"], context["names_only"], effects, _content(data))
            context["seal"] = facts
            if (deleting or context["warnings"] or context["names_only"] or effects) and seen != facts:
                raise _Rehearsal
            if not deleting:
                model_admin.log_change(request, year, "Schuljahr gespeichert")
    except _Rehearsal:
        # The objects still look saved or deleted, the database says otherwise. So the page starts from the input again.
        year.pk, year._state.adding = pk, pk is None
        fresh = SchoolYear(calendar=calendar) if is_new else SchoolYear.objects.get(pk=pk)
        context["form"], context["formset"] = YearForm(data, instance=fresh), formset_class(0)(data, instance=fresh)
        return None
    text = f"Schuljahr {label or year.label} {'gelöscht' if deleting else 'gespeichert'}."
    messages.success(request, text)
    return HttpResponseRedirect(reverse("admin:school_schoolyear_changelist"))


def _content(data):
    skip = {"csrfmiddlewaretoken", "gesehen", "informieren", "schritt"}
    return sorted((k, data.getlist(k)) for k in data if k not in skip)


def next_year_missing(today: date | None = None, days=200):
    """[(calendar, last known day)] of calendars that need the next school year soon."""
    today = today or timezone.localdate()
    found = []
    for calendar in SchoolCalendar.objects.prefetch_related("years"):
        last = max((y.ends_on for y in calendar.years.all()), default=None)
        if last is None or last < today + timedelta(days=days):
            found.append((calendar, last))
    return found
