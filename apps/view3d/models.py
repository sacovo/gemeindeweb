from django.core.exceptions import ValidationError
from django.db import models


class Place(models.Model):
    """A place to fly to. Without any, the page shows those of the prepared data."""

    class Distance(models.IntegerChoices):
        NEAR = 600, "Nah: ein Gebäude"
        MIDDLE = 1600, "Mittel: ein Quartier"
        FAR = 5000, "Weit: ein See oder Berg"

    class View(models.IntegerChoices):
        """Where the visitor looks. The camera stands on the opposite side."""

        NORTH = 0, "Norden"
        NORTH_WEST = 45, "Nordwesten"
        WEST = 90, "Westen"
        SOUTH_WEST = 135, "Südwesten"
        SOUTH = 180, "Süden"
        SOUTH_EAST = 225, "Südosten"
        EAST = 270, "Osten"
        NORTH_EAST = 315, "Nordosten"

    name = models.CharField("Name", max_length=40, help_text="Nur öffentliche Orte, keine privaten Häuser.")
    text = models.CharField("Beschreibung", max_length=160, blank=True, help_text="Ein Satz, was dort zu sehen ist.")
    east = models.PositiveIntegerField("Koordinate Ost")
    north = models.PositiveIntegerField("Koordinate Nord")
    distance = models.PositiveSmallIntegerField("Entfernung", choices=Distance, default=Distance.NEAR)
    azimuth = models.PositiveSmallIntegerField("Blick nach", choices=View, default=View.NORTH)
    position = models.PositiveSmallIntegerField("Reihenfolge", default=0)

    class Meta:
        ordering = ["position", "name"]
        verbose_name, verbose_name_plural = "Ort", "Orte"

    def __str__(self):
        return self.name

    def clean(self):
        from . import data

        manifest = data.current()
        if manifest and self.east and self.north:
            west, south, east, north = manifest["bbox"]
            if not (west < self.east < east and south < self.north < north):
                raise ValidationError(f"Dieser Punkt liegt nicht in der Gemeinde {manifest['name']}.")

    def as_dict(self):
        fields = ("name", "text", "east", "north", "distance", "azimuth")
        return {field: getattr(self, field) for field in fields}


class Description(models.Model):
    """The commune in words, for everyone who cannot see the pictures. At most one row."""

    text = models.TextField(
        "Beschreibung",
        max_length=1200,
        help_text="Was ist zu sehen? Lage, Täler, Ortsteile, Gewässer. Ersetzt die mitgelieferte Beschreibung.",
    )

    class Meta:
        verbose_name = verbose_name_plural = "Beschreibung der Gemeinde"

    def __str__(self):
        return "Beschreibung der Gemeinde"

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)
