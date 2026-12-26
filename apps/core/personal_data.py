"""Everything that is published or uploaded answers one question: does it contain personal data?

If it does, it needs a date. From that day on it is no longer public, and the nightly task erases it.

Build every such model on PersonalData. The person has to answer, so no form may preselect an answer. Public queries use
not_expired(). Override erase() where copies exist, such as versions or files.
"""

from datetime import timedelta

from django.contrib.admin.models import LogEntry
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models import Q
from django.utils import timezone


class PersonalDataQuerySet(models.QuerySet):
    def not_expired(self):
        """Public pages must use this. It does not rely on a running worker."""
        return self.exclude(personal_data="yes", delete_on__lte=timezone.localdate())

    def unanswered(self):
        return self.filter(personal_data="")


class PersonalData(models.Model):
    """Abstract base. An empty answer only exists in content from before the question was asked."""

    class Answer(models.TextChoices):
        NO = "no", "Nein"
        YES = "yes", "Ja"

    personal_data = models.CharField(
        "Enthält Personendaten?",
        max_length=3,
        choices=Answer,
        blank=True,
        default="",
        help_text="Zum Beispiel Namen, Adressen, Geburtsdaten oder Fotos von Personen. Auch in Dokumenten.",
    )
    delete_on = models.DateField(
        "Löschen am",
        null=True,
        blank=True,
        help_text="Ab diesem Tag nicht mehr öffentlich, danach endgültig gelöscht.",
    )

    class Meta:
        abstract = True
        constraints = [
            models.CheckConstraint(
                name="%(app_label)s_%(class)s_personal_data_needs_date",
                condition=~Q(personal_data="yes") | Q(delete_on__isnull=False),
            )
        ]

    def needs_personal_data_answer(self):
        """Drafts may override this, as long as publishing asks."""
        return True

    def clean(self):
        super().clean()
        if not self.personal_data:
            if self.needs_personal_data_answer():
                raise ValidationError({"personal_data": "Bitte beantworten Sie diese Frage."})
        elif self.personal_data == self.Answer.NO:
            self.delete_on = None
        elif not self.delete_on:
            raise ValidationError({"delete_on": "Wann sollen die Personendaten gelöscht werden?"})
        elif self.delete_on <= timezone.localdate():
            raise ValidationError({"delete_on": "Das Datum muss in der Zukunft liegen."})

    @property
    def is_expired(self):
        return self.personal_data == self.Answer.YES and self.delete_on <= timezone.localdate()

    @property
    def last_public_day(self):
        """For the search index, which stores the last day something may be found."""
        return self.delete_on - timedelta(days=1) if self.personal_data == self.Answer.YES else None

    def ready_to_erase(self):
        """Override to wait for something that depends on this. It is not public any more by then."""
        return True

    def erase(self):
        """Override to remove copies as well: earlier versions, files, previews."""
        self.delete()


def keep_out_of_archives(response, contains=True):
    """Search engines and caches would keep names long after we have erased them."""
    if contains:
        response["X-Robots-Tag"] = "noindex, noarchive"
        response["Cache-Control"] = "private, no-store"
    return response


def forget_traces(obj):
    """Titles often contain names, and they live on in the search index and the admin's history."""
    from apps.pii.models import Confirmation, Hint
    from apps.search.models import SearchEntry

    LogEntry.objects.filter(
        content_type=ContentType.objects.get_for_model(obj, for_concrete_model=True), object_id=str(obj.pk)
    ).update(object_repr="(gelöscht)", change_message="")
    SearchEntry.objects.filter(model=obj._meta.label_lower, object_id=obj.pk).delete()
    Hint.objects.for_object(obj).delete()
    Confirmation.objects.for_object(obj).delete()


@transaction.atomic
def erase(obj):
    from .models import Erasure

    forget_traces(obj)
    Erasure.objects.create(kind=obj._meta.verbose_name, object_id=obj.pk, due_on=obj.delete_on)
    obj.erase()
