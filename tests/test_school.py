from datetime import date, timedelta

import pytest
from django.contrib.auth.models import Permission, User
from django.core.cache import cache
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from apps.core.models import SiteConfig
from apps.school import editor, hooks
from apps.school.days import SchoolDays, easter, feast_after
from apps.school.loading import current_year
from apps.school.models import DayOff, SchoolCalendar, SchoolYear
from apps.search.engine import rebuild, search

pytestmark = pytest.mark.django_db
ADD = "/admin/school/schoolyear/add/"


@pytest.fixture
def site():
    return SiteConfig.objects.create(name="Testwil", modules=["school", "assistants"])


@pytest.fixture
def school(site):
    calendar = SchoolCalendar.objects.create(name="Primarschule", slug="primar", source="Schulpflege", is_default=True)
    fill(calendar)
    return calendar


def fill(calendar, sport=(date(2027, 2, 1), date(2027, 2, 12))):
    year = calendar.years.create(starts_on=date(2026, 8, 10), ends_on=date(2027, 7, 2))
    for kind, name, start, end in [
        ("holidays", "Weihnachtsferien", date(2026, 12, 24), date(2027, 1, 3)),
        ("holidays", "Sportferien", *sport),
        ("public", "Karfreitag", date(2027, 3, 26), date(2027, 3, 26)),
        ("public", "Ostermontag", date(2027, 3, 29), date(2027, 3, 29)),
        ("holidays", "Sommerferien", date(2027, 7, 3), date(2027, 8, 8)),
    ]:
        year.days.create(kind=kind, name=name, starts_on=start, ends_on=end)
    year.days.create(
        kind="free", name="Letzter Tag", starts_on=date(2026, 12, 23), ends_on=date(2026, 12, 23), part="afternoon"
    )
    return year


def at(monkeypatch, day):
    monkeypatch.setattr(timezone, "localdate", lambda *args: day)


def clerk(*names):
    user = User.objects.create_user(f"clerk{User.objects.count()}", is_staff=True)
    user.user_permissions.set(Permission.objects.filter(content_type__app_label="school", codename__in=names))
    client = Client()
    client.force_login(user)
    return client


def payload(calendar, start, end, rows, **extra):
    data = {"kalender": calendar.pk, "starts_on": start, "ends_on": end, "schritt": "speichern"}
    data |= {"days-TOTAL_FORMS": len(rows), "days-INITIAL_FORMS": 0}
    for i, (kind, name, first, last) in enumerate(rows):
        data |= {f"days-{i}-kind": kind, f"days-{i}-name": name, f"days-{i}-starts_on": first}
        data |= {f"days-{i}-ends_on": last, f"days-{i}-part": "all"}
    return data | extra


# Dates


def test_easter_and_names_of_public_holidays():
    assert easter(2026) == date(2026, 4, 5) and easter(2027) == date(2027, 3, 28) and easter(2038) == date(2038, 4, 25)
    assert feast_after("Auffahrt", date(2026, 8, 10)) == date(2027, 5, 6)
    assert feast_after("Dorffest", date(2026, 8, 10)) is None


def test_weekends_around_holidays_count_and_school_starts_after_them(school):
    days = SchoolDays(school)
    sport = next(e for e in days.entries if e.name == "Sportferien")
    assert days.span(sport) == (date(2027, 1, 30), date(2027, 2, 14))
    assert days.back_to_school(sport) == date(2027, 2, 15)
    friday = next(e for e in days.entries if e.name == "Karfreitag")
    assert days.back_to_school(friday) == date(2027, 3, 30)
    summer = next(e for e in days.entries if e.name == "Sommerferien")
    assert days.back_to_school(summer) is None  # The next year is not entered, so we do not guess
    assert days.has_school(date(2026, 12, 23)) and not days.has_school(date(2026, 12, 24))
    assert not days.is_known(date(2027, 8, 10))
    school.years.create(starts_on=date(2027, 8, 9), ends_on=date(2028, 6, 30))
    assert SchoolDays(school).back_to_school(summer) == date(2027, 8, 9)


# Public page


def test_the_answer_comes_first(client, school, monkeypatch):
    at(monkeypatch, date(2027, 1, 20))
    page = client.get("/schulferien/").content.decode()
    assert "Nächste Ferien: <strong>Sportferien</strong>, 30. Januar bis 14. Februar 2027" in page
    assert "Noch 10 Tage" in page and "Die Schule beginnt wieder am Montag, 15. Februar 2027" in page
    assert "Nachmittag frei" in page and "Schulpflege" in page and "Noch nicht geprüft" in page
    assert "nächste Schuljahr ist noch nicht erfasst" in page
    at(monkeypatch, date(2027, 1, 30))
    page = client.get("/schulferien/").content.decode()
    assert "Jetzt sind Ferien: <strong>Sportferien</strong>, noch bis Sonntag, 14. Februar 2027" in page
    at(monkeypatch, date(2027, 9, 1))
    page = client.get("/schulferien/").content.decode()
    assert "noch nicht erfasst" in page and "reichen bis 8. August 2027" in page


def test_two_schools_side_by_side(client, school, monkeypatch):
    at(monkeypatch, date(2027, 1, 20))
    other = SchoolCalendar.objects.create(name="Kreisschule", slug="kreis", source="Kreis")
    fill(other, sport=(date(2027, 2, 8), date(2027, 2, 19)))
    page = client.get("/schulferien/").content.decode()
    assert "Gemeinsam frei:</strong> 6. Februar bis 14. Februar 2027" in page and "Gleich für alle" in page
    only = client.get("/schulferien/?k=kreis").content.decode()
    assert "6. Februar bis 21. Februar 2027" in only and "Gemeinsam frei" not in only
    DayOff.objects.filter(year__calendar=other, name="Sportferien").update(
        starts_on=date(2027, 3, 1), ends_on=date(2027, 3, 5)
    )
    assert "Keine gemeinsamen freien Tage" in client.get("/schulferien/").content.decode()
    DayOff.objects.filter(year__calendar=other, name="Letzter Tag").delete()
    assert "Nur Primarschule" in client.get("/schulferien/").content.decode()


def test_calendar_file_has_first_and_last_day(client, school, monkeypatch):
    at(monkeypatch, date(2027, 1, 20))
    text = client.get("/schulferien/primar/schulferien.ics").content.decode()
    assert "DTSTART;VALUE=DATE:20270130\r\nDTEND;VALUE=DATE:20270215" in text
    assert "SUMMARY:Letzter Tag (Nachmittag frei)" in text


def test_module_switch_and_hidden_calendars(client, school):
    school.is_public = False
    school.save()
    assert client.get("/schulferien/primar/schulferien.ics").status_code == 404
    assert "Primarschule" not in client.get("/schulferien/").content.decode()
    SiteConfig.objects.update(modules=[])
    assert (
        client.get("/schulferien/").status_code == 404 and "schulferien" not in client.get("/leben/").content.decode()
    )
    assert clerk("view_schoolyear").get("/admin/school/schoolyear/").status_code == 200


def test_search_and_assistant(client, school):
    from .test_mcp import _call_tool

    cache.clear()
    rebuild()
    assert [h.title for h in search("Ferien")] == ["Schulferien Primarschule"]
    result = _call_tool(client, "school_holidays").json()["result"]["structuredContent"]
    assert result["calendars"][0]["name"] == "Primarschule" and "guess" in result["note"]
    assert _call_tool(client, "school_holidays", {"calendar": "Unsinn"}).json()["result"]["isError"]
    hits = _call_tool(client, "search", {"query": "Ferien"}).json()["result"]["structuredContent"]["results"]
    assert hits[0]["url"].endswith("/schulferien/?k=primar")
    SiteConfig.objects.update(modules=["assistants"])
    cache.clear()
    assert "error" in _call_tool(client, "school_holidays").json()


# Entering a year


def test_names_come_from_last_year_but_dates_do_not(school):
    client = clerk("add_schoolyear", "view_schoolyear")
    page = client.get(ADD)
    rows = {f.initial.get("name"): f.initial for f in page.context["formset"].forms}
    assert "starts_on" not in rows["Sportferien"] and "1. Feb" in rows["Sportferien"]["last_year"]
    assert rows["Karfreitag"]["starts_on"] == date(2028, 4, 14)


def test_a_normal_year_is_saved_at_once(school):
    rows = [
        ("holidays", "Herbstferien", "2027-10-04", "2027-10-15"),
        ("free", "Weiterbildung", "2027-11-10", ""),
        ("holidays", "Sommerferien", "2028-07-01", "2028-08-06"),
        ("holidays", "", "", ""),
    ]
    answer = clerk("add_schoolyear", "view_schoolyear").post(ADD, payload(school, "2027-08-09", "2028-06-30", rows))
    assert answer.status_code == 302
    year = school.years.last()
    assert year.days.count() == 3 and year.days.get(name="Weiterbildung").ends_on == date(2027, 11, 10)
    assert year.origin == "hand"


def test_mistakes_stop_and_odd_values_ask(school):
    client = clerk("add_schoolyear", "view_schoolyear")
    rows = [("holidays", "A", "2027-10-04", "2027-10-15"), ("holidays", "B", "2027-10-15", "2027-10-20")]
    page = client.post(ADD, payload(school, "2027-08-09", "2028-06-30", rows)).content.decode()
    assert "überschneiden sich" in page and school.years.count() == 1
    rows = [("holidays", "Herbstferien", "2026-10-04", "2026-10-15")]
    page = client.post(ADD, payload(school, "2027-08-09", "2028-06-30", rows)).content.decode()
    assert "Stimmt die Jahreszahl?" in page
    rows = [("holidays", "Herbstferien", "2027-10-04", "2027-12-15"), ("holidays", "Sportferien", "", "")]
    data = payload(school, "2027-08-09", "2028-06-30", rows)
    asked = client.post(ADD, data)
    page = asked.content.decode()
    assert "dauert 73 Tage" in page and "«Sportferien» hat kein Datum" in page and school.years.count() == 1
    # The answer only counts for exactly what was shown.
    changed = {**data, "days-0-ends_on": "2027-12-16", "gesehen": asked.context["seal"]}
    assert client.post(ADD, changed).status_code == 200 and school.years.count() == 1
    assert client.post(ADD, {**data, "gesehen": asked.context["seal"]}).status_code == 302
    assert school.years.count() == 2
    clash = client.post(ADD, payload(school, "2027-06-01", "2028-06-30", rows)).content.decode()
    assert "überschneidet sich mit dem Schuljahr" in clash


def test_followers_are_shown_first_and_rolled_back(school, monkeypatch):
    calls = []

    def follower(calendar, inform):
        calls.append((calendar.years.count(), inform))
        return [hooks.Effect("Training", ["Di, 2. Februar fällt weg"])]

    monkeypatch.setattr(hooks, "_followers", [follower])
    year = school.years.get()
    client = clerk("change_schoolyear", "view_schoolyear", "delete_schoolyear")
    url = reverse("admin:school_schoolyear_change", args=[year.pk])
    asked = client.post(url, {"schritt": "loeschen"})
    assert "Training" in asked.content.decode() and SchoolYear.objects.count() == 1
    assert client.post(url, {"schritt": "loeschen", "gesehen": asked.context["seal"]}).status_code == 302
    assert SchoolYear.objects.count() == 0 and calls == [(0, True), (0, False)]


def test_a_deleted_row_stays_marked_until_it_is_confirmed(school, monkeypatch):
    monkeypatch.setattr(hooks, "_followers", [lambda calendar, inform: [hooks.Effect("Training")]])
    year = school.years.get()
    client = clerk("change_schoolyear", "view_schoolyear")
    url = reverse("admin:school_schoolyear_change", args=[year.pk])
    data = _values(client.get(url)) | {"days-0-DELETE": "on", "schritt": "speichern"}
    asked = client.post(url, data)
    assert year.days.count() == 6 and asked.content.decode().count("checked") >= 2
    data = _values(asked) | {"days-0-DELETE": "on", "schritt": "speichern", "gesehen": asked.context["seal"]}
    assert client.post(url, data).status_code == 302 and year.days.count() == 5


def _values(response):
    """What the browser would send back."""
    import re
    from html import unescape

    page = response.content.decode()
    page = page[page.index('class="desk-form"') :]
    found = {}
    for tag in re.findall(r"<input[^>]*>", page):
        attrs = {k: unescape(v) for k, v in re.findall(r'([\w-]+)="([^"]*)"', tag)}
        if attrs.get("name") and attrs.get("type") != "checkbox":
            found[attrs["name"]] = attrs.get("value", "")
    for name, options in re.findall(r'<select name="([^"]+)".*?>(.*?)</select>', page, re.S):
        chosen = re.search(r'value="([^"]*)" selected', options)
        found[name] = chosen[1] if chosen else re.search(r'value="([^"]*)"', options)[1]
    return found


def test_more_rows_keep_the_input(school):
    client = clerk("add_schoolyear", "view_schoolyear")
    data = payload(school, "2027-08-09", "2028-06-30", [("free", "Brücke", "2027-11-10", "")], schritt="zeilen")
    page = client.post(ADD, data)
    assert len(page.context["formset"].forms) == 6 and 'value="Brücke"' in page.content.decode()


def test_permissions(school):
    year = school.years.get()
    url = reverse("admin:school_schoolyear_change", args=[year.pk])
    reader = clerk("view_schoolyear")
    assert reader.get(url).status_code == 200 and reader.post(url, {}).status_code == 403
    assert reader.get(ADD).status_code == 403
    assert clerk().get(url).status_code == 403
    assert clerk("change_schoolyear", "view_schoolyear").post(url, {"schritt": "loeschen"}).status_code == 403


def test_the_clerk_is_reminded(school):
    today = timezone.localdate()
    SchoolYear.objects.update(starts_on=today - timedelta(days=250), ends_on=today + timedelta(days=60))
    assert editor.next_year_missing()[0][0] == school
    client = clerk("add_schoolyear", "view_schoolyear")
    assert "nächstes Schuljahr erfassen" in client.get("/admin/").content.decode()
    assert "Die Daten reichen nur bis" in client.get("/admin/school/schoolyear/").content.decode()


def test_the_demo_fits_every_season(client, demo):
    assert current_year(date(2027, 7, 1)) == 2026 and current_year(date(2027, 8, 20)) == 2027
    page = client.get("/schulferien/").content.decode()
    assert "Gemeinsam frei" in page and "ist noch nicht erfasst" in page
    assert "Schulferien" in client.get("/leben/").content.decode()
