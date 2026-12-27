from django import forms
from django.contrib import admin, messages
from django.contrib.auth.admin import GroupAdmin as DjangoGroupAdmin
from django.contrib.auth.admin import UserAdmin as DjangoUserAdmin
from django.contrib.auth.models import Group, User
from django.core.exceptions import PermissionDenied
from django.http import HttpResponse, HttpResponseNotAllowed, HttpResponseRedirect
from django.urls import reverse
from unfold.admin import ModelAdmin, TabularInline
from unfold.contrib.forms.widgets import WysiwygWidget
from unfold.decorators import action
from unfold.enums import ActionVariant
from unfold.forms import AdminPasswordChangeForm, BaseDialogForm, UserChangeForm, UserCreationForm
from unfold.widgets import UnfoldAdminTextareaWidget

from apps.pages.embeds import PROVIDERS
from apps.pii.admin import PersonalDataCheckMixin

from .models import Erasure, HtmlField, LegacyRedirect, OpeningHours, SiteConfig
from .modules import BFS_MODULES, MODULES
from .personal_data import PersonalData


def action_redirect(request, url):
    if request.headers.get("HX-Request") == "true" or getattr(request, "htmx", False):
        return HttpResponse(status=204, headers={"HX-Redirect": url})
    return HttpResponseRedirect(url)


class ContentAdmin(ModelAdmin):
    """Shared defaults for editors."""

    formfield_overrides = {HtmlField: {"widget": WysiwygWidget}}
    warn_unsaved_form = True
    list_filter_submit = True
    change_form_before_template = "admin/includes/publication_status_banner.html"

    def get_status_banner(self, obj):
        return None

    def changeform_view(self, request, object_id=None, form_url="", extra_context=None):
        extra_context = extra_context or {}
        if object_id:
            obj = self.get_object(request, object_id)
            if obj is not None:
                banner = self.get_status_banner(obj)
                if banner:
                    extra_context["status_banner"] = banner
        return super().changeform_view(request, object_id, form_url, extra_context)


class PersonalDataFilter(admin.SimpleListFilter):
    title = "Personendaten"
    parameter_name = "personendaten"

    def lookups(self, request, model_admin):
        return [("offen", "Frage offen"), ("yes", "Ja"), ("no", "Nein")]

    def queryset(self, request, queryset):
        value = self.value()
        return queryset.filter(personal_data="" if value == "offen" else value) if value else queryset


class PersonalDataAdmin(PersonalDataCheckMixin, ContentAdmin):
    """For models based on PersonalData. The date only shows when it is needed. "Nein" is checked by apps.pii."""

    conditional_fields = {"delete_on": "personal_data == 'yes'"}

    def formfield_for_choice_field(self, db_field, request, **kwargs):
        if db_field.name == "personal_data":
            kwargs["choices"] = [("", "Bitte wählen"), *PersonalData.Answer.choices]
        return super().formfield_for_choice_field(db_field, request, **kwargs)

    def get_list_filter(self, request):
        return [*super().get_list_filter(request), PersonalDataFilter]


class HoursInline(TabularInline):
    model = OpeningHours
    extra = 0

    def formfield_for_dbfield(self, db_field, request, **kwargs):
        """The names of the columns are no labels for a screen reader, so every field says its own."""
        field = super().formfield_for_dbfield(db_field, request, **kwargs)
        if field:
            field.widget.attrs["aria-label"] = field.label
        return field


class EmergencyMessageForm(BaseDialogForm):
    emergency_message = forms.CharField(
        label="Notfallmeldung",
        max_length=300,
        required=False,
        widget=UnfoldAdminTextareaWidget(attrs={"rows": 3}),
        help_text="Leer lassen, um die Meldung aufzuheben.",
    )

    def __init__(self, request, object_id=None, *args, **kwargs):
        super().__init__(request, object_id, *args, **kwargs)
        if not self.is_bound:
            self.fields["emergency_message"].initial = SiteConfig.load().emergency_message


class SiteConfigForm(forms.ModelForm):
    modules = forms.MultipleChoiceField(
        label="Module",
        required=False,
        choices=[(key, f"{name}: {text}") for key, (name, text) in MODULES.items()],
        widget=forms.CheckboxSelectMultiple,
    )

    embed_providers = forms.MultipleChoiceField(
        label="Videos und Karten von anderen Anbietern",
        required=False,
        choices=[(p.key, f"{p.name} ({p.owner})") for p in PROVIDERS.values()],
        widget=forms.CheckboxSelectMultiple,
        help_text="Abgewählt: Schon eingebettete Inhalte zeigen sofort nur noch den Link.",
    )

    class Meta:
        model = SiteConfig
        fields = ["modules", "embed_providers"]

    def clean(self):
        data = super().clean()
        if any(key in BFS_MODULES for key in data.get("modules") or []) and not data.get("bfs_number"):
            self.add_error("bfs_number", "Die Module brauchen die BFS-Nummer.")
        return data


@admin.register(SiteConfig)
class SiteConfigAdmin(ModelAdmin):
    form = SiteConfigForm
    inlines = [HoursInline]
    autocomplete_fields = ["building_department"]
    actions_detail = ["set_emergency_message"]
    fieldsets = [
        ("Notfallmeldung", {"classes": ["tab"], "fields": ["emergency_message"]}),
        (
            "Gemeinde & Kontakt",
            {
                "classes": ["tab"],
                "fields": ["name", "full_name", "tagline", "council_name", "address", "city", "phone", "email"],
            },
        ),
        ("Baugesuche", {"classes": ["tab"], "fields": ["objection_authority", "building_department"]}),
        ("Module", {"classes": ["tab"], "fields": ["modules", "bfs_number", "example_place"]}),
        ("Einbetten", {"classes": ["tab"], "fields": ["embed_providers"]}),
        (
            "Einstellungen",
            {
                "classes": ["tab"],
                "fields": [
                    "accent",
                    "portal_url",
                    "original_url",
                    "is_prototype",
                    "four_eyes_notices",
                    "upload_answer_days",
                ],
            },
        ),
    ]

    def changelist_view(self, request, extra_context=None):
        config = SiteConfig.objects.first()
        if config:
            return HttpResponseRedirect(reverse("admin:core_siteconfig_change", args=[config.pk]))
        return super().changelist_view(request, extra_context)

    def has_add_permission(self, request):
        return not SiteConfig.objects.exists()

    def has_delete_permission(self, request, obj=None):
        return False

    @action(
        description="Notfallmeldung ändern",
        icon="warning",
        variant=ActionVariant.WARNING,
        permissions=["change"],
        dialog={
            "title": "Notfallmeldung",
            "description": "Erscheint sofort zuoberst auf jeder Seite; leer lassen zum Aufheben.",
            "form_class": EmergencyMessageForm,
            "form_submit_text": "Speichern",
        },
    )
    def set_emergency_message(self, request, form, object_id):
        if request.method != "POST":
            return HttpResponseNotAllowed(["POST"])
        if not request.user.has_perm("core.change_siteconfig"):
            raise PermissionDenied
        config = SiteConfig.objects.filter(pk=object_id).first() or SiteConfig.load()
        text = form.cleaned_data["emergency_message"].strip()
        config.emergency_message = text
        config.save()
        if text:
            self.message_user(request, "Notfallmeldung gespeichert.", messages.SUCCESS)
        else:
            self.message_user(request, "Notfallmeldung aufgehoben.", messages.SUCCESS)
        return action_redirect(request, reverse("admin:core_siteconfig_change", args=[config.pk]))


@admin.register(Erasure)
class ErasureAdmin(ModelAdmin):
    list_display = ["kind", "object_id", "due_on", "erased_at"]
    list_filter = ["kind"]
    readonly_fields = ["kind", "object_id", "due_on", "erased_at"]
    actions = None

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def delete_queryset(self, request, queryset):
        raise PermissionDenied


@admin.register(LegacyRedirect)
class LegacyRedirectAdmin(ModelAdmin):
    list_display = ["old_path", "new_path"]
    search_fields = ["old_path", "new_path"]


admin.site.unregister(User)
admin.site.unregister(Group)


@admin.register(User)
class UserAdmin(DjangoUserAdmin, ModelAdmin):
    form = UserChangeForm
    add_form = UserCreationForm
    change_password_form = AdminPasswordChangeForm


@admin.register(Group)
class GroupAdmin(DjangoGroupAdmin, ModelAdmin):
    pass
