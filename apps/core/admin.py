from django.contrib import admin
from django.contrib.auth.admin import GroupAdmin as DjangoGroupAdmin
from django.contrib.auth.admin import UserAdmin as DjangoUserAdmin
from django.contrib.auth.models import Group, User
from unfold.admin import ModelAdmin, TabularInline
from unfold.contrib.forms.widgets import WysiwygWidget
from unfold.forms import AdminPasswordChangeForm, UserChangeForm, UserCreationForm

from .models import HtmlField, LegacyRedirect, OpeningHours, SiteConfig


class ContentAdmin(ModelAdmin):
    """Shared defaults for editors."""

    formfield_overrides = {HtmlField: {"widget": WysiwygWidget}}
    warn_unsaved_form = True
    list_filter_submit = True


class HoursInline(TabularInline):
    model = OpeningHours
    extra = 0


@admin.register(SiteConfig)
class SiteConfigAdmin(ModelAdmin):
    inlines = [HoursInline]
    autocomplete_fields = ["building_department"]
    fieldsets = [
        (None, {"fields": ["name", "full_name", "tagline", "accent", "council_name"]}),
        ("Kontakt", {"fields": ["address", "city", "phone", "email"]}),
        ("Baugesuche", {"fields": ["objection_authority", "building_department"]}),
        ("Links", {"fields": ["portal_url", "original_url"]}),
        ("Betrieb", {"fields": ["emergency_message", "is_prototype"]}),
    ]

    def has_add_permission(self, request):
        return not SiteConfig.objects.exists()

    def has_delete_permission(self, request, obj=None):
        return False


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
