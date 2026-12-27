from django import forms
from django.contrib.admin.forms import AdminAuthenticationForm
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from unfold.forms import UnfoldAdminPasswordWidget, UserChangeForm, UserCreationForm
from unfold.widgets import UnfoldAdminTextInputWidget

from .models import RoleMeta, SecurityEvent
from .ratelimit import clear_failures, client_ip, is_rate_limited, record_failure
from .roles import ROLE_DESCRIPTIONS
from .services import (
    assignable_groups,
    effective_permissions,
    get_confirmed_totp_device,
    is_last_active_superuser,
    verify_totp_code,
)

IMMUTABLE_ERASURE_CODENAMES = ("add_erasure", "change_erasure", "delete_erasure")


def _exclude_immutable_erasure_perms(queryset):
    return queryset.exclude(content_type__app_label="core", codename__in=IMMUTABLE_ERASURE_CODENAMES)


def _has_immutable_erasure_perm(perms):
    return any(p.content_type.app_label == "core" and p.codename in IMMUTABLE_ERASURE_CODENAMES for p in perms)


class RateLimitedAdminAuthenticationForm(AdminAuthenticationForm):
    """Rate-limit password checks per account and per IP with neutral errors."""

    error_messages = {
        "invalid_login": "Benutzername oder Passwort ist ungültig.",
        "inactive": "Benutzername oder Passwort ist ungültig.",
        "rate_limited": "Zu viele Fehlversuche. Bitte warten Sie einige Minuten.",
    }

    def clean(self):
        username = (self.cleaned_data.get("username") or "").strip()
        ip = client_ip(self.request) if self.request else ""
        if is_rate_limited("login", ip, username):
            raise ValidationError(self.error_messages["rate_limited"], code="rate_limited")
        try:
            cleaned = super().clean()
        except ValidationError:
            record_failure("login", ip, username)
            SecurityEvent.objects.create(
                user=None,
                actor=None,
                kind=SecurityEvent.Kind.LOGIN_FAILED,
                detail="Anmeldung fehlgeschlagen.",
            )
            raise ValidationError(self.error_messages["invalid_login"], code="invalid_login") from None
        clear_failures("login", ip, username)
        return cleaned


class TOTPCodeForm(forms.Form):
    code = forms.CharField(
        label="Bestätigungscode",
        max_length=16,
        widget=UnfoldAdminTextInputWidget(
            attrs={
                "autocomplete": "one-time-code",
                "inputmode": "numeric",
                "placeholder": "123456",
            }
        ),
        help_text="6-stelliger Code aus Ihrer Authenticator-App.",
    )


class VerifyCodeForm(forms.Form):
    code = forms.CharField(
        label="Code",
        max_length=32,
        widget=UnfoldAdminTextInputWidget(
            attrs={
                "autocomplete": "one-time-code",
                "placeholder": "123456 oder XXXX-XXXX",
            }
        ),
        help_text="Code aus der App oder ein unbenutzter Wiederherstellungscode.",
    )


class ReauthForm(forms.Form):
    password = forms.CharField(
        label="Aktuelles Passwort",
        strip=False,
        widget=UnfoldAdminPasswordWidget(attrs={"autocomplete": "current-password"}),
    )
    code = forms.CharField(
        label="Aktueller Code",
        max_length=16,
        widget=UnfoldAdminTextInputWidget(
            attrs={
                "autocomplete": "one-time-code",
                "inputmode": "numeric",
                "placeholder": "123456",
            }
        ),
        help_text="Code aus Ihrer aktuellen Authenticator-App.",
    )

    def __init__(self, user, request, *args, **kwargs):
        self.user = user
        self.request = request
        super().__init__(*args, **kwargs)

    def clean(self):
        cleaned = super().clean()
        ip = client_ip(self.request)
        if is_rate_limited("reauth", ip, self.user.username):
            raise ValidationError("Zu viele Fehlversuche. Bitte warten Sie einige Minuten.")
        password = cleaned.get("password") or ""
        code = cleaned.get("code") or ""
        if not password or not code:
            return cleaned
        device = get_confirmed_totp_device(self.user)
        if not self.user.check_password(password) or not verify_totp_code(device, code):
            record_failure("reauth", ip, self.user.username)
            SecurityEvent.objects.create(
                user=self.user,
                actor=self.user,
                kind=SecurityEvent.Kind.LOGIN_FAILED,
                detail="Bestätigung fehlgeschlagen.",
            )
            raise ValidationError("Passwort oder Code ist ungültig.")
        clear_failures("reauth", ip, self.user.username)
        return cleaned


class RoleCheckboxSelectMultiple(forms.CheckboxSelectMultiple):
    template_name = "accounts/widgets/role_checkbox_select.html"

    def __init__(self, attrs=None, descriptions=None):
        super().__init__(attrs)
        self.descriptions = descriptions or {}

    def create_option(self, name, value, label, selected, index, subindex=None, attrs=None):
        option = super().create_option(name, value, label, selected, index, subindex=subindex, attrs=attrs)
        option["description"] = self.descriptions.get(str(label), "")
        return option


def _role_descriptions():
    descriptions = dict(ROLE_DESCRIPTIONS)
    for meta in RoleMeta.objects.select_related("group"):
        if meta.description:
            descriptions[meta.group.name] = meta.description
    return descriptions


class _RoleFormMixin:
    def _configure_roles(self, actor):
        self.actor = actor
        if "groups" in self.fields:
            groups_field = self.fields["groups"]
            groups_field.queryset = assignable_groups(actor, self.instance if self.instance.pk else None)
            groups_field.widget = RoleCheckboxSelectMultiple(descriptions=_role_descriptions())
            groups_field.widget.choices = groups_field.choices
            groups_field.help_text = "Wählen Sie eine oder mehrere Rollen."
        if actor is not None and not actor.is_superuser:
            self.fields.pop("user_permissions", None)
            self.fields.pop("is_superuser", None)

    def clean_groups(self):
        """The field only offers what the person may assign. Roles beyond that stay as they are."""
        groups = self.cleaned_data.get("groups")
        if groups is None or self.actor is None or self.actor.is_superuser or not self.instance.pk:
            return groups
        offered = self.fields["groups"].queryset
        kept = self.instance.groups.exclude(pk__in=offered.values("pk"))
        return Group.objects.filter(pk__in=[*(g.pk for g in groups), *kept.values_list("pk", flat=True)])

    def clean(self):
        cleaned = super().clean()
        if self.actor is not None and not self.actor.is_superuser:
            if self.instance.pk and self.instance.is_superuser:
                raise ValidationError("Nur Superuser dürfen Superuser-Konten ändern.")
        if self.instance.pk and is_last_active_superuser(self.instance):
            new_active = cleaned.get("is_active", self.instance.is_active)
            new_super = cleaned.get("is_superuser", self.instance.is_superuser)
            if not new_active or not new_super:
                raise ValidationError("Der letzte aktive Superuser darf nicht deaktiviert oder herabgestuft werden.")
        return cleaned


class SafeUserChangeForm(_RoleFormMixin, UserChangeForm):
    def __init__(self, *args, actor=None, **kwargs):
        super().__init__(*args, **kwargs)
        self._configure_roles(actor)
        if "user_permissions" in self.fields:
            self.fields["user_permissions"].queryset = _exclude_immutable_erasure_perms(
                self.fields["user_permissions"].queryset
            )

    def clean_user_permissions(self):
        perms = self.cleaned_data.get("user_permissions")
        if perms is not None and _has_immutable_erasure_perm(perms):
            raise ValidationError("Das Löschprotokoll kann nicht zum Bearbeiten oder Löschen freigegeben werden.")
        return perms


class SafeUserCreationForm(_RoleFormMixin, UserCreationForm):
    def __init__(self, *args, actor=None, **kwargs):
        super().__init__(*args, **kwargs)
        self._configure_roles(actor)
        # Without it the login only says "wrong password", and accounts are for staff only anyway.
        self.fields["is_staff"].initial = True

    class Meta(UserCreationForm.Meta):
        model = get_user_model()
        fields = ("username", "email", "first_name", "last_name", "is_staff", "is_active", "groups")


class SafeGroupForm(forms.ModelForm):
    class Meta:
        model = Group
        fields = ("name", "permissions")

    def __init__(self, *args, actor=None, **kwargs):
        self.actor = actor
        super().__init__(*args, **kwargs)
        if "permissions" in self.fields:
            qs = _exclude_immutable_erasure_perms(self.fields["permissions"].queryset)
            if actor is not None and not actor.is_superuser:
                qs = qs.filter(pk__in=effective_permissions(actor))
            self.fields["permissions"].queryset = qs

    def clean_permissions(self):
        perms = self.cleaned_data.get("permissions")
        if perms is None:
            return perms
        if _has_immutable_erasure_perm(perms):
            raise ValidationError("Das Löschprotokoll kann nicht zum Bearbeiten oder Löschen freigegeben werden.")
        if self.actor is None or self.actor.is_superuser:
            return perms
        actor_perms = effective_permissions(self.actor)
        for perm in perms:
            if perm.pk not in actor_perms:
                raise ValidationError("Sie dürfen keine Rechte vergeben, die Sie selbst nicht besitzen.")
        return perms
