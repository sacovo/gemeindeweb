from datetime import timedelta

from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q
from django.urls import reverse
from django.utils import timezone

from apps.notices.models import Notice


def next_friday():
    today = timezone.localdate()
    return today + timedelta(days=(4 - today.weekday()) % 7)


class IssueQuerySet(models.QuerySet):
    def public(self):
        return self.filter(published_at__isnull=False, date__lte=timezone.localdate())


class Issue(models.Model):
    """A numbered issue of the official notices. Once published, it never changes."""

    date = models.DateField("Erscheint am", default=next_friday)
    notices = models.ManyToManyField(Notice, related_name="issues", verbose_name="Mitteilungen")
    year = models.PositiveSmallIntegerField("Jahr", null=True, editable=False)
    number = models.PositiveSmallIntegerField("Nummer", null=True, editable=False)
    published_at = models.DateTimeField("Veröffentlicht", null=True, editable=False)
    published_by = models.CharField("Veröffentlicht durch", max_length=150, blank=True, editable=False)
    archived_at = models.DateTimeField("Archiviert", null=True, editable=False)

    objects = IssueQuerySet.as_manager()

    class Meta:
        ordering = ["-date", "-pk"]
        verbose_name = "Amtliche Ausgabe"
        verbose_name_plural = "Amtliche Ausgaben"
        permissions = [("publish_issue", "Kann Amtliche Ausgaben veröffentlichen")]
        constraints = [models.UniqueConstraint(fields=["year", "number"], name="issue_number_once_per_year")]

    def __str__(self):
        return f"Ausgabe {self.label}" if self.number else f"Entwurf für den {self.date:%d.%m.%Y}"

    @property
    def label(self):
        return f"{self.number}/{self.year}"

    def clean(self):
        if self.published_at:
            raise ValidationError("Eine veröffentlichte Ausgabe lässt sich nicht mehr ändern.")
        if self.date and self.date < timezone.localdate():
            raise ValidationError({"date": "Das Datum darf nicht in der Vergangenheit liegen."})

    def get_absolute_url(self):
        return reverse("issue", args=[self.year, self.number])

    def search_document(self):
        if not type(self).objects.public().filter(pk=self.pk).exists():
            return None
        return {
            "kind": "Amtlich",
            "title": f"Amtliche Ausgabe {self.label}",
            "summary": f"Erschienen am {self.date:%d.%m.%Y}",
            "body": "",
            "keywords": "Amtsblatt, amtliche Publikation, PDF",
            "date": self.date,
        }


class DocumentQuerySet(models.QuerySet):
    def public(self):
        """The issue itself stays. An attachment only as long as its notice is public."""
        today = timezone.localdate()
        return self.filter(issue__in=Issue.objects.public(), erased_at=None).filter(
            Q(position=0) | Q(public_until__gte=today, notice__in=Notice.objects.public())
        )


class Document(models.Model):
    """The signed PDF, kept in the database: saved together with the issue or not at all."""

    issue = models.ForeignKey(Issue, models.CASCADE, related_name="documents")
    position = models.PositiveSmallIntegerField(help_text="0 is the issue, 1 and up are attachments")
    notice = models.ForeignKey(Notice, models.SET_NULL, null=True, related_name="documents")
    content = models.BinaryField()
    size = models.PositiveIntegerField()
    sha256 = models.CharField(max_length=64, db_index=True)
    signed_by = models.CharField(max_length=200, blank=True)
    public_until = models.DateField(null=True)
    erased_at = models.DateTimeField(null=True)

    objects = DocumentQuerySet.as_manager()

    class Meta:
        ordering = ["position"]
        verbose_name = "PDF"
        verbose_name_plural = "PDFs"
        constraints = [
            models.UniqueConstraint(fields=["issue", "position"], name="document_position_once"),
            models.CheckConstraint(
                name="attachment_needs_date", condition=Q(position=0) | Q(public_until__isnull=False)
            ),
        ]

    def __str__(self):
        return f"{self.issue}, {self.name}"

    @property
    def name(self):
        return f"Beilage {self.position}" if self.position else "Ausgabe"

    @property
    def filename(self):
        suffix = f"-beilage-{self.position}" if self.position else ""
        return f"amtliche-ausgabe-{self.issue.year}-{self.issue.number:02d}{suffix}.pdf"

    def get_absolute_url(self):
        return reverse("issue_document", args=[self.issue.year, self.issue.number, self.position])
