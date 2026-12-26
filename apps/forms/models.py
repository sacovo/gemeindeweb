import secrets
from datetime import timedelta

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format

from apps.core.personal_data import PersonalData, PersonalDataQuerySet

from . import crypto

# Without letters and digits that look or sound alike, because people read it out on the phone.
REFERENCE_LETTERS = "23456789BCDFGHJKMNPQRSTVWXZ"
MAX_FILES = 5
MAX_OPTIONS = 40


class FormDefinitionQuerySet(PersonalDataQuerySet):
    def published(self):
        return self.not_expired().filter(is_published=True)


class FormDefinition(PersonalData):
    """The question about personal data is about the text of the form. Entries always have their own date."""

    title = models.CharField("Titel", max_length=120, help_text="Was die Leute tun wollen: Hund anmelden.")
    slug = models.SlugField(max_length=120, unique=True)
    intro = models.TextField("Einleitung", max_length=400, blank=True, help_text="Ein bis zwei Sätze.")
    department = models.ForeignKey(
        "directory.Department",
        models.SET_NULL,
        null=True,
        related_name="+",
        verbose_name="Zuständig",
        help_text="Steht als Kontakt neben dem Formular.",
    )
    is_published = models.BooleanField("Veröffentlicht", default=False)
    open_from = models.DateField("Offen ab", null=True, blank=True, help_text="Leer: sofort.")
    open_until = models.DateField("Offen bis und mit", null=True, blank=True, help_text="Leer: ohne Ende.")
    max_entries = models.PositiveIntegerField(
        "Höchstzahl Einträge",
        null=True,
        blank=True,
        validators=[MinValueValidator(1)],
        help_text="Zum Beispiel die Anzahl Plätze. Leer: unbegrenzt.",
    )
    check_step = models.BooleanField(
        "Kontrolle vor dem Absenden", default=False, help_text="Zeigt alle Angaben nochmals an, bevor sie abgehen."
    )
    confirmation = models.TextField(
        "Text nach dem Absenden",
        max_length=600,
        default="Wir prüfen Ihre Angaben und melden uns, wenn wir Fragen haben.",
        help_text="Sagen Sie, was als Nächstes geschieht.",
    )
    notify_email = models.EmailField(
        "Neue Einträge melden an", blank=True, help_text="Leer: E-Mail der Abteilung. Ohne die Angaben selbst."
    )
    privacy = models.CharField(
        "Satz zum Datenschutz",
        max_length=300,
        default="Wir brauchen Ihre Angaben nur für dieses Anliegen.",
        help_text="Die Löschfrist steht automatisch dahinter.",
    )
    keep_days = models.PositiveSmallIntegerField(
        "Einträge löschen nach (Tage)",
        default=30,
        validators=[MinValueValidator(1), MaxValueValidator(180)],
        help_text="Höchstens 180. Danach sind Einträge und Dateien endgültig weg.",
    )
    # Counted, so that places stay taken after old entries were deleted.
    entry_count = models.PositiveIntegerField("Eingegangen", default=0, editable=False)

    objects = FormDefinitionQuerySet.as_manager()

    class Meta(PersonalData.Meta):
        abstract = False
        ordering = ["title"]
        verbose_name = "Formular"
        verbose_name_plural = "Formulare"

    def __str__(self):
        return self.title

    def get_absolute_url(self):
        return reverse("form", args=[self.slug])

    def needs_personal_data_answer(self):
        return self.is_published

    def clean(self):
        super().clean()
        if self.open_from and self.open_until and self.open_until < self.open_from:
            raise ValidationError({"open_until": "Das Ende liegt vor dem Anfang."})
        if self.is_published and not settings.DEMO_FOLDER and not crypto.available():
            raise ValidationError(
                {"is_published": "Der Schlüssel für Formulare fehlt (FORMS_KEY). Bitte melden Sie das der Technik."}
            )

    def save(self, *args, **kwargs):
        """A shorter period also counts for entries that are already here. A longer one does not: it was promised."""
        super().save(*args, **kwargs)
        for entry in self.submissions.all():
            due = timezone.localdate(entry.created_at) + timedelta(days=self.keep_days)
            if due < entry.delete_on:
                Submission.objects.filter(pk=entry.pk).update(delete_on=due)

    def ready_to_erase(self):
        """Entries keep their own date, so the form waits for the last one. It is not public any more by then."""
        purge(self)
        return not self.submissions.exists()

    @property
    def state(self):
        today = timezone.localdate()
        if not self.is_published:
            return "draft"
        if self.is_expired or (self.open_until and self.open_until < today):
            return "closed"
        if self.max_entries is not None and self.entry_count >= self.max_entries:
            return "full"
        if self.open_from and self.open_from > today:
            return "early"
        return "open"

    @property
    def state_text(self):
        return {
            "closed": "Dieses Formular ist geschlossen."
            if not self.open_until
            else f"Dieses Formular war bis {date_format(self.open_until, 'j. F Y')} offen.",
            "full": "Dieses Formular nimmt keine weiteren Einträge an, die Höchstzahl ist erreicht.",
            "early": f"Dieses Formular ist ab {date_format(self.open_from, 'j. F Y')} offen." if self.open_from else "",
        }.get(self.state, "")

    @property
    def recipient(self):
        return self.notify_email or (self.department.email if self.department else "")

    def pii_texts(self, fields=None):
        """Everything visitors read. In the admin the fields come from the form, before they are saved."""
        pairs = [
            ("Titel", self.title),
            ("Einleitung", self.intro),
            ("Satz zum Datenschutz", self.privacy),
            ("Bestätigung", self.confirmation),
        ]
        for field in self.fields.all() if fields is None else fields:
            options = field.options if "options" in field.EXTRAS.get(field.kind, ()) else ""
            pairs.append((f"Feld «{field.label}»", "\n".join(filter(None, [field.label, field.help_text, options]))))
        return pairs

    @classmethod
    def pii_public(cls):
        return cls.objects.published()

    def definition(self):
        """Stored with every entry, so that later changes do not garble it."""
        return {"title": self.title, "fields": [f.spec() for f in self.fields.all()]}


class FormField(models.Model):
    class Kind(models.TextChoices):
        TEXT = "text", "Kurzer Text"
        LONG = "long", "Langer Text"
        EMAIL = "email", "E-Mail"
        PHONE = "phone", "Telefon"
        NUMBER = "number", "Zahl"
        DATE = "date", "Datum"
        CHOICE = "choice", "Auswahl: eine Antwort"
        MULTI = "multi", "Auswahl: mehrere Antworten"
        CONSENT = "consent", "Einverständnis zum Ankreuzen"
        ADDRESS = "address", "Adresse"
        FILE = "file", "Datei hochladen"

    class Days(models.TextChoices):
        ANY = "", "Jedes Datum"
        PAST = "past", "Heute oder früher"
        FUTURE = "future", "Heute oder später"

    class Autofill(models.TextChoices):
        NONE = "", "Nein"
        NAME = "name", "Ja: Vor- und Nachname"
        GIVEN = "given-name", "Ja: Vorname"
        FAMILY = "family-name", "Ja: Nachname"
        BIRTHDAY = "bday", "Ja: Geburtsdatum"
        FIRM = "organization", "Ja: Firma oder Verein"

    # What each kind can be limited by. Anything else is emptied on save.
    EXTRAS = {
        "text": {"maximum", "autofill"},
        "long": {"maximum"},
        "email": {"send_confirmation"},
        "number": {"minimum", "maximum"},
        "date": {"days", "autofill"},
        "choice": {"options"},
        "multi": {"options", "maximum"},
        "file": {"maximum"},
    }

    form = models.ForeignKey(FormDefinition, models.CASCADE, related_name="fields")
    position = models.PositiveSmallIntegerField("Reihenfolge", null=True, blank=True)
    kind = models.CharField("Art", max_length=10, choices=Kind, default=Kind.TEXT)
    label = models.CharField("Frage oder Bezeichnung", max_length=240)
    help_text = models.CharField("Hilfe", max_length=240, blank=True, help_text="Steht klein unter der Bezeichnung.")
    required = models.BooleanField("Pflichtfeld", default=True)
    options = models.TextField("Antworten", blank=True, help_text="Eine Antwort pro Zeile.")
    minimum = models.IntegerField("Mindestens", null=True, blank=True, help_text="Kleinste erlaubte Zahl.")
    maximum = models.IntegerField(
        "Höchstens",
        null=True,
        blank=True,
        help_text="Zahl: grösste Zahl. Text: Anzahl Zeichen. Auswahl: Anzahl Antworten. Datei: Anzahl Dateien.",
    )
    days = models.CharField("Erlaubt", max_length=6, choices=Days, blank=True, default=Days.ANY)
    autofill = models.CharField(
        "Angabe zur Person, die ausfüllt?",
        max_length=20,
        choices=Autofill,
        blank=True,
        default=Autofill.NONE,
        help_text="Bei Ja kann das Handy das Feld selbst ausfüllen.",
    )
    send_confirmation = models.BooleanField(
        "Bestätigung an diese Adresse", default=False, help_text="Nur mit der Referenznummer, ohne die Angaben."
    )
    show_if = models.ForeignKey(
        "self", models.SET_NULL, null=True, blank=True, related_name="+", verbose_name="Nur zeigen, wenn"
    )
    show_if_value = models.CharField(max_length=160, blank=True, editable=False)

    class Meta:
        ordering = [models.F("position").asc(nulls_last=True), "pk"]
        verbose_name = "Feld"
        verbose_name_plural = "Felder"

    def __str__(self):
        return f"{self.label} ({self.get_kind_display()}{'' if self.required else ', freiwillig'})"

    @property
    def option_list(self):
        return list(dict.fromkeys(" ".join(line.split()) for line in self.options.splitlines() if line.strip()))

    def clean(self):
        extras = self.EXTRAS.get(self.kind, set())
        for name, empty in {
            "options": "",
            "minimum": None,
            "maximum": None,
            "days": "",
            "autofill": "",
            "send_confirmation": False,
        }.items():
            if name not in extras:
                setattr(self, name, empty)
        errors = {}
        if "options" in extras:
            options = self.option_list
            self.options = "\n".join(options)
            if len(options) < 2:
                errors["options"] = "Bitte mindestens zwei Antworten eingeben, eine pro Zeile."
            elif len(options) > MAX_OPTIONS or max(map(len, options)) > 160:
                errors["options"] = f"Höchstens {MAX_OPTIONS} Antworten mit je 160 Zeichen."
        if self.maximum is not None:
            limit = {"text": 500, "long": 5000, "file": MAX_FILES}.get(self.kind)
            if self.kind != self.Kind.NUMBER and self.maximum < 1:
                errors["maximum"] = "Bitte mindestens 1 eingeben."
            elif limit and self.maximum > limit:
                errors["maximum"] = f"Höchstens {limit} möglich."
            elif self.minimum is not None and self.minimum > self.maximum:
                errors["maximum"] = "Höchstens ist kleiner als Mindestens."
        if errors:
            raise ValidationError(errors)

    def spec(self):
        return {
            "key": f"f{self.pk}",
            "label": self.label,
            "kind": self.kind,
            "help": self.help_text,
            "required": self.required,
            "options": self.option_list,
            "minimum": self.minimum,
            "maximum": self.maximum,
            "days": self.days,
            "autofill": self.autofill,
            "send_confirmation": self.send_confirmation,
            "show_if": f"f{self.show_if_id}" if self.show_if_id else "",
            "show_if_value": self.show_if_value if self.show_if_id else "",
        }


class SubmissionQuerySet(models.QuerySet):
    def live(self):
        """Every view must use this. Overdue entries are gone, even when the nightly task did not run."""
        return self.filter(delete_on__gt=timezone.localdate())

    def overdue(self):
        return self.filter(delete_on__lte=timezone.localdate())


class Submission(models.Model):
    """Always personal data. Only the reference number is readable without the key."""

    class Status(models.TextChoices):
        NEW = "new", "Neu"
        PROGRESS = "progress", "In Arbeit"
        DONE = "done", "Erledigt"

    form = models.ForeignKey(FormDefinition, models.PROTECT, related_name="submissions", verbose_name="Formular")
    reference = models.CharField("Referenznummer", max_length=8, unique=True)
    # One per rendered page, so that sending twice does not create two entries.
    nonce = models.CharField(max_length=32, unique=True, editable=False)
    definition = models.JSONField(editable=False)
    answers_encrypted = models.BinaryField()
    note_encrypted = models.BinaryField(default=b"")
    status = models.CharField("Stand", max_length=10, choices=Status, default=Status.NEW)
    created_at = models.DateTimeField("Eingegangen", default=timezone.now, editable=False)
    delete_on = models.DateField("Wird gelöscht am", editable=False)
    # Empty means still to do. The database is the queue, so a mail survives when Redis or the mail server is down.
    notified_at = models.DateTimeField(null=True, editable=False)
    confirmed_at = models.DateTimeField(null=True, editable=False)

    objects = SubmissionQuerySet.as_manager()

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Eintrag"
        verbose_name_plural = "Einträge"

    def __str__(self):
        return self.reference_text

    @staticmethod
    def new_reference():
        return "".join(secrets.choice(REFERENCE_LETTERS) for _ in range(8))

    @property
    def reference_text(self):
        return f"{self.reference[:4]}-{self.reference[4:]}"

    @property
    def answers(self):
        """Raises crypto.Unreadable when no key fits."""
        return crypto.decrypt_json(self.answers_encrypted)

    @answers.setter
    def answers(self, value):
        self.answers_encrypted = crypto.encrypt_json(value)

    @property
    def confirmation_address(self):
        """Only if the clerk marked an email field for it."""
        marked = [f["key"] for f in self.definition["fields"] if f["send_confirmation"]]
        answers = self.answers if marked else {}
        return next((answers[key] for key in marked if answers.get(key)), "")

    @property
    def note(self):
        return crypto.decrypt(self.note_encrypted).decode() if self.note_encrypted else ""

    @note.setter
    def note(self, value):
        self.note_encrypted = crypto.encrypt(value.encode()) if value else b""

    def erase(self):
        """Called by apps.core.personal_data.erase, which also clears the history. Files go along."""
        self.delete()


class Upload(models.Model):
    """An encrypted file. It lives in the database, so it can neither be served by accident nor outlive its entry.

    Without a submission it belongs to a form that was sent back because of an error, and is deleted after a day.
    """

    form = models.ForeignKey(FormDefinition, models.CASCADE, related_name="+")
    submission = models.ForeignKey(Submission, models.CASCADE, null=True, related_name="uploads")
    field_key = models.CharField(max_length=20)
    content_type = models.CharField(max_length=40)
    size = models.PositiveIntegerField()
    name_encrypted = models.BinaryField()
    content_encrypted = models.BinaryField()
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["pk"]
        verbose_name = "Datei"
        verbose_name_plural = "Dateien"

    def __str__(self):
        return f"Datei {self.pk}"

    @property
    def name(self):
        return crypto.decrypt(self.name_encrypted).decode()


class AccessLog(models.Model):
    class Action(models.TextChoices):
        OPENED = "opened", "Geöffnet"
        FILE = "file", "Datei heruntergeladen"
        EXPORTED = "exported", "Exportiert"
        DELETED = "deleted", "Gelöscht"

    at = models.DateTimeField("Zeit", auto_now_add=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, models.SET_NULL, null=True, related_name="+", verbose_name="Wer")
    username = models.CharField("Benutzername", max_length=150)
    action = models.CharField("Was", max_length=10, choices=Action)
    reference = models.CharField("Referenznummer", max_length=8)

    class Meta:
        ordering = ["-at", "-pk"]
        verbose_name = "Zugriff"
        verbose_name_plural = "Zugriffe auf Einträge"

    def __str__(self):
        return f"{self.get_action_display()}: {self.reference_text}"

    @property
    def reference_text(self):
        return f"{self.reference[:4]}-{self.reference[4:]}"

    @classmethod
    def record(cls, user, action, submissions):
        cls.objects.bulk_create(
            cls(user=user, username=user.get_username(), action=action, reference=s.reference) for s in submissions
        )


def purge(form=None):
    """Delete what is overdue, with its files and its traces in the history."""
    from apps.core.personal_data import erase

    overdue = Submission.objects.overdue().defer("answers_encrypted", "note_encrypted")
    if form:
        overdue = overdue.filter(form=form)
    count = 0
    for entry in overdue:
        erase(entry)
        count += 1
    return count
