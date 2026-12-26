import io
import json
from datetime import timedelta
from pathlib import Path

import pytest
from django.contrib.admin.models import LogEntry
from django.contrib.auth.models import Permission, User
from django.core.exceptions import ValidationError
from django.core.files.storage import default_storage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.db.models import ProtectedError
from django.test import Client
from django.utils import timezone
from PIL import Image

from apps.core.models import Erasure, LegacyRedirect
from apps.core.tasks import erase_personal_data
from apps.pages import files, views
from apps.pages.blocks import BLOCKS, as_post, clean_blocks, clean_html, render_list
from apps.pages.compare import compare
from apps.pages.models import Media, Page, PageVersion
from apps.pages.usage import pages_with_gone_files, usage_of
from apps.politics.models import Business, BusinessDocument
from apps.search.engine import index_object, search
from apps.search.models import SearchEntry
from apps.services.models import Topic

pytestmark = pytest.mark.django_db
PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"


@pytest.fixture(autouse=True)
def _media(settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path


def day(offset):
    return timezone.localdate() + timedelta(days=offset)


def picture_file(size=(1200, 800), fmt="JPEG", **save):
    out = io.BytesIO()
    Image.new("RGB", size, "#1d5c4a").save(out, fmt, **save)
    return SimpleUploadedFile("bild.jpg", out.getvalue(), "image/jpeg")


def make_image(**kwargs):
    media = Media(**{"title": "Bild", "alt": "Ein Bild", "personal_data": "no", **kwargs})
    media.store(picture_file())
    media.full_clean(exclude=["bytes"])
    media.save()
    return media


def text(body="Hallo", title="", uid="text0001"):
    return {"id": uid, "type": "text", "data": {"title": title, "body": f"<p>{body}</p>"}}


def image_block(media, uid="bild0001"):
    items = [{"id": "item0001", "image": media.pk, "caption": "Legende"}]
    return {"id": uid, "type": "gallery", "data": {"title": "Bilder", "items": items}}


def make_page(title="Seite", publish=True, **kwargs):
    answer = {k: kwargs.pop(k) for k in ("personal_data", "delete_on", "public_from", "public_until") if k in kwargs}
    page = Page(title=title, **{"blocks": [text()], **kwargs})
    page.save()
    if publish:
        page.publish(None, **{"personal_data": "no", **answer})
    return page


def staff(*codenames):
    user = User.objects.create_user(f"user{User.objects.count()}", is_staff=True)
    user.user_permissions.set(Permission.objects.filter(content_type__app_label="pages", codename__in=codenames))
    client = Client()
    client.force_login(user)
    return client


EDITOR = ("view_page", "change_page", "add_page", "view_media", "add_media", "change_media")


def form_data(page, blocks=None, **kwargs):
    post = as_post(page.blocks if blocks is None else blocks)
    data = {key: post.getlist(key) for key in post}
    values = {"title": page.title, "summary": "", "menu_title": "", "department": "", "keywords": "", "reviewed_on": ""}
    return {**data, **values, "revision": page.revision, **kwargs}


def change_url(page, step="change"):
    return f"/admin/pages/page/{page.pk}/{step}/"


# Tree and addresses


def test_addresses_follow_the_tree_and_stop_at_three_levels():
    one = make_page("Über uns")
    two = make_page("Geschichte", parent=one)
    three = make_page("Mühle", parent=two)
    assert three.path == "/seiten/ueber-uns/geschichte/muehle/" and three.level == 3
    assert make_page("Geschichte", parent=one).slug == "geschichte-2"
    with pytest.raises(ValidationError):
        Page().check_place(three, "vier")
    with pytest.raises(ValidationError):
        one.check_place(two, "kreis")
    other = make_page("Andere")
    with pytest.raises(ValidationError):  # Its own two levels would not fit any more.
        one.check_place(other, "ueber-uns")


def test_moving_keeps_every_old_address_working(client):
    one, other = make_page("Eins"), make_page("Zwei", section="verwaltung")
    child = make_page("Kind", parent=one)
    one.move(None, "leben", "neu")
    one.move(other, "", "ganz-neu")
    child.refresh_from_db()
    assert child.path == "/seiten/zwei/ganz-neu/kind/" and child.section == "verwaltung"
    for old in ("/seiten/eins/kind/", "/seiten/neu/kind/"):
        response = client.get(old)
        assert response.status_code == 301 and response["Location"] == child.path
    one.refresh_from_db()
    one.move(None, "leben", "eins")
    assert client.get("/seiten/eins/").status_code == 200
    assert client.get("/seiten/neu/")["Location"] == "/seiten/eins/"
    assert not LegacyRedirect.objects.filter(old_path="/seiten/eins").exists()


def test_breadcrumb_and_section_pages_show_only_what_is_public(client, commune):
    parent = make_page("Bauprojekte", section="verwaltung", menu_title="Projekte")
    make_page("Geheimer Entwurf", publish=False, section="verwaltung")
    child = make_page("Schulhaus", parent=parent)
    page = client.get(child.path).content.decode()
    assert '<a href="/verwaltung/">Verwaltung</a>' in page and f'<a href="{parent.path}">Projekte</a>' in page
    assert 'href="/verwaltung/" aria-current="true"' in page
    overview = client.get("/verwaltung/").content.decode()
    assert "Projekte" in overview and "Geheim" not in overview and "Schulhaus" not in overview
    assert "Projekte" not in client.get("/leben/").content.decode()
    parent.withdraw()
    assert parent.path + '"' not in client.get(child.path).content.decode()


# Draft, publication and dates


def test_saving_never_changes_the_public_page(client, admin_client):
    page = make_page("Alt", blocks=[text("Erste Fassung")])
    page.refresh_from_db()
    data = form_data(page, [text("Zweite Fassung")], title="Neu", _continue="1")
    assert admin_client.post(change_url(page), data).status_code == 302
    shown = client.get(page.path).content.decode()
    assert "Erste Fassung" in shown and "Alt" in shown and "Zweite" not in shown and "Neu" not in shown
    page.refresh_from_db()
    assert page.has_changes
    page.publish(None, "no")
    assert "Zweite Fassung" in client.get(page.path).content.decode()


def test_dates_count_in_the_query_and_match_the_state(client):
    cases = {
        "oeffentlich": make_page("Jetzt", public_until=day(0)),
        "geplant": make_page("Bald", public_from=day(2)),
        "entwurf": make_page("Entwurf", publish=False),
        "zurueckgezogen": make_page("Weg"),
        "abgelaufen": make_page("Vorbei", public_until=day(3)),
    }
    cases["zurueckgezogen"].withdraw()
    PageVersion.objects.filter(page=cases["abgelaufen"])._raw_delete("default")
    PageVersion.objects.create(
        page=cases["abgelaufen"],
        number=1,
        content=cases["abgelaufen"].content,
        public_from=day(-9),
        public_until=day(-1),
        personal_data="no",
    )
    public = set(Page.objects.public().values_list("pk", flat=True))
    for state, page in cases.items():
        page = Page.objects.get(pk=page.pk)
        assert page.state == state
        assert (page.pk in public) == (state == "oeffentlich") == bool(page.live_version()), state
        assert client.get(page.path).status_code == (200 if state == "oeffentlich" else 404)


def test_planned_change_leaves_the_current_version_up(client):
    page = make_page(blocks=[text("Heute")])
    page.blocks = [text("Morgen")]
    page.publish(None, "no", public_from=day(1))
    assert "Heute" in client.get(page.path).content.decode()
    assert Page.objects.public(day(1)).get().live_id == page.versions.get(number=2).pk
    page.withdraw()
    page.publish(None, "no", public_from=day(1))
    # After withdrawing, older versions stay away until the new one starts.
    assert client.get(page.path).status_code == 404


def test_who_may_publish_withdraw_move_and_delete():
    page = make_page()
    editor, publisher, reader = staff(*EDITOR), staff(*EDITOR, "publish_page", "delete_page"), staff("view_page")
    remover = staff(*EDITOR, "delete_page")
    for step in ("veroeffentlichen", "zurueckziehen", "adresse"):
        assert editor.get(change_url(page, step)).status_code == 403, step
        assert editor.post(change_url(page, step), {"revision": 0, "personal_data": "no"}).status_code == 403
        assert publisher.get(change_url(page, step)).status_code == 200, step
    assert Page.objects.public().exists()
    assert reader.post(change_url(page), form_data(page)).status_code == 403
    assert remover.post(change_url(page, "delete"), {"post": "yes"}).status_code == 403
    assert publisher.post(change_url(page, "delete"), {"post": "yes"}).status_code == 403  # still public
    assert publisher.post(change_url(page, "zurueckziehen")).status_code == 302
    assert publisher.post(change_url(page, "delete"), {"post": "yes"}).status_code == 302
    assert not Page.objects.exists()
    draft = make_page(publish=False)
    assert editor.get(change_url(draft, "adresse")).status_code == 200


def test_publishing_asks_about_personal_data_every_time(admin_client):
    page = make_page(publish=False)
    url = change_url(page, "veroeffentlichen")
    assert not admin_client.get(url).context["form"]["personal_data"].value()
    data = {"revision": page.revision}
    assert "Bitte beantworten Sie diese Frage" in admin_client.post(url, data).content.decode()
    assert "Wann sollen" in admin_client.post(url, {**data, "personal_data": "yes"}).content.decode()
    assert not PageVersion.objects.exists()
    assert admin_client.post(url, {**data, "personal_data": "no"}).status_code == 302
    assert Page.objects.public().exists()
    assert not admin_client.get(url).context["form"]["personal_data"].value()
    # What was published is what was looked at.
    Page.objects.update(revision=9)
    admin_client.post(url, {**data, "personal_data": "no"})
    assert PageVersion.objects.count() == 1


def test_second_person_loses_nothing(admin_client):
    page = make_page(publish=False)
    first, second = form_data(page, [text("Von Anna")]), form_data(page, [text("Von Beat")], title="Beats Titel")
    assert admin_client.post(change_url(page), first).status_code == 302
    response = admin_client.post(change_url(page), second)
    body = response.content.decode()
    assert response.status_code == 200 and "inzwischen geändert" in body
    assert "Von Beat" in body and "Beats Titel" in body and "<del>Anna</del>" in body
    page.refresh_from_db()
    assert "Anna" in page.blocks[0]["data"]["body"]
    assert admin_client.post(change_url(page), {**second, "overwrite": "on"}).status_code == 302
    page.refresh_from_db()
    kept = page.versions.get(number=None)
    assert "Beat" in page.blocks[0]["data"]["body"] and "Anna" in str(kept.content)
    page.restore(kept, None)
    assert "Anna" in page.blocks[0]["data"]["body"] and page.versions.filter(number=None).count() == 2


# Versions


def test_versions_never_change_and_come_back_as_a_draft(client, admin_user):
    page = make_page(blocks=[text("Eins")])
    page.blocks = [text("Zwei")]
    page.publish(admin_user, "no")
    first, second = page.versions.get(number=1), page.versions.get(number=2)
    assert second.author_name == "admin" and second.created_at
    first.content = {}
    with pytest.raises(TypeError):
        first.save()
    with pytest.raises(TypeError):
        PageVersion.objects.update(content={})
    page.restore(page.versions.get(number=1), admin_user)
    assert "Eins" in page.blocks[0]["data"]["body"]
    assert "Zwei" in client.get(page.path).content.decode()


def test_comparison_uses_plain_words():
    steps = {
        "id": "step0001",
        "type": "steps",
        "data": {"title": "Ablauf", "items": [{"id": "aaaa", "title": "Anrufen"}]},
    }
    old = make_page(publish=False, blocks=[text("Das Büro ist offen."), steps, text("Weg", uid="weg00001")]).content
    new = json.loads(json.dumps(old))
    new["title"] = "Neuer Titel"
    new["blocks"][0]["data"]["body"] = "<p>Das Büro ist <strong>zu</strong>.</p>"
    new["blocks"][1]["data"]["items"].append({"id": "bbbb", "title": "Vorbeikommen"})
    new["blocks"] = [new["blocks"][1], new["blocks"][0], text("<script>alert(1)</script>Dazu", uid="neu00001")]
    changes = compare(old, new)
    assert [c["kind"] for c in changes] == ["changed", "changed", "changed", "added", "removed", "moved"]
    words = str([(c["label"], c["details"]) for c in changes])
    assert "<del>offen.</del> <ins>zu.</ins>" in words and "Schritt neu" in words and "Text «Weg»" in words
    assert "<script" not in words
    assert compare(old, old) == []


# Previews


def test_draft_is_only_for_staff_or_a_valid_link(client, monkeypatch):
    page = make_page(publish=False, blocks=[text("Noch geheim")])
    url = f"/vorschau/entwurf/{page.pk}/"
    assert client.get(url).status_code == 302
    assert staff().get(url).status_code == 403
    response = staff("view_page").get(url)
    assert "Noch geheim" in response.content.decode() and response["X-Frame-Options"] == "SAMEORIGIN"
    assert "frame-ancestors 'self'" in response["Content-Security-Policy"] and "no-store" in response["Cache-Control"]
    link = f"/vorschau/{views.share_token(page)}/"
    response = client.get(link)
    assert "Noch geheim" in response.content.decode() and "Entwurf, noch nicht öffentlich" in response.content.decode()
    assert response["Referrer-Policy"] == "no-referrer" and "noindex" in response["X-Robots-Tag"]
    assert "frame-ancestors 'none'" in response["Content-Security-Policy"]
    assert client.get(link[:-3] + "xy/").status_code == 404
    monkeypatch.setattr(views, "SHARE_SECONDS", -1)
    response = client.get(link)
    assert response.status_code == 410 and "geheim" not in response.content.decode()


def test_preview_and_public_page_are_the_same(client):
    page = make_page("Gleich", blocks=[text("Inhalt", title="Titel")])
    main = lambda r: r.content.decode().split("<main")[1]  # noqa: E731
    assert main(staff("view_page").get(f"/vorschau/entwurf/{page.pk}/")) == main(client.get(page.path))


# Blocks and the editor


def test_every_block_can_be_edited_saved_and_shown(admin_client, client, commune):
    """A new block needs one example here. Editor, checks, versions, comparison and search follow from its form fields.

    An app may bring its own blocks and imports them in AppConfig.ready(). Their template gets the data, `level` for
    headings and the request.
    """
    image, topic = make_image(), Topic.objects.first()
    pdf = Media(title="Plan", personal_data="no")
    pdf.store(SimpleUploadedFile("x.pdf", PDF))
    pdf.save()
    department = topic.department or __import__("apps.directory.models", fromlist=["x"]).Department.objects.first()
    item = lambda **data: [{"id": "item0001", **data}]  # noqa: E731
    contents = {
        "text": {"body": "<p>Absatz</p>"},
        "image_text": {"image": image.pk, "body": "<p>Daneben</p>", "side": "right"},
        "gallery": {"items": item(image=image.pk, caption="Legende")},
        "facts": {"items": item(term="Kosten", value="20 Franken")},
        "steps": {"items": item(title="Anrufen", text="Zuerst anrufen", url="/entsorgung/", link_label="Abfuhr")},
        "notice": {"title": "Achtung", "text": "Glatteis", "tone": "warning"},
        "questions": {"items": item(question="Wann?", answer="Um acht.\n\nOder später: +41 00 000 00 01")},
        "links": {"items": item(kind="file", label="Der Plan", file=pdf.pk)},
        "contact": {"department": department.pk},
        "list": {"title": "Termine", "source": "events", "count": "3"},
        "embed": {"title": "Karte", "url": "https://map.geo.admin.ch/#/map?z=1"},
        "timeline": {"items": item(when="Mai 2027", title="Start", state="current")},
    }
    assert set(contents) == set(BLOCKS)
    blocks = [{"id": f"block{i:03}", "type": k, "data": v} for i, (k, v) in enumerate(contents.items())]
    page = make_page(publish=False, blocks=[])
    assert admin_client.post(change_url(page), form_data(page, blocks)).status_code == 302
    page.refresh_from_db()
    assert [b["type"] for b in page.blocks] == list(contents)
    assert admin_client.get(change_url(page)).status_code == 200
    page.publish(None, "no")
    shown = client.get(page.path).content.decode()
    for words in (
        "Absatz",
        "Daneben",
        "Legende",
        "20 Franken",
        "Anrufen",
        "Glatteis",
        "Wann?",
        "Der Plan",
        "Läuft jetzt",
    ):
        assert words in shown, words
    assert (
        'href="tel:+41000000001"' in shown
        and f'src="{image.url_for("960.webp")}"' in shown
        and 'alt="Ein Bild"' in shown
    )
    assert "style=" not in shown and "onclick" not in shown


def test_order_is_the_order_of_the_form_and_empty_lines_disappear(admin_client):
    page = make_page(publish=False)
    facts = {"id": "facts001", "type": "facts", "data": {"items": [{"id": "aaaa", "term": "A", "value": "1"}]}}
    data = form_data(page, [facts, text()])
    data["b-facts001-item"] = ["leer", "aaaa"]
    data["b-facts001-i-leer-term"] = ""
    admin_client.post(change_url(page), data)
    page.refresh_from_db()
    assert [b["type"] for b in page.blocks] == ["facts", "text"] and len(page.blocks[0]["data"]["items"]) == 1


def test_errors_keep_the_input_and_open_the_block(admin_client):
    page = make_page(publish=False)
    broken = {
        "id": "links001",
        "type": "links",
        "data": {"items": [{"id": "aaaa", "kind": "url", "label": "Ziel", "url": "kein link"}]},
    }
    response = admin_client.post(change_url(page), form_data(page, [broken]))
    body = response.content.decode()
    assert response.status_code == 200 and "Das ist keine Adresse" in body and 'value="kein link"' in body
    assert "has-error" in body
    page.refresh_from_db()
    assert page.blocks[0]["type"] == "text"


def test_headings_follow_the_page_not_the_editor():
    items = [{"id": "aaaa", "title": "Punkt"}]
    steps = lambda uid, title="": {"id": uid, "type": "steps", "data": {"title": title, "items": items}}  # noqa: E731
    levels = [b["level"] for b in render_list(clean_blocks([steps("eins"), steps("zwei", "Titel"), steps("drei")]))]
    assert levels == [2, 3, 3]
    assert clean_html("<h1>Gross</h1><h3>Klein</h3>") == "<p>Gross</p><p>Klein</p>"


@pytest.mark.parametrize(
    ("dirty", "clean"),
    [
        ('<p onclick="x()">Hallo<script>alert(1)</script></p>', "<p>Hallo</p>"),
        ('<a href="javascript:alert(1)">Klick</a>', "<p><a>Klick</a></p>"),
        ("<div>Eins<br><br>Zwei<br></div>", "<p>Eins</p><p>Zwei</p>"),
        ("<ul><li><b>Fett</b></li></ul>", "<ul><li><strong>Fett</strong></li></ul>"),
        ("Nur Text", "<p>Nur Text</p>"),
    ],
)
def test_rich_text_is_cleaned_on_every_way_in(dirty, clean):
    page = make_page(publish=False, blocks=[{"id": "text0001", "type": "text", "data": {"title": "", "body": dirty}}])
    page.refresh_from_db()
    assert clean_html(dirty) == clean == page.blocks[0]["data"]["body"] == clean_html(clean)


# Library


def test_images_lose_hidden_data_and_get_small_copies(client):
    exif = Image.Exif()
    exif[0x0110], exif[274] = "Kamera", 6
    exif.get_ifd(0x8825)[1] = "N"
    media = Media(title="Foto", alt="x", personal_data="no")
    media.store(picture_file((2400, 1200), exif=exif))
    media.save()
    assert media.sizes == [[480, 960], [960, 1920], [1200, 2400]]  # turned upright
    for name in media.file_names():
        response = client.get(media.url_for(name))
        data = b"".join(response.streaming_content)
        image = Image.open(io.BytesIO(data))
        assert image.format == "WEBP" and not image.getexif() and b"Kamera" not in data and b"EXIF" not in data
        assert response["Content-Type"] == "image/webp" and response["X-Content-Type-Options"] == "nosniff"
        assert "sandbox" in response["Content-Security-Policy"]


@pytest.mark.parametrize(
    "content",
    [
        b"<svg xmlns='http://www.w3.org/2000/svg'/>",
        b"<html>%PDF-</html>",
        b"GIF89a",
        b"\xff\xd8\xff kaputt",
        b"%PDF-1.4 abgeschnitten",
        b"",
    ],
)
def test_content_decides_not_the_name(admin_client, content):
    data = {
        "title": "x",
        "alt": "x",
        "personal_data": "no",
        "upload": SimpleUploadedFile("harmlos.jpg", content, "image/jpeg"),
    }
    assert admin_client.post("/admin/pages/media/hochladen/", data).status_code == 422
    assert not Media.objects.exists()


def test_huge_images_are_refused_before_decoding(monkeypatch):
    monkeypatch.setattr(files, "MAX_PIXELS", 100)
    with pytest.raises(ValidationError, match="Bildpunkte"):
        files.resized(picture_file())


def test_upload_needs_all_answers(admin_client):
    url = "/admin/pages/media/hochladen/"
    data = lambda **more: {"title": "Foto", "upload": picture_file(), **more}  # noqa: E731
    body = admin_client.post(url, data()).content.decode()
    assert "Beschreiben Sie das Bild" in body and "selected>Nein" not in body
    assert "Bitte beantworten Sie diese Frage" in admin_client.post(url, data(alt="x")).content.decode()
    assert "Wann sollen" in admin_client.post(url, data(alt="x", personal_data="yes")).content.decode()
    assert not Media.objects.exists() and not default_storage.listdir("")[0]
    assert admin_client.post(url, data(is_decorative="on", personal_data="no")).status_code == 200
    assert Media.objects.get().alt == ""
    assert staff("change_page", "view_media").post(url, data(alt="x", personal_data="no")).status_code == 403


def test_files_in_use_cannot_be_deleted(admin_client):
    media = make_image()
    page = make_page(blocks=[image_block(media)])
    assert [u["note"] for u in usage_of(media)] == ["Entwurf und öffentlich"]
    with pytest.raises(ProtectedError):
        media.delete()
    assert admin_client.post(f"/admin/pages/media/{media.pk}/delete/", {"post": "yes"}).status_code == 403
    page.blocks = [text()]
    page.save()
    assert [u["note"] for u in usage_of(media)] == ["öffentlich"]
    page.publish(None, "no")
    path = media.path(media.file_names()[0])
    assert default_storage.exists(path)
    media.delete()
    assert not default_storage.exists(path)


def test_file_addresses_reveal_nothing_else(client):
    media = make_image()
    for name in ("481.webp", "../secret", "datei.pdf"):
        assert client.get(f"/dateien/{media.token}/{name}").status_code == 404
    assert client.get("/dateien/0123456789/480.webp").status_code == 404


# Personal data


def test_a_page_takes_over_the_answer_of_its_files(admin_client, client):
    media = make_image(personal_data="yes", delete_on=day(5))
    page = make_page("Fest", publish=False, blocks=[text(), image_block(media)])
    response = admin_client.post(change_url(page), form_data(page, personal_data="no"))
    assert "enthält Personendaten. Darum gilt das auch" in response.content.decode()
    form = admin_client.get(change_url(page, "veroeffentlichen")).context["form"]
    assert form["personal_data"].value() == "yes" and form["delete_on"].value() == day(5)
    page.publish(None, "no")
    assert page.personal_data == "yes" and page.delete_on == day(5)
    # A later date is possible, because the file goes on its own.
    page.publish(None, "yes", delete_on=day(50))
    assert "<img" in client.get(page.path).content.decode()
    Media.objects.update(delete_on=day(0))
    shown = client.get(page.path)
    assert shown.status_code == 200 and "<img" not in shown.content.decode() and "Legende" not in shown.content.decode()


def test_expired_file_is_gone_without_worker_and_erased_by_it(admin_client, client):
    media = make_image(title="Rosa Ruchti", personal_data="yes", delete_on=day(3))
    paths = [media.path(n) for n in media.file_names()]
    page = make_page("Fest", blocks=[text(), image_block(media)], personal_data="yes", delete_on=day(50))
    assert "no-store" in client.get(media.url)["Cache-Control"]
    Media.objects.update(delete_on=day(0))
    assert client.get(media.url).status_code == 404 and default_storage.exists(paths[0])
    with pytest.raises(ValidationError):
        page.publish(None, "yes", delete_on=day(50))
    assert erase_personal_data() == 1
    assert not any(default_storage.exists(p) for p in paths) and not Media.objects.exists()
    assert "<img" not in client.get(page.path).content.decode()
    assert [g["page"] for g in pages_with_gone_files()] == [page]
    for url in ("/admin/pages/media/", "/admin/pages/page/", change_url(page)):
        body = admin_client.get(url).content.decode()
        assert "gelöscht" in body.lower() and "Ruchti" not in body, url


def test_failed_file_deletion_is_tried_again(monkeypatch):
    make_image(personal_data="yes", delete_on=day(1))
    Media.objects.update(delete_on=day(0))

    def broken(name):
        raise OSError

    with monkeypatch.context() as m:
        m.setattr(default_storage, "delete", broken)
        assert erase_personal_data() == 0
    assert Media.objects.exists() and erase_personal_data() == 1


def test_erasing_a_page_leaves_nothing_behind(admin_client, client):
    parent = make_page("Rosa Ruchti", personal_data="yes", delete_on=day(3), blocks=[text("Rosa Ruchti")])
    child = make_page("Programm", parent=parent)
    parent.blocks = [text("Rosa Ruchti feiert")]
    parent.publish(None, "yes", delete_on=day(3))
    parent.keep_draft(None)
    admin_client.post(change_url(parent), form_data(parent, title="Rosa Ruchti, 100"))
    parent.refresh_from_db()
    parent.move(None, "leben", "frau-ruchti")
    link = f"/vorschau/{views.share_token(parent)}/"
    index_object(Page, parent.pk)
    assert (
        client.get(link).status_code == 200 and LegacyRedirect.objects.filter(old_path__contains="ruchti").count() == 2
    )
    Page.objects.filter(pk=parent.pk).update(delete_on=day(0))
    assert client.get("/seiten/frau-ruchti/").status_code == 404 and client.get(link).status_code == 404
    assert admin_client.get(change_url(parent, "vorschau")).status_code == 404
    assert erase_personal_data() == 1
    child.refresh_from_db()
    assert child.path == "/seiten/programm/" and client.get(child.path).status_code == 200
    assert client.get(link).status_code == 404 and PageVersion.objects.filter(page_id=parent.pk).count() == 0
    left = [
        *LegacyRedirect.objects.values(),
        *SearchEntry.objects.values(),
        *LogEntry.objects.values(),
        *Erasure.objects.values(),
    ]
    left += [*Page.objects.values(), *PageVersion.objects.values()]
    assert "ruchti" not in str(left).lower()


def test_old_version_with_personal_data_does_not_come_back(client):
    page = make_page("Rosa Ruchti", personal_data="yes", delete_on=day(3), blocks=[text("Rosa Ruchti")])
    page.title, page.blocks = "Jubiläum", [text("Ein schönes Fest")]
    page.publish(None, "no")
    first = page.versions.get(number=1)
    page.restore(first, None)
    assert "Rosa" in str(page.blocks) and page.restored_from == first
    models_update = PageVersion.objects.filter(pk=first.pk)
    super(type(models_update), models_update).update(delete_on=day(0))
    page = Page.objects.get(pk=page.pk)
    with pytest.raises(ValidationError):
        page.restore(page.versions.get(number=1), None)
    assert erase_personal_data() == 1
    page = Page.objects.get(pk=page.pk)
    # The copy in the draft went as well, and the public page was not touched.
    assert "Rosa" not in str(page.content) and page.versions.filter(number=1).count() == 0
    assert "Ein schönes Fest" in client.get(page.path).content.decode()


def test_erased_live_version_is_not_replaced_by_an_older_one(client):
    page = make_page(blocks=[text("Ganz alt")])
    page.blocks = [text("Rosa Ruchti")]
    page.publish(None, "yes", delete_on=day(3))
    versions = PageVersion.objects.filter(number=2)
    super(type(versions), versions).update(delete_on=day(0))
    Page.objects.update(personal_data="no", delete_on=None)
    assert client.get(page.path).status_code == 404
    erase_personal_data()
    assert client.get(page.path).status_code == 404 and Page.objects.get().state == "zurueckgezogen"


def test_draft_may_stay_unanswered_and_shows_up_in_the_overview(admin_client):
    page = make_page("Offen", publish=False)
    assert admin_client.post(change_url(page), form_data(page, personal_data="")).status_code == 302
    assert "/admin/pages/page/?personendaten=offen" in admin_client.get("/admin/").content.decode()


def test_council_document_from_the_library(client, admin_client):
    business = Business.objects.create(number="7", title="Einteilung", kind="Antrag", date=day(0), personal_data="no")
    pdf = Media(title="Namensliste", personal_data="yes", delete_on=day(4))
    pdf.store(SimpleUploadedFile("liste.pdf", PDF))
    pdf.save()
    document = BusinessDocument(business=business, title="Liste", file=pdf, personal_data="no")
    document.full_clean()
    document.save()
    assert document.personal_data == "yes" and document.delete_on == day(4)
    assert pdf.url in client.get(business.get_absolute_url()).content.decode()
    response = client.get(pdf.url)
    assert response["Content-Type"] == "application/pdf" and response["X-Content-Type-Options"] == "nosniff"
    with pytest.raises(ProtectedError):
        pdf.delete()
    with pytest.raises(ValidationError):
        BusinessDocument(business=business, title="Leer", personal_data="no").full_clean()
    link = BusinessDocument.objects.create(
        business=business, title="Bericht", url="https://example.org/a", personal_data="no"
    )
    # A shorter date in the library counts at once, although the document still says otherwise.
    Media.objects.update(delete_on=day(0))
    page = client.get(business.get_absolute_url()).content.decode()
    assert "Liste" not in page and link.title in page and client.get(pdf.url).status_code == 404
    assert admin_client.get(f"/admin/politics/business/{business.pk}/change/").status_code == 200


# Search and demo


def test_search_finds_the_public_version_only():
    page = make_page("Sanierung Turnhalle", keywords="Baustelle", blocks=[text("Wärmepumpe")])
    index_object(Page, page.pk)
    page.blocks = [text("Fernwärme")]
    page.save()
    index_object(Page, page.pk)
    assert search("baustelle")[0].url == page.path and search("wärmepumpe") and not search("fernwärme")
    page.withdraw()
    index_object(Page, page.pk)
    assert not search("baustelle")
    page.publish(None, "yes", delete_on=day(9), public_until=day(20))
    index_object(Page, page.pk)
    assert SearchEntry.objects.get(model="pages.page").visible_until == day(8)


def test_demo_pages_load_twice_and_clean_up_after_themselves(client, demo, settings):
    before = {p.path for p in Page.objects.all()}
    folders = len(default_storage.listdir("")[0])
    for path in before:
        response = client.get(path)
        assert (
            response.status_code == 200
            and "/politik/geschaefte/107/" in client.get("/seiten/mehrzweckhalle/").content.decode()
        )
    call_command("load_commune", "demo/musterwil", verbosity=0)
    assert Media.objects.count() == folders
    call_command("load_commune", "demo/musterwil", reset=True, verbosity=0)
    left = [d for d in Path(settings.MEDIA_ROOT).iterdir() if any(d.iterdir())]
    assert len(left) == folders and {p.path for p in Page.objects.all()} == before
