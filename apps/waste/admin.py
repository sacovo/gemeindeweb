from django.contrib import admin
from unfold.admin import TabularInline

from apps.core.admin import ContentAdmin

from .models import CollectionDate, Schedule, ScheduleException, WasteType, Zone


@admin.register(Zone)
class ZoneAdmin(ContentAdmin):
    list_display = ["name", "description"]
    prepopulated_fields = {"slug": ["name"]}


@admin.register(WasteType)
class WasteTypeAdmin(ContentAdmin):
    list_display = ["name", "is_collected"]
    list_filter = ["is_collected"]
    search_fields = ["name", "keywords"]
    prepopulated_fields = {"slug": ["name"]}


class ExceptionInline(TabularInline):
    model = ScheduleException
    extra = 0


@admin.register(Schedule)
class ScheduleAdmin(ContentAdmin):
    list_display = ["waste_type", "zone", "weekday", "starts_on", "ends_on"]
    list_filter = ["waste_type", "zone"]
    inlines = [ExceptionInline]

    def save_related(self, request, form, formsets, change):
        super().save_related(request, form, formsets, change)
        form.instance.generate()
        self.message_user(request, f"{form.instance.generated.count()} Sammeltage geschrieben.")


@admin.register(CollectionDate)
class CollectionDateAdmin(ContentAdmin):
    list_display = ["date", "waste_type", "zone", "note"]
    list_filter = ["waste_type", "zone"]
    date_hierarchy = "date"
