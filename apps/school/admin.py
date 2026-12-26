from django.contrib import admin
from django.contrib.admin.utils import unquote
from django.http import HttpResponseRedirect
from django.urls import reverse
from unfold.admin import ModelAdmin
from unfold.decorators import display

from apps.core.admin import ContentAdmin

from .editor import edit_year, next_year_missing
from .models import SchoolCalendar, SchoolYear


@admin.register(SchoolCalendar)
class SchoolCalendarAdmin(ContentAdmin):
    list_display = ["name", "description", "is_public", "is_default", "checked_on", "until"]
    prepopulated_fields = {"slug": ["name"]}
    list_before_template = "admin/school/reminder.html"
    change_form_outer_after_template = "admin/school/years.html"
    fieldsets = [
        (None, {"fields": ["name", "slug", "description", ("is_public", "is_default"), "position"]}),
        ("Quelle", {"fields": ["source", "source_url", "checked_on"]}),
    ]

    @display(description="Erfasst bis")
    def until(self, obj):
        last = obj.years.order_by("-ends_on").first()
        return f"{last.ends_on:%d.%m.%Y}" if last else "Noch kein Schuljahr"

    def changelist_view(self, request, extra_context=None):
        return super().changelist_view(request, {**(extra_context or {}), "missing_years": next_year_missing()})


@admin.register(SchoolYear)
class SchoolYearAdmin(ModelAdmin):
    """Adding and changing use one page of our own, see editor.py. It shows what a change means for reservations."""

    list_display = ["label", "calendar", "starts_on", "ends_on", "entries", "updated_at"]
    list_filter = ["calendar"]
    list_before_template = "admin/school/reminder.html"
    ordering = ["-starts_on", "calendar"]
    actions = None

    @display(description="Schuljahr", ordering="starts_on")
    def label(self, obj):
        return obj.label

    @display(description="Freie Zeiten")
    def entries(self, obj):
        return obj.days.count()

    def changelist_view(self, request, extra_context=None):
        return super().changelist_view(request, {**(extra_context or {}), "missing_years": next_year_missing()})

    def add_view(self, request, form_url="", extra_context=None):
        return edit_year(self, request)

    def change_view(self, request, object_id, form_url="", extra_context=None):
        return edit_year(self, request, unquote(object_id))

    def delete_view(self, request, object_id, extra_context=None):
        """Deleting changes reservations too, so it happens on the page that shows them."""
        return HttpResponseRedirect(reverse("admin:school_schoolyear_change", args=[object_id]))
