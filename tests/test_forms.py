import csv
import io
import re
import threading
from datetime import timedelta

import pytest
from cryptography.fernet import Fernet
from django.contrib.admin.models import LogEntry
from django.contrib.auth.models import Permission, User
from django.core import mail
from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from apps.core.models import Erasure, SiteConfig
from apps.core.tasks import erase_personal_data
from apps.directory.models import Department
from apps.forms import checks, spam, tasks, uploads
from apps.forms.export import safe
from apps.forms.models import AccessLog, FormDefinition, FormField, Submission, Upload
from apps.services.models import Service

pytestmark = pytest.mark.django_db
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 100
ADMIN = "/admin/forms/submission/"


def day(offset):
    return timezone.localdate() + timedelta(days=offset)


@pytest.fixture(autouse=True)
def _fast(monkeypatch, settings):
    from django.core.cache import cache

    cache.clear()
    monkeypatch.setattr(spam, "MIN_SECONDS", 0)
    settings.FORMS_KEY = Fernet.generate_key().decode()


def make_form(**values):
    department, _ = Department.objects.get_or_create(
        name="Werkhof", slug="werkhof", defaults={"email": "werkhof@example.org", "phone": "+41 00 000 00 09"}
    )
    defaults = {"title": "Schaden melden", "slug": "schaden", "department": department, "is_published": True}
    return FormDefinition.objects.create(**{**defaults, "personal_data": "no", **values})


def add(form, kind, label, **values):
    values["options"] = "\n".join(values.get("options", []))
    field = FormField(form=form, kind=kind, label=label, position=form.fields.count(), **values)
    field.full_clean()
    field.save()
    return field


@pytest.fixture
def form():
    form = make_form()
    form.kind = add(form, "choice", "Was?", options=["Lampe", "Anderes"])
    form.which = add(form, "text", "Welches?", show_if=form.kind, show_if_value="Anderes")
    form.email = add(form, "email", "E-Mail", required=False, send_confirmation=True)
    form.photo = add(form, "file", "Foto", required=False, maximum=2)
    return form


def key(field):
    return f"f{field.pk}"


def page_data(client, form):
    page = client.get(form.get_absolute_url()).content.decode()
    return {"seite": re.search(r'name="seite" value="([^"]+)"', page)[1]}


def send(client, form, _data=None, **values):
    data = _data or page_data(client, form)
    return client.post(form.get_absolute_url(), {**data, **values})


def valid(form, **extra):
    return {key(form.kind): "Lampe", **extra}


def staff(*codenames):
    user = User.objects.create_user(f"clerk{User.objects.count()}", is_staff=True)
    user.user_permissions.set(Permission.objects.filter(content_type__app_label="forms", codename__in=codenames))
    client = Client()
    client.force_login(user)
    return client


# Filling in


def test_every_kind_of_field_arrives_and_is_encrypted(client):
    form = make_form()
    fields = {
        kind: add(form, kind, f"Frage {kind}", **extra)
        for kind, extra in {
            "text": {},
            "long": {},
            "email": {},
            "phone": {},
            "number": {"minimum": 1, "maximum": 5},
            "date": {"days": "past"},
            "choice": {"options": ["A", "B"]},
            "multi": {"options": ["X", "Y", "Z"]},
            "consent": {},
            "address": {},
            "file": {},
        }.items()
    }
    names = {kind: key(field) for kind, field in fields.items()}
    values = {
        names["text"]: "Rosa Muster",
        names["long"]: "Zeile 1\r\nZeile 2",
        names["email"]: "rosa@example.org",
        names["phone"]: "079 000 00 00",
        names["number"]: "2,5",
        names["date"]: "31.12.2020",
        names["choice"]: "B",
        names["multi"]: ["Z", "X"],
        names["consent"]: "ja",
        f"{names['address']}-strasse": "Weg 1",
        f"{names['address']}-plz": "0000",
        f"{names['address']}-ort": "Musterwil",
        names["file"]: SimpleUploadedFile("../../böse<name>.exe", PNG),
    }
    response = send(client, form, **values)
    assert response.status_code == 302
    entry = Submission.objects.get()
    answers = {kind: entry.answers[name] for kind, name in names.items()}
    assert answers["text"] == "Rosa Muster" and answers["long"] == "Zeile 1\nZeile 2"
    assert answers["number"] == "2.5" and answers["date"] == "2020-12-31"
    assert answers["multi"] == ["X", "Z"] and answers["consent"] is True
    upload = entry.uploads.get()
    assert upload.name == "böse_name_.png" and upload.content_type == "image/png"
    with connection.cursor() as cursor:
        cursor.execute("SELECT s::text, u::text FROM forms_submission s, forms_upload u")
        raw = str(cursor.fetchall())
    for secret in ("Rosa", b"Rosa".hex(), PNG.hex(), "rosa@", "böse"):
        assert secret not in raw
    # Reloading shows the same page and creates nothing.
    page = client.get(response["Location"])
    assert entry.reference_text in page.content.decode() and "Rosa" not in page.content.decode()
    assert client.get(response["Location"]).status_code == 200 and Submission.objects.count() == 1


def test_errors_are_explained_linked_and_nothing_is_lost(client, form):
    text = add(form, "long", "Beschreibung", maximum=10)
    response = send(
        client,
        form,
        **{
            key(text): "viel zu langer Text",
            key(form.email): "falsch",
            key(form.photo): SimpleUploadedFile("a.png", PNG),
        },
    )
    page = response.content.decode()
    assert response.status_code == 422 and not Submission.objects.exists()
    for field in (form.kind, form.email, text):
        assert f'href="#{key(field)}"' in page and f'id="{key(field)}"' in page
    assert "viel zu langer Text" in page and 'value="falsch"' in page
    assert "a.png ist bereit" in page and "<title>Fehler:" in page
    # The file does not have to be chosen again.
    kept = re.search(rf'name="{key(form.photo)}-datei" value="([^"]+)"', page)[1]
    data = {"seite": re.search(r'name="seite" value="([^"]+)"', page)[1], f"{key(form.photo)}-datei": kept}
    assert send(client, form, data, **valid(form, **{key(text): "kurz"})).status_code == 302
    assert Submission.objects.get().uploads.get().name == "a.png"
    # A file belongs to one entry only.
    again = {**page_data(client, form), f"{key(form.photo)}-datei": kept}
    assert "nochmals wählen" in send(client, form, again, **valid(form, **{key(text): "kurz"})).content.decode()
    assert Submission.objects.count() == 1


def test_kept_file_can_be_removed_and_forged_ones_are_refused(client, form):
    data = page_data(client, form)
    page = send(client, form, data, **{key(form.photo): SimpleUploadedFile("a.png", PNG)}).content.decode()
    kept = re.search(rf'name="{key(form.photo)}-datei" value="([^"]+)"', page)[1]
    name = key(form.photo)
    assert "nicht mehr vorhanden" in send(client, form, data, **valid(form, **{f"{name}-datei": "x"})).content.decode()
    values = valid(form, **{f"{name}-datei": kept, f"{name}-weg": kept})
    assert send(client, form, data, **values).status_code == 302
    assert not Submission.objects.get().uploads.exists()


def test_crafted_posts(client, form):
    kind, which = key(form.kind), key(form.which)
    # Unknown fields never arrive.
    assert send(client, form, **valid(form, f999="x", status="done")).status_code == 302
    entry = Submission.objects.get()
    assert set(entry.answers) == {kind, key(form.email), key(form.photo)} and entry.status == "new"
    # A choice that was not offered
    assert send(client, form, **{kind: "Gratis"}).status_code == 422
    # A field whose condition is not met, and one that is met but empty
    response = send(client, form, **{kind: "Lampe", which: "heimlich"})
    assert response.status_code == 422 and "gilt nur, wenn" in response.content.decode()
    assert send(client, form, **{kind: "Anderes"}).status_code == 422
    assert send(client, form, **{kind: "Anderes", which: "Bank"}).status_code == 302
    assert Submission.objects.count() == 2


def test_condition_below_a_hidden_field_is_hidden_too(client, form):
    middle = add(form, "choice", "Farbe?", options=["Rot", "Blau"], show_if=form.kind, show_if_value="Anderes")
    last = add(form, "text", "Rot wie?", show_if=middle, show_if_value="Rot")
    response = send(client, form, **{key(form.kind): "Lampe", key(middle): "Rot", key(last): "x"})
    assert response.status_code == 422 and response.content.decode().count("gilt nur, wenn") >= 2
    assert send(client, form, **valid(form)).status_code == 302


def test_without_javascript_the_condition_is_stated(client, form):
    page = client.get(form.get_absolute_url()).content.decode()
    assert "Nur ausfüllen, wenn bei «Was?» die Antwort «Anderes» gewählt ist." in page
    assert "<script>" not in page and "style=" not in page


@pytest.mark.parametrize(
    "name,content,expected",
    [
        ("a.pdf", b"MZ\x90 program", "kein PDF"),
        ("a.png", b"<svg onload=alert(1)>", "kein PDF"),
        ("a.pdf", b" %PDF-1.4", "kein PDF"),
        ("a.pdf", b"%PDF-" + b"0" * 2000, "zu gross"),
    ],
)
def test_wrong_files(client, form, monkeypatch, name, content, expected):
    monkeypatch.setattr(uploads, "MAX_FILE", 1000)
    response = send(client, form, **valid(form, **{key(form.photo): SimpleUploadedFile(name, content)}))
    page = response.content.decode()
    assert response.status_code == 422 and expected in page
    assert 'value="Lampe" checked' in page and not Upload.objects.exists()


def test_too_many_files_and_too_much_in_one_go(client, form, monkeypatch):
    files = [SimpleUploadedFile(f"{i}.png", PNG) for i in range(3)]
    page = send(client, form, **valid(form, **{key(form.photo): files})).content.decode()
    assert "Nicht übernommen wurde «2.png»" in page and Upload.objects.count() == 2
    monkeypatch.setattr(uploads, "MAX_REQUEST", 150)
    files = [SimpleUploadedFile(f"{i}.png", PNG) for i in range(2)]
    assert "«1.png» ist zu gross" in send(client, form, **valid(form, **{key(form.photo): files})).content.decode()


def test_sending_twice_creates_one_entry(client, form):
    data = page_data(client, form)
    first, second = (send(client, form, data, **valid(form)) for _ in range(2))
    assert first.status_code == second.status_code == 302 and Submission.objects.count() == 1
    # Going back and changing something is a new entry, but only after asking.
    changed = send(client, form, data, **valid(form, **{key(form.email): "a@example.org"}))
    page = changed.content.decode()
    assert changed.status_code == 409 and "schon gesendet" in page and "a@example.org" in page
    fresh = {"seite": re.search(r'name="seite" value="([^"]+)"', page)[1]}
    assert send(client, form, fresh, **valid(form, **{key(form.email): "a@example.org"})).status_code == 302
    assert Submission.objects.count() == 2


def test_sending_twice_works_on_the_last_place(client, form):
    FormDefinition.objects.update(max_entries=1)
    data = page_data(client, form)
    assert send(client, form, data, **valid(form)).status_code == 302
    assert send(client, form, data, **valid(form)).status_code == 302


def test_check_step(client, form):
    FormDefinition.objects.update(check_step=True)
    data = page_data(client, form)
    photo = key(form.photo)
    page = send(client, form, data, **valid(form, **{photo: SimpleUploadedFile("a.png", PNG)})).content.decode()
    assert "Stimmt alles?" in page and "Lampe" in page and "a.png" in page and not Submission.objects.exists()
    hidden = dict(re.findall(r'<input type="hidden" name="([^"]+)" value="([^"]+)"', page))
    back = send(client, form, hidden, schritt="zurueck").content.decode()
    assert 'value="Lampe" checked' in back and "a.png ist bereit" in back
    # What was changed in between is checked again.
    assert send(client, form, {**hidden, key(form.kind): "x"}, schritt="senden").status_code == 422
    assert send(client, form, hidden, schritt="senden").status_code == 302
    assert Submission.objects.get().uploads.count() == 1


@pytest.mark.parametrize(
    "values,state,text",
    [
        ({"open_until": -1}, "closed", "war bis"),
        ({"open_from": 1}, "early", "ist ab"),
        ({"max_entries": 1, "entry_count": 1}, "full", "Höchstzahl"),
    ],
)
def test_closed_forms_name_the_contact_and_keep_the_input(client, form, values, state, text):
    service = Service.objects.create(title="Schaden", slug="schaden", action="form", form=form)
    data = page_data(client, form)
    FormDefinition.objects.update(**{k: day(v) if k.startswith("open") else v for k, v in values.items()})
    form.refresh_from_db()
    assert form.state == state
    for path in (form.get_absolute_url(), service.get_absolute_url()):
        page = client.get(path).content.decode()
        assert text in page and "+41 00 000 00 09" in page and "<form" not in page
    response = send(client, form, data, **valid(form, **{key(form.email): "a@example.org"}))
    assert response.status_code == 409 and "a@example.org" in response.content.decode()
    assert not Submission.objects.exists()


@pytest.mark.django_db(transaction=True)
def test_two_people_and_one_place():
    form = make_form(max_entries=1)
    field = add(form, "text", "Name")
    barrier, codes = threading.Barrier(4), []

    def person(name):
        client = Client()
        data = page_data(client, form)
        barrier.wait()
        codes.append(send(client, form, data, **{key(field): name}).status_code)
        connection.close()

    threads = [threading.Thread(target=person, args=(f"P{i}",)) for i in range(4)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(codes) == [302, 409, 409, 409] and Submission.objects.count() == 1


def test_changed_form_asks_again(client, form):
    data = page_data(client, form)
    new = add(form, "text", "Neu")
    response = send(client, form, data, **valid(form, **{key(new): "x"}))
    assert response.status_code == 422 and "inzwischen geändert" in response.content.decode()


# Spam


def test_spam_protection_explains_and_keeps_the_input(client, form, monkeypatch):
    email = {key(form.email): "a@example.org"}
    data = page_data(client, form)
    for extra, text in (({"webseite": "x"}, "leer bleiben"), ({"seite": "gefälscht"}, "lange offen")):
        response = send(client, form, {**data, **extra}, **valid(form, **email))
        page = response.content.decode()
        assert response.status_code == 422 and text in page and "a@example.org" in page
    monkeypatch.setattr(spam, "MIN_SECONDS", 3)
    page = send(client, form, **valid(form, **email)).content.decode()
    assert "sehr schnell" in page and "a@example.org" in page and not Submission.objects.exists()
    # The token of one form does not open another.
    other = make_form(slug="anderes")
    assert spam.read_token(other, data["seite"]) is None


def test_rate_limit(client, form, monkeypatch, settings):
    monkeypatch.setattr(spam, "ENTRIES_PER_HOUR", 1)
    assert send(client, form, **valid(form)).status_code == 302
    response = send(client, form, **valid(form, **{key(form.email): "a@example.org"}))
    assert response.status_code == 429 and "a@example.org" in response.content.decode()
    # A made up header changes nothing, unless the setting says that there is a proxy.
    data = {**page_data(client, form), **valid(form)}
    header = {"X-Forwarded-For": "192.0.2.7"}
    assert client.post(form.get_absolute_url(), data, headers=header).status_code == 429
    settings.TRUST_PROXY_HEADER = True
    assert client.post(form.get_absolute_url(), data, headers=header).status_code == 302
    data = {**page_data(client, form), **valid(form)}
    header = {"X-Forwarded-For": "198.51.100.1, 192.0.2.7"}
    assert client.post(form.get_absolute_url(), data, headers=header).status_code == 429


# Mail


def test_mails_never_contain_answers(client, form, django_capture_on_commit_callbacks):
    values = {key(form.kind): "Anderes", key(form.which): "Geheimnis", key(form.email): "rosa@example.org"}
    with django_capture_on_commit_callbacks(execute=True):
        send(client, form, **values)
    entry = Submission.objects.get()
    assert [m.to for m in mail.outbox] == [["werkhof@example.org"], ["rosa@example.org"]]
    for message in mail.outbox:
        assert entry.reference_text in message.body
        assert "Geheimnis" not in message.subject + message.body and "rosa@" not in message.body
    assert reverse("admin:forms_submission_change", args=[entry.pk]) in mail.outbox[0].body
    tasks.send_mails(entry.pk)
    assert len(mail.outbox) == 2 and entry.notified_at and entry.confirmed_at


def test_no_confirmation_unless_marked(client, form, django_capture_on_commit_callbacks):
    FormField.objects.update(send_confirmation=False)
    with django_capture_on_commit_callbacks(execute=True):
        send(client, form, **valid(form, **{key(form.email): "rosa@example.org"}))
    assert [m.to for m in mail.outbox] == [["werkhof@example.org"]]


def test_mail_server_and_queue_down(client, form, monkeypatch, settings, caplog, django_capture_on_commit_callbacks):
    def broken(*args, **kwargs):
        raise ConnectionError("rosa@example.org")

    with monkeypatch.context() as patch:
        patch.setattr(tasks.send_mails, "apply_async", broken)
        with django_capture_on_commit_callbacks(execute=True):
            assert send(client, form, **valid(form, **{key(form.email): "rosa@example.org"})).status_code == 302
    entry = Submission.objects.get()
    with monkeypatch.context() as patch:
        patch.setattr("django.core.mail.EmailMessage.send", broken)
        tasks.send_mails(entry.pk)
    entry.refresh_from_db()
    assert entry.notified_at is None and entry.confirmed_at is None and "rosa@" not in caplog.text
    tasks.send_open_mails()
    assert not mail.outbox  # Too fresh, the first attempt may still be running.
    Submission.objects.update(created_at=timezone.now() - timedelta(minutes=6))
    tasks.send_open_mails()
    tasks.send_open_mails()
    assert len(mail.outbox) == 2


def test_broken_cache_does_not_stop_anyone(client, form, monkeypatch):
    class Broken:
        def add(self, *args):
            raise ConnectionError

    monkeypatch.setattr(spam, "cache", Broken())
    assert send(client, form, **valid(form)).status_code == 302


# Keys


def test_key_rotation_and_wrong_key(client, form, settings, admin_client):
    old, new = Fernet.generate_key().decode(), Fernet.generate_key().decode()
    settings.FORMS_KEY = old
    send(client, form, **valid(form, **{key(form.photo): SimpleUploadedFile("a.png", PNG)}))
    entry = Submission.objects.get()
    change = reverse("admin:forms_submission_change", args=[entry.pk])
    file = reverse("admin:forms_submission_file", args=[entry.pk, entry.uploads.get().pk])
    settings.FORMS_KEY = f"{new},{old}"
    assert entry.answers[key(form.kind)] == "Lampe" and admin_client.get(file).status_code == 200
    settings.FORMS_KEY = new
    page = admin_client.get(change)
    assert page.status_code == 200 and "nicht lesbar" in page.content.decode()
    assert admin_client.get(file).status_code == 404
    data = {"action": "export_csv", "_selected_action": entry.pk, "bestaetigt": "1"}
    assert "passt nicht" in admin_client.post(ADMIN, data, follow=True).content.decode()
    # Saving the status must not destroy anything.
    admin_client.post(change, {"status": "done"})
    settings.FORMS_KEY = old
    entry.refresh_from_db()
    assert entry.status == "done" and entry.answers[key(form.kind)] == "Lampe"


def test_start_needs_a_key_only_when_forms_are_used(form, settings):
    settings.FORMS_KEY = "abc"
    with pytest.raises(ImproperlyConfigured):
        checks.require_key()
    settings.FORMS_KEY, settings.DEBUG = "", False
    with pytest.raises(ImproperlyConfigured):
        checks.require_key()
    with pytest.raises(ValidationError, match="Schlüssel"):
        form.full_clean()
    assert checks.check_key(None)
    FormDefinition.objects.update(is_published=False)
    checks.require_key()


def test_missing_key_while_running_keeps_the_input(client, form, settings):
    settings.FORMS_KEY, settings.DEBUG = "", False
    response = send(client, form, **valid(form, **{key(form.email): "a@example.org"}))
    assert response.status_code == 503 and "a@example.org" in response.content.decode()


# Administration


def test_every_address_needs_the_permission_to_read(client, form):
    send(client, form, **valid(form, **{key(form.photo): SimpleUploadedFile("a.png", PNG)}))
    entry = Submission.objects.get()
    change, upload = f"{ADMIN}{entry.pk}/change/", entry.uploads.get()
    file = reverse("admin:forms_submission_file", args=[entry.pk, upload.pk])
    addresses = [ADMIN, change, file, f"{ADMIN}{entry.pk}/history/", f"{ADMIN}{entry.pk}/delete/"]
    export = {"action": "export_csv", "_selected_action": entry.pk, "bestaetigt": "1"}
    others = [
        staff(),
        # Changing or deleting without reading does not open a side door.
        staff("change_submission", "delete_submission", "change_formdefinition", "view_formdefinition"),
    ]
    for other in others:
        assert [other.get(a).status_code for a in addresses] == [403] * 5
        assert other.post(ADMIN, export).status_code == 403
        assert other.post(change, {"status": "done"}).status_code == 403
        assert entry.reference_text not in other.get("/admin/search/?s=" + entry.reference).content.decode()
    assert [client.get(a).status_code for a in addresses] == [302] * 5
    assert not AccessLog.objects.exists()

    reader = staff("view_submission")
    assert [reader.get(a).status_code for a in addresses] == [200, 200, 200, 200, 403]
    assert reader.post(change, {"status": "done"}).status_code == 403
    assert reader.get(f"{ADMIN}add/").status_code == 403
    entry.refresh_from_db()
    assert entry.status == "new"
    # A file cannot be reached through another entry, nor before it was sent.
    send(client, form, **valid(form))
    other = Submission.objects.exclude(pk=entry.pk).get()
    assert reader.get(reverse("admin:forms_submission_file", args=[other.pk, upload.pk])).status_code == 404


def test_download_headers_and_log(client, form):
    send(client, form, **valid(form, **{key(form.photo): SimpleUploadedFile("ä.png", PNG)}))
    entry = Submission.objects.get()
    reader = staff("view_submission")
    response = reader.get(reverse("admin:forms_submission_file", args=[entry.pk, entry.uploads.get().pk]))
    assert response.content == PNG and response["Content-Type"] == "image/png"
    assert response["Content-Disposition"].startswith("attachment") and response["X-Content-Type-Options"] == "nosniff"
    reader.get(f"{ADMIN}{entry.pk}/change/")
    reader.post(ADMIN, {"action": "export_csv", "_selected_action": entry.pk, "bestaetigt": "1"})
    assert sorted(AccessLog.objects.values_list("action", flat=True)) == ["exported", "file", "opened"]
    assert set(AccessLog.objects.values_list("username", "reference")) == {("clerk0", entry.reference)}


def test_status_note_and_search(client, form):
    send(client, form, **valid(form))
    entry = Submission.objects.get()
    clerk = staff("view_submission", "change_submission")
    change = f"{ADMIN}{entry.pk}/change/"
    assert clerk.post(change, {"status": "progress", "note": "Frau Muster angerufen"}).status_code == 302
    entry.refresh_from_db()
    assert entry.status == "progress" and entry.note == "Frau Muster angerufen"
    assert b"Muster" not in bytes(entry.note_encrypted) and "Frau Muster" in clerk.get(change).content.decode()
    for text, found in ((entry.reference_text.lower(), True), (entry.reference, True), ("Lampe", False), ("-", False)):
        assert (change in clerk.get(ADMIN, {"q": text}).content.decode()) is found


def test_old_entries_keep_their_questions(client, form):
    send(client, form, **valid(form))
    entry = Submission.objects.get()
    FormField.objects.filter(pk=form.kind.pk).update(label="Ganz neu?", options="Ja\nNein")
    page = staff("view_submission").get(f"{ADMIN}{entry.pk}/change/").content.decode()
    assert "Was?" in page and "Lampe" in page and "Ganz neu?" not in page
    form.fields.all().delete()
    assert "Lampe" in staff("view_submission").get(f"{ADMIN}{entry.pk}/change/").content.decode()


def test_export(client, form):
    reader = staff("view_submission")
    formula = '=HYPERLINK("http://example.org";"x")'
    send(client, form, **{key(form.kind): "Anderes", key(form.which): formula})
    FormField.objects.filter(pk=form.which.pk).update(label="=Neu")
    send(client, form, **{key(form.kind): "Anderes", key(form.which): "Ü; x"})
    first = Submission.objects.earliest("created_at")
    Submission.objects.filter(pk=first.pk).update(delete_on=day(4))
    data = {"action": "export_csv", "_selected_action": list(Submission.objects.values_list("pk", flat=True))}
    page = reader.post(ADMIN, data).content.decode()
    assert "Löschen Sie die Datei" in page and f"{day(4):%d.%m.%Y}" in page and formula not in page
    response = reader.post(ADMIN, {**data, "bestaetigt": "1"})
    assert f"schaden_loeschen-bis-{day(4)}.csv" in response["Content-Disposition"]
    rows = list(csv.reader(io.StringIO(response.content.decode("utf-8-sig")), delimiter=";"))
    # Two wordings of the question, two columns
    assert rows[0][4:] == ["Was?", "Welches?", "E-Mail", "Foto", "'=Neu"]
    assert rows[1][5] == f"'{formula}" and rows[2][5] == "" and rows[2][8] == "Ü; x"
    other = make_form(slug="zwei")
    Submission.objects.filter(pk=first.pk).update(form=other)
    assert "eines einzigen Formulars" in reader.post(ADMIN, data, follow=True).content.decode()


@pytest.mark.parametrize("text", ["=1+1", "+41", "-1", "@x", "\t=1", " =1", "\r=1", "＝1", "|x", "'=1", '"=1'])
def test_formulas_are_disarmed(text):
    assert safe(text).startswith("'")
    assert safe("Weg 1") == "Weg 1" and safe("-5", "number") == "-5"


# Deletion


def test_deleted_on_time_even_without_worker(client, form):
    send(client, form, **valid(form, **{key(form.photo): SimpleUploadedFile("a.png", PNG)}))
    entry = Submission.objects.get()
    assert entry.delete_on == day(30)
    reader = staff("view_submission", "change_submission")
    change = f"{ADMIN}{entry.pk}/change/"
    reader.post(change, {"status": "progress"})
    file = reverse("admin:forms_submission_file", args=[entry.pk, entry.uploads.get().pk])
    assert entry.reference_text in reader.get(ADMIN).content.decode()
    Submission.objects.update(delete_on=day(0))
    assert entry.reference_text not in reader.get(ADMIN).content.decode()
    assert reader.get(file).status_code == 404 and reader.get(change).status_code == 302
    assert tasks.delete_old() == 1 and not Submission.objects.exists() and not Upload.objects.exists()
    erasure = Erasure.objects.get()
    assert (erasure.kind, erasure.object_id, erasure.due_on) == ("Eintrag", entry.pk, day(0))
    assert not LogEntry.objects.filter(object_repr__contains=entry.reference_text).exists()
    form.refresh_from_db()
    assert form.entry_count == 1  # The place stays taken.


def test_delete_by_hand_frees_the_place(client, form):
    send(client, form, **valid(form))
    send(client, form, **valid(form))
    first, second = Submission.objects.all()
    clerk = staff("view_submission", "delete_submission")
    assert clerk.post(f"{ADMIN}{first.pk}/delete/", {"post": "yes"}).status_code == 302
    clerk.post(ADMIN, {"action": "delete_selected", "_selected_action": second.pk, "post": "yes"})
    form.refresh_from_db()
    assert not Submission.objects.exists() and form.entry_count == 0
    assert Erasure.objects.count() == 2 and AccessLog.objects.filter(action="deleted").count() == 2


def test_shorter_period_counts_for_existing_entries(client, form):
    send(client, form, **valid(form))
    form.keep_days = 90
    form.save()
    assert Submission.objects.get().delete_on == day(30)
    form.keep_days = 5
    form.save()
    assert Submission.objects.get().delete_on == day(5)


def test_forgotten_uploads_are_deleted(client, form):
    send(client, form, **{key(form.photo): SimpleUploadedFile("a.png", PNG)})
    tasks.delete_old()
    assert Upload.objects.count() == 1
    Upload.objects.update(created_at=timezone.now() - timedelta(days=2))
    tasks.delete_old()
    assert not Upload.objects.exists()


def test_form_with_names_waits_for_its_entries(client, form):
    service = Service.objects.create(title="Schaden", slug="schaden", action="form", form=form)
    send(client, form, **valid(form))
    FormDefinition.objects.update(title="Anmeldung bei Frau Muster", personal_data="yes", delete_on=day(0))
    assert client.get(form.get_absolute_url()).status_code == 404
    assert "Frau Muster" not in client.get(service.get_absolute_url()).content.decode()
    assert erase_personal_data() == 0 and FormDefinition.objects.exists()
    Submission.objects.update(delete_on=day(0))
    assert erase_personal_data() == 1
    assert not FormDefinition.objects.exists() and not Submission.objects.exists()
    assert set(Erasure.objects.values_list("kind", flat=True)) == {"Eintrag", "Formular"}


# Editor


def editor_data(form, rows, **values):
    data = {
        "title": form.title,
        "slug": form.slug,
        "department": form.department_id,
        "is_published": "on",
        "confirmation": "Danke",
        "privacy": "Nur dafür.",
        "keep_days": "30",
        "personal_data": "no",
        "fields-TOTAL_FORMS": len(rows),
        "fields-INITIAL_FORMS": sum("id" in r for r in rows),
        "fields-MIN_NUM_FORMS": 0,
        "fields-MAX_NUM_FORMS": 60,
        **values,
    }
    for i, row in enumerate(rows):
        data |= {f"fields-{i}-{name}": value for name, value in {"form": form.pk, **row}.items()}
    return data


def test_editor(admin_client):
    form = make_form(is_published=False)
    url = reverse("admin:forms_formdefinition_change", args=[form.pk])
    choice = {"kind": "choice", "label": "Was?", "required": "on", "options": "A\nB", "position": 1}
    text = {"kind": "text", "label": "Name", "required": "on", "options": "vergessen", "position": 0}
    assert "mindestens ein Feld" in admin_client.post(url, editor_data(form, [])).content.decode()
    assert "zwei Antworten" in admin_client.post(url, editor_data(form, [{**choice, "options": "A"}])).content.decode()
    asks = admin_client.post(url, editor_data(form, [choice], personal_data="")).content.decode()
    assert "Bitte beantworten Sie diese Frage" in asks
    assert admin_client.post(url, editor_data(form, [choice, text])).status_code == 302
    name, what = form.fields.all()
    assert (name.label, what.label) == ("Name", "Was?") and name.options == ""

    rows = [{**choice, "id": what.pk, "position": 0}, {**text, "id": name.pk, "position": 1}]
    rows[1]["condition"] = f"{what.pk}:B"
    assert admin_client.post(url, editor_data(form, rows)).status_code == 302
    name.refresh_from_db()
    assert (name.show_if, name.show_if_value) == (what, "B")
    # A condition cannot point to a later field, to a removed one or to an answer that is gone.
    rows[0]["position"] = 2
    assert "weiter oben stehen" in admin_client.post(url, editor_data(form, rows)).content.decode()
    rows[0]["position"] = 0
    gone = [{**rows[0], "DELETE": "on"}, rows[1]]
    assert "weiter oben stehen" in admin_client.post(url, editor_data(form, gone)).content.decode()
    renamed = [{**rows[0], "options": "A\nC"}, rows[1]]
    assert "gibt es dort nicht mehr" in admin_client.post(url, editor_data(form, renamed)).content.decode()
    too_long = admin_client.post(url, editor_data(form, rows, keep_days="181"))
    assert too_long.status_code == 200


def test_draft_is_only_a_preview_for_editors(client, form):
    FormDefinition.objects.update(is_published=False)
    assert client.get(form.get_absolute_url()).status_code == 404
    editor = staff("view_formdefinition")
    assert "nur für die Redaktion" in editor.get(form.get_absolute_url()).content.decode()
    assert send(editor, form, **valid(form)).status_code == 302 and not Submission.objects.exists()


def test_form_with_entries_cannot_be_deleted_by_accident(client, form, admin_client):
    send(client, form, **valid(form))
    url = reverse("admin:forms_formdefinition_delete", args=[form.pk])
    admin_client.post(url, {"post": "yes"})
    assert FormDefinition.objects.exists() and Submission.objects.exists()
    Submission.objects.update(delete_on=day(0))
    admin_client.post(url, {"post": "yes"})
    assert not FormDefinition.objects.exists()


# Services and demo


def test_service_button_with_and_without_form(client, form):
    service = Service(title="Schaden", slug="schaden", action="form", action_url="https://example.org/x")
    service.save()
    page = client.get(service.get_absolute_url()).content.decode()
    assert "Formular ausfüllen" in page and "Weiter auf example.org" in page
    service.form = form
    service.action_url = ""
    service.full_clean()
    service.save()
    page = client.get(service.get_absolute_url()).content.decode()
    assert f'href="{form.get_absolute_url()}">Formular ausfüllen' in page and "Weiter auf" not in page
    service.form = None
    with pytest.raises(ValidationError):
        service.full_clean()


def test_demo_forms_store_and_send_nothing(client, demo, settings, django_capture_on_commit_callbacks):
    settings.DEMO_FOLDER = "demo/musterwil"
    assert FormDefinition.objects.count() == 5
    damage = Service.objects.get(slug="schaden-an-strasse-oder-beleuchtung-melden").get_absolute_url()
    assert f'href="{reverse("reports")}"' in client.get(damage).content.decode()
    # Without the module for reports its service falls back to the form.
    site = SiteConfig.load()
    SiteConfig.objects.update(modules=[m for m in site.modules if m != "reports"])
    for form in FormDefinition.objects.all():
        service = form.services.get()
        assert form.get_absolute_url() in client.get(service.get_absolute_url()).content.decode()
        assert "keine echten Daten" in client.get(form.get_absolute_url()).content.decode()
    form = FormDefinition.objects.get(slug="schaden-an-strasse-oder-beleuchtung-melden")
    fields = {f.label: key(f) for f in form.fields.all()}
    photo = {fields["Fotos"]: SimpleUploadedFile("a.png", PNG)}
    page = send(client, form, **photo).content.decode()
    assert "a.png ist bereit" in page
    values = {fields["Was ist kaputt?"]: "Strassenlampe", fields["Wo ist es?"]: "Dorfstrasse 1", **photo}
    values[fields["Fotos"]] = SimpleUploadedFile("a.png", PNG)
    with django_capture_on_commit_callbacks(execute=True):
        response = send(client, form, **values)
    assert response.status_code == 302
    assert "nichts gespeichert" in client.get(response["Location"]).content.decode()
    assert not Submission.objects.exists() and not Upload.objects.exists() and not mail.outbox


def test_made_up_confirmation_address(client, form):
    assert client.get(reverse("form_done", args=[form.slug, "K7MQ3XFP"])).status_code == 404


def test_waiting_files_have_a_common_limit(client, form, monkeypatch):
    """Files of forms that nobody sends must not fill the disk of the database."""
    monkeypatch.setattr(uploads, "MAX_WAITING", 250)
    for _ in range(4):
        answer = send(client, form, **{key(form.photo): SimpleUploadedFile("a.png", PNG)})  # The choice is missing
        assert answer.status_code == 422
    assert Upload.objects.count() == 2
    assert "keine Dateien annehmen" in answer.content.decode()
    # Without a file the form still arrives.
    assert send(client, form, **valid(form)).status_code == 302


def test_files_are_only_stored_after_the_checks(client, form):
    def photo():
        return SimpleUploadedFile("a.png", PNG)

    old = send(client, form, {"seite": "erfunden"}, **valid(form, **{key(form.photo): photo()}))
    assert "Dateien nochmals" in old.content.decode()
    send(client, form, **valid(form, webseite="Maschine", **{key(form.photo): photo()}))
    assert not Upload.objects.exists()


@pytest.mark.parametrize("choice", ["", "erfunden", "Lampe"])
@pytest.mark.parametrize("content", [PNG, b"kein Bild", b""])
def test_files_of_a_hidden_question_are_not_kept(client, choice, content):
    form = make_form()
    kind = add(form, "choice", "Was?", options=["Lampe", "Anderes"])
    photo = add(form, "file", "Foto", maximum=1, show_if=kind, show_if_value="Anderes")
    files = [SimpleUploadedFile(f"{n}.png", content) for n in range(3)]
    assert send(client, form, **{key(kind): choice, key(photo): files}).status_code == 422
    assert not Upload.objects.exists()
