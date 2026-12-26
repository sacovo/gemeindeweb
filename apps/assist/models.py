from dataclasses import dataclass, field
from urllib.parse import urlsplit

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator, URLValidator
from django.db import models
from django.db.models import Q, Sum
from django.db.models.functions import Coalesce
from django.utils import timezone


class Region(models.TextChoices):
    LOCAL = "local", "Eigener Server"
    SWISS = "ch", "Schweiz"
    EU = "eu", "EU"
    OTHER = "other", "Anderes Land"


PROVIDERS = {"infomaniak.com": "Infomaniak", "mistral.ai": "Mistral AI"}


@dataclass(frozen=True)
class Target:
    """Where a request goes."""

    url: str
    model: str
    region: str
    # The key belongs to the address in the environment. Another address in the settings does not get it.
    key_address: str = field(repr=False)
    _key: str = field(repr=False)

    @property
    def host(self):
        return urlsplit(self.url).hostname or ""

    @property
    def key(self):
        ours, wanted = urlsplit(self.key_address), urlsplit(self.url)
        same = (ours.scheme, ours.hostname, ours.port) == (wanted.scheme, wanted.hostname, wanted.port)
        return self._key if same and ours.hostname else ""

    @property
    def is_complete(self):
        return bool(self.url and self.model and self.region)

    @property
    def promises_no_place(self):
        """Mistral commits to the EU only for its own address there."""
        return self.host == "api.mistral.ai" and self.region != Region.OTHER

    def __str__(self):
        name = next((n for domain, n in PROVIDERS.items() if self.host.endswith(domain)), self.host)
        return f"{name}, {Region(self.region).label}" if self.region else name


class Role(models.TextChoices):
    WRITER = "writer", "Anbieter für Texte"
    READER = "reader", "Dokumentleser"


class AssistSettings(models.Model):
    """One row. The key is not here: it only comes from the environment."""

    is_on = models.BooleanField(
        "KI-Hilfe eingeschaltet", default=False, help_text="Ausschalten stoppt sofort alles, auch laufende Aufträge."
    )
    address = models.CharField(
        "Adresse des Anbieters",
        max_length=300,
        blank=True,
        validators=[URLValidator(["https", "http"])],
        help_text="Leer: die Adresse aus der Umgebung (AI_BASE_URL).",
    )
    model = models.CharField(
        "Modell", max_length=120, blank=True, help_text="Leer: das Modell aus der Umgebung (AI_MODEL)."
    )
    region = models.CharField(
        "Wo rechnet der Anbieter?",
        max_length=10,
        choices=Region.choices,
        blank=True,
        help_text="Laut Vertrag. Davon hängt ab, welche Texte ihn erreichen dürfen.",
    )
    reader_on = models.BooleanField(
        "Dokumentleser einschalten",
        default=False,
        help_text="Für Scans und schwierige Tabellen. Ein zweiter Anbieter erhält dann das ganze Dokument.",
    )
    reader_address = models.CharField(
        "Adresse des Dokumentlesers",
        max_length=300,
        blank=True,
        validators=[URLValidator(["https", "http"])],
        help_text="Leer: die Adresse aus der Umgebung (AI_READER_BASE_URL).",
    )
    reader_model = models.CharField(
        "Modell des Dokumentlesers", max_length=120, blank=True, help_text="Leer: AI_READER_MODEL aus der Umgebung."
    )
    reader_region = models.CharField("Wo rechnet der Dokumentleser?", max_length=10, choices=Region.choices, blank=True)
    public_elsewhere = models.BooleanField(
        "Öffentliche Inhalte auch ausserhalb der EU",
        default=False,
        help_text="Zum Beispiel ein Abfallkalender, der schon auf der Website steht.",
    )
    monthly_requests = models.PositiveIntegerField(
        "Höchstens Anfragen pro Monat", default=100, validators=[MinValueValidator(1)]
    )
    monthly_tokens = models.PositiveIntegerField(
        "Höchstens Tokens pro Monat",
        default=500_000,
        validators=[MinValueValidator(1000)],
        help_text="Ein Abfallkalender braucht etwa 2000 bis 4000.",
    )

    class Meta:
        verbose_name = verbose_name_plural = "KI-Hilfe"

    def __str__(self):
        return "KI-Hilfe"

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)

    @classmethod
    def load(cls):
        return cls.objects.filter(pk=1).first() or cls()

    def clean(self):
        errors = {}
        for on, prefix, name in ((self.is_on, "", "Anbieter"), (self.reader_on, "reader_", "Dokumentleser")):
            target = self.reader if prefix else self.writer
            if on and not target.region:
                errors[f"{prefix}region"] = "Bitte angeben, bevor Sie einschalten."
            if on and not target.url:
                errors[f"{prefix}address"] = f"Für den {name} ist keine Adresse bekannt, auch nicht aus der Umgebung."
            if on and not target.model:
                errors[f"{prefix}model"] = f"Für den {name} ist kein Modell bekannt, auch nicht aus der Umgebung."
            if on and target.promises_no_place:
                errors[f"{prefix}region"] = (
                    "Diese Adresse sagt keinen Ort zu. Mit api.eu.mistral.ai bleibt es in der EU."
                )
        if errors:
            raise ValidationError(errors)

    @property
    def writer(self):
        """The provider that reads text and answers."""
        return Target(
            (self.address or settings.AI_BASE_URL).rstrip("/"),
            self.model or settings.AI_MODEL,
            self.region,
            settings.AI_BASE_URL,
            settings.AI_API_KEY,
        )

    @property
    def reader(self):
        """The provider that turns pages into text."""
        return Target(
            (self.reader_address or settings.AI_READER_BASE_URL).rstrip("/"),
            self.reader_model or settings.AI_READER_MODEL,
            self.reader_region,
            settings.AI_READER_BASE_URL,
            settings.AI_READER_KEY,
        )

    def target(self, role):
        return self.reader if role == Role.READER else self.writer

    @property
    def is_ready(self):
        return self.is_on and self.writer.is_complete

    @property
    def reader_is_ready(self):
        return self.is_on and self.reader_on and self.reader.is_complete


class Release(models.Model):
    """What a commune recorded before more than public content may go to a provider in Switzerland or the EU.

    Checked at the moment of each request. Sensitive data is not a level here, and never becomes one.
    """

    class Level(models.TextChoices):
        INTERNAL = "internal", "Interne Entwürfe ohne Personendaten"
        PERSONAL = "personal", "Auch gewöhnliche Personendaten"

    class Storage(models.TextChoices):
        NONE = "none", "Keine Speicherung"
        DAYS = "days", "Für eine bestimmte Zahl von Tagen"

    role = models.CharField("Gilt für", max_length=10, choices=Role.choices, unique=True)
    level = models.CharField("Freigegeben sind", max_length=10, choices=Level.choices)
    signed_on = models.DateField("Vertrag unterschrieben am", null=True)
    valid_until = models.DateField("Vertrag gültig bis", null=True, help_text="Der letzte Tag zählt noch.")
    filed_at = models.CharField("Vertrag abgelegt unter", max_length=200, help_text="Zum Beispiel die Aktennummer.")
    no_training = models.BooleanField("Der Vertrag schliesst Training mit unseren Daten aus", default=False)
    storage = models.CharField("Speicherung beim Anbieter", max_length=5, choices=Storage.choices)
    storage_days = models.PositiveSmallIntegerField("Anzahl Tage", null=True, blank=True)
    places_checked_on = models.DateField("Länder und Unterauftragnehmer geprüft am", null=True)
    assessed_on = models.DateField("Folgenabschätzung gemacht am", null=True)
    assessed_by = models.CharField("Folgenabschätzung gemacht von", max_length=120)
    # What was released. Another address or country is another provider
    address = models.CharField("Adresse", max_length=300, editable=False)
    region = models.CharField("Ort", max_length=10, choices=Region.choices, editable=False)
    withdrawn_at = models.DateTimeField("Zurückgezogen", null=True, editable=False)

    class Meta:
        verbose_name = "Freigabe"
        verbose_name_plural = "Freigaben"

    def __str__(self):
        return f"Freigabe {self.get_role_display()}"

    def missing(self, today=None):
        """Names of the entries that are missing or do not hold (yet)."""
        today = today or timezone.localdate()
        past = ("signed_on", "places_checked_on", "assessed_on")
        names = [name for name in past if not getattr(self, name) or getattr(self, name) > today]
        names += [name for name in ("valid_until",) if not self.valid_until]
        names += [name for name in ("filed_at", "assessed_by") if not getattr(self, name).strip()]
        if not self.no_training:
            names.append("no_training")
        if self.storage not in self.Storage.values:
            names.append("storage")
        elif self.storage == self.Storage.DAYS and not self.storage_days:
            names.append("storage_days")
        return names

    def problem(self, target, today=None):
        """Why this release does not hold for a provider, in words, or an empty text."""
        today = today or timezone.localdate()
        if self.withdrawn_at:
            return "zurückgezogen"
        if self.region not in (Region.SWISS, Region.EU) or self.level not in self.Level.values:
            return "nur in der Schweiz oder der EU möglich"
        if (self.address, self.region) != (target.url, target.region):
            return "Adresse oder Land haben geändert"
        if self.missing(today):
            fields = [self._meta.get_field(name).verbose_name for name in self.missing(today)]
            return f"unvollständig: {', '.join(fields)}"
        if self.valid_until < today:
            return f"Vertrag abgelaufen am {self.valid_until:%d.%m.%Y}"
        return ""

    def withdraw(self, user, why):
        if not self.withdrawn_at:
            self.withdrawn_at = timezone.now()
            self.save(update_fields=["withdrawn_at"])
            ReleaseLog.objects.create(user=user, role=self.role, action=ReleaseLog.Action.WITHDRAWN, detail=why)

    @classmethod
    def withdraw_moved(cls, config, user):
        """Another address or country: the release is over, also if somebody changes it back later."""
        for release in cls.objects.filter(withdrawn_at=None):
            target = config.target(release.role)
            if (release.address, release.region) != (target.url, target.region):
                release.withdraw(user, "Adresse oder Land geändert")


class ReleaseLog(models.Model):
    class Action(models.TextChoices):
        RELEASED = "released", "Freigegeben"
        CHANGED = "changed", "Geändert"
        WITHDRAWN = "withdrawn", "Zurückgezogen"

    at = models.DateTimeField("Zeit", auto_now_add=True)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, models.SET_NULL, null=True, blank=True, related_name="+", verbose_name="Person"
    )
    role = models.CharField("Gilt für", max_length=10, choices=Role.choices)
    action = models.CharField("Was", max_length=10, choices=Action.choices)
    detail = models.CharField("Angaben", max_length=600, blank=True)

    class Meta:
        ordering = ["-at", "-pk"]
        verbose_name = "Protokoll der Freigaben"
        verbose_name_plural = "Protokoll der Freigaben"

    def __str__(self):
        return f"{self.get_action_display()}: {self.get_role_display()}"


class CallQuerySet(models.QuerySet):
    def this_month(self):
        start = timezone.localtime().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        return self.filter(at__gte=start)

    def sent(self):
        return self.exclude(result=Call.Result.REFUSED)

    def used(self):
        """(requests, tokens) that count towards the limits."""
        rows = (
            self.this_month()
            .sent()
            .aggregate(
                requests=Coalesce(Sum("attempts"), 0),
                tokens=Coalesce(Sum("tokens_in"), 0) + Coalesce(Sum("tokens_out"), 0),
            )
        )
        return rows["requests"], rows["tokens"]


class Call(models.Model):
    """What went out, never the content: neither the text nor the answer nor what a check found."""

    class Result(models.TextChoices):
        SENT = "sent", "Unterwegs"
        OK = "ok", "Beantwortet"
        FAILED = "failed", "Fehlgeschlagen"
        REFUSED = "refused", "Nicht gesendet"

    at = models.DateTimeField("Zeit", auto_now_add=True, db_index=True)
    task = models.CharField("Aufgabe", max_length=40)
    host = models.CharField("Anbieter", max_length=200, blank=True)
    model = models.CharField("Modell", max_length=120, blank=True)
    region = models.CharField("Ort", max_length=10, choices=Region.choices, blank=True)
    data_class = models.CharField("Art der Daten", max_length=12, blank=True)
    size = models.PositiveIntegerField("Zeichen", default=0)
    pages = models.PositiveSmallIntegerField("Seiten", default=0)
    attempts = models.PositiveSmallIntegerField("Versuche", default=0)
    # An estimate until the provider reports the real number
    tokens_in = models.PositiveIntegerField("Tokens gesendet", default=0)
    tokens_out = models.PositiveIntegerField("Tokens erhalten", default=0)
    milliseconds = models.PositiveIntegerField("Dauer (ms)", default=0)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, models.SET_NULL, null=True, blank=True, related_name="+", verbose_name="Person"
    )
    result = models.CharField("Ergebnis", max_length=10, choices=Result.choices)
    # A fixed code, see gateway.REASONS
    reason = models.CharField("Grund", max_length=30, blank=True)

    objects = CallQuerySet.as_manager()

    class Meta:
        ordering = ["-at", "-pk"]
        verbose_name = "KI-Anfrage"
        verbose_name_plural = "KI-Anfragen"

    def __str__(self):
        return f"{self.task} {timezone.localtime(self.at):%d.%m.%Y %H.%M}"


class CalendarImport(models.Model):
    """A new waste calendar on its way to the collection plans.

    The PDF itself is not kept, only the lines with dates, without names and phone numbers. For a scan there are
    pictures of the pages as well, because the clerk has to compare them.
    """

    class State(models.TextChoices):
        ASKING = "asking", "Frage offen"
        READING = "reading", "Wird gelesen"
        REVIEW = "review", "Zu prüfen"
        APPLIED = "applied", "Übernommen"
        UNDONE = "undone", "Rückgängig gemacht"

    class Origin(models.TextChoices):
        PDF = "pdf", "PDF"
        TEXT = "text", "Eingefügter Text"
        HAND = "hand", "Von Hand"

    year = models.PositiveSmallIntegerField("Jahr")
    state = models.CharField("Stand", max_length=10, choices=State.choices, default=State.REVIEW)
    origin = models.CharField("Quelle", max_length=5, choices=Origin.choices)
    # Name of the model that made the proposal. Empty: read with rules, or typed.
    proposed_by = models.CharField("Vorschlag von", max_length=120, blank=True)
    has_personal_data = models.BooleanField(default=False)
    notice = models.CharField(max_length=400, blank=True)
    source = models.JSONField(default=dict)
    # Only while the document reader needs it, see services.forget_document()
    document = models.BinaryField(null=True)
    is_scan = models.BooleanField(default=False)
    groups = models.JSONField(default=list)
    # Everything needed to undo: {group key: plans and dates before}
    before = models.JSONField(default=dict)
    # Fingerprint of the plans right after applying, to notice later changes
    after = models.JSONField(default=dict)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, models.SET_NULL, null=True, related_name="+", verbose_name="Von"
    )
    created_at = models.DateTimeField("Begonnen", auto_now_add=True)
    applied_at = models.DateTimeField("Übernommen", null=True)

    class Meta:
        ordering = ["-created_at", "-pk"]
        verbose_name = "Kalender-Import"
        verbose_name_plural = "Kalender einlesen"
        constraints = [models.CheckConstraint(condition=Q(year__gte=2020, year__lte=2100), name="import_year")]

    def __str__(self):
        return f"Abfallkalender {self.year}"

    @classmethod
    def last_applied(cls):
        return cls.objects.filter(state=cls.State.APPLIED).order_by("-applied_at").first()


class CalendarPage(models.Model):
    calendar = models.ForeignKey(CalendarImport, models.CASCADE, related_name="pages")
    number = models.PositiveSmallIntegerField()
    image = models.BinaryField()

    class Meta:
        ordering = ["number"]
        constraints = [models.UniqueConstraint(fields=["calendar", "number"], name="one_image_per_page")]

    def __str__(self):
        return f"Seite {self.number}"
