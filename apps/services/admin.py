from datetime import timedelta

from django.contrib import admin
from django.db.models import Q
from django.utils import timezone
from unfold.admin import StackedInline
from unfold.decorators import display
from unfold.widgets import UnfoldAdminCheckboxSelectMultipleWidget

from apps.core.admin import ContentAdmin

from .models import Service, ServiceRoute, Topic, TopicGroup, TopicStep


class StepInline(StackedInline):
    model = TopicStep
    extra = 0
    fields = ["title", "text", ("service", "department"), ("phone", "position")]
    autocomplete_fields = ["service", "department"]


class GroupInline(StackedInline):
    model = TopicGroup
    extra = 0
    fields = [("name", "position"), "services"]
    autocomplete_fields = ["services"]


class RouteInline(StackedInline):
    model = ServiceRoute
    extra = 0
    fields = [("kind", "title", "position"), "note", "requirements", ("cost", "duration")]


class SafeCheckboxSelectMultipleWidget(UnfoldAdminCheckboxSelectMultipleWidget):
    """Drop Unfold's conditional_fields Alpine bindings that clear checked M2M checkboxes on load."""

    def build_attrs(self, base_attrs, extra_attrs=None):
        attrs = super().build_attrs(base_attrs, extra_attrs)
        attrs.pop("x-model.fill", None)
        attrs.pop("x-init", None)
        return attrs


class ServiceReviewFilter(admin.SimpleListFilter):
    title = "Prüfung"
    parameter_name = "review"

    def lookups(self, request, model_admin):
        return [("due", "Nicht geprüft oder alt"), ("ok", "Aktuell")]

    def queryset(self, request, queryset):
        cutoff = timezone.localdate() - timedelta(days=365)
        if self.value() == "due":
            return queryset.filter(Q(reviewed_on__isnull=True) | Q(reviewed_on__lt=cutoff))
        if self.value() == "ok":
            return queryset.filter(reviewed_on__gte=cutoff)
        return queryset


@admin.register(Topic)
class TopicAdmin(ContentAdmin):
    list_display = ["name", "position"]
    list_editable = ["position"]
    prepopulated_fields = {"slug": ["name"]}
    autocomplete_fields = ["department"]
    inlines = [StepInline, GroupInline]


@admin.register(Service)
class ServiceAdmin(ContentAdmin):
    list_display = ["title", "status_badge", "action", "department", "top_position", "review_badge", "reviewed_on"]
    list_filter = ["is_published", ServiceReviewFilter, "action", "topics", "department"]
    search_fields = ["title", "keywords"]
    prepopulated_fields = {"slug": ["title"]}
    autocomplete_fields = ["department"]
    inlines = [RouteInline]
    conditional_fields = {"action_url": "action != 'contact'"}
    fieldsets = [
        (None, {"fields": ["title", "slug", "summary", "description"]}),
        (
            "Ablauf",
            {"fields": ["requirements", ("cost", "duration"), ("action", "action_url"), ("form", "button_label")]},
        ),
        ("Zuordnung", {"fields": ["department", "topics", "keywords", "top_position"]}),
        ("Status", {"fields": [("is_published", "reviewed_on")]}),
    ]

    def formfield_for_manytomany(self, db_field, request, **kwargs):
        if db_field.name == "topics":
            kwargs["widget"] = SafeCheckboxSelectMultipleWidget()
        return super().formfield_for_manytomany(db_field, request, **kwargs)

    @display(
        description="Status",
        label={"Öffentlich": "success", "Entwurf": "warning"},
    )
    def status_badge(self, obj):
        return "Öffentlich" if obj.is_published else "Entwurf"

    @display(
        description="Prüfung",
        label={"Aktuell": "success", "Prüfen": "warning", "Nicht geprüft": "default"},
    )
    def review_badge(self, obj):
        if not obj.reviewed_on:
            return "Nicht geprüft"
        if obj.reviewed_on < timezone.localdate() - timedelta(days=365):
            return "Prüfen"
        return "Aktuell"

    def get_status_banner(self, obj):
        if obj.is_published:
            return {"label": "Öffentlich", "variant": "success", "text": "Auf der Website sichtbar."}
        return {"label": "Entwurf", "variant": "warning", "text": "Nicht auf der Website sichtbar."}
