import re

import pytest
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import Client

from apps.core.models import LegacyRedirect, SiteConfig
from apps.news.models import Article
from apps.search.engine import indexed_models, search
from apps.services.models import Service

pytestmark = pytest.mark.django_db


def test_every_page_works(client, commune):
    paths = [
        "/",
        "/suche/",
        "/suche/?q=Umzug",
        "/dienstleistungen/",
        "/dienstleistungen/?online=1",
        "/leben/",
        "/entsorgung/",
        "/entsorgung/?alle=1",
        "/politik/",
        "/politik/geschaefte/?q=Budget",
        "/politik/kalender.ics",
        "/mitteilungen/",
        "/mitteilungen/?art=baugesuch",
        "/aktuelles/",
        "/veranstaltungen/",
        "/verwaltung/",
        "/barrierefreiheit/",
        "/datenschutz/",
        "/prototyp/",
        "/theme.css",
        "/robots.txt",
    ]
    paths += [o.get_absolute_url() for m in indexed_models() for o in m.objects.all()]
    for path in paths:
        response = client.get(path)
        assert response.status_code == 200, path
        body = response.content.decode()
        if "text/html" in response["Content-Type"]:
            assert len(re.findall("<h1", body)) == 1, path
            assert "style=" not in body and "onclick" not in body, path


@pytest.mark.parametrize(
    "query,expected",
    [
        ("Umzug", "Umzug melden"),
        ("zügeln", "Umzug melden"),
        ("zuegeln", "Umzug melden"),
        ("adressänd", "Umzug melden"),
        ("Baugesuhc", "Baugesuch einreichen"),
        ("WOHNSITZBESTÄTIGUNG", "Wohnsitz bestätigen lassen"),
        ("müll", "Kehricht"),
    ],
)
def test_search_finds_everyday_words(commune, query, expected):
    assert expected in [r.title for r in search(query)][:3]


@pytest.mark.parametrize("query", ["", " ", "'", "a' OR 1=1 --", "!!!", "&|():*", "<script>", "\\", "x" * 500])
def test_search_survives_odd_input(client, commune, query):
    assert client.get("/suche/", {"q": query}).status_code == 200


def test_unpublished_service_leaves_search(commune, django_capture_on_commit_callbacks):
    service = Service.objects.get(slug="umzug-melden")
    with django_capture_on_commit_callbacks(execute=True):
        service.is_published = False
        service.save()
    assert "Umzug melden" not in [r.title for r in search("Umzug")]


def test_loading_twice_does_not_duplicate(commune):
    before = [m.objects.count() for m in indexed_models()]
    call_command("load_commune", "demo/musterwil", verbosity=0)
    assert [m.objects.count() for m in indexed_models()] == before


def test_html_is_sanitised():
    article = Article.objects.create(
        title="x", body='<p onclick="x()">Hallo<script>alert(1)</script></p><a href="javascript:x()">y</a>'
    )
    article.refresh_from_db()
    assert "script" not in article.body and "onclick" not in article.body


def test_old_addresses_redirect(client, commune):
    LegacyRedirect.objects.create(old_path="/_rte/onlinedienst/1", new_path="/dienstleistungen/umzug-melden/")
    response = client.get("/_rte/onlinedienst/1")
    assert response.status_code == 301 and response["Location"] == "/dienstleistungen/umzug-melden/"
    assert client.get("/gibt-es-nicht/").status_code == 404


def test_password_and_headers(commune, settings):
    settings.SITE_PASSWORD = "geheim-ä"
    client = Client()
    assert client.get("/").status_code == 401
    assert client.get("/admin/login/").status_code == 401
    import base64

    token = base64.b64encode("x:geheim-ä".encode()).decode()
    response = client.get("/", headers={"Authorization": f"Basic {token}"})
    assert response.status_code == 200
    assert "noindex" in response["X-Robots-Tag"] and "script-src 'self'" in response["Content-Security-Policy"]
    assert client.get("/", headers={"Authorization": "Basic %%%"}).status_code == 401


def test_unreadable_colour_is_rejected():
    with pytest.raises(ValidationError):
        SiteConfig(accent="#ffcc00").full_clean()


def test_admin_opens(admin_client, commune):
    for path in (
        "",
        "services/service/",
        "services/service/add/",
        "waste/schedule/",
        "notices/notice/add/",
        "politics/business/",
        "core/siteconfig/1/change/",
    ):
        assert admin_client.get(f"/admin/{path}").status_code == 200, path


def test_endless_series_does_not_block_the_home_page(client, commune):
    from datetime import timedelta

    from django.utils import timezone

    from apps.news.models import Event

    today = timezone.localdate()
    Event.objects.create(title="Jassrunde", starts_on=today - timedelta(days=300), ends_on=today + timedelta(days=900))
    assert "Jassrunde" not in client.get("/").content.decode()
    assert "Jassrunde" in client.get("/veranstaltungen/").content.decode()


def test_short_words_do_not_match_by_accident(commune):
    from apps.news.models import Article
    from apps.search.engine import rebuild

    Article.objects.create(title="Bäume und Hecken")
    rebuild()
    assert not search("Hund")
