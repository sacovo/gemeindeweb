import hashlib
import io
import json
import re
import shutil
import subprocess
import threading
import time
import zipfile
from datetime import timedelta
from pathlib import Path

import pytest
from cryptography.fernet import Fernet
from django.contrib.auth.models import Permission, User
from django.core import mail
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection, transaction
from django.db.utils import DatabaseError
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from apps.core.models import Erasure, SiteConfig
from apps.directory.models import Department
from apps.forms import spam
from apps.forms.crypto import Unreadable
from apps.forms.models import AccessLog
from apps.notices.models import Notice
from apps.permits import archive, hooks, inspection, prepare, services, storage, tasks, views
from apps.permits.models import Dossier, DossierFile, Mail, PermitSettings, PreparedDraft, ProjectKind, Snapshot, hashed
from apps.publications import pdf
from apps.services.models import Service

pytestmark = pytest.mark.django_db
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 100
START = "/baugesuch/"
INQUIRY = {
    "titel": "Gartenhaus aufstellen",
    "beschrieb": "Ein Gartenhaus aus Holz.",
    "strasse": "Birkenweg 1",
    "frage": "Braucht es etwas?",
    "name": "Rosa Muster",
    "email": "rosa@example.org",
}
APPLICATION = {
    "titel": "Wintergarten anbauen",
    "strasse": "Birkenweg 1",
    "parzelle": "815",
    "name": "Rosa Muster",
    "adresse": {"strasse": "Birkenweg 1", "plz": "0000", "ort": "Musterwil"},
    "email": "rosa@example.org",
    "telefon": "079 000 00 00",
    "weitere": "Toni Muster",
    "eigentum": "Nein, anderen oder mehreren zusammen",
    "eigentuemer": "Erna Beispiel, Weg 2",
    "projekt": "Ein Architekturbüro oder jemand anderes",
    "verfasser": "Büro Strich",
    "beschrieb": "Aus Holz und Glas.",
}


def day(offset):
    return timezone.localdate() + timedelta(days=offset)


@pytest.fixture(autouse=True)
def _office(settings, tmp_path, monkeypatch, db):
    cache.clear()
    settings.PRIVATE_ROOT = tmp_path
    settings.PERMITS_KEEP_FREE = 0
    settings.FORMS_KEY = Fernet.generate_key().decode()
    monkeypatch.setattr(spam, "MIN_SECONDS", 0)
    office = Department.objects.create(name="Bauverwaltung", slug="bau", email="bau@example.org", phone="+41 00 1")
    SiteConfig.objects.create(name="Testwil", modules=["permits"], building_department=office, address="Dorf 1")
    PermitSettings(level=2).save()


def kind():
    return ProjectKind.objects.get(name="Etwas Kleines bauen")


def make(level=1, fields=None):
    values = dict(INQUIRY if level == 1 else APPLICATION) | (fields or {})
    return services.start(level, "rosa@example.org", values, kind().pk if level == 2 else None)


def send(dossier):
    with services.editing(dossier.token) as fresh:
        services.submit(fresh)
    return Dossier.objects.get(pk=dossier.pk)


def url(dossier, name="permit", *args):
    return reverse(name, args=[dossier.token, *args])


def put(client, dossier, content, name="plan.png", slot="", mark="1"):
    """Uploads like the script in the browser. Returns the last answer."""
    facts = {"name": name, "groesse": len(content), "unterlage": slot, "merkmal": mark}
    answer = client.post(url(dossier, "permit_upload_begin"), facts, headers={"Accept": "application/json"})
    while answer.status_code == 200 and not answer.json()["done"]:
        state = answer.json()
        piece = content[state["next"] * state["part"] :][: state["part"]]
        path = url(dossier, "permit_upload_part", state["id"], state["next"])
        answer = client.post(
            path, piece, content_type="application/octet-stream", headers={"Accept": "application/json"}
        )
    return answer


def staff(*codenames):
    user = User.objects.create_user(f"clerk{User.objects.count()}", is_staff=True)
    found = [
        Permission.objects.get(content_type__app_label=a, codename=c) for a, c in (n.split(".") for n in codenames)
    ]
    user.user_permissions.set(found)
    client = Client()
    client.force_login(user)
    return client


real = subprocess.Popen


def on_disk():
    return [p for p in storage.root().rglob("*") if p.is_file()] if storage.root().exists() else []


def plan(text="Situation 1:500", size="A3"):
    from weasyprint import HTML

    return HTML(string=f"<style>@page{{size:{size}}}</style><p>{text}").write_pdf()


# Starting


def test_start_page_offers_what_the_commune_chose(client):
    page = client.get(START).content.decode()
    assert "Voranfrage stellen" in page and "Baugesuch vorbereiten" in page and "Situationsplan" in page
    assert "noch nicht geprüft" in page and "ohne rechtliche Wirkung" in page
    ProjectKind.objects.update(checked_on=day(0))
    assert "noch nicht geprüft" not in client.get(START).content.decode()
    PermitSettings.objects.update(use_portal=True, portal_url="https://portal.example.org/")
    page = client.get(START).content.decode()
    assert "https://portal.example.org/" in page and "beginnen/gesuch" not in page and "Situationsplan" in page
    assert client.get("/baugesuch/beginnen/gesuch/").status_code == 404
    PermitSettings.objects.update(use_portal=False, level=1)
    page = client.get(START).content.decode()
    assert "beginnen/gesuch" not in page and "Voranfrage stellen" in page


def test_module_off_means_not_there(client):
    dossier = make()
    SiteConfig.objects.update(modules=[])
    for path in (START, "/baugesuch/beginnen/voranfrage/", url(dossier), url(dossier, "permit_upload")):
        assert client.get(path).status_code == 404


def test_level_three_cannot_be_chosen(admin_client):
    conf = PermitSettings.load()
    conf.level = 3
    with pytest.raises(ValidationError):
        conf.full_clean()
    with pytest.raises(DatabaseError), transaction.atomic():
        conf.save()
    page = admin_client.get("/admin/permits/permitsettings/1/change/").content.decode()
    assert "noch nicht verfügbar" in page


def test_module_needs_no_bfs_number(admin_client):
    path = reverse("admin:core_siteconfig_change", args=[1])
    data = {k: v for k, v in admin_client.get(path).context["adminform"].form.initial.items() if v is not None}
    data |= {"hours-TOTAL_FORMS": 0, "hours-INITIAL_FORMS": 0}
    assert admin_client.post(path, {**data, "modules": ["permits"]}).status_code == 302
    page = admin_client.post(path, {**data, "modules": ["permits", "votes"]}).content.decode()
    assert "brauchen die BFS-Nummer" in page


def test_starting_gives_a_link_on_screen_and_by_mail(client, django_capture_on_commit_callbacks):
    path = "/baugesuch/beginnen/gesuch/"
    page = client.get(path).content.decode()
    data = {"seite": re.search(r'name="seite" value="([^"]+)"', page)[1]}
    wrong = client.post(path, {**data, "email": "falsch"})
    assert wrong.status_code == 422 and 'value="falsch"' in wrong.content.decode()
    assert client.post(path, {**data, "email": "a@example.org", "webseite": "x"}).status_code == 422
    assert client.post(path, {"email": "a@example.org"}).status_code == 422
    assert not Dossier.objects.exists()
    with django_capture_on_commit_callbacks(execute=True):
        answer = client.post(path, {**data, "email": "rosa@example.org"})
    dossier = Dossier.objects.get()
    assert answer["Location"] == dossier.private_path()
    page = client.get(answer["Location"])
    assert dossier.token in page.content.decode() and "Wer den Link hat" in page.content.decode()
    assert page["Referrer-Policy"] == "no-referrer" and "no-store" in page["Cache-Control"]
    assert dossier.token in mail.outbox[0].body and mail.outbox[0].to == ["rosa@example.org"]


def test_without_key_nothing_starts(client, settings):
    settings.FORMS_KEY, settings.DEBUG = "", False
    page = client.get("/baugesuch/beginnen/voranfrage/").content.decode()
    data = {"seite": re.search(r'name="seite" value="([^"]+)"', page)[1], "email": "a@example.org"}
    assert client.post("/baugesuch/beginnen/voranfrage/", data).status_code == 503
    assert not Dossier.objects.exists()


# Links


def test_links_cannot_be_guessed_and_end(client):
    dossier = make()
    assert len(dossier.token) >= 43
    for token in ("x", dossier.token[:-1], dossier.token + "x", dossier.reference, dossier.token_hash, str(dossier.pk)):
        assert client.get(f"/baugesuch/d/{token}/").status_code == 410, token
    with connection.cursor() as cursor:
        cursor.execute("SELECT d::text FROM permits_dossier d")
        raw = str(cursor.fetchall())
    for secret in (dossier.token, "Rosa", b"Rosa".hex(), "rosa@", "Birkenweg"):
        assert secret not in raw
    old = url(dossier)
    new = client.post(url(dossier, "permit_renew"))["Location"]
    assert client.get(old).status_code == 410 and client.get(new).status_code == 200
    Dossier.objects.update(link_until=day(0))
    assert client.get(new).status_code == 410


def test_expired_link_opens_no_address(client):
    dossier = make()
    file = put(client, dossier, PNG).json()["id"]
    Dossier.objects.update(link_until=day(0))
    get = [url(dossier), url(dossier, "permit_step", "anfrage"), url(dossier, "permit_pdf")]
    get += [url(dossier, "permit_file", file), url(dossier, "permit_discard")]
    assert [client.get(p).status_code for p in get] == [410] * 5
    post = ["permit_renew", "permit_discard", "permit_upload", "permit_upload_begin", "permit_supplement"]
    assert [client.post(url(dossier, p)).status_code for p in post] == [410] * 5
    assert client.post(url(dossier, "permit_file_remove", file)).status_code == 410
    assert client.post(url(dossier, "permit_upload_part", file, 0)).status_code == 410


# Steps


def test_saving_over_several_visits(client):
    dossier = make(2, {k: "" for k in APPLICATION if k not in ("email", "adresse")} | {"adresse": {}})
    path = url(dossier, "permit_step", "was")
    answer = client.post(path, {"stand": 0, "art": kind().pk, "titel": "Pergola", "weiter": "spaeter"})
    assert answer["Location"] == url(dossier)
    page = client.get(path).content.decode()
    assert 'value="Pergola"' in page and f'value="{kind().pk}" checked' in page
    # Open questions are no error while saving, wrong answers are, and both are kept.
    path = url(dossier, "permit_step", "wer")
    answer = client.post(path, {"stand": 0, "telefon": "12", "name": "Rosa"})
    page = answer.content.decode()
    assert answer.status_code == 422 and "Gespeichert, aber" in page and "Bitte ausfüllen: Telefon" not in page
    assert 'value="12"' in client.get(path).content.decode() and 'value="Rosa"' in client.get(path).content.decode()
    answer = client.post(path, {"stand": 1, "telefon": "079 000 00 00", "name": "Rosa", "email": "rosa@example.org"})
    assert answer["Location"] == url(dossier, "permit_step", "beschrieb")


def test_two_people_at_the_same_time(client):
    dossier = make(2)
    path = url(dossier, "permit_step", "wo")
    assert client.post(path, {"stand": 0, "strasse": "Neu 1", "parzelle": "1"}).status_code == 302
    # Another step does not disturb.
    assert (
        client.post(url(dossier, "permit_step", "was"), {"stand": 0, "titel": "x", "art": kind().pk}).status_code == 302
    )
    late = client.post(path, {"stand": 0, "strasse": "Anders 2", "parzelle": "1"})
    page = late.content.decode()
    assert late.status_code == 409 and "Anders 2" in page and "Neu 1" in page
    assert Dossier.objects.get().data["fields"]["strasse"] == "Neu 1"
    stand = re.search(r'name="stand" value="(\d+)"', page)[1]
    assert client.post(path, {"stand": stand, "strasse": "Anders 2", "parzelle": "1"}).status_code == 302
    assert Dossier.objects.get().data["fields"]["strasse"] == "Anders 2"


def test_completeness_names_gaps_and_helpers_but_never_decides(client):
    dossier = make(2, {"telefon": "", "hoehe": ""})
    page = client.get(url(dossier, "permit_step", "pruefen")).content.decode()
    assert "Es fehlt: Situationsplan" in page and "Wer hilft: Geometerbüro" in page and "Die Höhe fehlt" in page
    assert "Bitte ausfüllen: Telefon" in page and "entscheidet die Behörde" in page
    for word in ("bewilligungsfrei", "bewilligungspflichtig", "wird bewilligt", "ist erlaubt"):
        assert word not in page.lower()
    # Missing answers stop the sending, missing documents only ask.
    path = url(dossier, "permit_step", "abschliessen")
    assert "<button>Senden" not in client.get(path).content.decode()
    site = kind().requirements.get(name="Situationsplan")
    client.post(url(dossier, "permit_step", "unterlagen"), {f"grund-{site.pk}": "Steht schon im Plan"})
    page = client.get(url(dossier, "permit_step", "pruefen")).content.decode()
    assert "Es fehlt: Situationsplan" not in page and "Die Bauverwaltung schaut es an" in page


# Files


def test_upload_in_parts_is_encrypted_and_comes_back(client, monkeypatch):
    monkeypatch.setattr(storage, "PART", 1000)
    dossier = make(2)
    content = PNG + bytes(range(256)) * 20
    slot = str(kind().requirements.get(name="Skizze mit Massen").pk)
    assert put(client, dossier, content, "../../etc/böse<x>.exe", slot).json()["done"]
    file = DossierFile.objects.get()
    assert file.name == "böse_x_.png" and file.requirement.name == "Skizze mit Massen"
    assert file.sha256 == hashlib.sha256(content).hexdigest() and len(on_disk()) == 6
    assert not any(content[:50] in p.read_bytes() or b"PNG" in p.read_bytes()[:40] for p in on_disk())
    response = client.get(url(dossier, "permit_file", file.pk))
    assert b"".join(response.streaming_content) == content
    assert response["Content-Disposition"].startswith("attachment") and response["X-Content-Type-Options"] == "nosniff"
    # Parts belong to their place. Swapped or missing ones are noticed.
    parts = sorted(on_disk())
    first, second = parts[0].read_bytes(), parts[1].read_bytes()
    parts[0].write_bytes(second)
    with pytest.raises(Unreadable):
        list(storage.read(file))
    parts[0].write_bytes(first)
    parts[1].unlink()
    assert client.get(url(dossier, "permit_file", file.pk)).status_code == 503


def test_interrupted_upload_goes_on(client, monkeypatch):
    monkeypatch.setattr(storage, "PART", 100)
    dossier = make()
    content = PNG * 3
    facts = {"name": "a.png", "groesse": len(content), "unterlage": "", "merkmal": "7"}
    begin = url(dossier, "permit_upload_begin")
    pk = client.post(begin, facts).json()["id"]

    def part(index, data):
        path = url(dossier, "permit_upload_part", pk, index)
        return client.post(path, data, content_type="application/octet-stream")

    assert part(0, content[:100]).json()["next"] == 1
    assert part(0, content[:100]).json()["next"] == 1  # Sent twice after a lost answer
    assert part(2, content[200:300]).status_code == 409  # Not its turn
    assert part(1, content[100:150]).json() == {"next": 1}  # Cut off
    page = client.get(url(dossier, "permit_step", "unterlagen")).content.decode()
    assert "Nicht ganz angekommen" in page
    state = client.post(begin, facts).json()
    assert (state["id"], state["next"]) == (pk, 1) and DossierFile.objects.count() == 1
    assert put(client, dossier, content, "a.png", mark="7").json()["done"]
    assert DossierFile.objects.get().sha256 == hashlib.sha256(content).hexdigest()


def test_half_uploads_do_not_count_and_disappear(client, monkeypatch):
    monkeypatch.setattr(storage, "PART", 100)
    dossier = make()
    pk = client.post(url(dossier, "permit_upload_begin"), {"name": "a.png", "groesse": 250}).json()["id"]
    part = url(dossier, "permit_upload_part", pk, 0)
    client.post(part, PNG[:100], content_type="application/octet-stream")
    assert client.get(url(dossier, "permit_file", pk)).status_code == 404 and on_disk()
    tasks.nightly()
    assert DossierFile.objects.exists()
    DossierFile.objects.update(created_at=timezone.now() - timedelta(days=3))
    tasks.nightly()
    assert not DossierFile.objects.exists() and not on_disk()


def test_sending_leaves_half_files_behind(client, monkeypatch):
    monkeypatch.setattr(storage, "PART", 100)
    dossier = make()
    pk = client.post(url(dossier, "permit_upload_begin"), {"name": "a.png", "groesse": 250}).json()["id"]
    path = url(dossier, "permit_upload_part", pk, 0)
    send(dossier)
    late = client.post(path, PNG[:100], content_type="application/octet-stream", headers={"Accept": "application/json"})
    assert late.status_code in (409, 410) and not DossierFile.objects.exists()


def test_wrong_large_and_too_many_files(client, monkeypatch):
    dossier = make()
    for content, status in (
        (b"MZ program" * 9, 415),
        (b"<svg onload=alert(1)>", 415),
        (b"PK\x03\x04zip", 415),
        (b"", 422),
    ):
        answer = put(client, dossier, content, "a.pdf")
        assert answer.status_code == status and answer.json()["error"]
    assert not DossierFile.objects.exists() and not on_disk()
    begin = url(dossier, "permit_upload_begin")
    assert client.post(begin, {"name": "a.pdf", "groesse": 50 * 1024**2 + 1}).status_code == 413
    assert client.post(begin, {"name": "a.pdf", "groesse": "-5"}).status_code == 422
    monkeypatch.setattr(services, "MAX_DOSSIER", 150)
    assert put(client, dossier, PNG).json()["done"]
    assert "300 MB" in put(client, dossier, PNG, "b.png").json()["error"]
    monkeypatch.setattr(services, "MAX_FILES", 1)
    assert "höchstens 1" in put(client, dossier, PNG, "b.png").json()["error"]
    huge = url(dossier, "permit_upload_part", DossierFile.objects.get().pk, 0)
    assert client.post(huge, b"0" * (storage.PART + 1), content_type="application/octet-stream").status_code == 413


def test_upload_without_javascript(client):
    dossier = make()
    path = url(dossier, "permit_upload")
    assert client.post(path, {"datei": SimpleUploadedFile("a.png", PNG)}).status_code == 302
    files = [SimpleUploadedFile("b.png", PNG), SimpleUploadedFile("c.pdf", b"MZ")]
    answer = client.post(path, {"datei": files})
    page = answer.content.decode()
    assert answer.status_code == 422 and "«c.pdf»" in page and "b.png" in page
    assert client.post(path).status_code == 422
    assert DossierFile.objects.filter(is_complete=True).count() == DossierFile.objects.count() == 2
    pk = DossierFile.objects.first().pk
    assert client.post(url(dossier, "permit_file_remove", pk)).status_code == 302
    assert DossierFile.objects.count() == 1


def test_disk_full_keeps_what_is_there(client, settings, monkeypatch):
    dossier = make()
    assert put(client, dossier, PNG).json()["done"]
    before = len(on_disk())

    def full(*args):
        raise OSError(28, "No space left on device")

    with monkeypatch.context() as patch:
        patch.setattr(storage.os, "replace", full)
        answer = put(client, dossier, PNG, "b.png")
    assert answer.status_code == 507 and "gespeichert" in answer.json()["error"] and len(on_disk()) == before
    settings.PERMITS_KEEP_FREE = 10**18
    assert put(client, dossier, PNG, "c.png").status_code == 507
    settings.PERMITS_KEEP_FREE, settings.PERMITS_MAX_BYTES = 0, 10
    assert put(client, dossier, PNG, "c.png").status_code == 507
    page = client.get(url(dossier, "permit_step", "anfrage")).content.decode()
    assert "Gartenhaus aufstellen" in page


def test_a_dossier_never_reaches_the_files_of_another(client):
    mine, other = make(), make()
    pk = put(client, other, PNG).json()["id"]
    assert client.get(url(mine, "permit_file", pk)).status_code == 404
    client.post(url(mine, "permit_file_remove", pk))
    assert client.post(url(mine, "permit_upload_part", pk, 1), b"x", content_type="a/b").status_code == 410
    assert DossierFile.objects.get().dossier == other
    # Not even with a copied row: the key is bound to the file.
    copy = DossierFile.objects.get()
    copy.pk = "0" * 32
    assert not storage.is_whole(copy)


# Hints


def test_hints_about_plans():
    found = inspection.inspect([plan()])
    assert found == {"pages": 1, "formats": ["A3"], "scales": ["1:500"]}
    assert inspection.inspect([plan("Sitzung um 1:30 Uhr", "A4")])["scales"] == []
    from pypdf import PdfReader, PdfWriter

    writer, out = PdfWriter(clone_from=PdfReader(io.BytesIO(plan()))), io.BytesIO()
    writer.encrypt("geheim", algorithm="AES-256")
    writer.write(out)
    assert inspection.inspect([out.getvalue()]) == {"problem": "encrypted"}
    assert inspection.inspect([b"%PDF-1.4 kaputt"]) == {"problem": "broken"}
    assert inspection.inspect([PNG]) == {"problem": "broken"}


def test_bombs_only_cost_a_hint(client, monkeypatch):
    import struct
    import zlib

    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject, NameObject

    # A picture that claims to be gigantic
    head = struct.pack(">IIBBBBB", 60000, 60000, 8, 2, 0, 0, 0)
    chunk = b"IHDR" + head
    bomb = PNG[:8] + struct.pack(">I", 13) + chunk + struct.pack(">I", zlib.crc32(chunk)) + b"\0\0\0\0IDAT" + b"\0" * 4
    assert inspection.inspect([bomb]).get("pixels", [60000])[0] == 60000
    # A page whose content unpacks to 300 MB
    writer = PdfWriter()
    page = writer.add_blank_page(595, 842)
    stream = DecodedStreamObject()
    stream.set_data(b"(1:100) Tj " * (300 * 1024**2 // 11))
    page[NameObject("/Contents")] = writer._add_object(stream.flate_encode())
    out = io.BytesIO()
    writer.write(out)
    assert len(out.getvalue()) < 2 * 1024**2
    monkeypatch.setattr(inspection, "SECONDS", 5)
    dossier = make()
    started = timezone.now()
    assert put(client, dossier, out.getvalue(), "bombe.pdf").json()["done"]
    assert (timezone.now() - started).total_seconds() < 20
    assert client.get(url(dossier, "permit_step", "unterlagen")).status_code == 200


# Sending


def test_sent_application(client, django_capture_on_commit_callbacks):
    dossier = make(2)
    site = kind().requirements.get(name="Situationsplan")
    put(client, dossier, plan(), "situation.pdf", str(site.pk))
    path = url(dossier, "permit_step", "abschliessen")
    page = client.get(path).content.decode()
    stand = {"stand": re.search(r'name="stand" value="(\d+)"', page)[1]}
    assert client.post(path, {"stand": "0"}).status_code == 422
    assert "nachreichen" in client.post(path, stand).content.decode() and Dossier.objects.get().is_draft
    with django_capture_on_commit_callbacks(execute=True):
        assert client.post(path, {**stand, "spaeter": "ja"})["Location"] == url(dossier)
    assert client.post(path, {**stand, "spaeter": "ja"}).status_code == 302
    dossier = Dossier.objects.get()
    snapshot = Snapshot.objects.get()
    content, unchanged = services.read_snapshot(snapshot)
    assert unchanged and content["files"][0]["sha256"] == DossierFile.objects.get().sha256
    assert dossier.delete_on is None and dossier.status == "new"
    page = client.get(url(dossier)).content.decode()
    assert "Jetzt fehlen die Unterschriften" in page and "Dorf 1" in page and dossier.reference_text in page

    from pypdf import PdfReader

    document = client.get(url(dossier, "permit_pdf"))
    reader = PdfReader(io.BytesIO(document.content))
    text = "".join(p.extract_text() for p in reader.pages)
    for part in (
        "Rosa Muster",
        "Toni Muster",
        "Erna Beispiel",
        "Büro Strich",
        "Unterschriften",
        dossier.reference_text,
    ):
        assert part in text
    assert "situation.pdf" in text and "pdfuaid" in reader.xmp_metadata.stream.get_data().decode()
    assert reader.trailer["/Root"]["/MarkInfo"]["/Marked"]
    # Two mails without anything the person wrote
    sent = mail.outbox[-2:]
    assert sorted(m.to[0] for m in sent) == ["bau@example.org", "rosa@example.org"]
    for word in ("Wintergarten", "Rosa", "Birkenweg", "rosa@"):
        assert not any(word in m.subject + m.body for m in sent)


def test_what_was_sent_is_final(client):
    dossier = make()
    pk = put(client, dossier, PNG).json()["id"]
    dossier = send(dossier)
    snapshot = Snapshot.objects.get()
    with pytest.raises(TypeError):
        snapshot.save()
    with pytest.raises(DatabaseError), transaction.atomic():
        Snapshot.objects.update(sha256="x")
    assert client.post(url(dossier, "permit_file_remove", pk)).status_code == 302 and DossierFile.objects.exists()
    assert client.post(url(dossier, "permit_step", "anfrage"), {"stand": 0, "titel": "neu"})["Location"] == url(dossier)
    assert put(client, dossier, PNG, "b.png").status_code == 409
    assert client.post(url(dossier, "permit_discard")).status_code == 302 and Dossier.objects.exists()
    assert "Gartenhaus aufstellen" in str(services.read_snapshot(snapshot)[0])


@pytest.mark.django_db(transaction=True)
def test_sending_twice_at_once_sends_once():
    dossier = make()
    barrier, errors = threading.Barrier(3), []

    def person():
        try:
            barrier.wait()
            with services.editing(dossier.token) as fresh:
                services.submit(fresh)
        except Exception as error:
            errors.append(error)
        finally:
            connection.close()

    threads = [threading.Thread(target=person) for _ in range(3)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert not errors and Snapshot.objects.count() == 1 and Mail.objects.filter(kind="office").count() == 1


def test_failure_while_sending_loses_nothing(client, monkeypatch):
    dossier = make()
    path = url(dossier, "permit_step", "abschliessen")
    stand = re.search(r'name="stand" value="(\d+)"', client.get(path).content.decode())[1]

    def broken(*args, **kwargs):
        raise RuntimeError

    monkeypatch.setattr(pdf, "render", broken)
    answer = client.post(path, {"stand": stand})
    assert "Alles ist noch gespeichert" in answer.content.decode() and Dossier.objects.get().is_draft
    assert not Snapshot.objects.exists() and not Mail.objects.filter(kind="office").exists()


def test_mail_server_and_queue_down(monkeypatch, caplog, django_capture_on_commit_callbacks):
    def broken(*args, **kwargs):
        raise ConnectionError("rosa@example.org")

    with monkeypatch.context() as patch:
        patch.setattr(tasks.send_mail, "apply_async", broken)
        with django_capture_on_commit_callbacks(execute=True):
            make()
    with monkeypatch.context() as patch:
        patch.setattr("django.core.mail.EmailMessage.send", broken)
        tasks.send_mail(Mail.objects.get().pk)
    assert Mail.objects.get().sent_at is None and "rosa@" not in caplog.text
    Mail.objects.update(created_at=timezone.now() - timedelta(minutes=6))
    tasks.send_open_mails()
    tasks.send_open_mails()
    assert len(mail.outbox) == 1


# Building office


def test_every_address_needs_the_permission_to_read(client):
    dossier = make()
    file = put(client, dossier, PNG).json()["id"]
    draft = make()
    dossier = send(dossier)
    root = "/admin/permits/dossier/"
    addresses = [
        root,
        f"{root}{dossier.pk}/change/",
        f"{root}{dossier.pk}/zip/",
        f"{root}{dossier.pk}/pdf/1/",
        f"{root}{dossier.pk}/datei/{file}/",
        f"{root}{dossier.pk}/history/",
    ]
    actions = [
        reverse(f"admin:permits_dossier_{n}", args=[dossier.pk])
        for n in ("request_documents", "confirm_handover", "draft_notice")
    ]
    data = {"_form_submitted": "on", "text": "x", "without_download": "on"}
    for other in (staff(), staff("permits.change_dossier", "notices.add_notice", "forms.view_submission")):
        assert [other.get(a).status_code for a in addresses] == [403] * 6
        assert [other.post(a, data).status_code for a in actions] == [403] * 3
        assert dossier.reference_text not in other.get(f"/admin/search/?s={dossier.reference}").content.decode()
    assert [client.get(a).status_code for a in addresses] == [302] * 6
    assert not AccessLog.objects.exists() and not Notice.objects.exists()

    reader = staff("permits.view_dossier")
    for address in addresses:
        answer = reader.get(address)
        assert answer.status_code == 200, address
        b"".join(answer.streaming_content) if answer.streaming else None
    assert [reader.post(a, data).status_code for a in actions] == [403] * 3
    assert set(AccessLog.objects.values_list("action", flat=True)) == {"opened", "file", "exported"}
    # Drafts are none of the commune's business.
    assert draft.reference_text not in reader.get(root).content.decode()
    assert reader.get(f"{root}{draft.pk}/zip/").status_code == 404
    assert reader.get(f"{root}{draft.pk}/change/").status_code == 302


def test_staff_never_get_the_private_link(client):
    """Django's redirect "view on site" asks for no permission, and the link opens everything."""
    from django.contrib.contenttypes.models import ContentType

    draft, sent = make(), send(make())
    for user in (staff(), staff("permits.view_dossier", "permits.change_dossier")):
        for dossier in (draft, sent):
            answer = user.get(f"/admin/r/{ContentType.objects.get_for_model(Dossier).pk}/{dossier.pk}/")
            assert answer.status_code == 404 and dossier.token not in str(answer.headers)
    assert sent.token not in user.get(f"/admin/permits/dossier/{sent.pk}/change/").content.decode()


def test_zip_holds_everything(client):
    dossier = make(2)
    for name in ("plan.png", "plan.png", "..\\..\\x.png"):
        put(client, dossier, PNG + name.encode(), name, mark=str(DossierFile.objects.count()))
    dossier = send(dossier)
    answer = staff("permits.view_dossier").get(f"/admin/permits/dossier/{dossier.pk}/zip/")
    packed = zipfile.ZipFile(io.BytesIO(b"".join(answer.streaming_content)))
    assert packed.testzip() is None
    names = packed.namelist()
    assert len(names) == len(set(names)) == 6 and not any(".." in n or n.startswith("/") or "\\" in n for n in names)
    for line in packed.read("Pruefsummen_SHA256.txt").decode().splitlines():
        checksum, name = line.split("  ", 1)
        assert hashlib.sha256(packed.read(name)).hexdigest() == checksum
    data = json.loads(packed.read(f"Gesuch_{dossier}_1.json"))
    assert data["reference"] == dossier.reference_text and packed.read(f"Gesuch_{dossier}_1.pdf").startswith(b"%PDF")
    assert Dossier.objects.get().downloaded_at


def test_broken_off_download_does_not_count(client):
    dossier = make()
    put(client, dossier, PNG)
    dossier = send(dossier)
    contents = [services.read_snapshot(snapshot)[0] for snapshot in dossier.snapshots.all()]
    download = archive.stream(dossier, contents, list(dossier.files.all()))
    next(download)
    download.close()
    assert Dossier.objects.get().downloaded_at is None


def test_office_asks_for_more(client, django_capture_on_commit_callbacks):
    dossier = send(make(2))
    clerk = staff("permits.view_dossier", "permits.change_dossier")
    ask = reverse("admin:permits_dossier_request_documents", args=[dossier.pk])
    assert client.post(url(dossier, "permit_supplement"), {"antwort": "x"}).status_code == 409
    Dossier.objects.update(link_until=day(-1))
    with django_capture_on_commit_callbacks(execute=True):
        assert clerk.post(ask, {"_form_submitted": "on", "text": "Bitte den Schnitt senden"}).status_code == 302
    assert "Schnitt" not in mail.outbox[-1].body and dossier.token in mail.outbox[-1].body
    page = client.get(url(dossier)).content.decode()
    assert "Bitte den Schnitt senden" in page
    assert client.post(url(dossier, "permit_supplement")).status_code == 422
    assert put(client, dossier, PNG, "schnitt.png").json()["done"]
    assert client.post(url(dossier, "permit_supplement"), {"antwort": "Hier ist er"}).status_code == 302
    first, second = [services.read_snapshot(s)[0] for s in Snapshot.objects.all()]
    assert not first["files"] and second["files"][0]["name"] == "schnitt.png" and second["message"] == "Hier ist er"
    page = clerk.get(f"/admin/permits/dossier/{dossier.pk}/change/").content.decode()
    assert "Hier ist er" in page and "schnitt.png" in page and "Bitte den Schnitt senden" in page
    assert put(client, dossier, PNG, "c.png").status_code == 409


def test_notice_draft(client, django_capture_on_commit_callbacks):
    dossier = send(make(2))
    path = reverse("admin:permits_dossier_draft_notice", args=[dossier.pk])
    data = {"_form_submitted": "on"}
    assert staff("permits.view_dossier", "permits.change_dossier").post(path, data).status_code == 403
    clerk = staff("permits.view_dossier", "notices.add_notice", "notices.view_notice", "notices.publish_notice")
    assert clerk.get(path).status_code in (200, 405) and not Notice.objects.exists()
    assert clerk.post(path, data).status_code == 302
    notice = Notice.objects.get()
    assert not notice.is_published and notice.contains_personal_data and notice.public_until and notice.updated_by
    assert notice.applicant == "Rosa Muster, Toni Muster, Birkenweg 1, 0000 Musterwil"
    assert (notice.location, notice.display_place) == ("Birkenweg 1, Parzelle 815", "Bauverwaltung")
    assert client.get(notice.get_absolute_url()).status_code == 404
    clerk.post(path, data)
    assert Notice.objects.count() == 1
    inquiry = send(make(1))
    assert clerk.post(reverse("admin:permits_dossier_draft_notice", args=[inquiry.pk]), data).status_code == 404


def test_status_note_and_signed_copy(client):
    dossier = send(make(2))
    clerk = staff("permits.view_dossier", "permits.change_dossier")
    path = f"/admin/permits/dossier/{dossier.pk}/change/"
    assert clerk.post(path, {"status": "draft"}).status_code == 200
    assert clerk.post(path, {"status": "review", "signed_on": day(1).isoformat()}).status_code == 200
    data = {"status": "review", "signed_on": day(0).isoformat(), "note": "Frau Muster kommt vorbei"}
    assert clerk.post(path, data).status_code == 302
    dossier = Dossier.objects.get()
    assert (
        dossier.signed_on == day(0)
        and dossier.note.startswith("Frau")
        and b"Muster" not in bytes(dossier.note_encrypted)
    )
    page = client.get(url(dossier)).content.decode()
    assert "bei uns eingetroffen" in page and "Frau Muster kommt" not in page


def test_wrong_key(client, settings):
    dossier = make()
    file = put(client, dossier, PNG).json()["id"]
    dossier = send(dossier)
    old, link = settings.FORMS_KEY, url(dossier)
    settings.FORMS_KEY = Fernet.generate_key().decode()
    clerk = staff("permits.view_dossier", "permits.change_dossier")
    root = f"/admin/permits/dossier/{dossier.pk}"
    page = clerk.get(f"{root}/change/")
    assert page.status_code == 200 and "nicht lesbar" in page.content.decode()
    for address in (f"{root}/zip/", f"{root}/pdf/1/", f"{root}/datei/{file}/"):
        assert clerk.get(address).status_code == 302
    clerk.post(f"{root}/change/", {"status": "done"})
    assert client.get(link).status_code == 503
    settings.FORMS_KEY = f"{settings.FORMS_KEY},{old}"
    dossier = Dossier.objects.get()
    assert dossier.status == "done" and dossier.data["fields"]["name"] == "Rosa Muster"
    assert client.get(link).status_code == 200 and clerk.get(f"{root}/zip/").status_code == 200


# Ending


def test_drafts_are_reminded_and_deleted(client):
    dossier = make()
    put(client, dossier, PNG)
    assert dossier.delete_on == day(60)
    tasks.nightly()
    assert not Mail.objects.filter(kind="reminder").exists()
    Dossier.objects.update(delete_on=day(6))
    tasks.nightly()
    tasks.nightly()
    assert Mail.objects.filter(kind="reminder").count() == 1
    client.get(url(dossier))
    assert Dossier.objects.get().delete_on == day(6)  # Opening alone changes nothing.
    client.post(url(dossier, "permit_step", "anfrage"), {**INQUIRY, "stand": 0})
    assert Dossier.objects.get().delete_on == day(60) and Dossier.objects.get().reminded_at is None
    Dossier.objects.update(delete_on=day(0))
    assert client.get(url(dossier)).status_code == 410


def test_deleting_leaves_nothing_behind(client, django_capture_on_commit_callbacks):
    for delete in (lambda d: Dossier.objects.update(delete_on=day(0)) and tasks.nightly(),
                   lambda d: client.post(url(d, "permit_discard"))):  # fmt: skip
        dossier = make()
        put(client, dossier, PNG)
        with django_capture_on_commit_callbacks(execute=True):
            delete(dossier)
        assert not Dossier.objects.exists() and not DossierFile.objects.exists() and not on_disk()
    assert Erasure.objects.filter(kind="Baudossier").count() == 2 and "Rosa" not in str(Erasure.objects.values())


def test_handover_starts_the_clock(client):
    dossier = send(make(2))
    clerk = staff("permits.view_dossier", "permits.change_dossier")
    path = reverse("admin:permits_dossier_confirm_handover", args=[dossier.pk])
    clerk.post(path, {"_form_submitted": "on"})
    assert Dossier.objects.get().delete_on is None
    clerk.post(path, {"_form_submitted": "on", "without_download": "on"})
    assert Dossier.objects.get().delete_on == day(90)
    page = clerk.get(f"/admin/permits/dossier/{dossier.pk}/change/").content.decode()
    assert "Niemand hat es bisher heruntergeladen" in page
    Dossier.objects.update(delete_on=day(10))
    tasks.nightly()
    tasks.nightly()
    assert Mail.objects.filter(kind="not_downloaded").count() == 1
    Dossier.objects.update(delete_on=day(0))
    assert dossier.reference_text not in clerk.get("/admin/permits/dossier/").content.decode()
    assert tasks.nightly() == 1 and not Snapshot.objects.exists()


def test_lost_folders_are_removed():
    dossier = make()
    storage.folder(dossier.room).mkdir(parents=True)
    storage.folder("verwaist").mkdir()
    tasks.nightly()
    assert [p.name for p in storage.root().iterdir()] == [str(dossier.room)]


# Assistants and other modules


def test_prepared_draft_waits_for_the_person(client):
    names = {f["key"] for f in prepare.fields(2)}
    assert {"art", "titel", "adresse"} <= names and "datei" not in names
    values = {**APPLICATION, "art": "Etwas Kleines bauen", "unsinn": "x", "titel": "<b>Pergola</b>", "telefon": ["x"]}
    result = prepare.prepare_draft(2, values)
    assert result["ignored"] == ["telefon", "unsinn"] and not Dossier.objects.exists()
    with connection.cursor() as cursor:
        cursor.execute("SELECT p::text FROM permits_prepareddraft p")
        assert b"Pergola".hex() not in str(cursor.fetchall())
    path = result["url"].split("8090", 1)[1]
    page = client.get(path).content.decode()
    assert (
        "&lt;b&gt;Pergola" in page and "Etwas Kleines bauen" in page and "noch ist nichts gespeichert" in page.lower()
    )
    data = {"seite": re.search(r'name="seite" value="([^"]+)"', page)[1], "email": "neu@example.org"}
    answer = client.post(path, data)
    dossier = Dossier.objects.get()
    assert answer["Location"] == dossier.private_path() and dossier.email == "neu@example.org" and dossier.is_draft
    assert dossier.data["kind"] == kind().pk and client.get(path).status_code == 410
    late = prepare.prepare_draft(1, INQUIRY)["url"].split("8090", 1)[1]
    PreparedDraft.objects.update(expires_at=timezone.now())
    assert client.get(late).status_code == 410
    tasks.nightly()
    assert not PreparedDraft.objects.exists()
    PermitSettings.objects.update(level=1)
    with pytest.raises(ValueError, match="level"):
        prepare.prepare_draft(2, {})


def test_parcel_module_can_connect(client, monkeypatch):
    monkeypatch.setattr(hooks, "_parcel_lookup", None)
    dossier = make(2)
    path = url(dossier, "permit_step", "wo")
    assert "Was gilt hier?" not in client.get(path).content.decode()
    hooks.register_parcel_lookup(lambda street, parcel: {"label": "Was gilt hier?", "url": f"/grundstueck/{parcel}/"})
    assert 'href="/grundstueck/815/"' in client.get(path).content.decode()


def test_service_leads_to_the_start_page(client):
    service = Service.objects.create(
        title="Baugesuch", slug="gesuch", action="portal", action_url="https://example.org/x"
    )
    assert 'href="/baugesuch/"' not in client.get(service.get_absolute_url()).content.decode()
    PermitSettings.objects.update(service=service)
    assert 'href="/baugesuch/"' in client.get(service.get_absolute_url()).content.decode()
    SiteConfig.objects.update(modules=[])
    assert "Weiter auf example.org" in client.get(service.get_absolute_url()).content.decode()


# Demo


def test_public_demo_stores_nothing(client, settings, django_capture_on_commit_callbacks):
    settings.DEMO_FOLDER, settings.FORMS_KEY, settings.DEBUG = "demo/musterwil", "", False
    path = "/baugesuch/beginnen/voranfrage/"
    page = client.get(path).content.decode()
    assert "keine echten Daten" in page
    data = {"seite": re.search(r'name="seite" value="([^"]+)"', page)[1], "email": "a@example.org"}
    with django_capture_on_commit_callbacks(execute=True):
        place = client.post(path, data)["Location"]
        token = place.split("/")[3]
        step = f"{place}anfrage/"
        assert client.post(step, {**INQUIRY, "stand": 0}).status_code == 302
        assert client.post(f"{place}datei/beginnen/", {"name": "a.png", "groesse": 5}).json() == {"whole": True}
        assert client.post(f"{place}datei/", {"datei": SimpleUploadedFile("a.png", PNG)}).status_code == 302
        assert "a.png" in client.get(f"{place}unterlagen/").content.decode()
        end = client.get(f"{place}abschliessen/").content.decode()
        stand = re.search(r'name="stand" value="(\d+)"', end)[1]
        assert client.post(f"{place}abschliessen/", {"stand": stand}).status_code == 302
    page = client.get(place).content.decode()
    assert "Die Gemeinde hat nichts erhalten" in page
    assert client.get(f"{place}dossier.pdf").content.startswith(b"%PDF")
    new = client.post(f"{place}link/")["Location"]
    assert client.get(place).status_code == 410 and client.get(new).status_code == 200
    assert not Dossier.objects.exists() and not Mail.objects.exists() and not on_disk() and not mail.outbox
    cache.clear()
    assert client.get(new).status_code == 410 and hashed(token) != token


def test_demo_content(demo):
    assert "permits" in SiteConfig.load().modules and PermitSettings.load().service.slug == "baugesuch-einreichen"
    assert ProjectKind.objects.count() == 8 and Dossier.objects.count() == 3
    assert not Dossier.objects.filter(status="draft").exists() and not Mail.objects.exists()


def test_private_folder_is_not_public(settings):
    assert not Path(settings.PRIVATE_ROOT).is_relative_to(settings.MEDIA_ROOT)
    assert shutil.disk_usage(settings.PRIVATE_ROOT).free > 0


# Cheap requests with a large effect


def test_announced_files_take_no_space_from_others(client, settings):
    settings.PERMITS_MAX_BYTES = 60 * 1024 * 1024
    for dossier in (make(), make()):
        facts = {"name": "plan.pdf", "groesse": 50 * 1024 * 1024}
        assert client.post(url(dossier, "permit_upload_begin"), facts).status_code == 200
    assert put(client, make(), PNG).json()["done"]


def test_limit_for_all_dossiers_holds_while_parts_arrive(client, settings, monkeypatch):
    monkeypatch.setattr(storage, "PART", 100)
    settings.PERMITS_MAX_BYTES = 350
    first, second = make(), make()
    begun = client.post(url(second, "permit_upload_begin"), {"name": "a.png", "groesse": 300}).json()
    assert put(client, first, PNG + b"0" * 100).json()["done"]
    path = url(second, "permit_upload_part", begun["id"], 0)
    codes = [
        client.post(path.replace("/0/", f"/{n}/"), PNG[:100], content_type="application/octet-stream").status_code
        for n in range(2)
    ]
    assert codes == [200, 507]


def test_endless_answers_are_cut(client):
    dossier = make()
    answer = client.post(url(dossier, "permit_step", "anfrage"), {**INQUIRY, "titel": "x" * 500_000, "stand": 0})
    assert answer.status_code == 422
    assert len(Dossier.objects.get().data["fields"]["titel"]) == 20_000


def test_long_descriptions_become_a_pdf_in_time():
    """The server gives up after 30 seconds, and until then nobody else gets this process."""
    text = ("Wir bauen einen Wintergarten an der Südseite des Hauses. " * 100)[:5000]
    dossier = make(2, {"beschrieb": text})
    started = time.monotonic()
    document = services.render_pdf(services.content_of(dossier, []), "0" * 64, timezone.now())
    assert document.startswith(b"%PDF-")
    assert time.monotonic() - started < 10


def test_many_files_in_one_request_share_the_time(client, monkeypatch):
    clock = iter(range(0, 1000, 3))
    monkeypatch.setattr(inspection.time, "monotonic", lambda: next(clock))
    looked = []
    monkeypatch.setattr(inspection.subprocess, "Popen", lambda *a, **k: looked.append(1) or real(*a, **k))
    dossier = make()
    files = [SimpleUploadedFile(f"{n}.png", PNG) for n in range(5)]
    client.post(url(dossier, "permit_upload"), {"datei": files})
    assert dossier.files.count() == 5
    assert 0 < len(looked) < 5


def test_every_file_counts_for_the_limit(client, monkeypatch):
    monkeypatch.setattr(views, "FILES_PER_HOUR", 2)
    monkeypatch.setattr(inspection, "inspect", lambda *a: {})
    dossier = make()
    files = [SimpleUploadedFile(f"{n}.png", PNG) for n in range(4)]
    assert client.post(url(dossier, "permit_upload"), {"datei": files}).status_code == 422
    assert dossier.files.count() == 2


def test_demo_has_limits_too(client, settings, monkeypatch):
    settings.DEMO_FOLDER = "demo/musterwil"
    monkeypatch.setattr(views, "DEMO_STARTS_PER_HOUR", 2)
    page = client.get("/baugesuch/beginnen/voranfrage/").content.decode()
    data = {"seite": re.search(r'name="seite" value="([^"]+)"', page)[1], "email": "rosa@example.org"}
    answers = [client.post("/baugesuch/beginnen/voranfrage/", data) for _ in range(3)]
    assert [a.status_code for a in answers] == [302, 302, 429]


def test_demo_draws_the_pdf_once(settings, monkeypatch):
    settings.DEMO_FOLDER = "demo/musterwil"
    drawn = []
    monkeypatch.setattr(services, "render_pdf", lambda *a: drawn.append(1) or b"%PDF-")
    dossier = make()
    dossier.submitted_at = timezone.now()
    assert [services.demo_pdf(dossier) for _ in range(3)] == [b"%PDF-"] * 3
    assert len(drawn) == 1


def test_new_links_do_not_flood_a_mailbox(client):
    """The address may belong to somebody else: nobody has confirmed it."""
    dossier = make()
    path, codes = url(dossier, "permit_renew"), []
    for _ in range(8):
        answer = client.post(path)
        codes.append(answer.status_code)
        if answer.status_code == 302:
            step = f"{answer['Location']}anfrage/"
            client.post(step, {**INQUIRY, "email": "fremd@example.org", "stand": len(codes) - 1})
            path = f"{answer['Location']}link/"
    assert codes == [302] * 5 + [429] * 3
    assert Mail.objects.filter(kind="link").count() == 1 + 5
    # The last link still works, and the page says so.
    assert "gilt weiter" in answer.content.decode()
    assert client.get(path.removesuffix("link/")).status_code == 200


@pytest.mark.django_db(transaction=True)
def test_a_file_during_sending_does_not_slip_in(client, monkeypatch):
    dossier = make()
    put(client, dossier, PNG)
    draw, answers = services.render_pdf, []

    def upload():
        try:
            late = SimpleUploadedFile("spaet.png", PNG + b"1")
            answers.append(Client().post(url(dossier, "permit_upload"), {"datei": late}).status_code)
        finally:
            connection.close()

    late = threading.Thread(target=upload)

    def slowly(*args):
        late.start()
        late.join(1.5)
        return draw(*args)

    monkeypatch.setattr(services, "render_pdf", slowly)
    sent = send(dossier)
    late.join()
    assert answers == [422]
    assert sent.files.count() == sent.files.filter(is_sent=True).count() == 1
    answer = staff("permits.view_dossier").get(f"/admin/permits/dossier/{dossier.pk}/zip/")
    assert zipfile.ZipFile(io.BytesIO(b"".join(answer.streaming_content))).testzip() is None
