import hashlib
import secrets
from datetime import date, timedelta

from django.conf import settings
from django.contrib.admin.models import LogEntry
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.core.files.storage import default_storage
from django.db import models, transaction
from django.db.models import OuterRef, ProtectedError, Q, Subquery
from django.db.models.functions import Collate, Replace
from django.template.defaultfilters import filesizeformat
from django.urls import reverse
from django.utils import timezone
from django.utils.text import slugify

from apps.core.models import LegacyRedirect, SiteConfig
from apps.core.personal_data import PersonalData, PersonalDataQuerySet
from apps.pii.content import File
from apps.search.engine import fold

from . import files

PREFIX = "/seiten/"
MAX_LEVELS = 3


def make_token():
    return secrets.token_hex(12)


class MediaQuerySet(PersonalDataQuerySet):
    def not_expired(self):
        """An upload with an open question is not public either, and cannot be chosen."""
        return super().not_expired().exclude(personal_data="")

    def unfinished(self):
        """Uploaded, but nobody came back to answer. May contain anything, so it does not stay for long."""
        limit = timezone.now() - timedelta(days=SiteConfig.load().upload_answer_days)
        return self.filter(personal_data="", uploaded_at__lt=limit)

    def images(self):
        return self.filter(kind=Media.Kind.IMAGE)


class Media(PersonalData):
    """An image or a PDF. Its address contains a random part, so nobody can guess a file that is not linked yet."""

    class Kind(models.TextChoices):
        IMAGE = "image", "Bild"
        PDF = "pdf", "PDF"

    token = models.CharField(max_length=32, unique=True, default=make_token, editable=False)
    kind = models.CharField("Art", max_length=5, choices=Kind, editable=False)
    title = models.CharField("Titel", max_length=160, help_text="Damit finden Sie die Datei wieder.")
    alt = models.CharField(
        "Bildbeschreibung",
        max_length=300,
        blank=True,
        help_text="Was ist zu sehen? Für Menschen, die das Bild nicht sehen. Gilt überall, wo das Bild steht.",
    )
    is_decorative = models.BooleanField(
        "Nur Schmuck", default=False, help_text="Das Bild sagt nichts aus, was im Text fehlt. Es wird nicht vorgelesen."
    )
    # [[width, height], …] from small to large. Empty for a PDF.
    sizes = models.JSONField(default=list, editable=False)
    bytes = models.PositiveIntegerField("Grösse", default=0, editable=False)
    checksum = models.CharField(max_length=64, blank=True, editable=False)
    uploaded_at = models.DateTimeField("Hochgeladen", auto_now_add=True)
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, models.SET_NULL, null=True, blank=True, editable=False, related_name="+"
    )

    objects = MediaQuerySet.as_manager()

    class Meta(PersonalData.Meta):
        abstract = False
        ordering = ["-uploaded_at", "-pk"]
        verbose_name = "Datei"
        verbose_name_plural = "Dateien"

    def __str__(self):
        return self.title

    def clean(self):
        if self.kind != self.Kind.IMAGE:
            self.alt, self.is_decorative = "", False
        elif self.is_decorative:
            self.alt = ""
        elif not self.alt.strip():
            raise ValidationError({"alt": "Beschreiben Sie das Bild, oder kreuzen Sie «Nur Schmuck» an."})
        super().clean()

    @property
    def is_image(self):
        return self.kind == self.Kind.IMAGE

    def file_names(self):
        return [f"{width}.webp" for width, _ in self.sizes] if self.is_image else ["datei.pdf"]

    def path(self, name):
        return f"{self.token}/{name}"

    def store(self, upload):
        """Checks and saves an upload. Nothing of the original image is kept."""
        self.kind = files.sniff(upload)
        upload.seek(0)
        self.checksum = hashlib.sha256(upload.read()).hexdigest()
        if self.is_image:
            copies = files.resized(upload)
            self.sizes = [[width, height] for width, height, _ in copies]
            contents = [content for _, _, content in copies]
        else:
            contents = [upload]
        self.bytes = contents[-1].size
        for name, content in zip(self.file_names(), contents, strict=True):
            content.seek(0)
            default_storage.save(self.path(name), content)

    def remove_files(self):
        for name in self.file_names():
            default_storage.delete(self.path(name))
        default_storage.delete(self.token)

    @classmethod
    def remove_all_files(cls):
        for media in cls.objects.all():
            media.remove_files()

    def pii_files(self):
        if self.is_image:
            return []
        return [File(f"PDF «{self.title}»", self.checksum, lambda: default_storage.open(self.path("datei.pdf")))]

    @classmethod
    def pii_public(cls):
        return cls.objects.not_expired()

    def url_for(self, name):
        if not self.personal_data and self.pk:
            # Not public yet. Only people who may see the library reach this address.
            return reverse("admin:pages_media_original", args=[self.pk, name])
        return reverse("media_file", args=[self.token, name])

    @property
    def url(self):
        return self.url_for(self.file_names()[-1])

    @property
    def thumb(self):
        return self.url_for(self.file_names()[0]) if self.is_image else ""

    @property
    def width(self):
        return self.sizes[-1][0] if self.sizes else None

    @property
    def height(self):
        return self.sizes[-1][1] if self.sizes else None

    @property
    def srcset(self):
        return ", ".join(f"{self.url_for(f'{width}.webp')} {width}w" for width, _ in self.sizes)

    @property
    def info(self):
        size = filesizeformat(self.bytes)
        return f"{self.width} × {self.height}, {size}" if self.is_image else f"PDF, {size}"

    def delete(self, *args, **kwargs):
        from .usage import usage_of

        used = usage_of(self)
        if used:
            raise ProtectedError("Die Datei wird noch verwendet.", {u["object"] for u in used})
        self.remove_files()
        return super().delete(*args, **kwargs)

    def erase(self):
        """Files first: if the storage fails, the row stays, and the next night tries again."""
        self.remove_files()
        super().delete()


class PageQuerySet(PersonalDataQuerySet):
    def public(self, today=None):
        """The only way public pages may read pages. Dates count without a running worker."""
        today = today or timezone.localdate()
        live = PageVersion.objects.filter(
            page=OuterRef("pk"), number__gte=OuterRef("live_since"), public_from__lte=today
        ).order_by("-number")[:1]
        return (
            self.not_expired()
            .annotate(live_id=Subquery(live.values("pk")))
            .filter(
                live_id__in=PageVersion.objects.not_expired().filter(Q(public_until=None) | Q(public_until__gte=today))
            )
        )

    def with_versions(self):
        """For lists: enough to tell the state, without loading every old text."""
        return self.prefetch_related(models.Prefetch("versions", PageVersion.objects.defer("content")))

    def in_tree_order(self):
        return self.order_by(*Page.tree_order())


class Page(PersonalData):
    """A page in the tree with its draft. What the public sees is a PageVersion, never this row."""

    class Section(models.TextChoices):
        LIVING = "leben", "Leben in der Gemeinde"
        ADMINISTRATION = "verwaltung", "Verwaltung"
        NONE = "ohne", "Nur über Links und Suche"

    CONTENT = ("title", "menu_title", "summary", "keywords", "blocks")

    title = models.CharField("Titel", max_length=120)
    menu_title = models.CharField(
        "Kurzer Titel", max_length=40, blank=True, help_text="Für Pfad und Listen. Leer: der ganze Titel."
    )
    summary = models.CharField(
        "Kurz gesagt", max_length=240, blank=True, help_text="Ein bis zwei Sätze unter dem Titel."
    )
    keywords = models.CharField(
        "Suchbegriffe", max_length=300, blank=True, help_text="Wörter aus dem Alltag, mit Komma getrennt."
    )
    department = models.ForeignKey(
        "directory.Department",
        models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name="Zuständig",
        help_text="Steht unter «Fragen?». Leer: Kontakt der Gemeinde.",
    )
    reviewed_on = models.DateField("Zuletzt geprüft", null=True, blank=True)
    blocks = models.JSONField("Inhalt", default=list, blank=True)

    # Place in the tree. Changed only by move(), because public addresses depend on it.
    parent = models.ForeignKey(
        "self", models.PROTECT, null=True, blank=True, related_name="children", verbose_name="Gehört zu", editable=False
    )
    section = models.CharField("Bereich", max_length=12, choices=Section, default=Section.LIVING, editable=False)
    slug = models.SlugField("Adresse", max_length=80, editable=False)
    path = models.CharField("Adresse", max_length=260, unique=True, editable=False)
    position = models.PositiveSmallIntegerField("Reihenfolge", default=0, editable=False)

    # Versions from this number on may be public. Empty: never published, or withdrawn.
    live_since = models.PositiveIntegerField(null=True, editable=False)
    # Counts saves, so that two people cannot overwrite each other without noticing.
    revision = models.PositiveIntegerField(default=0, editable=False)
    # The draft was copied from here. If that version is erased, the copy has to go as well.
    restored_from = models.ForeignKey(
        "PageVersion", models.SET_NULL, null=True, blank=True, related_name="+", editable=False
    )
    updated_at = models.DateTimeField("Gespeichert", auto_now=True)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, models.SET_NULL, null=True, blank=True, editable=False, related_name="+"
    )

    objects = PageQuerySet.as_manager()
    publishing = False

    class Meta(PersonalData.Meta):
        abstract = False
        ordering = ["position", "title"]
        verbose_name = "Seite"
        verbose_name_plural = "Seiten"
        permissions = [("publish_page", "Seiten veröffentlichen und zurückziehen")]

    def __str__(self):
        return self.title

    def save(self, *args, **kwargs):
        from .blocks import sanitise

        self.blocks = sanitise(self.blocks)
        if self._state.adding and not self.path:
            self.slug = self.free_slug(self.slug or make_slug(self.menu_title or self.title))
            self.path = self.path_for(self.parent, self.slug)
        if self.parent:
            self.section = self.parent.section
        super().save(*args, **kwargs)

    def needs_personal_data_answer(self):
        """A draft may stay open. Publishing asks."""
        return self.publishing

    def get_absolute_url(self):
        return self.path

    # Tree

    @staticmethod
    def tree_order():
        # A space sorts before every character a slug can contain, so children follow their parent.
        return ["section", Collate(Replace("path", models.Value("/"), models.Value(" ")), "C").asc()]

    @staticmethod
    def path_for(parent, slug):
        return f"{parent.path if parent else PREFIX}{slug}/"

    def free_slug(self, slug, parent=...):
        parent = self.parent if parent is ... else parent
        candidate, number = slug, 1
        while Page.objects.filter(path=self.path_for(parent, candidate)).exclude(pk=self.pk).exists():
            number += 1
            candidate = f"{slug[:76]}-{number}"
        return candidate

    @property
    def level(self):
        return self.path.removeprefix(PREFIX).count("/")

    def descendants(self):
        return Page.objects.filter(path__startswith=self.path).exclude(pk=self.pk)

    def ancestors(self):
        found, page = [], self.parent
        while page:
            found.insert(0, page)
            page = page.parent
        return found

    def check_place(self, parent, slug):
        if parent:
            if parent.pk == self.pk or (self.pk and parent.path.startswith(self.path)):
                raise ValidationError({"place": "Eine Seite kann nicht unter sich selbst stehen."})
            depth = max([p.level for p in self.descendants()] or [self.level]) - self.level + 1 if self.pk else 1
            if parent.level + depth > MAX_LEVELS:
                raise ValidationError({"place": "Dort wäre es die vierte Ebene. Möglich sind höchstens drei."})
        if Page.objects.filter(path=self.path_for(parent, slug)).exclude(pk=self.pk).exists():
            raise ValidationError({"slug": "Diese Adresse gehört schon einer anderen Seite."})

    @transaction.atomic
    def move(self, parent, section, slug, position=0, keep_old_address=True):
        """New place in the tree. Old addresses of the page and everything below lead to the new ones."""
        self.check_place(parent, slug)
        old, new = self.path, self.path_for(parent, slug)
        family = [self, *self.descendants()]
        self.parent, self.section, self.slug, self.position = (
            parent,
            parent.section if parent else section,
            slug,
            position,
        )
        for page in family:
            before = page.path
            page.path, page.section = new + page.path.removeprefix(old), self.section
            page.save()
            if page.path == before:
                continue
            LegacyRedirect.objects.filter(old_path=page.path.rstrip("/")).delete()
            LegacyRedirect.objects.filter(new_path=before).update(new_path=page.path)
            if keep_old_address:
                LegacyRedirect.objects.update_or_create(old_path=before.rstrip("/"), defaults={"new_path": page.path})

    # Content and versions

    @property
    def content(self):
        """The draft as plain data, in the form in which versions keep it."""
        return {
            **{name: getattr(self, name) for name in self.CONTENT},
            "department": self.department_id,
            "reviewed_on": self.reviewed_on.isoformat() if self.reviewed_on else None,
        }

    def take_content(self, content):
        from apps.directory.models import Department

        for name in self.CONTENT:
            setattr(self, name, content[name])
        self.department = Department.objects.filter(pk=content["department"]).first()
        self.reviewed_on = date.fromisoformat(content["reviewed_on"]) if content["reviewed_on"] else None

    @property
    def published(self):
        """Published versions, newest first. Uses prefetched rows if there are any."""
        return sorted((v for v in self.versions.all() if v.number), key=lambda v: -v.number)

    @property
    def was_published(self):
        return bool(self.published)

    def live_version(self, today=None):
        """Matches PageQuerySet.public()."""
        version = self._current(today or timezone.localdate())
        return version if version and not version.has_ended and not version.is_expired and not self.is_expired else None

    def _current(self, today):
        if not self.live_since:
            return None
        return next((v for v in self.published if v.number >= self.live_since and v.public_from <= today), None)

    def next_version(self):
        """Published, but its first day is still to come."""
        latest = self.published[0] if self.live_since and self.was_published else None
        return latest if latest and latest.public_from > timezone.localdate() else None

    @property
    def state(self):
        if self.is_expired:
            return "abgelaufen"
        if self.live_version():
            return "oeffentlich"
        if not self.was_published:
            return "entwurf"
        if not self.live_since:
            return "zurueckgezogen"
        return "geplant" if self.next_version() else "abgelaufen"

    @property
    def has_changes(self):
        """Does the draft differ from what was published last?"""
        return self.was_published and self.published[0].content != self.content

    def pii_texts(self):
        """What visitors see, for the nightly scan."""
        from .blocks import texts_of

        version = self.live_version()
        return texts_of(version.content if version else self.content)

    @classmethod
    def pii_public(cls):
        return cls.objects.public()

    def pii_admin_url(self, request=None):
        """The answer can only be changed by publishing again."""
        name = "change" if request and not request.user.has_perm("pages.publish_page") else "publish"
        return reverse(f"admin:pages_page_{name}", args=[self.pk])

    def pdfs(self, content):
        """PDFs of the library that a content links to."""
        from .blocks import media_ids

        media = Media.objects.filter(pk__in=media_ids(content["blocks"]), kind=Media.Kind.PDF).order_by("pk")
        return [file for m in media for file in m.pii_files()]

    def personal_files(self):
        """Used files with personal data, the first to be deleted first."""
        from .blocks import media_ids

        return list(Media.objects.filter(pk__in=media_ids(self.blocks), personal_data="yes").order_by("delete_on"))

    @transaction.atomic
    def publish(self, user, personal_data, delete_on=None, public_from=None, public_until=None):
        """Freezes the draft as a new version. Raises ValidationError while something is missing."""
        from .blocks import clean_blocks

        clean_blocks(self.blocks)
        today = timezone.localdate()
        if any(f.is_expired for f in self.personal_files()):
            raise ValidationError("Eine Datei auf dieser Seite ist abgelaufen. Bitte ersetzen Sie sie.")
        self.personal_data, self.delete_on = personal_data, delete_on
        inherited = self.personal_files()
        if inherited:
            self.personal_data, self.delete_on = "yes", delete_on or inherited[0].delete_on
        self.publishing = True
        PersonalData.clean(self)
        public_from = max(public_from or today, today)
        if public_until and public_until < public_from:
            raise ValidationError({"public_until": "Das Ende darf nicht vor dem Anfang liegen."})
        number = (self.versions.aggregate(last=models.Max("number"))["last"] or 0) + 1
        version = PageVersion.objects.create(
            page=self,
            number=number,
            content=self.content,
            author=user,
            author_name=name_of(user),
            public_from=public_from,
            public_until=public_until,
            personal_data=self.personal_data,
            delete_on=self.delete_on,
        )
        self.live_since = self.live_since or number
        self.restored_from = None
        self.save()
        self.versions.filter(number=None).delete()
        return version

    def withdraw(self):
        self.live_since = None
        self.save()

    def keep_draft(self, user):
        """Before a draft is replaced. The copy stays until the next publication."""
        source = self.restored_from or self
        return PageVersion.objects.create(
            page=self,
            content=self.content,
            author=user,
            author_name=name_of(user),
            personal_data=source.personal_data,
            delete_on=source.delete_on,
        )

    @transaction.atomic
    def restore(self, version, user):
        if version.page_id != self.pk or version.is_expired:
            raise ValidationError("Diese Version enthält Personendaten, die nicht mehr verwendet werden dürfen.")
        if self.content != version.content:
            self.keep_draft(user)
        self.take_content(version.content)
        self.restored_from = version if version.personal_data == "yes" else None
        self.revision += 1
        self.updated_by = user
        self.save()

    def search_document(self):
        page = Page.objects.public().filter(pk=self.pk).first()
        if not page:
            return None
        from .blocks import text_of

        version = PageVersion.objects.get(pk=page.live_id)
        last_days = [version.public_until, version.last_public_day, page.last_public_day]
        return {
            "kind": "Seite",
            "title": version.content["title"],
            "summary": version.content["summary"],
            "keywords": version.content["keywords"],
            "body": text_of(version.content["blocks"]),
            "visible_until": min(filter(None, last_days), default=None),
            "boost": 0.5,
        }

    # Removal

    def forget_addresses(self):
        """Addresses are made of titles. Everything that ever led here goes."""
        paths = [self.path, *(f"{r.old_path}/" for r in LegacyRedirect.objects.filter(new_path=self.path))]
        for path in paths:
            LegacyRedirect.objects.filter(Q(old_path=path.rstrip("/")) | Q(old_path__startswith=path)).delete()
        LegacyRedirect.objects.filter(new_path=self.path).delete()

    def delete(self, *args, **kwargs):
        LegacyRedirect.objects.filter(new_path=self.path).delete()
        return super().delete(*args, **kwargs)

    def erase(self):
        """Versions and kept drafts go with the row, and preview links find nothing any more.

        Pages below stay, but move up: their addresses contain the title of this one.
        """
        for child in self.children.all():
            child.move(self.parent, self.section, child.free_slug(child.slug, self.parent), child.position, False)
        self.forget_addresses()
        self.delete()


class PageVersionQuerySet(PersonalDataQuerySet):
    def update(self, **kwargs):
        raise TypeError("Versions never change.")


class PageVersion(PersonalData):
    """What was published, by whom and when. Never changes. Without a number it is a draft that was replaced."""

    page = models.ForeignKey(Page, models.CASCADE, related_name="versions")
    number = models.PositiveIntegerField("Version", null=True)
    content = models.JSONField()
    created_at = models.DateTimeField(default=timezone.now)
    author = models.ForeignKey(settings.AUTH_USER_MODEL, models.SET_NULL, null=True, related_name="+")
    author_name = models.CharField(max_length=150, blank=True)
    public_from = models.DateField(default=timezone.localdate)
    public_until = models.DateField(null=True)

    objects = PageVersionQuerySet.as_manager()

    class Meta(PersonalData.Meta):
        abstract = False
        ordering = ["-created_at", "-pk"]
        verbose_name = "Seitenversion"
        verbose_name_plural = "Seitenversionen"
        constraints = [
            *PersonalData.Meta.constraints,
            models.UniqueConstraint(fields=["page", "number"], name="one_version_per_number"),
        ]

    def __str__(self):
        return f"Version {self.number}" if self.number else "Ersetzter Entwurf"

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise TypeError("Versions never change.")
        super().save(*args, **kwargs)

    @classmethod
    def pii_public(cls):
        """Scanned as part of its page, where people can do something about it."""
        return cls.objects.none()

    @property
    def has_ended(self):
        return bool(self.public_until and self.public_until < timezone.localdate())

    def erase(self):
        """Also in every place that repeats it: the draft made from it, old addresses and the admin's history."""
        page, title = self.page, self.content["title"]
        shown = page._current(timezone.localdate())
        copied, version_pk = page.restored_from_id == self.pk, self.pk
        self.delete()
        page = Page.objects.get(pk=page.pk)
        if shown and shown.pk == version_pk:
            # Older versions must not come back in its place.
            page.live_since = self.number + 1 if any(v.number > self.number for v in page.published) else None
        if copied:
            latest = page.published[0] if page.was_published else None
            page.take_content(
                latest.content
                if latest
                else {**empty_content(), "title": page.title if page.title != title else "Seite"}
            )
            page.revision += 1
        page.save()
        if page.title != title:
            slug = make_slug(title)
            LegacyRedirect.objects.filter(new_path__startswith=page.path, old_path__contains=slug).delete()
            LogEntry.objects.filter(
                content_type=ContentType.objects.get_for_model(Page), object_id=str(page.pk), object_repr=title[:200]
            ).update(object_repr="(gelöscht)", change_message="")


def empty_content():
    return {
        "title": "",
        "menu_title": "",
        "summary": "",
        "keywords": "",
        "blocks": [],
        "department": None,
        "reviewed_on": None,
    }


def make_slug(text):
    return slugify(fold(text))[:80].strip("-") or "seite"


def name_of(user):
    return (user.get_full_name() or user.get_username()) if user else ""
