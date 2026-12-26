from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType
from django.db import models
from django.db.models import Q

from .check import VERSION, describe


class HintQuerySet(models.QuerySet):
    def open(self):
        return self.filter(is_open=True)

    def for_object(self, obj):
        return self.filter(content_type=ContentType.objects.get_for_model(obj), object_id=obj.pk)


class ConfirmationQuerySet(models.QuerySet):
    def known(self, keys):
        return set(self.filter(key__in=[k for k in keys if k]).values_list("key", flat=True))

    def for_object(self, obj):
        return self.filter(**Confirmation.target(obj))


class Confirmation(models.Model):
    """Somebody looked at exactly this text or file and stayed with "Nein".

    Only a keyed checksum, so it says nothing about the text and nothing about what was found.
    """

    key = models.CharField(max_length=64, unique=True)
    content_type = models.ForeignKey(ContentType, models.CASCADE)
    object_id = models.PositiveBigIntegerField()
    confirmed_at = models.DateTimeField(auto_now_add=True)

    objects = ConfirmationQuerySet.as_manager()

    class Meta:
        indexes = [models.Index(fields=["content_type", "object_id"], name="pii_confirmation_object")]

    def __str__(self):
        return self.key[:12]

    @staticmethod
    def target(obj):
        return {"content_type": ContentType.objects.get_for_model(obj), "object_id": obj.pk}


class Hint(models.Model):
    """Published content that probably contains personal data, although nobody said so.

    Never the findings themselves: only how many of each category, when, and with which version.
    """

    content_type = models.ForeignKey(ContentType, models.CASCADE)
    object_id = models.PositiveBigIntegerField()
    content = GenericForeignKey()
    counts = models.JSONField("Gefunden", default=dict)
    # What the person had seen who confirmed the answer "Nein".
    confirmed_counts = models.JSONField(null=True)
    is_unread = models.BooleanField(default=False)
    is_open = models.BooleanField(default=False)
    checker = models.CharField("Prüfung", max_length=30)
    checked_at = models.DateTimeField("Geprüft am", auto_now=True)

    objects = HintQuerySet.as_manager()

    class Meta:
        ordering = ["-checked_at", "-pk"]
        verbose_name = "Hinweis auf Personendaten"
        verbose_name_plural = "Hinweise auf Personendaten"
        constraints = [models.UniqueConstraint(fields=["content_type", "object_id"], name="one_hint_per_object")]
        indexes = [models.Index(fields=["content_type"], condition=Q(is_open=True), name="pii_open_hints")]

    def __str__(self):
        return f"{self.content_type.name} {self.object_id}"

    def summary(self):
        found = describe({c: n for c, n in self.counts.items() if c != "official"})
        return "; ".join(filter(None, [found, "Konnte nicht geprüft werden" if self.is_unread else ""]))

    @classmethod
    def store(cls, obj, checks, *, confirmed=False):
        """Sums up the checks of all texts and files of an object."""
        counts, unread = {}, False
        for check in checks:
            unread |= bool(check.unread)
            for category, number in check.counts().items():
                counts[category] = counts.get(category, 0) + number
        hint = cls.objects.for_object(obj).first() or cls(
            content_type=ContentType.objects.get_for_model(obj), object_id=obj.pk
        )
        hint.counts, hint.is_unread = counts, unread
        hint.checker = f"{VERSION}{' mit Modell' if any(c.with_model for c in checks) else ''}"
        if confirmed:
            hint.confirmed_counts = {**counts, "unread": int(unread)}
        seen = hint.confirmed_counts or {}
        more = any(number > seen.get(category, 0) for category, number in counts.items() if category != "official")
        hint.is_open = more or (unread and not seen.get("unread"))
        if hint.is_open or hint.confirmed_counts:
            hint.save()
        elif hint.pk:
            hint.delete()
        return hint
