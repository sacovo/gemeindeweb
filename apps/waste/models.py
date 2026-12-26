from datetime import timedelta

from django.db import models, transaction
from django.db.models import Q
from django.urls import reverse

from apps.core.models import WEEKDAYS, HtmlField


class Zone(models.Model):
    name = models.CharField("Name", max_length=60)
    slug = models.SlugField(unique=True)
    description = models.CharField("Gebiet", max_length=200, blank=True)

    class Meta:
        ordering = ["name"]
        verbose_name = "Zone"
        verbose_name_plural = "Zonen"

    def __str__(self):
        return self.name


class WasteType(models.Model):
    name = models.CharField("Name", max_length=100)
    slug = models.SlugField(max_length=100, unique=True)
    description = HtmlField("So entsorgen Sie es richtig", blank=True)
    is_collected = models.BooleanField("Wird abgeholt", default=False)
    keywords = models.CharField("Suchbegriffe", max_length=300, blank=True)

    class Meta:
        ordering = ["name"]
        verbose_name = "Abfallart"
        verbose_name_plural = "Abfallarten"

    def __str__(self):
        return self.name

    def get_absolute_url(self):
        return reverse("waste_type", args=[self.slug])

    def search_document(self):
        return {
            "kind": "Entsorgung",
            "title": self.name,
            "summary": "Wird zu Hause abgeholt" if self.is_collected else "So entsorgen Sie es richtig",
            "body": self.description,
            "keywords": self.keywords,
            "boost": 0.9,
        }


class Schedule(models.Model):
    """A regular collection day. Saving it writes the single dates."""

    waste_type = models.ForeignKey(WasteType, models.CASCADE, related_name="schedules", verbose_name="Abfallart")
    zone = models.ForeignKey(
        Zone, models.CASCADE, null=True, blank=True, verbose_name="Zone", help_text="Leer: ganze Gemeinde"
    )
    weekday = models.PositiveSmallIntegerField("Wochentag", choices=WEEKDAYS)
    starts_on = models.DateField("Von")
    ends_on = models.DateField("Bis")

    class Meta:
        ordering = ["waste_type", "zone", "starts_on"]
        verbose_name = "Sammelplan"
        verbose_name_plural = "Sammelpläne"

    def __str__(self):
        return f"{self.waste_type}, {self.get_weekday_display()}"

    def dates(self):
        moved = {e.original_date: e for e in self.exceptions.all()}
        day = self.starts_on + timedelta(days=(self.weekday - self.starts_on.weekday()) % 7)
        while day <= self.ends_on:
            exception = moved.get(day)
            if not exception:
                yield day, ""
            elif exception.new_date:
                yield exception.new_date, exception.reason or "verschoben"
            day += timedelta(days=7)

    @transaction.atomic
    def generate(self):
        self.generated.all().delete()
        CollectionDate.objects.bulk_create(
            [
                CollectionDate(date=d, note=note, waste_type=self.waste_type, zone=self.zone, schedule=self)
                for d, note in self.dates()
            ]
        )


class ScheduleException(models.Model):
    schedule = models.ForeignKey(Schedule, models.CASCADE, related_name="exceptions")
    original_date = models.DateField("Fällt aus am")
    new_date = models.DateField("Ersatz am", null=True, blank=True)
    reason = models.CharField("Grund", max_length=100, blank=True)

    class Meta:
        ordering = ["original_date"]
        verbose_name = "Ausnahme"
        verbose_name_plural = "Ausnahmen"

    def __str__(self):
        return f"{self.original_date:%d.%m.%Y}"


class CollectionDateQuerySet(models.QuerySet):
    def for_zone(self, zone):
        return self.filter(Q(zone=zone) | Q(zone=None)) if zone else self


class CollectionDate(models.Model):
    date = models.DateField("Datum", db_index=True)
    waste_type = models.ForeignKey(WasteType, models.CASCADE, related_name="dates", verbose_name="Abfallart")
    zone = models.ForeignKey(Zone, models.CASCADE, null=True, blank=True, verbose_name="Zone")
    note = models.CharField("Hinweis", max_length=160, blank=True)
    schedule = models.ForeignKey(
        Schedule, models.CASCADE, null=True, blank=True, editable=False, related_name="generated"
    )

    objects = CollectionDateQuerySet.as_manager()

    class Meta:
        ordering = ["date", "waste_type__name"]
        verbose_name = "Sammeltag"
        verbose_name_plural = "Sammeltage"

    def __str__(self):
        return f"{self.date:%d.%m.%Y} {self.waste_type}"

    @property
    def agenda_row(self):
        return {
            "date": self.date,
            "title": self.waste_type.name,
            "meta": self.zone.name if self.zone else "Ganze Gemeinde",
            "note": self.note,
            "url": self.waste_type.get_absolute_url(),
        }
