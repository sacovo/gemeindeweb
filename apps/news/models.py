from django.db import models
from django.db.models import Q
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format

from apps.core.models import HtmlField
from apps.core.personal_data import PersonalData, PersonalDataQuerySet


class ArticleQuerySet(PersonalDataQuerySet):
    def published(self, today=None):
        today = today or timezone.localdate()
        return self.not_expired().filter(published_on__lte=today)

    def scheduled(self, today=None):
        today = today or timezone.localdate()
        return self.filter(published_on__gt=today)


class Article(PersonalData):
    title = models.CharField("Titel", max_length=240)
    published_on = models.DateField("Datum", default=timezone.localdate)
    body = HtmlField("Text", blank=True)
    source_url = models.URLField("Quelle", max_length=500, blank=True)

    objects = ArticleQuerySet.as_manager()

    class Meta(PersonalData.Meta):
        abstract = False
        ordering = ["-published_on", "-pk"]
        verbose_name = "Neuigkeit"
        verbose_name_plural = "Neuigkeiten"

    def __str__(self):
        return self.title

    def publication_status(self, today=None):
        today = today or timezone.localdate()
        return "oeffentlich" if self.published_on and self.published_on <= today else "geplant"

    def get_absolute_url(self):
        return reverse("article", args=[self.pk])

    def search_document(self):
        if self.published_on > timezone.localdate() or self.is_expired:
            return None
        return {
            "kind": "Aktuelles",
            "title": self.title,
            "summary": "",
            "body": self.body,
            "date": self.published_on,
            "visible_until": self.last_public_day,
        }


class EventQuerySet(PersonalDataQuerySet):
    def upcoming(self):
        today = timezone.localdate()
        return self.not_expired().filter(Q(starts_on__gte=today) | Q(ends_on__gte=today)).order_by("starts_on", "title")

    def starting(self):
        """Without series that began earlier; they would fill every list for years."""
        return self.upcoming().filter(starts_on__gte=timezone.localdate())

    def running(self):
        return self.upcoming().filter(starts_on__lt=timezone.localdate()).order_by("ends_on", "title")


class Event(PersonalData):
    title = models.CharField("Titel", max_length=240)
    starts_on = models.DateField("Von")
    ends_on = models.DateField("Bis", null=True, blank=True)
    location = models.CharField("Ort", max_length=200, blank=True)
    organiser = models.CharField("Veranstalter", max_length=200, blank=True)
    description = HtmlField("Beschreibung", blank=True)
    source_url = models.URLField("Weitere Angaben", max_length=500, blank=True)

    objects = EventQuerySet.as_manager()

    class Meta(PersonalData.Meta):
        abstract = False
        ordering = ["starts_on", "title"]
        verbose_name = "Veranstaltung"
        verbose_name_plural = "Veranstaltungen"

    def __str__(self):
        return self.title

    def get_absolute_url(self):
        return reverse("event", args=[self.pk])

    @property
    def agenda_row(self):
        until = f"Bis {date_format(self.ends_on, 'j. F Y')}" if self.ends_on and self.ends_on != self.starts_on else ""
        return {
            "date": self.starts_on,
            "kind": "Veranstaltung",
            "title": self.title,
            "meta": ", ".join(filter(None, [until, self.location])),
            "url": self.get_absolute_url(),
        }

    def search_document(self):
        if self.is_expired:
            return None
        return {
            "kind": "Veranstaltung",
            "title": self.title,
            "summary": self.location,
            "body": self.description,
            "date": self.starts_on,
            "visible_until": min(filter(None, [self.ends_on or self.starts_on, self.last_public_day])),
        }
