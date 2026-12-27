import io
import re
import struct
import time
from datetime import UTC, datetime, timedelta

import pytest
from cryptography.fernet import Fernet
from django.contrib.auth.models import Group, User
from django.core import mail
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from apps.accounts.roles import sync_roles
from apps.core.models import Erasure, SiteConfig
from apps.directory.models import Department
from apps.forms import spam
from apps.forms.models import AccessLog
from apps.geo import client as geo_client
from apps.geo import maps
from apps.geo.models import Address, GeoState, MapSheet
from apps.pii.models import Confirmation
from apps.reports import photos, services, tasks, views
from apps.reports.models import Category, Report, ReportPhoto, ReportSettings
from apps.rooms.models import Mail
from apps.search.engine import rebuild, search

pytestmark = pytest.mark.django_db
NEW = "/schaden-melden/neu/"
NOW = datetime(2027, 1, 4, 9, 0, tzinfo=UTC)
SECRETS = ["Rosa Geheim", "rosa@example.org", "079 123 45 67", "Der Pfosten ist krumm", "hinter der Scheune"]
DETAILS = dict(zip(("name", "email", "telefon", "beschreibung", "ort"), SECRETS, strict=True))


@pytest.fixture(autouse=True)
def world(settings, monkeypatch):
    """A commune of 4 x 3 km with one street."""
    cache.clear()
    settings.FORMS_KEY = Fernet.generate_key().decode()
    settings.SITE_URL = "https://testwil.example.org"
    monkeypatch.setattr(spam, "MIN_SECONDS", 0)
    monkeypatch.setattr(timezone, "now", lambda: NOW)
    monkeypatch.setattr(geo_client, "_send", lambda *args: pytest.fail("Nothing may be asked outside here"))
    office = Department.objects.create(name="Werkhof", slug="werkhof", email="werkhof@example.org", phone="+41 00 1")
    other = Department.objects.create(name="Bauamt", slug="bauamt", email="bau@example.org")
    SiteConfig.objects.create(name="Testwil", modules=["reports", "assistants"], bfs_number=9999)
    GeoState(bfs_number=9999, bbox=[2600000, 1200000, 2604000, 1203000]).save()
    for i, number in enumerate(("1", "3")):
        Address.objects.create(
            egid=i, entrance=0, street="Dorfweg", number=number, east=2602000 + 40 * i, north=1201500,
            street_search="dorfweg", number_search=number,
        )  # fmt: skip
    ReportSettings(department=office).save()
    Category.objects.create(name="Beleuchtung")
    Category.objects.create(name="Signale", department=other)


def light():
    return Category.objects.get(name="Beleuchtung")


def make(**kwargs):
    values = {"category": light(), "east": 2602000, "north": 1201500, "street": "Dorfweg", "is_public": True}
    values["contact_until"] = timezone.localdate() + timedelta(days=365)
    report = Report(**(values | kwargs))
    report.data = {"text": SECRETS[3], "place": SECRETS[4]}
    report.all_contact = {"name": SECRETS[0], "email": SECRETS[1], "phone": SECRETS[2]}
    report.renew_link()
    report.save()
    return report


def token_of(response):
    return re.search(r'name="seite" value="([^"]+)"', response.content.decode())[1]


def send(client, **kwargs):
    data = {"seite": token_of(client.get(NEW)), "kategorie": light().pk, "ost": 2602010, "nord": 1201505}
    return client.post(NEW, data | DETAILS | {"schritt": "senden"} | kwargs)


def picture(kind="JPEG", size=(2000, 1000)):
    exif = Image.Exif()
    exif[271] = "GEHEIMPHONE"
    exif.get_ifd(0x8825)[2] = (46.0, 39.0, 20.0)
    out = io.BytesIO()
    Image.new("RGB", size, "#2a6").save(out, kind, exif=exif)
    return SimpleUploadedFile("IMG_1.jpg", out.getvalue(), "image/jpeg")


def clerk():
    sync_roles()
    user = User.objects.create_user("werk", password="ein-langes-passwort", is_staff=True)
    user.groups.add(Group.objects.get(name="Schadenmeldungen"))
    client = Client()
    client.force_login(user)
    return client


def desk(report):
    return reverse("admin:reports_report_change", args=[report.pk])


# The map


def test_the_grid_covers_the_commune_and_nothing_else():
    area = maps.Area.load()
    assert area.whole.box[0] <= 2600000 and area.whole.box[2] >= 2604000
    for east, north in ((2600000, 1200000), (2604000, 1203000), (2602345, 1201234)):
        for level in range(area.top + 1):
            view = area.view_at(level, east, north)
            x, y = view.pixel(east, north)
            again = view.point(x, y)
            assert abs(again[0] - east) <= maps.SCALES[level] and abs(again[1] - north) <= maps.SCALES[level]
    assert area.view(area.top + 1) is None and area.view(0, 9999, 0) is None and area.view(0, -1, 0) is None
    assert area.read("quatsch") == area.read("0-9999-1") == area.whole


def test_map_images_are_asked_for_once_and_come_from_us(client, monkeypatch):
    asked = []
    out = io.BytesIO()
    Image.new("RGB", maps.SIZE).save(out, "JPEG")

    def answer(host, path, *args):
        asked.append((host, path))
        return geo_client.Answer(200, out.getvalue())

    monkeypatch.setattr(geo_client, "_send", answer)
    url = maps.Area.load().whole.url
    for _ in range(2):
        response = client.get(url)
        assert response.status_code == 200 and response["Content-Type"] == "image/webp"
    assert len(asked) == 1 and asked[0][0] == "wms.geo.admin.ch" and MapSheet.objects.count() == 1
    assert client.get("/grundstueck/karte/0/9999/0/").status_code == 404
    MapSheet.objects.update(fetched_at=NOW - timedelta(days=200))
    maps.forget_old()
    assert not MapSheet.objects.exists()


def test_a_broken_map_does_not_stop_the_form(client, monkeypatch):
    monkeypatch.setattr(geo_client, "_send", lambda *args: geo_client.Answer(200, b"<ServiceException>"))
    assert client.get(maps.Area.load().whole.url).status_code == 503
    assert client.get(NEW).status_code == 200


def test_position_of_a_phone():
    # Example of swisstopo: 46 02 38.87 N, 8 43 49.79 E
    east, north = maps.from_wgs84(46.0441306, 8.7304972)
    assert abs(east - 2699999.76) < 1 and abs(north - 1099999.97) < 1


# Reporting


def test_a_tap_sets_the_point_and_goes_closer_without_javascript(client):
    page = {"seite": token_of(client.get(NEW)), "kategorie": light().pk}
    response = client.post(NEW, page | {"karte.x": "360", "karte.y": "240"})
    place = response.context["place"]
    assert response.status_code == 200 and place.category == light()
    assert place.view.level == maps.Area.load().top - 1 and place.pin
    assert "Der Punkt ist gesetzt" in response.content.decode()
    moved = client.post(
        NEW, page | {"schritt": f"ansicht-{place.around['north'].key}", "ost": 2602010, "nord": 1201505}
    )
    assert moved.context["place"].point == (2602010, 1201505)


def test_address_search_without_javascript(client):
    page = {"seite": token_of(client.get(NEW)), "kategorie": light().pk}
    several = client.post(NEW, page | {"schritt": "suchen", "q": "Dorfweg"}).context["place"]
    assert [a.number for a in several.choices] == ["1", "3"] and several.point is None
    chosen = client.post(NEW, page | {"adresse": several.choices[1].pk}).context["place"]
    assert chosen.point == (2602040, 1201500)
    assert client.post(NEW, page | {"schritt": "suchen", "q": "Dorfweg 1"}).context["place"].point == (2602000, 1201500)


@pytest.mark.parametrize("value", ["46.9,7.4", "0,0", "nan,nan", "x", "1", "1e999,3"])
def test_a_position_elsewhere_is_refused(client, value):
    place = client.post(NEW, {"standort": value}).context["place"]
    assert place.point is None and "Standort" in place.note


def test_a_description_is_enough_also_without_any_map(client):
    GeoState.objects.all().delete()
    page = client.get(NEW)
    assert 'type="image"' not in page.content.decode()
    data = {"seite": token_of(page), "kategorie": light().pk}
    assert client.post(NEW, data | {"schritt": "weiter"}).status_code == 422
    assert send(client, ost="", nord="").status_code == 302
    report = Report.objects.get()
    assert not report.is_on_map and report.title == "Beleuchtung" and report.data["place"] == SECRETS[4]
    assert SECRETS[4] not in client.get(report.public_path()).content.decode()


def test_points_outside_are_ignored(client):
    assert send(client, ost=2500000, nord=1100000, ort="").status_code == 422
    assert not Report.objects.exists()


def test_nearby_reports_come_before_the_form(client):
    near, far = make(), make(east=2602900)
    hidden, done = make(is_public=False), make(status="done", closed_on=NOW.date())
    data = {"seite": token_of(client.get(NEW)), "kategorie": light().pk, "ost": 2602030, "nord": 1201500}
    response = client.post(NEW, data | {"schritt": "weiter"})
    found = [r.pk for r, _ in response.context["found"]]
    assert near.pk in found and done.pk in found and far.pk not in found and hidden.pk not in found
    assert "beschreibung" in client.post(NEW, data | {"schritt": "neu"}).content.decode()


def test_public_pages_know_only_the_rough_place(client):
    """Two places in the same square of 20 m look the same to everybody but the clerk and who reported it."""
    one, two = make(east=2602001, north=1201501), make(east=2602019, north=1201518)
    assert one.public_point == two.public_point == (2602010, 1201510)
    pins = {r.pk: place for r, *place in client.get(reverse("reports")).context["pins"]}
    assert pins[one.pk] == pins[two.pk]
    public = [client.get(r.public_path()).context for r in (one, two)]
    assert public[0]["pin"] == public[1]["pin"] and public[0]["view"].key == public[1]["view"].key
    private = [client.get(r.private_path()).context["pin"] for r in (one, two)]
    assert private[0] != private[1]


def test_nearby_does_not_give_the_exact_place_away():
    make(east=2602001, north=1201501)
    make(east=2602019, north=1201518)
    for east in range(2601880, 2602150, 7):
        found = services.nearby(east, 1201510)
        assert len(found) in (0, 2) and len({metres for _, metres in found}) < 2


def test_seen_too_counts_once_and_keeps_nothing(client):
    report, url = make(), None
    url = reverse("report_seen", args=[report.pk])
    for _ in range(3):
        assert client.post(url).status_code == 302
    report.refresh_from_db()
    assert report.seen_count == 1
    assert client.get(url).status_code == 405


def test_what_is_public_at_once_and_what_never(client):
    response = send(client, fotos=picture())
    report = Report.objects.get()
    assert response.url == report.private_path() and report.street == "Dorfweg"
    photo = report.photos.get()
    pages = [reverse("reports"), report.public_path(), report.public_path() + "?danke=1"]
    for url in pages:
        body = client.get(url).content.decode()
        assert "Beleuchtung, Dorfweg" in body and "Eingegangen" in body
        assert not [s for s in (*SECRETS, report.reference_text, report.token) if s in body]
    assert client.get(reverse("report_photo", args=[report.pk, photo.pk, "gross"])).status_code == 404
    own = client.get(response.url)
    assert all(s in own.content.decode() for s in SECRETS[3:])
    assert "no-store" in own["Cache-Control"] and own["Referrer-Policy"] == "no-referrer"
    assert client.get(reverse("report_own_photo", args=[report.token, photo.pk, "klein"])).status_code == 200


def test_the_database_does_not_show_secrets(client):
    send(client, fotos=picture())
    row = Report.objects.filter().values().get()
    text = " ".join(str(bytes(v) if isinstance(v, memoryview) else v) for v in row.values())
    assert not [s for s in SECRETS if s in text]
    assert Report.objects.get().token not in text


def test_the_commune_can_look_first(client):
    ReportSettings.objects.update(show_at_once=False)
    send(client)
    report = Report.objects.get()
    assert client.get(report.public_path()).status_code == 404
    assert (
        "erst öffentlich, wenn"
        in client.post(NEW, {"kategorie": light().pk, "ort": "x", "schritt": "weiter"}).content.decode()
    )


def test_photos_lose_everything_but_the_pixels(client):
    send(client, fotos=picture())
    photo = ReportPhoto.objects.get()
    from apps.forms import crypto

    for column in (photo.small_encrypted, photo.large_encrypted):
        content = crypto.decrypt(column)
        image = Image.open(io.BytesIO(content))
        assert image.format == "WEBP" and not image.getexif() and max(image.size) <= 1600
        assert b"GEHEIMPHONE" not in content and b"EXIF" not in content


def test_bad_photos_are_explained_and_good_ones_kept(client):
    bad = SimpleUploadedFile("notiz.jpg", b"kein Bild", "image/jpeg")
    page = send(client, fotos=[picture(), bad])
    assert page.status_code == 422 and "notiz.jpg" in page.content.decode()
    assert not Report.objects.exists() and ReportPhoto.objects.count() == 1
    ReportPhoto.objects.update(created_at=NOW)  # The default holds on to the real clock
    body = page.content.decode()
    key = re.search(r'name="foto" value="([^"]+)"', body)[1]
    data = {"seite": token_of(page), "kategorie": light().pk, "ost": 2602010, "nord": 1201505, "schritt": "senden"}
    # The key does not work on another page.
    send(client, foto=key)
    assert Report.objects.get().photos.count() == 0
    client.post(NEW, data | DETAILS | {"foto": key})
    assert Report.objects.first().photos.count() + Report.objects.last().photos.count() == 1
    assert send(client, fotos=[picture() for _ in range(4)]).status_code == 422


def test_sending_twice_gives_one_report(client):
    data = {"seite": token_of(client.get(NEW)), "kategorie": light().pk, "ost": 2602010, "nord": 1201505}
    data |= DETAILS | {"schritt": "senden"}
    assert client.post(NEW, data).url == client.post(NEW, data).url
    assert Report.objects.count() == 1


def test_traps_and_limits(client, monkeypatch):
    assert send(client, webseite="x").status_code == 422
    assert send(client, seite="gefälscht").status_code == 422
    monkeypatch.setattr("apps.reports.views.REPORTS_PER_HOUR", 0)
    assert send(client).status_code == 422
    assert not Report.objects.exists()


def test_without_a_key_nothing_is_lost_silently(client, settings):
    settings.FORMS_KEY, settings.DEBUG = "", False
    assert send(client).status_code == 503


def test_no_contact_no_mail_to_a_person(client):
    send(client, name="", email="", telefon="")
    assert Report.objects.get().contact == {}


# The private link


def test_mails_carry_the_link_and_nothing_typed(client, django_capture_on_commit_callbacks):
    with django_capture_on_commit_callbacks(execute=True):
        send(client)
    report = Report.objects.get()
    assert sorted(m.to[0] for m in mail.outbox) == ["rosa@example.org", "werkhof@example.org"]
    for m in mail.outbox:
        assert not [s for s in SECRETS if s in m.body + m.subject]
        assert (report.token in m.body) == (m.to == ["rosa@example.org"])


def test_withdrawing_deletes_all_at_once_but_only_in_the_beginning(client):
    send(client, fotos=picture())
    report = Report.objects.get()
    url = reverse("report_withdraw", args=[report.token])
    Report.objects.update(status="progress")
    client.post(url)
    assert Report.objects.exists()
    Report.objects.update(status="new")
    assert client.get(url).status_code == 200 and Report.objects.exists()
    client.post(url)
    assert not Report.objects.exists() and not ReportPhoto.objects.exists() and Erasure.objects.count() == 1
    assert client.get(report.private_path()).status_code == 410


# Deleting


def test_expiry_does_not_need_a_worker(client):
    today = NOW.date()
    shown = make(status="done", closed_on=today - timedelta(days=29))
    over = make(status="done", closed_on=today - timedelta(days=30), delete_on=today + timedelta(days=60))
    gone = make(status="done", closed_on=today - timedelta(days=90), delete_on=today)
    assert client.get(shown.public_path()).status_code == 200
    assert client.get(over.public_path()).status_code == client.get(gone.public_path()).status_code == 404
    assert client.get(over.private_path()).status_code == 200 and client.get(gone.private_path()).status_code == 410
    late = make(contact_until=today)
    assert late.contact == {} and late.all_contact


def test_nightly_deletes_what_is_due():
    today = NOW.date()
    make(status="done", closed_on=today - timedelta(days=90), delete_on=today)
    kept, old = make(), make()
    Report.objects.filter(pk=old.pk).update(contact_until=today)
    ReportPhoto.objects.create(small_encrypted=b"x", large_encrypted=b"x", created_at=NOW - timedelta(days=2))
    assert tasks.nightly() == 1
    assert set(Report.objects.values_list("pk", flat=True)) == {kept.pk, old.pk}
    assert Report.objects.get(pk=old.pk).all_contact == {} and Report.objects.get(pk=kept.pk).contact
    assert not ReportPhoto.objects.exists()


# The office


def test_one_click_in_the_list(client, django_capture_on_commit_callbacks):
    report, staff = make(), clerk()
    listing = staff.get(reverse("admin:reports_report_changelist")).content.decode()
    assert f"{report.pk}:done" in listing and "Werkhof" in listing and not [s for s in SECRETS if s in listing]
    url = reverse("admin:reports_quick_status")
    assert staff.get(url).status_code == 405 and Client().post(url, {"ziel": f"{report.pk}:done"}).status_code == 302
    report.refresh_from_db()
    assert report.status == "new"
    with django_capture_on_commit_callbacks(execute=True):
        response = staff.post(url, {"ziel": f"{report.pk}:done"}, headers={"referer": "https://evil.example/"})
    assert "evil" not in response.url
    report = Report.objects.get()
    assert report.status == "done" and report.delete_on == NOW.date() + timedelta(days=90)
    assert [m.to for m in mail.outbox] == [["rosa@example.org"]]
    staff.post(url, {"ziel": f"{report.pk}:progress"})
    report = Report.objects.get()
    assert report.is_open and report.closed_on is None and report.delete_on is None


def test_text_and_photos_need_a_clerk_who_answers(client):
    send(client, fotos=[picture(), picture()])
    report, staff = Report.objects.get(), clerk()
    first, second = report.photos.all()
    page = staff.get(desk(report))
    body = page.content.decode()
    assert all(s in body for s in SECRETS) and AccessLog.objects.filter(reference=report.reference).count() == 1
    assert not re.search(r'name="personendaten"[^>]*checked', body)
    data = {"schritt": "freigeben", "text_zeigen": "1", "text": "Pfosten krumm", "fotos": [first.pk]}
    for answer in ({}, {"personendaten": "yes"}):
        refused = staff.post(desk(report), data | answer)
        # The ticks stay, so that nothing is left out by a second click
        assert refused.status_code == 200 and refused.context["shows_text"] and refused.context["chosen"]
    assert not Report.objects.get().public_text and not report.photos.filter(is_public=True).exists()
    assert staff.post(desk(report), data | {"personendaten": "no"}).status_code == 302
    public = client.get(report.public_path()).content.decode()
    assert "Pfosten krumm" in public and SECRETS[3] not in public
    assert client.get(reverse("report_photo", args=[report.pk, first.pk, "gross"])).status_code == 200
    assert client.get(reverse("report_photo", args=[report.pk, second.pk, "gross"])).status_code == 404
    staff.post(desk(report), {"schritt": "sperren"})
    assert client.get(reverse("report_photo", args=[report.pk, first.pk, "gross"])).status_code == 404


@pytest.mark.parametrize("step", ["freigeben", "stand"])
def test_what_looks_like_personal_data_is_asked_once_more(step):
    report, staff = make(), clerk()
    text = "Hans Muster, 079 123 45 67, hat das gesehen."
    data = {"schritt": step, "text_zeigen": "1", "text": text, "personendaten": "no", "stand": "done", "antwort": text}
    asked = staff.post(desk(report), data)
    assert asked.status_code == 200 and asked.context["question"]
    report.refresh_from_db()
    assert not report.public_text and not report.answer and report.status == "new"
    assert staff.post(desk(report), data | {"_pii_seen": "erfunden"}).status_code == 200
    assert staff.post(desk(report), data | {"_pii_seen": asked.context["question"]["token"]}).status_code == 302
    report.refresh_from_db()
    assert text in (report.public_text, report.answer) and Confirmation.objects.exists()


def test_another_office_and_an_answer(client, django_capture_on_commit_callbacks):
    report, staff = make(), clerk()
    with django_capture_on_commit_callbacks(execute=True):
        staff.post(desk(report), {"schritt": "kategorie", "kategorie": Category.objects.get(name="Signale").pk})
    assert [m.to for m in mail.outbox] == [["bau@example.org"]]
    assert staff.post(desk(report), {"schritt": "stand", "stand": "passed_on", "antwort": ""}).status_code == 200
    staff.post(desk(report), {"schritt": "stand", "stand": "passed_on", "antwort": "Ging an den Kanton."})
    assert "Ging an den Kanton." in client.get(report.public_path()).content.decode()
    staff.post(desk(report), {"schritt": "verbergen"})
    assert client.get(report.public_path()).status_code == 404


def test_staff_without_the_role_see_nothing():
    report = make()
    user = User.objects.create_user("andere", password="ein-langes-passwort", is_staff=True)
    other = Client()
    other.force_login(user)
    assert other.get(desk(report)).status_code == 403
    assert other.post(reverse("admin:reports_quick_status"), {"ziel": f"{report.pk}:done"}).status_code == 403


# Around it


def test_the_module_can_be_off(client):
    report = make()
    url = maps.Area.load().whole.url
    SiteConfig.objects.update(modules=[])
    for path in (reverse("reports"), NEW, report.public_path(), report.private_path(), url):
        assert client.get(path).status_code == 404


def test_emergency_numbers_come_first(client):
    for path in (reverse("reports"), NEW, make().public_path()):
        body = client.get(path).content.decode()
        assert all(f"tel:{n}" in body for n in (117, 118, 144, 112)) and body.index("tel:117") < body.index("<h1")


def test_only_the_form_may_ask_for_the_position(client):
    assert "geolocation=(self)" in client.get(NEW)["Permissions-Policy"]
    assert "geolocation=()" in client.get(reverse("reports"))["Permissions-Policy"]


def test_the_page_is_found_but_no_report(client):
    make(public_text="Zauberwort")
    SiteConfig.load().save()
    rebuild()
    assert "Schaden melden" in [r.title for r in search("Schlagloch")]
    assert not search("Zauberwort")


def test_assistants_learn_no_text():
    from apps.reports.assistant import tool_list_damage_reports

    make(public_text="Auch das nicht")
    request = type("R", (), {"build_absolute_uri": lambda self, path="/": f"https://x{path}"})()
    answer = str(tool_list_damage_reports(request, SiteConfig.load(), {}))
    assert "Dorfweg" in answer and not [s for s in (*SECRETS, "Auch das nicht") if s in answer]


def test_the_demo_stores_nothing_and_asks_nobody(client, demo, settings):
    settings.DEMO_FOLDER = "demo/musterwil"
    before = Report.objects.count(), Mail.objects.count()
    area = maps.Area.load()
    assert (
        client.get(area.whole.url).status_code == client.get(area.view_at(0, *area.whole.middle).url).status_code == 200
    )
    page = client.get(NEW)
    assert "Guttannen" in page.content.decode() and "keine echten Daten" in page.content.decode()
    east, north = (round(v) for v in area.whole.middle)
    response = send(client, ost=east, nord=north, fotos=picture())
    shown = client.get(response.url)
    assert "Das ist eine Demo" in shown.content.decode()
    assert not [s for s in SECRETS if s in shown.content.decode() + response.url]
    report = Report.objects.public().filter(status="new").first()
    count = report.seen_count
    client.post(reverse("report_seen", args=[report.pk]))
    assert (Report.objects.count(), Mail.objects.count()) == before and not ReportPhoto.objects.exists()
    assert Report.objects.get(pk=report.pk).seen_count == count


def test_the_public_demo_loads_without_a_key_and_without_contacts(settings, db):
    from django.core.management import call_command

    settings.FORMS_KEY, settings.DEBUG, settings.DEMO_FOLDER = "", False, "demo/musterwil"
    call_command("load_commune", "demo/musterwil", reset=True, verbosity=0)
    assert Report.objects.exists()
    assert not Report.objects.exclude(contact_encrypted=b"").exists()
    assert not Report.objects.exclude(data_encrypted=b"").exists()


# Cheap requests with a large effect


def endless_jpeg(scans=20_000, side=7000):
    """A progressive JPEG with many empty passes: small to send, minutes to read."""
    tables = b"\xff\xdb\0\x43\0" + b"\1" * 64
    tables += b"\xff\xc2" + struct.pack(">HBHHB", 11, 8, side, side, 1) + b"\1\x11\0"
    for kind, code in ((0, b"\0"), (0x10, b"\xe0")):
        tables += b"\xff\xc4" + struct.pack(">HB", 20, kind) + b"\1" + b"\0" * 15 + code
    blocks = ((side + 7) // 8) ** 2
    first = b"\xff\xda\0\x08\1\1\0\0\0\0" + b"\0" * (blocks // 8 + 1)
    empty = b"\0\0" * (blocks // 16384 + 1)
    rest = b"".join(b"\xff\xda\0\x08\1\1\0" + bytes([1 + n % 63] * 2 + [0]) + empty for n in range(scans))
    return b"\xff\xd8" + tables + first + rest + b"\xff\xd9"


def test_photos_that_take_forever_are_given_up(client, monkeypatch):
    monkeypatch.setattr(photos, "SECONDS", 2)
    bomb = endless_jpeg()
    assert len(bomb) < photos.MOST * 1024 * 1024
    started = time.monotonic()
    page = send(client, fotos=[SimpleUploadedFile(f"{n}.jpg", bomb, "image/jpeg") for n in range(3)])
    assert time.monotonic() - started < 5  # Together, not each
    assert page.status_code == 422 and "braucht zu lange" in page.content.decode()
    assert not ReportPhoto.objects.exists()


def test_what_somebody_erased_stays_erased(client):
    out = io.BytesIO()
    Image.new("RGBA", (100, 100), (255, 0, 0, 0)).save(out, "PNG")
    send(client, fotos=SimpleUploadedFile("a.png", out.getvalue(), "image/png"))
    from apps.forms import crypto

    image = Image.open(io.BytesIO(crypto.decrypt(ReportPhoto.objects.get().large_encrypted)))
    assert min(image.getpixel((50, 50))) > 250


def test_photos_are_only_kept_after_the_checks(client):
    assert send(client, fotos=picture(), seite="erfunden").status_code == 422
    page = send(client, fotos=picture(), webseite="Maschine")
    assert "Fotos nochmals" in page.content.decode()
    assert not ReportPhoto.objects.exists()
    # A mistake in the form is something else: then the photo stays for the next try.
    send(client, fotos=picture(), beschreibung="")
    assert ReportPhoto.objects.count() == 1


def test_photos_have_limits(client, monkeypatch):
    monkeypatch.setattr(views, "PHOTOS_PER_HOUR", 2)
    assert send(client, fotos=[picture() for _ in range(3)]).status_code == 422
    assert ReportPhoto.objects.count() == 2
    cache.clear()
    monkeypatch.setattr(photos, "MOST_WAITING", 2)
    assert "keine Fotos annehmen" in send(client, fotos=picture()).content.decode()
    assert ReportPhoto.objects.count() == 2
    assert send(client).status_code == 302


def test_a_slow_map_service_is_left_alone_for_a_while(client, monkeypatch):
    asked = []

    def answer(*args):
        asked.append(args)
        raise TimeoutError

    monkeypatch.setattr(geo_client, "_send", answer)
    for column in range(3):
        assert client.get(f"/grundstueck/karte/0/{column}/0/").status_code == 503
    assert len(asked) == 1


def test_a_full_store_of_maps_makes_room(client, monkeypatch):
    out = io.BytesIO()
    Image.new("RGB", maps.SIZE).save(out, "JPEG")
    monkeypatch.setattr(maps, "MOST_SHEETS", 2)
    monkeypatch.setattr(geo_client, "_send", lambda *args: geo_client.Answer(200, out.getvalue()))
    for column in range(3):
        assert client.get(f"/grundstueck/karte/0/{column}/0/").status_code == 200
    monkeypatch.setattr(geo_client, "_send", lambda *args: pytest.fail("It should be there"))
    assert client.get("/grundstueck/karte/0/2/0/").status_code == 200
    assert MapSheet.objects.count() == 2


def test_parts_of_the_demo_map_are_cut_once(client, demo, monkeypatch):
    area = maps.Area.load()
    view = next(v for v in (area.view(0, c, 0) for c in range(3)) if maps.stored(v))
    monkeypatch.setattr(maps, "_webp", lambda image: pytest.fail("Cut again"))
    assert client.get(view.url).status_code == 200
