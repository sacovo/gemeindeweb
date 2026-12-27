import io
import threading
import zipfile
from datetime import timedelta

import pytest
from django.contrib.auth.models import Permission, User
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from apps.core.models import Erasure
from apps.notices.models import Notice
from apps.publications import pdf
from apps.publications.models import Document, Issue
from apps.publications.services import preview, problems, publish
from apps.publications.tasks import erase_attachments

pytestmark = pytest.mark.django_db


def day(offset):
    return timezone.localdate() + timedelta(days=offset)


def make_notice(**kwargs):
    values = {
        "kind": "baugesuch",
        "title": "Carport Ruchti",
        "applicant": "Familie Ruchti",
        "location": "Testweg 1",
        "display_place": "Gemeindehaus",
        "published_on": day(0),
        "deadline": day(30),
        "public_until": day(60),
        "contains_personal_data": True,
        **kwargs,
    }
    return Notice.objects.create(**values)


def make_road(**kwargs):
    values = {"kind": "verkehr", "title": "Sperrung Dorfstrasse", "contains_personal_data": False, "public_until": None}
    return make_notice(**{**values, "applicant": "", "display_place": "", "location": "Dorfstrasse", **kwargs})


def make_issue(*notices, date=None):
    issue = Issue.objects.create(date=date or day(0))
    issue.notices.set(notices)
    return issue


def text(content):
    """Only for tests: the fonts are subset, so ask the renderer's own library."""
    from pypdf import PdfReader

    return "\n".join(page.extract_text() for page in PdfReader(io.BytesIO(bytes(content))).pages)


@pytest.fixture
def certificate(tmp_path, settings):
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.serialization import pkcs12
    from cryptography.x509.oid import NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Gemeinde Testwil")])
    now = timezone.now()
    usage = x509.KeyUsage(True, True, False, False, False, False, False, False, False)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(1)
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=9))
        .add_extension(usage, critical=True)
        .sign(key, hashes.SHA256())
    )
    data = pkcs12.serialize_key_and_certificates(
        b"x", key, cert, None, serialization.BestAvailableEncryption(b"geheim")
    )
    (tmp_path / "seal.p12").write_bytes(data)
    settings.SEAL_FILE, settings.SEAL_PASSWORD = str(tmp_path / "seal.p12"), "geheim"
    pdf._signer.cache_clear()
    return cert


def test_names_are_only_in_the_attachment(client):
    issue = publish(make_issue(make_notice(), make_road()), person="Kanzlei")
    main, attachment = issue.documents.all()
    assert "Ruchti" not in text(main.content) and "Testweg" not in text(main.content)
    assert "Sperrung Dorfstrasse" in text(main.content) and "Beilage 1" in text(main.content)
    assert "Familie Ruchti" in text(attachment.content)
    for doc in (main, attachment):
        assert client.get(doc.get_absolute_url()).content[:5] == b"%PDF-"
    assert client.get(attachment.get_absolute_url())["Cache-Control"] == "no-store"


def test_attachment_disappears_on_time_and_the_issue_stays(client):
    notice = make_notice()
    issue = publish(make_issue(notice))
    main, attachment = issue.documents.all()
    Notice.objects.filter(pk=notice.pk).update(public_until=day(-1), deadline=day(-2))
    # Hidden at once, before any task has run, although the document still has its old date.
    assert client.get(attachment.get_absolute_url()).status_code == 404
    page = client.get(issue.get_absolute_url()).content.decode()
    assert "Ruchti" not in page and "Nicht mehr öffentlich" in page
    assert erase_attachments() == 1 and erase_attachments() == 0
    attachment.refresh_from_db()
    assert bytes(attachment.content) == b"" and attachment.sha256
    assert client.get(main.get_absolute_url()).status_code == 200
    assert Erasure.objects.filter(kind="Beilage zur Ausgabe").count() == 1


def test_withdrawn_notice_takes_its_attachment_along(client):
    notice = make_notice()
    attachment = publish(make_issue(notice)).documents.get(position=1)
    Notice.objects.filter(pk=notice.pk).update(is_published=False)
    assert client.get(attachment.get_absolute_url()).status_code == 404


def test_deadlines_count_from_the_day_of_the_issue(client):
    notice = make_notice()
    issue = publish(make_issue(notice, date=day(5)))
    notice.refresh_from_db()
    assert (notice.published_on, notice.deadline, notice.public_until) == (day(5), day(35), day(65))
    assert notice.is_published
    # Prepared today, public in five days.
    assert client.get(issue.get_absolute_url()).status_code == 404
    assert client.get(issue.documents.first().get_absolute_url()).status_code == 404
    assert client.get(notice.get_absolute_url()).status_code == 404


def test_published_content_cannot_change():
    notice = make_road()
    issue = publish(make_issue(notice))
    notice.refresh_from_db()
    notice.title = "Etwas anderes"
    with pytest.raises(ValidationError, match="Berichtigung"):
        notice.full_clean()
    notice.refresh_from_db()
    notice.is_published = False
    notice.full_clean()
    with pytest.raises(ValidationError):
        issue.full_clean()
    with pytest.raises(ValidationError):
        publish(issue)


def test_all_or_nothing(settings):
    notice = make_notice()
    issue = make_issue(notice)
    settings.SEAL_FILE = "/nowhere/seal.p12"
    with pytest.raises(ValueError, match="SEAL_FILE"):
        publish(issue)
    issue.refresh_from_db()
    notice.refresh_from_db()
    assert issue.number is None and not notice.is_published and not Document.objects.exists()


def test_problems_are_named():
    assert "keine Mitteilung" in problems(make_issue())[0]
    assert "Vergangenheit" in problems(make_issue(make_road(), date=day(-1)))[0]
    incomplete = make_notice(applicant="")
    assert "vorgeschrieben" in problems(make_issue(incomplete))[0]
    used = make_road(title="Schon gedruckt")
    publish(make_issue(used))
    assert "anderen Ausgabe" in problems(make_issue(used))[0]


@pytest.mark.django_db(transaction=True)
def test_two_people_never_get_the_same_number():
    issues = [make_issue(make_road(title=f"Sperrung {i}")) for i in range(4)]

    def work(issue):
        try:
            publish(issue)
        finally:
            connection.close()

    threads = [threading.Thread(target=work, args=(i,)) for i in issues]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(Issue.objects.values_list("number", flat=True)) == [1, 2, 3, 4]


def test_seal_is_valid_and_detects_changes(certificate):
    from pyhanko.pdf_utils.reader import PdfFileReader
    from pyhanko.sign.validation import validate_pdf_signature
    from pyhanko_certvalidator import ValidationContext

    document = publish(make_issue(make_road())).documents.get()
    assert document.signed_by == "Gemeinde Testwil"

    def status(content):
        signature = PdfFileReader(io.BytesIO(content)).embedded_signatures[0]
        roots = [signature.signer_cert]
        return validate_pdf_signature(signature, ValidationContext(trust_roots=roots, allow_fetching=False))

    content = bytes(document.content)
    good = status(content)
    assert good.intact and good.valid and good.coverage.name == "ENTIRE_FILE"
    at = content.index(b"stream") + 40
    assert not status(content[:at] + bytes([content[at] ^ 1]) + content[at + 1 :]).intact


def test_broken_certificate_stops_publishing(tmp_path, settings):
    settings.SEAL_FILE, settings.SEAL_PASSWORD = str(tmp_path / "missing.p12"), ""
    pdf._signer.cache_clear()
    issue = make_issue(make_road())
    with pytest.raises((OSError, ValueError)):
        publish(issue)
    issue.refresh_from_db()
    assert issue.published_at is None


def test_pdf_loads_nothing_from_outside(monkeypatch):
    import socket

    monkeypatch.setattr(socket, "create_connection", lambda *a, **k: pytest.fail("network"))
    Notice.objects.all().delete()
    notice = make_road()
    # Past the sanitiser on purpose.
    body = '<img src="file:///etc/passwd"><img src="http://127.0.0.1/x"><p>Text</p>'
    Notice.objects.filter(pk=notice.pk).update(body=body)
    from weasyprint.urls import FatalURLFetchingError

    with pytest.raises(FatalURLFetchingError, match="Blocked"):
        preview(make_issue(Notice.objects.get(pk=notice.pk)))


def test_check_recognises_our_files_only(client):
    document = publish(make_issue(make_road())).documents.get()
    url = reverse("issue_check")
    ours = SimpleUploadedFile("a.pdf", bytes(document.content))
    assert "unverändert" in client.post(url, {"datei": ours}).content.decode()
    changed = SimpleUploadedFile("a.pdf", bytes(document.content) + b" ")
    assert "kennen wir nicht" in client.post(url, {"datei": changed}).content.decode()
    assert "Wählen Sie" in client.post(url).content.decode()


def _client(*codenames):
    user = User.objects.create_user(f"u{User.objects.count()}", password="x", is_staff=True)
    user.user_permissions.set(Permission.objects.filter(codename__in=codenames))
    client = Client()
    client.force_login(user)
    return client


def test_only_the_right_people_publish():
    issue = make_issue(make_notice())
    url = reverse("admin:publications_issue_publish_issue", args=[issue.pk])
    zip_url = reverse("admin:publications_issue_zip", args=[issue.pk])
    preview_url = reverse("admin:publications_issue_pdf", args=[issue.pk])
    editor = _client("view_issue", "change_issue", "change_notice")
    assert editor.post(url, {"_form_submitted": "on"}).status_code == 403
    assert editor.get(preview_url).content[:5] == b"%PDF-"
    assert _client("view_notice").get(preview_url).status_code == 403
    head = _client("view_issue", "change_issue", "change_notice", "publish_notice", "publish_issue")
    assert head.get(url).status_code == 200
    issue.refresh_from_db()
    assert issue.published_at is None
    head.post(url, {"_form_submitted": "on"})
    issue.refresh_from_db()
    assert issue.number == 1
    assert editor.get(zip_url).status_code == 403
    archive = zipfile.ZipFile(io.BytesIO(head.get(zip_url).content))
    assert len(archive.namelist()) == 3
    issue.refresh_from_db()
    assert issue.archived_at
    change = reverse("admin:publications_issue_change", args=[issue.pk])
    assert head.post(change, {"date": day(3).isoformat()}).status_code == 403
    assert head.get(preview_url).status_code == 404


def test_draft_is_marked():
    assert "ENTWURF" in text(preview(make_issue(make_road())))


def test_demo_has_issues(demo, client):
    page = client.get("/mitteilungen/ausgaben/").content.decode()
    assert page.count("Ausgabe ") >= 2


def test_check_refuses_large_files_unread_and_has_a_limit(client, monkeypatch):
    from apps.publications import views

    class Unread:
        def read(self, *args):
            raise AssertionError("The body was read")

        readline = read

    url = reverse("issue_check")
    facts = {"CONTENT_TYPE": "multipart/form-data; boundary=x", "HTTP_COOKIE": f"csrftoken={'a' * 32}"}
    strict = Client(enforce_csrf_checks=True)
    answer = strict.generic("POST", url, CONTENT_LENGTH=str(16 * 1024 * 1024), **{**facts, "wsgi.input": Unread()})
    assert answer.status_code == 413 and "zu gross" in answer.content.decode()
    assert strict.post(url, {}).status_code == 403
    monkeypatch.setattr(views, "CHECKS_PER_HOUR", 1)
    cache.clear()
    assert [client.post(url).status_code for _ in range(2)] == [200, 429]
