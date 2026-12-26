from django.core.exceptions import ValidationError
from django.db import models
from django.urls import reverse

from apps.core.models import HtmlField


class Topic(models.Model):
    name = models.CharField("Name", max_length=80)
    slug = models.SlugField(max_length=80, unique=True)
    intro = models.CharField("Kurzbeschreibung", max_length=200, blank=True)
    position = models.PositiveSmallIntegerField("Reihenfolge", default=0)

    class Meta:
        ordering = ["position", "name"]
        verbose_name = "Thema"
        verbose_name_plural = "Themen"

    def __str__(self):
        return self.name

    def get_absolute_url(self):
        return reverse("topic", args=[self.slug])

    def search_document(self):
        return {"kind": "Thema", "title": self.name, "summary": self.intro, "body": "", "boost": 0.2}


class ServiceQuerySet(models.QuerySet):
    def published(self):
        return self.filter(is_published=True)


class Service(models.Model):
    class Action(models.TextChoices):
        PORTAL = "portal", "Online beim Kanton"
        EXTERNAL = "external", "Online bei Partner"
        FORM = "form", "Online-Formular"
        PDF = "pdf", "PDF-Formular"
        CONTACT = "contact", "Persönlich oder telefonisch"

    BUTTONS = {
        "portal": "Online erledigen",
        "external": "Online erledigen",
        "form": "Formular ausfüllen",
        "pdf": "PDF herunterladen",
    }

    title = models.CharField("Titel", max_length=160, help_text="So, wie die Leute danach suchen.")
    slug = models.SlugField(max_length=160, unique=True)
    summary = models.CharField("Kurz gesagt", max_length=240, blank=True)
    description = HtmlField("Beschreibung", blank=True)
    requirements = models.TextField("Das brauchen Sie", blank=True, help_text="Ein Punkt pro Zeile.")
    cost = models.CharField("Kosten", max_length=160, blank=True)
    duration = models.CharField("Dauer", max_length=160, blank=True)
    action = models.CharField("Weg", max_length=10, choices=Action, default=Action.CONTACT)
    action_url = models.URLField("Adresse", max_length=500, blank=True)
    department = models.ForeignKey(
        "directory.Department",
        models.SET_NULL,
        null=True,
        blank=True,
        related_name="services",
        verbose_name="Zuständig",
    )
    topics = models.ManyToManyField(Topic, blank=True, related_name="services", verbose_name="Themen")
    keywords = models.CharField("Suchbegriffe", max_length=300, blank=True)
    top_position = models.PositiveSmallIntegerField("Platz auf der Startseite", null=True, blank=True)
    is_published = models.BooleanField("Veröffentlicht", default=True)
    reviewed_on = models.DateField("Zuletzt geprüft", null=True, blank=True)

    objects = ServiceQuerySet.as_manager()

    class Meta:
        ordering = ["title"]
        verbose_name = "Dienstleistung"
        verbose_name_plural = "Dienstleistungen"

    def __str__(self):
        return self.title

    def clean(self):
        if self.action != self.Action.CONTACT and not self.action_url:
            raise ValidationError({"action_url": "Für diesen Weg braucht es eine Adresse."})

    def get_absolute_url(self):
        return reverse("service", args=[self.slug])

    @property
    def button(self):
        return self.BUTTONS.get(self.action, "") if self.action_url else ""

    @property
    def is_online(self):
        return self.action in ("portal", "external", "form")

    @property
    def requirement_list(self):
        return [line.strip() for line in self.requirements.splitlines() if line.strip()]

    def search_document(self):
        if not self.is_published:
            return None
        return {
            "kind": "Dienstleistung",
            "title": self.title,
            "summary": self.summary,
            "boost": 0.35,
            "body": f"{self.description} {self.requirements}",
            "keywords": self.keywords,
        }
