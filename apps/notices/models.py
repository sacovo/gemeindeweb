from datetime import timedelta

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q
from django.urls import reverse
from django.utils import timezone

from apps.core.models import HtmlField


class NoticeQuerySet(models.QuerySet):
    def public(self, today=None):
        """The only way public pages may read notices. Does not rely on a running worker."""
        today = today or timezone.localdate()
        return self.filter(is_published=True, published_on__lte=today).filter(
            Q(public_until=None) | Q(public_until__gte=today)
        )

    def expired(self, today=None):
        today = today or timezone.localdate()
        return self.filter(public_until__lt=today)

    def drafts(self, today=None):
        today = today or timezone.localdate()
        return self.filter(is_published=False).filter(Q(public_until=None) | Q(public_until__gte=today))

    def scheduled(self, today=None):
        today = today or timezone.localdate()
        return self.filter(is_published=True, published_on__gt=today).filter(
            Q(public_until=None) | Q(public_until__gte=today)
        )


class Notice(models.Model):
    class Kind(models.TextChoices):
        BUILDING = "baugesuch", "Baugesuch"
        DECISION = "beschluss", "Beschluss"
        VOTE = "abstimmung", "Wahl oder Abstimmung"
        TRAFFIC = "verkehr", "Verkehrsanordnung"
        OTHER = "andere", "Mitteilung"

    kind = models.CharField("Art", max_length=12, choices=Kind)
    title = models.CharField("Titel", max_length=200)
    body = HtmlField("Text", blank=True)
    applicant = models.CharField("Bauherrschaft", max_length=200, blank=True)
    location = models.CharField("Standort", max_length=200, blank=True)
    display_place = models.CharField("Auflageort", max_length=200, blank=True)
    published_on = models.DateField("Publiziert am", default=timezone.localdate)
    deadline = models.DateField(
        "Frist bis", null=True, blank=True, help_text="Bei Baugesuchen ohne Angabe: 30 Tage ab Publikation."
    )
    contains_personal_data = models.BooleanField("Enthält Personendaten", default=True)
    public_until = models.DateField(
        "Öffentlich bis",
        null=True,
        blank=True,
        help_text="Danach verschwindet die Mitteilung automatisch von der Website.",
    )
    is_example = models.BooleanField("Erfundenes Beispiel", default=False)
    is_published = models.BooleanField("Veröffentlicht", default=False)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name="Zuletzt bearbeitet von",
        editable=False,
    )
    published_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name="Veröffentlicht von",
        editable=False,
    )

    objects = NoticeQuerySet.as_manager()

    class Meta:
        ordering = ["-published_on", "title"]
        verbose_name = "Amtliche Mitteilung"
        verbose_name_plural = "Amtliche Mitteilungen"
        permissions = [("publish_notice", "Darf amtliche Mitteilungen veröffentlichen und zurückziehen")]
        constraints = [
            models.CheckConstraint(
                name="personal_data_needs_expiry",
                condition=Q(contains_personal_data=False) | Q(public_until__isnull=False),
            )
        ]

    def __str__(self):
        return self.title

    OFFICIAL = ["kind", "title", "body", "applicant", "location", "display_place", "published_on", "deadline"]

    def in_official_issue(self):
        return bool(self.pk) and self.issues.filter(published_at__isnull=False).exists()

    def clean(self):
        if self.in_official_issue():
            printed = type(self).objects.get(pk=self.pk)
            if any(getattr(self, f) != getattr(printed, f) for f in self.OFFICIAL):
                raise ValidationError(
                    "Diese Mitteilung ist in einer amtlichen Ausgabe erschienen und lässt sich nicht mehr ändern. "
                    "Erfassen Sie eine neue Mitteilung als Berichtigung."
                )
        if self.kind != self.Kind.BUILDING:
            # The form hides these fields for other kinds. Leftovers would still be public.
            self.applicant = self.display_place = ""
        if self.kind == self.Kind.BUILDING:
            missing = {
                f: "Bei Baugesuchen vorgeschrieben."
                for f in ("applicant", "location", "display_place")
                if not getattr(self, f)
            }
            if missing:
                raise ValidationError(missing)
            if not self.deadline and self.published_on:
                self.deadline = self.published_on + timedelta(days=30)
        if self.contains_personal_data and not self.public_until:
            raise ValidationError({"public_until": "Bei Personendaten braucht es ein Ablaufdatum."})
        if self.deadline and self.public_until and self.public_until < self.deadline:
            raise ValidationError({"public_until": "Darf nicht vor Ablauf der Frist liegen."})

    def get_absolute_url(self):
        return reverse("notice", args=[self.pk])

    def publication_status(self, today=None):
        """Matches NoticeQuerySet.public(), .drafts(), .scheduled(), and .expired()."""
        today = today or timezone.localdate()
        if self.public_until and self.public_until < today:
            return "abgelaufen"
        if not self.is_published:
            return "entwurf"
        if self.published_on and self.published_on > today:
            return "geplant"
        return "oeffentlich"

    @property
    def days_left(self):
        return (self.deadline - timezone.localdate()).days if self.deadline else None

    @property
    def time_left(self):
        days = self.days_left
        if days is None:
            return ""
        if days < 0:
            return "Frist abgelaufen"
        return {0: "Frist endet heute", 1: "Noch 1 Tag"}.get(days, f"Noch {days} Tage")

    @property
    def takes_objections(self):
        return self.kind == self.Kind.BUILDING and self.days_left is not None and self.days_left >= 0

    @property
    def deadline_label(self):
        return "Einwendungen bis" if self.kind == self.Kind.BUILDING else "Frist bis"

    @property
    def agenda_row(self):
        return {
            "date": self.deadline,
            "kind": self.get_kind_display(),
            "title": self.title,
            "meta": self.time_left,
            "url": self.get_absolute_url(),
        }

    def search_document(self):
        if not type(self).objects.public().filter(pk=self.pk).exists():
            return None
        return {
            "kind": "Amtlich",
            "title": self.title,
            "summary": self.location,
            "body": self.body,
            "keywords": self.get_kind_display(),
            "date": self.published_on,
            "visible_until": self.public_until,
        }
