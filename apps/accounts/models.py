from django.conf import settings
from django.contrib.auth.models import Group
from django.db import models


class AccountSecurity(models.Model):
    """Per-user session epoch and pending reset notice."""

    user = models.OneToOneField(settings.AUTH_USER_MODEL, models.CASCADE, related_name="security")
    session_epoch = models.PositiveIntegerField(default=1)
    reset_notice_at = models.DateTimeField(null=True, blank=True)
    reset_by = models.ForeignKey(settings.AUTH_USER_MODEL, models.SET_NULL, null=True, blank=True, related_name="+")

    class Meta:
        verbose_name = "Kontosicherheit"
        verbose_name_plural = "Kontosicherheit"

    def __str__(self):
        return f"Sicherheit für {self.user}"

    @classmethod
    def for_user(cls, user):
        obj, _ = cls.objects.get_or_create(user=user)
        return obj


class RecoveryCode(models.Model):
    """One-time recovery code stored only as a password hash."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, models.CASCADE, related_name="recovery_codes")
    code_hash = models.CharField(max_length=256)
    created_at = models.DateTimeField(auto_now_add=True)
    used_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["pk"]
        verbose_name = "Wiederherstellungscode"
        verbose_name_plural = "Wiederherstellungscodes"

    def __str__(self):
        state = "verwendet" if self.used_at else "offen"
        return f"Code für {self.user} ({state})"


class SecurityEvent(models.Model):
    """Audit trail for second-factor and password events."""

    class Kind(models.TextChoices):
        LOGIN_OK = "login_ok", "Anmeldung"
        LOGIN_FAILED = "login_failed", "Fehlgeschlagene Anmeldung"
        ENROLLED = "2fa_enrolled", "Zweiter Faktor eingerichtet"
        CHANGED = "2fa_changed", "Gerät gewechselt"
        RECOVERY_REGEN = "recovery_regenerated", "Wiederherstellungscodes erneuert"
        RESET = "2fa_reset", "Zweiter Faktor zurückgesetzt"
        PASSWORD_CHANGED = "password_changed", "Passwort geändert"
        ROLES_CHANGED = "roles_changed", "Rollen geändert"

    LOGIN_KINDS = (Kind.LOGIN_OK, Kind.LOGIN_FAILED)

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        models.SET_NULL,
        null=True,
        blank=True,
        related_name="security_events",
        verbose_name="Person",
    )
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name="Ausgelöst von",
    )
    kind = models.CharField("Ereignis", max_length=32, choices=Kind)
    detail = models.CharField("Hinweis", max_length=240, blank=True)
    created_at = models.DateTimeField("Zeitpunkt", auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-pk"]
        verbose_name = "Sicherheitsereignis"
        verbose_name_plural = "Sicherheitsereignisse"

    def __str__(self):
        name = self.user.username if self.user_id and self.user else "–"
        return f"{self.get_kind_display()} ({name})"


class RoleMeta(models.Model):
    """Description and sync state for preset role groups."""

    group = models.OneToOneField(Group, models.CASCADE, related_name="role_meta")
    slug = models.SlugField(max_length=60, unique=True)
    description = models.CharField("Beschreibung", max_length=240)
    synced_permissions = models.JSONField(default=list, blank=True)

    class Meta:
        ordering = ["group__name"]
        verbose_name = "Rollenbeschreibung"
        verbose_name_plural = "Rollenbeschreibungen"
        permissions = [("assign_roles", "Darf anderen Personen Rollen geben")]

    def __str__(self):
        return self.group.name
