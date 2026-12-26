from datetime import timedelta

from django.db import models
from django.urls import reverse
from django.utils import timezone

from apps.core.models import HtmlField


class SessionQuerySet(models.QuerySet):
    def upcoming(self):
        return self.filter(starts_at__gte=timezone.now() - timedelta(hours=3), is_cancelled=False).order_by("starts_at")

    def past(self):
        return self.filter(starts_at__lt=timezone.now() - timedelta(hours=3)).order_by("-starts_at")


class Session(models.Model):
    title = models.CharField("Titel", max_length=200)
    starts_at = models.DateTimeField("Beginn")
    location = models.CharField("Ort", max_length=160, blank=True)
    agenda = HtmlField("Traktanden", blank=True)
    is_cancelled = models.BooleanField("Abgesagt", default=False)

    objects = SessionQuerySet.as_manager()

    class Meta:
        ordering = ["-starts_at"]
        verbose_name = "Sitzung"
        verbose_name_plural = "Sitzungen"

    def __str__(self):
        return f"{self.title}, {timezone.localtime(self.starts_at):%d.%m.%Y}"

    def get_absolute_url(self):
        return reverse("session", args=[self.pk])

    @property
    def local_date(self):
        return timezone.localdate(self.starts_at)

    @property
    def is_past(self):
        return self.starts_at < timezone.now() - timedelta(hours=3)

    @property
    def agenda_row(self):
        time = f"{timezone.localtime(self.starts_at):%H.%M} Uhr"
        return {
            "date": self.local_date,
            "kind": "Politik",
            "title": self.title,
            "meta": f"{time}, {self.location}" if self.location else time,
            "note": "Abgesagt" if self.is_cancelled else "",
            "url": self.get_absolute_url(),
        }

    def search_document(self):
        return {
            "kind": "Politik",
            "title": str(self),
            "summary": self.location,
            "body": self.agenda,
            "date": timezone.localdate(self.starts_at),
        }


class Business(models.Model):
    number = models.CharField("Nummer", max_length=20, unique=True)
    title = models.CharField("Titel", max_length=400)
    kind = models.CharField("Art", max_length=60)
    date = models.DateField("Datum")
    summary = HtmlField("Worum geht es?", blank=True, help_text="Zwei bis drei Sätze in einfacher Sprache.")
    sessions = models.ManyToManyField(Session, blank=True, related_name="business", verbose_name="Sitzungen")

    class Meta:
        ordering = ["-date", "-number"]
        verbose_name = "Geschäft"
        verbose_name_plural = "Geschäfte"

    def __str__(self):
        return f"{self.number} {self.title}"

    def get_absolute_url(self):
        return reverse("business", args=[self.number])

    def search_document(self):
        return {
            "kind": "Politik",
            "title": self.title,
            "summary": f"{self.kind} {self.number}",
            "body": self.summary,
            "keywords": self.number,
            "date": self.date,
        }


class BusinessDocument(models.Model):
    business = models.ForeignKey(Business, models.CASCADE, related_name="documents")
    title = models.CharField("Titel", max_length=300)
    url = models.URLField("Adresse", max_length=500)

    class Meta:
        ordering = ["pk"]
        verbose_name = "Dokument"
        verbose_name_plural = "Dokumente"

    def __str__(self):
        return self.title
