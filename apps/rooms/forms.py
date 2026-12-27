"""What people enter on the website. Errors say what to do."""

import re
from datetime import time, timedelta

from django import forms
from django.utils import timezone
from django.utils.formats import date_format

from .availability import allows, span
from .models import RoomRequest, Rule, UserGroup

MAX_SPAN = 400


class ClockField(forms.Field):
    """14:00 from a browser, 14.00, 14 or 1400 from people."""

    def to_python(self, value):
        value = (value or "").strip()
        if not value:
            return None
        found = re.fullmatch(r"(\d{1,2})(?:[:.h ]?(\d{2}))?(?:[:.]\d{2})?", value)
        if not found or int(found[1]) > 24 or int(found[2] or 0) > 59:
            raise forms.ValidationError("Bitte geben Sie eine Uhrzeit ein. Beispiel: 14:00")
        return time(int(found[1]) % 24, int(found[2] or 0))


def day_field(**kwargs):
    widget = forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"})
    errors = {"invalid": "Bitte geben Sie ein Datum ein. Beispiel: 31.12.2026"}
    return forms.DateField(widget=widget, error_messages=errors, **kwargs)


def clock_field(**kwargs):
    return ClockField(widget=forms.TextInput(attrs={"type": "time"}), **kwargs)


class SearchForm(forms.Form):
    """Which room is free? Everything but the date is optional."""

    datum = day_field(label="Datum")
    von = clock_field(label="Von", required=False)
    bis = clock_field(label="Bis", required=False)
    personen = forms.IntegerField(label="Personen", required=False, min_value=1, max_value=9999)

    def clean_datum(self):
        day = self.cleaned_data["datum"]
        today = timezone.localdate()
        if day < today:
            raise forms.ValidationError("Dieser Tag ist schon vorbei.")
        if day > today + timedelta(days=1100):
            raise forms.ValidationError("So weit im Voraus lässt sich nichts reservieren.")
        return day

    def clean(self):
        data = super().clean()
        missing = [name for name in ("von", "bis") if data.get(name) is None]
        if len(missing) == 1 and missing[0] not in self.errors:
            self.add_error(missing[0], "Bitte geben Sie beide Zeiten ein, oder keine.")
        return data

    @property
    def span(self):
        data = self.cleaned_data
        if data.get("von") is None or data.get("bis") is None:
            return None
        return span(data["datum"], data["von"], data["bis"])


class RequestForm(forms.Form):
    REPEAT = [("", "Nein, einmal"), ("1", "Ja, jede Woche"), ("2", "Ja, alle zwei Wochen")]

    gruppe = forms.ModelChoiceField(
        label="Für wen fragen Sie an?", queryset=UserGroup.objects.none(), widget=forms.RadioSelect, empty_label=None
    )
    datum = day_field(label="Datum")
    von = clock_field(label="Von")
    bis = clock_field(label="Bis", help_text="Nach Mitternacht? Dann gilt die Zeit für die Nacht danach.")
    wiederholen = forms.ChoiceField(label="Regelmässig?", choices=REPEAT, required=False, widget=forms.RadioSelect)
    letztmals = day_field(label="Letztmals am", required=False, help_text="Nur bei regelmässigen Terminen.")
    ferien = forms.ChoiceField(
        label="In den Schulferien?",
        choices=[(Rule.TERM, "Nein, dann fällt der Termin aus"), (Rule.ALWAYS, "Ja, auch in den Ferien")],
        required=False,
        initial=Rule.TERM,
        widget=forms.RadioSelect,
        help_text="Nur bei regelmässigen Terminen.",
    )
    personen = forms.IntegerField(label="Wie viele Personen?", min_value=1, max_value=9999)
    anlass = forms.CharField(label="Was findet statt?", max_length=100, help_text="Zum Beispiel Geburtstag, Training.")
    name = forms.CharField(label="Vor- und Nachname", max_length=100)
    organisation = forms.CharField(label="Verein oder Firma", max_length=100, required=False)
    email = forms.EmailField(label="E-Mail", max_length=254, help_text="Wir schicken Ihnen einen Link zum Stand.")
    telefon = forms.CharField(label="Telefon", max_length=30, help_text="Für kurze Rückfragen.")
    nachricht = forms.CharField(
        label="Bemerkung", max_length=1000, required=False, widget=forms.Textarea(attrs={"rows": 4})
    )

    AUTOCOMPLETE = {"name": "name", "organisation": "organization", "email": "email", "telefon": "tel"}

    def __init__(self, *args, space, house, **kwargs):
        super().__init__(*args, **kwargs)
        self.space, self.house = space, house
        groups = [g for g in UserGroup.objects.filter(may_request=True) if allows(space, g)]
        self.fields["gruppe"].queryset = UserGroup.objects.filter(pk__in=[g.pk for g in groups])
        self.may_repeat = any(g.may_repeat for g in groups)
        if not self.may_repeat:
            for name in ("wiederholen", "letztmals", "ferien"):
                del self.fields[name]
        for name, field in self.fields.items():
            field.error_messages["required"] = "Bitte ausfüllen."
            if name in self.AUTOCOMPLETE:
                field.widget.attrs["autocomplete"] = self.AUTOCOMPLETE[name]
        self.fields["gruppe"].error_messages["required"] = "Bitte wählen Sie etwas aus."
        self.fields["telefon"].widget.input_type = "tel"
        self.fields["email"].error_messages["invalid"] = "Bitte prüfen Sie die Adresse. Beispiel: name@example.org"

    def clean_personen(self):
        people = self.cleaned_data["personen"]
        if self.space.capacity and people > self.space.capacity:
            raise forms.ValidationError(f"In diesem Raum sind höchstens {self.space.capacity} Personen erlaubt.")
        return people

    def clean_anlass(self):
        return " ".join(self.cleaned_data["anlass"].split())

    def clean(self):
        data = super().clean()
        day, begins, ends = data.get("datum"), data.get("von"), data.get("bis")
        if day:
            self._check_day(day)
        if day and begins is not None and ends is not None:
            self._check_time(day, begins, ends)
        if data.get("wiederholen"):
            self._check_repeat(data)
        return data

    def _check_day(self, day):
        today, space = timezone.localdate(), self.space
        first, last = today + timedelta(days=space.min_days), today + timedelta(days=space.max_days)
        if day < today:
            self.add_error("datum", "Dieser Tag ist schon vorbei.")
        elif day < first:
            text = f"Dafür ist es zu spät. Online geht es ab {date_format(first, 'j. F Y')}. Rufen Sie uns an."
            self.add_error("datum", text)
        elif day > last:
            text = f"Das ist zu früh. Anfragen sind bis {date_format(last, 'j. F Y')} möglich."
            self.add_error("datum", text)
        elif closure := self.house.closure(space, day):
            self.add_error("datum", f"Dann ist geschlossen: {closure.reason}.")

    def _check_time(self, day, begins, ends):
        space, (start, end) = self.space, span(day, begins, ends)
        length = (end - start).total_seconds() / 60
        if length < space.min_minutes:
            self.add_error("bis", f"Zu kurz. Möglich sind mindestens {duration(space.min_minutes)}.")
        elif length > space.max_minutes:
            self.add_error("bis", f"Zu lang. Möglich sind höchstens {duration(space.max_minutes)}.")
        elif "datum" not in self.errors and not self.house.is_open(space, start, end):
            hours = self.house.opening(space, day)
            if hours:
                text = " und ".join(
                    f"{timezone.localtime(a):%H.%M} bis {timezone.localtime(b):%H.%M}" for a, b in hours
                )
                self.add_error("von", f"An diesem Tag können Sie den Raum von {text} Uhr benützen.")
            else:
                self.add_error("datum", "An diesem Wochentag ist der Raum geschlossen.")

    def _check_repeat(self, data):
        group, last = data.get("gruppe"), data.get("letztmals")
        if group and not group.may_repeat:
            self.add_error(
                "wiederholen", "Regelmässige Termine gibt es online nicht für diese Gruppe. Rufen Sie uns an."
            )
        if "letztmals" in self.errors:
            return
        if not last:
            self.add_error("letztmals", "Bis wann soll der Termin stattfinden?")
        elif data.get("datum") and last <= data["datum"]:
            self.add_error("letztmals", "Dieser Tag muss nach dem ersten Datum liegen.")
        elif data.get("datum") and (last - data["datum"]).days > MAX_SPAN:
            self.add_error("letztmals", "Möglich ist höchstens ein Jahr.")

    @property
    def problems(self):
        """[(field id, label, text)] for the summary on top."""
        return [
            (self.first_input(name), self.fields[name].label if name in self.fields else "", text)
            for name, texts in self.errors.items()
            for text in texts
        ]

    def first_input(self, name):
        """Where a link to a question leads: a group of choices cannot take the focus, its first choice can."""
        widget = self.fields[name].widget if name in self.fields else None
        return f"id_{name}_0" if isinstance(widget, forms.RadioSelect) else f"f-{name}"

    def request(self, calendar):
        """An unsaved request with the answers."""
        data = self.cleaned_data
        interval = int(data.get("wiederholen") or 0)
        request = RoomRequest(
            space=self.space,
            group=data["gruppe"],
            people=data["personen"],
            starts_on=data["datum"],
            ends_on=data["letztmals"] if interval else data["datum"],
            weekdays=[data["datum"].weekday()],
            interval=interval or 1,
            begins=data["von"],
            ends=data["bis"],
            rule=(data.get("ferien") or Rule.TERM) if interval else Rule.ALWAYS,
            on_public_holidays=not interval,
            calendar=calendar if interval else None,
        )
        keys = {"anlass": "occasion", "telefon": "phone", "nachricht": "message"}
        names = ("name", "organisation", "email", "telefon", "anlass", "nachricht")
        request.data = {keys.get(name, name): data.get(name, "") for name in names}
        return request


def duration(total):
    hours, rest = divmod(total, 60)
    parts = [f"{hours} {'Stunde' if hours == 1 else 'Stunden'}" if hours else "", f"{rest} Minuten" if rest else ""]
    return " ".join(filter(None, parts))
