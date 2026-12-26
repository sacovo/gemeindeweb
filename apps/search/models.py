from django.contrib.postgres.indexes import GinIndex
from django.contrib.postgres.search import SearchVectorField
from django.db import models


class SearchEntry(models.Model):
    """One row per findable page."""

    model = models.CharField(max_length=60)
    object_id = models.BigIntegerField()
    kind = models.CharField(max_length=40)
    title = models.CharField(max_length=400)
    summary = models.CharField(max_length=300, blank=True)
    body = models.TextField(blank=True)
    keywords = models.CharField(max_length=300, blank=True)
    url = models.CharField(max_length=300)
    date = models.DateField(null=True)
    visible_until = models.DateField(null=True)
    boost = models.FloatField(default=0)
    folded = models.CharField(max_length=800)
    vector = SearchVectorField(null=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["model", "object_id"], name="one_entry_per_object")]
        indexes = [
            GinIndex(fields=["vector"]),
            GinIndex(fields=["folded"], opclasses=["gin_trgm_ops"], name="search_folded_trgm"),
        ]

    def __str__(self):
        return self.title


class Synonym(models.Model):
    term = models.CharField("Gesucht wird", max_length=60, unique=True)
    meanings = models.CharField("Gemeint ist", max_length=300, help_text="Mehrere mit Komma trennen.")

    class Meta:
        ordering = ["term"]
        verbose_name = "Suchbegriff"
        verbose_name_plural = "Suchbegriffe"

    def __str__(self):
        return self.term
