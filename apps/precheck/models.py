"""The building rules in numbers, as the commune entered them. What people type in is never stored here."""

import hashlib
import json

from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone

from . import matching
from .measures import KINDS, show


def lines(text):
    return list(dict.fromkeys(line.strip() for line in (text or "").splitlines() if line.strip()))


class Measure(models.Model):
    """Name and explanation of one thing that can be measured. The set comes from measures.py."""

    key = models.CharField(max_length=20, unique=True, choices=[(k, k) for k in KINDS], editable=False)
    name = models.CharField("Name", max_length=60, help_text="So, wie es in Ihrer Bauordnung heisst.")
    explanation = models.TextField(
        "So wird gemessen", max_length=400, help_text="Ein bis drei kurze Sätze, wie in Ihrer Bauordnung festgelegt."
    )
    as_percent = models.BooleanField(
        "Grenzwerte in Prozent",
        default=False,
        help_text="Angekreuzt heisst 25 ein Viertel. Sonst schreiben Sie 0.25. Nur für Ziffern.",
    )
    slope_matters = models.BooleanField(
        "Am Hang schaut es die Bauverwaltung an",
        default=False,
        help_text="Dann fragt die Website, ob das Gelände geneigt ist.",
    )
    options = models.TextField("Zur Wahl", blank=True, help_text="Eine Dachform pro Zeile.")
    position = models.PositiveSmallIntegerField("Reihenfolge", default=0)

    class Meta:
        ordering = ["position", "pk"]
        verbose_name = "Mass"
        verbose_name_plural = "Masse"

    def __str__(self):
        return self.name

    @property
    def kind(self):
        return KINDS[self.key]

    @property
    def unit(self):
        """Of the limit. The question can have another one: areas are asked, a ratio is compared."""
        if self.kind.ratio:
            return "%" if self.as_percent else ""
        return self.kind.unit

    @property
    def choices(self):
        return lines(self.options)


class Zone(models.Model):
    name = models.CharField("Zone", max_length=120, help_text="Wie im Zonenplan, zum Beispiel: Wohnzone 2")
    code = models.CharField("Kürzel", max_length=20, blank=True, help_text="Zum Beispiel: W2")
    type_codes = models.CharField(
        "Codes im amtlichen Auszug",
        max_length=200,
        blank=True,
        help_text="Der «TypeCode», mehrere mit Komma. Wenn hier etwas steht, muss der Code des Auszugs dabei sein.",
    )
    aliases = models.TextField(
        "Andere Schreibweisen", blank=True, help_text="Eine pro Zeile, wenn der Auszug die Zone anders nennt."
    )
    url = models.URLField("Link zur Bauordnung", blank=True)
    checked_on = models.DateField("Regeln geprüft am", null=True, editable=False)
    # What exactly was checked. Any change, on whatever way, makes the date worthless.
    checked_sum = models.CharField(max_length=64, blank=True, editable=False)
    is_invented = models.BooleanField(default=False, editable=False)
    position = models.PositiveSmallIntegerField("Reihenfolge", default=0)

    class Meta:
        ordering = ["position", "name"]
        verbose_name = "Zone"
        verbose_name_plural = "Zonen und Regeln"

    def __str__(self):
        return f"{self.name} ({self.code})" if self.code else self.name

    def clean(self):
        for other in Zone.objects.exclude(pk=self.pk):
            if matching.overlap(self, other):
                raise ValidationError(
                    f"Name, Kürzel oder Code gehört schon zur Zone «{other}». So lassen sich die zwei nicht "
                    "unterscheiden."
                )

    def fingerprint(self):
        rows = []
        for rule in self.rules.all():
            m = rule.measure
            rows.append(
                [m.key, m.name, m.explanation, m.as_percent, m.slope_matters, m.choices]
                + [rule.comparison, *(show(n) if n is not None else "" for n in (rule.minimum, rule.maximum))]
                + [lines(rule.allowed), rule.article, rule.url, rule.measured]
                + [sorted(k.pk for k in rule.kinds.all())]
            )
        zone = [self.name, self.code, self.type_codes, self.aliases, self.url]
        text = json.dumps([zone, sorted(rows, key=json.dumps)], ensure_ascii=False)
        return hashlib.sha256(text.encode()).hexdigest()

    @property
    def is_checked(self):
        return bool(self.checked_on and self.checked_sum == self.fingerprint())

    def confirm(self, day=None):
        self.checked_on, self.checked_sum = day or timezone.localdate(), self.fingerprint()
        self.save(update_fields=["checked_on", "checked_sum"])

    def withdraw_if_changed(self):
        """True if there was a check and it no longer counts."""
        if not self.checked_on or self.is_checked:
            return False
        self.checked_on, self.checked_sum = None, ""
        self.save(update_fields=["checked_on", "checked_sum"])
        return True


class Rule(models.Model):
    class Comparison(models.TextChoices):
        MAXIMUM = "max", "Höchstens"
        MINIMUM = "min", "Mindestens"
        RANGE = "range", "Von … bis …"
        LIST = "list", "Nur diese"
        OFFICE = "office", "Nicht in Zahlen, die Bauverwaltung schaut es an"

    zone = models.ForeignKey(Zone, models.CASCADE, related_name="rules")
    measure = models.ForeignKey(Measure, models.PROTECT, related_name="rules", verbose_name="Mass")
    comparison = models.CharField("Regel", max_length=6, choices=Comparison, default=Comparison.MAXIMUM)
    minimum = models.DecimalField("Mindestens", max_digits=10, decimal_places=3, null=True, blank=True)
    maximum = models.DecimalField("Höchstens", max_digits=10, decimal_places=3, null=True, blank=True)
    allowed = models.TextField("Erlaubt", blank=True, help_text="Eine Dachform pro Zeile, wie beim Mass «Dachform».")
    # Explicit, so that a rule never reaches further because a kind was deleted or added.
    kinds = models.ManyToManyField("permits.ProjectKind", related_name="+", verbose_name="Gilt für")
    article = models.CharField("Artikel", max_length=80, help_text="Zum Beispiel: Art. 12 Abs. 2")
    url = models.URLField("Link zum Artikel", blank=True, help_text="Leer: Link der Zone.")
    measured = models.TextField(
        "Hier anders gemessen", max_length=400, blank=True, help_text="Leer: Erklärung des Masses."
    )
    position = models.PositiveSmallIntegerField("Reihenfolge", default=0)

    class Meta:
        ordering = ["position", "pk"]
        verbose_name = "Regel"
        verbose_name_plural = "Regeln"

    def __str__(self):
        if not self.pk:
            return "Regel"
        return f"{self.measure}: {self.text} ({', '.join(k.name for k in self.kinds.all())})"

    @property
    def explanation(self):
        return self.measured.strip() or self.measure.explanation

    @property
    def link(self):
        return self.url or self.zone.url

    @property
    def text(self):
        """In words. Empty when something is missing, then nothing is compared."""
        low, high = (n if n is None else show(n, self.measure.unit) for n in (self.minimum, self.maximum))
        kind = self.Comparison
        if self.comparison == kind.MAXIMUM and high:
            return f"höchstens {high}"
        if self.comparison == kind.MINIMUM and low:
            return f"mindestens {low}"
        if self.comparison == kind.RANGE and low and high:
            return f"{show(self.minimum)} bis {high}"
        if self.comparison == kind.LIST and lines(self.allowed):
            return " oder ".join(filter(None, [", ".join(lines(self.allowed)[:-1]), lines(self.allowed)[-1]]))
        return "nicht in Zahlen festgelegt" if self.comparison == kind.OFFICE else ""

    def clean(self):
        if not self.measure_id:
            return
        kind, choice = self.Comparison, self.measure.kind.choice
        if self.comparison == kind.OFFICE:
            return
        if choice != (self.comparison == kind.LIST):
            text = "Hier passt «Nur diese»." if choice else "«Nur diese» passt nur zur Dachform."
            raise ValidationError({"comparison": text})
        if choice:
            unknown = [name for name in lines(self.allowed) if name not in self.measure.choices]
            if unknown or not lines(self.allowed):
                known = ", ".join(self.measure.choices)
                raise ValidationError({"allowed": f"Bitte nur Dachformen aus der Liste: {known}."})
            return
        needed = {kind.MAXIMUM: ["maximum"], kind.MINIMUM: ["minimum"]}.get(self.comparison, ["minimum", "maximum"])
        errors = {name: "Bitte ausfüllen." for name in needed if getattr(self, name) is None}
        for name in {"minimum", "maximum"} - set(needed):
            if getattr(self, name) is not None:
                errors[name] = "Dieser Wert gehört nicht zu dieser Regel. Bitte leeren."
        for name in needed:
            value = getattr(self, name)
            if value is None:
                continue
            if value < 0:
                errors[name] = "Bitte keine negative Zahl."
            elif self.measure.kind.ratio and self.measure.as_percent and (0 < value < 1 or value > 1000):
                errors[name] = "Dieses Mass steht in Prozent. Schreiben Sie 25 für einen Viertel."
            elif self.measure.kind.ratio and not self.measure.as_percent and value > 10:
                errors[name] = "Dieses Mass ist eine Ziffer. Schreiben Sie 0.25 für einen Viertel."
        if not errors and len(needed) == 2 and self.minimum > self.maximum:
            errors["maximum"] = "Muss grösser sein als «Mindestens»."
        if errors:
            raise ValidationError(errors)
