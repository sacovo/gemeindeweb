import nh3
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator, RegexValidator
from django.db import models
from django.utils import timezone

from apps.pages.embeds import default_providers

ALLOWED_TAGS = {
    "p",
    "br",
    "strong",
    "b",
    "em",
    "i",
    "ul",
    "ol",
    "li",
    "a",
    "h2",
    "h3",
    "h4",
    "blockquote",
    "table",
    "thead",
    "tbody",
    "tr",
    "th",
    "td",
}


class HtmlField(models.TextField):
    """Rich text, sanitised on every save. Templates show it with the `rich` filter, which is for nothing else."""

    @staticmethod
    def sanitise(value):
        return nh3.clean(
            value or "",
            tags=ALLOWED_TAGS,
            attributes={"a": {"href"}},
            url_schemes={"http", "https", "mailto", "tel"},
        )

    def pre_save(self, instance, add):
        value = self.sanitise(getattr(instance, self.attname))
        setattr(instance, self.attname, value)
        return value


class SiteConfig(models.Model):
    """Everything that differs between communes. Exactly one row."""

    name = models.CharField("Name", max_length=80, default="Musterwil")
    full_name = models.CharField("Voller Name", max_length=120, default="Gemeinde Musterwil")
    tagline = models.CharField("Leitsatz", max_length=160, blank=True)
    address = models.CharField("Strasse", max_length=120, blank=True)
    city = models.CharField("PLZ und Ort", max_length=80, blank=True)
    phone = models.CharField("Telefon", max_length=30, blank=True)
    email = models.EmailField("E-Mail", blank=True)
    accent = models.CharField(
        "Hauptfarbe",
        max_length=7,
        default="#1d5c4a",
        validators=[RegexValidator(r"^#[0-9a-fA-F]{6}$", "Format: #1d5c4a")],
        help_text="Muss auf Weiss gut lesbar sein (Kontrast mindestens 4.5:1).",
    )
    objection_authority = models.CharField(
        "Einwendungen gehen an",
        max_length=80,
        default="Gemeinderat",
        help_text="Steht bei Baugesuchen über der Postadresse der Gemeinde.",
    )
    building_department = models.ForeignKey(
        "directory.Department",
        models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name="Zuständig für Baugesuche",
    )
    council_name = models.CharField("Name des Parlaments", max_length=80, default="Gemeinderat")
    portal_url = models.URLField("Kantonales Dienstleistungsportal", blank=True)
    original_url = models.URLField("Offizielle Website", blank=True)
    emergency_message = models.CharField(
        "Notfallmeldung", max_length=300, blank=True, help_text="Erscheint sofort zuoberst auf jeder Seite."
    )
    is_prototype = models.BooleanField(
        "Prototyp", default=True, help_text="Zeigt einen Hinweis und sperrt Suchmaschinen aus."
    )
    modules = models.JSONField("Module", default=list, blank=True)
    bfs_number = models.PositiveIntegerField(
        "BFS-Nummer", null=True, blank=True, help_text="Amtliche Gemeindenummer. Module holen damit ihre Daten."
    )
    example_place = models.CharField(
        "Beispielgemeinde",
        max_length=80,
        blank=True,
        help_text="Nur für Demos: Name der echten Gemeinde, zu der die BFS-Nummer gehört. Steht auf jeder Modulseite.",
    )
    embed_providers = models.JSONField(
        "Videos und Karten von anderen Anbietern",
        default=default_providers,
        blank=True,
        help_text="Abgewählt: Schon eingebettete Inhalte zeigen sofort nur noch den Link.",
    )
    four_eyes_notices = models.BooleanField(
        "Vier-Augen-Prinzip",
        default=False,
        help_text="Mitteilungen müssen von einer zweiten Person veröffentlicht werden.",
    )

    upload_answer_days = models.PositiveSmallIntegerField(
        "Offene Uploads löschen nach (Tage)",
        default=20,
        validators=[MinValueValidator(1), MaxValueValidator(90)],
        help_text="Betrifft Dateien, bei denen noch niemand gesagt hat, ob sie Personendaten enthalten.",
    )

    class Meta:
        verbose_name = verbose_name_plural = "Gemeinde"

    def __str__(self):
        return self.full_name

    def clean(self):
        if contrast_on_white(self.accent) < 4.5:
            raise ValidationError({"accent": "Diese Farbe ist auf Weiss zu wenig lesbar."})

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)

    @classmethod
    def load(cls):
        return cls.objects.filter(pk=1).first() or cls()

    @property
    def phone_href(self):
        return "tel:" + "".join(c for c in self.phone if c.isdigit() or c == "+")

    def opening_status(self, now=None):
        now = timezone.localtime(now)
        hours = list(OpeningHours.objects.all())
        slots = [h for h in hours if h.weekday == now.weekday()]
        for slot in slots:
            if slot.opens <= now.time() < slot.closes:
                return {"open": True, "text": f"Jetzt offen bis {slot.closes:%H.%M} Uhr"}
        for slot in slots:
            if now.time() < slot.opens:
                return {"open": False, "text": f"Geschlossen, öffnet heute um {slot.opens:%H.%M} Uhr"}
        for days in range(1, 8):
            for slot in hours:
                if slot.weekday == (now.weekday() + days) % 7:
                    day = "morgen" if days == 1 else f"am {slot.get_weekday_display()}"
                    return {"open": False, "text": f"Geschlossen, öffnet {day} um {slot.opens:%H.%M} Uhr"}
        return {"open": False, "text": "Zurzeit geschlossen"}


def contrast_on_white(hex_color):
    try:
        channels = [int(hex_color[i : i + 2], 16) / 255 for i in (1, 3, 5)]
    except ValueError:
        return 0
    lin = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 1.05 / (0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2] + 0.05)


WEEKDAYS = [
    (0, "Montag"),
    (1, "Dienstag"),
    (2, "Mittwoch"),
    (3, "Donnerstag"),
    (4, "Freitag"),
    (5, "Samstag"),
    (6, "Sonntag"),
]


class OpeningHours(models.Model):
    site = models.ForeignKey(SiteConfig, models.CASCADE, related_name="hours")
    weekday = models.PositiveSmallIntegerField("Wochentag", choices=WEEKDAYS)
    opens = models.TimeField("Von")
    closes = models.TimeField("Bis")

    class Meta:
        ordering = ["weekday", "opens"]
        verbose_name = verbose_name_plural = "Öffnungszeiten"

    def __str__(self):
        return f"{self.get_weekday_display()} {self.opens:%H.%M}–{self.closes:%H.%M}"


class LegacyRedirect(models.Model):
    old_path = models.CharField("Alter Pfad", max_length=300, unique=True)
    new_path = models.CharField("Neuer Pfad", max_length=300)

    class Meta:
        ordering = ["old_path"]
        verbose_name = "Weiterleitung"
        verbose_name_plural = "Weiterleitungen"

    def __str__(self):
        return f"{self.old_path} → {self.new_path}"


class Erasure(models.Model):
    """Shows that personal data was deleted on time, without repeating any of it."""

    kind = models.CharField("Art", max_length=80)
    object_id = models.BigIntegerField("Nummer")
    due_on = models.DateField("Fällig am")
    erased_at = models.DateTimeField("Gelöscht am", auto_now_add=True)

    class Meta:
        ordering = ["-erased_at"]
        verbose_name = "Löschung"
        verbose_name_plural = "Löschprotokoll"

    def __str__(self):
        return f"{self.kind} {self.object_id}"
