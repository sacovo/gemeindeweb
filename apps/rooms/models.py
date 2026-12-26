"""Rooms, what they are reserved for, and requests. How overlapping is prevented: see Slot."""

import hashlib
import secrets
from datetime import timedelta

from django.conf import settings
from django.contrib.postgres.constraints import ExclusionConstraint
from django.contrib.postgres.fields import ArrayField, DateTimeRangeField, RangeOperators
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import F, Q
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format

from apps.core.models import WEEKDAYS, HtmlField, SiteConfig
from apps.forms.models import Submission
from apps.permits.secret import Secret, SecretModel

BUFFER = [MinValueValidator(0), MaxValueValidator(12 * 60)]


def hashed(token):
    """The database only knows this and the encrypted link. Neither opens anything without the key."""
    return hashlib.sha256(token.encode()).hexdigest()


def new_token():
    return secrets.token_urlsafe(32)


class RoomSettings(models.Model):
    """Exactly one row."""

    service = models.ForeignKey(
        "services.Service",
        models.SET_NULL,
        null=True,
        blank=True,
        related_name="room_settings",
        verbose_name="Dienstleistung, die hierher führt",
    )
    department = models.ForeignKey(
        "directory.Department", models.SET_NULL, null=True, blank=True, related_name="+", verbose_name="Zuständig"
    )
    notify_email = models.EmailField("Neue Anfragen melden an", blank=True, help_text="Leer: E-Mail der Abteilung.")
    answer_days = models.PositiveSmallIntegerField(
        "Antwort innert (Arbeitstage)", default=5, validators=[MinValueValidator(1), MaxValueValidator(60)]
    )
    keep_days = models.PositiveSmallIntegerField(
        "Angaben löschen nach (Tage)",
        default=30,
        validators=[MinValueValidator(1), MaxValueValidator(365)],
        help_text="Gezählt ab dem letzten Termin, bei einer Absage ab dem Tag der Absage.",
    )
    conditions = models.TextField(
        "Bedingungen",
        max_length=2000,
        blank=True,
        help_text="Stehen vor dem Senden: Haftung, Schlüssel, Absagen. Ein Punkt pro Zeile.",
    )

    class Meta:
        verbose_name = verbose_name_plural = "Einstellungen Räume"

    def __str__(self):
        return "Einstellungen"

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)

    @classmethod
    def load(cls):
        return cls.objects.filter(pk=1).first() or cls()

    @property
    def recipient(self):
        return self.notify_email or (self.department.email if self.department else "") or SiteConfig.load().email

    @property
    def condition_list(self):
        return [line.strip() for line in self.conditions.splitlines() if line.strip()]


class Building(SecretModel):
    name = models.CharField("Name", max_length=80)
    address = models.CharField("Adresse", max_length=160, blank=True)
    position = models.PositiveSmallIntegerField("Reihenfolge", default=0)
    # The caretaker's list opens with a private link.
    feed_hash = models.CharField(max_length=64, unique=True, null=True, editable=False)
    feed_encrypted = models.BinaryField(default=b"", editable=False)

    feed_token = Secret("feed_encrypted")

    class Meta:
        ordering = ["position", "name"]
        verbose_name = "Gebäude"
        verbose_name_plural = "Gebäude"

    def __str__(self):
        return self.name

    def renew_feed(self):
        self.feed_token = new_token()
        self.feed_hash = hashed(self.feed_token)

    @property
    def feed_link(self):
        """Not get_absolute_url: Django shows that address to all staff, without asking for any permission."""
        return f"{settings.SITE_URL}{reverse('rooms_caretaker', args=[self.feed_token])}" if self.feed_hash else ""


class UserGroup(models.Model):
    """Who uses rooms. The order is the priority: a help for the clerk, it never decides anything on its own."""

    name = models.CharField("Name", max_length=80, help_text="Schule, Ortsvereine, Einwohnerinnen und Einwohner.")
    help_text = models.CharField("Wer gehört dazu?", max_length=160, blank=True)
    position = models.PositiveSmallIntegerField("Reihenfolge", default=0, help_text="Zuoberst hat Vorrang.")
    may_request = models.BooleanField("Kann online anfragen", default=True)
    may_repeat = models.BooleanField("Kann regelmässige Termine anfragen", default=False)

    class Meta:
        ordering = ["position", "pk"]
        verbose_name = "Nutzergruppe"
        verbose_name_plural = "Nutzergruppen"

    def __str__(self):
        return self.name


class Space(models.Model):
    """A room, or a hall. A part of a hall names the hall as its parent."""

    building = models.ForeignKey(Building, models.PROTECT, related_name="spaces", verbose_name="Gebäude")
    parent = models.ForeignKey(
        "self",
        models.PROTECT,
        null=True,
        blank=True,
        related_name="parts",
        verbose_name="Teil von",
        help_text="Für Hallen, die sich unterteilen lassen. Ist das Ganze besetzt, sind es auch die Teile.",
    )
    name = models.CharField("Name", max_length=80)
    slug = models.SlugField(max_length=80, unique=True)
    summary = models.CharField("Kurz gesagt", max_length=160, blank=True, help_text="Wofür eignet sich der Raum?")
    description = HtmlField("Beschreibung", blank=True)
    keywords = models.CharField("Suchbegriffe", max_length=200, blank=True)
    position = models.PositiveSmallIntegerField("Reihenfolge", default=0)
    is_public = models.BooleanField("Auf der Website zeigen", default=True)
    may_request = models.BooleanField("Online anfragen möglich", default=True)
    capacity = models.PositiveIntegerField("Höchstens Personen", null=True, blank=True)
    area = models.PositiveIntegerField("Fläche in m²", null=True, blank=True)
    equipment = models.TextField("Ausstattung", blank=True, help_text="Ein Punkt pro Zeile.")
    accessibility = models.CharField("Zugang ohne Stufen", max_length=160, blank=True, help_text="Lift, Rampe, WC.")
    rules = models.TextField("Regeln", blank=True, help_text="Ein Punkt pro Zeile: Turnschuhe, Küche, Alkohol.")
    noise = models.CharField("Lärm", max_length=160, blank=True, help_text="Musik bis 22 Uhr, danach Fenster zu.")
    groups = models.ManyToManyField(
        UserGroup, blank=True, related_name="+", verbose_name="Wer darf anfragen", help_text="Leer: alle."
    )
    min_minutes = models.PositiveSmallIntegerField(
        "Kürzeste Dauer (Minuten)", default=60, validators=[MinValueValidator(15), MaxValueValidator(1440)]
    )
    max_minutes = models.PositiveSmallIntegerField(
        "Längste Dauer (Minuten)", default=720, validators=[MinValueValidator(15), MaxValueValidator(1440)]
    )
    min_days = models.PositiveSmallIntegerField("Spätestens so viele Tage vorher", default=7)
    max_days = models.PositiveSmallIntegerField(
        "Frühestens so viele Tage vorher", default=365, validators=[MaxValueValidator(1100)]
    )
    setup_minutes = models.PositiveSmallIntegerField(
        "Einrichten (Minuten)", default=0, validators=BUFFER, help_text="Zählt vor jedem Termin als besetzt."
    )
    cleanup_minutes = models.PositiveSmallIntegerField(
        "Aufräumen (Minuten)", default=0, validators=BUFFER, help_text="Zählt nach jedem Termin als besetzt."
    )
    department = models.ForeignKey(
        "directory.Department",
        models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name="Kontakt",
        help_text="Leer: wie in den Einstellungen.",
    )

    class Meta:
        ordering = ["building__position", "position", "pk"]
        verbose_name = "Raum"
        verbose_name_plural = "Räume"
        constraints = [models.CheckConstraint(name="rooms_space_not_its_own_part", condition=~Q(parent=F("pk")))]

    def __str__(self):
        return self.name

    def get_absolute_url(self):
        return reverse("room", args=[self.slug])

    def clean(self):
        errors = {}
        if self.min_minutes and self.max_minutes and self.max_minutes < self.min_minutes:
            errors["max_minutes"] = "Die längste Dauer ist kürzer als die kürzeste."
        if self.min_days is not None and self.max_days is not None and self.max_days < self.min_days:
            errors["max_days"] = "So bleibt kein Tag, an dem eine Anfrage möglich ist."
        above = self.parent
        while above:
            if above.pk == self.pk and self.pk:
                errors["parent"] = "Ein Raum kann nicht Teil von sich selbst sein."
                break
            if above.building_id != self.building_id:
                errors["parent"] = "Das Ganze und seine Teile gehören zum gleichen Gebäude."
                break
            above = above.parent
        if errors:
            raise ValidationError(errors)

    @property
    def equipment_list(self):
        return [line.strip() for line in self.equipment.splitlines() if line.strip()]

    @property
    def rule_list(self):
        return [line.strip() for line in self.rules.splitlines() if line.strip()]

    @property
    def contact(self):
        return self.department or RoomSettings.load().department

    def search_document(self):
        from apps.core.modules import is_enabled

        if not self.is_public or not is_enabled("rooms"):
            return None
        return {
            "kind": "Raum",
            "title": self.name,
            "summary": self.summary,
            "body": f"{self.description} {self.equipment} {self.building}",
            "keywords": f"{self.keywords} Raum mieten reservieren frei",
            "boost": 0.6,
        }


class OpeningTime(models.Model):
    space = models.ForeignKey(Space, models.CASCADE, related_name="openings")
    weekday = models.PositiveSmallIntegerField("Wochentag", choices=WEEKDAYS)
    opens = models.TimeField("Von")
    closes = models.TimeField("Bis", help_text="Nach Mitternacht: 02:00 gilt für die folgende Nacht.")

    class Meta:
        ordering = ["weekday", "opens"]
        verbose_name = "Benutzungszeit"
        verbose_name_plural = "Benutzungszeiten (leer bei einem Teil: wie das Ganze)"

    def __str__(self):
        return f"{self.get_weekday_display()} {self.opens:%H.%M}–{self.closes:%H.%M}"


class Tariff(models.Model):
    space = models.ForeignKey(Space, models.CASCADE, related_name="tariffs")
    group = models.ForeignKey(UserGroup, models.CASCADE, related_name="+", verbose_name="Nutzergruppe")
    base = models.DecimalField(
        "Pro Anlass (CHF)", max_digits=8, decimal_places=2, default=0, validators=[MinValueValidator(0)]
    )
    per_hour = models.DecimalField(
        "Pro Stunde (CHF)", max_digits=8, decimal_places=2, default=0, validators=[MinValueValidator(0)]
    )
    note = models.CharField("Hinweis", max_length=160, blank=True, help_text="Reinigung inbegriffen.")

    class Meta:
        ordering = ["group__position"]
        verbose_name = "Tarif"
        verbose_name_plural = "Tarife"
        constraints = [models.UniqueConstraint(name="rooms_one_tariff_per_group", fields=["space", "group"])]

    def __str__(self):
        return f"{self.group}: {self.text}"

    @property
    def is_free(self):
        return not self.base and not self.per_hour

    @property
    def text(self):
        parts = [f"{money(self.base)} pro Anlass" if self.base else "", f"{money(self.per_hour)} pro Stunde"]
        return "Kostenlos" if self.is_free else " und ".join(p for p in parts if p and not p.startswith("0 "))


def money(amount):
    return f"{amount:.0f} Franken" if amount == int(amount) else f"{amount:.2f} Franken"


class Closure(models.Model):
    """Cleaning, repairs, holidays of the caretaker. Counts for all series."""

    building = models.ForeignKey(
        Building, models.CASCADE, null=True, blank=True, verbose_name="Gebäude", help_text="Leer: alle Gebäude."
    )
    space = models.ForeignKey(
        Space, models.CASCADE, null=True, blank=True, verbose_name="Nur dieser Raum", related_name="closures"
    )
    starts_on = models.DateField("Erster Tag")
    ends_on = models.DateField("Letzter Tag")
    reason = models.CharField("Grund", max_length=100, help_text="Steht auf der Website: Grundreinigung.")

    class Meta:
        ordering = ["starts_on"]
        verbose_name = "Schliessung"
        verbose_name_plural = "Schliessungen"
        constraints = [models.CheckConstraint(name="rooms_closure_order", condition=Q(ends_on__gte=F("starts_on")))]

    def __str__(self):
        return f"{self.reason}, {self.starts_on:%d.%m.%Y} bis {self.ends_on:%d.%m.%Y}"


class Rule(models.TextChoices):
    """When a series takes place. The dates come from the school calendar."""

    SCHOOL = "school", "Nur an Schultagen (nicht in den Ferien, an Feiertagen und an schulfreien Tagen)"
    TERM = "term", "Nicht in den Schulferien"
    ALWAYS = "always", "Auch in den Schulferien"


class Pattern(models.Model):
    """When. Shared by requests and series, so both work out their dates in the same way.

    Times are local: 14:00 stays 14:00 when the clocks change. An end that is not after the begin is on the next day.
    """

    starts_on = models.DateField("Erstmals am")
    ends_on = models.DateField("Letztmals am")
    weekdays = ArrayField(models.PositiveSmallIntegerField(choices=WEEKDAYS), verbose_name="Wochentage")
    interval = models.PositiveSmallIntegerField(
        "Wie oft", default=1, choices=[(1, "Jede Woche"), (2, "Alle zwei Wochen")]
    )
    begins = models.TimeField("Von")
    ends = models.TimeField("Bis")
    rule = models.CharField("Ferien", max_length=10, choices=Rule, default=Rule.TERM)
    on_public_holidays = models.BooleanField("Auch an Feiertagen", default=False)
    calendar = models.ForeignKey(
        "school.SchoolCalendar", models.PROTECT, null=True, blank=True, related_name="+", verbose_name="Schulkalender"
    )

    class Meta:
        abstract = True

    @property
    def time_text(self):
        return f"{self.begins:%H.%M} bis {self.ends:%H.%M} Uhr"

    @property
    def is_single(self):
        return self.starts_on == self.ends_on

    @property
    def when_text(self):
        if self.is_single:
            return f"{date_format(self.starts_on, 'l, j. F Y')}, {self.time_text}"
        names = dict(WEEKDAYS)
        days = " und ".join(names[d] for d in sorted(self.weekdays))
        often = "alle zwei Wochen" if self.interval == 2 else "jede Woche"
        span = f"{date_format(self.starts_on, 'j. F Y')} bis {date_format(self.ends_on, 'j. F Y')}"
        return f"{days}, {often}, {self.time_text}, {span}"


class LiveQuerySet(models.QuerySet):
    def live(self):
        """Every view must use this. Overdue data is gone, even when the nightly task did not run."""
        return self.filter(delete_on__gt=timezone.localdate())


class RoomRequest(Pattern, SecretModel):
    """What somebody would like. Never blocks anything. Always personal data."""

    class Status(models.TextChoices):
        NEW = "new", "Neu"
        ASKED = "asked", "Rückfrage offen"
        CONFIRMED = "confirmed", "Bestätigt"
        PARTLY = "partly", "Teilweise bestätigt"
        DECLINED = "declined", "Abgelehnt"
        WITHDRAWN = "withdrawn", "Zurückgezogen"

    OPEN = (Status.NEW, Status.ASKED)

    space = models.ForeignKey(Space, models.PROTECT, related_name="requests", verbose_name="Raum")
    group = models.ForeignKey(UserGroup, models.PROTECT, related_name="+", verbose_name="Nutzergruppe")
    people = models.PositiveIntegerField("Personen", null=True, blank=True)
    reference = models.CharField("Referenznummer", max_length=8, unique=True, default=Submission.new_reference)
    # One per rendered page, so that sending twice does not create two requests.
    nonce = models.CharField(max_length=32, unique=True, null=True, editable=False)
    status = models.CharField("Stand", max_length=10, choices=Status, default=Status.NEW)
    token_hash = models.CharField(max_length=64, unique=True, editable=False)
    token_encrypted = models.BinaryField(default=b"")
    data_encrypted = models.BinaryField(default=b"")
    talk_encrypted = models.BinaryField(default=b"")
    note_encrypted = models.BinaryField(default=b"")
    # Another time or room the commune offers. It only counts once the person accepts.
    offer_space = models.ForeignKey(Space, models.SET_NULL, null=True, related_name="+")
    offer_on = models.DateField(null=True)
    offer_begins = models.TimeField(null=True)
    offer_ends = models.TimeField(null=True)
    created_at = models.DateTimeField("Eingegangen", default=timezone.now, editable=False)
    delete_on = models.DateField("Wird gelöscht am", editable=False)

    token = Secret("token_encrypted")
    data = Secret("data_encrypted", dict)  # name, organisation, email, phone, occasion, message
    talk = Secret("talk_encrypted", list)  # [who, text, date]
    note = Secret("note_encrypted")

    objects = LiveQuerySet.as_manager()

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Raumanfrage"
        verbose_name_plural = "Raumanfragen"

    def __str__(self):
        return self.reference_text

    @property
    def reference_text(self):
        return f"{self.reference[:4]}-{self.reference[4:]}"

    @property
    def is_open(self):
        return self.status in self.OPEN

    @property
    def contact(self):
        return self.data

    @property
    def label(self):
        return self.data.get("occasion", "")

    def renew_link(self):
        self.token = new_token()
        self.token_hash = hashed(self.token)

    def private_path(self):
        """Not get_absolute_url: Django shows that address to all staff, without asking for any permission."""
        return reverse("room_request", args=[self.token])

    @property
    def link(self):
        return f"{settings.SITE_URL}{self.private_path()}"

    def erase(self):
        """Called by apps.core.personal_data.erase. Its bookings are over by then and go along."""
        self.delete()


class Shown(models.Model):
    """What the public may read. Without the tick there is only "besetzt"."""

    is_public = models.BooleanField("Name öffentlich zeigen", default=False)
    public_name = models.CharField(
        "Öffentlicher Name",
        max_length=100,
        blank=True,
        help_text="Name des Vereins oder Anlasses, nie der einer Privatperson.",
    )
    for_caretaker = models.BooleanField(
        "Hauswart sieht Name und Telefon", default=False, help_text="Nur wenn er die Person erreichen muss."
    )

    class Meta:
        abstract = True

    @property
    def shown_name(self):
        return self.public_name if self.is_public else ""

    @property
    def neutral_name(self):
        """For everybody who must not see who it is."""
        return self.shown_name or str(self.group)


class Series(Pattern, Shown, SecretModel):
    """A regular reservation. Its dates are bookings, written by services.regenerate()."""

    space = models.ForeignKey(Space, models.PROTECT, related_name="series", verbose_name="Raum")
    group = models.ForeignKey(UserGroup, models.PROTECT, related_name="+", verbose_name="Nutzergruppe")
    request = models.ForeignKey(RoomRequest, models.CASCADE, null=True, editable=False, related_name="series")
    setup_minutes = models.PositiveSmallIntegerField("Einrichten (Minuten)", default=0, validators=BUFFER)
    cleanup_minutes = models.PositiveSmallIntegerField("Aufräumen (Minuten)", default=0, validators=BUFFER)
    data_encrypted = models.BinaryField(default=b"")
    delete_on = models.DateField("Wird gelöscht am", editable=False)

    data = Secret("data_encrypted", dict)  # occasion, name, organisation, email, phone, message

    objects = LiveQuerySet.as_manager()

    class Meta:
        ordering = ["space", "begins"]
        verbose_name = "Serie"
        verbose_name_plural = "Serien"
        constraints = [models.CheckConstraint(name="rooms_series_order", condition=Q(ends_on__gte=F("starts_on")))]

    def __str__(self):
        return f"{self.space}, {self.when_text}"

    @property
    def contact(self):
        return self.request.data if self.request_id else self.data

    @property
    def label(self):
        return self.contact.get("occasion", "")

    def erase(self):
        self.delete()


class Booking(Shown, SecretModel):
    """One time in one room. A row of a series that was moved or cancelled is the exception itself."""

    class Status(models.TextChoices):
        CONFIRMED = "confirmed", "Bestätigt"
        CANCELLED = "cancelled", "Abgesagt"
        SKIPPED = "skipped", "Ausgelassen"

    space = models.ForeignKey(Space, models.PROTECT, related_name="bookings", verbose_name="Raum")
    group = models.ForeignKey(UserGroup, models.PROTECT, related_name="+", verbose_name="Nutzergruppe")
    series = models.ForeignKey(Series, models.CASCADE, null=True, editable=False, related_name="bookings")
    # The day the pattern meant, also after the date was moved.
    series_date = models.DateField(null=True, editable=False)
    is_moved = models.BooleanField("Verschoben", default=False, editable=False)
    request = models.ForeignKey(RoomRequest, models.CASCADE, null=True, editable=False, related_name="bookings")
    starts_at = models.DateTimeField("Von")
    ends_at = models.DateTimeField("Bis")
    setup_minutes = models.PositiveSmallIntegerField("Einrichten (Minuten)", default=0, validators=BUFFER)
    cleanup_minutes = models.PositiveSmallIntegerField("Aufräumen (Minuten)", default=0, validators=BUFFER)
    people = models.PositiveIntegerField("Personen", null=True, blank=True)
    status = models.CharField("Stand", max_length=10, choices=Status, default=Status.CONFIRMED)
    data_encrypted = models.BinaryField(default=b"")
    reason_encrypted = models.BinaryField(default=b"")
    delete_on = models.DateField("Wird gelöscht am", editable=False)

    data = Secret("data_encrypted", dict)
    reason = Secret("reason_encrypted")

    objects = LiveQuerySet.as_manager()

    class Meta:
        ordering = ["starts_at", "space"]
        verbose_name = "Reservation"
        verbose_name_plural = "Reservationen"
        indexes = [models.Index(fields=["space", "starts_at"])]
        constraints = [
            models.CheckConstraint(name="rooms_booking_order", condition=Q(ends_at__gt=F("starts_at"))),
            models.UniqueConstraint(name="rooms_one_booking_per_series_date", fields=["series", "series_date"]),
        ]

    def __str__(self):
        """Ends up in the history of the admin, so it never says who."""
        return f"{self.space}, {self.when_text}"

    @property
    def when_text(self):
        return span_text(self.starts_at, self.ends_at)

    @property
    def holder(self):
        """Where the contact is: the request, the series or the booking itself."""
        return self.request or (self.series.request or self.series if self.series else None) or self

    @property
    def contact(self):
        return self.holder.data

    @property
    def label(self):
        return self.contact.get("occasion", "")

    @property
    def is_over(self):
        return self.ends_at <= timezone.now()

    def erase(self):
        self.delete()


class Slot(models.Model):
    """What a confirmed booking occupies, with the time before and after. Only triggers write here (migration 0002).

    A hall in parts has one row per part, so the whole and a part collide on the same unit. The constraint below is the
    guarantee against double bookings, whatever the code above it forgets.
    """

    booking = models.ForeignKey(Booking, models.CASCADE, related_name="slots")
    unit = models.ForeignKey(Space, models.CASCADE, related_name="+")
    during = DateTimeRangeField()

    class Meta:
        verbose_name = "Belegung"
        verbose_name_plural = "Belegungen"
        constraints = [
            ExclusionConstraint(
                name="rooms_no_double_booking",
                expressions=[("unit", RangeOperators.EQUAL), ("during", RangeOperators.OVERLAPS)],
            )
        ]

    def __str__(self):
        return f"Belegung {self.pk}"


class Mail(SecretModel):
    """The database is the queue, so nothing is lost when Redis or the mail server is down.

    The text is written at once, because the booking may be gone when the mail leaves. It is emptied after sending.
    """

    content_encrypted = models.BinaryField()
    created_at = models.DateTimeField(default=timezone.now)
    sent_at = models.DateTimeField(null=True)

    content = Secret("content_encrypted", dict)  # to, title, text, reply

    class Meta:
        verbose_name = "Mail"
        verbose_name_plural = "Mails"

    def __str__(self):
        return f"Mail {self.pk}"


def span_text(starts_at, ends_at):
    start, end = timezone.localtime(starts_at), timezone.localtime(ends_at)
    return f"{date_format(start, 'l, j. F Y')}, {start:%H.%M} bis {end:%H.%M} Uhr"


def deletion_day(last):
    return max(last, timezone.localdate()) + timedelta(days=RoomSettings.load().keep_days)
