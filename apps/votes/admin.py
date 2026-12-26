from django import forms
from django.conf import settings
from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import HttpResponseNotAllowed
from django.shortcuts import get_object_or_404
from django.urls import reverse
from unfold.admin import ModelAdmin, TabularInline
from unfold.decorators import action, display
from unfold.enums import ActionVariant

from apps.core.admin import ContentAdmin, action_redirect
from apps.core.models import SiteConfig
from apps.search.engine import index_object

from .importer import sync_votes
from .models import Proposal, VoteDay, VoteResult, VoteSource

IMPORTED_LOCKED_FIELDS = (
    "day",
    "level",
    "source",
    "external_id",
    "slug",
    "position",
    "title",
    "short_title",
    "relation",
    "main_proposal",
    "tiebreak_option_a",
    "tiebreak_option_b",
    "double_majority",
    "cantons_yes_whole",
    "cantons_yes_half",
    "cantons_no_whole",
    "cantons_no_half",
    "overall_accepted",
    "is_final",
    "data_timestamp",
    "is_plausible",
    "validation_error",
    "quarantined_payload",
    "is_example",
)


class ProposalStatusFilter(admin.SimpleListFilter):
    title = "Status"
    parameter_name = "status"

    def lookups(self, request, model_admin):
        return [
            ("review", "Prüfung nötig"),
            ("interim", "Zwischenresultat"),
            ("published", "Öffentlich"),
            ("hidden", "Ausgeblendet"),
        ]

    def queryset(self, request, queryset):
        value = self.value()
        if value == "review":
            return queryset.needing_review()
        if value == "interim":
            return queryset.filter(is_final=False)
        if value == "published":
            return queryset.filter(is_hidden=False, is_plausible=True)
        if value == "hidden":
            return queryset.filter(is_hidden=True)
        return queryset


class VoteResultInlineFormSet(forms.BaseInlineFormSet):
    def clean(self):
        super().clean()
        if self.instance.pk and self.instance.source == Proposal.Source.BFS:
            return
        seen_scopes = set()
        for form in self.forms:
            if form.cleaned_data.get("DELETE") or not form.cleaned_data:
                continue
            scope = form.cleaned_data.get("scope")
            if scope in seen_scopes:
                raise ValidationError("Pro Gebiet (Gemeinde, Kanton, Schweiz) ist nur ein Resultat möglich.")
            seen_scopes.add(scope)


class VoteResultInline(TabularInline):
    model = VoteResult
    formset = VoteResultInlineFormSet
    extra = 0
    fields = [
        "scope",
        "area_name",
        "counted",
        "yes_votes",
        "no_votes",
        "valid_votes",
        "ballots_cast",
        "eligible_voters",
    ]

    def _is_bfs(self, obj):
        return obj is not None and obj.source == Proposal.Source.BFS

    def has_add_permission(self, request, obj=None):
        if self._is_bfs(obj):
            return False
        return super().has_add_permission(request, obj)

    def has_change_permission(self, request, obj=None):
        if self._is_bfs(obj):
            return False
        return super().has_change_permission(request, obj)

    def has_delete_permission(self, request, obj=None):
        if self._is_bfs(obj):
            return False
        return super().has_delete_permission(request, obj)


class ProposalAdminForm(forms.ModelForm):
    class Meta:
        model = Proposal
        fields = [
            "day",
            "level",
            "source",
            "external_id",
            "slug",
            "position",
            "title",
            "short_title",
            "relation",
            "main_proposal",
            "tiebreak_option_a",
            "tiebreak_option_b",
            "double_majority",
            "cantons_yes_whole",
            "cantons_yes_half",
            "cantons_no_whole",
            "cantons_no_half",
            "overall_accepted",
            "is_final",
            "data_timestamp",
            "is_plausible",
            "validation_error",
            "is_hidden",
            "hidden_reason",
            "is_example",
        ]

    def clean(self):
        data = super().clean()
        if self.instance.pk and self.instance.source == Proposal.Source.BFS and self.is_bound:
            forbidden = [f for f in IMPORTED_LOCKED_FIELDS if f in self.data]
            if forbidden:
                raise ValidationError(
                    "Importierte BFS-Resultate können nicht bearbeitet, nur mit Grund ausgeblendet werden."
                )
        if data.get("is_hidden") and not (data.get("hidden_reason") or "").strip():
            self.add_error("hidden_reason", "Bitte geben Sie einen Grund für das Ausblenden an.")
        return data


@admin.register(Proposal)
class ProposalAdmin(ContentAdmin):
    form = ProposalAdminForm
    inlines = [VoteResultInline]
    list_display = ["display_title", "day", "level", "source", "status_badge", "commune_summary"]
    list_filter = [ProposalStatusFilter, "level", "source", "day__date"]
    search_fields = ["title", "short_title", "external_id"]
    prepopulated_fields = {}

    def get_queryset(self, request):
        return super().get_queryset(request).select_related("day").prefetch_related("results")

    def get_readonly_fields(self, request, obj=None):
        readonly = list(super().get_readonly_fields(request, obj))
        if obj is not None and obj.source == Proposal.Source.BFS:
            for field in IMPORTED_LOCKED_FIELDS:
                if field not in readonly:
                    readonly.append(field)
        else:
            for field in ("external_id", "validation_error", "is_plausible", "data_timestamp", "quarantined_payload"):
                if field not in readonly:
                    readonly.append(field)
        return readonly

    def get_fieldsets(self, request, obj=None):
        if obj is not None and obj.source == Proposal.Source.BFS:
            fieldsets = [
                (
                    "Importierte Vorlage (schreibgeschützt)",
                    {
                        "fields": [
                            "day",
                            "level",
                            "source",
                            "external_id",
                            "title",
                            "short_title",
                            "relation",
                            "main_proposal",
                            "is_final",
                            "data_timestamp",
                            "overall_accepted",
                        ]
                    },
                ),
                ("Sichtbarkeit", {"fields": ["is_hidden", "hidden_reason"]}),
            ]
            if obj.validation_error or not obj.is_plausible:
                fieldsets.append(("Datenprüfung", {"fields": ["is_plausible", "validation_error"]}))
            return fieldsets
        return [
            ("Vorlage", {"fields": ["day", "level", "source", "title", "short_title", "position"]}),
            (
                "Verknüpfung & Stichfrage",
                {
                    "classes": ["collapse"],
                    "fields": ["relation", "main_proposal", "tiebreak_option_a", "tiebreak_option_b"],
                },
            ),
            ("Status", {"fields": ["is_final", "overall_accepted", "is_hidden", "hidden_reason"]}),
        ]

    def get_changeform_initial_data(self, request):
        initial = super().get_changeform_initial_data(request)
        return {"level": Proposal.Level.MUNICIPAL, "source": Proposal.Source.MANUAL, "is_final": True, **initial}

    def has_delete_permission(self, request, obj=None):
        if obj is not None and obj.source == Proposal.Source.BFS:
            return False
        return super().has_delete_permission(request, obj)

    def get_status_banner(self, obj):
        if obj.validation_error or not obj.is_plausible:
            return {
                "label": "Prüfung nötig",
                "variant": "danger",
                "text": f"Daten nicht übernommen: {obj.validation_error}",
            }
        if obj.is_hidden:
            reason = f" Grund: {obj.hidden_reason}" if obj.hidden_reason else ""
            return {
                "label": "Ausgeblendet",
                "variant": "warning",
                "text": f"Diese Vorlage ist auf der Website ausgeblendet.{reason}",
            }
        if obj.is_interim:
            return {
                "label": "Zwischenresultat",
                "variant": "info",
                "text": "Die Auszählung ist noch nicht abgeschlossen.",
            }
        return None

    def save_model(self, request, obj, form, change):
        if change and obj.pk:
            previous = Proposal.objects.filter(pk=obj.pk).first()
            if previous and previous.source == Proposal.Source.BFS:
                for field in IMPORTED_LOCKED_FIELDS:
                    if getattr(obj, field) != getattr(previous, field):
                        raise PermissionDenied("Importierte BFS-Resultate dürfen nicht bearbeitet werden.")
        elif obj.source == Proposal.Source.BFS:
            raise PermissionDenied("BFS-Vorlagen werden nur über den Import erstellt.")
        super().save_model(request, obj, form, change)

    def save_related(self, request, form, formsets, change):
        super().save_related(request, form, formsets, change)
        obj = form.instance
        if obj.source != Proposal.Source.BFS:
            commune = obj.results.filter(scope=VoteResult.Scope.COMMUNE).first()
            if obj.level == Proposal.Level.MUNICIPAL and commune and commune.accepted is not None:
                obj.overall_accepted = commune.accepted
                obj.save(update_fields=["overall_accepted"])
        index_object(Proposal, obj.pk)

    @display(
        description="Status",
        label={
            "Prüfung nötig": "danger",
            "Ausgeblendet": "warning",
            "Zwischenresultat": "info",
            "Öffentlich": "success",
        },
    )
    def status_badge(self, obj):
        if obj.validation_error or not obj.is_plausible:
            return "Prüfung nötig"
        if obj.is_hidden:
            return "Ausgeblendet"
        if obj.is_interim:
            return "Zwischenresultat"
        return "Öffentlich"

    @display(description="Gemeinde")
    def commune_summary(self, obj):
        res = obj.commune_result
        if not res or res.yes_percent is None:
            return "–"
        return f"{res.yes_percent:.1f} % Ja"


@admin.register(VoteDay)
class VoteDayAdmin(ModelAdmin):
    list_display = ["date", "source", "proposal_count", "updated_at"]
    list_filter = ["source"]
    actions_detail = ["fetch_day_results"]

    def get_queryset(self, request):
        return super().get_queryset(request).prefetch_related("proposals")

    @display(description="Vorlagen")
    def proposal_count(self, obj):
        return obj.proposals.count()

    @action(
        description="BFS-Resultate abrufen",
        icon="sync",
        variant=ActionVariant.PRIMARY,
        permissions=["change"],
    )
    def fetch_day_results(self, request, object_id):
        if request.method != "POST":
            return HttpResponseNotAllowed(["POST"])
        if not request.user.has_perm("votes.change_voteday"):
            raise PermissionDenied
        day = get_object_or_404(VoteDay, pk=object_id)
        if settings.DEMO_FOLDER:
            self.message_user(request, "Im Demo-Modus werden keine Bundesdaten abgerufen.", messages.WARNING)
            return action_redirect(request, reverse("admin:votes_voteday_change", args=[day.pk]))
        bfs = SiteConfig.load().bfs_number
        if not bfs:
            self.message_user(request, "Keine BFS-Nummer in den Einstellungen gesetzt.", messages.ERROR)
            return action_redirect(request, reverse("admin:votes_voteday_change", args=[day.pk]))
        summary = sync_votes(bfs, target_date=day.date, force=True)
        msg = f"{summary['created']} neu, {summary['updated']} aktualisiert, {summary['quarantined']} zurückgehalten."
        level = messages.WARNING if summary["errors"] or summary["quarantined"] else messages.SUCCESS
        self.message_user(request, msg, level)
        return action_redirect(request, reverse("admin:votes_voteday_change", args=[day.pk]))


@admin.register(VoteSource)
class VoteSourceAdmin(ModelAdmin):
    list_display = ["kind", "last_success_at", "last_checked_at", "attribution"]
    readonly_fields = [
        "kind",
        "catalogue_url",
        "last_checked_at",
        "last_success_at",
        "last_error",
        "attribution",
        "licence_note",
    ]
    actions = None

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
