import hashlib
import json
import secrets
import uuid
from datetime import timedelta

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models, transaction
from django.db.models import Q
from django.urls import reverse
from django.utils import timezone

from apps.core.models import SiteConfig
from apps.forms.models import Submission

from . import storage
from .secret import Secret, SecretModel

DRAFT_DAYS = 60
REMIND_DAYS = 7
LINK_DAYS = 60


class PermitSettings(models.Model):
    """How far this commune goes. Exactly one row."""

    class Level(models.IntegerChoices):
        INQUIRY = 1, "1. Voranfrage: eine Nachricht mit Skizzen, ohne rechtliche Wirkung"
        PREPARED = 2, "2. Vorbereitetes Gesuch: alles online ausfüllen, das unterschriebene PDF kommt auf Papier"
        ELECTRONIC = 3, "3. Ganz elektronisch einreichen (noch nicht verfügbar)"

    level = models.PositiveSmallIntegerField(
        "Was ist online möglich?",
        choices=Level,
        default=Level.INQUIRY,
        help_text="Stufe 3 braucht eine Anerkennung, im Aargau durch den Regierungsrat, und ist noch nicht gebaut.",
    )
    use_portal = models.BooleanField(
        "Gesuche nur über das Portal des Kantons",
        default=False,
        help_text="Dann bleiben hier die Voranfrage und die Liste der Unterlagen.",
    )
    portal_url = models.URLField("Adresse des Portals", blank=True)
    service = models.ForeignKey(
        "services.Service",
        models.SET_NULL,
        null=True,
        blank=True,
        related_name="permit_settings",
        verbose_name="Dienstleistung, die hierher führt",
    )
    postal_address = models.TextField(
        "Postadresse für das unterschriebene Gesuch", blank=True, help_text="Leer: Adresse der Gemeinde."
    )
    copies = models.PositiveSmallIntegerField(
        "Unterschriebene Exemplare", default=1, validators=[MinValueValidator(1), MaxValueValidator(9)]
    )
    notify_email = models.EmailField("Neue Dossiers melden an", blank=True, help_text="Leer: E-Mail der Bauverwaltung.")
    display_place = models.CharField(
        "Auflageort", max_length=200, blank=True, help_text="Vorschlag für amtliche Mitteilungen."
    )
    keep_days = models.PositiveSmallIntegerField(
        "Löschen nach der Übergabe (Tage)", default=90, validators=[MinValueValidator(1), MaxValueValidator(365)]
    )

    class Meta:
        verbose_name = verbose_name_plural = "Einstellungen Baugesuche"
        constraints = [models.CheckConstraint(name="permits_level_is_built", condition=Q(level__in=[1, 2]))]

    def __str__(self):
        return "Einstellungen"

    def clean(self):
        if self.level == self.Level.ELECTRONIC:
            raise ValidationError({"level": "Stufe 3 ist noch nicht verfügbar. Wählen Sie Stufe 1 oder 2."})
        if self.use_portal and not self.portal_url:
            raise ValidationError({"portal_url": "Für das Portal braucht es eine Adresse."})

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)

    @classmethod
    def load(cls):
        return cls.objects.filter(pk=1).first() or cls()

    @property
    def offers_application(self):
        return self.level >= self.Level.PREPARED and not self.use_portal

    @property
    def department(self):
        return SiteConfig.load().building_department

    @property
    def office(self):
        return self.department.name if self.department else "Gemeinde"

    @property
    def recipient(self):
        site = SiteConfig.load()
        return self.notify_email or (self.department.email if self.department else "") or site.email

    @property
    def address_lines(self):
        if self.postal_address.strip():
            return [line.strip() for line in self.postal_address.splitlines() if line.strip()]
        site = SiteConfig.load()
        return [line for line in (site.full_name, self.office, site.address, site.city) if line]


class ProjectKind(models.Model):
    name = models.CharField("Art des Vorhabens", max_length=80)
    examples = models.CharField("Beispiele", max_length=200, blank=True, help_text="Alltagswörter: Wintergarten, Zaun.")
    position = models.PositiveSmallIntegerField("Reihenfolge", default=0)
    is_active = models.BooleanField("Zur Wahl", default=True)
    checked_on = models.DateField(
        "Liste geprüft am",
        null=True,
        blank=True,
        help_text="Solange leer, steht auf der Website, dass die Liste ein Vorschlag ist.",
    )

    class Meta:
        ordering = ["position", "pk"]
        verbose_name = "Art des Vorhabens"
        verbose_name_plural = "Arten und Unterlagen"

    def __str__(self):
        return self.name


class Requirement(models.Model):
    class Needed(models.TextChoices):
        ALWAYS = "always", "Immer"
        MAYBE = "maybe", "Je nach Vorhaben"

    kind = models.ForeignKey(ProjectKind, models.CASCADE, related_name="requirements")
    name = models.CharField("Unterlage", max_length=120)
    help_text = models.CharField("Was ist das?", max_length=240, blank=True)
    needed = models.CharField("Nötig", max_length=6, choices=Needed, default=Needed.ALWAYS)
    who_helps = models.CharField("Wer hilft?", max_length=120, blank=True)
    is_plan = models.BooleanField("Plan mit Massstab", default=False)
    position = models.PositiveSmallIntegerField("Reihenfolge", default=0)

    class Meta:
        ordering = ["position", "pk"]
        verbose_name = "Unterlage"
        verbose_name_plural = "Nötige Unterlagen"

    def __str__(self):
        return self.name


def new_token():
    return secrets.token_urlsafe(32)


def hashed(token):
    """The database only knows this and the encrypted link. Neither opens anything without the key."""
    return hashlib.sha256(token.encode()).hexdigest()


def expiry(days):
    return timezone.localdate() + timedelta(days=days)


class DossierQuerySet(models.QuerySet):
    def live(self):
        """Every view must use this. Overdue dossiers are gone, even when the nightly task did not run."""
        return self.exclude(delete_on__lte=timezone.localdate())

    def received(self):
        """What the commune may see. Drafts belong to the people who write them."""
        return self.live().exclude(status=Dossier.Status.DRAFT)


class Dossier(SecretModel):
    """Always personal data, with a date of its own like form entries. Only the reference number is readable."""

    class Status(models.TextChoices):
        DRAFT = "draft", "Entwurf"
        NEW = "new", "Neu"
        REVIEW = "review", "In Prüfung"
        WAITING = "waiting", "Unterlagen verlangt"
        DONE = "done", "Erledigt"

    # Name of the folder with the files. Random, so it says nothing and is never used twice.
    room = models.UUIDField(unique=True, default=uuid.uuid4, editable=False)
    level = models.PositiveSmallIntegerField("Art", choices=[(1, "Voranfrage"), (2, "Baugesuch")])
    reference = models.CharField("Referenznummer", max_length=8, unique=True, default=Submission.new_reference)
    status = models.CharField("Stand", max_length=10, choices=Status, default=Status.DRAFT)
    token_hash = models.CharField(max_length=64, unique=True, editable=False)
    token_encrypted = models.BinaryField(default=b"")
    link_until = models.DateField(editable=False)
    data_encrypted = models.BinaryField(default=b"")
    note_encrypted = models.BinaryField(default=b"")
    created_at = models.DateTimeField("Begonnen", default=timezone.now, editable=False)
    submitted_at = models.DateTimeField("Eingegangen", null=True, editable=False)
    signed_on = models.DateField(
        "Unterschriebenes Exemplar erhalten am", null=True, blank=True, help_text="Erst damit ist das Gesuch gültig."
    )
    downloaded_at = models.DateTimeField("Heruntergeladen", null=True, editable=False)
    handed_over_on = models.DateField("Übergeben am", null=True, editable=False)
    reminded_at = models.DateTimeField(null=True, editable=False)
    delete_on = models.DateField("Wird gelöscht am", null=True, editable=False)
    notice = models.ForeignKey("notices.Notice", models.SET_NULL, null=True, editable=False, related_name="+")

    token = Secret("token_encrypted")
    data = Secret("data_encrypted", dict)
    note = Secret("note_encrypted")

    objects = DossierQuerySet.as_manager()

    class Meta:
        ordering = ["-submitted_at"]
        verbose_name = "Baudossier"
        verbose_name_plural = "Baudossiers"

    def __str__(self):
        return self.reference_text

    @property
    def reference_text(self):
        return f"{self.reference[:4]}-{self.reference[4:]}"

    @property
    def is_draft(self):
        return self.status == self.Status.DRAFT

    @property
    def is_application(self):
        return self.level == 2

    def renew_link(self, days=LINK_DAYS):
        self.token = new_token()
        self.token_hash = hashed(self.token)
        self.link_until = expiry(days)

    def touch(self):
        """Only saving counts. Opening does not, because mail programs open links on their own."""
        if self.is_draft:
            self.delete_on = expiry(DRAFT_DAYS)
            self.link_until = expiry(DRAFT_DAYS)
            self.reminded_at = None

    def private_path(self):
        """Not get_absolute_url: Django shows that address to all staff, without asking for any permission."""
        return reverse("permit", args=[self.token])

    @property
    def link(self):
        return f"{settings.SITE_URL}{self.private_path()}"

    @property
    def email(self):
        return self.data.get("fields", {}).get("email") or self.data.get("email", "")

    def erase(self):
        """Called by apps.core.personal_data.erase. The keys go with the rows, the files right after."""
        self.delete()
        transaction.on_commit(lambda: storage.remove_all(self.room))


class DossierFile(SecretModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    dossier = models.ForeignKey(Dossier, models.CASCADE, related_name="files")
    # Empty: other documents. A requirement that was deleted later leaves its files there as well.
    requirement = models.ForeignKey(Requirement, models.SET_NULL, null=True, blank=True, related_name="+")
    name_encrypted = models.BinaryField()
    key_encrypted = models.BinaryField(default=b"")
    hints_encrypted = models.BinaryField(default=b"")
    content_type = models.CharField(max_length=40, blank=True)
    size = models.PositiveIntegerField()
    parts = models.PositiveIntegerField(default=0)
    mark = models.CharField(max_length=64, blank=True)
    sha256 = models.CharField(max_length=64, blank=True)
    is_complete = models.BooleanField(default=False)
    # Part of what was sent. From then on nobody can remove it.
    is_sent = models.BooleanField(default=False)
    created_at = models.DateTimeField(default=timezone.now)

    name = Secret("name_encrypted")
    key_text = Secret("key_encrypted")
    info = Secret("hints_encrypted", dict)

    class Meta:
        ordering = ["created_at", "pk"]
        verbose_name = "Datei"
        verbose_name_plural = "Dateien"

    def __str__(self):
        return f"Datei {self.pk}"

    @property
    def key(self):
        return bytes.fromhex(self.key_text)


class Snapshot(models.Model):
    """Exactly what was sent, and when. A trigger in the database refuses every change."""

    dossier = models.ForeignKey(Dossier, models.CASCADE, related_name="snapshots")
    number = models.PositiveSmallIntegerField("Nummer")
    sent_at = models.DateTimeField("Gesendet")
    content_encrypted = models.BinaryField()
    sha256 = models.CharField("Prüfsumme", max_length=64)
    pdf_encrypted = models.BinaryField()
    pdf_sha256 = models.CharField(max_length=64)

    class Meta:
        ordering = ["number"]
        verbose_name = "Eingang"
        verbose_name_plural = "Eingänge"
        constraints = [models.UniqueConstraint(fields=["dossier", "number"], name="permits_snapshot_number")]

    def __str__(self):
        return f"{self.number}. Eingang"

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise TypeError("A snapshot never changes.")
        super().save(*args, **kwargs)

    @staticmethod
    def canonical(content):
        """The same content always gives the same checksum."""
        return json.dumps(content, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()


class DocumentRequest(SecretModel):
    """What the building office still needs. The text is only shown behind the link, never in a mail."""

    dossier = models.ForeignKey(Dossier, models.CASCADE, related_name="requests")
    text_encrypted = models.BinaryField()
    created_at = models.DateTimeField(default=timezone.now)
    answered_at = models.DateTimeField(null=True)

    text = Secret("text_encrypted")

    class Meta:
        ordering = ["created_at"]
        verbose_name = "Nachforderung"
        verbose_name_plural = "Nachforderungen"

    def __str__(self):
        return f"Nachforderung {self.pk}"


class Mail(models.Model):
    """The database is the queue, so nothing is lost when Redis or the mail server is down."""

    class Kind(models.TextChoices):
        LINK = "link", "Link"
        REMINDER = "reminder", "Erinnerung"
        RECEIVED = "received", "Bestätigung"
        OFFICE = "office", "Meldung an das Bauamt"
        REQUEST = "request", "Nachforderung"
        NOT_DOWNLOADED = "not_downloaded", "Warnung vor dem Löschen"

    dossier = models.ForeignKey(Dossier, models.CASCADE, related_name="mails")
    kind = models.CharField(max_length=16, choices=Kind)
    created_at = models.DateTimeField(default=timezone.now)
    sent_at = models.DateTimeField(null=True)

    class Meta:
        verbose_name = "Mail"
        verbose_name_plural = "Mails"

    def __str__(self):
        return f"{self.get_kind_display()} {self.pk}"


class PreparedDraft(SecretModel):
    """Values from an assistant. They wait for one day and only become a dossier when the person saves them."""

    token_hash = models.CharField(max_length=64, unique=True)
    values_encrypted = models.BinaryField()
    expires_at = models.DateTimeField()

    values = Secret("values_encrypted", dict)

    class Meta:
        verbose_name = "Vorbereiteter Entwurf"
        verbose_name_plural = "Vorbereitete Entwürfe"

    def __str__(self):
        return f"Entwurf {self.pk}"
