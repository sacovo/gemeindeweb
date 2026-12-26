from datetime import timedelta

from django.contrib import admin
from django.utils import timezone
from unfold.admin import TabularInline
from unfold.decorators import display

from apps.core.admin import ContentAdmin

from .models import Business, BusinessDocument, Session


@admin.register(Session)
class SessionAdmin(ContentAdmin):
    list_display = ["title", "status_badge", "starts_at", "location"]
    date_hierarchy = "starts_at"
    search_fields = ["title"]

    def _session_state(self, obj):
        if obj.is_cancelled:
            return "Abgesagt"
        if obj.starts_at < timezone.now() - timedelta(hours=3):
            return "Vergangen"
        return "Bevorstehend"

    @display(
        description="Status",
        label={"Bevorstehend": "info", "Abgesagt": "danger", "Vergangen": "default"},
    )
    def status_badge(self, obj):
        return self._session_state(obj)

    def get_status_banner(self, obj):
        state = self._session_state(obj)
        if state == "Abgesagt":
            return {"label": state, "variant": "danger", "text": "Auf der Website als abgesagt markiert."}
        if state == "Bevorstehend":
            return {
                "label": state,
                "variant": "info",
                "text": f"Erscheint für den {timezone.localtime(obj.starts_at):%d.%m.%Y} im Kalender.",
            }
        return {"label": state, "variant": "default", "text": "Vergangene Sitzung."}


class DocumentInline(TabularInline):
    model = BusinessDocument
    extra = 0
    tab = True
    show_count = True


@admin.register(Business)
class BusinessAdmin(ContentAdmin):
    list_display = ["number", "title", "kind", "date"]
    list_filter = ["kind"]
    search_fields = ["number", "title"]
    autocomplete_fields = ["sessions"]
    inlines = [DocumentInline]
