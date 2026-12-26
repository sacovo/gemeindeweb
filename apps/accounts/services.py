import base64
import secrets

import segno
from django.contrib.admin.models import CHANGE, LogEntry
from django.contrib.auth import get_user_model
from django.contrib.auth.hashers import check_password, make_password
from django.contrib.auth.models import Group, Permission
from django.contrib.contenttypes.models import ContentType
from django.contrib.sessions.models import Session
from django.db import transaction
from django.db.models import F, Q
from django.utils import timezone
from django_otp.plugins.otp_totp.models import TOTPDevice

from .models import AccountSecurity, RecoveryCode, SecurityEvent

RECOVERY_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def normalize_code(raw):
    return "".join(ch for ch in (raw or "") if ch.isalnum()).upper()


def _random_recovery_code():
    chars = "".join(secrets.choice(RECOVERY_ALPHABET) for _ in range(8))
    return f"{chars[:4]}-{chars[4:]}"


@transaction.atomic
def generate_recovery_codes(user, count=10):
    """Replace all recovery codes with fresh hashed ones and return plaintext once."""
    RecoveryCode.objects.filter(user=user).delete()
    plaintext = [_random_recovery_code() for _ in range(count)]
    RecoveryCode.objects.bulk_create(
        [RecoveryCode(user=user, code_hash=make_password(normalize_code(code))) for code in plaintext]
    )
    return plaintext


@transaction.atomic
def verify_recovery_code(user, raw_code):
    normalized = normalize_code(raw_code)
    if len(normalized) < 8:
        return False
    codes = RecoveryCode.objects.select_for_update().filter(user=user, used_at__isnull=True)
    for rc in codes:
        if check_password(normalized, rc.code_hash):
            rc.used_at = timezone.now()
            rc.save(update_fields=["used_at"])
            return True
    return False


def remaining_recovery_codes_count(user):
    return RecoveryCode.objects.filter(user=user, used_at__isnull=True).count()


def get_confirmed_totp_device(user):
    if not user or not user.is_authenticated:
        return None
    return TOTPDevice.objects.filter(user=user, confirmed=True).order_by("pk").first()


def get_or_create_unconfirmed_totp(user, name="Authenticator"):
    device = TOTPDevice.objects.filter(user=user, confirmed=False).order_by("-pk").first()
    if device is None:
        device = TOTPDevice.objects.create(user=user, name=name, confirmed=False)
    return device


def verify_totp_code(device, raw_code):
    if device is None or device.pk is None:
        return False
    token = "".join(ch for ch in (raw_code or "") if ch.isdigit())
    if len(token) != device.digits:
        return False
    with transaction.atomic():
        locked = TOTPDevice.objects.select_for_update().filter(pk=device.pk).first()
        if locked is None:
            return False
        verified = bool(locked.verify_token(token))
    if verified:
        device.refresh_from_db(fields=["last_t", "drift"])
    return verified


def render_qr_svg(device):
    return segno.make(device.config_url).svg_inline(scale=5, border=2, dark="#1c1b19", light="#ffffff")


def format_secret_key(device):
    b32 = base64.b32encode(device.bin_key).decode("ascii").rstrip("=")
    return " ".join(b32[i : i + 4] for i in range(0, len(b32), 4))


def invalidate_user_sessions(user, keep_session_key=None):
    """Bump the user's session epoch and delete every other active session."""
    security = AccountSecurity.for_user(user)
    AccountSecurity.objects.filter(pk=security.pk).update(session_epoch=F("session_epoch") + 1)
    security.refresh_from_db(fields=["session_epoch"])

    user_id = str(user.pk)
    for session in Session.objects.filter(expire_date__gt=timezone.now()).iterator():
        if keep_session_key and session.session_key == keep_session_key:
            continue
        data = session.get_decoded()
        if str(data.get("_auth_user_id")) == user_id:
            session.delete()
    return security.session_epoch


@transaction.atomic
def reset_user_2fa(target_user, actor=None):
    """Remove all 2FA devices/recovery codes, end all sessions, and record an audit notice."""
    TOTPDevice.objects.filter(user=target_user).delete()
    RecoveryCode.objects.filter(user=target_user).delete()
    security = AccountSecurity.for_user(target_user)
    security.reset_notice_at = timezone.now()
    security.reset_by = actor if actor and actor.is_authenticated else None
    security.save(update_fields=["reset_notice_at", "reset_by"])
    invalidate_user_sessions(target_user)

    detail = "Zweiter Faktor zurückgesetzt; alle Sitzungen beendet."
    SecurityEvent.objects.create(
        user=target_user,
        actor=actor if actor and actor.is_authenticated else None,
        kind=SecurityEvent.Kind.RESET,
        detail=detail,
    )
    if actor and actor.is_authenticated:
        ct = ContentType.objects.get_for_model(target_user.__class__)
        LogEntry.objects.create(
            user_id=actor.pk,
            content_type_id=ct.pk,
            object_id=str(target_user.pk),
            object_repr=str(target_user),
            action_flag=CHANGE,
            change_message=detail,
        )


def effective_permissions(user):
    """Return None for superusers (unrestricted), else set of effective Permission PKs."""
    if user.is_superuser:
        return None
    return set(Permission.objects.filter(Q(user=user) | Q(group__user=user)).values_list("pk", flat=True))


def group_permission_ids(group):
    return set(group.permissions.values_list("pk", flat=True))


def assignable_groups(actor, target=None):
    """Nobody passes on more than they hold. The one exception: who may assign roles can give our preset
    roles to other people, never to themselves. Otherwise only a superuser could add a clerk."""
    groups = Group.objects.order_by("name")
    if actor is None or actor.is_superuser:
        return groups
    held = effective_permissions(actor)
    allowed = {g.pk for g in groups.prefetch_related("permissions") if {p.pk for p in g.permissions.all()} <= held}
    is_self = target is not None and target.pk == actor.pk
    if actor.has_perm("accounts.assign_roles") and not is_self:
        allowed |= set(groups.filter(role_meta__isnull=False).values_list("pk", flat=True))
    return groups.filter(pk__in=allowed)


def user_can_manage_target(actor, target):
    if actor.is_superuser:
        return True
    if target.is_superuser:
        return False
    if target.pk == actor.pk:
        return True
    single = set(target.user_permissions.values_list("pk", flat=True))
    foreign = target.groups.exclude(pk__in=assignable_groups(actor, target).values("pk"))
    return single <= effective_permissions(actor) and not foreign.exists()


def is_last_active_superuser(user):
    if not user or not user.is_superuser or not user.is_active:
        return False
    User = get_user_model()
    return not User.objects.filter(is_superuser=True, is_active=True).exclude(pk=user.pk).exists()


def would_remove_last_active_superuser(queryset):
    User = get_user_model()
    remaining = User.objects.filter(is_superuser=True, is_active=True).exclude(
        pk__in=queryset.values_list("pk", flat=True)
    )
    return not remaining.exists()
