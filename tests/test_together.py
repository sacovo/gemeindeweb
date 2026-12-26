"""Rules that only matter where two apps meet."""

from datetime import timedelta

import pytest
from django.contrib.auth.models import Group, User
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import SecurityEvent
from apps.accounts.roles import ROLE_PRESETS, _resolve_permission, sync_roles
from apps.core.models import SiteConfig
from apps.forms.models import FormDefinition
from apps.notices.models import Notice
from apps.publications.models import Issue

pytestmark = pytest.mark.django_db


def person(name, *roles):
    user = User.objects.create_user(name, password="ein-langes-passwort", is_staff=True)
    user.groups.set(Group.objects.filter(name__in=roles))
    client = Client()
    client.force_login(user)
    return user, client


def user_data(user, *roles):
    data = {"username": user.username, "is_active": "on", "is_staff": "on"}
    data |= {"date_joined_0": "2026-01-01", "date_joined_1": "12:00:00"}
    return data | {"groups": list(Group.objects.filter(name__in=roles).values_list("pk", flat=True))}


def test_every_permission_in_the_roles_exists():
    missing = [p for preset in ROLE_PRESETS for p in preset["permissions"] if not _resolve_permission(p)]
    assert missing == []


def test_administration_gives_roles_to_others_but_not_to_itself():
    sync_roles()
    boss, client = person("leitung", "Administration")
    clerk, _ = person("neu")
    url = reverse("admin:auth_user_change", args=[clerk.pk])
    assert client.post(url, user_data(clerk, "Kanzlei")).status_code == 302
    assert list(clerk.groups.values_list("name", flat=True)) == ["Kanzlei"]
    assert SecurityEvent.objects.filter(user=clerk, actor=boss, kind="roles_changed").exists()
    # Still manageable afterwards, although the clerk now may do things the administration may not.
    assert client.post(url, user_data(clerk, "Entsorgung")).status_code == 302
    own = reverse("admin:auth_user_change", args=[boss.pk])
    client.post(own, user_data(boss, "Administration", "Kanzlei"))
    assert list(boss.groups.values_list("name", flat=True)) == ["Administration"]


def test_special_roles_stay_with_the_superuser():
    sync_roles()
    _, client = person("leitung", "Administration")
    special = Group.objects.create(name="Sonderrechte")
    special.permissions.add(_resolve_permission("notices.publish_notice"))
    clerk, _ = person("neu")
    url = reverse("admin:auth_user_change", args=[clerk.pk])
    assert "Sonderrechte" not in client.get(url).content.decode()
    client.post(url, user_data(clerk, "Sonderrechte"))
    assert not clerk.groups.exists()
    # Someone who already has such a role is out of reach, so that it cannot get lost by accident.
    clerk.groups.add(special)
    assert client.post(url, user_data(clerk, "Entsorgung")).status_code == 403
    assert list(clerk.groups.values_list("name", flat=True)) == ["Sonderrechte"]


def test_only_superusers_decide_what_a_role_may_do():
    sync_roles()
    _, client = person("leitung", "Administration")
    group = Group.objects.get(name="Kanzlei")
    before = group.permissions.count()
    response = client.post(reverse("admin:auth_group_change", args=[group.pk]), {"name": "Kanzlei", "permissions": []})
    assert response.status_code == 403 and group.permissions.count() == before


def test_an_issue_does_not_bypass_the_second_person():
    sync_roles()
    SiteConfig.objects.update_or_create(pk=1, defaults={"four_eyes_notices": True})
    author, author_client = person("autorin", "Kanzlei")
    _, second = person("zweite", "Kanzlei")
    today = timezone.localdate()
    notice = Notice.objects.create(
        kind="andere", title="Hinweis", contains_personal_data=False, published_on=today, updated_by=author
    )
    issue = Issue.objects.create(date=today + timedelta(days=1))
    issue.notices.add(notice)
    url = reverse("admin:publications_issue_publish_issue", args=[issue.pk])
    assert "zweite Person" in author_client.get(url).content.decode()
    author_client.post(url, {"_form_submitted": "on"})
    issue.refresh_from_db()
    assert issue.published_at is None
    second.post(url, {"_form_submitted": "on"})
    issue.refresh_from_db()
    notice.refresh_from_db()
    assert issue.published_at and notice.published_by.username == "zweite"


def test_form_drafts_need_the_second_factor_too(settings):
    settings.ADMIN_REQUIRE_2FA = True
    sync_roles()
    draft = FormDefinition.objects.create(title="Entwurf", slug="entwurf", personal_data="no", is_published=False)
    _, client = person("redaktion", "Redaktion")
    assert client.get(draft.get_absolute_url()).status_code == 404
    settings.ADMIN_REQUIRE_2FA = False
    assert client.get(draft.get_absolute_url()).status_code == 200


def test_every_role_opens_the_overview():
    sync_roles()
    for preset in ROLE_PRESETS:
        _, client = person(preset["slug"], preset["name"])
        assert client.get("/admin/").status_code == 200, preset["name"]


def test_page_previews_need_the_second_factor_too(settings):
    from apps.pages.models import Page

    settings.ADMIN_REQUIRE_2FA = True
    sync_roles()
    page = Page.objects.create(title="Entwurf", slug="entwurf")
    _, client = person("redaktion", "Redaktion")
    response = client.get(reverse("page_preview", args=[page.pk]))
    assert response.status_code == 302 and "/admin/2fa/" in response["Location"]
    settings.ADMIN_REQUIRE_2FA = False
    assert client.get(reverse("page_preview", args=[page.pk])).status_code == 200


def test_search_engines_keep_no_names(client):
    from apps.news.models import Article

    SiteConfig.objects.update_or_create(pk=1, defaults={"is_prototype": False})
    today = timezone.localdate()
    named = Article.objects.create(title="Rosa Ruchti", personal_data="yes", delete_on=today + timedelta(days=9))
    plain = Article.objects.create(title="Neue Brücke", personal_data="no")
    notice = Notice.objects.create(
        kind="baugesuch", title="Carport", is_published=True, public_until=today + timedelta(days=9)
    )
    for obj in (named, notice):
        response = client.get(obj.get_absolute_url())
        assert "noindex" in response["X-Robots-Tag"] and "no-store" in response["Cache-Control"]
    assert "X-Robots-Tag" not in client.get(plain.get_absolute_url())


def test_assistants_get_nothing_in_doubt(client):
    """Content from before the question was asked, and agendas, for which it is never asked."""
    from apps.news.assistant import tool_list_news
    from apps.news.models import Article
    from apps.politics.assistant import tool_get_session
    from apps.politics.models import Session

    site, _ = SiteConfig.objects.update_or_create(pk=1, defaults={"modules": ["assistants"]})
    request = client.get("/").wsgi_request
    Article.objects.create(title="Rosa Ruchti wird 100")
    Article.objects.create(title="Neue Brücke", personal_data="no")
    news = tool_list_news(request, site, {})["structuredContent"]
    assert "Brücke" in str(news) and "Ruchti" not in str(news)
    agenda = "<p>1. Einbürgerung von Rosa Ruchti, geboren am 3. Mai 1990, Dorfstrasse 4, 5610 Musterwil</p>"
    Session.objects.create(title="Sitzung", starts_at=timezone.now() + timedelta(days=3), agenda=agenda)
    session = tool_get_session(request, site, {})["structuredContent"]
    assert "Sitzung" in str(session) and "Ruchti" not in str(session)


def test_building_application_links_to_the_right_parcel_only(demo, client):
    from apps.permits.hooks import parcel_link

    SiteConfig.objects.update(modules=["parcel", "permits"])
    link = parcel_link("Dorfstrasse 1", "")
    assert client.get(link["url"]).status_code == 200
    assert "Dorfstrasse 1" in client.get(link["url"]).content.decode()
    # A whole street is not a parcel, and neither is something unknown.
    assert parcel_link("Dorfstrasse", "") is None and parcel_link("Nirgendsweg 7", "99999") is None
    SiteConfig.objects.update(modules=["permits"])
    assert parcel_link("Dorfstrasse 1", "") is None


def test_corrected_3d_data_shows_without_a_restart(tmp_path):
    import os

    from apps.view3d import data

    for text in ("alt", "neu"):
        part = tmp_path / "part"
        part.write_text(f'{{"description": "{text}"}}')
        os.utime(part, (0, 0))
        part.replace(tmp_path / "manifest.json")
        assert data.read(tmp_path / "manifest.json")["description"] == text


def test_address_suggestions_for_the_building_forms(demo, client):
    from apps.permits import hooks

    SiteConfig.objects.update(modules=["parcel", "permits"])
    url = hooks.address_search()
    found = client.post(url, {"q": "Dorfstrasse 1"}).json()["rows"]
    assert found[0]["value"] == "Dorfstrasse 1" and found[0]["parcel"]
    assert client.post(url, {"q": "D"}).json() == {"rows": [], "missing": ""}
    # By GET the text would end up in logs.
    response = client.get(url, {"q": "Dorfstrasse 1"})
    assert response.status_code == 405
    assert url in client.get("/baugesuch/vorpruefung/").content.decode()
    # What we suggest leads to one clear parcel.
    assert hooks.parcel_link(found[0]["value"], found[0]["parcel"])
    SiteConfig.objects.update(modules=["permits"])
    assert hooks.address_search() == "" and client.post(url, {"q": "Dorfstrasse 1"}).status_code == 404


def test_assistants_may_ask_about_one_parcel(demo, client, monkeypatch):
    from apps.geo import assistant

    request, site = client.get("/").wsgi_request, SiteConfig.load()

    def ask(query):
        return assistant.tool_get_parcel(request, site, {"address_or_number": query})["structuredContent"]

    one = ask("Beispielweg 4")
    assert one["parcel"]["zones"] and "darf" in one["note"] and "egrid" in one["parcel"]
    # A street is a choice, not an answer.
    assert ask("Beispielweg")["parcel"] is None and len(ask("Beispielweg")["choices"]) > 1
    assert ask("Nirgendsweg 99")["choices"] == []
    # Above the limit, only what we already have. Nobody has asked for this parcel before.
    monkeypatch.setattr(assistant, "FOR_ALL", 0)
    assert assistant._may_look_up(request, "CH000000000000") is False


def test_the_commune_decides_how_long_open_uploads_stay(db):
    from apps.pages.models import Media

    SiteConfig.objects.update_or_create(pk=1, defaults={"upload_answer_days": 20})
    Media.objects.create(kind="pdf", title="Offen", personal_data="")
    Media.objects.update(uploaded_at=timezone.now() - timedelta(days=19))
    assert not Media.objects.unfinished().exists()
    SiteConfig.objects.update(upload_answer_days=10)
    assert Media.objects.unfinished().exists()


def test_provisional_results_say_so(demo, client):
    from apps.votes.models import Proposal

    word = "noch als provisorisch"
    new, old = (
        Proposal.objects.filter(level="national", is_provisional=value).order_by("-day__date").first()
        for value in (True, False)
    )
    assert word in client.get(new.get_absolute_url()).content.decode()
    assert word not in client.get(old.get_absolute_url()).content.decode()
