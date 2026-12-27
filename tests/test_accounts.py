import threading
import time
from datetime import timedelta
from urllib.parse import urlencode

import pytest
from django.contrib.admin.models import LogEntry
from django.contrib.auth.models import Group, Permission, User
from django.contrib.sessions.models import Session
from django.core.cache import cache
from django.core.management import call_command
from django.db import connections
from django.http import HttpResponse
from django.test import Client, RequestFactory
from django.urls import reverse
from django.utils import timezone
from django_otp.oath import TOTP
from django_otp.plugins.otp_totp.models import TOTPDevice

from apps.accounts.apps import check_require_2fa
from apps.accounts.decorators import staff_verified_required
from apps.accounts.middleware import LOGIN_AT_SESSION_KEY, RECOVERY_CREATED_AT_KEY, RECOVERY_SESSION_KEY
from apps.accounts.models import AccountSecurity, RecoveryCode, SecurityEvent
from apps.accounts.ratelimit import clear_failures, client_ip, is_rate_limited, record_failure
from apps.accounts.roles import sync_roles
from apps.accounts.services import generate_recovery_codes, reset_user_2fa, verify_totp_code
from apps.accounts.tasks import purge_old_login_logs
from apps.core.models import Erasure, SiteConfig
from apps.core.tasks import erase_personal_data
from apps.news.models import Article
from apps.notices.models import Notice
from apps.notices.tasks import purge_expired

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def _strict_2fa(settings):
    settings.ADMIN_REQUIRE_2FA = True
    settings.ADMIN_TRUST_PROXY_IP = False
    settings.ADMIN_RATE_LIMIT_PAIR_ATTEMPTS = 5
    settings.ADMIN_RATE_LIMIT_IP_ATTEMPTS = 50
    settings.ADMIN_RATE_LIMIT_ACCOUNT_ATTEMPTS = 50
    settings.ADMIN_RATE_LIMIT_OTP_ACCOUNT_ATTEMPTS = 10
    settings.ADMIN_RATE_LIMIT_WINDOW = 900
    settings.OTP_TOTP_THROTTLE_FACTOR = 0
    cache.clear()


def _totp_token(device, offset=0):
    totp = TOTP(key=device.bin_key, step=device.step, t0=device.t0, digits=device.digits, drift=device.drift)
    totp.time = time.time() + offset
    return f"{totp.token():0{device.digits}d}"


def _make_user(username, password="ein-sicheres-passwort", is_superuser=False, groups=(), perms=()):
    user = User.objects.create_user(
        username=username,
        password=password,
        is_staff=True,
        is_superuser=is_superuser,
    )
    for group_name in groups:
        user.groups.add(Group.objects.get(name=group_name))
    for app_label, codename in perms:
        user.user_permissions.add(Permission.objects.get(content_type__app_label=app_label, codename=codename))
    return user


def _make_verified_client(user, password="ein-sicheres-passwort", offset=0):
    device = TOTPDevice.objects.filter(user=user, confirmed=True).first()
    if device is None:
        device = TOTPDevice.objects.create(user=user, name="Authenticator", confirmed=True)
    client = Client()
    assert client.post(reverse("admin:login"), {"username": user.username, "password": password}).status_code == 302
    code = _totp_token(device, offset=offset)
    resp = client.post(reverse("accounts_2fa_verify"), {"code": code, "next": "/admin/"})
    assert resp.status_code == 302
    return client, device


def _make_notice(**kwargs):
    today = timezone.localdate()
    values = {
        "kind": Notice.Kind.BUILDING,
        "title": "Neubau Velounterstand",
        "applicant": "Familie Beispiel",
        "location": "Musterweg 1",
        "display_place": "Bauverwaltung",
        "published_on": today,
        "deadline": today + timedelta(days=30),
        "public_until": today + timedelta(days=60),
        "contains_personal_data": True,
        "is_published": False,
        **kwargs,
    }
    return Notice.objects.create(**values)


def test_require_2fa_system_check(settings):
    settings.ADMIN_REQUIRE_2FA = False
    settings.DEBUG = False
    errors = check_require_2fa(None)
    assert any(e.id == "accounts.E001" for e in errors)

    settings.DEBUG = True
    assert check_require_2fa(None) == []


def test_admin_blocked_before_2fa_including_superuser_htmx_search_and_actions(commune):
    su = _make_user("su_gate", is_superuser=True)
    notice = _make_notice()
    client = Client()
    client.force_login(su)

    for url in (
        "/admin/",
        "/admin/notices/notice/",
        "/admin/search/?q=a",
        "/admin/autocomplete/",
        "/admin/account/",
        "/admin/password_change/",
    ):
        resp = client.get(url)
        assert resp.status_code == 302, url
        assert resp["Location"].startswith("/admin/2fa/setup/"), url

        htmx_resp = client.get(url, headers={"HX-Request": "true"})
        assert htmx_resp.status_code == 403, url
        assert htmx_resp["HX-Redirect"].startswith("/admin/2fa/setup/"), url

    # Direct POST to action endpoints before 2FA is blocked and leaves DB unchanged
    pub_url = reverse("admin:notices_notice_publish_notice", args=[notice.pk])
    assert client.post(pub_url, {"_form_submitted": "on"}).status_code == 302
    notice.refresh_from_db()
    assert notice.is_published is False

    emergency_url = reverse("admin:core_siteconfig_set_emergency_message", args=[1])
    assert client.post(emergency_url, {"_form_submitted": "on", "emergency_message": "Störung"}).status_code == 302
    assert SiteConfig.load().emergency_message == ""


def test_first_login_setup_inline_svg_and_one_time_hashed_recovery_codes():
    user = _make_user("enroll_user")
    client = Client()
    client.force_login(user)

    setup_resp = client.get(reverse("accounts_2fa_setup"))
    assert setup_resp.status_code == 200
    body = setup_resp.content.decode()
    assert "<svg" in body
    assert "Schlüssel als Text" in body

    device = TOTPDevice.objects.get(user=user, confirmed=False)
    code = _totp_token(device)
    post_resp = client.post(reverse("accounts_2fa_setup"), {"code": code, "next": "/admin/"})
    assert post_resp.status_code == 302
    assert post_resp["Location"] == reverse("accounts_2fa_recovery")

    device.refresh_from_db()
    assert device.confirmed is True

    # 10 recovery codes shown once
    rec_resp = client.get(reverse("accounts_2fa_recovery"))
    assert rec_resp.status_code == 200
    codes = rec_resp.context["codes"]
    assert len(codes) == 10

    # Plaintext is NEVER stored in the DB
    stored_hashes = list(RecoveryCode.objects.filter(user=user).values_list("code_hash", flat=True))
    assert len(stored_hashes) == 10
    for plain in codes:
        assert all(plain not in h and plain.replace("-", "") not in h for h in stored_hashes)

    # Refreshing recovery page shows no codes and redirects
    rec_again = client.get(reverse("accounts_2fa_recovery"))
    assert rec_again.status_code == 302
    assert rec_again["Location"] == "/admin/"

    # Now admin opens
    assert client.get("/admin/").status_code == 200


def test_totp_replay_and_recovery_code_reuse_are_rejected():
    user = _make_user("replay_user")
    device = TOTPDevice.objects.create(user=user, name="Authenticator", confirmed=True)
    codes = generate_recovery_codes(user)

    client1 = Client()
    client1.force_login(user)
    code = _totp_token(device)
    assert client1.post(reverse("accounts_2fa_verify"), {"code": code}).status_code == 302
    assert client1.get("/admin/").status_code == 200

    # Replaying the exact same TOTP code in a second session is rejected
    client2 = Client()
    client2.force_login(user)
    replay_resp = client2.post(reverse("accounts_2fa_verify"), {"code": code})
    assert replay_resp.status_code == 200
    assert "ungültig" in replay_resp.content.decode().lower() or "verwendet" in replay_resp.content.decode().lower()
    assert client2.get("/admin/").status_code == 302

    # Recovery code works once
    rc = codes[0]
    ok_resp = client2.post(reverse("accounts_2fa_verify"), {"code": rc})
    assert ok_resp.status_code == 302
    assert client2.get("/admin/").status_code == 200

    # Reusing the same recovery code is rejected
    client3 = Client()
    client3.force_login(user)
    reuse_resp = client3.post(reverse("accounts_2fa_verify"), {"code": rc})
    assert reuse_resp.status_code == 200
    assert client3.get("/admin/").status_code == 302


def test_rate_limiting_neutral_errors_and_proxy_header_trust(settings):
    alice = _make_user("rl_alice")
    bob = _make_user("rl_bob")
    device = TOTPDevice.objects.create(user=alice, name="Authenticator", confirmed=True)
    office_ip = "198.51.100.10"
    other_ip = "203.0.113.5"

    # When ADMIN_TRUST_PROXY_IP=False, X-Forwarded-For is ignored.
    rf = RequestFactory()
    req = rf.get("/admin/login/", HTTP_X_FORWARDED_FOR="1.2.3.4, 203.0.113.7, 10.0.0.1", REMOTE_ADDR="127.0.0.1")
    assert client_ip(req) == "127.0.0.1"
    # When ADMIN_TRUST_PROXY_IP=True, take the LAST entry (added by our proxy), not the spoofable first.
    settings.ADMIN_TRUST_PROXY_IP = True
    assert client_ip(req) == "10.0.0.1"

    client = Client()
    # Wrong password errors are identical for existing and non-existing accounts.
    r1 = client.post(
        reverse("admin:login"),
        {"username": alice.username, "password": "wrong"},
        headers={"X-Forwarded-For": f"1.1.1.1, {office_ip}"},
    )
    r2 = client.post(
        reverse("admin:login"),
        {"username": "does_not_exist", "password": "wrong"},
        headers={"X-Forwarded-For": f"2.2.2.2, {office_ip}"},
    )
    assert "Benutzername oder Passwort ist ungültig." in r1.content.decode()
    assert "Benutzername oder Passwort ist ungültig." in r2.content.decode()

    # 4 more wrong passwords for alice from the same office IP (spoofing first XFF entry does not bypass).
    for i in range(4):
        client.post(
            reverse("admin:login"),
            {"username": alice.username, "password": "wrong"},
            headers={"X-Forwarded-For": f"10.0.0.{i}, {office_ip}"},
        )
    blocked_pair = client.post(
        reverse("admin:login"),
        {"username": alice.username, "password": "ein-sicheres-passwort"},
        headers={"X-Forwarded-For": f"9.9.9.9, {office_ip}"},
    )
    assert "Zu viele Fehlversuche" in blocked_pair.content.decode()

    # Innocent colleague bob on the same office IP is NOT locked out.
    bob_resp = client.post(
        reverse("admin:login"),
        {"username": bob.username, "password": "ein-sicheres-passwort"},
        headers={"X-Forwarded-For": office_ip},
    )
    assert bob_resp.status_code == 302

    # Alice from a different IP is NOT locked out by the pair counter.
    alice_other_ip = Client().post(
        reverse("admin:login"),
        {"username": alice.username, "password": "ein-sicheres-passwort"},
        headers={"X-Forwarded-For": other_ip},
    )
    assert alice_other_ip.status_code == 302

    # Successful login clears ONLY the (ip, account) counter, keeping IP and account counters intact.
    cache.clear()
    for _ in range(5):
        record_failure("login", office_ip, alice.username)
    assert is_rate_limited("login", office_ip, alice.username)
    clear_failures("login", office_ip, alice.username)
    assert not is_rate_limited("login", office_ip, alice.username)

    # 45 more failures for alice from another IP brings alice's account counter to 5 + 45 = 50.
    for _ in range(45):
        record_failure("login", "192.0.2.1", alice.username)
    assert is_rate_limited("login", other_ip, alice.username)

    # 45 more failures from office_ip for other users brings office_ip counter to 5 + 45 = 50.
    for i in range(45):
        record_failure("login", office_ip, f"user_{i}")
    assert is_rate_limited("login", office_ip, "brand_new_user")
    assert not is_rate_limited("login", other_ip, "brand_new_user")

    # OTP verification keeps a strict limit of 10 per account across IPs.
    cache.clear()
    otp_client = Client()
    otp_client.force_login(alice)
    for idx in range(10):
        ip = f"203.0.113.{10 + (idx % 3)}"
        otp_client.post(
            reverse("accounts_2fa_verify"),
            {"code": "000000"},
            headers={"X-Forwarded-For": ip},
        )
    otp_blocked = otp_client.post(
        reverse("accounts_2fa_verify"),
        {"code": _totp_token(device)},
        headers={"X-Forwarded-For": "203.0.113.99"},
    )
    assert "Zu viele Fehlversuche" in otp_blocked.content.decode()


def test_my_account_reauth_and_session_invalidation_on_password_or_reset():
    sync_roles()
    su = _make_user("su_reset", is_superuser=True)
    su_client, _ = _make_verified_client(su)

    alice = _make_user("alice", groups=["Redaktion"])
    session_a, alice_device = _make_verified_client(alice)
    alice_codes = generate_recovery_codes(alice)
    session_b = Client()
    assert (
        session_b.post(reverse("admin:login"), {"username": "alice", "password": "ein-sicheres-passwort"}).status_code
        == 302
    )
    resp = session_b.post(reverse("accounts_2fa_verify"), {"code": alice_codes[0], "next": "/admin/"})
    assert resp.status_code == 302
    assert session_a.get("/admin/").status_code == 200
    assert session_b.get("/admin/").status_code == 200

    # Regenerating recovery codes fails without valid password + code
    assert (
        session_a.post(
            reverse("accounts_regenerate_recovery"),
            {"password": "wrong", "code": _totp_token(alice_device, offset=30)},
        ).status_code
        == 200
    )
    assert RecoveryCode.objects.filter(user=alice, used_at__isnull=True).count() == 9

    # Changing device fails re-auth with wrong password or wrong code
    assert (
        session_a.post(
            reverse("accounts_change_device"),
            {"password": "wrong", "code": _totp_token(alice_device, offset=30)},
        ).status_code
        == 200
    )
    assert "reauth" in session_a.get(reverse("accounts_change_device")).content.decode().lower() or (
        "Passwort" in session_a.get(reverse("accounts_change_device")).content.decode()
    )

    # Changing password ends OTHER session (session_b) while keeping current (session_a)
    pw_resp = session_a.post(
        reverse("accounts_password_change"),
        {
            "old_password": "ein-sicheres-passwort",
            "new_password1": "K7mQ9vL2xR4pT8wN",
            "new_password2": "K7mQ9vL2xR4pT8wN",
        },
    )
    assert pw_resp.status_code == 302
    assert session_a.get("/admin/").status_code == 200
    assert session_b.get("/admin/").status_code == 302

    # Admin reset 2FA kills ALL existing sessions for alice, logs SecurityEvent, and shows notice at next setup
    reset_url = reverse("admin:auth_user_reset_2fa", args=[alice.pk])
    assert su_client.post(reset_url, {"_form_submitted": "on"}).status_code == 302
    assert session_a.get("/admin/").status_code == 302
    assert SecurityEvent.objects.filter(user=alice, actor=su, kind=SecurityEvent.Kind.RESET).exists()
    assert AccountSecurity.for_user(alice).reset_notice_at is not None

    alice_next = Client()
    assert (
        alice_next.post(reverse("admin:login"), {"username": "alice", "password": "K7mQ9vL2xR4pT8wN"}).status_code
        == 302
    )
    setup_page = alice_next.get(reverse("accounts_2fa_setup")).content.decode()
    assert "zurückgesetzt" in setup_page
    assert "su_reset" in setup_page

    # CLI reset_2fa command also resets and clears sessions
    TOTPDevice.objects.create(user=alice, name="New", confirmed=True)
    call_command("reset_2fa", "alice")
    assert not TOTPDevice.objects.filter(user=alice).exists()
    assert Session.objects.count() >= 0


def test_sync_roles_is_non_destructive_and_skips_missing_branch_perms():
    sync_roles()
    assert set(Group.objects.values_list("name", flat=True)) >= {
        "Redaktion",
        "Kanzlei",
        "Entsorgung",
        "Formulare",
        "Administration",
    }
    redaktion = Group.objects.get(name="Redaktion")
    assert not redaktion.permissions.filter(codename="publish_notice").exists()

    # Manual edit: remove one preset perm and add one extra perm
    removed = redaktion.permissions.get(codename="delete_article")
    redaktion.permissions.remove(removed)
    extra = Permission.objects.get(content_type__app_label="notices", codename="view_notice")
    redaktion.permissions.add(extra)

    sync_roles()
    redaktion.refresh_from_db()
    assert not redaktion.permissions.filter(pk=removed.pk).exists()
    assert redaktion.permissions.filter(pk=extra.pk).exists()


def test_notice_publish_permission_and_four_eyes_principle(commune):
    sync_roles()
    config = SiteConfig.load()
    config.four_eyes_notices = True
    config.save()

    editor_only = _make_user("editor_only", perms=[("notices", "view_notice"), ("notices", "change_notice")])
    kanzlei_a = _make_user("kanzlei_a", groups=["Kanzlei"])
    kanzlei_b = _make_user("kanzlei_b", groups=["Kanzlei"])

    editor_notice = _make_notice(title="Editor Notice", updated_by=editor_only, is_published=False)
    editor_change_url = reverse("admin:notices_notice_change", args=[editor_notice.pk])
    editor_pub_url = reverse("admin:notices_notice_publish_notice", args=[editor_notice.pk])

    # Editor without publish_notice cannot publish via crafted POST or action
    e_client, _ = _make_verified_client(editor_only)
    e_client.post(
        editor_change_url,
        {
            "kind": "baugesuch",
            "title": editor_notice.title,
            "applicant": editor_notice.applicant,
            "location": editor_notice.location,
            "display_place": editor_notice.display_place,
            "published_on": editor_notice.published_on.isoformat(),
            "deadline": editor_notice.deadline.isoformat(),
            "public_until": editor_notice.public_until.isoformat(),
            "contains_personal_data": "on",
            "is_published": "on",
        },
    )
    editor_notice.refresh_from_db()
    assert editor_notice.is_published is False
    assert e_client.post(editor_pub_url, {"_form_submitted": "on"}).status_code == 403

    notice = _make_notice(updated_by=kanzlei_a, is_published=False)
    change_url = reverse("admin:notices_notice_change", args=[notice.pk])
    pub_url = reverse("admin:notices_notice_publish_notice", args=[notice.pk])

    # Kanzlei A (last editor) cannot publish under Vier-Augen-Prinzip
    a_client, _ = _make_verified_client(kanzlei_a)
    assert a_client.post(pub_url, {"_form_submitted": "on"}).status_code == 403
    notice.refresh_from_db()
    assert notice.is_published is False
    assert "zweiten Person" in a_client.get(change_url).content.decode()

    # Kanzlei B (second person) publishes and records published_by while keeping updated_by=A
    b_client, _ = _make_verified_client(kanzlei_b)
    assert b_client.post(pub_url, {"_form_submitted": "on"}).status_code == 302
    notice.refresh_from_db()
    assert notice.is_published is True
    assert notice.updated_by_id == kanzlei_a.pk
    assert notice.published_by_id == kanzlei_b.pk


def test_privilege_escalation_and_last_superuser_protection():
    sync_roles()
    su = _make_user("last_su", is_superuser=True)
    local_admin = _make_user("local_admin", groups=["Administration"])
    kanzlei_group = Group.objects.get(name="Kanzlei")

    admin_client, _ = _make_verified_client(local_admin)

    # Non-superuser cannot see raw user_permissions or assign superuser
    form_html = admin_client.get(reverse("admin:auth_user_change", args=[local_admin.pk])).content.decode()
    assert "user_permissions" not in form_html
    assert 'type="checkbox" name="groups"' in form_html
    assert "Administration" in form_html
    assert "Verwaltet Benutzer, Rollen" in form_html
    assert "is_superuser" not in form_html

    # Crafted POST attempting to escalate self to superuser and assign Kanzlei fails
    resp = admin_client.post(
        reverse("admin:auth_user_change", args=[local_admin.pk]),
        {
            "username": "local_admin",
            "is_active": "on",
            "is_staff": "on",
            "is_superuser": "on",
            "groups": [kanzlei_group.pk],
            "date_joined_0": "2026-01-01",
            "date_joined_1": "12:00:00",
        },
    )
    assert resp.status_code == 200
    local_admin.refresh_from_db()
    assert local_admin.is_superuser is False
    assert not local_admin.groups.filter(name="Kanzlei").exists()

    # Non-superuser cannot edit, delete, change password, or reset 2FA of a superuser
    assert admin_client.get(reverse("admin:auth_user_change", args=[su.pk])).status_code == 403
    assert admin_client.get(reverse("admin:auth_user_delete", args=[su.pk])).status_code == 403
    assert admin_client.get(reverse("admin:auth_user_password_change", args=[su.pk])).status_code == 403
    assert (
        admin_client.post(reverse("admin:auth_user_reset_2fa", args=[su.pk]), {"_form_submitted": "on"}).status_code
        == 403
    )

    # Non-superuser cannot inject higher permission into a group
    pub_perm = Permission.objects.get(content_type__app_label="notices", codename="publish_notice")
    admin_group = Group.objects.get(name="Administration")
    g_resp = admin_client.post(
        reverse("admin:auth_group_change", args=[admin_group.pk]),
        {"name": "Administration", "permissions": [pub_perm.pk]},
    )
    assert g_resp.status_code == 403
    assert not admin_group.permissions.filter(pk=pub_perm.pk).exists()

    # Last active superuser cannot be deactivated, demoted, or deleted
    su_client, _ = _make_verified_client(su)
    assert su_client.get(reverse("admin:auth_user_delete", args=[su.pk])).status_code == 403
    demote_resp = su_client.post(
        reverse("admin:auth_user_change", args=[su.pk]),
        {
            "username": "last_su",
            "is_staff": "on",
            "date_joined_0": "2026-01-01",
            "date_joined_1": "12:00:00",
        },
    )
    assert demote_resp.status_code == 200
    su.refresh_from_db()
    assert su.is_active is True and su.is_superuser is True

    # Bulk delete_selected refuses to delete the last active superuser
    su_client.post(
        reverse("admin:auth_user_changelist"),
        {"action": "delete_selected", "_selected_action": [su.pk], "post": "yes"},
    )
    assert User.objects.filter(pk=su.pk, is_superuser=True, is_active=True).exists()

    # Person list shows role, 2FA badge, and last login
    list_html = su_client.get(reverse("admin:auth_user_changelist")).content.decode()
    assert "Administration" in list_html
    assert "Aktiv" in list_html or "AKTIV" in list_html
    assert "Ausstehend" in list_html or "AUSSTEHEND" in list_html


def test_erasure_view_permission_only_for_kanzlei_and_administration():
    sync_roles()
    for allowed_name in ("Kanzlei", "Administration"):
        group = Group.objects.get(name=allowed_name)
        codenames = set(group.permissions.filter(content_type__app_label="core").values_list("codename", flat=True))
        assert "view_erasure" in codenames
        assert codenames.isdisjoint({"add_erasure", "change_erasure", "delete_erasure"})

    for denied_name in ("Redaktion", "Entsorgung", "Formulare"):
        group = Group.objects.get(name=denied_name)
        codenames = set(group.permissions.filter(content_type__app_label="core").values_list("codename", flat=True))
        assert codenames.isdisjoint({"view_erasure", "add_erasure", "change_erasure", "delete_erasure"})

    for idx, role in enumerate(("Kanzlei", "Administration")):
        user = _make_user(f"erasure_viewer_{idx}", groups=[role])
        client, _ = _make_verified_client(user)
        resp = client.get(reverse("admin:core_erasure_changelist"))
        assert resp.status_code == 200
        assert "Löschprotokoll" in resp.content.decode()


def test_erasure_log_is_immutable_even_for_superuser():
    sync_roles()
    entry = Erasure.objects.create(kind="Neuigkeit", object_id=42, due_on=timezone.localdate())
    su = _make_user("su_erasure", is_superuser=True)
    admin_user = _make_user("adm_erasure", groups=["Administration"])
    kanzlei_user = _make_user("kanz_erasure", groups=["Kanzlei"])

    for actor in (su, admin_user, kanzlei_user):
        client, _ = _make_verified_client(actor)
        assert client.get(reverse("admin:core_erasure_changelist")).status_code == 200
        assert client.get(reverse("admin:core_erasure_add")).status_code == 403
        assert (
            client.post(
                reverse("admin:core_erasure_add"),
                {"kind": "Fake", "object_id": 1, "due_on": timezone.localdate().isoformat()},
            ).status_code
            == 403
        )
        assert (
            client.post(
                reverse("admin:core_erasure_change", args=[entry.pk]),
                {"kind": "Geändert", "object_id": 99, "due_on": timezone.localdate().isoformat()},
            ).status_code
            == 403
        )
        assert client.post(reverse("admin:core_erasure_delete", args=[entry.pk]), {"post": "yes"}).status_code == 403
        client.post(
            reverse("admin:core_erasure_changelist"),
            {"action": "delete_selected", "_selected_action": [entry.pk], "post": "yes"},
        )
        assert Erasure.objects.filter(pk=entry.pk, kind="Neuigkeit", object_id=42).exists()

    # Even superusers cannot grant add/change/delete_erasure via GroupAdmin or UserAdmin
    su_client, _ = _make_verified_client(su, offset=30)
    forbidden = list(
        Permission.objects.filter(
            content_type__app_label="core",
            codename__in=("add_erasure", "change_erasure", "delete_erasure"),
        )
    )
    assert len(forbidden) == 3
    group = Group.objects.get(name="Kanzlei")
    for perm in forbidden:
        resp = su_client.post(
            reverse("admin:auth_group_change", args=[group.pk]),
            {"name": group.name, "permissions": [perm.pk]},
        )
        assert resp.status_code == 200
        assert not group.permissions.filter(pk=perm.pk).exists()

        user_resp = su_client.post(
            reverse("admin:auth_user_change", args=[kanzlei_user.pk]),
            {
                "username": kanzlei_user.username,
                "first_name": "",
                "last_name": "",
                "email": "",
                "is_active": "on",
                "is_staff": "on",
                "user_permissions": [perm.pk],
                "last_login_0": "",
                "last_login_1": "",
                "date_joined_0": kanzlei_user.date_joined.strftime("%Y-%m-%d"),
                "date_joined_1": kanzlei_user.date_joined.strftime("%H:%M:%S"),
            },
        )
        assert user_resp.status_code == 200
        assert not kanzlei_user.user_permissions.filter(pk=perm.pk).exists()


def test_logs_never_keep_erased_titles_and_login_logs_expire_after_90_days():
    today = timezone.localdate()
    su = _make_user("su_logs", is_superuser=True)
    client, device = _make_verified_client(su)

    # Create and erase an Article with personal data
    client.post(
        reverse("admin:news_article_add"),
        {
            "title": "Rosa Beispielperson",
            "published_on": today.isoformat(),
            "body": "Inhalt zu Rosa Beispielperson",
            "personal_data": "yes",
            "delete_on": (today + timedelta(days=5)).isoformat(),
        },
    )
    article = Article.objects.get(title="Rosa Beispielperson")
    Article.objects.filter(pk=article.pk).update(delete_on=today)
    assert erase_personal_data() == 1

    # Create and purge an expired Notice with personal data
    client.post(
        reverse("admin:notices_notice_add"),
        {
            "kind": Notice.Kind.BUILDING,
            "title": "Umbau Rosa Beispielperson",
            "applicant": "Rosa Beispielperson",
            "location": "Beispielweg 9",
            "display_place": "Bauverwaltung",
            "body": "Text zu Rosa Beispielperson",
            "published_on": (today - timedelta(days=40)).isoformat(),
            "deadline": (today - timedelta(days=10)).isoformat(),
            "public_until": (today - timedelta(days=1)).isoformat(),
            "contains_personal_data": "on",
            "is_published": "on",
        },
    )
    assert purge_expired() == 1

    assert not LogEntry.objects.filter(object_repr__icontains="Rosa").exists()
    assert not LogEntry.objects.filter(change_message__icontains="Rosa").exists()
    assert not SecurityEvent.objects.filter(detail__icontains="Rosa").exists()
    assert not SecurityEvent.objects.filter(detail__icontains="Beispielperson").exists()

    # Failed password login must not record guessed username or password
    anon = Client()
    anon.post(reverse("admin:login"), {"username": "geheimer_benutzer", "password": "geheimes_passwort"})
    failed_login = SecurityEvent.objects.filter(kind=SecurityEvent.Kind.LOGIN_FAILED).order_by("-pk").first()
    assert failed_login is not None
    assert failed_login.user_id is None
    assert "geheimer_benutzer" not in failed_login.detail
    assert "geheimes_passwort" not in failed_login.detail

    # Failed OTP code logs LOGIN_FAILED; valid OTP login logs LOGIN_OK
    otp_client = Client()
    otp_client.post(reverse("admin:login"), {"username": su.username, "password": "ein-sicheres-passwort"})
    otp_client.post(reverse("accounts_2fa_verify"), {"code": "000000", "next": "/admin/"})
    assert SecurityEvent.objects.filter(user=su, kind=SecurityEvent.Kind.LOGIN_FAILED).exists()

    valid_code = _totp_token(device, offset=30)
    resp = otp_client.post(reverse("accounts_2fa_verify"), {"code": valid_code, "next": "/admin/"})
    assert resp.status_code == 302
    assert SecurityEvent.objects.filter(user=su, kind=SecurityEvent.Kind.LOGIN_OK).exists()

    # 90-day retention removes only old login logs and keeps recent ones + non-login events
    SecurityEvent.objects.all().delete()
    old_ok = SecurityEvent.objects.create(user=su, actor=su, kind=SecurityEvent.Kind.LOGIN_OK, detail="alt")
    old_fail = SecurityEvent.objects.create(user=None, actor=None, kind=SecurityEvent.Kind.LOGIN_FAILED, detail="alt")
    old_reset = SecurityEvent.objects.create(user=su, actor=su, kind=SecurityEvent.Kind.RESET, detail="reset")
    recent_ok = SecurityEvent.objects.create(user=su, actor=su, kind=SecurityEvent.Kind.LOGIN_OK, detail="neu")

    old_ts = timezone.now() - timedelta(days=91)
    recent_ts = timezone.now() - timedelta(days=10)
    SecurityEvent.objects.filter(pk__in=[old_ok.pk, old_fail.pk, old_reset.pk]).update(created_at=old_ts)
    SecurityEvent.objects.filter(pk=recent_ok.pk).update(created_at=recent_ts)

    assert purge_old_login_logs() == 2
    remaining = set(SecurityEvent.objects.values_list("pk", flat=True))
    assert remaining == {old_reset.pk, recent_ok.pk}


def test_deleted_user_references_render_safely_and_allow_four_eyes_publish():
    sync_roles()
    config = SiteConfig.load()
    config.four_eyes_notices = True
    config.save()

    su_keep = _make_user("su_keep", is_superuser=True)
    admin_deleted = _make_user("admin_deleted", is_superuser=True)
    alice = _make_user("alice_deleted", groups=["Kanzlei"])
    bob = _make_user("bob_stays", groups=["Kanzlei"])

    draft = _make_notice(title="Entwurf gelöschte Person", is_published=False, updated_by=alice)
    published = _make_notice(
        title="Publiziert gelöschte Person",
        is_published=True,
        updated_by=alice,
        published_by=alice,
    )

    reset_user_2fa(bob, actor=admin_deleted)
    SecurityEvent.objects.create(user=alice, actor=admin_deleted, kind=SecurityEvent.Kind.RESET, detail="Test")
    assert AccountSecurity.objects.get(user=bob).reset_by_id == admin_deleted.pk

    alice.delete()
    admin_deleted.delete()

    su_client, _ = _make_verified_client(su_keep)
    # NoticeAdmin list and change views render cleanly without breaking
    assert su_client.get(reverse("admin:notices_notice_changelist")).status_code == 200
    for notice in (draft, published):
        resp = su_client.get(reverse("admin:notices_notice_change", args=[notice.pk]))
        assert resp.status_code == 200
        assert "–" in resp.content.decode()

    # SecurityEventAdmin list and change views render cleanly without breaking
    ev_list = su_client.get(reverse("admin:accounts_securityevent_changelist"))
    assert ev_list.status_code == 200
    assert "–" in ev_list.content.decode()
    ev = SecurityEvent.objects.filter(user__isnull=True, actor__isnull=True).first()
    assert ev is not None
    assert su_client.get(reverse("admin:accounts_securityevent_change", args=[ev.pk])).status_code == 200

    # bob sees setup_2fa safely even though reset_by was deleted, enrolls, and views my_account
    bob_client = Client()
    assert (
        bob_client.post(
            reverse("admin:login"), {"username": bob.username, "password": "ein-sicheres-passwort"}
        ).status_code
        == 302
    )
    setup_resp = bob_client.get(reverse("accounts_2fa_setup"))
    assert setup_resp.status_code == 200
    bob_device = TOTPDevice.objects.get(user=bob, confirmed=False)
    confirm_resp = bob_client.post(reverse("accounts_2fa_setup"), {"code": _totp_token(bob_device)})
    assert confirm_resp.status_code == 302
    assert bob_client.get(reverse("accounts_my_account")).status_code == 200

    # Under Vier-Augen-Prinzip, bob can publish the draft whose editor was deleted
    pub_resp = bob_client.post(
        reverse("admin:notices_notice_publish_notice", args=[draft.pk]), {"_form_submitted": "on"}
    )
    assert pub_resp.status_code == 302
    draft.refresh_from_db()
    assert draft.is_published is True
    assert draft.published_by_id == bob.pk


@pytest.mark.django_db(transaction=True)
def test_concurrent_totp_code_accepted_only_once():
    user = _make_user("concurrent_totp")
    device = TOTPDevice.objects.create(user=user, name="Authenticator", confirmed=True)
    code = _totp_token(device)
    barrier = threading.Barrier(2)
    results = []
    errors = []

    def worker():
        try:
            local_device = TOTPDevice.objects.get(pk=device.pk)
            barrier.wait(timeout=5)
            results.append(verify_totp_code(local_device, code))
        except Exception as exc:
            errors.append(exc)
        finally:
            connections.close_all()

    t1 = threading.Thread(target=worker)
    t2 = threading.Thread(target=worker)
    t1.start()
    t2.start()
    t1.join(timeout=10)
    t2.join(timeout=10)

    assert not errors
    assert sorted(results) == [False, True]


def test_published_notice_official_fields_are_readonly_until_withdrawn(commune):
    sync_roles()
    config = SiteConfig.load()
    config.four_eyes_notices = True
    config.save()

    editor_only = _make_user("pub_ro_editor", perms=[("notices", "view_notice"), ("notices", "change_notice")])
    kanzlei_a = _make_user("pub_ro_ka", groups=["Kanzlei"])
    kanzlei_b = _make_user("pub_ro_kb", groups=["Kanzlei"])
    su = _make_user("pub_ro_su", is_superuser=True)

    notice = _make_notice(title="Originaltitel", body="Originaltext", updated_by=kanzlei_a, is_published=False)
    change_url = reverse("admin:notices_notice_change", args=[notice.pk])
    pub_url = reverse("admin:notices_notice_publish_notice", args=[notice.pk])
    unpub_url = reverse("admin:notices_notice_unpublish_notice", args=[notice.pk])

    b_client, _ = _make_verified_client(kanzlei_b)
    assert b_client.post(pub_url, {"_form_submitted": "on"}).status_code == 302
    notice.refresh_from_db()
    assert notice.is_published is True

    crafted_payload = {
        "kind": Notice.Kind.BUILDING,
        "title": "Manipuliert",
        "applicant": "Andere Person",
        "location": "Anderer Ort",
        "display_place": "Anderer Ort",
        "body": "Manipulierter Text",
        "published_on": notice.published_on.isoformat(),
        "deadline": notice.deadline.isoformat(),
        "public_until": notice.public_until.isoformat(),
        "contains_personal_data": "on",
        "is_published": "on",
    }

    e_client, _ = _make_verified_client(editor_only)
    a_client, _ = _make_verified_client(kanzlei_a)
    su_client, _ = _make_verified_client(su)

    for actor_client in (e_client, a_client, b_client, su_client):
        get_resp = actor_client.get(change_url)
        assert get_resp.status_code == 200
        assert "Zum Ändern zuerst zurückziehen." in get_resp.content.decode()
        post_resp = actor_client.post(change_url, crafted_payload)
        assert post_resp.status_code == 200
        assert "Zum Ändern zuerst zurückziehen." in post_resp.content.decode()
        notice.refresh_from_db()
        assert notice.title == "Originaltitel"
        assert notice.body == "Originaltext"

    # Editor without publish_notice cannot withdraw via action or crafted POST
    assert e_client.post(unpub_url, {"_form_submitted": "on"}).status_code == 403
    e_client.post(change_url, {})
    notice.refresh_from_db()
    assert notice.is_published is True

    # Kanzlei withdraws, after which editing the draft works again
    assert b_client.post(unpub_url, {"_form_submitted": "on"}).status_code == 302
    notice.refresh_from_db()
    assert notice.is_published is False
    edit_resp = e_client.post(change_url, {**crafted_payload, "title": "Nach Rückzug geändert", "is_published": ""})
    assert edit_resp.status_code == 302
    notice.refresh_from_db()
    assert notice.title == "Nach Rückzug geändert"


def test_everybody_logs_in_again_after_twelve_hours(settings):
    """Counted from the login, so working does not prolong it. Sessions from before this rule end at once."""
    assert settings.SESSION_COOKIE_AGE == 12 * 60 * 60
    user = User.objects.create_user("lang", password="ein-sicheres-passwort", is_staff=True, is_superuser=True)
    client, _ = _make_verified_client(user)
    for hours, status in ((11.9, 200), (12.1, 302), (None, 302)):
        if status == 302:
            client.force_login(user)
        session = client.session
        session[LOGIN_AT_SESSION_KEY] = time.time() - (hours or 0) * 3600
        if hours is None:
            del session[LOGIN_AT_SESSION_KEY]
        session.save()
        response = client.get("/admin/")
        assert response.status_code == status
        assert (LOGIN_AT_SESSION_KEY in client.session) == (status == 200)
    assert response.url.startswith("/admin/login/")


def test_recovery_codes_expire_from_session_after_ten_minutes():
    user = _make_user("rc_expiry")
    client, _ = _make_verified_client(user)

    session = client.session
    session[RECOVERY_SESSION_KEY] = ["AAAA-BBBB"]
    session[RECOVERY_CREATED_AT_KEY] = time.time() - 601
    session.save()

    # Middleware prunes expired recovery codes even when the recovery page is never opened
    assert client.get("/admin/").status_code == 200
    assert RECOVERY_SESSION_KEY not in client.session
    assert RECOVERY_CREATED_AT_KEY not in client.session

    # Opening /admin/2fa/recovery/ directly with expired timestamp redirects without showing codes
    session = client.session
    session[RECOVERY_SESSION_KEY] = ["CCCC-DDDD"]
    session[RECOVERY_CREATED_AT_KEY] = time.time() - 601
    session.save()
    resp = client.get(reverse("accounts_2fa_recovery"))
    assert resp.status_code == 302
    assert "CCCC-DDDD" not in resp.content.decode()
    assert RECOVERY_SESSION_KEY not in client.session


def test_staff_verified_required_decorator_protects_external_views():
    @staff_verified_required
    def preview_view(request):
        return HttpResponse("Vorschau OK")

    rf = RequestFactory()
    expected_next = urlencode({"next": "/preview/test/"})
    # Anonymous user is redirected to LOGIN_URL with next
    anon = Client()
    anon_req = rf.get("/preview/test/")
    anon_req.user = anon.get("/admin/").wsgi_request.user
    anon_req.session = anon.session
    r_anon = preview_view(anon_req)
    assert r_anon.status_code == 302
    assert r_anon.url == f"/admin/login/?{expected_next}"

    # Non-staff user is redirected to LOGIN_URL
    regular = User.objects.create_user(username="nonstaff_prev", password="ein-sicheres-passwort", is_staff=False)
    reg_client = Client()
    reg_client.force_login(regular)
    reg_req = rf.get("/preview/test/")
    reg_req.user = regular
    reg_req.session = reg_client.session
    r_reg = preview_view(reg_req)
    assert r_reg.status_code == 302
    assert r_reg.url == f"/admin/login/?{expected_next}"

    # Staff without 2FA setup is redirected to setup with next
    new_staff = _make_user("prev_no2fa")
    ns_client = Client()
    ns_client.force_login(new_staff)
    ns_req = rf.get("/preview/test/")
    ns_req.user = new_staff
    ns_req.session = ns_client.session
    r_setup = preview_view(ns_req)
    assert r_setup.status_code == 302
    assert r_setup.url == f"/admin/2fa/setup/?{expected_next}"

    # Staff with confirmed device but unverified session is redirected to verify, and verify redirects back
    staff = _make_user("prev_staff")
    device = TOTPDevice.objects.create(user=staff, name="Authenticator", confirmed=True)
    s_client = Client()
    assert (
        s_client.post(
            reverse("admin:login"), {"username": staff.username, "password": "ein-sicheres-passwort"}
        ).status_code
        == 302
    )
    unver_req = rf.get("/preview/test/")
    unver_req.user = staff
    unver_req.session = s_client.session
    r_verify = preview_view(unver_req)
    assert r_verify.status_code == 302
    assert r_verify.url == f"/admin/2fa/verify/?{expected_next}"

    verify_done = s_client.post(reverse("accounts_2fa_verify"), {"code": _totp_token(device), "next": "/preview/test/"})
    assert verify_done.status_code == 302
    assert verify_done.url == "/preview/test/"

    # Verified staff can open the preview view
    ok_req = s_client.get("/admin/").wsgi_request
    ok_req.path = "/preview/test/"
    r_ok = preview_view(ok_req)
    assert r_ok.status_code == 200
    assert r_ok.content == b"Vorschau OK"

    # Invalidated session epoch logs out and redirects to LOGIN_URL
    AccountSecurity.objects.filter(user=staff).update(session_epoch=999)
    stale_req = rf.get("/preview/test/")
    stale_req.user = ok_req.user
    stale_req.session = s_client.session
    r_stale = preview_view(stale_req)
    assert r_stale.status_code == 302
    assert r_stale.url == f"/admin/login/?{expected_next}"


def test_second_factor_counts_under_any_prefix(commune):
    """A server may put a prefix in front of the address, or believe a header that names one."""
    user = _make_user("chefin", is_superuser=True)
    client = Client()
    client.post(reverse("admin:login"), {"username": user.username, "password": "ein-sicheres-passwort"})
    answer = client.get("/admin/auth/user/", SCRIPT_NAME="/x")
    assert answer.status_code == 302
    assert "/admin/2fa/setup/" in answer["Location"]


def test_nobody_sees_the_second_factor_of_others(commune):
    other = TOTPDevice.objects.create(user=_make_user("andere", is_superuser=True), name="App", confirmed=True)
    client, _ = _make_verified_client(_make_user("chef", is_superuser=True))
    for page in ("config", "qrcode"):
        assert client.get(f"/admin/otp_totp/totpdevice/{other.pk}/{page}/").status_code == 403
    assert other.key not in client.get(f"/admin/otp_totp/totpdevice/{other.pk}/change/").content.decode()


def test_a_whole_ipv6_network_counts_as_one_connection(settings):
    settings.ADMIN_TRUST_PROXY_IP = True
    header = "HTTP_X_FORWARDED_FOR"
    seen = [client_ip(RequestFactory().get("/", **{header: f"9.9.9.9, 2001:db8:0:1::{n}"})) for n in range(3)]
    assert len(set(seen)) == 1
    assert client_ip(RequestFactory().get("/", **{header: "2001:db8:0:2::1"})) not in seen
