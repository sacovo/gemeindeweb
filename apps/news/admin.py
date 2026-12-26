from django.contrib import admin
from django.db.models import Q
from django.utils import timezone
from unfold.decorators import display

from apps.core.admin import PersonalDataAdmin

from .models import Article, Event


class ArticleStatusFilter(admin.SimpleListFilter):
    title = "Status"
    parameter_name = "status"

    def lookups(self, request, model_admin):
        return [("oeffentlich", "Öffentlich"), ("geplant", "Geplant")]

    def queryset(self, request, queryset):
        if self.value() == "oeffentlich":
            return queryset.published()
        if self.value() == "geplant":
            return queryset.scheduled()
        return queryset


class EventStatusFilter(admin.SimpleListFilter):
    title = "Status"
    parameter_name = "status"

    def lookups(self, request, model_admin):
        return [("laufend", "Laufend"), ("bevorstehend", "Bevorstehend"), ("vergangen", "Vergangen")]

    def queryset(self, request, queryset):
        today = timezone.localdate()
        if self.value() == "laufend":
            return queryset.filter(starts_on__lt=today, ends_on__gte=today)
        if self.value() == "bevorstehend":
            return queryset.filter(starts_on__gte=today)
        if self.value() == "vergangen":
            return queryset.filter(Q(ends_on__lt=today) | Q(ends_on__isnull=True, starts_on__lt=today))
        return queryset


@admin.register(Article)
class ArticleAdmin(PersonalDataAdmin):
    list_display = ["title", "status_badge", "published_on"]
    list_filter = [ArticleStatusFilter]
    search_fields = ["title"]
    date_hierarchy = "published_on"

    @display(
        description="Status",
        label={"Öffentlich": "success", "Geplant": "info", "Abgelaufen": "danger"},
    )
    def status_badge(self, obj):
        if obj.is_expired:
            return "Abgelaufen"
        return "Öffentlich" if obj.publication_status() == "oeffentlich" else "Geplant"

    def get_status_banner(self, obj):
        if obj.is_expired:
            return {
                "label": "Abgelaufen",
                "variant": "danger",
                "text": "Nicht mehr öffentlich, wird diese Nacht gelöscht.",
            }
        if obj.publication_status() == "oeffentlich":
            return {"label": "Öffentlich", "variant": "success", "text": "Auf der Website sichtbar."}
        return {
            "label": "Geplant",
            "variant": "info",
            "text": f"Wird ab {obj.published_on:%d.%m.%Y} auf der Website angezeigt.",
        }


@admin.register(Event)
class EventAdmin(PersonalDataAdmin):
    list_display = ["title", "status_badge", "starts_on", "ends_on", "location"]
    list_filter = [EventStatusFilter]
    search_fields = ["title", "location"]
    date_hierarchy = "starts_on"

    def _event_state(self, obj):
        today = timezone.localdate()
        end = obj.ends_on or obj.starts_on
        if end < today:
            return "Vergangen"
        if obj.starts_on <= today:
            return "Laufend"
        return "Bevorstehend"

    @display(
        description="Status",
        label={"Laufend": "success", "Bevorstehend": "info", "Vergangen": "default"},
    )
    def status_badge(self, obj):
        return self._event_state(obj)

    def get_status_banner(self, obj):
        state = self._event_state(obj)
        if state == "Laufend":
            return {"label": state, "variant": "success", "text": "Läuft aktuell und erscheint im Kalender."}
        if state == "Bevorstehend":
            return {"label": state, "variant": "info", "text": f"Erscheint ab {obj.starts_on:%d.%m.%Y} im Kalender."}
        return {"label": state, "variant": "default", "text": "Bereits vorbei."}
