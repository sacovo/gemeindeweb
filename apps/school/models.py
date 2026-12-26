"""School years, holidays and single days off. Maintained once per year, read by the rooms module as well."""

from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import F, Q
from django.urls import reverse
from django.utils import timezone


class SchoolCalendar(models.Model):
    """One per school or level, because dates can differ even within a commune."""

    name = models.CharField("Name", max_length=80, help_text="So wie die Eltern sagen: Primarschule Musterwil.")
    slug = models.SlugField(max_length=80, unique=True)
    description = models.CharField("Für wen", max_length=160, blank=True, help_text="Kindergarten bis 6. Klasse.")
    position = models.PositiveSmallIntegerField("Reihenfolge", default=0)
    is_public = models.BooleanField(
        "Auf der Website zeigen", default=True, help_text="Reservationen können einen Kalender auch sonst verwenden."
    )
    is_default = models.BooleanField(
        "Vorschlag für Raumreservationen", default=False, help_text="Neue Serien richten sich nach diesem Kalender."
    )
    source = models.CharField(
        "Quelle", max_length=160, help_text="Wer legt die Daten fest? Zum Beispiel: Beschluss der Schulpflege."
    )
    source_url = models.URLField("Link zur Quelle", max_length=300, blank=True)
    checked_on = models.DateField(
        "Zuletzt geprüft am", null=True, blank=True, help_text="Steht auf der Website neben der Quelle."
    )

    class Meta:
        ordering = ["position", "name"]
        verbose_name = "Schulkalender"
        verbose_name_plural = "Schulkalender"

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        if self.is_default:
            SchoolCalendar.objects.exclude(pk=self.pk).filter(is_default=True).update(is_default=False)

    @classmethod
    def default(cls):
        return cls.objects.order_by("-is_default", "position", "name").first()

    def get_absolute_url(self):
        return f"{reverse('school')}?k={self.slug}"

    def search_document(self):
        from apps.core.modules import is_enabled

        if not self.is_public or not is_enabled("school"):
            return None
        names = DayOff.objects.filter(year__calendar=self).values_list("name", flat=True).distinct()
        return {
            "kind": "Schulkalender",
            "title": f"Schulferien {self.name}",
            "summary": "Ferien, Feiertage und schulfreie Tage",
            "body": ", ".join(names),
            "keywords": "Schulferien Ferien Ferienplan schulfrei Feiertage Schulbeginn Schulkalender",
            "boost": 0.9,
        }


class SchoolYear(models.Model):
    """From the first to the last day of school. The summer holidays that follow belong to it as well."""

    class Origin(models.TextChoices):
        HAND = "hand", "Von Hand erfasst"
        IMPORT = "import", "Importiert"

    calendar = models.ForeignKey(SchoolCalendar, models.CASCADE, related_name="years", verbose_name="Kalender")
    starts_on = models.DateField("Erster Schultag")
    ends_on = models.DateField("Letzter Schultag")
    # For a later import. Whatever somebody entered by hand is never overwritten without asking.
    origin = models.CharField("Herkunft", max_length=10, choices=Origin, default=Origin.HAND, editable=False)
    origin_ref = models.CharField(max_length=200, blank=True, editable=False)
    updated_at = models.DateTimeField("Geändert", auto_now=True)

    class Meta:
        ordering = ["calendar", "starts_on"]
        verbose_name = "Schuljahr"
        verbose_name_plural = "Schuljahre"
        constraints = [
            models.CheckConstraint(name="school_year_order", condition=Q(ends_on__gt=F("starts_on"))),
            models.UniqueConstraint(name="school_year_once", fields=["calendar", "starts_on"]),
        ]

    def __str__(self):
        return f"{self.calendar} {self.label}" if self.calendar_id else self.label

    @property
    def label(self):
        return f"{self.starts_on.year}/{(self.starts_on.year + 1) % 100:02d}"


class DayOff(models.Model):
    class Kind(models.TextChoices):
        HOLIDAYS = "holidays", "Schulferien"
        PUBLIC = "public", "Feiertag"
        FREE = "free", "Schulfreier Tag"

    class Part(models.TextChoices):
        ALL = "all", "Ganzer Tag"
        MORNING = "morning", "Vormittag frei"
        AFTERNOON = "afternoon", "Nachmittag frei"

    year = models.ForeignKey(SchoolYear, models.CASCADE, related_name="days", verbose_name="Schuljahr")
    kind = models.CharField("Art", max_length=10, choices=Kind)
    name = models.CharField("Name", max_length=80)
    starts_on = models.DateField("Erster freier Tag")
    ends_on = models.DateField("Letzter freier Tag")
    part = models.CharField("Tageszeit", max_length=10, choices=Part, default=Part.ALL)
    note = models.CharField("Hinweis", max_length=160, blank=True, help_text="Zum Beispiel: Schulschluss um 11.45 Uhr.")

    class Meta:
        ordering = ["starts_on", "ends_on", "name"]
        verbose_name = "Freie Zeit"
        verbose_name_plural = "Freie Zeiten"
        constraints = [
            models.CheckConstraint(name="school_dayoff_order", condition=Q(ends_on__gte=F("starts_on"))),
            models.CheckConstraint(
                name="school_dayoff_half_is_one_day", condition=Q(part="all") | Q(ends_on=F("starts_on"))
            ),
        ]

    def __str__(self):
        return self.name

    def clean(self):
        if self.starts_on and self.ends_on and self.ends_on < self.starts_on:
            raise ValidationError({"ends_on": "Das Ende liegt vor dem Anfang."})

    @property
    def is_whole(self):
        return self.part == self.Part.ALL

    @property
    def days(self):
        return (self.ends_on - self.starts_on).days + 1

    @property
    def is_over(self):
        return self.ends_on < timezone.localdate()
