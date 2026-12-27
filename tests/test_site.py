import base64
import re

import pytest
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import Client

from apps.core.middleware import SitePasswordMiddleware
from apps.core.models import LegacyRedirect, SiteConfig
from apps.news.models import Article
from apps.search.engine import indexed_models, search
from apps.services.models import Service, Topic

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
        ("beerdigung", "Todesfall"),
        ("kein geld", "Geldsorgen"),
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
    call_command("load_commune", "tests/commune", verbosity=0)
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
        "services/topic/add/",
        "waste/schedule/",
        "notices/notice/add/",
        "politics/business/",
        "core/siteconfig/1/change/",
    ):
        assert admin_client.get(f"/admin/{path}").status_code == 200, path


def test_opening_hours_have_names_for_screen_readers(admin_client, commune):
    page = admin_client.get("/admin/core/siteconfig/1/change/").content.decode()
    for name, label in (("weekday", "Wochentag"), ("opens", "Von"), ("closes", "Bis")):
        assert re.search(rf'name="hours-0-{name}"[^>]*aria-label="{label}"', page), name


def test_editors_can_change_steps_and_groups(admin_client, commune):
    topic = Topic.objects.get(slug="geld")
    url = f"/admin/services/topic/{topic.pk}/change/"
    form = admin_client.get(url).context["adminform"].form
    data = {k: v if v is not None else "" for k, v in form.initial.items()}
    step, groups = topic.steps.get(), list(topic.groups.all())
    data |= {"steps-TOTAL_FORMS": 1, "steps-INITIAL_FORMS": 1, "groups-TOTAL_FORMS": 3, "groups-INITIAL_FORMS": 3}
    data |= {
        "steps-0-id": step.pk,
        "steps-0-topic": topic.pk,
        "steps-0-title": "Rufen Sie uns an",
        "steps-0-position": 0,
    }
    for i, group in enumerate(groups):
        data |= {f"groups-{i}-id": group.pk, f"groups-{i}-topic": topic.pk, f"groups-{i}-name": group.name}
        data |= {f"groups-{i}-position": i, f"groups-{i}-services": [s.pk for s in group.services.all()]}
    assert admin_client.post(url, data).status_code == 302
    assert "Rufen Sie uns an" in admin_client.get(topic.get_absolute_url()).content.decode()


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


def test_debt_leads_to_the_topic_and_not_to_an_event(commune):
    from datetime import timedelta

    from django.utils import timezone

    from apps.news.models import Event
    from apps.search.engine import rebuild

    day = timezone.localdate() + timedelta(days=5)
    Event.objects.create(title="Julia Muster - Schuldig", starts_on=day)
    Event.objects.create(title="Umzug der Fasnacht", starts_on=day)
    Article.objects.create(title="Schulden der Gemeinde sinken")
    Service.objects.create(title="Kind für die Schule anmelden", slug="schule")
    rebuild()
    found = [r.title for r in search("schulden")]
    assert found[0] == "Geldsorgen" and "Kind für die Schule anmelden" not in found
    kinds = [r.kind for r in search("umzug")]
    assert kinds.index("Veranstaltung") > max(kinds.index("Dienstleistung"), kinds.index("Thema"))


def test_an_exact_event_title_still_wins_over_a_passing_mention(commune):
    from django.utils import timezone

    from apps.news.models import Event
    from apps.search.engine import rebuild

    Event.objects.create(title="Laternenfest", starts_on=timezone.localdate())
    rebuild()
    assert search("Laternenfest")[0].title == "Laternenfest"


@pytest.mark.parametrize("query", ["", "xyzqwk"])
def test_empty_search_offers_a_way_on(client, commune, query):
    body = client.get("/suche/", {"q": query}).content.decode()
    assert "Umzug melden" in body and "/dienstleistungen/thema/geld/" in body


def test_live_suggestions_say_how_many(client, commune):
    live = {"HX-Request": "true", "HX-Target": "suchvorschlaege"}
    page = client.get("/suche/", {"q": "umzug"}, headers=live).content.decode()
    assert "<html" not in page and " data-say>" in page and "Vorschl" in page
    assert "data-say>Nichts gefunden<" in client.get("/suche/", {"q": "qqqqzz"}, headers=live).content.decode()


def test_topic_shows_first_steps_and_groups(client, commune):
    topic = Topic.objects.get(slug="geld")
    body = client.get(topic.get_absolute_url()).content.decode()
    order = ["Zuerst", "Das Geld reicht nicht", "tel:+41000000003", "Ich habe Schulden", "Jemand schuldet mir Geld"]
    assert [body.index(text) for text in order] == sorted(body.index(text) for text in order)
    assert "Weitere Dienstleistungen" not in body
    extra = Service.objects.create(title="Budgetberatung", slug="budget")
    extra.topics.add(topic)
    hidden = Service.objects.get(slug="betreibung-einleiten")
    hidden.is_published = False
    hidden.save()
    body = client.get(topic.get_absolute_url()).content.decode()
    assert "Weitere Dienstleistungen" in body and "Budgetberatung" in body
    assert "Jemand schuldet mir Geld" not in body


def test_service_shows_each_way_with_its_own_price(client, commune):
    body = client.get("/dienstleistungen/betreibungsauszug-bestellen/").content.decode()
    assert "Auszug online bestellen" in body and "Kosten: 15 Franken" in body
    assert body.index("Am Schalter") < body.index("Pass oder ID") < body.index("17 Franken")


def test_service_keeps_the_topic_people_came_from(client, commune):
    path = "/dienstleistungen/betreibungsauszug-bestellen/"
    crumbs = {
        q: re.search('class="crumbs">(.*?)</p>', client.get(path + q).content.decode())[1] for q in ("", "?thema=geld")
    }
    assert "thema/ausweise/" in crumbs[""] and "thema/geld/" in crumbs["?thema=geld"]
    assert client.get(path + "?thema=gibt-es-nicht").status_code == 200


def test_service_with_nothing_but_a_title_is_complete(client, commune):
    service = Service.objects.create(title="Hund anmelden", slug="hund")
    body = client.get(service.get_absolute_url()).content.decode()
    assert "tel:+41000000000" in body and "So geht es" not in body and "Fragen?" in body


@pytest.mark.parametrize(
    "now,text",
    [
        ("2027-03-01 10:00", "Jetzt offen bis 11.30 Uhr"),
        ("2027-03-01 12:00", "Geschlossen, öffnet heute um 14.00 Uhr"),
        ("2027-03-01 20:00", "Geschlossen, öffnet morgen um 09.00 Uhr"),
        ("2027-03-05 20:00", "Geschlossen, öffnet am Montag um 09.00 Uhr"),
    ],
)
def test_opening_status_names_the_next_time(commune, now, text):
    from datetime import datetime

    from django.utils import timezone

    moment = timezone.make_aware(datetime.fromisoformat(now))
    assert SiteConfig.load().opening_status(moment)["text"] == text


def test_no_opening_hours_is_fine(db):
    assert SiteConfig.load().opening_status()["text"] == "Zurzeit geschlossen"


def test_phone_numbers_in_text_become_links_and_html_stays_text():
    from apps.core.templatetags.ui import phone_links

    assert phone_links("<b> +41 62 835 19 28") == '&lt;b&gt; <a href="tel:+41628351928">+41 62 835 19 28</a>'


def test_huge_requests_are_refused_before_anything_is_read(commune, settings):
    settings.MAX_REQUEST_BYTES = 1000

    class Unread:
        def read(self, *args):
            raise AssertionError("The body was read")

        readline = read

    facts = {"CONTENT_TYPE": "multipart/form-data; boundary=x", "HTTP_COOKIE": f"csrftoken={'a' * 32}"}
    client = Client(enforce_csrf_checks=True)
    for path in ("/", "/mitteilungen/ausgaben/pruefen/"):
        answer = client.generic("POST", path, CONTENT_LENGTH="1001", **{**facts, "wsgi.input": Unread()})
        assert answer.status_code == 413


def test_the_password_of_a_preview_cannot_be_tried_endlessly(commune, settings, monkeypatch):
    settings.SITE_PASSWORD = "geheim"
    monkeypatch.setattr(SitePasswordMiddleware, "WRONG_PER_HOUR", 3)
    cache.clear()

    def ask(password, ip="192.0.2.1"):
        token = base64.b64encode(f"x:{password}".encode()).decode()
        return Client(REMOTE_ADDR=ip).get("/robots.txt", headers={"Authorization": f"Basic {token}"}).status_code

    assert ask("geheim") == 200
    assert [ask("falsch") for _ in range(4)] == [401, 401, 401, 429]
    assert ask("geheim") == 429 and ask("geheim", "192.0.2.2") == 200
