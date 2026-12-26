from django.contrib import admin, messages
from django.contrib.auth import get_user_model
from django.contrib.auth.admin import GroupAdmin as DjangoGroupAdmin
from django.contrib.auth.admin import UserAdmin as DjangoUserAdmin
from django.contrib.auth.models import Group
from django.core.exceptions import PermissionDenied
from django.db.models import Exists, OuterRef
from django.http import HttpResponseNotAllowed
from django.shortcuts import get_object_or_404
from django.urls import reverse
from django_otp.plugins.otp_totp.models import TOTPDevice
from unfold.admin import ModelAdmin
from unfold.decorators import action, display
from unfold.enums import ActionVariant
from unfold.forms import AdminPasswordChangeForm, BaseDialogForm

from apps.core.admin import action_redirect

from .forms import SafeGroupForm, SafeUserChangeForm, SafeUserCreationForm
from .models import RoleMeta, SecurityEvent
from .roles import ROLE_DESCRIPTIONS
from .services import (
    invalidate_user_sessions,
    is_last_active_superuser,
    reset_user_2fa,
    user_can_manage_target,
    would_remove_last_active_superuser,
)

User = get_user_model()


class TwoFactorFilter(admin.SimpleListFilter):
    title = "Zweiter Faktor"
    parameter_name = "two_factor"

    def lookups(self, request, model_admin):
        return [("yes", "Aktiv"), ("no", "Ausstehend")]

    def queryset(self, request, queryset):
        if self.value() == "yes":
            return queryset.filter(_has_2fa=True)
        if self.value() == "no":
            return queryset.filter(_has_2fa=False)
        return queryset


class Reset2FAForm(BaseDialogForm):
    form_before_template = "accounts/reset_2fa_dialog_before.html"

    def get_before_template_context(self, request, object_id=None):
        return {"target_user": User.objects.filter(pk=object_id).first()}


if User in admin.site._registry:
    admin.site.unregister(User)
if Group in admin.site._registry:
    admin.site.unregister(Group)


@admin.register(User)
class UserAdmin(DjangoUserAdmin, ModelAdmin):
    form = SafeUserChangeForm
    add_form = SafeUserCreationForm
    change_password_form = AdminPasswordChangeForm
    list_display = ["person_display", "roles_display", "two_factor_badge", "last_login", "is_active"]
    list_filter = ["groups", TwoFactorFilter, "is_active", "is_superuser"]
    search_fields = ["username", "first_name", "last_name", "email"]
    actions_detail = ["reset_2fa"]

    add_fieldsets = (
        (
            None,
            {
                "classes": ["wide"],
                "fields": ["username", "email", "first_name", "last_name", "password1", "password2"],
            },
        ),
        ("Rollen", {"fields": ["groups"]}),
        ("Zugang", {"fields": ["is_active", "is_staff"]}),
    )

    def get_queryset(self, request):
        return (
            super()
            .get_queryset(request)
            .prefetch_related("groups")
            .annotate(_has_2fa=Exists(TOTPDevice.objects.filter(user=OuterRef("pk"), confirmed=True)))
        )

    @display(description="Person", ordering="username")
    def person_display(self, obj):
        full = obj.get_full_name()
        return f"{obj.username} ({full})" if full else obj.username

    @display(description="Rolle")
    def roles_display(self, obj):
        if obj.is_superuser:
            roles = [g.name for g in obj.groups.all()]
            return ", ".join(["Superuser", *roles]) if roles else "Superuser"
        names = [g.name for g in obj.groups.all()]
        return ", ".join(names) if names else "-"

    @display(
        description="Zweiter Faktor",
        ordering="_has_2fa",
        label={"Aktiv": "success", "Ausstehend": "warning"},
    )
    def two_factor_badge(self, obj):
        return "Aktiv" if getattr(obj, "_has_2fa", False) else "Ausstehend"

    def get_fieldsets(self, request, obj=None):
        if obj is None:
            return self.add_fieldsets
        fieldsets = [
            (None, {"fields": ["username", "password"]}),
            ("Person", {"fields": ["first_name", "last_name", "email"]}),
            ("Rollen", {"fields": ["groups"]}),
        ]
        if request.user.is_superuser:
            fieldsets.append(("Zugang", {"fields": ["is_active", "is_staff", "is_superuser"]}))
            fieldsets.append(("Einzelrechte", {"classes": ["collapse"], "fields": ["user_permissions"]}))
        else:
            fieldsets.append(("Zugang", {"fields": ["is_active", "is_staff"]}))
        fieldsets.append(("Daten", {"fields": ["last_login", "date_joined"]}))
        return fieldsets

    def get_form(self, request, obj=None, **kwargs):
        base_form = super().get_form(request, obj, **kwargs)

        class ActorBoundForm(base_form):
            def __init__(self, *args, **kw):
                kw["actor"] = request.user
                super().__init__(*args, **kw)

        return ActorBoundForm

    def save_related(self, request, form, formsets, change):
        before = set(form.instance.groups.values_list("name", flat=True)) if change else set()
        super().save_related(request, form, formsets, change)
        after = set(form.instance.groups.values_list("name", flat=True))
        if before != after:
            SecurityEvent.objects.create(
                user=form.instance,
                actor=request.user,
                kind=SecurityEvent.Kind.ROLES_CHANGED,
                detail=f"Rollen: {', '.join(sorted(after)) or 'keine'}."[:240],
            )

    def has_view_permission(self, request, obj=None):
        if not super().has_view_permission(request, obj):
            return False
        if obj is not None and obj.is_superuser and not request.user.is_superuser:
            return False
        return True

    def has_change_permission(self, request, obj=None):
        if not super().has_change_permission(request, obj):
            return False
        if obj is None:
            return True
        return user_can_manage_target(request.user, obj)

    def has_delete_permission(self, request, obj=None):
        if not super().has_delete_permission(request, obj):
            return False
        if obj is None:
            return True
        return user_can_manage_target(request.user, obj) and not is_last_active_superuser(obj)

    def delete_queryset(self, request, queryset):
        if would_remove_last_active_superuser(queryset):
            messages.error(request, "Der letzte aktive Superuser darf nicht gelöscht werden.")
            return
        for obj in queryset:
            if not user_can_manage_target(request.user, obj):
                raise PermissionDenied
        super().delete_queryset(request, queryset)

    def user_change_password(self, request, id, form_url=""):
        target = self.get_object(request, id)
        if target is not None and not self.has_change_permission(request, target):
            raise PermissionDenied
        old_hash = target.password if target is not None else None
        response = super().user_change_password(request, id, form_url)
        if target is not None:
            target.refresh_from_db(fields=["password"])
            if target.password != old_hash:
                keep_key = request.session.session_key if target.pk == request.user.pk else None
                new_epoch = invalidate_user_sessions(target, keep_session_key=keep_key)
                if keep_key:
                    request.session["accounts_epoch"] = new_epoch
        return response

    def has_reset_2fa_permission(self, request, obj=None):
        if not request.user.has_perm("auth.change_user"):
            return False
        if obj is None:
            return True
        target = obj if isinstance(obj, User) else User.objects.filter(pk=obj).first()
        if target is None or target.pk == request.user.pk:
            return False
        return user_can_manage_target(request.user, target)

    def get_actions_detail(self, request, object_id):
        actions = super().get_actions_detail(request, object_id)
        if not object_id:
            return []
        target = User.objects.filter(pk=object_id).first()
        if target is None or target.pk == request.user.pk:
            return []
        if not user_can_manage_target(request.user, target):
            return []
        return actions

    @action(
        description="Zweiten Faktor zurücksetzen",
        icon="lock_reset",
        variant=ActionVariant.WARNING,
        permissions=["reset_2fa"],
        dialog={
            "title": "Zweiten Faktor zurücksetzen",
            "description": "Die Person muss bei der nächsten Anmeldung einen neuen Faktor einrichten.",
            "form_class": Reset2FAForm,
            "form_submit_text": "Zurücksetzen",
        },
    )
    def reset_2fa(self, request, form, object_id):
        if request.method != "POST":
            return HttpResponseNotAllowed(["POST"])
        target = get_object_or_404(User, pk=object_id)
        if not self.has_reset_2fa_permission(request, target):
            raise PermissionDenied
        reset_user_2fa(target, actor=request.user)
        self.message_user(
            request,
            f"Zweiter Faktor für «{target.username}» wurde zurückgesetzt.",
            messages.SUCCESS,
        )
        return action_redirect(request, reverse("admin:auth_user_change", args=[target.pk]))


@admin.register(Group)
class GroupAdmin(DjangoGroupAdmin, ModelAdmin):
    form = SafeGroupForm
    list_display = ["name", "role_description", "member_count"]

    def get_queryset(self, request):
        return super().get_queryset(request).select_related("role_meta").prefetch_related("user_set", "permissions")

    def get_form(self, request, obj=None, **kwargs):
        base_form = super().get_form(request, obj, **kwargs)

        class ActorBoundGroupForm(base_form):
            def __init__(self, *args, **kw):
                kw["actor"] = request.user
                super().__init__(*args, **kw)

        return ActorBoundGroupForm

    # What a role may do is decided by a superuser. Giving roles to people is another matter, see UserAdmin.
    def has_add_permission(self, request):
        return request.user.is_superuser

    def has_change_permission(self, request, obj=None):
        return request.user.is_superuser

    def has_delete_permission(self, request, obj=None):
        return request.user.is_superuser

    @display(description="Beschreibung")
    def role_description(self, obj):
        meta = RoleMeta.objects.filter(group=obj).first()
        if meta and meta.description:
            return meta.description
        return ROLE_DESCRIPTIONS.get(obj.name, "-")

    @display(description="Personen")
    def member_count(self, obj):
        return obj.user_set.count()


@admin.register(SecurityEvent)
class SecurityEventAdmin(ModelAdmin):
    list_display = ["created_at", "user_display", "kind", "actor_display", "detail"]
    list_filter = ["kind"]
    search_fields = ["user__username", "actor__username", "detail"]
    readonly_fields = ["created_at", "user_display", "kind", "actor_display", "detail"]

    @display(description="Person", ordering="user__username")
    def user_display(self, obj):
        return obj.user.username if obj.user_id and obj.user else "–"

    @display(description="Ausgelöst von", ordering="actor__username")
    def actor_display(self, obj):
        return obj.actor.username if obj.actor_id and obj.actor else "–"

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
