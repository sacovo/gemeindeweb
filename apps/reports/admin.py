from django.contrib import admin
from django.contrib.admin.utils import unquote
from django.core.exceptions import PermissionDenied
from django.http import HttpResponseRedirect
from django.urls import path, reverse
from django.utils.html import format_html, format_html_join
from unfold.admin import ModelAdmin
from unfold.decorators import display

from apps.core.admin import ContentAdmin
from apps.directory.models import Department
from apps.rooms.admin import NoDelete

from . import desk
from .models import Category, Report, ReportSettings

STATES = {
    "Eingegangen": "warning",
    "In Arbeit": "info",
    "Erledigt": "success",
    "Weitergeleitet": "default",
    "Keine Massnahme": "default",
}


@admin.register(ReportSettings)
class ReportSettingsAdmin(NoDelete, ModelAdmin):
    autocomplete_fields = ["service", "department"]
    fieldsets = [
        (None, {"fields": ["service", "department", "answer_days"]}),
        ("Was öffentlich ist", {"fields": ["show_at_once", "takes_photos", "public_days"]}),
        ("Löschen", {"fields": ["keep_days", "contact_days"]}),
        ("Text auf der Website", {"fields": ["not_ours"]}),
    ]

    def changelist_view(self, request, extra_context=None):
        if not self.has_view_or_change_permission(request):
            raise PermissionDenied
        conf = ReportSettings.load()
        if conf.pk is None:
            conf.save()
        return HttpResponseRedirect(reverse("admin:reports_reportsettings_change", args=[1]))

    def has_add_permission(self, request):
        return False


@admin.register(Category)
class CategoryAdmin(ContentAdmin):
    list_display = ["name", "help_text", "department", "is_active"]
    list_select_related = ["department"]
    ordering_field = "position"
    hide_ordering_field = True
    autocomplete_fields = ["department"]
    fields = ["name", "help_text", "department", "notify_email", "is_active"]
    search_fields = ["name"]


class StateFilter(admin.SimpleListFilter):
    title = "Stand"
    parameter_name = "stand"

    def lookups(self, request, model_admin):
        return [("offen", "Offen"), ("alle", "Alle"), *Report.Status.choices]

    def choices(self, changelist):
        for value, title in self.lookup_choices:
            link = changelist.get_query_string({self.parameter_name: value})
            yield {"selected": (self.value() or "offen") == value, "query_string": link, "display": title}

    def queryset(self, request, queryset):
        value = self.value() or "offen"
        if value == "alle":
            return queryset
        return queryset.filter(status__in=Report.OPEN) if value == "offen" else queryset.filter(status=value)


class OfficeFilter(admin.SimpleListFilter):
    title = "Zuständig"
    parameter_name = "stelle"

    def lookups(self, request, model_admin):
        used = Category.objects.exclude(department=None).values("department")
        offices = Department.objects.filter(pk__in=used) | Department.objects.filter(pk=self._default())
        return [(str(d.pk), d.name) for d in offices.distinct()]

    @staticmethod
    def _default():
        return ReportSettings.load().department_id

    def queryset(self, request, queryset):
        value = self.value() or ""
        if not value.isdigit():
            return queryset
        found = queryset.filter(category__department=value)
        return found | queryset.filter(category__department=None) if int(value) == self._default() else found


@admin.register(Report)
class ReportAdmin(NoDelete, ModelAdmin):
    list_display = ["number", "category", "street", "office", "created_at", "state", "public", "next_step"]
    list_filter = [StateFilter, "category", OfficeFilter]
    list_filter_submit = False
    search_fields = ["reference"]
    search_help_text = "Suche nach Referenznummer"

    def get_queryset(self, request):
        return super().get_queryset(request).live().select_related("category__department")

    def get_list_display(self, request):
        names = super().get_list_display(request)
        return names if self.has_change_permission(request) else [n for n in names if n != "next_step"]

    def get_search_results(self, request, queryset, search_term):
        letters = "".join(c for c in search_term.upper() if c.isalnum())
        found = queryset.filter(reference__contains=letters) if letters else queryset.none()
        return (found if search_term else queryset), False

    def changelist_view(self, request, extra_context=None):
        self.default_office = ReportSettings.load().department
        return super().changelist_view(request, extra_context)

    def has_add_permission(self, request):
        return False

    def get_urls(self):
        view = self.admin_site.admin_view
        return [
            path("stand/", view(lambda request: desk.quick_status(self, request)), name="reports_quick_status"),
            path(
                "<int:pk>/foto/<int:photo>/<str:size>/",
                view(lambda request, **kwargs: desk.photo(request, **kwargs)),
                name="reports_photo",
            ),
            *super().get_urls(),
        ]

    def change_view(self, request, object_id, form_url="", extra_context=None):
        key = unquote(object_id)
        return desk.decide(self, request, int(key) if key.isdigit() else 0)

    @display(description="Referenznummer", ordering="reference")
    def number(self, obj):
        return obj.reference_text

    @display(description="Zuständig")
    def office(self, obj):
        return obj.category.department or getattr(self, "default_office", None)

    @display(description="Stand", label=STATES)
    def state(self, obj):
        return obj.get_status_display()

    @display(description="Öffentlich", boolean=True)
    def public(self, obj):
        return obj.is_public

    @display(description="Ändern auf")
    def next_step(self, obj):
        """Buttons of the form around the list, so each click is a POST with the token of that form."""
        buttons = [(value, label) for value, label in desk.QUICK if value != obj.status]
        return format_html(
            '<span class="desk-quick">{}</span>',
            format_html_join(
                "",
                '<button name="ziel" value="{}:{}" formaction="{}" aria-label="{}: {}">{}</button>',
                (
                    (obj.pk, value, reverse("admin:reports_quick_status"), obj.reference_text, label, label)
                    for value, label in buttons
                ),
            ),
        )
