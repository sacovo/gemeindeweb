import time

from celery.schedules import crontab
from django.apps import AppConfig
from django.conf import settings
from django.core import checks


@checks.register()
def check_require_2fa(app_configs, **kwargs):
    if not settings.ADMIN_REQUIRE_2FA and not settings.DEBUG:
        return [
            checks.Error(
                "ADMIN_REQUIRE_2FA=0 is only allowed when DEBUG=1.",
                id="accounts.E001",
            )
        ]
    return []


class AccountsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.accounts"
    verbose_name = "Konten & Sicherheit"
    content_loader = "apps.accounts.loading.load_roles"
    beat_schedule = {
        "purge-login-logs": {
            "task": "apps.accounts.tasks.purge_old_login_logs",
            "schedule": crontab(minute=15, hour=3),
        },
    }
    roles = [
        {
            "slug": "redaktion",
            "position": 10,
            "name": "Redaktion",
            "description": (
                "Bearbeitet Neuigkeiten, Veranstaltungen, Dienstleistungen und Formulare, schreibt Seiten im Entwurf."
            ),
        },
        {
            "slug": "kanzlei",
            "position": 20,
            "name": "Kanzlei",
            "description": (
                "Verwaltet amtliche Mitteilungen, Ratsgeschäfte sowie die Veröffentlichung "
                "von Mitteilungen, Seiten und Ausgaben."
            ),
        },
        {
            "slug": "administration",
            "position": 80,
            "name": "Administration",
            "description": "Verwaltet Benutzer, Rollen, Seiteneinstellungen sowie Sicherheits- und Löschprotokoll.",
        },
    ]
    role_permissions = {
        "administration": [
            "auth.view_user",
            "auth.add_user",
            "auth.change_user",
            "auth.delete_user",
            "auth.view_group",
            "accounts.assign_roles",
            "accounts.view_securityevent",
        ],
    }

    def ready(self):
        from django.contrib import admin
        from django.contrib.auth import get_user_model
        from django.contrib.auth.signals import user_logged_in
        from django.db.models.signals import post_save, pre_save

        from .forms import RateLimitedAdminAuthenticationForm
        from .middleware import LOGIN_AT_SESSION_KEY
        from .models import AccountSecurity, SecurityEvent
        from .services import invalidate_user_sessions

        admin.site.login_form = RateLimitedAdminAuthenticationForm

        def _sync_session_epoch(sender, request, user, **kwargs):
            if request is None or not user.is_authenticated:
                return
            security = AccountSecurity.for_user(user)
            request.session["accounts_epoch"] = security.session_epoch
            request.session[LOGIN_AT_SESSION_KEY] = time.time()

        user_logged_in.connect(_sync_session_epoch, dispatch_uid="accounts_sync_session_epoch")

        User = get_user_model()

        def _remember_password_hash(sender, instance, **kwargs):
            if instance.pk:
                instance._old_password_hash = (
                    User.objects.filter(pk=instance.pk).values_list("password", flat=True).first()
                )
            else:
                instance._old_password_hash = None

        def _handle_password_change(sender, instance, created, **kwargs):
            if created:
                return
            old_hash = getattr(instance, "_old_password_hash", None)
            if old_hash is None or old_hash == instance.password:
                return
            if getattr(instance, "_skip_password_epoch_bump", False):
                return
            invalidate_user_sessions(instance)
            SecurityEvent.objects.create(
                user=instance,
                actor=None,
                kind=SecurityEvent.Kind.PASSWORD_CHANGED,
                detail="Passwort geändert; andere Sitzungen beendet.",
            )

        pre_save.connect(_remember_password_hash, sender=User, dispatch_uid="accounts_remember_pw")
        post_save.connect(_handle_password_change, sender=User, dispatch_uid="accounts_handle_pw")
