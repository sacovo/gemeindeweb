from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied
from django.http import HttpResponseNotAllowed, HttpResponseRedirect
from django.urls import reverse
from unfold.admin import ModelAdmin
from unfold.decorators import action, display

from apps.core.admin import action_redirect

from . import helper
from .models import Address, GeoState
from .tasks import update


def can_view(request):
    from apps.core.modules import is_enabled

    user = request.user
    return is_enabled("parcel") and (user.has_perm("geo.view_geostate") or user.has_perm("geo.change_geostate"))


@admin.register(GeoState)
class GeoStateAdmin(ModelAdmin):
    actions_detail = ["load_now"]
    readonly_fields = [
        "status",
        "addresses",
        "register_date",
        "register_checked_at",
        "hazards_date",
        "hazards_checked_at",
        "service_url",
        "office_name",
        "office_phone",
        "viewer_url",
    ]
    fieldsets = [
        (None, {"fields": ["status"]}),
        ("Dienst des Kantons", {"fields": ["service_url", "service_override", "office_name", "office_phone"]}),
        (
            "Stand der Daten",
            {
                "fields": [
                    ("addresses", "register_date", "register_checked_at"),
                    ("hazards_date", "hazards_checked_at"),
                ]
            },
        ),
    ]

    def get_urls(self):
        return [*helper.urls(), *super().get_urls()]

    @display(description="Zustand")
    def status(self, obj):
        if obj.is_invented:
            return "Erfundene Daten der Demo. Es gehen keine Anfragen an Kanton oder Bund."
        problems = [obj.register_error, obj.service_error, obj.hazards_error]
        return " ".join(filter(None, problems)) or "Alles in Ordnung."

    @display(description="Adressen")
    def addresses(self, obj):
        return Address.objects.count()

    def changelist_view(self, request, extra_context=None):
        state = GeoState.objects.first()
        if state:
            return HttpResponseRedirect(reverse("admin:geo_geostate_change", args=[state.pk]))
        return super().changelist_view(request, extra_context)

    def has_add_permission(self, request):
        return not GeoState.objects.exists() and super().has_add_permission(request)

    def has_delete_permission(self, request, obj=None):
        return False

    @action(
        description="Jetzt laden",
        icon="sync",
        permissions=["change"],
        dialog={
            "title": "Daten jetzt laden",
            "description": "Holt Adressen und Gefahrenkarten neu. Das dauert etwa eine Minute.",
            "form_submit_text": "Laden",
        },
    )
    def load_now(self, request, form, object_id):
        if request.method != "POST":
            return HttpResponseNotAllowed(["POST"])
        if not request.user.has_perm("geo.change_geostate"):
            raise PermissionDenied
        if GeoState.load().is_invented:
            self.message_user(request, "Erfundene Daten lassen sich hier nicht ersetzen.", messages.WARNING)
        else:
            update.delay()
            self.message_user(request, "Die Daten werden geladen. Schauen Sie in einer Minute wieder.")
        return action_redirect(request, reverse("admin:geo_geostate_change", args=[object_id]))
