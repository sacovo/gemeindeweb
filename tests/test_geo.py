"""All answers are recorded, shortened and stripped of real names, numbers and places. Nothing here uses the network."""

import io
import json
import sqlite3
import zipfile
from datetime import date, timedelta
from pathlib import Path

import pytest
from django.contrib.auth.models import Permission, User
from django.core.exceptions import ValidationError
from django.core.management import CommandError, call_command
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from apps.core.middleware import CSP
from apps.core.models import SiteConfig
from apps.geo import client as http
from apps.geo import hazards, oereb, parcels, register, tasks, tokens
from apps.geo.geometry import covered, intersects, polygons
from apps.geo.models import Address, GeoState, HazardArea, ParcelExtract, validate_service
from apps.geo.search import normalise, search
from apps.notices.models import Notice

pytestmark = pytest.mark.django_db
FOLDER = Path(__file__).parent / "geo"
A, B = "CH000000000101", "CH000000000102"
E0, N0 = 2_600_000, 1_200_000
SERVICE = "https://geo.example.org/oereb"


def square(x, y, size=100):
    return [[[E0 + x, N0 + y], [E0 + x + size, N0 + y], [E0 + x + size, N0 + y + size], [E0 + x, N0 + y + size]]]


class Web:
    """Stands in for every other server. Unknown addresses fail the test."""

    def __init__(self):
        self.answers, self.calls = {}, []

    def __call__(self, host, path, headers, timeout, limit):
        self.calls.append((host, path, headers))
        for start, answer in self.answers.items():
            if (host + path).startswith(start):
                if isinstance(answer, Exception):
                    raise answer
                return answer if isinstance(answer, http.Answer) else http.Answer(200, answer)
        raise AssertionError(f"unexpected request to {host}")


@pytest.fixture(autouse=True)
def web(monkeypatch):
    fake = Web()
    monkeypatch.setattr(http, "_send", fake)
    monkeypatch.setattr(http.socket, "create_connection", lambda *a, **k: pytest.fail("network"))
    monkeypatch.setattr(hazards, "PAUSE", 0)
    monkeypatch.setattr(parcels, "WAIT", 0)
    from django.core.cache import cache

    cache.clear()
    return fake


def address(egid, street, number, egrid=A, parcel="41", x=50, y=50):
    row = [egid, 0, street, number, 4999, "Beispielwil", E0 + x, N0 + y, None, None, egrid, parcel]
    result = register.to_address(row)
    result.save()
    return result


@pytest.fixture
def place(commune):
    """A commune with a few addresses and a cantonal service."""
    SiteConfig.objects.update(modules=["parcel"], bfs_number=9999)
    GeoState(bfs_number=9999, service_url=SERVICE, canton="XX", bbox=[E0 - 500, N0 - 500, E0 + 500, N0 + 500]).save()
    address(1, "Büelstrasse", "1")
    address(2, "Büelstrasse", "12a")
    address(3, "Büelstrasse", "120", B, "0042", 250, 250)
    address(4, "Alte Mühlegasse", "3", B, "0042", 250, 250)
    address(5, "Kirchweg", "2", "", "")
    return GeoState.load()


def outline_answer(egrid=A, x=0, y=0):
    feature = {
        "properties": {"egris_egrid": egrid},
        "geometry": {"type": "Polygon", "coordinates": square(x, y)},
    }
    return json.dumps({"results": [feature]}).encode()


@pytest.fixture
def canton(place, web):
    web.answers = {
        f"geo.example.org/oereb/extract/xml/?EGRID={A}": (FOLDER / "extract_a.xml").read_bytes(),
        f"geo.example.org/oereb/extract/xml/?EGRID={B}": (FOLDER / "extract_b.xml").read_bytes(),
        "api3.geo.admin.ch/rest/services/api/MapServer/find": outline_answer(),
        "wms.geo.admin.ch/": b"\xff\xd8\xff-image",
    }
    return web


def detail(browser, egrid=A):
    return browser.get(reverse("parcel_detail", args=[tokens.make(egrid)]))


# Search


@pytest.mark.parametrize(
    ("query", "titles"),
    [
        ("Büelstrasse 1", ["Büelstrasse 1"]),
        ("buelstr. 1", ["Büelstrasse 1"]),
        ("BUEELSTRASSE 1", ["Büelstrasse 1"]),
        ("Büelstrase 1, 4999 Beispielwil", ["Büelstrasse 1"]),
        ("Büelstrasse 1 Beispielwil", ["Büelstrasse 1"]),
        ("büelstrasse 12", ["Büelstrasse 12a"]),
        ("Büelstrasse 12 A", ["Büelstrasse 12a"]),
        ("büelstrasse", ["Büelstrasse 1", "Büelstrasse 12a", "Büelstrasse 120"]),
        ("alte mülegase", ["Alte Mühlegasse 3"]),
        ("42", ["Grundstück Nr. 0042"]),
        ("Parzelle 0042", ["Grundstück Nr. 0042"]),
        (A, ["Grundstück Nr. 41"]),
        ("Kirchweg 2", ["Kirchweg 2"]),
        ("Zürichstrasse", []),
        ("%", []),
        ("1' OR 1=1 --", []),
        ("x" * 5000, []),
    ],
)
def test_search_forgives(place, query, titles):
    assert [r["title"] for r in search(query)["rows"]] == titles


def test_unknown_house_number_is_named(place):
    found = search("Büelstrasse 77")
    assert found["missing"] == "77" and len(found["rows"]) == 3


def test_normalise():
    assert normalise("Bahnhofstraße") == normalise("BAHNHOFSTR.") == "bahnhofstr"


def test_typed_text_stays_out_of_addresses(client, canton):
    assert client.get("/grundstueck/").status_code == 200
    answer = client.post("/grundstueck/", {"q": "Büelstrasse 1"})
    assert answer.status_code == 302
    assert "strasse" not in answer.url and A not in answer.url
    assert not canton.calls, "searching must not ask anybody"
    page = client.post("/grundstueck/", {"q": "Büelstrasse"})
    assert page.status_code == 200 and "Büelstrasse 12a" in page.content.decode()
    assert "noindex" in page["X-Robots-Tag"] and "no-store" in page["Cache-Control"]
    assert not page.cookies and page["Content-Security-Policy"] == CSP


def test_live_suggestions(client, place):
    page = client.post("/grundstueck/", {"q": "büel"}, headers={"HX-Request": "true"}).content.decode()
    assert page.count("<li>") == 3 and "<html" not in page and "data-say>3 Vorschläge" in page
    form = client.get("/grundstueck/").content.decode()
    assert 'method="post"' in form and "hx-post" in form and "hx-get" not in form


def test_address_without_parcel_leads_nowhere(client, place):
    page = client.post("/grundstueck/", {"q": "Kirchweg 2"}).content.decode()
    assert "fehlt im Register die Grundstücknummer" in page


def test_module_off_means_no_page(client, place):
    SiteConfig.objects.update(modules=[])
    assert client.get("/grundstueck/").status_code == 404
    assert detail(client).status_code == 404
    assert client.get(reverse("parcel_map", args=[tokens.make(A)])).status_code == 404
    assert "grundstueck" not in client.get("/dienstleistungen/").content.decode()


def test_data_of_another_commune_is_not_shown(client, place):
    SiteConfig.objects.update(bfs_number=1234)
    assert "Noch keine Daten" in client.post("/grundstueck/", {"q": "Büelstrasse 1"}).content.decode()
    assert detail(client).status_code == 410


# Links


def test_links_are_opaque_and_expire(client, canton, monkeypatch):
    token = tokens.make(A)
    assert A not in token and tokens.read(token) == A and tokens.make(A) != token
    assert tokens.read(token[:-3] + "abc") is None and tokens.read("ü") is None
    monkeypatch.setattr(tokens, "MAX_AGE", -1)
    assert client.get(reverse("parcel_detail", args=[token])).status_code == 410


def test_only_parcels_of_the_commune(client, canton):
    assert detail(client, "CH000000000999").status_code == 410
    assert not canton.calls


# The extract


def test_extract_with_its_own_words(client, canton):
    page = detail(client).content.decode()
    for text in (
        "Zone für öffentliche Bauten und Anlagen [OEBA]",
        "Gilt für fast das ganze Grundstück.",
        "weniger als 1 % der Fläche",
        "Gebäude mit Substanzschutz",
        "Empfindlichkeitsstufe III",
        "Noch ohne Daten:</strong> Gewässerraum",
        "Rechtlich massgebend sind die verlinkten Pläne und Vorschriften",
        "Der Auszug hat rein informativen Charakter",
        "3. November 2026",
        f"{SERVICE}/extract/pdf/?EGRID={A}&amp;LANG=de",
    ):
        assert text in page, text
    assert "Die Gefahrenkarte steht uns nicht zur Verfügung. Das heisst nicht, dass es keine Gefahr gibt." in page
    assert page.index("dient der Information") < page.index("Zone und Nutzung")
    assert 'style="' not in page


def test_second_canton_with_other_themes():
    data = oereb.parse((FOLDER / "extract_b.xml").read_bytes(), B)
    found = oereb.sections(data)
    assert oereb.zones(data) == ["LWZ"]
    assert {e["text"] for e in found["hazard"]["entries"]} >= {"Erhebliche Gefährdung", "Mittlere Gefährdung"}
    assert not found["noise"]["entries"] and found["noise"]["clear"]
    assert found["other"]["no_data"] == ["Gesicherte öffentliche Leitungen"]
    assert len(data["disclaimers"]) == 7


def test_topic_that_is_missing_in_the_extract_is_unknown():
    data = oereb.parse((FOLDER / "extract_a.xml").read_bytes(), A)
    data["restrictions"] = [
        r for r in data["restrictions"] if "Substanz" not in r["text"] and "Kultur" not in r["text"]
    ]
    assert oereb.sections(data)["heritage"]["unlisted"]


@pytest.mark.parametrize(
    ("legend", "key"),
    [("Gefahrenzone (Beispielwil)", "hazard"), ("HWZ 1 (Fliesstiefen bis 0.5 m)", "hazard"), ("Hofbaulinien", "lines")],
)
def test_entries_hidden_in_the_zoning_plan(legend, key):
    theme = {"code": "ch.Nutzungsplanung", "subcode": "", "text": "Nutzungsplanung"}
    assert oereb.topic(theme, legend) == key and oereb.topic(theme) == "zone"


def test_unclear_extracts_are_refused():
    good = (FOLDER / "extract_a.xml").read_text()
    entity = '<!DOCTYPE x [<!ENTITY a SYSTEM "file:///etc/passwd">]>'
    for bad in (
        "",
        "<html/>",
        good[:4000],
        good.replace("?>", f"?>{entity}", 1),
        good.replace(A, B),
        good.replace("ConcernedTheme", "Something"),
        good.replace("RestrictionOnLandownership", "Something"),
    ):
        with pytest.raises(http.SourceError):
            oereb.parse(bad.encode(), A)
    with pytest.raises(http.SourceError):
        oereb.parse(good.encode("utf-16"), A)


def test_only_web_links_survive():
    assert oereb.safe_url("https://example.org/a;https://example.org/b") == "https://example.org/a"
    for bad in ("javascript:alert(1)", "data:text/html,x", "//example.org", "https://a@example.org", "https:///x", " "):
        assert oereb.safe_url(bad) == ""
    text = (FOLDER / "extract_a.xml").read_text().replace("https://example.org/", "javascript:alert(1)//")
    assert not oereb.laws(oereb.parse(text.encode(), A))


def test_extract_is_asked_for_once_a_day(client, canton):
    detail(client)
    count = len(canton.calls)
    detail(client)
    assert len(canton.calls) == count == 2
    ParcelExtract.objects.update(fetched_at=timezone.now() - timedelta(hours=25))
    detail(client)
    assert len(canton.calls) == 4


def test_failure_never_reads_as_nothing(client, canton):
    canton.answers = {"geo.example.org": TimeoutError()}
    page = detail(client).content.decode()
    assert "Im Moment kein Auszug" in page and "Das heisst nicht, dass keine gelten" in page
    assert "Im Auszug steht dazu nichts" not in page and "extract/pdf" in page
    assert len(canton.calls) == 1
    # A service that is down is left alone for a while.
    detail(client, B)
    assert len(canton.calls) == 1 and GeoState.load().service_error


def test_older_copy_is_better_than_nothing(client, canton):
    detail(client)
    ParcelExtract.objects.update(fetched_at=timezone.now() - timedelta(days=2))
    canton.answers = {"geo.example.org": answer_with(429)}
    page = detail(client).content.decode()
    assert "Kein neuer Auszug" in page and "Zone und Nutzung" in page
    assert GeoState.load().paused_until > timezone.now() + timedelta(minutes=10)
    ParcelExtract.objects.update(fetched_at=timezone.now() - timedelta(days=8))
    assert "Zone und Nutzung" not in detail(client).content.decode()


def answer_with(status, body=b"", headers=None):
    return http.Answer(status, body, headers or {})


def test_parcel_without_extract(client, canton):
    canton.answers["geo.example.org/oereb/extract/xml/?EGRID=" + A] = answer_with(204)
    page = detail(client).content.decode()
    assert "keinen Auszug" in page and not GeoState.load().paused_until


def test_visitors_cannot_use_us_to_query_the_canton(client, canton, monkeypatch):
    monkeypatch.setattr("apps.geo.views.LOOKUPS", 1)
    detail(client)
    count = len(canton.calls)
    assert "viele Grundstücke" in detail(client, B).content.decode()
    assert len(canton.calls) == count
    assert "Zone und Nutzung" in detail(client).content.decode()


def test_old_extracts_are_deleted(place):
    SiteConfig.objects.update(modules=[])
    for egrid, days in ((A, 8), (B, 1)):
        ParcelExtract.objects.create(egrid=egrid, data={}, fetched_at=timezone.now() - timedelta(days=days))
    tasks.nightly()
    assert list(ParcelExtract.objects.values_list("egrid", flat=True)) == [B]


def test_map_comes_from_us(client, canton):
    page = detail(client).content.decode()
    assert "<path d=" in page and "wms.geo" not in page
    url = reverse("parcel_map", args=[tokens.make(A)])
    image = client.get(url)
    assert image["Content-Type"] == "image/jpeg" and image.content.startswith(b"\xff\xd8")
    count = len(canton.calls)
    client.get(url)
    assert len(canton.calls) == count
    ParcelExtract.objects.update(map_image=None)
    canton.answers["wms.geo.admin.ch/"] = b"<ServiceException/>"
    assert client.get(url).status_code == 404


# Hazards


def survey(**stands):
    values = {column: hazards.COMPLETE for p in hazards.PROCESSES.values() for column in p["parts"]}
    return values | stands


def feature(properties, rings):
    return properties, polygons({"type": "Polygon", "coordinates": rings})


def areas(*water, stand=None, place=None):
    survey_area = place or square(-400, -400, 900)
    layers = {kind: [] for kind in hazards.PROCESSES} | {"survey": [feature(stand or survey(), survey_area)]}
    layers["water"] = [feature({"gefahrenstufe": level}, rings) for level, rings in water]
    hazards.store(layers)


PARCEL = [[[tuple(p) for p in ring] for ring in square(0, 0)]]


def test_three_answers_are_kept_apart(place):
    stand = survey(erhebungsstand_hangmure="beurteilt_UND_in_Abklaerung", erhebungsstand_eisschlag="nicht_beurteilt")
    areas(("mittel", square(90, 90)), ("gering", square(50, 50)), ("erheblich", square(300, 300)), stand=stand)
    found = hazards.check(place, A, PARCEL)
    assert [(h["name"], h["levels"]) for h in found["present"]] == [
        ("Hochwasser", ["mittlere Gefährdung", "geringe Gefährdung"])
    ]
    assert "Fliesslawine" in found["clear"] and "Überschwemmung" not in found["clear"]
    assert {h["reason"]: h["names"] for h in found["open"]} == {
        "in Abklärung": ["Hangmure (rutschender Schlamm)"],
        "nicht beurteilt": ["Eisschlag"],
    }


@pytest.mark.parametrize("stand", [*hazards.OPEN, "", "etwas Neues"])
def test_only_a_complete_survey_counts_as_no_hazard(place, stand):
    areas(stand=survey(erhebungsstand_ueberschwemmung=stand))
    assert "Überschwemmung" not in hazards.check(place, A, PARCEL)["clear"]


def test_no_hazard_needs_proof_for_the_whole_parcel(place):
    areas(("nicht_gefaehrdet", square(-50, -50, 300)))
    assert "Überschwemmung" in hazards.check(place, A, PARCEL)["clear"]
    areas(place=square(-50, -50, 120))
    assert not hazards.check(place, A, PARCEL)["clear"]
    areas(place=[*square(-50, -50, 300), *square(40, 40, 20)])
    assert not hazards.check(place, A, PARCEL)["clear"], "a hole in the survey"
    HazardArea.objects.filter(kind="survey").delete()
    areas(("gering", square(300, 300)))
    HazardArea.objects.filter(kind="survey").delete()
    assert not hazards.check(place, A, PARCEL)["clear"]


def test_unknown_level_is_still_a_hazard(place):
    areas(("neue_stufe", square(50, 50)))
    assert hazards.check(place, A, PARCEL)["present"][0]["levels"] == ["Gefährdung ohne Angabe der Stufe"]


def test_without_outline_only_hazards_at_buildings(place):
    areas(("erheblich", square(40, 40, 20)))
    found = hazards.check(place, A, [])
    assert found["present"] and not found["clear"]
    areas()
    found = hazards.check(place, A, [])
    assert not found["present"] and not found["clear"] and found["open"]


def test_beyond_the_loaded_extent_nothing_is_clear(place):
    areas()
    place.bbox = [E0 + 300, N0 + 300, E0 + 400, N0 + 400]
    assert not hazards.check(place, A, PARCEL)["clear"]


def test_no_hazard_data_is_unknown(place):
    assert not hazards.check(place, A, PARCEL)["known"]


def test_geometry():
    a, b = PARCEL[0], polygons({"type": "Polygon", "coordinates": square(20, 20, 10)})[0]
    assert intersects(a, b) and intersects(b, a)
    assert not intersects(a, polygons({"type": "Polygon", "coordinates": square(101, 0)})[0])
    cross = [[(E0 - 10, N0 + 40), (E0 + 110, N0 + 40), (E0 + 110, N0 + 60), (E0 - 10, N0 + 60)]]
    assert intersects(a, cross), "no corner of one lies in the other"
    assert covered(b, [a]) and not covered(a, [b])
    with pytest.raises(ValueError):
        polygons({"type": "Point", "coordinates": [1, 2]})


def collection(*features, matched=None):
    rows = [
        {"type": "Feature", "properties": p, "geometry": {"type": "Polygon", "coordinates": rings}}
        for p, rings in features
    ]
    return json.dumps({"type": "FeatureCollection", "numberMatched": matched or len(rows), "features": rows}).encode()


def hazard_web(web, **changes):
    service = {"canton": "XX", "updated_at": "2026-05-04T01:02:03", "publication_data": "Frei erhältlich"}
    start = "geodienste.ch/db/gefahrenkarten_v1_3_0/deu?SERVICE=WFS&VERSION=2.0.0&REQUEST=GetFeature&TYPENAMES=ms%3A"
    web.answers = {
        "www.geodienste.ch/": json.dumps({"services": [service | changes.pop("service", {})]}).encode(),
        f"{start}erhebungsgebiet": collection((survey(), square(-400, -400, 900))),
        f"{start}gefahrengebiet_wasser": changes.pop("water", collection(({"gefahrenstufe": "gering"}, square(0, 0)))),
        start: collection(),
    }


def test_hazards_are_loaded_once(place, web):
    hazard_web(web)
    hazards.update(place, "XX")
    assert HazardArea.objects.count() == 2 and GeoState.load().hazards_date == date(2026, 5, 4)
    assert len(web.calls) == 6
    hazards.update(place, "XX")
    assert len(web.calls) == 7, "only the date is checked again"


@pytest.mark.parametrize(
    "changes",
    [
        {"water": collection(({"gefahrenstufe": "gering"}, square(0, 0)), matched=5000)},
        {"water": http.Unreachable("weg")},
        {"water": b"<xml/>"},
        {"service": {"publication_data": "Freigabe erforderlich"}},
        {"service": {"canton": "YY"}},
    ],
)
def test_last_good_hazards_stay(place, web, changes):
    areas(("erheblich", square(0, 0)))
    hazard_web(web, **changes)
    hazards.update(place, "XX")
    assert HazardArea.objects.filter(level="erheblich").exists() and GeoState.load().hazards_error


# The register


def archive(rows, name="data.sqlite", bfs=9999):
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE building (EGID, GGDENR, EGRID, LPARZ, GKODE, GKODN, GSTAT, GEXPDAT, GBAUJ, GENH1)")
    db.execute(
        "CREATE TABLE entrance (EGID, EDID, STRNAME, DEINR, DPLZ4, DPLZNAME, DKODE, DKODN, STRSP, "
        "PRIMARY KEY(EGID, STRSP))"
    )
    for egid, street, status in rows:
        db.execute(
            "INSERT INTO building VALUES (?, ?, ?, '7', ?, ?, ?, '2026-12-01', 1950, 7530)",
            [egid, bfs, A, E0, N0, status],
        )
        for language in (9901, 9902):
            db.execute(
                "INSERT INTO entrance VALUES (?, 0, ?, ?, 4999, 'Beispielwil', ?, ?, ?)",
                [egid, street, str(egid), E0, N0, language],
            )
    box = io.BytesIO()
    with zipfile.ZipFile(box, "w", zipfile.ZIP_DEFLATED) as file:
        file.writestr(name, db.serialize())
    return box.getvalue()


def test_import_takes_only_what_the_search_needs(place, web):
    rows = [(i, "Neuweg", 1004) for i in range(1, 11)] + [(99, "Abgebrochen", 1007)]
    web.answers = {"public.madd.bfs.admin.ch/9999.zip": answer_with(200, archive(rows), {"etag": '"x"'})}
    register.update(place, 9999)
    state = GeoState.load()
    assert Address.objects.count() == 10 and state.register_date == date(2026, 12, 1) and not state.register_error
    names = {f.name for f in Address._meta.get_fields()}
    assert names == {
        *("id", "egid", "entrance", "street", "number", "postcode", "place", "east", "north"),
        *("egrid", "parcel", "street_search", "number_search", "parcel_search"),
    }
    web.answers = {"public.madd.bfs.admin.ch/": answer_with(304)}
    register.update(state, 9999)
    assert web.calls[-1][2]["If-None-Match"] == '"x"' and Address.objects.count() == 10


@pytest.mark.parametrize(
    "answer",
    [
        http.Unreachable("weg"),
        b"no zip",
        archive([(1, "Neuweg", 1004)]),
        archive([(i, "Neuweg", 1004) for i in range(1, 9)], bfs=1),
        archive([(1, "Neuweg", 1004)], name="other.sqlite"),
    ],
)
def test_last_good_addresses_stay(place, web, answer):
    web.answers = {"public.madd.bfs.admin.ch/": answer}
    register.update(place, 9999)
    assert Address.objects.count() == 5 and GeoState.load().register_error


def place_web(web, service=SERVICE):
    commune = {"geometry": {"type": "Polygon", "coordinates": square(0, 0, 900)}, "properties": {"kanton": "XX"}}
    values = {"oereb_webservice": service, "url_oereb": "javascript:x", "firmenname": "Amt", "telefon": "000"}
    web.answers |= {
        "api3.geo.admin.ch/rest/services/api/MapServer/ch.swisstopo": json.dumps({"feature": commune}).encode(),
        "api3.geo.admin.ch/rest/services/all/": json.dumps({"results": [{"attributes": values}]}).encode(),
    }


def test_service_address_comes_from_the_federation(place, web):
    place_web(web, "https://neu.example.org/oereb/")
    register.update_place(place, 9999)
    state = GeoState.load()
    assert state.service == "https://neu.example.org/oereb" and state.canton == "XX" and state.viewer_url == ""
    state.service_override = "https://eigen.example.org"
    assert state.service == "https://eigen.example.org"
    place_web(web, "http://localhost:8000/")
    register.update_place(state, 9999)
    assert GeoState.load().service_url == "https://neu.example.org/oereb" and GeoState.load().service_error


def test_new_number_starts_from_scratch(place, web):
    hazard_web(web)
    web.answers["public.madd.bfs.admin.ch/"] = http.Unreachable("weg")
    place_web(web)
    SiteConfig.objects.update(bfs_number=8888)
    tasks.update()
    assert GeoState.load().bfs_number == 8888 and not Address.objects.exists()


# The way out


@pytest.mark.parametrize(
    "url",
    [
        "http://geo.example.org/",
        "https://localhost/",
        "https://127.0.0.1/",
        "https://[::1]/",
        "https://2130706433/",
        "https://db/",
        "https://geo.example.org:8443/",
        "https://user:pass@geo.example.org/",
        "https://geo.example.org/#x",
        "https://geo.example.org/a b",
        "https://geo.example.org/\r\nHost: x",
        "https://geo.example.org\\@localhost/",
        "ftp://geo.example.org/",
    ],
)
def test_service_address_is_checked(url):
    with pytest.raises(ValidationError):
        validate_service(url)


def test_only_known_hosts(place, web):
    with pytest.raises(http.SourceError):
        http.fetch("other.example.org", "/")
    assert not web.calls


def test_redirects_are_not_followed(place, web):
    web.answers = {"geo.example.org": answer_with(302, headers={"location": "http://localhost/"})}
    with pytest.raises(http.Unreachable):
        http.fetch_service(place, "/extract/xml/", {"EGRID": A})
    assert len(web.calls) == 1


INSIDE = ["127.0.0.1", "10.0.0.1", "169.254.169.254", "224.0.0.1", "::1", "ff02::1", "::ffff:10.0.0.1"]


def looked_up(*ips):
    return lambda host, port, **options: [(None, None, None, "", (ip, port)) for ip in ips]


@pytest.mark.parametrize("ip", [*INSIDE, "64:ff9b::7f00:1"])
def test_names_that_point_inside_are_never_connected(monkeypatch, ip):
    connected = []
    monkeypatch.setattr(http.socket, "create_connection", lambda address, *a: connected.append(address[0]))
    for found in ([ip], ["93.184.215.14", ip]):
        monkeypatch.setattr(http.socket, "getaddrinfo", looked_up(*found))
        with pytest.raises(OSError):
            http.connect_public(("geo.example.org", 443), 1)
    assert not connected


@pytest.mark.parametrize("ip", ["93.184.215.14", "2606:4700::1", "64:ff9b::5db8:d70e"])
def test_public_names_are_connected_by_the_checked_address(monkeypatch, ip):
    monkeypatch.setattr(http.socket, "getaddrinfo", looked_up(ip))
    monkeypatch.setattr(http.socket, "create_connection", lambda address, *a: address)
    assert http.connect_public(("geo.example.org", 443), 1) == (ip, 443)


# The demo


def test_demo_never_asks_outside(client, demo, web):
    # Whatever the 3D module or a curious person sets.
    SiteConfig.objects.update(bfs_number=782, example_place="Echtwil")
    state = GeoState.load()
    assert state.is_invented
    pages = [client.post("/grundstueck/", {"q": q}, follow=True) for q in ("Beispielweg", "1", "CH123456789012", "x")]
    for egrid in Address.objects.values_list("egrid", flat=True).distinct():
        pages.append(detail(client, egrid))
        client.get(reverse("parcel_map", args=[tokens.make(egrid)]))
    ParcelExtract.objects.update(fetched_at=timezone.now() - timedelta(days=300))
    pages.append(detail(client, Address.objects.first().egrid))
    for page in pages:
        assert "sind erfunden" in page.content.decode() and "Echtwil" not in page.content.decode()
    tasks.nightly()
    assert tasks.update() is False
    with pytest.raises(CommandError):
        call_command("geo_update")
    for host in known_hosts():
        with pytest.raises(http.Offline):
            http.fetch(host, "/")
    assert not web.calls and Address.objects.count() == 9 and ParcelExtract.objects.count() == 5


def known_hosts():
    return http.HOSTS | {"example.org"}


def test_demo_shows_all_answers(client, demo):
    egrid = Address.objects.get(street="Mühlestrasse", number="2").egrid
    page = detail(client, egrid).content.decode()
    for text in ("Gefährdung vorhanden", "Beurteilt, keine Gefährdung", "Nicht oder nicht fertig", "Belastet, keine"):
        assert text in page
    assert "example.org" not in page.replace("@example.org", "").replace("<p>Von example.org</p>", "")
    page = detail(client, Address.objects.get(number="11").egrid).content.decode()
    assert "Im Moment kein Auszug" in page


def test_page_is_in_the_search_only_with_the_module(demo):
    assert GeoState.load().search_document()
    SiteConfig.objects.update(modules=[])
    assert GeoState.load().search_document() is None


# The clerk


def clerk(*codenames):
    user = User.objects.create_user(f"clerk{User.objects.count()}", is_staff=True)
    user.user_permissions.set(Permission.objects.filter(codename__in=codenames))
    browser = Client()
    browser.force_login(user)
    return browser


SUGGEST = "/admin/geo/geostate/vorschlag/"


def test_clerk_gets_suggestions(canton):
    areas(("erheblich", square(0, 0)))
    browser = clerk("view_notice", "change_notice")
    page = browser.post(SUGGEST, {"q": "büelstr 1"}).content.decode()
    pk = Address.objects.get(number="1").pk
    assert f'data-geo-address="{pk}"' in page and not canton.calls
    page = browser.post(SUGGEST, {"address": pk}).content.decode()
    assert 'data-geo-fill="Büelstrasse 1, Parzelle 41"' in page and not canton.calls
    page = browser.post(SUGGEST, {"address": pk, "step": "canton"}).content.decode()
    assert "Gefahrenkarte Hochwasser: erhebliche Gefährdung" in page and "Bitte prüfen" in page
    fill = page.split('data-geo-fill="')[1].split('"')[0]
    assert "[OEBA]" in fill and "Gef" not in fill and "WG4" not in fill
    assert not Notice.objects.filter(location__contains="Büel").exists()


def test_clerk_is_not_stopped_by_a_broken_service(canton):
    canton.answers = {"geo.example.org": TimeoutError()}
    browser, pk = clerk("add_notice"), Address.objects.get(number="1").pk
    page = browser.post(SUGGEST, {"address": pk, "step": "canton"})
    assert page.status_code == 200 and "Das Formular funktioniert trotzdem" in page.content.decode()


def test_only_for_people_who_edit_notices(place, settings):
    assert clerk("view_notice").post(SUGGEST, {"q": "büel"}).status_code == 403
    assert Client().post(SUGGEST, {"q": "büel"}).status_code == 302
    editor = clerk("change_notice")
    assert editor.get(SUGGEST).status_code == 405
    settings.ADMIN_REQUIRE_2FA = True
    assert editor.post(SUGGEST, {"q": "büel"}).status_code == 302


def notice(**values):
    today = timezone.localdate()
    return Notice.objects.create(
        **{
            "kind": "baugesuch",
            "title": "Velounterstand",
            "applicant": "Beispiel",
            "location": "Beispielweg 4",
            "display_place": "Bauverwaltung",
            "published_on": today,
            "public_until": today + timedelta(days=90),
            **values,
        }
    )


def test_form_offers_the_search_only_where_the_field_is_open(admin_client, place):
    add = reverse("admin:notices_notice_add")
    assert "data-geo-helper" in admin_client.get(add).content.decode()
    draft, public = notice(), notice(is_published=True)
    change = "admin:notices_notice_change"
    assert "data-geo-helper" in admin_client.get(reverse(change, args=[draft.pk])).content.decode()
    assert "data-geo-helper" not in admin_client.get(reverse(change, args=[public.pk])).content.decode()
    SiteConfig.objects.update(modules=[])
    assert "data-geo-helper" not in admin_client.get(add).content.decode()


def test_state_page(admin_client, place):
    url = reverse("admin:geo_geostate_change", args=[1])
    assert admin_client.get(url).status_code == 200
    page = admin_client.post(url, {"service_override": "http://localhost/"})
    assert page.status_code == 200 and "Diese Adresse geht nicht" in page.content.decode()
    assert admin_client.post(url, {"service_override": "https://neu.example.org/oereb"}).status_code == 302
    assert GeoState.load().service == "https://neu.example.org/oereb" and GeoState.load().bfs_number == 9999
