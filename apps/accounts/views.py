import time

from django.contrib import admin, messages
from django.contrib.auth.views import PasswordChangeView
from django.contrib.sessions.models import Session
from django.db import transaction
from django.http import HttpResponseRedirect
from django.shortcuts import redirect, render
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.cache import never_cache
from django_otp import login as otp_login
from django_otp.plugins.otp_totp.models import TOTPDevice
from unfold.forms import AdminOwnPasswordChangeForm

from .forms import ReauthForm, TOTPCodeForm, VerifyCodeForm
from .middleware import RECOVERY_CREATED_AT_KEY, RECOVERY_SESSION_KEY, purge_expired_recovery_codes
from .models import AccountSecurity, SecurityEvent
from .ratelimit import clear_failures, client_ip, is_rate_limited, record_failure
from .roles import ROLE_DESCRIPTIONS
from .services import (
    format_secret_key,
    generate_recovery_codes,
    get_confirmed_totp_device,
    get_or_create_unconfirmed_totp,
    invalidate_user_sessions,
    remaining_recovery_codes_count,
    render_qr_svg,
    verify_recovery_code,
    verify_totp_code,
)

REAUTH_SESSION_KEY = "accounts_reauth_at"
REAUTH_MAX_AGE = 300


def _safe_next_url(request, raw_next):
    if raw_next and url_has_allowed_host_and_scheme(
        raw_next, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        if raw_next.startswith("/") and not raw_next.startswith("//"):
            return raw_next
    return reverse("admin:index")


def _require_staff(request):
    if not request.user.is_authenticated or not request.user.is_staff:
        return HttpResponseRedirect(f"{reverse('admin:login')}?next={request.get_full_path()}")
    return None


def _base_context(request, title):
    return {
        **admin.site.each_context(request),
        "title": title,
    }


def _has_fresh_reauth(request):
    ts = request.session.get(REAUTH_SESSION_KEY)
    return isinstance(ts, (int, float)) and (time.time() - ts) <= REAUTH_MAX_AGE


@never_cache
def setup_2fa(request):
    guard = _require_staff(request)
    if guard:
        return guard
    user = request.user
    if get_confirmed_totp_device(user):
        return redirect("accounts_2fa_verify")

    security = AccountSecurity.for_user(user)
    device = get_or_create_unconfirmed_totp(user)
    next_url = _safe_next_url(request, request.GET.get("next") or request.POST.get("next"))
    form = TOTPCodeForm(request.POST or None)
    ip = client_ip(request)

    if request.method == "POST" and form.is_valid():
        if is_rate_limited("otp", ip, user.username):
            form.add_error(None, "Zu viele Fehlversuche. Bitte warten Sie einige Minuten.")
        elif verify_totp_code(device, form.cleaned_data["code"]):
            clear_failures("otp", ip, user.username)
            with transaction.atomic():
                device.confirmed = True
                device.save(update_fields=["confirmed"])
                otp_login(request, device)
                codes = generate_recovery_codes(user)
                security.reset_notice_at = None
                security.reset_by = None
                security.save(update_fields=["reset_notice_at", "reset_by"])
                SecurityEvent.objects.create(
                    user=user,
                    actor=user,
                    kind=SecurityEvent.Kind.ENROLLED,
                    detail="Erstes Gerät eingerichtet.",
                )
            request.session[RECOVERY_SESSION_KEY] = codes
            request.session[RECOVERY_CREATED_AT_KEY] = time.time()
            request.session["accounts_recovery_next"] = next_url
            request.session["accounts_epoch"] = security.session_epoch
            return redirect("accounts_2fa_recovery")
        else:
            record_failure("otp", ip, user.username)
            SecurityEvent.objects.create(
                user=user,
                actor=user,
                kind=SecurityEvent.Kind.LOGIN_FAILED,
                detail="Zweiter Faktor fehlgeschlagen.",
            )
            form.add_error("code", "Der Code ist ungültig oder wurde bereits verwendet.")

    return render(
        request,
        "accounts/setup_2fa.html",
        {
            **_base_context(request, "Zweiter Faktor einrichten"),
            "form": form,
            "qr_svg": render_qr_svg(device),
            "secret_key": format_secret_key(device),
            "next": next_url,
            "reset_notice_at": security.reset_notice_at,
            "reset_by": security.reset_by,
        },
    )


@never_cache
def recovery_codes_once(request):
    guard = _require_staff(request)
    if guard:
        return guard
    purge_expired_recovery_codes(request.session)
    codes = request.session.pop(RECOVERY_SESSION_KEY, None)
    request.session.pop(RECOVERY_CREATED_AT_KEY, None)
    next_url = _safe_next_url(request, request.session.pop("accounts_recovery_next", reverse("admin:index")))
    if not codes:
        return HttpResponseRedirect(next_url)
    return render(
        request,
        "accounts/recovery_codes.html",
        {
            **_base_context(request, "Wiederherstellungscodes"),
            "codes": codes,
            "next": next_url,
        },
    )


@never_cache
def verify_2fa(request):
    guard = _require_staff(request)
    if guard:
        return guard
    user = request.user
    device = get_confirmed_totp_device(user)
    if device is None:
        return redirect("accounts_2fa_setup")

    next_url = _safe_next_url(request, request.GET.get("next") or request.POST.get("next"))
    form = VerifyCodeForm(request.POST or None)
    ip = client_ip(request)

    if request.method == "POST" and form.is_valid():
        if is_rate_limited("otp", ip, user.username):
            form.add_error(None, "Zu viele Fehlversuche. Bitte warten Sie einige Minuten.")
        else:
            raw_code = form.cleaned_data["code"]
            used_recovery = False
            ok = verify_totp_code(device, raw_code)
            if not ok:
                ok = verify_recovery_code(user, raw_code)
                used_recovery = ok
            if ok:
                clear_failures("otp", ip, user.username)
                otp_login(request, device)
                security = AccountSecurity.for_user(user)
                request.session["accounts_epoch"] = security.session_epoch
                SecurityEvent.objects.create(
                    user=user,
                    actor=user,
                    kind=SecurityEvent.Kind.LOGIN_OK,
                    detail="Anmeldung mit Wiederherstellungscode." if used_recovery else "Anmeldung abgeschlossen.",
                )
                if used_recovery:
                    messages.warning(
                        request,
                        f"Wiederherstellungscode verwendet. Noch {remaining_recovery_codes_count(user)} Codes offen.",
                    )
                return HttpResponseRedirect(next_url)
            record_failure("otp", ip, user.username)
            SecurityEvent.objects.create(
                user=user,
                actor=user,
                kind=SecurityEvent.Kind.LOGIN_FAILED,
                detail="Zweiter Faktor fehlgeschlagen.",
            )
            form.add_error("code", "Code ungültig oder bereits verwendet.")

    return render(
        request,
        "accounts/verify_2fa.html",
        {
            **_base_context(request, "Zweiter Faktor"),
            "form": form,
            "next": next_url,
        },
    )


@never_cache
def my_account(request):
    guard = _require_staff(request)
    if guard:
        return guard
    user = request.user
    device = get_confirmed_totp_device(user)
    roles = []
    for group in user.groups.select_related("role_meta").order_by("name"):
        meta = getattr(group, "role_meta", None)
        roles.append(
            {
                "name": group.name,
                "description": meta.description if meta else ROLE_DESCRIPTIONS.get(group.name, ""),
            }
        )
    active_sessions = 0
    user_id = str(user.pk)
    for session in Session.objects.filter(expire_date__gt=timezone.now()).iterator():
        if str(session.get_decoded().get("_auth_user_id")) == user_id:
            active_sessions += 1

    return render(
        request,
        "accounts/my_account.html",
        {
            **_base_context(request, "Mein Konto"),
            "device": device,
            "roles": roles,
            "recovery_remaining": remaining_recovery_codes_count(user),
            "active_sessions": active_sessions,
            "events": user.security_events.select_related("actor")[:8],
        },
    )


@never_cache
def change_device(request):
    guard = _require_staff(request)
    if guard:
        return guard
    user = request.user

    if not _has_fresh_reauth(request):
        form = ReauthForm(user, request, request.POST or None)
        if request.method == "POST" and form.is_valid():
            request.session[REAUTH_SESSION_KEY] = time.time()
            TOTPDevice.objects.filter(user=user, confirmed=False).delete()
            return redirect("accounts_change_device")
        return render(
            request,
            "accounts/change_device.html",
            {
                **_base_context(request, "Gerät wechseln"),
                "step": "reauth",
                "form": form,
            },
        )

    device = get_or_create_unconfirmed_totp(user, name="Authenticator")
    form = TOTPCodeForm(request.POST or None)
    ip = client_ip(request)
    if request.method == "POST" and form.is_valid():
        if is_rate_limited("otp", ip, user.username):
            form.add_error(None, "Zu viele Fehlversuche. Bitte warten Sie einige Minuten.")
        elif verify_totp_code(device, form.cleaned_data["code"]):
            clear_failures("otp", ip, user.username)
            with transaction.atomic():
                TOTPDevice.objects.filter(user=user, confirmed=True).exclude(pk=device.pk).delete()
                device.confirmed = True
                device.save(update_fields=["confirmed"])
                otp_login(request, device)
                new_epoch = invalidate_user_sessions(user, keep_session_key=request.session.session_key)
                SecurityEvent.objects.create(
                    user=user,
                    actor=user,
                    kind=SecurityEvent.Kind.CHANGED,
                    detail="Gerät gewechselt; andere Sitzungen beendet.",
                )
            request.session["accounts_epoch"] = new_epoch
            request.session.pop(REAUTH_SESSION_KEY, None)
            messages.success(request, "Neues Gerät aktiviert. Andere Sitzungen wurden beendet.")
            return redirect("accounts_my_account")
        else:
            record_failure("otp", ip, user.username)
            SecurityEvent.objects.create(
                user=user,
                actor=user,
                kind=SecurityEvent.Kind.LOGIN_FAILED,
                detail="Zweiter Faktor fehlgeschlagen.",
            )
            form.add_error("code", "Der Code ist ungültig oder wurde bereits verwendet.")

    return render(
        request,
        "accounts/change_device.html",
        {
            **_base_context(request, "Gerät wechseln"),
            "step": "enroll",
            "form": form,
            "qr_svg": render_qr_svg(device),
            "secret_key": format_secret_key(device),
        },
    )


@never_cache
def regenerate_recovery_codes(request):
    guard = _require_staff(request)
    if guard:
        return guard
    user = request.user
    form = ReauthForm(user, request, request.POST or None)
    if request.method == "POST" and form.is_valid():
        codes = generate_recovery_codes(user)
        SecurityEvent.objects.create(
            user=user,
            actor=user,
            kind=SecurityEvent.Kind.RECOVERY_REGEN,
            detail="10 neue Wiederherstellungscodes erstellt.",
        )
        request.session[RECOVERY_SESSION_KEY] = codes
        request.session[RECOVERY_CREATED_AT_KEY] = time.time()
        request.session["accounts_recovery_next"] = reverse("accounts_my_account")
        return redirect("accounts_2fa_recovery")

    return render(
        request,
        "accounts/regenerate_recovery.html",
        {
            **_base_context(request, "Wiederherstellungscodes erneuern"),
            "form": form,
        },
    )


class AdminPasswordChangeView(PasswordChangeView):
    form_class = AdminOwnPasswordChangeForm
    template_name = "registration/password_change_form.html"
    success_url = reverse_lazy("accounts_my_account")

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(admin.site.each_context(self.request))
        context["title"] = "Passwort ändern"
        return context

    def form_valid(self, form):
        user = form.user
        user._skip_password_epoch_bump = True
        response = super().form_valid(form)
        new_epoch = invalidate_user_sessions(user, keep_session_key=self.request.session.session_key)
        self.request.session["accounts_epoch"] = new_epoch
        SecurityEvent.objects.create(
            user=user,
            actor=user,
            kind=SecurityEvent.Kind.PASSWORD_CHANGED,
            detail="Passwort geändert; andere Sitzungen beendet.",
        )
        messages.success(self.request, "Passwort geändert. Andere Sitzungen wurden beendet.")
        return response
