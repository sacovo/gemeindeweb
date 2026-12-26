from django.contrib import admin, messages
from django.contrib.admin.utils import unquote
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.http import HttpResponseNotAllowed, HttpResponseRedirect
from django.urls import path, reverse
from django.utils import timezone
from unfold.admin import ModelAdmin, TabularInline
from unfold.decorators import action, display

from apps.core.admin import ContentAdmin, action_redirect
from apps.forms import crypto

from . import desk, effects
from .models import (
    Booking,
    Building,
    Closure,
    OpeningTime,
    RoomRequest,
    RoomSettings,
    Series,
    Space,
    Tariff,
    UserGroup,
)

STATES = {
    "Neu": "warning",
    "Rückfrage offen": "info",
    "Bestätigt": "success",
    "Teilweise bestätigt": "success",
    "Abgelehnt": "default",
    "Zurückgezogen": "default",
    "Abgesagt": "danger",
    "Ausgelassen": "default",
}


class NoDelete:
    """Personal data ends by its date, reservations by cancelling them. So nothing disappears by a slip."""

    actions = None

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(RoomSettings)
class RoomSettingsAdmin(NoDelete, ModelAdmin):
    autocomplete_fields = ["service", "department"]
    fieldsets = [
        (None, {"fields": ["service", "department", "notify_email", "answer_days", "keep_days"]}),
        ("Text vor dem Senden", {"fields": ["conditions"]}),
    ]

    def changelist_view(self, request, extra_context=None):
        if not self.has_view_or_change_permission(request):
            raise PermissionDenied
        conf = RoomSettings.load()
        if conf.pk is None:
            conf.save()
        return HttpResponseRedirect(reverse("admin:rooms_roomsettings_change", args=[1]))

    def has_add_permission(self, request):
        return False


@admin.register(Building)
class BuildingAdmin(ContentAdmin):
    list_display = ["name", "address"]
    ordering_field = "position"
    hide_ordering_field = True
    fields = ["name", "address"]
    actions_detail = ["renew_feed"]
    change_form_outer_after_template = "admin/rooms/feed.html"

    def render_change_form(self, request, context, *args, **kwargs):
        building = context.get("original")
        if building and building.feed_hash and self.has_change_permission(request, building):
            try:
                context["feed_link"] = building.feed_link
            except crypto.Unreadable:
                context["feed_link"] = ""
        return super().render_change_form(request, context, *args, **kwargs)

    @action(
        description="Link für den Hauswart",
        icon="link",
        permissions=["change"],
        dialog={
            "title": "Neuen Link für den Hauswart erstellen",
            "description": "Ein früherer Link gilt danach nicht mehr.",
            "form_submit_text": "Erstellen",
        },
    )
    def renew_feed(self, request, form, object_id):
        if request.method != "POST":
            return HttpResponseNotAllowed(["POST"])
        building = self.get_object(request, object_id)
        if building is None or not self.has_change_permission(request, building):
            raise PermissionDenied
        building.renew_feed()
        building.save()
        self.message_user(request, "Der Link steht unten auf dieser Seite.", messages.SUCCESS)
        return action_redirect(request, reverse("admin:rooms_building_change", args=[object_id]))


@admin.register(UserGroup)
class UserGroupAdmin(ContentAdmin):
    list_display = ["name", "help_text", "may_request", "may_repeat"]
    ordering_field = "position"
    hide_ordering_field = True
    fields = ["name", "help_text", ("may_request", "may_repeat")]
    list_before_template = "admin/rooms/groups_before.html"


class OpeningInline(TabularInline):
    model = OpeningTime
    extra = 0


class TariffInline(TabularInline):
    model = Tariff
    extra = 0


@admin.register(Space)
class SpaceAdmin(ContentAdmin):
    list_display = ["name", "building", "parent", "capacity", "is_public", "may_request"]
    list_filter = ["building"]
    search_fields = ["name"]
    prepopulated_fields = {"slug": ["name"]}
    autocomplete_fields = ["department"]
    inlines = [OpeningInline, TariffInline]
    fieldsets = [
        (
            None,
            {"fields": ["name", "slug", ("building", "parent"), "summary", ("is_public", "may_request"), "position"]},
        ),
        ("Beschreibung", {"fields": ["description", ("capacity", "area"), "equipment", "accessibility", "keywords"]}),
        ("Regeln", {"fields": ["rules", "noise", "groups", "department"]}),
        (
            "Zeiten",
            {
                "fields": [
                    ("min_minutes", "max_minutes"),
                    ("min_days", "max_days"),
                    ("setup_minutes", "cleanup_minutes"),
                ]
            },
        ),
    ]

    def changeform_view(self, request, object_id=None, form_url="", extra_context=None):
        try:
            with transaction.atomic():
                return super().changeform_view(request, object_id, form_url, extra_context)
        except IntegrityError as error:
            if "rooms_no_double_booking" not in str(error):
                raise
            text = "So geht es nicht: Das Ganze und ein Teil sind zur gleichen Zeit reserviert. Verschieben Sie zuerst."
            self.message_user(request, text, messages.ERROR)
            return HttpResponseRedirect(request.path)


@admin.register(Closure)
class ClosureAdmin(ModelAdmin):
    list_display = ["reason", "building", "space", "starts_on", "ends_on"]
    list_filter = ["building"]
    ordering = ["-starts_on"]
    actions = None

    def add_view(self, request, form_url="", extra_context=None):
        return desk.close(self, request)

    def change_view(self, request, object_id, form_url="", extra_context=None):
        closure = self.get_object(request, unquote(object_id))
        if closure is None:
            return self._get_obj_does_not_exist_redirect(request, self.opts, object_id)
        return desk.close(self, request, closure)

    def delete_view(self, request, object_id, extra_context=None):
        """Deleting brings dates of series back, so it happens on the page that shows them."""
        return HttpResponseRedirect(reverse("admin:rooms_closure_change", args=[object_id]))


class StateFilter(admin.SimpleListFilter):
    title = "Stand"
    parameter_name = "stand"

    def lookups(self, request, model_admin):
        return [("offen", "Offen"), ("alle", "Alle"), *RoomRequest.Status.choices[2:]]

    def choices(self, changelist):
        for value, title in self.lookup_choices:
            chosen = (self.value() or "offen") == value
            link = changelist.get_query_string({self.parameter_name: value})
            yield {"selected": chosen, "query_string": link, "display": title}

    def queryset(self, request, queryset):
        value = self.value() or "offen"
        if value == "alle":
            return queryset
        return queryset.filter(status__in=RoomRequest.OPEN) if value == "offen" else queryset.filter(status=value)


@admin.register(RoomRequest)
class RoomRequestAdmin(NoDelete, ModelAdmin):
    list_display = ["reference_text", "space", "when", "group", "state", "created_at"]
    list_filter = [StateFilter, "space__building", "group"]
    list_filter_submit = False
    search_fields = ["reference"]
    search_help_text = "Suche nach Referenznummer"

    def get_queryset(self, request):
        return super().get_queryset(request).live().select_related("space", "group")

    def get_search_results(self, request, queryset, search_term):
        letters = "".join(c for c in search_term.upper() if c.isalnum())
        found = queryset.filter(reference__contains=letters) if letters else queryset.none()
        return (found if search_term else queryset), False

    def has_add_permission(self, request):
        return False

    def change_view(self, request, object_id, form_url="", extra_context=None):
        key = unquote(object_id)
        return desk.decide(self, request, int(key) if key.isdigit() else 0)

    @display(description="Wann")
    def when(self, obj):
        return obj.when_text

    @display(description="Stand", label=STATES)
    def state(self, obj):
        return obj.get_status_display()


class WhenFilter(admin.SimpleListFilter):
    title = "Zeit"
    parameter_name = "zeit"

    def lookups(self, request, model_admin):
        return [("kommend", "Kommende"), ("vorbei", "Vergangene")]

    def queryset(self, request, queryset):
        now = timezone.now()
        if self.value() == "vorbei":
            return queryset.filter(ends_at__lte=now).order_by("-starts_at")
        return queryset.filter(ends_at__gt=now) if self.value() == "kommend" else queryset


@admin.register(Booking)
class BookingAdmin(NoDelete, ModelAdmin):
    list_display = ["when", "space", "who", "kind", "state"]
    list_filter = [WhenFilter, "status", "space", "group"]
    date_hierarchy = "starts_at"

    def get_queryset(self, request):
        rows = super().get_queryset(request).live()
        return rows.select_related("space", "group", "request", "series__request")

    def get_urls(self):
        view = self.admin_site.admin_view(lambda request: desk.plan(self, request))
        return [path("wochenplan/", view, name="rooms_plan"), *super().get_urls()]

    def add_view(self, request, form_url="", extra_context=None):
        return desk.reserve(self, request)

    def change_view(self, request, object_id, form_url="", extra_context=None):
        key = unquote(object_id)
        return desk.change_booking(self, request, int(key) if key.isdigit() else 0)

    @display(description="Wann", ordering="starts_at")
    def when(self, obj):
        return obj.when_text

    @display(description="Wer")
    def who(self, obj):
        return desk.label_of(obj)

    @display(description="Art")
    def kind(self, obj):
        return "Serie" if obj.series_id else "Einzeltermin"

    @display(description="Stand", label=STATES)
    def state(self, obj):
        return obj.get_status_display()


@admin.register(Series)
class SeriesAdmin(NoDelete, ModelAdmin):
    list_display = ["who", "space", "when", "group"]
    list_filter = ["space", "group"]
    list_before_template = "admin/rooms/series_before.html"

    def get_queryset(self, request):
        return super().get_queryset(request).live().select_related("space", "group", "request")

    def changelist_view(self, request, extra_context=None):
        context = {**(extra_context or {}), "waiting": effects.series_without_school_year()}
        return super().changelist_view(request, context)

    def add_view(self, request, form_url="", extra_context=None):
        return desk.reserve(self, request)

    def change_view(self, request, object_id, form_url="", extra_context=None):
        series = self.get_object(request, unquote(object_id))
        if series is None:
            return self._get_obj_does_not_exist_redirect(request, self.opts, object_id)
        return desk.reserve(self, request, series)

    @display(description="Wer")
    def who(self, obj):
        return desk.label_of(obj)

    @display(description="Wann")
    def when(self, obj):
        return obj.when_text
