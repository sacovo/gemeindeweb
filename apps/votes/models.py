from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q
from django.urls import reverse
from django.utils.text import slugify

from apps.core.models import SiteConfig
from apps.core.modules import is_enabled

from .validation import shorten_title, validate_result_numbers

BFS_ATTRIBUTION = "Quelle: Bundesamt für Statistik (BFS)"
# The terms of use ask for author, title and link of the dataset.
DATASETS = {
    "national": {
        "title": "Echtzeitdaten am Abstimmungstag zu eidgenössischen Abstimmungsvorlagen",
        "url": "https://opendata.swiss/de/dataset/"
        "echtzeitdaten-am-abstimmungstag-zu-eidgenoessischen-abstimmungsvorlagen",
    },
    "cantonal": {
        "title": "Echtzeitdaten am Abstimmungstag zu kantonalen Abstimmungsvorlagen",
        "url": "https://opendata.swiss/de/dataset/echtzeitdaten-am-abstimmungstag-zu-kantonalen-abstimmungsvorlagen",
    },
}


class VoteSource(models.Model):
    """Status and attribution metadata for each external vote data feed."""

    class Kind(models.TextChoices):
        NATIONAL = "national", "Eidgenössische Abstimmungen (BFS)"
        CANTONAL = "cantonal", "Kantonale Abstimmungen (BFS)"

    kind = models.CharField("Quelle", max_length=16, choices=Kind, unique=True)
    catalogue_url = models.URLField("Katalog-Adresse", blank=True)
    last_checked_at = models.DateTimeField("Zuletzt geprüft", null=True, blank=True)
    last_success_at = models.DateTimeField("Letzter erfolgreicher Import", null=True, blank=True)
    last_error = models.TextField("Letzter Fehler", blank=True)
    attribution = models.CharField("Quellenangabe", max_length=240, default=BFS_ATTRIBUTION)
    licence_note = models.CharField("Lizenzhinweis", max_length=300, blank=True)
    etags = models.JSONField("ETags", default=dict, blank=True)

    class Meta:
        ordering = ["kind"]
        verbose_name = "Datenquelle"
        verbose_name_plural = "Datenquellen"

    def __str__(self):
        return self.get_kind_display()


class VoteDay(models.Model):
    """A single voting Sunday or municipal voting date."""

    class Source(models.TextChoices):
        BFS = "bfs", "BFS-Import"
        MANUAL = "manual", "Manuell"
        DEMO = "demo", "Demo"

    date = models.DateField("Abstimmungsdatum", unique=True)
    source = models.CharField("Herkunft", max_length=12, choices=Source, default=Source.BFS)
    source_url_national = models.URLField("Datei Bund", blank=True)
    source_url_cantonal = models.URLField("Datei Kanton", blank=True)
    is_example = models.BooleanField("Erfundenes Beispiel", default=False)
    updated_at = models.DateTimeField("Zuletzt aktualisiert", auto_now=True)

    class Meta:
        ordering = ["-date"]
        verbose_name = "Abstimmungstag"
        verbose_name_plural = "Abstimmungstage"

    def __str__(self):
        return self.date.strftime("%d.%m.%Y")

    def get_absolute_url(self):
        return reverse("votes_day", args=[self.date.isoformat()])

    @property
    def description(self):
        if self.is_example:
            return "Kommunale Abstimmung, erfundenes Beispiel"
        return "Eidgenössische, kantonale oder kommunale Abstimmung"


class ProposalQuerySet(models.QuerySet):
    def published(self):
        return self.filter(is_hidden=False, is_plausible=True)

    def needing_review(self):
        return self.filter(~Q(validation_error="") | Q(is_plausible=False))


class Proposal(models.Model):
    """One proposal (national, cantonal, or municipal) on a VoteDay."""

    class Level(models.TextChoices):
        NATIONAL = "national", "Bund"
        CANTONAL = "cantonal", "Kanton"
        MUNICIPAL = "municipal", "Gemeinde"

    class Source(models.TextChoices):
        BFS = "bfs", "BFS-Import"
        MANUAL = "manual", "Manuell"
        DEMO = "demo", "Demo"

    class Relation(models.TextChoices):
        NORMAL = "normal", "Einzelvorlage"
        MAIN = "main", "Hauptvorlage (Initiative)"
        COUNTERPROPOSAL = "counterproposal", "Gegenvorschlag"
        TIEBREAK = "tiebreak", "Stichfrage"

    day = models.ForeignKey(VoteDay, models.CASCADE, related_name="proposals", verbose_name="Abstimmungstag")
    level = models.CharField("Ebene", max_length=12, choices=Level, default=Level.NATIONAL)
    source = models.CharField("Herkunft", max_length=12, choices=Source, default=Source.BFS)
    external_id = models.CharField("BFS-Vorlagen-ID", max_length=64, blank=True, db_index=True)
    slug = models.SlugField("Adressname", max_length=120)
    position = models.PositiveIntegerField("Reihenfolge", default=0)
    title = models.CharField("Offizieller Titel", max_length=500)
    short_title = models.CharField(
        "Kurztitel",
        max_length=160,
        blank=True,
        help_text="Leer lassen, um einen langen Titel automatisch zu kürzen.",
    )
    relation = models.CharField("Art / Verknüpfung", max_length=20, choices=Relation, default=Relation.NORMAL)
    main_proposal = models.ForeignKey(
        "self",
        models.SET_NULL,
        null=True,
        blank=True,
        related_name="related_proposals",
        verbose_name="Gehört zu Hauptvorlage",
    )
    tiebreak_option_a = models.CharField("Stichfrage: Option Ja", max_length=120, blank=True, default="Initiative")
    tiebreak_option_b = models.CharField(
        "Stichfrage: Option Nein", max_length=120, blank=True, default="Gegenvorschlag"
    )
    double_majority = models.BooleanField("Ständemehr erforderlich", default=False)
    cantons_yes_whole = models.PositiveSmallIntegerField("Ja-Stände (ganze)", null=True, blank=True)
    cantons_yes_half = models.PositiveSmallIntegerField("Ja-Stände (halbe)", null=True, blank=True)
    cantons_no_whole = models.PositiveSmallIntegerField("Nein-Stände (ganze)", null=True, blank=True)
    cantons_no_half = models.PositiveSmallIntegerField("Nein-Stände (halbe)", null=True, blank=True)
    overall_accepted = models.BooleanField("Gesamtergebnis angenommen", null=True, blank=True)
    is_final = models.BooleanField("Definitiv ausgezählt", default=False)
    # The federal office keeps this mark until the Federal Council has confirmed the result, often for months.
    is_provisional = models.BooleanField("Noch nicht amtlich bestätigt", default=False, editable=False)
    data_timestamp = models.DateTimeField("Stand der Daten", null=True, blank=True)
    is_plausible = models.BooleanField("Plausibel", default=True)
    validation_error = models.TextField("Prüfhinweis", blank=True)
    quarantined_payload = models.JSONField("Zurückgehaltene Rohdaten", null=True, blank=True)
    is_hidden = models.BooleanField("Ausgeblendet", default=False)
    hidden_reason = models.CharField(
        "Grund für das Ausblenden",
        max_length=240,
        blank=True,
        help_text="Pflicht, wenn eine Vorlage ausgeblendet wird.",
    )
    is_example = models.BooleanField("Erfundenes Beispiel", default=False)

    objects = ProposalQuerySet.as_manager()

    class Meta:
        ordering = ["-day__date", "level", "position", "pk"]
        verbose_name = "Abstimmungsvorlage"
        verbose_name_plural = "Abstimmungsvorlagen"
        constraints = [
            models.UniqueConstraint(fields=["day", "slug"], name="unique_proposal_day_slug"),
        ]

    def __str__(self):
        return f"{self.display_title} ({self.day})"

    @property
    def display_title(self):
        return self.short_title or shorten_title(self.title)

    @property
    def is_shortened(self):
        return self.display_title != " ".join((self.title or "").split())

    @property
    def is_coupled_ballot(self):
        return self.relation in (self.Relation.MAIN, self.Relation.COUNTERPROPOSAL, self.Relation.TIEBREAK)

    @property
    def is_tiebreak(self):
        return self.relation == self.Relation.TIEBREAK

    def _result_for(self, scope):
        if hasattr(self, "_prefetched_objects_cache") and "results" in self._prefetched_objects_cache:
            for item in self._prefetched_objects_cache["results"]:
                if item.scope == scope:
                    return item
            return None
        return self.results.filter(scope=scope).first()

    @property
    def commune_result(self):
        return self._result_for(VoteResult.Scope.COMMUNE)

    @property
    def canton_result(self):
        return self._result_for(VoteResult.Scope.CANTON)

    @property
    def national_result(self):
        return self._result_for(VoteResult.Scope.NATIONAL)

    @property
    def is_interim(self):
        if not self.is_final:
            return True
        results = (
            list(self._prefetched_objects_cache["results"])
            if hasattr(self, "_prefetched_objects_cache") and "results" in self._prefetched_objects_cache
            else list(self.results.all())
        )
        return any(not r.counted for r in results)

    @property
    def cantons_summary(self):
        if self.cantons_yes_whole is None or self.cantons_no_whole is None:
            return ""
        yes = f"{self.cantons_yes_whole}"
        no = f"{self.cantons_no_whole}"
        if self.cantons_yes_half:
            whole = self.cantons_yes_whole + self.cantons_yes_half // 2
            yes = f"{whole}½" if self.cantons_yes_half % 2 else f"{whole}"
        if self.cantons_no_half:
            whole = self.cantons_no_whole + self.cantons_no_half // 2
            no = f"{whole}½" if self.cantons_no_half % 2 else f"{whole}"
        return f"{yes} Ja, {no} Nein"

    @property
    def outcome_label(self):
        if self.is_interim:
            return "Zwischenresultat"
        if self.is_tiebreak:
            ref = self.national_result if self.level == self.Level.NATIONAL else self.canton_result
            ref = ref or self.commune_result
            return ref.outcome_text if ref else "Noch offen"
        if self.overall_accepted is True:
            return "Angenommen"
        if self.overall_accepted is False:
            ref = self.national_result if self.level == self.Level.NATIONAL else self.canton_result
            if self.double_majority and ref and ref.yes_votes is not None and ref.no_votes is not None:
                if ref.yes_votes > ref.no_votes:
                    return "Abgelehnt (Ständemehr verfehlt)"
            return "Abgelehnt"
        ref = self.commune_result or self.canton_result or self.national_result
        return ref.outcome_text if ref else "Noch offen"

    @property
    def outcome_filter_key(self):
        if self.overall_accepted is True:
            return "angenommen"
        if self.overall_accepted is False:
            return "abgelehnt"
        ref = self.commune_result or self.canton_result or self.national_result
        if ref and ref.accepted is True:
            return "angenommen"
        if ref and ref.accepted is False:
            return "abgelehnt"
        return ""

    @property
    def attribution_text(self):
        if self.source == self.Source.BFS:
            return BFS_ATTRIBUTION
        if self.source == self.Source.DEMO:
            return "Erfundene Demo-Daten."
        return "Quelle: Gemeinde"

    @property
    def is_invented(self):
        return self.is_example or self.source == self.Source.DEMO

    def origin(self, site, short=False):
        """In a demo, real results of another commune stand next to invented ones. Empty on a normal website."""
        if self.is_invented:
            return f"Erfundenes Beispiel: {site.name}" if short else f"Erfundenes Beispiel der Gemeinde {site.name}."
        if self.source == self.Source.BFS and site.example_place:
            if short:
                return f"Echtes Resultat: {site.example_place}"
            return f"Echtes Resultat der Gemeinde {site.example_place}. {site.name} ist erfunden."
        return ""

    def make_unique_slug(self):
        base = slugify((self.short_title or self.title)[:100]) or "vorlage"
        candidate = base[:110]
        counter = 2
        qs = Proposal.objects.filter(day=self.day)
        if self.pk:
            qs = qs.exclude(pk=self.pk)
        while qs.filter(slug=candidate).exists():
            candidate = f"{base[:100]}-{counter}"
            counter += 1
        return candidate

    def get_absolute_url(self):
        return reverse("votes_proposal", args=[self.day.date.isoformat(), self.slug])

    def clean(self):
        super().clean()
        if self.is_hidden and not (self.hidden_reason or "").strip():
            raise ValidationError({"hidden_reason": "Bitte geben Sie einen Grund für das Ausblenden an."})

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = self.make_unique_slug()
        super().save(*args, **kwargs)

    def search_document(self):
        if self.is_hidden or not self.is_plausible or not is_enabled("votes"):
            return None
        commune = self.commune_result
        summary = f"{self.get_level_display()}, {self.day}"
        if commune and commune.yes_percent is not None:
            summary = f"{summary}: {commune.yes_percent:.1f} % Ja"
        if origin := self.origin(SiteConfig.load()):
            summary = f"{summary}. {origin}"
        return {
            "kind": "Abstimmung",
            "title": self.display_title,
            "summary": summary,
            "body": self.title,
            "keywords": f"Abstimmung Resultat {self.get_level_display()} {self.get_relation_display()}",
            "date": self.day.date,
        }


class VoteResult(models.Model):
    """Raw vote counts for one scope. Percentages are always computed, never stored."""

    class Scope(models.TextChoices):
        COMMUNE = "commune", "Gemeinde"
        CANTON = "canton", "Kanton"
        NATIONAL = "national", "Schweiz"

    proposal = models.ForeignKey(Proposal, models.CASCADE, related_name="results", verbose_name="Vorlage")
    scope = models.CharField("Gebiet", max_length=12, choices=Scope)
    area_name = models.CharField("Bezeichnung", max_length=120, blank=True)
    counted = models.BooleanField("Ausgezählt", default=False)
    yes_votes = models.PositiveIntegerField("Ja-Stimmen", null=True, blank=True)
    no_votes = models.PositiveIntegerField("Nein-Stimmen", null=True, blank=True)
    valid_votes = models.PositiveIntegerField("Gültige Stimmen", null=True, blank=True)
    ballots_cast = models.PositiveIntegerField("Eingelegte Stimmzettel", null=True, blank=True)
    eligible_voters = models.PositiveIntegerField("Stimmberechtigte", null=True, blank=True)

    class Meta:
        ordering = ["scope"]
        verbose_name = "Resultat"
        verbose_name_plural = "Resultate"
        constraints = [
            models.UniqueConstraint(fields=["proposal", "scope"], name="unique_proposal_scope"),
        ]

    def __str__(self):
        return f"{self.get_scope_display()} ({self.area_name})" if self.area_name else self.get_scope_display()

    @property
    def total_votes(self):
        if self.yes_votes is None or self.no_votes is None:
            return None
        return self.yes_votes + self.no_votes

    @property
    def yes_percent(self):
        total = self.total_votes
        if not total:
            return None
        return round((self.yes_votes * 100.0) / total, 1)

    @property
    def no_percent(self):
        yes = self.yes_percent
        if yes is None:
            return None
        return round(100.0 - yes, 1)

    @property
    def turnout_percent(self):
        if not self.eligible_voters:
            return None
        numerator = self.ballots_cast if self.ballots_cast is not None else self.valid_votes
        if numerator is None:
            return None
        return round((numerator * 100.0) / self.eligible_voters, 1)

    @property
    def accepted(self):
        if self.yes_votes is None or self.no_votes is None:
            return None
        if self.yes_votes == self.no_votes:
            return False
        return self.yes_votes > self.no_votes

    @property
    def outcome_text(self):
        if self.yes_votes is None or self.no_votes is None:
            return "Noch offen"
        if self.proposal.is_tiebreak:
            opt_a = self.proposal.tiebreak_option_a or "Initiative"
            opt_b = self.proposal.tiebreak_option_b or "Gegenvorschlag"
            if self.yes_votes > self.no_votes:
                return f"{opt_a} bevorzugt"
            if self.no_votes > self.yes_votes:
                return f"{opt_b} bevorzugt"
            return "Gleichstand"
        if self.yes_votes == self.no_votes:
            return "Abgelehnt (Stimmengleichheit)"
        if self.yes_votes > self.no_votes:
            return "Angenommen"
        return "Abgelehnt"

    def clean(self):
        super().clean()
        errors = validate_result_numbers(
            self.yes_votes,
            self.no_votes,
            self.valid_votes,
            self.ballots_cast,
            self.eligible_voters,
            is_coupled_ballot=self.proposal.is_coupled_ballot if self.proposal_id else False,
            counted=self.counted,
            label=self.get_scope_display(),
        )
        if errors:
            raise ValidationError(" ".join(errors))
