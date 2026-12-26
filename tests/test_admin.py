from datetime import date, timedelta

import pytest
from django.contrib.auth.models import Permission, User
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from apps.core.admin_theme import environment_callback
from apps.core.models import SiteConfig
from apps.notices.admin import NoticeAdmin
from apps.notices.models import Notice
from apps.politics.admin import BusinessAdmin, DocumentInline
from apps.services.admin import ServiceAdmin
from apps.services.models import Service, Topic
from apps.waste.admin import CollectionDateAdmin, move_collection_date
from apps.waste.models import CollectionDate, Schedule, WasteType, Zone

pytestmark = pytest.mark.django_db


def _make_notice(**kwargs):
    today = timezone.localdate()
    values = {
        "kind": Notice.Kind.BUILDING,
        "title": "Neubau Velounterstand",
        "applicant": "Familie Beispiel",
        "location": "Musterweg 2",
        "display_place": "Bauverwaltung",
        "published_on": today,
        "deadline": today + timedelta(days=30),
        "public_until": today + timedelta(days=60),
        "contains_personal_data": True,
        "is_published": True,
        **kwargs,
    }
    return Notice.objects.create(**values)


def _staff_with_perms(*perm_specs):
    user = User.objects.create_user(username=f"clerk_{len(perm_specs)}_{User.objects.count()}", is_staff=True)
    for app_label, codename in perm_specs:
        perm = Permission.objects.get(content_type__app_label=app_label, codename=codename)
        user.user_permissions.add(perm)
    return user


def _client_for(user):
    client = Client()
    client.force_login(user)
    return client


def test_notice_status_matches_public_queryset():
    today = timezone.localdate()
    cases = {
        "draft": _make_notice(title="Entwurf", is_published=False, public_until=today + timedelta(days=30)),
        "scheduled": _make_notice(
            title="Geplant",
            is_published=True,
            published_on=today + timedelta(days=2),
            deadline=today + timedelta(days=32),
            public_until=today + timedelta(days=62),
        ),
        "public": _make_notice(title="Aktiv", is_published=True, published_on=today - timedelta(days=1)),
        "last_day": _make_notice(
            title="Letzter Tag",
            is_published=True,
            published_on=today - timedelta(days=60),
            deadline=today - timedelta(days=30),
            public_until=today,
        ),
        "expired": _make_notice(
            title="Abgelaufen",
            is_published=True,
            published_on=today - timedelta(days=61),
            deadline=today - timedelta(days=31),
            public_until=today - timedelta(days=1),
        ),
    }

    expected_status = {
        "draft": "entwurf",
        "scheduled": "geplant",
        "public": "oeffentlich",
        "last_day": "oeffentlich",
        "expired": "abgelaufen",
    }
    public_ids = set(Notice.objects.public(today).values_list("pk", flat=True))
    draft_ids = set(Notice.objects.drafts(today).values_list("pk", flat=True))
    scheduled_ids = set(Notice.objects.scheduled(today).values_list("pk", flat=True))
    expired_ids = set(Notice.objects.expired(today).values_list("pk", flat=True))

    for key, notice in cases.items():
        status = notice.publication_status(today)
        assert status == expected_status[key], key
        assert (notice.pk in public_ids) == (status == "oeffentlich"), key
        assert (notice.pk in draft_ids) == (status == "entwurf"), key
        assert (notice.pk in scheduled_ids) == (status == "geplant"), key
        assert (notice.pk in expired_ids) == (status == "abgelaufen"), key


def test_notice_status_filter_matches_queryset(admin_client):
    today = timezone.localdate()
    draft = _make_notice(title="FilterEntwurf", is_published=False)
    scheduled = _make_notice(
        title="FilterGeplant",
        published_on=today + timedelta(days=5),
        deadline=today + timedelta(days=35),
        public_until=today + timedelta(days=65),
    )
    active = _make_notice(title="FilterAktiv")
    expired = _make_notice(
        title="FilterAbgelaufen",
        published_on=today - timedelta(days=70),
        deadline=today - timedelta(days=40),
        public_until=today - timedelta(days=1),
    )
    url = reverse("admin:notices_notice_changelist")
    for value, expected, forbidden in [
        ("entwurf", draft.title, active.title),
        ("geplant", scheduled.title, active.title),
        ("oeffentlich", active.title, draft.title),
        ("abgelaufen", expired.title, active.title),
    ]:
        body = admin_client.get(url, {"status": value}).content.decode()
        assert expected in body
        assert forbidden not in body


def test_notice_add_defaults_and_suggestion_help_text(admin_client):
    today = timezone.localdate()
    response = admin_client.get(reverse("admin:notices_notice_add"))
    assert response.status_code == 200
    form = response.context["adminform"].form
    assert form.initial["kind"] == Notice.Kind.BUILDING
    assert form.initial["published_on"] == today
    # Dates are worked out on save, from the publication date that was really entered.
    assert not form.initial.get("deadline") and not form.initial.get("public_until")
    assert form.initial["is_published"] is False
    assert "Vorschlag" in form.fields["deadline"].help_text
    assert "Vorschlag" in form.fields["public_until"].help_text
    assert "Gesetz" not in form.fields["deadline"].help_text
    assert "gesetz" not in form.fields["public_until"].help_text.lower()
    assert set(NoticeAdmin.conditional_fields) == {"applicant", "display_place"}


def test_notice_is_example_hidden_for_non_superuser():
    clerk = _staff_with_perms(("notices", "view_notice"), ("notices", "add_notice"), ("notices", "change_notice"))
    client = _client_for(clerk)
    response = client.get(reverse("admin:notices_notice_add"))
    assert response.status_code == 200
    field_names = [
        name
        for _, opts in response.context["adminform"].model_admin.get_fieldsets(response.wsgi_request)
        for item in opts["fields"]
        for name in (item if isinstance(item, tuple) else (item,))
    ]
    assert "is_example" not in field_names


def test_publish_and_unpublish_actions_require_post_and_permission():
    notice = _make_notice(is_published=False)
    publish_url = reverse("admin:notices_notice_publish_notice", args=[notice.pk])
    unpublish_url = reverse("admin:notices_notice_unpublish_notice", args=[notice.pk])

    editor = _staff_with_perms(("notices", "view_notice"), ("notices", "change_notice"), ("notices", "publish_notice"))
    readonly = _staff_with_perms(("notices", "view_notice"), ("notices", "change_notice"))
    editor_client = _client_for(editor)
    readonly_client = _client_for(readonly)

    # GET never mutates
    assert editor_client.get(publish_url).status_code == 200
    notice.refresh_from_db()
    assert notice.is_published is False

    # Staff without change permission gets 403
    assert readonly_client.post(publish_url, {"_form_submitted": "on"}).status_code == 403
    notice.refresh_from_db()
    assert notice.is_published is False

    # Staff with permission publishes via POST (HTMX redirect)
    response = editor_client.post(publish_url, {"_form_submitted": "on"}, headers={"HX-Request": "true"})
    assert response.status_code == 204
    assert response.headers["HX-Redirect"] == reverse("admin:notices_notice_change", args=[notice.pk])
    notice.refresh_from_db()
    assert notice.is_published is True

    # Unpublish: readonly rejected, editor succeeds
    assert readonly_client.post(unpublish_url, {"_form_submitted": "on"}).status_code == 403
    notice.refresh_from_db()
    assert notice.is_published is True

    response = editor_client.post(unpublish_url, {"_form_submitted": "on"})
    assert response.status_code == 302
    notice.refresh_from_db()
    assert notice.is_published is False


def test_move_collection_date_already_moved_cross_year_and_two_zones():
    waste_type = WasteType.objects.create(name="Hauskehricht", slug="hauskehricht")
    zone1 = Zone.objects.create(name="Zone 1", slug="zone-1")
    zone2 = Zone.objects.create(name="Zone 2", slug="zone-2")

    s1 = Schedule.objects.create(
        waste_type=waste_type, zone=zone1, weekday=4, starts_on=date(2027, 1, 1), ends_on=date(2027, 4, 2)
    )
    s2 = Schedule.objects.create(
        waste_type=waste_type, zone=zone2, weekday=4, starts_on=date(2027, 1, 1), ends_on=date(2027, 4, 2)
    )
    # Pre-existing exception that must never be deleted
    s1.exceptions.create(original_date=date(2027, 3, 26), new_date=date(2027, 3, 25), reason="Karfreitag")
    s1.generate()
    s2.generate()

    # Cross-year move of Zone 1's 2027-01-01 to 2026-12-31
    jan1_z1 = s1.generated.get(date=date(2027, 1, 1))
    move_collection_date(jan1_z1, date(2026, 12, 31), "statt Freitag wegen Neujahr")
    assert s1.generated.filter(date=date(2026, 12, 31)).exists()
    assert not s1.generated.filter(date=date(2027, 1, 1)).exists()
    # Zone 2 sharing 2027-01-01 is untouched
    assert s2.generated.filter(date=date(2027, 1, 1)).exists()
    # Karfreitag exception still exists
    assert s1.exceptions.filter(original_date=date(2027, 3, 26), new_date=date(2027, 3, 25)).exists()

    # Moving the already-moved date (2026-12-31) to 2027-01-02 updates the same exception
    moved_z1 = s1.generated.get(date=date(2026, 12, 31))
    move_collection_date(moved_z1, date(2027, 1, 2), "verschoben auf Samstag")
    assert s1.exceptions.filter(original_date=date(2027, 1, 1), new_date=date(2027, 1, 2)).exists()
    assert s1.exceptions.count() == 2
    assert s1.generated.filter(date=date(2027, 1, 2)).exists()
    assert not s1.generated.filter(date=date(2026, 12, 31)).exists()
    assert s2.generated.filter(date=date(2027, 1, 1)).exists()

    # Moving back to original_date removes only that exception, keeping Karfreitag
    removed_z1 = s1.generated.get(date=date(2027, 1, 2))
    move_collection_date(removed_z1, date(2027, 1, 1), "")
    assert s1.exceptions.count() == 1
    assert s1.exceptions.filter(original_date=date(2027, 3, 26)).exists()
    assert s1.generated.filter(date=date(2027, 1, 1)).exists()


def test_move_collection_date_action_requires_post_and_permission():
    waste_type = WasteType.objects.create(name="Grünabfuhr", slug="gruenabfuhr")
    schedule = Schedule.objects.create(
        waste_type=waste_type, weekday=2, starts_on=date(2027, 3, 1), ends_on=date(2027, 3, 31)
    )
    schedule.generate()
    target = schedule.generated.first()
    url = reverse("admin:waste_collectiondate_move_collection_date", args=[target.pk])

    readonly = _staff_with_perms(("waste", "view_collectiondate"))
    editor = _staff_with_perms(("waste", "view_collectiondate"), ("waste", "change_schedule"))
    readonly_client = _client_for(readonly)
    editor_client = _client_for(editor)

    assert editor_client.get(url).status_code == 200
    assert schedule.exceptions.count() == 0

    assert (
        readonly_client.post(url, {"_form_submitted": "on", "new_date": "2027-03-04", "reason": "Feiertag"}).status_code
        == 403
    )
    assert schedule.exceptions.count() == 0

    response = editor_client.post(
        url,
        {"_form_submitted": "on", "new_date": "2027-03-04", "reason": "Feiertag"},
        headers={"HX-Request": "true"},
    )
    assert response.status_code == 204
    assert response.headers["HX-Redirect"] == reverse("admin:waste_collectiondate_changelist")
    assert schedule.exceptions.filter(original_date=target.date, new_date=date(2027, 3, 4)).exists()


def test_generated_collection_date_is_locked_in_admin():
    waste_type = WasteType.objects.create(name="Papier", slug="papier")
    schedule = Schedule.objects.create(
        waste_type=waste_type, weekday=5, starts_on=date(2027, 1, 1), ends_on=date(2027, 1, 31)
    )
    schedule.generate()
    generated = schedule.generated.first()
    standalone = CollectionDate.objects.create(date=date(2027, 1, 10), waste_type=waste_type)

    from django.contrib.admin.sites import AdminSite

    ma = CollectionDateAdmin(CollectionDate, AdminSite())
    assert set(ma.get_readonly_fields(None, generated)) == {"date", "waste_type", "zone", "note"}
    assert ma.has_delete_permission(None, generated) is False
    assert ma.get_readonly_fields(None, standalone) == ()


def test_emergency_message_action_and_singleton_redirect(commune):
    config = SiteConfig.load()
    changelist_url = reverse("admin:core_siteconfig_changelist")
    change_url = reverse("admin:core_siteconfig_change", args=[config.pk])
    action_url = reverse("admin:core_siteconfig_set_emergency_message", args=[config.pk])

    readonly = _staff_with_perms(("core", "view_siteconfig"))
    editor = _staff_with_perms(("core", "view_siteconfig"), ("core", "change_siteconfig"))
    readonly_client = _client_for(readonly)
    editor_client = _client_for(editor)

    # Singleton redirect
    redirect_response = editor_client.get(changelist_url)
    assert redirect_response.status_code == 302
    assert redirect_response["Location"] == change_url

    # GET does not mutate
    assert editor_client.get(action_url).status_code == 200
    assert SiteConfig.load().emergency_message == ""

    # Staff without change permission gets 403
    resp = readonly_client.post(action_url, {"_form_submitted": "on", "emergency_message": "Störung"})
    assert resp.status_code == 403
    assert SiteConfig.load().emergency_message == ""

    # Editor sets emergency message
    response = editor_client.post(
        action_url,
        {"_form_submitted": "on", "emergency_message": "Wasserunterbruch im Zentrum"},
        headers={"HX-Request": "true"},
    )
    assert response.status_code == 204
    assert SiteConfig.load().emergency_message == "Wasserunterbruch im Zentrum"
    assert environment_callback(None) == ["Notfallmeldung aktiv", "danger"]

    # Clearing restores prototype badge
    editor_client.post(action_url, {"_form_submitted": "on", "emergency_message": ""})
    assert SiteConfig.load().emergency_message == ""
    assert environment_callback(None) == ["Prototyp", "info"]


def test_dashboard_and_sidebar_respect_non_superuser_permissions(admin_client, commune):
    superuser_body = admin_client.get(reverse("admin:index")).content.decode()
    assert "apps.core.admin_nav" not in superuser_body
    assert reverse("admin:waste_schedule_changelist") in superuser_body

    no_perm_user = _staff_with_perms()
    notices_user = _staff_with_perms(("notices", "view_notice"), ("notices", "add_notice"))

    no_perm_body = _client_for(no_perm_user).get(reverse("admin:index")).content.decode()
    assert "keine Bearbeitungsbereiche freigegeben" in no_perm_body
    assert "Amtliche Mitteilungen" not in no_perm_body
    assert "Notfallmeldung" not in no_perm_body

    notices_body = _client_for(notices_user).get(reverse("admin:index")).content.decode()
    assert "Amtliche Mitteilungen" in notices_body
    assert "Entsorgung" not in notices_body
    assert "Dienstleistungen" not in notices_body
    assert "Notfallmeldung" not in notices_body


def test_approved_rank7_items_present(admin_client, commune):
    assert ServiceAdmin.conditional_fields == {"action_url": "action != 'contact'"}
    assert BusinessAdmin.autocomplete_fields == ["sessions"]
    assert DocumentInline.tab is True and DocumentInline.show_count is True

    topic, _ = Topic.objects.get_or_create(name="Bauen", slug="bauen")
    service = Service.objects.first()
    service.topics.add(topic)
    service_resp = admin_client.get(reverse("admin:services_service_change", args=[service.pk]))
    assert service_resp.status_code == 200
    service_html = service_resp.content.decode()
    assert 'type="checkbox"' in service_html
    assert 'name="topics"' in service_html
    assert 'x-model.fill="topics"' not in service_html
    assert f'value="{topic.pk}"' in service_html and "checked" in service_html

    css = open("static/css/admin.css", encoding="utf-8").read()
    for attr in ("underlined", "strike", "heading1", "code"):
        assert f'data-trix-attribute="{attr}"' in css


def _notice_data(**kwargs):
    return {
        "kind": "baugesuch",
        "title": "Neubau Carport",
        "body": "",
        "applicant": "Familie Beispiel",
        "location": "Testweg 1",
        "display_place": "Gemeindehaus",
        "published_on": "2027-03-01",
        "deadline": "",
        "public_until": "",
        "contains_personal_data": "on",
        **kwargs,
    }


def test_dates_follow_the_publication_date(admin_client):
    add = reverse("admin:notices_notice_add")
    assert admin_client.post(add, _notice_data()).status_code == 302
    notice = Notice.objects.get()
    assert (notice.deadline, notice.public_until) == (date(2027, 3, 31), date(2027, 4, 30))

    # A later start moves both dates along, so the deadline is never shortened by accident.
    change = reverse("admin:notices_notice_change", args=[notice.pk])
    data = _notice_data(published_on="2027-03-11", deadline="2027-03-31", public_until="2027-04-30")
    assert admin_client.post(change, data).status_code == 302
    notice.refresh_from_db()
    assert (notice.deadline, notice.public_until) == (date(2027, 4, 10), date(2027, 5, 10))

    # Dates entered by hand win.
    data = _notice_data(published_on="2027-03-12", deadline="2027-04-20", public_until="2027-06-01")
    assert admin_client.post(change, data).status_code == 302
    notice.refresh_from_db()
    assert (notice.deadline, notice.public_until) == (date(2027, 4, 20), date(2027, 6, 1))


def test_plain_notice_gets_no_made_up_deadline(admin_client):
    data = _notice_data(kind="andere", applicant="", display_place="")
    assert admin_client.post(reverse("admin:notices_notice_add"), data).status_code == 302
    notice = Notice.objects.get()
    assert notice.deadline is None and notice.public_until == date(2027, 3, 31)


def test_changing_the_kind_removes_hidden_names(admin_client, client):
    notice = _make_notice(is_published=False)
    data = _notice_data(kind="beschluss", is_published="on", published_on=notice.published_on.isoformat())
    data["public_until"] = (timezone.localdate() + timedelta(days=30)).isoformat()
    assert admin_client.post(reverse("admin:notices_notice_change", args=[notice.pk]), data).status_code == 302
    notice.refresh_from_db()
    assert notice.applicant == "" and notice.display_place == ""
    assert "Familie Beispiel" not in client.get(notice.get_absolute_url()).content.decode()


def test_empty_move_dialog_does_not_cancel_a_collection(admin_client):
    waste_type = WasteType.objects.create(name="Karton", slug="karton")
    schedule = Schedule.objects.create(
        waste_type=waste_type, weekday=2, starts_on=date(2027, 3, 1), ends_on=date(2027, 3, 31)
    )
    schedule.generate()
    single = CollectionDate.objects.create(waste_type=waste_type, date=date(2027, 5, 1))
    total = CollectionDate.objects.count()

    def move(target, **data):
        url = reverse("admin:waste_collectiondate_move_collection_date", args=[target.pk])
        return admin_client.post(url, {"_form_submitted": "on", **data})

    for target in (schedule.generated.first(), single):
        assert "ankreuzen" in move(target).content.decode()
    assert "ankreuzen" in move(single, new_date="2027-05-02", cancelled="on").content.decode()
    assert CollectionDate.objects.count() == total and not schedule.exceptions.exists()
    move(schedule.generated.first(), cancelled="on")
    move(single, cancelled="on")
    assert CollectionDate.objects.count() == total - 2


def test_login_leads_to_the_overview(client):
    clerk = _staff_with_perms(("notices", "view_notice"))
    clerk.set_password("ein-langes-passwort")
    clerk.save()
    response = client.post("/admin/login/", {"username": clerk.username, "password": "ein-langes-passwort"})
    assert response["Location"] == "/admin/"


def test_topic_and_site_forms_still_work_together(admin_client, commune):
    from apps.services.models import Topic

    for path in (f"services/topic/{Topic.objects.first().pk}/change/", "core/siteconfig/1/change/"):
        assert admin_client.get(f"/admin/{path}").status_code == 200


def test_overview_only_calls_real_moves_moved(admin_client):
    waste_type = WasteType.objects.create(name="Altpapier", slug="altpapier")
    soon = timezone.localdate() + timedelta(days=2)
    CollectionDate.objects.create(waste_type=waste_type, date=soon, note="gesammelt vom Turnverein")
    page = admin_client.get("/admin/").content.decode()
    assert "Altpapier" in page and "verschoben" not in page.lower().replace("sammeltag verschieben", "")
