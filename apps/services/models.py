from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q
from django.urls import reverse
from django.utils.html import strip_tags

from apps.core.models import HtmlField


def split_lines(text):
    return [line.strip() for line in text.splitlines() if line.strip()]


class TopicQuerySet(models.QuerySet):
    def in_use(self):
        """Topics with at least one published service."""
        published = Service.objects.published()
        return self.filter(Q(services__in=published) | Q(groups__services__in=published)).distinct()


class Topic(models.Model):
    name = models.CharField("Name", max_length=80)
    slug = models.SlugField(max_length=80, unique=True)
    intro = models.CharField("Kurzbeschreibung", max_length=200, blank=True)
    keywords = models.CharField(
        "Suchbegriffe",
        max_length=300,
        blank=True,
        help_text="Wörter aus dem Alltag, mit Komma getrennt. Zum Beispiel: Schulden, kein Geld.",
    )
    department = models.ForeignKey(
        "directory.Department",
        models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name="Zuständig",
        help_text="Diese Abteilung steht unter «Fragen?». Leer: Kontakt der Gemeinde.",
    )
    position = models.PositiveSmallIntegerField("Reihenfolge", default=0)

    objects = TopicQuerySet.as_manager()

    class Meta:
        ordering = ["position", "name"]
        verbose_name = "Thema"
        verbose_name_plural = "Themen"

    def __str__(self):
        return self.name

    def get_absolute_url(self):
        return reverse("topic", args=[self.slug])

    def search_document(self):
        steps = [f"{s.title} {s.text}" for s in self.steps.all()]
        return {
            "kind": "Thema",
            "title": self.name,
            "summary": self.intro,
            "body": " ".join([*steps, *(g.name for g in self.groups.all())]),
            "keywords": self.keywords,
            "boost": 0.9,
        }


class ServiceQuerySet(models.QuerySet):
    def published(self):
        return self.filter(is_published=True)

    def top(self):
        """What most people come for, chosen by the editors."""
        return self.published().filter(top_position__isnull=False).order_by("top_position")

    def in_topic(self, topic):
        """Assigned to the topic itself or to one of its groups."""
        return self.filter(Q(topics=topic) | Q(topic_groups__topic=topic)).distinct()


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
    SHORT = {"portal": "Online", "external": "Online", "form": "Online", "pdf": "PDF", "contact": "Persönlich"}
    ONLINE = ("portal", "external", "form")

    title = models.CharField("Titel", max_length=160, help_text="So, wie die Leute danach suchen.")
    slug = models.SlugField(max_length=160, unique=True)
    summary = models.CharField("Kurz gesagt", max_length=240, blank=True)
    description = HtmlField("Beschreibung", blank=True)
    requirements = models.TextField(
        "Das brauchen Sie",
        blank=True,
        help_text="Ein Punkt pro Zeile. Gibt es unten mehrere Wege, gehören Unterlagen, Kosten und Dauer dorthin.",
    )
    cost = models.CharField("Kosten", max_length=160, blank=True)
    duration = models.CharField("Dauer", max_length=160, blank=True)
    action = models.CharField("Weg", max_length=10, choices=Action, default=Action.CONTACT)
    action_url = models.URLField("Adresse", max_length=500, blank=True)
    form = models.ForeignKey(
        "forms.FormDefinition",
        models.SET_NULL,
        null=True,
        blank=True,
        related_name="services",
        verbose_name="Formular dieser Website",
        help_text="Beim Weg «Online-Formular». Braucht keine Adresse.",
    )
    button_label = models.CharField(
        "Text auf dem Knopf", max_length=60, blank=True, help_text="Zum Beispiel: Auszug online bestellen."
    )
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
        has_form = self.action == self.Action.FORM and self.form_id
        if self.action != self.Action.CONTACT and not self.action_url and not has_form:
            raise ValidationError({"action_url": "Für diesen Weg braucht es eine Adresse."})

    def get_absolute_url(self):
        return reverse("service", args=[self.slug])

    @property
    def online_form(self):
        """The form of this website, as long as it is public. Otherwise the address applies, as before."""
        form = self.form if self.action == self.Action.FORM else None
        return form if form and form.is_published and not form.is_expired else None

    @property
    def button(self):
        return (self.button_label or self.BUTTONS.get(self.action, "")) if self.action_url or self.online_form else ""

    @property
    def short_action(self):
        return self.SHORT[self.action]

    @property
    def is_online(self):
        return self.action in self.ONLINE

    @property
    def requirement_list(self):
        return split_lines(self.requirements)

    @property
    def details(self):
        """The description, unless it only repeats the summary."""
        same = " ".join(strip_tags(self.description).split()) == " ".join(self.summary.split())
        return "" if same else self.description

    @property
    def action_cost(self):
        """What the main button costs, shown right beside it."""
        routes = self.routes.all()
        if not routes:
            return self.cost
        return next((r.cost for r in routes if r.kind == "online"), "") if self.button else ""

    @property
    def by_phone(self):
        """Without a button, calling is the main action. Not if people have to come in person."""
        routes = self.routes.all()
        return not self.button and (not routes or any(r.kind == "phone" for r in routes))

    def search_document(self):
        if not self.is_published:
            return None
        routes = [f"{r.title} {r.note} {r.requirements}" for r in self.routes.all()]
        return {
            "kind": "Dienstleistung",
            "title": self.title,
            "summary": self.summary,
            "boost": 0.9,
            "body": " ".join([self.description, self.requirements, *routes]),
            "keywords": self.keywords,
        }


class ServiceRoute(models.Model):
    """One way to get a service done, with its own papers and price."""

    class Kind(models.TextChoices):
        ONLINE = "online", "Online"
        COUNTER = "counter", "Am Schalter"
        PHONE = "phone", "Telefonisch"
        POST = "post", "Schriftlich"

    service = models.ForeignKey(Service, models.CASCADE, related_name="routes")
    kind = models.CharField("Weg", max_length=10, choices=Kind)
    title = models.CharField(
        "Titel", max_length=80, blank=True, help_text="Nur nötig, wenn es denselben Weg mehrmals gibt."
    )
    note = models.TextField("So geht es", max_length=500, blank=True)
    requirements = models.TextField("Das brauchen Sie", blank=True, help_text="Ein Punkt pro Zeile.")
    cost = models.CharField("Kosten", max_length=160, blank=True)
    duration = models.CharField("Dauer", max_length=160, blank=True)
    position = models.PositiveSmallIntegerField("Reihenfolge", default=0)

    class Meta:
        ordering = ["position", "pk"]
        verbose_name = "Weg"
        verbose_name_plural = "Wege: online, am Schalter, schriftlich"

    def __str__(self):
        return self.title or self.get_kind_display()

    @property
    def requirement_list(self):
        return split_lines(self.requirements)


class TopicStep(models.Model):
    """What to do first. Shown above the services of a topic."""

    topic = models.ForeignKey(Topic, models.CASCADE, related_name="steps")
    title = models.CharField("Titel", max_length=120)
    text = models.TextField("Text", max_length=400, blank=True)
    service = models.ForeignKey(
        Service, models.SET_NULL, null=True, blank=True, related_name="+", verbose_name="Dienstleistung"
    )
    department = models.ForeignKey(
        "directory.Department",
        models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name="Abteilung",
        help_text="Ihre Telefonnummer wird angezeigt.",
    )
    phone = models.CharField(
        "Andere Telefonnummer", max_length=30, blank=True, help_text="Zum Beispiel ein Notruf wie 117."
    )
    position = models.PositiveSmallIntegerField("Reihenfolge", default=0)

    class Meta:
        ordering = ["position", "pk"]
        verbose_name = "Erster Schritt"
        verbose_name_plural = "Zuerst: ein bis vier erste Schritte"

    def __str__(self):
        return self.title


class TopicGroup(models.Model):
    """Services of a topic that belong to the same situation."""

    topic = models.ForeignKey(Topic, models.CASCADE, related_name="groups")
    name = models.CharField("Situation", max_length=80, help_text="Aus Sicht der Leute: Ich habe Schulden.")
    services = models.ManyToManyField(Service, blank=True, related_name="topic_groups", verbose_name="Dienstleistungen")
    position = models.PositiveSmallIntegerField("Reihenfolge", default=0)

    class Meta:
        ordering = ["position", "pk"]
        verbose_name = "Gruppe"
        verbose_name_plural = "Gruppen nach Situation"

    def __str__(self):
        return self.name
