import re

from django import forms
from django.utils import timezone
from unfold.widgets import (
    UnfoldAdminFileFieldWidget,
    UnfoldAdminIntegerFieldWidget,
    UnfoldAdminRadioSelectWidget,
    UnfoldAdminSelectWidget,
    UnfoldAdminTextareaWidget,
    UnfoldAdminTextInputWidget,
    UnfoldBooleanWidget,
)

from apps.assist.gateway import Answer
from apps.waste.models import WasteType, Zone

from .dates import WEEKDAYS, find_full, make
from .groups import Group, iso, tidy, whole_year

FORMATS = ["%d.%m.%Y", "%d.%m.%y", "%Y-%m-%d"]


class YearForm(forms.Form):
    year = forms.IntegerField(label="Für welches Jahr?", min_value=2020, max_value=2100)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["year"].widget = UnfoldAdminIntegerFieldWidget(attrs={"min": 2020, "max": 2100})
        today = timezone.localdate()
        self.fields["year"].initial = today.year + (today.month >= 7)


class PdfForm(YearForm):
    file = forms.FileField(
        label="Kalender als PDF",
        widget=UnfoldAdminFileFieldWidget(attrs={"accept": "application/pdf,.pdf"}),
        help_text="Höchstens 20 MB. Das PDF wird nicht aufbewahrt.",
    )
    personal = forms.ChoiceField(
        label="Enthält das PDF Personendaten?",
        choices=Answer.choices,
        widget=UnfoldAdminRadioSelectWidget,
        error_messages={"required": "Bitte antworten."},
        help_text="Telefonnummern von Ämtern und Firmen zählen nicht.",
    )
    use_reader = forms.BooleanField(
        label="Dokumentleser verwenden",
        required=False,
        widget=UnfoldBooleanWidget,
        help_text="Nur, wenn das normale Lesen eine Tabelle durcheinanderbringt.",
    )

    def __init__(self, *args, reader="", **kwargs):
        super().__init__(*args, **kwargs)
        if not reader:
            del self.fields["use_reader"]
        self.order_fields(["file", "year", "personal", "use_reader"])

    def clean_file(self):
        file = self.cleaned_data["file"]
        if file.size > 20 * 1024 * 1024:
            raise forms.ValidationError("Das PDF ist zu gross. Möglich sind 20 MB.")
        if b"%PDF-" not in file.read(1024):
            raise forms.ValidationError("Das ist kein PDF.")
        file.seek(0)
        return file


class TextForm(YearForm):
    text = forms.CharField(
        label="Termine",
        max_length=60_000,
        widget=UnfoldAdminTextareaWidget(attrs={"rows": 8}),
        help_text="Eine Zeile pro Abfallart, zum Beispiel aus Word oder Excel.",
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.order_fields(["text", "year"])


class ReaderForm(forms.Form):
    is_public = forms.BooleanField(
        label="Dieses Dokument ist öffentlich oder wird veröffentlicht.",
        required=False,
        widget=UnfoldBooleanWidget,
    )
    seen = forms.BooleanField(
        label="Ich habe jede Seite angesehen. Es stehen keine Privatpersonen darin.",
        required=False,
        widget=UnfoldBooleanWidget,
    )


def _date(label, help_text=""):
    return forms.DateField(
        label=label,
        required=False,
        input_formats=FORMATS,
        widget=UnfoldAdminTextInputWidget(attrs={"placeholder": "TT.MM.JJJJ", "autocomplete": "off"}),
        error_messages={"invalid": "Dieses Datum gibt es nicht. Format: 31.12.2027"},
        help_text=help_text,
    )


class WeeklyForm(forms.Form):
    weekday = forms.TypedChoiceField(
        label="Jede Woche am",
        choices=[("", "–"), *enumerate(WEEKDAYS)],
        coerce=int,
        empty_value=None,
        required=False,
        widget=UnfoldAdminSelectWidget,
    )
    start = _date("Von")
    end = _date("Bis")

    def clean(self):
        data = super().clean()
        if data.get("start") and data.get("end") and data["start"] > data["end"]:
            self.add_error("end", "Das Ende liegt vor dem Anfang.")
        if data.get("weekday") is None and (data.get("start") or data.get("end")):
            self.add_error("weekday", "Bitte einen Wochentag wählen.")
        return data


class ExceptionForm(forms.Form):
    original = _date("Fällt aus am")
    new = _date("Ersatz am")
    reason = forms.CharField(label="Grund", max_length=100, required=False, widget=UnfoldAdminTextInputWidget)

    def clean(self):
        data = super().clean()
        if not self.errors and not data.get("original") and (data.get("new") or data.get("reason")):
            self.add_error("original", "Welcher Tag fällt aus?")
        if data.get("original") and data.get("original") == data.get("new"):
            self.add_error("new", "Das ist derselbe Tag.")
        return data


WeeklyFormSet = forms.formset_factory(WeeklyForm, extra=1, max_num=8)
ExceptionFormSet = forms.formset_factory(ExceptionForm, extra=2, max_num=60)


class GroupForm(forms.Form):
    waste_type = forms.ModelChoiceField(
        label="Abfallart",
        queryset=WasteType.objects.filter(is_collected=True),
        empty_label="Bitte wählen",
        widget=UnfoldAdminSelectWidget,
    )
    zone = forms.ModelChoiceField(
        label="Zone",
        queryset=Zone.objects.all(),
        required=False,
        empty_label="Ganze Gemeinde",
        widget=UnfoldAdminSelectWidget,
    )
    dates = forms.CharField(
        label="Einzelne Sammeltage",
        required=False,
        max_length=6000,
        widget=UnfoldAdminTextareaWidget(attrs={"rows": 4}),
        help_text="Mit Komma oder Zeilenumbruch trennen, zum Beispiel 09.01.2027, 30.01.2027.",
    )
    note = forms.CharField(
        label="Hinweis für Einwohner",
        required=False,
        max_length=160,
        widget=UnfoldAdminTextInputWidget,
        help_text="Erscheint bei den einzelnen Sammeltagen.",
    )

    def __init__(self, *args, year, **kwargs):
        self.year = year
        super().__init__(*args, **kwargs)

    def clean_dates(self):
        result, wrong = [], []
        for part in re.split(r"[,;\n]+", self.cleaned_data["dates"]):
            part = part.strip()
            if not part:
                continue
            found = find_full(part, self.year)
            match = re.fullmatch(r"(\d{4})-(\d\d)-(\d\d)", part)
            day = make(*map(int, match.groups())) if match else found[0][1] if len(found) == 1 else None
            if day:
                result.append(day.isoformat())
            else:
                wrong.append(part[:20])
        if wrong:
            raise forms.ValidationError(f"Kein mögliches Datum: {', '.join(wrong[:5])}.")
        return result


def initial(group):
    """Fills the three forms from a group."""
    weekly = [{"weekday": r["weekday"], "start": iso(r["from"]), "end": iso(r["to"])} for r in group.weekly]
    exceptions = [
        {
            "original": iso(e["original"]) if e["original"] else None,
            "new": iso(e["new"]) if e["new"] else None,
            "reason": e["reason"],
        }
        for e in group.exceptions
    ]
    for row in [*weekly, *exceptions]:
        for key, value in row.items():
            if hasattr(value, "strftime"):
                row[key] = value.strftime("%d.%m.%Y")
    main = {
        "waste_type": group.type_id,
        "zone": group.zone_id,
        "dates": ", ".join(f"{iso(day):%d.%m.%Y}" for day in group.dates),
        "note": group.note,
    }
    return main, weekly, exceptions


def to_group(form, weekly, exceptions, year, before=None):
    waste_type, zone = form.cleaned_data["waste_type"], form.cleaned_data["zone"]
    span = whole_year(year)
    group = Group(
        waste_type.pk,
        waste_type.name,
        zone.pk if zone else None,
        zone.name if zone else "",
        weekly=[
            {
                "weekday": f.cleaned_data["weekday"],
                "from": f.cleaned_data["start"].isoformat() if f.cleaned_data.get("start") else span["from"],
                "to": f.cleaned_data["end"].isoformat() if f.cleaned_data.get("end") else span["to"],
            }
            for f in weekly
            if f.cleaned_data and f.cleaned_data.get("weekday") is not None
        ],
        dates=form.cleaned_data["dates"],
        exceptions=[
            {
                "original": f.cleaned_data["original"].isoformat(),
                "new": f.cleaned_data["new"].isoformat() if f.cleaned_data.get("new") else "",
                "reason": f.cleaned_data["reason"],
                "computed": False,
            }
            for f in exceptions
            if f.cleaned_data and f.cleaned_data.get("original")
        ],
        note=form.cleaned_data["note"],
        lines=before.lines if before else [],
        by_hand=True,
    )
    return tidy(group)
