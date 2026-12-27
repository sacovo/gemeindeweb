import io
import json
import logging
import time
from datetime import timedelta

import pytest
from django.conf import settings
from django.contrib.auth.models import Permission, User
from django.core.management import call_command
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from apps.news.models import Article
from apps.notices.models import Notice
from apps.pii import model, rules
from apps.pii.check import check_file, check_text, plain
from apps.pii.models import Hint
from apps.pii.tasks import scan_public_content
from apps.politics.models import Business, BusinessDocument
from tests.pii.corpus import load, load_independent, measure

PERSON = "Gesuch von Arbenita Krasniqi, 1994, Lindenweg 14, 5999 Musterwil"
INSTALLED = settings.PII_MODEL_DIR
ADD = "admin:news_article_add"


@pytest.fixture(autouse=True)
def no_model(settings, tmp_path):
    settings.PII_MODEL_DIR = tmp_path


@pytest.fixture
def broken_model(monkeypatch):
    """Installed, but the child process answers with nothing."""
    monkeypatch.setattr(model, "installed", lambda: True)


def pdf(*pages):
    """A minimal PDF, one text per page. An empty text is a page like a scan."""
    parts = ["<< /Type /Catalog /Pages 2 0 R >>", "", "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    kids = []
    for text in pages:
        stream = f"BT /F1 12 Tf 50 700 Td ({text}) Tj ET" if text else ""
        parts.append(f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream")
        parts.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents {len(parts)} 0 R "
            "/Resources << /Font << /F1 3 0 R >> >> >>"
        )
        kids.append(f"{len(parts)} 0 R")
    parts[1] = f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {len(kids)} >>"
    out, places = "%PDF-1.4\n", []
    for number, part in enumerate(parts, 1):
        places.append(len(out))
        out += f"{number} 0 obj\n{part}\nendobj\n"
    table = "".join(f"{p:010} 00000 n \n" for p in places)
    end = f"xref\n0 {len(parts) + 1}\n0000000000 65535 f \n{table}"
    out += f"{end}trailer << /Size {len(parts) + 1} /Root 1 0 R >>\nstartxref\n{len(out)}\n%%EOF"
    return io.BytesIO(out.encode("latin-1"))


def found(text):
    return {(f.category, text[f.start : f.end]) for f in rules.find(text)}


# --- Finding ----------------------------------------------------------------------------------------------------


def test_the_rules_keep_what_was_measured():
    documents = list(load())
    assert len(documents) >= 120
    docs = measure(rules.find, documents)["docs"]
    assert docs["private", "strong"] >= docs["private"] - 1
    assert docs["official", "any"] == docs["official"] and docs["official", "strong"] <= 2
    assert docs["none", "strong"] <= 5


def test_the_rules_keep_what_independent_texts_showed():
    result = measure(rules.find, list(load_independent()))
    docs = result["docs"]
    assert docs["private", "strong"] >= docs["private"] - 1
    assert docs["official", "any"] == docs["official"] and docs["official", "strong"] <= 3
    assert docs["none", "strong"] <= 5
    assert result["found"]["name"] >= 0.88 * result["marked"]["name"]


@pytest.mark.parametrize(
    "text",
    [
        "Kommission\n- Vreni Fankhauser (Präsidium)\n- Rolf Tschudi",
        "Ressort | Vorsteherin\nBildung | Nicole Brändli\nTiefbau | Rui Carvalho",
        "Luca Bernasconi          Corinne Jaquier\nGemeindepräsident        Gemeindeschreiberin",
        "Anwesend: Rosa Kälin (Vorsitz), Nora Rochat, Beat Shala",
        "Auskunft: Simone Rüegg, Bestattungsamt, Telefon 081 555 12 45",
        "AUSKUNFT: BRUNNENMEISTER URS ZWAHLEN, TEL 033 555 17 09",
    ],
)
def test_people_in_office_are_recognised_by_what_stands_around(text):
    assert check_text(text).level == "officials"


@pytest.mark.parametrize(
    "text",
    [
        "Anwesend: Bauverwalter Reto Hofer, Einsprecher Besnik Krasniqi",
        "Gemeindepräsident Kurt Abegglen begrüsst. Frage von Verena Abegglen zum Steuerfuss.",
        "Name | Jahrgang | Funktion\nNino Hasler | 2012 | Läufer",
        "- Gemeinderätin Sonja Hofer informiert über das Budget und den Steuerfuss der Gemeinde\n"
        "- Peter Marti fragt nach den Kosten der neuen Strassenbeleuchtung im Quartier Rebhalde",
        "wer hat ihn gesehen? bitte melden bei hans-ruedi käch, mattenweg 9, danke für die hilfe",
        "Bewilligt wurde das Gesuch von R. von Rotz, Kirchgässli 3.",
    ],
)
def test_private_people_are_not_taken_for_officials(text):
    assert check_text(text).level == "warning"


def test_numbers_need_a_valid_checksum():
    assert found("AHV 756.4821.0937.62") == {("ahv", "756.4821.0937.62")}
    assert not found("AHV 756.4821.0937.61")
    assert found("Konto CH27 0076 1000 1234 5678 9") and not found("Konto CH28 0076 1000 1234 5678 9")


def test_positions_point_into_the_original_text():
    text = "Es kandidiert Ange-\nlika Wittwer, geb. 3.4.1980."
    assert found(text) == {("name", "Ange-\nlika Wittwer"), ("birth", "3.4.1980")}
    assert ("name", "Jürg Müller") in found("Anmeldung: Jürg Müller")


@pytest.mark.parametrize(
    "text",
    ["Aa " * 60_000, "a-" * 90_000, "Anna " * 40_000, "1." * 90_000, "Gemeinderat " * 15_000, "A. " * 60_000]
    + ["07" * 90_000, " " * 180_000, "Am Am 1 " * 20_000, "x@" * 90_000, "x." * 90_000, "\n-" * 90_000]
    + ["- Anna Keller\n" * 15_000, "Anna Keller\tJg\n" * 12_000, "Anna Keller  Beat Moser\nPräsident  Rat\n" * 5_000]
    + ["Frau von der " * 14_000, "anna keller " * 15_000, "Keller, A. " * 16_000, "Anwesend: Anna Keller, " * 8_000],
)
def test_no_text_keeps_the_rules_busy(text):
    start = time.monotonic()
    check_text(text)
    assert time.monotonic() - start < 6


def test_rich_text_keeps_table_cells_apart():
    assert plain("<table><tr><td>Anna</td><td>Keller</td></tr></table>").split() == ["Anna", "Keller"]
    assert plain("K&auml;the") == "Käthe"


def test_nothing_found_is_not_an_all_clear():
    message = check_text("Der Werkhof ist am Montag geschlossen.").message
    assert "nichts gefunden" in message.lower() and "ersetzt Ihren Blick nicht" in message


def test_rules_answer_when_the_model_does_not(broken_model):
    check = check_text(PERSON, seconds=1)
    assert check.level == "warning" and check.model_failed and not check.with_model
    assert "nur mit festen Regeln" in check.message.replace("Nur", "nur")


@pytest.mark.skipif(not model.installed(), reason="needs PII_MODEL=1")
def test_the_model_finds_names_no_list_knows(settings):
    settings.PII_MODEL_DIR = INSTALLED
    assert not model.verify()
    check = check_text("Gestern half Xhuljeta Qëndrimi-Zvrk in der Bibliothek.", seconds=20)
    assert check.with_model and "Xhuljeta" in "".join(check.text[f.start : f.end] for f in check.findings)
    late = check_text("Gestern half jemand in der Bibliothek.", seconds=0.01)
    assert late.model_failed


# --- Files ------------------------------------------------------------------------------------------------------


def test_pdf_with_and_without_text():
    assert check_file(pdf(PERSON)).level == "warning"
    scan = check_file(pdf(""))
    assert scan.level == "unread" and "konnte nicht geprüft werden" in scan.message
    assert "nichts gefunden" not in scan.message.lower()
    part = check_file(pdf(PERSON, ""))
    assert part.level == "warning" and "1 von 2 Seiten" in part.message


@pytest.mark.parametrize("content", [b"%PDF-1.7 broken", b"%PDF-" + b"[" * 200_000, b"\0\1\2", b"PK\3\4\0"])
def test_broken_files_are_unread_and_never_raise(content):
    check = check_file(io.BytesIO(content))
    assert check.level == "unread" and "nicht geprüft werden" in check.message


def test_huge_and_slow_files_stop(settings, monkeypatch):
    monkeypatch.setattr("apps.pii.check.MAX_BYTES", 100)
    assert "zu gross" in check_file(pdf(PERSON)).message
    monkeypatch.undo()
    settings.PII_PDF_SECONDS = 0.001
    assert "zu lange" in check_file(pdf(PERSON)).message


# --- Form -------------------------------------------------------------------------------------------------------


def data(**kwargs):
    return {"title": "Neu", "published_on": "2026-01-05", "body": f"<p>{PERSON}</p>", "personal_data": "no", **kwargs}


def hidden(response):
    return {"_pii_seen": [w["token"] for w in response.context["pii_warnings"]], "_pii_flagged": [""]}


@pytest.mark.django_db
def test_no_comes_back_once_and_nothing_is_lost(admin_client):
    page = admin_client.post(reverse(ADD), data(title="Mein Titel", _continue="1"))
    html = page.content.decode()
    assert page.status_code == 200 and not Article.objects.exists()
    assert "Mein Titel" in html and "Lindenweg 14" in html and "Arbenita Krasniqi</mark>" in html
    assert "1 Name" in html and "1 Adresse" in html and 'name="_continue" value="1"' in html
    seen = hidden(page)
    # Another text needs another look.
    other = data(body="<p>Beat Zbinden, Telefon 079 555 01 02</p>", **seen, _pii_answer="no")
    assert admin_client.post(reverse(ADD), other).status_code == 200
    assert admin_client.post(reverse(ADD), data(title="Mein Titel", **seen, _pii_answer="no")).status_code == 302
    assert Article.objects.get().personal_data == "no"
    hint = Hint.objects.get()
    assert not hint.is_open and hint.confirmed_counts["name"] == 1


@pytest.mark.django_db
def test_changing_the_answer_asks_for_the_date(admin_client):
    page = admin_client.post(reverse(ADD), data())
    page = admin_client.post(reverse(ADD), data(**hidden(page), _pii_answer="yes"))
    assert "Wann sollen" in page.content.decode() and not page.context.get("pii_warnings")
    assert page.context["adminform"].form["personal_data"].value() == "yes"
    assert not Article.objects.exists()


@pytest.mark.django_db
def test_yes_and_harmless_texts_stay_quiet(admin_client):
    tomorrow = (timezone.localdate() + timedelta(days=9)).isoformat()
    assert admin_client.post(reverse(ADD), data(personal_data="yes", delete_on=tomorrow)).status_code == 302
    page = admin_client.post(reverse(ADD), data(body="<p>Der Werkhof ist geschlossen.</p>"), follow=True)
    assert "ersetzt Ihren Blick nicht" in page.content.decode()
    assert not Hint.objects.exists()


@pytest.mark.django_db
def test_people_in_office_get_a_softer_question(admin_client):
    page = admin_client.post(reverse(ADD), data(body="<p>Gemeindeammann Thomas Hirt eröffnet das Fest.</p>"))
    html = page.content.decode()
    assert "Vermutlich nur Personen in amtlicher Funktion" in html and "Sind das Personendaten?" not in html


@pytest.mark.django_db
def test_a_confirmed_text_is_not_questioned_again(admin_client):
    article = Article.objects.create(title="Neu", body=f"<p>{PERSON}</p>", personal_data="no")
    url = reverse("admin:news_article_change", args=[article.pk])
    longer = f"<p>{PERSON}</p><p>Der Schalter ist zu.</p>"
    assert admin_client.post(url, data(body=longer)).status_code == 302
    page = admin_client.post(url, data(body=longer + "<p>Auch Beat Zbinden wohnt dort.</p>"))
    assert page.status_code == 200 and "Beat Zbinden</mark>" in page.content.decode()


@pytest.mark.django_db
def test_marks_escape_what_was_typed(admin_client):
    page = admin_client.post(reverse(ADD), data(body="", title="<script>x</script> Anna Keller"))
    assert "<script>x</script> " not in page.content.decode()


@pytest.mark.django_db
def test_documents_of_a_business_are_checked_too(admin_client):
    form = {"number": "9", "title": "Kredit", "kind": "Antrag", "date": "2026-01-05", "personal_data": "no"}
    inline = {"documents-TOTAL_FORMS": "1", "documents-INITIAL_FORMS": "0", "documents-0-url": "https://example.org/a"}
    form |= inline | {"documents-0-title": "Gesuch Anna Keller", "documents-0-personal_data": "no"}
    page = admin_client.post(reverse("admin:politics_business_add"), form)
    assert [w["prefix"] for w in page.context["pii_warnings"]] == ["documents-0"]
    seen = {"_pii_seen": [page.context["pii_warnings"][0]["token"]]}
    assert admin_client.post(reverse("admin:politics_business_add"), form | seen).status_code == 302
    assert BusinessDocument.objects.get().personal_data == "no"


# --- Existing content -------------------------------------------------------------------------------------------


@pytest.mark.django_db
def test_scan_lists_unclear_content_and_stores_no_names(capsys):
    unanswered = Article.objects.create(title="Gesuch Anna Keller")
    Article.objects.create(title="Gesuch Reto Zurbrügg", personal_data="no")
    Article.objects.create(title="Werkhof geschlossen", personal_data="no")
    Article.objects.create(title="Gemeindeammann Thomas Hirt", personal_data="no")
    clear = {"personal_data": "yes", "delete_on": timezone.localdate() + timedelta(days=5)}
    Article.objects.create(title="Beat Zbinden", **clear)
    Notice.objects.create(kind="andere", title="Lea Moser", contains_personal_data=False, is_published=True)
    call_command("pii_scan")
    output = capsys.readouterr().out
    assert Hint.objects.open().count() == 3 and "3 zum Nachsehen" in output
    assert "Keller" not in output and "Keller" not in json.dumps(list(Hint.objects.values()), default=str)
    unanswered.delete()
    assert scan_public_content() == 2
    assert Hint.objects.count() == 2


@pytest.mark.django_db
def test_scan_logs_no_text(monkeypatch, caplog):
    Article.objects.create(title="Gesuch Anna Keller")

    def broken(*args, **kwargs):
        raise RuntimeError("Anna Keller")

    monkeypatch.setattr("apps.pii.tasks.check_text", broken)
    with caplog.at_level(logging.DEBUG):
        assert scan_public_content() == 0
    assert "RuntimeError" in caplog.text and "Keller" not in caplog.text


@pytest.mark.django_db
def test_a_broken_model_does_not_stop_the_scan(broken_model):
    Article.objects.create(title="Gesuch Anna Keller")
    assert scan_public_content() == 1


@pytest.mark.django_db
def test_only_editors_of_the_content_see_the_number_and_the_list(admin_client):
    Article.objects.create(title="Gesuch Anna Keller")
    Business.objects.create(number="1", title="Einteilung", kind="A", date="2026-01-05")
    scan_public_content()
    listing, start = reverse("admin:pii_hint_changelist"), reverse("admin:index")
    assert "wahrscheinlich Personendaten" in admin_client.get(start).content.decode()
    assert "Gesuch Anna Keller" in admin_client.get(listing).content.decode()
    for name, allowed in (("view_article", False), ("change_business", False), ("change_article", True)):
        user = User.objects.create_user(name, is_staff=True)
        user.user_permissions.add(Permission.objects.get(codename=name))
        client = Client()
        client.force_login(user)
        assert ("wahrscheinlich Personendaten" in client.get(start).content.decode()) is allowed
        assert ("Gesuch Anna Keller" in client.get(listing).content.decode()) is allowed
    url = reverse(ADD).replace("add", f"{Article.objects.get().pk}/change")
    # Saving "Nein" from the list asks, even though the text did not change.
    page = admin_client.post(url, data(title="Gesuch Anna Keller", body=""))
    assert page.context["pii_warnings"]
    admin_client.post(url, data(title="Gesuch Anna Keller", body="", **hidden(page)))
    assert not Hint.objects.open().exists()
    assert scan_public_content() == 0


@pytest.mark.django_db
def test_marking_as_seen_keeps_the_answer(admin_client):
    article = Article.objects.create(title="Gesuch Anna Keller")
    scan_public_content()
    form = {"action": "mark_seen", "_selected_action": [Hint.objects.get().pk]}
    admin_client.post(reverse("admin:pii_hint_changelist"), form)
    article.refresh_from_db()
    assert article.personal_data == "" and scan_public_content() == 0
    Article.objects.update(title="Gesuch Anna Keller und Beat Zbinden")
    assert scan_public_content() == 1
