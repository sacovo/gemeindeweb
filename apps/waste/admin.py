from django import forms
from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import HttpResponseNotAllowed
from django.shortcuts import get_object_or_404
from django.urls import reverse
from unfold.admin import TabularInline
from unfold.decorators import action, display
from unfold.forms import BaseDialogForm
from unfold.sections import TableSection
from unfold.widgets import UnfoldAdminDateWidget, UnfoldAdminTextInputWidget, UnfoldBooleanWidget

from apps.core.admin import ContentAdmin, action_redirect

from .models import CollectionDate, Schedule, ScheduleException, WasteType, Zone


def find_matching_exception(collection_date):
    if not collection_date.schedule_id:
        return None
    schedule = collection_date.schedule
    if collection_date.note:
        existing = schedule.exceptions.filter(new_date=collection_date.date).order_by("original_date").first()
        if existing:
            return existing
    return schedule.exceptions.filter(original_date=collection_date.date).first()


@transaction.atomic
def move_collection_date(collection_date, new_date, reason=""):
    """Move or cancel a single collection date without touching other exceptions or zones."""
    reason = (reason or "").strip()
    if collection_date.schedule_id:
        schedule = collection_date.schedule
        existing = find_matching_exception(collection_date)
        if existing:
            if new_date == existing.original_date:
                existing.delete()
            else:
                existing.new_date = new_date
                existing.reason = reason
                existing.save()
        else:
            ScheduleException.objects.update_or_create(
                schedule=schedule,
                original_date=collection_date.date,
                defaults={"new_date": new_date, "reason": reason},
            )
        schedule.generate()
        return schedule.generated.count()
    if new_date:
        collection_date.date = new_date
        collection_date.note = reason or collection_date.note or "verschoben"
        collection_date.save()
    else:
        collection_date.delete()
    return 1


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


class ScheduleExceptionsSection(TableSection):
    verbose_name = "Ausnahmen"
    related_name = "exceptions"
    fields = ["original_date", "new_date", "reason"]


@admin.register(Schedule)
class ScheduleAdmin(ContentAdmin):
    list_display = ["waste_type", "zone_display", "weekday", "starts_on", "ends_on", "exceptions_badge"]
    list_filter = ["waste_type", "zone"]
    list_sections = [ScheduleExceptionsSection]
    list_before_template = "admin/waste/schedule_list_before.html"
    inlines = [ExceptionInline]

    @display(description="Zone", ordering="zone__name")
    def zone_display(self, obj):
        return obj.zone.name if obj.zone else "Ganze Gemeinde"

    @display(description="Ausnahmen")
    def exceptions_badge(self, obj):
        count = obj.exceptions.count()
        return str(count) if count else "-"

    def save_related(self, request, form, formsets, change):
        super().save_related(request, form, formsets, change)
        form.instance.generate()
        self.message_user(request, f"{form.instance.generated.count()} Sammeltage geschrieben.")


class MoveCollectionDateForm(BaseDialogForm):
    form_before_template = "admin/waste/move_dialog_before.html"
    new_date = forms.DateField(
        label="Ersatz am",
        required=False,
        widget=UnfoldAdminDateWidget(),
    )
    cancelled = forms.BooleanField(label="Fällt ersatzlos aus", required=False, widget=UnfoldBooleanWidget())
    reason = forms.CharField(
        label="Grund",
        max_length=100,
        required=False,
        widget=UnfoldAdminTextInputWidget(),
        help_text="z. B. statt Freitag wegen Karfreitag.",
    )

    def __init__(self, request, object_id=None, *args, **kwargs):
        super().__init__(request, object_id, *args, **kwargs)
        if not self.is_bound and object_id:
            obj = CollectionDate.objects.select_related("schedule", "waste_type", "zone").filter(pk=object_id).first()
            if obj:
                existing = find_matching_exception(obj)
                if existing:
                    self.fields["new_date"].initial = existing.new_date
                    self.fields["reason"].initial = existing.reason

    def clean(self):
        """An empty date alone must not delete a collection day."""
        data = super().clean()
        if "new_date" not in self.errors and bool(data.get("new_date")) == bool(data.get("cancelled")):
            self.add_error("new_date", "Neues Datum angeben oder «Fällt ersatzlos aus» ankreuzen.")
        return data

    def get_before_template_context(self, request, object_id=None):
        obj = CollectionDate.objects.select_related("schedule", "waste_type", "zone").filter(pk=object_id).first()
        return {"collection_date": obj, "existing": find_matching_exception(obj) if obj else None}


@admin.register(CollectionDate)
class CollectionDateAdmin(ContentAdmin):
    list_display = ["date", "waste_type", "zone_display", "source_badge", "note"]
    list_filter = ["waste_type", "zone"]
    date_hierarchy = "date"
    change_form_before_template = "admin/waste/collectiondate_generated_notice.html"
    actions_row = ["move_collection_date"]
    actions_detail = ["move_collection_date"]

    def get_readonly_fields(self, request, obj=None):
        if obj and obj.schedule_id:
            return ["date", "waste_type", "zone", "note"]
        return super().get_readonly_fields(request, obj)

    def has_change_schedule_permission(self, request, object_id=None):
        # A name like "waste.change_schedule" makes Unfold ask the database at start, before migrate has run.
        return request.user.has_perm("waste.change_schedule")

    def has_delete_permission(self, request, obj=None):
        if obj and obj.schedule_id:
            return False
        return super().has_delete_permission(request, obj)

    @display(description="Zone", ordering="zone__name")
    def zone_display(self, obj):
        return obj.zone.name if obj.zone else "Ganze Gemeinde"

    @display(
        description="Quelle",
        label={
            "Verschoben": "warning",
            "Aus Sammelplan": "default",
            "Einzeltermin": "info",
        },
    )
    def source_badge(self, obj):
        if obj.schedule_id and obj.note:
            return "Verschoben"
        if obj.schedule_id:
            return "Aus Sammelplan"
        return "Einzeltermin"

    @action(
        description="Wegen Feiertag verschieben",
        icon="event_repeat",
        permissions=["change_schedule"],
        dialog={
            "title": "Sammeltag verschieben",
            "description": "Erstellt oder aktualisiert die Ausnahme im Sammelplan.",
            "form_class": MoveCollectionDateForm,
            "form_submit_text": "Speichern",
        },
    )
    def move_collection_date(self, request, form, object_id):
        if request.method != "POST":
            return HttpResponseNotAllowed(["POST"])
        if not request.user.has_perm("waste.change_schedule"):
            raise PermissionDenied
        collection_date = get_object_or_404(CollectionDate, pk=object_id)
        new_date = form.cleaned_data["new_date"]
        reason = form.cleaned_data["reason"]
        count = move_collection_date(collection_date, new_date, reason)
        if collection_date.schedule_id:
            self.message_user(
                request,
                f"Sammelplan aktualisiert ({count} Sammeltage).",
                messages.SUCCESS,
            )
        elif new_date:
            self.message_user(request, "Sammeltag verschoben.", messages.SUCCESS)
        else:
            self.message_user(request, "Sammeltag entfernt.", messages.SUCCESS)
        return action_redirect(request, reverse("admin:waste_collectiondate_changelist"))
