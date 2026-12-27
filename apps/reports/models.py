"""Reports about damage to public infrastructure.

What is public at once: category, rough place on the map, street and state. Text and photos only after a clerk
released them. Who reported it is never public. Public pages read reports only through `Report.objects.public()`.
"""

from datetime import timedelta

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Q
from django.urls import reverse
from django.utils import timezone

from apps.core.models import SiteConfig
from apps.forms.models import Submission
from apps.permits.secret import Secret, SecretModel
from apps.rooms.models import hashed, new_token

# Metres. The public point is the middle of a square of this size, so that it does not name a single house.
PUBLIC_GRID = 20


def days(name, default, most, help_text):
    limits = [MinValueValidator(1), MaxValueValidator(most)]
    return models.PositiveSmallIntegerField(name, default=default, validators=limits, help_text=help_text)


class ReportSettings(models.Model):
    """Exactly one row. Holds the answers to what each commune may see differently."""

    service = models.ForeignKey(
        "services.Service",
        models.SET_NULL,
        null=True,
        blank=True,
        related_name="report_settings",
        verbose_name="Dienstleistung, die hierher führt",
    )
    department = models.ForeignKey(
        "directory.Department",
        models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name="Zuständig",
        help_text="Für alle Kategorien ohne eigene Stelle.",
    )
    answer_days = days("Wir schauen eine Meldung an innert (Arbeitstage)", 5, 60, "Steht auf der Website.")
    show_at_once = models.BooleanField(
        "Neue Meldungen sofort zeigen",
        default=True,
        help_text="Öffentlich sind dann Kategorie, ungefährer Ort und Stand. Text und Fotos geben Sie immer zuerst "
        "frei. Ohne Häkchen erscheint eine Meldung erst, wenn Sie sie öffentlich zeigen.",
    )
    takes_photos = models.BooleanField("Fotos möglich", default=True)
    public_days = days("Erledigte Meldungen zeigen (Tage)", 30, 365, "Danach sind sie nicht mehr öffentlich.")
    keep_days = days(
        "Meldungen löschen nach (Tage)",
        90,
        730,
        "Gezählt ab «Erledigt». Dann gehen Text, Fotos und Kontakt endgültig weg. Gilt für Meldungen, die Sie ab jetzt "
        "abschliessen.",
    )
    contact_days = days(
        "Kontakt spätestens löschen nach (Tage)",
        365,
        730,
        "Gezählt ab Eingang, auch wenn die Meldung noch offen ist.",
    )
    not_ours = models.TextField(
        "Wofür andere zuständig sind",
        max_length=1000,
        blank=True,
        help_text="Zum Beispiel Kantonsstrassen, mit Telefonnummer. Ein Punkt pro Zeile. Steht auf der Startseite "
        "der Meldungen.",
    )

    class Meta:
        verbose_name = verbose_name_plural = "Einstellungen Schadenmeldungen"

    def __str__(self):
        return "Einstellungen"

    def clean(self):
        if self.public_days and self.keep_days and self.public_days > self.keep_days:
            raise ValidationError({"public_days": "Das kann nicht länger sein als die Frist bis zum Löschen."})

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)

    @classmethod
    def load(cls):
        return cls.objects.filter(pk=1).first() or cls()

    @property
    def not_ours_list(self):
        return [line.strip() for line in self.not_ours.splitlines() if line.strip()]

    def get_absolute_url(self):
        return reverse("reports")

    def search_document(self):
        """The page itself. Single reports are not in the search: they come and go, and say little."""
        from apps.core.modules import is_enabled

        if not is_enabled("reports"):
            return None
        names = Category.objects.filter(is_active=True).values_list("name", flat=True)
        return {
            "kind": "Online",
            "title": "Schaden melden",
            "summary": "Defekte Lampe, Schlagloch, Abfall: auf der Karte melden und sehen, was schon gemeldet ist",
            "keywords": f"{', '.join(names)}, Strassenlampe, Schlagloch, kaputt, defekt, Vandalismus, Mängelmelder",
            "boost": 0.6,
        }


class Category(models.Model):
    name = models.CharField("Name", max_length=60, unique=True)
    help_text = models.CharField("Beispiele", max_length=120, blank=True, help_text="Lampe brennt nicht, flackert.")
    department = models.ForeignKey(
        "directory.Department",
        models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name="Zuständig",
        help_text="Erhält neue Meldungen per E-Mail. Leer: die Stelle aus den Einstellungen.",
    )
    notify_email = models.EmailField("Andere E-Mail", blank=True, help_text="Leer: E-Mail der zuständigen Stelle.")
    is_active = models.BooleanField("Zur Auswahl", default=True)
    position = models.PositiveSmallIntegerField("Reihenfolge", default=0)

    class Meta:
        ordering = ["position", "name"]
        verbose_name = "Kategorie"
        verbose_name_plural = "Kategorien"

    def __str__(self):
        return self.name

    @property
    def office(self):
        return self.department or ReportSettings.load().department

    @property
    def recipient(self):
        office = self.office
        return self.notify_email or (office.email if office else "") or SiteConfig.load().email


class ReportQuerySet(models.QuerySet):
    def live(self):
        """Every view must use this. Overdue reports are gone, even when the nightly task did not run."""
        return self.exclude(delete_on__lte=timezone.localdate())

    def public(self):
        since = timezone.localdate() - timedelta(days=ReportSettings.load().public_days)
        return self.live().filter(Q(closed_on=None) | Q(closed_on__gt=since), is_public=True)


class Report(SecretModel):
    class Status(models.TextChoices):
        NEW = "new", "Eingegangen"
        PROGRESS = "progress", "In Arbeit"
        DONE = "done", "Erledigt"
        PASSED_ON = "passed_on", "Weitergeleitet"
        NO_ACTION = "no_action", "Keine Massnahme"

    OPEN = (Status.NEW, Status.PROGRESS)

    category = models.ForeignKey(Category, models.PROTECT, related_name="reports", verbose_name="Kategorie")
    status = models.CharField("Stand", max_length=10, choices=Status, default=Status.NEW)
    # LV95, whole metres. Empty if somebody only described the place. Public pages use `public_point`.
    east = models.IntegerField(null=True, blank=True)
    north = models.IntegerField(null=True, blank=True)
    street = models.CharField("Strasse", max_length=120, blank=True, help_text="Aus dem Adressregister, ohne Nummer.")
    is_public = models.BooleanField("Öffentlich", default=False)
    # Written or checked by a clerk. Empty: nothing released.
    public_text = models.TextField("Öffentlicher Text", max_length=1000, blank=True)
    answer = models.TextField("Antwort", max_length=1000, blank=True)
    seen_count = models.PositiveIntegerField("Auch gesehen", default=0)

    reference = models.CharField("Referenznummer", max_length=8, unique=True, default=Submission.new_reference)
    # One per opened form, so that sending twice does not create two reports.
    nonce = models.CharField(max_length=32, unique=True, null=True, editable=False)
    token_hash = models.CharField(max_length=64, unique=True, editable=False)
    token_encrypted = models.BinaryField(default=b"")
    data_encrypted = models.BinaryField(default=b"")
    contact_encrypted = models.BinaryField(default=b"")
    note_encrypted = models.BinaryField(default=b"")
    created_at = models.DateTimeField("Eingegangen", default=timezone.now, editable=False)
    closed_on = models.DateField("Abgeschlossen am", null=True, editable=False)
    delete_on = models.DateField("Wird gelöscht am", null=True, editable=False)
    contact_until = models.DateField("Kontakt wird gelöscht am", editable=False)

    token = Secret("token_encrypted")
    data = Secret("data_encrypted", dict)  # text, place
    all_contact = Secret("contact_encrypted", dict)  # name, email, phone. Read it through `contact`.
    note = Secret("note_encrypted")

    objects = ReportQuerySet.as_manager()

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Meldung"
        verbose_name_plural = "Meldungen"

    def __str__(self):
        return self.reference_text

    @property
    def reference_text(self):
        return f"{self.reference[:4]}-{self.reference[4:]}"

    @property
    def is_open(self):
        return self.status in self.OPEN

    @property
    def is_on_map(self):
        return self.east is not None and self.north is not None

    @property
    def public_point(self):
        """Always the same for the same place. Chance would give the exact place away to whoever asks often enough."""
        return tuple(value // PUBLIC_GRID * PUBLIC_GRID + PUBLIC_GRID // 2 for value in (self.east, self.north))

    @property
    def title(self):
        """For everybody, so without anything a person typed."""
        return f"{self.category}, {self.street}" if self.street else str(self.category)

    @property
    def contact(self):
        """Gone on its day, even when the nightly task did not run."""
        return self.all_contact if self.contact_until > timezone.localdate() else {}

    def pii_texts(self):
        return [("Text", self.public_text), ("Antwort", self.answer)]

    def renew_link(self):
        self.token = new_token()
        self.token_hash = hashed(self.token)

    def public_path(self):
        """Not get_absolute_url: most reports in the admin have parts that are not public, or are not public at all."""
        return reverse("report", args=[self.pk])

    def private_path(self):
        """Works as a key, so it may never be get_absolute_url: Django shows that address to all staff."""
        return reverse("report_status", args=[self.token])

    @property
    def link(self):
        return f"{settings.SITE_URL}{self.private_path()}"

    def erase(self):
        """Called by apps.core.personal_data.erase. The photos go along."""
        self.delete()


class ReportPhoto(models.Model):
    """Only our own small copies, see photos.py. In the database, so they can neither be served by accident nor
    outlive the report. Without a report it belongs to a form that was sent back, and is deleted after a day."""

    report = models.ForeignKey(Report, models.CASCADE, null=True, related_name="photos")
    small_encrypted = models.BinaryField()
    large_encrypted = models.BinaryField()
    is_public = models.BooleanField(default=False)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["pk"]
        verbose_name = "Foto"
        verbose_name_plural = "Fotos"

    def __str__(self):
        return f"Foto {self.pk}"
