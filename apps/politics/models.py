from datetime import timedelta

from django.core.exceptions import ValidationError
from django.db import models
from django.urls import reverse
from django.utils import timezone

from apps.core.models import HtmlField
from apps.core.personal_data import PersonalData, PersonalDataQuerySet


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


class Business(PersonalData):
    number = models.CharField("Nummer", max_length=20, unique=True)
    title = models.CharField("Titel", max_length=400)
    kind = models.CharField("Art", max_length=60)
    date = models.DateField("Datum")
    summary = HtmlField("Worum geht es?", blank=True, help_text="Zwei bis drei Sätze in einfacher Sprache.")
    sessions = models.ManyToManyField(Session, blank=True, related_name="business", verbose_name="Sitzungen")

    objects = PersonalDataQuerySet.as_manager()

    class Meta(PersonalData.Meta):
        abstract = False
        ordering = ["-date", "-number"]
        verbose_name = "Geschäft"
        verbose_name_plural = "Geschäfte"

    def __str__(self):
        return f"{self.number} {self.title}"

    def get_absolute_url(self):
        return reverse("business", args=[self.number])

    def search_document(self):
        if self.is_expired:
            return None
        return {
            "kind": "Politik",
            "title": self.title,
            "summary": f"{self.kind} {self.number}",
            "body": self.summary,
            "keywords": self.number,
            "date": self.date,
            "visible_until": self.last_public_day,
        }


class BusinessDocumentQuerySet(PersonalDataQuerySet):
    def not_expired(self):
        """A document is only as public as its file, and without a file or an address there is nothing to show."""
        return (
            super()
            .not_expired()
            .exclude(file__personal_data="yes", file__delete_on__lte=timezone.localdate())
            .exclude(file__isnull=False, file__personal_data="")
            .exclude(url="", file=None)
        )


class BusinessDocument(PersonalData):
    business = models.ForeignKey(Business, models.CASCADE, related_name="documents")
    title = models.CharField("Titel", max_length=300)
    url = models.URLField("Adresse", max_length=500, blank=True)
    file = models.ForeignKey(
        "pages.Media",
        models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name="Datei",
        help_text="Aus der Mediathek. Geht der Adresse vor.",
    )

    objects = BusinessDocumentQuerySet.as_manager()

    class Meta(PersonalData.Meta):
        abstract = False
        ordering = ["pk"]
        verbose_name = "Dokument"
        verbose_name_plural = "Dokumente"

    def clean(self):
        if self.file:
            if self.file.is_expired:
                raise ValidationError({"file": "Diese Datei ist abgelaufen."})
            if not self.file.personal_data:
                raise ValidationError({"file": "Bei dieser Datei ist die Frage nach Personendaten noch offen."})
            if self.file.personal_data == "yes":
                # The document cannot be less personal than its file, nor stay longer.
                self.personal_data = "yes"
                self.delete_on = min(filter(None, [self.delete_on, self.file.delete_on]))
        elif not self.url:
            raise ValidationError({"url": "Adresse angeben oder eine Datei wählen."})
        super().clean()

    @classmethod
    def pii_public(cls):
        return cls.objects.not_expired()

    def pii_library(self):
        return self.file.pii_files() if self.file else []

    def pii_admin_url(self, request=None):
        return reverse("admin:politics_business_change", args=[self.business_id]) + "#documents"

    def __str__(self):
        return self.title
