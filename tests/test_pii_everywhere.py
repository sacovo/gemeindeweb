"""The question about personal data in every place where something becomes public."""

import json
from datetime import timedelta

import pytest
from cryptography.fernet import Fernet
from django.contrib.auth.models import Permission, User
from django.core.exceptions import ValidationError
from django.core.files.storage import default_storage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from apps.directory.models import Department
from apps.forms.models import FormDefinition
from apps.notices.models import Notice
from apps.pages.models import Media, Page
from apps.pages.tasks import remove_unfinished_uploads
from apps.pii import model
from apps.pii.admin import edit_url
from apps.pii.models import Confirmation, Hint
from apps.pii.review import Review
from apps.pii.tasks import scan_public_content
from apps.politics.models import Business, BusinessDocument
from apps.publications import services
from apps.publications.models import Issue
from tests.test_pages import form_data, make_image, picture_file
from tests.test_pii import pdf

pytestmark = pytest.mark.django_db
PERSON = "Gesuch von Arbenita Krasniqi, 1994, Lindenweg 14, 5999 Musterwil"
OFFICIAL = "Gemeindeammann Thomas Hirt eröffnet das Fest."
QUESTION, SOFT, SCAN = (
    "Sind das Personendaten?",
    "Vermutlich nur Personen in amtlicher Funktion",
    "Bitte selbst nachsehen",
)
HARMLESS = "Der Werkhof ist am Montag geschlossen."


@pytest.fixture(autouse=True)
def _setup(settings, tmp_path):
    settings.PII_MODEL_DIR = tmp_path / "model"
    settings.MEDIA_ROOT = tmp_path / "media"
    settings.FORMS_KEY = Fernet.generate_key().decode()


def day(offset):
    return timezone.localdate() + timedelta(days=offset)


def html(response):
    return response.content.decode()


def upload_file(*pages):
    return SimpleUploadedFile("datei.pdf", pdf(*pages).getvalue(), "application/pdf")


def make_pdf(*pages, **kwargs):
    media = Media(**{"title": "Plan", "personal_data": "no", **kwargs})
    media.store(upload_file(*pages))
    media.save()
    return media


def staff(*permissions):
    user = User.objects.create_user(f"person{User.objects.count()}", is_staff=True)
    for name in permissions:
        app, codename = name.split(".")
        user.user_permissions.add(Permission.objects.get(content_type__app_label=app, codename=codename))
    client = Client()
    client.force_login(user)
    return client


# --- Pages ------------------------------------------------------------------------------------------------------


def text_block(body):
    return {"id": "text0001", "type": "text", "data": {"title": "", "body": f"<p>{body}</p>"}}


def link_block(media):
    item = {"id": "item0001", "kind": "file", "label": "Der Plan", "url": None, "file": media.pk}
    return {"id": "link0001", "type": "links", "data": {"title": "", "items": [item]}}


def make_page(*blocks, title="Seite"):
    page = Page(title=title, blocks=list(blocks))
    page.save()
    return page


def publish(client, page, **data):
    page.refresh_from_db()
    url = reverse("admin:pages_page_publish", args=[page.pk])
    return client.post(url, {"revision": page.revision, "personal_data": "no", **data})


def test_page_asks_before_it_is_public_and_keeps_the_dates(admin_client):
    page = make_page(text_block(PERSON))
    until = day(20).isoformat()
    response = publish(admin_client, page, public_until=until)
    body = html(response)
    assert response.status_code == 200 and QUESTION in body and "Krasniqi</mark>" in body and until in body
    assert not Page.objects.public().exists() and not page.versions.exists()
    # Saying "no" without having been asked, or with a seal of something else, changes nothing.
    for seal in ("", "x" * 64, Review([("Text", "Anna Keller")]).token):
        assert QUESTION in html(publish(admin_client, page, _pii_answer="no", _pii_seen=seal))
    assert not page.versions.exists()
    seen = response.context["pii"]["token"]
    assert publish(admin_client, page, _pii_answer="no", _pii_seen=seen).status_code == 302
    assert Page.objects.public().exists() and not Hint.objects.open().exists()


def test_page_answer_can_be_changed_from_the_question(admin_client):
    page = make_page(text_block(PERSON))
    response = publish(admin_client, page, _pii_answer="yes")
    assert "Wann sollen" in html(response) and QUESTION not in html(response)
    assert publish(admin_client, page, _pii_answer="yes", delete_on=day(9).isoformat()).status_code == 302
    assert Page.objects.get().personal_data == "yes"


def test_page_looks_into_its_pdfs_and_into_every_block(admin_client):
    media = make_pdf(PERSON)
    assert "PDF «Plan»" in html(publish(admin_client, make_page(link_block(media))))
    timeline = {"when": "Mai", "title": "Start", "text": PERSON, "state": "planned", "id": "item0001"}
    block = {"id": "time0001", "type": "timeline", "data": {"title": "", "items": [timeline]}}
    assert "Krasniqi</mark>" in html(publish(admin_client, make_page(block, title="Zwei")))
    mail = '<a href="mailto:arbenita.krasniqi@bluewin.ch">Schreiben Sie uns</a>'
    assert QUESTION in html(publish(admin_client, make_page(text_block(mail), title="Drei")))


def test_page_asks_only_about_what_is_new(admin_client):
    page = make_page(text_block(PERSON))
    seen = publish(admin_client, page).context["pii"]["token"]
    publish(admin_client, page, _pii_seen=seen)
    assert publish(admin_client, page).status_code == 302  # the same text again
    for body, status in (
        (f"{PERSON}. {HARMLESS}", 302),
        (f"{PERSON}. {HARMLESS} Neu", 302),
        (f"{PERSON} Beat Zbinden", 200),
    ):
        page.refresh_from_db()
        page.blocks = [text_block(body)]
        page.save()
        assert publish(admin_client, page).status_code == status, body


def test_drafts_are_never_held_up(admin_client):
    page = make_page(text_block(HARMLESS))
    data = form_data(page, [text_block(PERSON)], title="Gesuch Anna Keller", personal_data="no")
    assert admin_client.post(reverse("admin:pages_page_change", args=[page.pk]), data).status_code == 302
    page.refresh_from_db()
    assert PERSON in page.blocks[0]["data"]["body"]


# --- Library ----------------------------------------------------------------------------------------------------


UPLOAD = "admin:pages_media_upload"


def upload(client, *pages, **data):
    values = {"title": "Plan", "personal_data": "no", "upload": upload_file(*pages), "kind": "pdf", **data}
    return client.post(reverse(UPLOAD), values)


def answer(client, media, value, **data):
    return client.post(reverse("admin:pages_media_answer", args=[media.pk]), {"_pii_answer": value, **data})


def test_upload_is_kept_but_not_public_until_somebody_has_looked(admin_client, client):
    response = upload(admin_client, PERSON)
    media = Media.objects.get()
    assert response.status_code == 202 and QUESTION in html(response) and media.personal_data == ""
    # Not reachable, not to be chosen, not to be attached.
    assert client.get(f"/dateien/{media.token}/datei.pdf").status_code == 404
    assert "Plan" not in html(admin_client.get(reverse("admin:pages_media_choose"), {"kind": "pdf"}))
    page = make_page(text_block(HARMLESS))
    form = admin_client.post(reverse("admin:pages_page_change", args=[page.pk]), form_data(page, [link_block(media)]))
    assert "die es noch gibt" in html(form)
    business = Business.objects.create(number="1", title="Kredit", kind="A", date=day(0), personal_data="no")
    with pytest.raises(ValidationError):
        BusinessDocument(business=business, title="x", file=media, personal_data="no").full_clean()
    document = BusinessDocument.objects.create(business=business, title="Heimlich", file=media, personal_data="no")
    assert "Heimlich" not in html(client.get(business.get_absolute_url()))
    document.delete()
    # The person who has to decide can open it.
    original = reverse("admin:pages_media_original", args=[media.pk, "datei.pdf"])
    assert media.url == original and admin_client.get(original).status_code == 200
    assert client.get(original).status_code == 302 and staff().get(original).status_code == 403

    assert answer(admin_client, media, "no").status_code == 202
    assert answer(admin_client, media, "no", _pii_seen="x").status_code == 202
    assert answer(staff("pages.view_media"), media, "no").status_code == 403
    seen = response.context["q"]["token"]
    assert answer(admin_client, media, "no", _pii_seen=seen).json()["id"] == media.pk
    media.refresh_from_db()
    assert media.personal_data == "no" and client.get(media.url).status_code == 200
    # The page that uses it does not ask about the same file again.
    assert publish(admin_client, make_page(link_block(media), title="Zwei")).status_code == 302


def test_upload_answer_yes_asks_for_the_date_and_delete_removes_the_file(admin_client):
    upload(admin_client, PERSON)
    media = Media.objects.get()
    assert "Wann sollen" in html(answer(admin_client, media, "yes"))
    assert "Zukunft" in html(answer(admin_client, media, "yes", delete_on=day(-1).isoformat()))
    assert answer(admin_client, media, "yes", delete_on=day(9).isoformat()).status_code == 200
    media.refresh_from_db()
    assert media.personal_data == "yes" and media.delete_on == day(9)
    upload(admin_client, PERSON + " Zwei")
    other = Media.objects.get(personal_data="")
    assert answer(admin_client, other, "delete").json() == {"deleted": True}
    assert not default_storage.exists(other.path("datei.pdf")) and Media.objects.count() == 1


def test_scans_say_that_they_could_not_be_checked(admin_client):
    body = html(upload(admin_client, ""))
    assert SCAN in body and "nur Bilder ohne Text" in body and "nichts gefunden" not in body.lower()
    assert Media.objects.get().personal_data == ""


def test_image_descriptions_are_texts(admin_client):
    data = {"upload": picture_file(), "alt": "Arbenita Krasniqi am Lindenweg 14", "kind": "image"}
    assert QUESTION in html(upload(admin_client, **data))
    data |= {"upload": picture_file(), "alt": "Ein Baum"}
    assert upload(admin_client, **data).status_code == 200


def test_library_form_keeps_the_file_and_asks_afterwards(admin_client):
    data = {"title": "Plan", "personal_data": "no", "upload": upload_file(PERSON)}
    response = admin_client.post(reverse("admin:pages_media_add"), data, follow=True)
    media = Media.objects.get()
    change = reverse("admin:pages_media_change", args=[media.pk])
    body = html(response)
    assert response.redirect_chain == [(change, 302)] and QUESTION in body and "Noch nicht verwendbar" in body
    assert "noch nicht verwendbar" in body and media.personal_data == ""
    # Neither the select nor the button is enough without the seal.
    for extra in ({"personal_data": "no"}, {"_pii_answer": "no", "_pii_flagged": ""}):
        assert QUESTION in html(admin_client.post(change, {"title": "Plan", **extra}))
        media.refresh_from_db()
        assert media.personal_data == ""
    seen = {"_pii_answer": "no", "_pii_flagged": "", "_pii_seen": response.context["pii_warnings"][0]["token"]}
    assert admin_client.post(change, {"title": "Plan", **seen}).status_code == 302
    media.refresh_from_db()
    assert media.personal_data == "no"
    # A new description is a new text, the file is not questioned again.
    page = admin_client.post(change, {"title": "Plan von Beat Zbinden", "personal_data": "no"})
    assert "Beat Zbinden</mark>" in html(page) and "Krasniqi" not in html(page)


def test_uploads_nobody_answers_disappear(admin_client):
    upload(admin_client, PERSON)
    path = Media.objects.get().path("datei.pdf")
    assert remove_unfinished_uploads() == 0
    Media.objects.update(uploaded_at=timezone.now() - timedelta(days=21))
    kept = make_image()
    Media.objects.filter(pk=kept.pk).update(uploaded_at=timezone.now() - timedelta(days=800))
    assert remove_unfinished_uploads() == 1
    assert not default_storage.exists(path) and Media.objects.get() == kept


# --- Notices ----------------------------------------------------------------------------------------------------


def make_notice(**kwargs):
    values = {"kind": "andere", "title": "Hinweis", "body": f"<p>{PERSON}</p>", "contains_personal_data": False}
    return Notice.objects.create(**{**values, **kwargs})


def notice_data(**kwargs):
    values = {"kind": "andere", "title": "Hinweis", "body": f"<p>{PERSON}</p>", "published_on": day(0).isoformat()}
    return {**values, "deadline": "", "public_until": "", **kwargs}


def test_notice_form_asks_when_the_switch_is_off(admin_client):
    add = reverse("admin:notices_notice_add")
    assert admin_client.get(add).context["adminform"].form["contains_personal_data"].value() is True
    response = admin_client.post(add, notice_data(is_published="on"))
    assert QUESTION in html(response) and not Notice.objects.exists()
    assert not Notice.objects.exists()
    token = response.context["pii_warnings"][0]["token"]
    yes = admin_client.post(add, notice_data(_pii_answer="yes", _pii_flagged="", _pii_seen=token))
    notice = Notice.objects.get()
    assert yes.status_code == 302 and notice.contains_personal_data and notice.public_until == day(30)
    no = admin_client.post(add, notice_data(title="Hinweis", _pii_answer="no", _pii_flagged="", _pii_seen=token))
    assert no.status_code == 302 and Notice.objects.filter(contains_personal_data=False).count() == 1
    assert admin_client.post(add, notice_data(contains_personal_data="on")).status_code == 302


def dialog(name, obj):
    return reverse(f"admin:{name}", args=[obj.pk])


def test_notice_publish_dialog_asks_and_stays_open(admin_client):
    notice = make_notice()
    url = dialog("notices_notice_publish_notice", notice)
    assert QUESTION in html(admin_client.get(url))
    for data in ({}, {"_pii_answer": "no"}, {"_pii_seen": "x"}):
        response = admin_client.post(url, {"_form_submitted": "on", **data}, headers={"HX-Request": "true"})
        assert response.status_code == 200 and "Bitte beantworten Sie zuerst die Frage" in html(response)
        notice.refresh_from_db()
        assert not notice.is_published
    token = Review.of(notice).token
    assert f'name="_pii_seen" value="{token}"' in html(response) and 'type="checkbox"' in html(response)
    admin_client.post(url, {"_form_submitted": "on", "_pii_seen": token})
    notice.refresh_from_db()
    assert notice.is_published


def test_confirmed_once_is_confirmed_in_dialog_and_issue(admin_client):
    add = reverse("admin:notices_notice_add")
    token = admin_client.post(add, notice_data()).context["pii_warnings"][0]["token"]
    admin_client.post(add, notice_data(_pii_seen=token))
    notice = Notice.objects.get()
    assert QUESTION not in html(admin_client.get(dialog("notices_notice_publish_notice", notice)))
    issue = Issue.objects.create(date=day(0))
    issue.notices.add(notice)
    assert services.publish(issue).number == 1
    stored = json.dumps([*Confirmation.objects.values(), *Hint.objects.values()], default=str)
    assert Confirmation.objects.count() == 1 and "Krasniqi" not in stored and "Lindenweg" not in stored


def test_issue_lists_the_notice_and_wants_a_confirmation(admin_client):
    first, second = make_notice(title="Erste"), make_notice(title="Zweite", body="<p>Beat Zbinden, 079 555 01 02</p>")
    harmless = make_notice(title="Dritte", body=f"<p>{HARMLESS}</p>")
    issue = Issue.objects.create(date=day(0))
    issue.notices.set([first, second, harmless])
    url = dialog("publications_issue_publish_issue", issue)
    body = html(admin_client.get(url))
    assert body.count(QUESTION) == 2 and "Das ist noch zu tun" in body
    assert reverse("admin:notices_notice_change", args=[first.pk]) in body
    tokens = [Review.of(n).token for n in (first, second)]
    for seen in ([], tokens[:1], ["x"]):
        response = admin_client.post(url, {"_form_submitted": "on", "_pii_seen": seen})
        assert response.status_code == 200 and "zuerst die Frage" in html(response)
        issue.refresh_from_db()
        assert issue.published_at is None
    with pytest.raises(ValidationError, match="Personendaten"):
        services.publish(issue)
    admin_client.post(url, {"_form_submitted": "on", "_pii_seen": tokens})
    issue.refresh_from_db()
    assert issue.published_at


def test_issue_notices_a_change_after_the_look():
    notice = make_notice(body=f"<p>{HARMLESS}</p>")
    issue = Issue.objects.create(date=day(0))
    issue.notices.add(notice)
    looks = services.look(issue)
    Notice.objects.update(body=f"<p>{PERSON}</p>")
    with pytest.raises(ValidationError, match="gerade geändert"):
        services.publish(issue, looks=looks)
    issue.refresh_from_db()
    assert issue.published_at is None


# --- Council documents and forms --------------------------------------------------------------------------------


def business_data(media, **kwargs):
    form = {"number": "9", "title": "Kredit", "kind": "Antrag", "date": day(0).isoformat(), "personal_data": "no"}
    inline = {"TOTAL_FORMS": "1", "INITIAL_FORMS": "0", "0-title": "Beilage", "0-file": media.pk, "0-url": ""}
    return {**form, **{f"documents-{k}": v for k, v in inline.items()}, "documents-0-personal_data": "no", **kwargs}


def test_council_document_looks_into_its_file(admin_client):
    media, url = make_pdf(PERSON), reverse("admin:politics_business_add")
    response = admin_client.post(url, business_data(media))
    assert "PDF «Plan»" in html(response) and "Krasniqi</mark>" in html(response)
    assert QUESTION in html(admin_client.post(url, business_data(media, _pii_seen="x", _pii_answer="no")))
    assert not Business.objects.exists()
    seen = response.context["pii_warnings"][0]
    assert seen["prefix"] == "documents-0"
    assert admin_client.post(url, business_data(media, _pii_seen=seen["token"])).status_code == 302
    assert BusinessDocument.objects.get().file == media


def form_admin_data(label="Name des Hundes", **kwargs):
    office, _ = Department.objects.get_or_create(name="Kanzlei", slug="kanzlei")
    values = {
        "title": "Hund anmelden",
        "slug": "hund",
        "privacy": "Nur dafür.",
        "keep_days": "30",
        "confirmation": "Ok",
    }
    rows = {"TOTAL_FORMS": "1", "INITIAL_FORMS": "0", "0-kind": "text", "0-label": label, "0-position": "0"}
    values |= {f"fields-{k}": v for k, v in rows.items()}
    return {**values, "department": office.pk, "personal_data": "no", "is_published": "on", **kwargs}


def test_form_definition_checks_the_texts_of_its_fields(admin_client):
    url = reverse("admin:forms_formdefinition_add")
    label = "Haben Sie mit Arbenita Krasniqi, Lindenweg 14, gesprochen?"
    response = admin_client.post(url, form_admin_data(label))
    assert "Krasniqi</mark>" in html(response) and not FormDefinition.objects.exists()
    assert QUESTION in html(admin_client.post(url, form_admin_data(label, _pii_answer="no", _pii_flagged="")))
    token = response.context["pii_warnings"][0]["token"]
    yes = admin_client.post(url, form_admin_data(label, _pii_answer="yes", _pii_flagged="", _pii_seen=token))
    assert "Wann sollen" in html(yes) and not FormDefinition.objects.exists()
    assert admin_client.post(url, form_admin_data(label, _pii_seen=token)).status_code == 302
    form = FormDefinition.objects.get()
    # What was confirmed in the form is the text that the nightly scan reads.
    assert Review.of(form).question is None and scan_public_content() == 0
    assert admin_client.post(url, form_admin_data(title="Katze", slug="katze")).status_code == 302


# --- The same everywhere ----------------------------------------------------------------------------------------


def test_people_in_office_get_the_soft_question_everywhere(admin_client):
    page = html(publish(admin_client, make_page(text_block(OFFICIAL))))
    file = html(upload(admin_client, OFFICIAL.replace("ö", "oe")))
    notice = make_notice(body=f"<p>{OFFICIAL}</p>")
    dialog_body = html(admin_client.get(dialog("notices_notice_publish_notice", notice)))
    for body in (page, file, dialog_body):
        assert SOFT in body and QUESTION not in body and "pii-warning--officials" in body


@pytest.mark.parametrize("seconds", [1, 0])
def test_a_missing_or_late_model_never_waves_anything_through(admin_client, monkeypatch, settings, seconds):
    settings.PII_SECONDS = seconds
    monkeypatch.setattr(model, "installed", lambda: True)  # but there are no files, so the process dies
    note = "das Sprachmodell war nicht rechtzeitig bereit"
    notice = make_notice()
    issue = Issue.objects.create(date=day(0))
    issue.notices.add(notice)
    bodies = [
        html(publish(admin_client, make_page(text_block(PERSON)))),
        html(upload(admin_client, PERSON)),
        html(admin_client.get(dialog("notices_notice_publish_notice", notice))),
        html(admin_client.get(dialog("publications_issue_publish_issue", issue))),
        html(admin_client.post(reverse("admin:forms_formdefinition_add"), form_admin_data(PERSON))),
        html(admin_client.post(reverse("admin:politics_business_add"), business_data(make_pdf(PERSON)))),
    ]
    for body in bodies:
        assert QUESTION in body and (note in body) is bool(seconds)


def test_nothing_found_says_when_the_model_did_not_answer(admin_client, monkeypatch):
    note = "das Sprachmodell war nicht rechtzeitig bereit"
    response = publish(admin_client, make_page(text_block(HARMLESS)))
    assert note not in html(admin_client.get(response.url))
    monkeypatch.setattr(model, "installed", lambda: True)
    response = publish(admin_client, make_page(text_block(HARMLESS + " Danke."), title="Zwei"))
    body = html(admin_client.get(response.url))
    assert "nichts gefunden" in body and note in body


def test_many_files_share_one_time_limit(admin_client, settings):
    settings.PII_PDF_SECONDS = 0.0001
    assert "es dauerte zu lange" in html(publish(admin_client, make_page(link_block(make_pdf(PERSON)))))


def test_nightly_scan_covers_everything_and_links_to_the_right_place(admin_client):
    page = make_page(text_block(PERSON), title="Projekt")
    page.publish(None, "no")
    make_page(text_block(PERSON), title="Entwurf")
    page.blocks = [text_block(HARMLESS)]
    page.save()  # the draft is harmless, the public version is not
    media = make_pdf(PERSON)
    make_pdf(PERSON, title="Offen", personal_data="")
    notice = make_notice(is_published=True)
    make_notice(title="Noch nicht öffentlich")
    business = Business.objects.create(number="1", title="Kredit", kind="A", date=day(0), personal_data="no")
    document = BusinessDocument.objects.create(
        business=business, title="Gesuch Anna Keller", url="https://example.org/a", personal_data="no"
    )
    form = FormDefinition.objects.create(title="Fest", slug="fest", personal_data="no", is_published=True)
    form.fields.create(kind="text", label="Kennen Sie Beat Zbinden, 079 555 01 02?")
    FormDefinition.objects.create(title="Gesuch Anna Keller", slug="x", personal_data="no")
    assert scan_public_content() == 5
    assert {h.content for h in Hint.objects.open()} == {page, media, notice, document, form}
    body = html(admin_client.get(reverse("admin:pii_hint_changelist")))
    for url in (
        reverse("admin:pages_page_publish", args=[page.pk]),
        reverse("admin:pages_media_change", args=[media.pk]),
        reverse("admin:notices_notice_change", args=[notice.pk]),
        reverse("admin:politics_business_change", args=[business.pk]) + "#documents",
        reverse("admin:forms_formdefinition_change", args=[form.pk]),
    ):
        assert f'href="{url}"' in body, url
        assert admin_client.get(url).status_code == 200
    assert edit_url(page) and "Krasniqi" not in json.dumps(list(Hint.objects.values()), default=str)
    # Editors who may not publish still get to the page.
    listing = html(staff("pages.change_page").get(reverse("admin:pii_hint_changelist")))
    assert reverse("admin:pages_page_change", args=[page.pk]) in listing


def test_the_list_empties_when_the_question_is_answered(admin_client):
    page = make_page(text_block(PERSON))
    page.publish(None, "no")
    assert scan_public_content() == 1
    token = publish(admin_client, page).context["pii"]["token"]
    publish(admin_client, page, _pii_seen=token)
    assert not Hint.objects.open().exists() and scan_public_content() == 0


def test_erasing_takes_the_confirmation_along(admin_client):
    upload(admin_client, PERSON)
    media = Media.objects.get()
    answer(admin_client, media, "no", _pii_seen=Review.of(media).token)
    assert Confirmation.objects.count() == 1
    media.delete()
    scan_public_content()
    assert not Confirmation.objects.exists()
