"""The comparison with building rules. Sentences that sound like a permit are the worst mistake it could make."""

import json
import logging
import re
from datetime import date
from decimal import Decimal

import pytest
from cryptography.fernet import Fernet
from django.contrib.auth.models import Group, User
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.test import Client
from django.urls import reverse

from apps.core.loading import Source
from apps.core.models import SiteConfig
from apps.directory.models import Department
from apps.forms import spam
from apps.geo import demo as geo_demo
from apps.geo import tokens
from apps.geo.facts import clear_match, facts
from apps.geo.geometry import bbox
from apps.geo.models import HazardArea, ParcelExtract
from apps.permits import completeness, services
from apps.permits.models import Dossier, PermitSettings, ProjectKind
from apps.precheck import engine, matching
from apps.precheck.engine import OFFICE, OUTSIDE, WITHIN, read_number
from apps.precheck.loading import load_precheck
from apps.precheck.models import Measure, Rule, Zone

pytestmark = pytest.mark.django_db
URL = "/baugesuch/vorpruefung/"
FREE = "CH000000009001"  # W2, nothing special
FLAT = {"laenge": "8", "gelaende": "Nein, es ist flach"}
GOOD = {
    "hoehe": "9.2",
    "geschosse": "2",
    "grenzabstand_klein": "3.8",
    "grenzabstand_gross": "7.6",
    "laenge": "23",
    "ueberbauung": "453.6",
    "grundstueck": "1680",
    "dachform": "Satteldach",
    "dachneigung": "43",
    "gelaende": "Nein, es ist flach",
}


@pytest.fixture(autouse=True)
def _calm(settings, tmp_path, monkeypatch):
    cache.clear()
    settings.PRIVATE_ROOT = tmp_path
    settings.PERMITS_KEEP_FREE = 0
    settings.FORMS_KEY = Fernet.generate_key().decode()
    monkeypatch.setattr(spam, "MIN_SECONDS", 0)


@pytest.fixture
def place(db):
    """The invented parcels and rules of the demo, without everything else that takes long."""
    office = Department.objects.create(name="Bauverwaltung", slug="bau", email="bau@example.org", phone="+41 00 1")
    SiteConfig.objects.create(name="Testwil", modules=["parcel", "permits"], building_department=office)
    PermitSettings(level=2).save()
    source = Source("demo/musterwil")
    geo_demo.load_parcels(source)
    load_precheck(source)


def kind(name="Neu bauen"):
    return ProjectKind.objects.get(name=name)


def compare(answers, egrid=FREE, what="Neu bauen", zone=None, **site):
    base = facts(egrid) if egrid else dict(engine.NO_SITE)
    found = engine.locate(base | site, kind(what), zone and zone.pk)
    entry = engine.Numbers(engine.questions(found), post=_post(answers))
    return engine.compare(found, kind(what), entry)


def _post(answers):
    from django.http import QueryDict

    data = QueryDict(mutable=True)
    data.update(answers)
    return data


def states(result):
    return {r["key"]: r["state"] for r in result["lines"]}


def ask(client, egrid=FREE, what="Neu bauen", **answers):
    data = {"art": kind(what).pk, "tun": "vergleichen", **answers}
    if egrid:
        data["parzelle"] = tokens.make(egrid)
    return client.post(URL, data)


def main(response):
    return re.search(r"<main.*</main>", response.content.decode(), re.S)[0]


# Numbers


@pytest.mark.parametrize(
    ("text", "unit", "number"),
    [
        ("9.5", "m", "9.5"),
        ("9,5", "m", "9.5"),
        ("9.5 m", "m", "9.5"),
        ("9.5m", "m", "9.5"),
        ("9.5 Meter", "m", "9.5"),
        ("1'680", "m²", "1680"),
        ("1’680.25 m2", "m²", "1680.25"),
        ("1 680 m²", "m²", "1680"),
        ("30°", "Grad", "30"),
        ("30 Grad", "Grad", "30"),
        ("2", "", "2"),
        # Wrong unit, unclear or no number at all
        ("950 cm", "m", None),
        ("9.5 m²", "m", None),
        ("1.234,5", "m²", None),
        ("1'68", "m²", None),
        ("9 5", "m", None),
        ("-3", "m", None),
        ("1e3", "m", None),
        ("٣", "m", None),
        ("ca. 9", "m", None),
        ("9-10", "m", None),
        ("", "m", None),
    ],
)
def test_numbers_are_read_like_people_write_them(text, unit, number):
    assert read_number(text, unit) == (Decimal(number) if number else None)


@pytest.mark.parametrize("text", ["0", "0.1", "201", "999999999", "x" * 5000, "<b>9</b>"])
def test_absurd_numbers_are_asked_again(client, place, text):
    answer = ask(client, hoehe=text)
    assert answer.status_code == 422 and "result" not in answer.context
    page = main(answer)
    assert 'href="#hoehe"' in page and 'aria-invalid="true"' in page and "<b>9</b>" not in page


# Comparing


def test_exactly_on_the_limit_is_within(place):
    result = compare(GOOD)
    assert set(states(result).values()) == {WITHIN} and len(result["lines"]) == 8
    assert result["counts"] == {WITHIN: 8, OUTSIDE: 0, OFFICE: 0}


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("hoehe", "9.2001"),
        ("geschosse", "3"),
        ("grenzabstand_klein", "3,79"),
        ("grenzabstand_gross", "7.59"),
        ("laenge", "23.01"),
        ("ueberbauung", "453.61"),
        ("dachform", "Pultdach"),
        ("dachneigung", "17.9"),
        ("dachneigung", "43.1"),
    ],
)
def test_just_beyond_the_limit_is_outside(place, key, value):
    found = states(compare(GOOD | {key: value}))
    assert found.pop(key) == OUTSIDE and set(found.values()) == {WITHIN}


def test_a_rounded_ratio_never_contradicts_its_result(place):
    line = next(r for r in compare(GOOD | {"ueberbauung": "453.61"})["lines"] if r["key"] == "ueberbauung")
    shown = Decimal(line["yours"].split(" ")[0])
    assert shown > 27 and line["rule"] == "höchstens 27 %"


def test_ratio_as_a_number(place):
    zone = Zone.objects.get(code="W2")
    Measure.objects.filter(key="ueberbauung").update(as_percent=False)
    Rule.objects.filter(measure__key="ueberbauung").update(maximum="0.27")
    Zone.objects.get(pk=zone.pk).confirm()
    line = next(r for r in compare(GOOD)["lines"] if r["key"] == "ueberbauung")
    assert line["state"] == WITHIN and line["rule"] == "höchstens 0.27" and line["yours"].startswith("0.27 (")
    assert states(compare(GOOD | {"ueberbauung": "454"}))["ueberbauung"] == OUTSIDE


@pytest.mark.parametrize("key", [k for k in GOOD if k not in ("gelaende", "grundstueck")])
def test_what_is_missing_goes_to_the_office(place, key):
    found = states(compare({k: v for k, v in GOOD.items() if k != key}))
    assert found.pop(key) == OFFICE and set(found.values()) == {WITHIN}


def test_doubts_go_to_the_office(place):
    for slope in ("Ja", engine.UNSURE, ""):
        found = states(compare(GOOD | {"gelaende": slope}))
        assert {k for k, s in found.items() if s == OFFICE} == {"hoehe", "geschosse"}, slope
    # Even a height far above the limit: on a slope it is measured in another way.
    assert states(compare(GOOD | {"gelaende": "Ja", "hoehe": "50"}))["hoehe"] == OFFICE
    assert states(compare(GOOD | {"grundstueck": ""}))["ueberbauung"] == OFFICE
    assert states(compare(GOOD | {"grundstueck": "5000"}))["ueberbauung"] == OFFICE  # Larger than the parcel
    assert states(compare(GOOD | {"ueberbauung": "1700"}))["ueberbauung"] == OFFICE
    assert states(compare(GOOD | {"dachform": "Flachdach", "dachneigung": "0"}))["dachneigung"] == OFFICE
    for roof in (engine.UNSURE, "Andere Form", "Erfunden"):
        assert states(compare(GOOD | {"dachform": roof}))["dachform"] == OFFICE


def test_a_rule_without_numbers_is_for_the_office(place):
    result = compare({"hoehe": "10"}, zone=Zone.objects.get(code="K"), egrid=None)
    line = next(r for r in result["lines"] if r["key"] == "dachform")
    assert line["state"] == OFFICE and line["article"] == "Beispielregel 26"
    asked = engine.questions(engine.locate(dict(engine.NO_SITE), kind(), Zone.objects.get(code="K").pk))
    assert "dachform" not in [q.key for q in asked]


def test_small_buildings_have_their_own_rules(place):
    small = {"grundflaeche": "22", "hoehe": "3.2", "grenzabstand_klein": "1.7", "gelaende": "Nein, es ist flach"}
    found = compare(small, what="Etwas Kleines bauen")
    assert states(found) == {"grundflaeche": WITHIN, "hoehe": OUTSIDE, "grenzabstand_klein": WITHIN}
    result = compare(small, what="Abbrechen")
    assert not result["lines"] and "keine Masse hinterlegt" in result["points"][0]["text"]


def test_broken_or_double_rules_are_never_compared(place):
    zone = Zone.objects.get(code="W2")
    Rule.objects.filter(zone=zone, measure__key="laenge").update(maximum=None)
    extra = Rule.objects.create(zone=zone, measure=Measure.objects.get(key="hoehe"), maximum=20, article="X")
    extra.kinds.set([kind()])
    Zone.objects.get(pk=zone.pk).confirm()
    found = compare(GOOD)
    assert states(found)["laenge"] == OFFICE
    assert [r["state"] for r in found["lines"] if r["key"] == "hoehe"] == [OFFICE, OFFICE]


# The parcel


def test_several_zones_hazard_and_protection(client, place):
    result = compare(GOOD, "CH000000009002")
    assert "mehrere Zonen" in result["points"][0]["text"] and not any(r["rule"] for r in result["lines"])
    for egrid, word in (("CH000000009004", "Hochwasser"), ("CH000000009005", "Geschütztes Wohnhaus")):
        result = compare(GOOD, egrid)
        assert result["lines"] and set(states(result).values()) == {OFFICE}
        assert word in str(result["points"])
    page = main(ask(client, "CH000000009002", **GOOD))
    assert "mehrere Zonen" in page and "Beispielregel" not in page and 'name="hoehe"' not in page


def test_hazard_alone_is_enough(place):
    assert states(compare(GOOD))["hoehe"] == WITHIN
    outline = ParcelExtract.objects.get(egrid=FREE).outline[0]
    west, south, east, north = bbox([outline])
    box = {"west": west, "south": south, "east": east, "north": north}
    HazardArea.objects.create(kind="water", level="restgefaehrdung", polygon=outline, **box)
    assert set(states(compare(GOOD)).values()) == {OFFICE}
    HazardArea.objects.all().delete()
    result = compare(GOOD)
    assert "Naturgefahren" in str(result["points"])  # Unknown is said, it is never "none".


def test_building_lines_touch_distances_only(place):
    lines = [{"scope": "distance", "title": "Baulinie", "text": "Verläuft über das Grundstück."}]
    found = states(compare(GOOD, concerns=lines))
    assert {k for k, s in found.items() if s == OFFICE} == {"grenzabstand_klein", "grenzabstand_gross"}


def test_a_strip_from_drawing_is_no_second_zone(place):
    row = ParcelExtract.objects.get(egrid="CH000000009002")
    for area, percent, count in ((0.4, 0.02, 1), (4.9, None, 1), (5.1, 0.3, 2), (None, 0.1, 2)):
        for r in row.data["restrictions"]:
            if r["type_code"] == "2101":
                r["area"], r["percent"] = area, percent
        row.save()
        assert len(facts(row.egrid)["zones"]) == count, area


def test_zone_not_yet_in_force(place):
    row = ParcelExtract.objects.get(egrid=FREE)
    row.data["restrictions"][0]["in_force"] = False
    row.save()
    assert set(states(compare(GOOD)).values()) == {OFFICE}


def test_the_question_about_protection_is_asked_when_the_extract_does_not_say(place):
    assert facts(FREE)["asks"] == ""
    row = ParcelExtract.objects.get(egrid=FREE)
    row.data["themes"]["clear"] = [t for t in row.data["themes"]["clear"] if "Denkmal" not in t["text"]]
    row.data["themes"]["clear"] = [t for t in row.data["themes"]["clear"] if "denkm" not in t["text"].lower()]
    row.save()
    assert facts(FREE)["asks"] == "protected"
    assert set(states(compare(GOOD)).values()) == {OFFICE}
    assert set(states(compare(GOOD | {"besonderes": "Nein"})).values()) == {WITHIN}


@pytest.mark.parametrize(
    ("street", "parcel", "answer"),
    [
        ("Beispielweg 4", "", "found"),
        ("beispielweg 4, 0000 Musterwil", "", "found"),
        ("", "0001", "found"),
        ("", "Parzelle 1", "found"),
        ("Neuer Weg 1", "0001", "found"),
        ("Beispielweg 4", "0001", "found"),
        ("Beispielweg 4", "0002", "unknown"),
        ("Beispielweg", "", "unknown"),
        ("Beispielstrasse 4", "", "unknown"),
        ("Beispielweg 11b", "", "unknown"),
        ("Beispielweg 4", "0001, 0002", "several"),
        ("", "1 und 2", "several"),
        ("", "999", "unknown"),
        ("", "", "unknown"),
    ],
)
def test_parcel_is_only_taken_for_a_clear_match(place, street, parcel, answer):
    state, egrid = clear_match(street, parcel)
    assert state == answer and egrid == (FREE if answer == "found" else "")


# Zones


def zones():
    return [
        Zone(pk=1, name="Wohnzone 2", code="W2", type_codes="1101, 1102"),
        Zone(pk=2, name="Wohnzone 3", code="W3", type_codes="1201"),
        Zone(pk=3, name="Dorfzone", aliases="Zone Dorf\nAltes Dorf"),
        Zone(pk=4, name="Gewerbezone", code="G"),
    ]


@pytest.mark.parametrize(
    ("text", "code", "pk"),
    [
        ("Wohnzone 2 [W2]", "1101", 1),
        ("Wohnzone 2 (W2)", "", 1),
        ("WOHNZONE  W2", "", 1),
        ("Wohnzone II", "", 1),
        ("Zone W 2", "", 1),
        ("w2", "1102", 1),
        ("W3 Wohnzone 3", "1201", 2),
        ("Zweigeschossige Wohnzone [W2]", "1101", 1),
        ("Zone d'habitation", "1101", 1),
        ("altes dorf", "9", 3),
        ("Gewerbezone [G]", "77", 4),
        # Not clear, so nobody guesses
        ("Wohnzone 2 [W2a]", "1101", None),
        ("Wohnzone 2 [W2a]", "", None),
        ("Wohnzone W2a", "1101", None),
        ("Wohnzone 4", "1101", None),
        ("Wohnzone 2 [W3]", "", None),
        ("Wohnzone 2 [W2]", "1201", None),
        ("Wohnzone 2 [W2]", "1999", None),
        ("Wohnzone", "", None),
        ("Dorfzone [D1]", "", None),
        ("", "", None),
    ],
)
def test_matching_tolerates_spelling_but_never_guesses(text, code, pk):
    found = matching.match(text, code, zones())
    assert (found.pk if found else None) == pk


def test_two_zones_with_the_same_name_are_refused(place):
    for values in ({"name": "wohnzone II"}, {"name": "Neu", "code": "w2"}, {"name": "Neu", "type_codes": "9, 1101"}):
        with pytest.raises(ValidationError):
            Zone(**values).full_clean()
    pair = [Zone(pk=1, name="A", type_codes="5"), Zone(pk=2, name="B", type_codes="5")]
    assert matching.match("A", "5", pair) is None


# Checked by the office


def test_unchecked_zone_shows_nothing(client, place):
    page = ask(client, "CH000000009003", hoehe="5")
    text = main(page)
    assert "noch nicht geprüft" in text and "13.4" not in text and "Bauverwaltung" in text
    assert 'href="tel:' in text and "result" not in page.context


def change_rule():
    Rule.objects.filter(zone__code="W2", measure__key="hoehe", maximum="9.2").update(maximum="8.5")


@pytest.mark.parametrize(
    "change",
    [
        change_rule,
        lambda: Rule.objects.filter(zone__code="W2").first().delete(),
        lambda: Rule.objects.filter(zone__code="W2").first().kinds.add(kind("Abbrechen")),
        lambda: Rule.objects.filter(zone__code="W2").update(article="Anders"),
        lambda: Measure.objects.filter(key="hoehe").update(explanation="Anders."),
        lambda: Measure.objects.filter(key="ueberbauung").update(as_percent=False),
        lambda: Zone.objects.filter(code="W2").update(aliases="Andere"),
    ],
)
def test_any_change_withdraws_the_check(place, change):
    assert Zone.objects.get(code="W2").is_checked
    change()
    assert not Zone.objects.get(code="W2").is_checked
    result = compare(GOOD)
    assert "noch nicht geprüft" in str(result["points"]) and not any(r["rule"] for r in result["lines"])


def bauamt():
    from apps.accounts.roles import sync_roles

    sync_roles()
    user = User.objects.create_user("bau", is_staff=True)
    user.groups.add(Group.objects.get(name="Bauamt"))
    client = Client()
    client.force_login(user)
    return client


def form_data(client, path):
    """What the browser would send back without any change."""
    page = client.get(path)
    data = {}
    for form in [
        page.context["adminform"].form,
        *(f for s in page.context["inline_admin_formsets"] for f in s.formset),
    ]:
        for field in form:
            value = field.value()
            if isinstance(value, bool):
                if value:
                    data[field.html_name] = "on"
            elif value is not None:
                data[field.html_name] = [getattr(v, "pk", v) for v in value] if isinstance(value, list) else value
    for s in page.context["inline_admin_formsets"]:
        for field in s.formset.management_form:
            data[field.html_name] = field.value()
    return data


def test_role_bauamt_maintains_rules(place):
    client, zone = bauamt(), Zone.objects.get(code="W2")
    assert client.get("/admin/precheck/zone/").status_code == 200
    path = reverse("admin:precheck_zone_change", args=[zone.pk])
    data = form_data(client, path)
    assert client.post(path, data).status_code == 302
    zone = Zone.objects.get(pk=zone.pk)
    assert zone.checked_on and zone.is_checked  # Saving without a change keeps it.

    index = next(k for k, v in data.items() if k.endswith("-maximum") and v == Decimal("9.2"))
    assert client.post(path, data | {index: "8.5"}).status_code == 302
    zone = Zone.objects.get(pk=zone.pk)
    assert zone.checked_on is None and "Nicht geprüft" in client.get(path).content.decode()

    dialog = reverse("admin:precheck_zone_confirm_rules", args=[zone.pk])
    page = client.get(dialog).content.decode()
    assert zone.fingerprint() in page
    good = {"checked_on": date.today().isoformat(), "confirmed": "on", "seen": zone.fingerprint(), "_form_submitted": 1}
    client.post(dialog, good | {"seen": "old"})
    client.post(dialog, good | {"checked_on": "2999-01-01"})
    client.post(dialog, {k: v for k, v in good.items() if k != "confirmed"})
    assert not Zone.objects.get(pk=zone.pk).is_checked
    client.post(dialog, good)
    assert Zone.objects.get(pk=zone.pk).is_checked

    measure = Measure.objects.get(key="hoehe")
    path = reverse("admin:precheck_measure_change", args=[measure.pk])
    values = {"name": measure.name, "explanation": "Neu festgelegt.", "slope_matters": "on"}
    assert client.post(path, values).status_code == 302
    assert Zone.objects.get(pk=zone.pk).checked_on is None
    assert client.get("/admin/precheck/measure/add/").status_code == 403


def test_other_staff_sees_no_rules(place):
    user = User.objects.create_user("andere", is_staff=True)
    client = Client()
    client.force_login(user)
    zone = Zone.objects.get(code="W2")
    paths = ["/admin/precheck/zone/", "/admin/precheck/measure/"]
    paths += [reverse(f"admin:precheck_zone_{name}", args=[zone.pk]) for name in ("change", "confirm_rules")]
    for path in paths:
        assert client.get(path).status_code in (302, 403), path
        assert client.post(path, {"confirmed": "on"}).status_code in (302, 403), path
    before = Zone.objects.get(pk=zone.pk)
    assert before.checked_sum == zone.checked_sum


def test_admin_refuses_rules_that_make_no_sense(place):
    zone = Zone.objects.get(code="W2")
    height, roof, ratio = (Measure.objects.get(key=k) for k in ("hoehe", "dachform", "ueberbauung"))
    for values in (
        {"measure": height, "comparison": "max"},
        {"measure": height, "comparison": "max", "maximum": 9, "minimum": 2},
        {"measure": height, "comparison": "min", "minimum": -1},
        {"measure": height, "comparison": "range", "minimum": 9, "maximum": 2},
        {"measure": height, "comparison": "list", "allowed": "Satteldach"},
        {"measure": roof, "comparison": "max", "maximum": 3},
        {"measure": roof, "comparison": "list", "allowed": "Kuppel"},
        {"measure": roof, "comparison": "list"},
        {"measure": ratio, "comparison": "max", "maximum": "0.27"},  # This measure is in percent.
    ):
        with pytest.raises(ValidationError):
            rule = Rule(zone=zone, article="Art. 1", **values)
            rule.clean_fields()
            rule.clean()
    client = bauamt()
    path = reverse("admin:precheck_zone_change", args=[zone.pk])
    data = form_data(client, path)
    measures = [k for k in data if re.fullmatch(r"rules-\d+-measure", k)]
    data[measures[1]] = data[measures[0]]
    page = client.post(path, data)
    assert page.status_code == 200 and "gibt es schon eine Regel" in page.content.decode()


# The page


def test_way_through_the_page_without_javascript(client, place):
    assert URL in client.get("/baugesuch/").content.decode()
    page = client.get(URL)
    assert page.status_code == 200 and 'name="adresse"' in page.content.decode()
    empty = client.post(URL, {})
    assert empty.status_code == 422 and "wählen Sie die Zone" in main(empty) and "was Sie planen" in main(empty)
    page = client.post(URL, {"adresse": "Beispielweg 4", "art": kind().pk})
    text = main(page)
    assert "Wohnzone 2 (W2)" in text and "So wird gemessen" in text and 'name="fassadenhoehe"' not in text
    token = re.search(r'name="parzelle" value="([^"]+)"', text)[1]
    page = client.post(URL, {"parzelle": token, "art": kind().pk, "tun": "vergleichen", "hoehe": "12"} | FLAT)
    text = main(page)
    assert "Ausserhalb der Regel" in text and "Innerhalb der Regel" in text and "schaut es an" in text
    assert "Beispielregel 21" in text and 'value="12"' in text and "keine Zusage" in text
    page = client.post(URL, {"parzelle": token, "art": kind().pk, "tun": "zurueck"})
    assert page.status_code == 200 and "Beispielweg 4" in main(page) and "checked" in main(page)


def test_unclear_address_offers_a_choice(client, place):
    page = client.post(URL, {"adresse": "Beispielstrasse 4", "art": kind().pk})
    assert page.status_code == 422 and "Welches Grundstück" in main(page) and "Beispielweg 4" in main(page)
    page = client.post(URL, {"adresse": "Nirgends 99", "art": kind().pk})
    assert page.status_code == 422 and "kennen wir nicht" in main(page)
    page = client.post(URL, {"adresse": "Nirgends 99", "zone": Zone.objects.get(code="W2").pk, "art": kind().pk})
    assert page.status_code == 200 and "von Ihnen gewählt" in main(page) and 'name="besonderes"' in main(page)


def test_addresses_stay_out_of_links_logs_and_caches(client, place, caplog):
    caplog.set_level(logging.DEBUG)
    link = reverse("precheck_parcel", args=[tokens.make(FREE)])
    assert FREE not in link and "0001" not in link.replace(tokens.make(FREE), "")
    parcel = client.get(reverse("parcel_detail", args=[tokens.make(FREE)])).content.decode()
    assert URL + "grundstueck/" in parcel
    page = client.get(link)
    assert "Beispielweg 4" in main(page) and "no-store" in page["Cache-Control"] and "noindex" in page["X-Robots-Tag"]
    answer = ask(client, hoehe="8.7654")
    assert "8.7654" in main(answer) and not answer.cookies
    for address in re.findall(r'(?:href|action|src)="([^"]*)"', answer.content.decode()):
        assert "eispielweg" not in address and "8.7654" not in address and FREE not in address
    assert "8.7654" not in caplog.text and "Beispielweg" not in caplog.text
    assert client.get(URL + "grundstueck/falsch/").status_code == 422


def test_without_the_parcel_module(client, place):
    SiteConfig.objects.update(modules=["permits"])
    zone = Zone.objects.get(code="W2")
    page = main(client.get(URL))
    assert 'name="adresse"' not in page and 'name="zone"' in page and "prüfen sie nicht" in page
    assert client.post(URL, {"art": kind().pk}).status_code == 422
    page = ask(client, None, zone=zone.pk, **GOOD)
    assert "von Ihnen gewählt" in main(page)
    # Nobody knows yet whether something special applies.
    assert set(states(page.context["result"]).values()) == {OFFICE}
    page = ask(client, None, zone=zone.pk, besonderes="Nein", **GOOD)
    assert set(states(page.context["result"]).values()) == {WITHIN}
    assert set(states(ask(client, None, zone=zone.pk, besonderes="Ja", **GOOD).context["result"]).values()) == {OFFICE}
    # A parcel token from before does not bring the module back.
    assert ask(client, FREE, **GOOD).status_code == 422
    for zone_pk in ("x", "0", "999999999999999999999", "²"):
        assert ask(client, None, zone=zone_pk).status_code == 422
        assert client.post(URL, {"zone": zone.pk, "art": zone_pk}).status_code == 422


def test_not_there_without_module_or_zones(client, place):
    Zone.objects.all().delete()
    assert client.get(URL).status_code == 404 and URL not in client.get("/baugesuch/").content.decode()
    parcel = client.get(reverse("parcel_detail", args=[tokens.make(FREE)])).content.decode()
    assert URL not in parcel
    SiteConfig.objects.update(modules=["parcel"])
    assert client.get(URL).status_code == 404


def test_when_the_canton_gives_no_extract_the_person_chooses(client, place):
    empty = "CH000000009006"
    page = client.post(URL, {"adresse": "Beispielweg 11", "art": kind().pk})
    assert page.status_code == 422 and "keinen Auszug" in main(page) and 'name="zone"' in main(page)
    page = ask(client, empty, zone=Zone.objects.get(code="W2").pk, besonderes="Nein", **GOOD)
    assert "von Ihnen gewählt" in main(page) and page.context["result"]["own_choice"]


# In the dossier


FIELDS = {
    "titel": "Haus bauen",
    "strasse": "Beispielweg 4",
    "parzelle": "0001",
    "name": "Rosa Muster",
    "adresse": {"strasse": "Beispielweg 4", "plz": "0000", "ort": "Musterwil"},
    "email": "rosa@example.org",
    "telefon": "079 000 00 00",
    "eigentum": "Ja, mir allein",
    "projekt": "Ich selbst",
    "beschrieb": "Ein Haus.",
    "hoehe": "8.8",
    "flaeche": "90",
}


@pytest.fixture
def dossier(place):
    return services.start(2, "rosa@example.org", dict(FIELDS), kind().pk)


def step(dossier, name="vorpruefung"):
    return reverse("permit_step", args=[dossier.token, name])


def save(client, dossier, action="vergleichen", **answers):
    stand = re.search(r'name="stand" value="(\d+)"', client.get(step(dossier)).content.decode())[1]
    return client.post(step(dossier), {"stand": stand, "weiter": action, **answers})


def finish(client, dossier):
    path = step(dossier, "abschliessen")
    stand = re.search(r'name="stand" value="(\d+)"', client.get(path).content.decode())[1]
    return client.post(path, {"stand": stand, "spaeter": "ja"})


def sent(dossier, number=1):
    return services.read_snapshot(Dossier.objects.get(pk=dossier.pk).snapshots.get(number=number))[0]


def test_step_is_prefilled_optional_and_ends_up_everywhere(client, dossier, admin_client):
    page = main(client.get(step(dossier)))
    assert 'value="8.8"' in page and "Wohnzone 2 (W2)" in page and "freiwillig" in page
    answer = save(client, dossier, **GOOD | {"hoehe": "9.7"})
    assert answer.status_code == 302 and answer["Location"].endswith("#ergebnis")
    page = main(client.get(step(dossier)))
    assert "Ausserhalb der Regel" in page and "9.7 m" in page
    page = main(client.get(step(dossier, "abschliessen")))
    assert "9.7 m" in page and "keine Zusage" in page
    assert finish(client, dossier).status_code == 302
    frozen = sent(dossier)["precheck"]
    line = next(r for r in frozen["lines"] if r["key"] == "hoehe")
    assert line["state"] == OUTSIDE and line["rule"] == "höchstens 9.2 m" and line["article"] == "Beispielregel 21"
    office = admin_client.get(reverse("admin:permits_dossier_change", args=[dossier.pk])).content.decode()
    assert "Vorprüfung der Masse" in office and "höchstens 9.2 m" in office and "Ausserhalb der Regel" in office
    assert "seit dem Eingang geändert" not in office


def test_pdf_shows_the_comparison(client, dossier):
    import io

    from pypdf import PdfReader

    save(client, dossier, **GOOD | {"hoehe": "9.7"})
    finish(client, dossier)
    content = client.get(reverse("permit_pdf", args=[dossier.token])).content
    text = " ".join(p.extract_text() for p in PdfReader(io.BytesIO(content)).pages)
    text = re.sub(r"\s+", " ", text)
    assert "Vorprüfung der Masse" in text and "Beispielregel 21" in text and "keine Zusage" in text


def test_snapshot_keeps_the_rules_of_that_moment(client, dossier, admin_client):
    save(client, dossier, **GOOD)
    finish(client, dossier)
    before = json.dumps(sent(dossier))
    change_rule()
    Zone.objects.get(code="W2").confirm()
    assert json.dumps(sent(dossier)) == before
    path = reverse("admin:permits_dossier_change", args=[dossier.pk])
    office = admin_client.get(path).content.decode()
    assert "Gesamthöhe: damals höchstens 9.2 m, Beispielregel 21; heute höchstens 8.5 m" in office
    Zone.objects.filter(code="W2").delete()
    assert "gibt es in der Verwaltung nicht mehr" in admin_client.get(path).content.decode()
    # Later documents bring no new comparison.
    Dossier.objects.filter(pk=dossier.pk).update(status="waiting")
    with services.editing(dossier.token) as fresh:
        services.supplement(fresh, "Hier die Antwort.")
    assert sent(dossier, 2)["precheck"] is None and json.dumps(sent(dossier)) == before


def test_rule_changed_between_check_and_sending(client, dossier, admin_client):
    save(client, dossier, **GOOD | {"hoehe": "9"})
    change_rule()
    # Withdrawn: the numbers still arrive, without a comparison.
    page = main(client.get(step(dossier, "abschliessen")))
    assert "noch nicht geprüft" in page and "seit Ihrem Vergleich geändert" in page
    Zone.objects.get(code="W2").confirm()
    assert "Ausserhalb der Regel" in main(client.get(step(dossier, "abschliessen")))
    assert finish(client, dossier).status_code == 302
    frozen = sent(dossier)["precheck"]
    line = next(r for r in frozen["lines"] if r["key"] == "hoehe")
    assert line["state"] == OUTSIDE and line["rule"] == "höchstens 8.5 m" and frozen["rules_changed"]
    office = admin_client.get(reverse("admin:permits_dossier_change", args=[dossier.pk])).content.decode()
    assert "zwischen der Vorprüfung und dem Senden geändert" in office


def test_sending_works_with_every_result(client, place, caplog):
    def send(change=lambda: None, **answers):
        made = services.start(2, "rosa@example.org", dict(FIELDS), kind().pk)
        if answers:
            save(client, made, **answers)
        change()
        assert finish(client, made).status_code == 302
        assert Dossier.objects.get(pk=made.pk).status == "new"
        return sent(made)["precheck"]

    assert send() is None
    assert send(hoehe="199")["counts"][OUTSIDE] == 0  # Slope not answered
    assert send(**GOOD | {"hoehe": "199"})["counts"][OUTSIDE] == 1
    assert "noch nicht geprüft" in str(send(change_rule, **GOOD)["points"])
    assert send(lambda: Zone.objects.filter(code="W2").delete(), **GOOD)["zone_pk"] is None
    # What is kept about the parcel is damaged.
    broken = services.start(2, "rosa@example.org", dict(FIELDS), kind().pk)
    with services.editing(broken.token) as fresh:
        fresh.data["precheck"] = {"basis": ["Beispielweg 4", "0001", kind().pk], "site": {}, "zone": None}
    assert finish(client, broken).status_code == 302 and sent(broken)["precheck"] is None
    assert "No comparison in the dossier: KeyError" in caplog.text


def test_other_place_or_kind_makes_it_outdated(client, dossier):
    save(client, dossier, **GOOD)
    with services.editing(dossier.token) as fresh:
        fresh.data["fields"]["parzelle"] = "0005"
        fresh.data["fields"]["strasse"] = "Musterstrasse 1"
    fresh = services.load(dossier.token)
    assert "passt nicht mehr" in str(completeness.check(fresh, [])["unclear"])
    page = main(client.get(step(dossier)))
    assert "Bitte vergleichen Sie nochmals" in page and "Kernzone" in page and 'value="9.2"' in page
    finish(client, dossier)
    assert sent(dossier)["precheck"] is None


def test_leaving_out_and_two_people(client, dossier):
    assert save(client, dossier, **GOOD).status_code == 302
    old = client.post(step(dossier), {"stand": "0", "weiter": "vergleichen", "hoehe": "5"})
    assert old.status_code == 409 and "Jemand anderes" in main(old) and 'value="5"' in main(old)
    assert services.load(dossier.token).data["precheck"]["answers"]["hoehe"] == "9.2"
    answer = client.post(step(dossier), {"weiter": "ohne"})
    assert answer["Location"].endswith("/pruefen/") and "precheck" not in services.load(dossier.token).data
    wrong = save(client, dossier, hoehe="sehr hoch")
    assert wrong.status_code == 422 and 'value="sehr hoch"' in main(wrong)
    finish(client, dossier)
    assert next(r for r in sent(dossier)["precheck"]["lines"] if r["key"] == "hoehe")["state"] == OFFICE


def test_step_without_the_parcel_module(client, dossier):
    SiteConfig.objects.update(modules=["permits"])
    page = main(client.get(step(dossier)))
    assert 'name="zone"' in page and "prüfen sie nicht" in page and 'name="hoehe"' not in page
    zone = Zone.objects.get(code="W2").pk
    assert 'name="hoehe"' in main(client.post(step(dossier), {"stand": 0, "weiter": "zone", "zone": zone}))
    save(client, dossier, zone=zone, besonderes="Nein", **GOOD)
    finish(client, dossier)
    frozen = sent(dossier)["precheck"]
    assert frozen["own_choice"] and frozen["counts"][WITHIN] == 8


def test_steps_stay_the_same_without_zones(client, dossier):
    assert "Acht Schritte" in client.get("/baugesuch/beginnen/gesuch/").content.decode()
    Zone.objects.all().delete()
    assert "Sieben Schritte" in client.get("/baugesuch/beginnen/gesuch/").content.decode()
    assert client.get(step(dossier)).status_code == 404
    assert "Vorprüfung" not in client.get(reverse("permit", args=[dossier.token])).content.decode()


def test_public_demo_stores_nothing(client, demo, settings):
    settings.DEMO_FOLDER = "demo/musterwil"
    made = services.start(2, "rosa@example.org", dict(FIELDS), kind().pk)
    save(client, made, **GOOD | {"hoehe": "9.7"})
    assert "Ausserhalb der Regel" in main(client.get(step(made)))
    assert finish(client, made).status_code == 302
    assert client.get(reverse("permit_pdf", args=[made.token]))["Content-Type"] == "application/pdf"
    assert not Dossier.objects.filter(reference=made.reference).exists()


def test_demo_has_a_dossier_outside_a_limit(demo):
    found = [services.read_snapshot(d.snapshots.first())[0]["precheck"] for d in Dossier.objects.filter(level=2)]
    result = next(r for r in found if r)
    assert result["counts"] == {WITHIN: 6, OUTSIDE: 1, OFFICE: 1} and result["invented"]


# Words

PROMISE = re.compile(
    r"erlaubt|zulässig|bewilligungsfrei|bewilligt|genehmigt|bewilligungsfähig|dürfen Sie bauen|können Sie bauen"
    r"|keine Bewilligung|ohne Bewilligung|in Ordnung|problemlos|erfüllt|konform|grünes Licht",
    re.IGNORECASE,
)


def test_no_state_promises_a_permit(client, dossier, admin_client):
    pages = [client.get(URL), client.get("/baugesuch/beginnen/gesuch/")]
    for egrid in ParcelExtract.objects.values_list("egrid", flat=True):
        for what in ("Neu bauen", "Etwas Kleines bauen", "Abbrechen"):
            pages += [ask(client, egrid, what), ask(client, egrid, what, **GOOD), ask(client, egrid, what, hoehe="150")]
    zone = Zone.objects.get(code="W2").pk
    pages += [ask(client, None, zone=zone, besonderes=a, **GOOD) for a in ("Nein", "Ja", "")]
    pages.append(ask(client, hoehe="falsch"))
    save(client, dossier, **GOOD)
    pages += [client.get(step(dossier)), client.get(step(dossier, "abschliessen"))]
    for page in pages:
        found = PROMISE.search(re.sub(r"<[^>]+>", " ", main(page)))
        assert not found, found
        if page.context.get("result"):
            assert "keine Zusage" in main(page) and "die Behörde" in main(page)
    finish(client, dossier)
    office = admin_client.get(reverse("admin:permits_dossier_change", args=[dossier.pk])).content.decode()
    assert not PROMISE.search(re.sub(r"<[^>]+>", " ", office[office.index("Vorprüfung der Masse") :][:6000]))
    texts = json.dumps(sent(dossier)["precheck"], ensure_ascii=False)
    assert not PROMISE.search(texts)
    for measure in Measure.objects.all():
        assert not PROMISE.search(measure.explanation)
