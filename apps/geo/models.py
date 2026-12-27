from django.contrib.postgres.indexes import GinIndex
from django.core.exceptions import ValidationError
from django.db import models
from django.urls import reverse
from django.utils import timezone

from apps.core.modules import is_enabled

from .address import SourceError, check_address


def validate_service(url):
    if "?" in url:
        raise ValidationError("Bitte ohne Fragezeichen und Zusätze.")
    try:
        check_address(url)
    except SourceError as error:
        raise ValidationError(f"Diese Adresse geht nicht: {error}") from error


class GeoState(models.Model):
    """Where the data comes from and how current it is. Exactly one row."""

    # Blocks every request to the outside, whatever else is configured. Set by the demo.
    is_invented = models.BooleanField("Erfundene Daten", default=False, editable=False)
    bfs_number = models.PositiveIntegerField("Daten der Gemeinde", null=True, editable=False)
    canton = models.CharField("Kanton", max_length=2, blank=True, editable=False)
    bbox = models.JSONField(default=list, editable=False)
    # Only in the demo: its maps show a real village, its addresses are invented. Empty: bbox, and nothing to shift.
    map_box = models.JSONField(default=list, editable=False)
    map_shift = models.JSONField(default=list, editable=False)

    service_url = models.CharField("Dienst laut Bund", max_length=300, blank=True, editable=False)
    service_override = models.CharField(
        "Eigene Adresse des Dienstes",
        max_length=300,
        blank=True,
        validators=[validate_service],
        help_text="Nur nötig, wenn die Adresse vom Bund nicht stimmt. Zum Beispiel: https://geo.example.org/oereb",
    )
    viewer_url = models.CharField("Karte des Kantons", max_length=500, blank=True, editable=False)
    office_name = models.CharField("Zuständige Stelle", max_length=200, blank=True, editable=False)
    office_phone = models.CharField("Telefon", max_length=40, blank=True, editable=False)
    service_error = models.CharField("Problem mit dem Dienst", max_length=300, blank=True, editable=False)
    paused_until = models.DateTimeField("Pause bis", null=True, editable=False)

    register_etag = models.CharField(max_length=200, blank=True, editable=False)
    register_date = models.DateField("Stand Adressen", null=True, editable=False)
    register_checked_at = models.DateTimeField("Adressen geprüft", null=True, editable=False)
    register_error = models.CharField("Problem mit den Adressen", max_length=300, blank=True, editable=False)

    hazards_date = models.DateField("Stand Naturgefahren", null=True, editable=False)
    hazards_checked_at = models.DateTimeField("Naturgefahren geprüft", null=True, editable=False)
    hazards_error = models.CharField("Problem mit den Naturgefahren", max_length=300, blank=True, editable=False)

    class Meta:
        verbose_name = verbose_name_plural = "Grundstücksdaten"

    def __str__(self):
        return "Grundstücksdaten"

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)

    @classmethod
    def load(cls):
        return cls.objects.filter(pk=1).first() or cls()

    @property
    def service(self):
        return (self.service_override or self.service_url).rstrip("/")

    def pdf_url(self, egrid):
        return f"{self.service}/extract/pdf/?EGRID={egrid}&LANG=de" if self.service else ""

    def get_absolute_url(self):
        return reverse("parcel")

    def search_document(self):
        """The page in the search of the website. Addresses and parcels are never part of it."""
        if not is_enabled("parcel"):
            return None
        return {
            "kind": "Nachschlagen",
            "title": "Was gilt für mein Grundstück?",
            "summary": "Zone, Baulinien, Schutzgebiete und Naturgefahren",
            "keywords": "Parzelle, Bauzone, Zonenplan, ÖREB, Kataster, Hochwasser, Gefahrenkarte, bauen, Altlasten",
            "boost": 0.5,
        }

    def belongs_to(self, site):
        """After a change of the BFS number the old data is of the wrong commune."""
        return self.is_invented or (self.bfs_number is not None and self.bfs_number == site.bfs_number)


class Address(models.Model):
    """From the federal register of buildings. Nothing about households, heating or age of a building is kept."""

    egid = models.BigIntegerField("Gebäude (EGID)")
    entrance = models.PositiveIntegerField()
    street = models.CharField(max_length=120, blank=True)
    number = models.CharField(max_length=20, blank=True)
    postcode = models.CharField(max_length=4, blank=True)
    place = models.CharField(max_length=80, blank=True)
    east = models.FloatField()
    north = models.FloatField()
    egrid = models.CharField("E-GRID", max_length=14, blank=True, db_index=True)
    parcel = models.CharField("Parzelle", max_length=20, blank=True)
    street_search = models.CharField(max_length=160, blank=True, db_index=True)
    number_search = models.CharField(max_length=20, blank=True)
    parcel_search = models.CharField(max_length=20, blank=True, db_index=True)

    class Meta:
        verbose_name = "Adresse"
        verbose_name_plural = "Adressen"
        constraints = [models.UniqueConstraint(fields=["egid", "entrance"], name="one_address_per_entrance")]
        indexes = [GinIndex(fields=["street_search"], opclasses=["gin_trgm_ops"], name="geo_street_trgm")]

    def __str__(self):
        return self.line or f"Gebäude ohne Adresse, Parzelle {self.parcel}"

    @property
    def line(self):
        return f"{self.street} {self.number}".strip()


class HazardArea(models.Model):
    """One area of the hazard map (kind: water, slide, rock, avalanche) or of its survey (kind: survey)."""

    kind = models.CharField(max_length=12)
    level = models.CharField(max_length=40, blank=True)
    survey = models.JSONField(default=dict)
    polygon = models.JSONField()
    west = models.FloatField()
    south = models.FloatField()
    east = models.FloatField()
    north = models.FloatField()

    class Meta:
        verbose_name = "Gefahrengebiet"
        verbose_name_plural = "Gefahrengebiete"
        indexes = [models.Index(fields=["west", "east"])]

    def __str__(self):
        return f"{self.kind} {self.level}"


class ParcelExtract(models.Model):
    """Cache of the official extract. Holds no trace of who asked and is deleted after a few days."""

    egrid = models.CharField(max_length=14, unique=True)
    fetched_at = models.DateTimeField(default=timezone.now)
    data = models.JSONField()
    outline = models.JSONField(default=list)
    map_box = models.JSONField(default=list)
    map_image = models.BinaryField(null=True)
    map_type = models.CharField(max_length=20, blank=True)

    class Meta:
        verbose_name = "Auszug"
        verbose_name_plural = "Auszüge"

    def __str__(self):
        return self.egrid


class MapSheet(models.Model):
    """One image of a map, see maps.py. Holds no trace of who looked at it."""

    level = models.PositiveSmallIntegerField()
    west = models.FloatField()
    south = models.FloatField()
    east = models.FloatField()
    north = models.FloatField()
    image = models.BinaryField()
    fetched_at = models.DateTimeField(default=timezone.now)

    class Meta:
        verbose_name = "Kartenbild"
        verbose_name_plural = "Kartenbilder"
        constraints = [models.UniqueConstraint(fields=["level", "west", "south"], name="one_sheet_per_view")]

    def __str__(self):
        return f"{self.level}: {self.west:.0f} / {self.south:.0f}"
