import json

import pytest
from django.urls import reverse

from apps.core.models import SiteConfig
from apps.pages import embeds
from apps.pages.blocks import clean_blocks, texts_of
from apps.pages.compare import compare
from apps.pages.embeds import PROVIDERS, EmbedError, read
from apps.pages.models import Media

from .test_pages import _media, change_url, form_data, make_image, make_page, staff, text  # noqa: F401

SRF = "9b6da98e-1e11-47e0-8689-cd733bef0dca"
PB = "!1m18!1m12!1m3!1d2723.5!2d7.4474!3d46.948!2m3!1f0!3m3!1m2!1s0x0:0x0!2sDorf%20%22Bern%22!5e0"
VIDEO = "https://www.youtube.com/watch?v=aqz-KE-bpKQ"
MAP = "https://map.geo.admin.ch/#/map?lang=de&center=2660000,1190000&z=1"


def embed(url=VIDEO, uid="embed001", **data):
    values = {"title": "Rundgang", "url": url, "subtitles": "yes", **data}
    return {"id": uid, "type": "embed", "data": values}


def policy(response):
    return dict(part.strip().split(" ", 1) for part in response["Content-Security-Policy"].split(";"))


def allow(*keys):
    SiteConfig.objects.update_or_create(pk=1, defaults={"embed_providers": list(keys)})


# Reading what was pasted


@pytest.mark.parametrize(
    ("pasted", "link", "src"),
    [
        (VIDEO + "&list=PL1&t=1m5s", VIDEO + "&t=65s", "/embed/aqz-KE-bpKQ?rel=0&start=65"),
        ("youtu.be/aqz-KE-bpKQ?si=track", VIDEO, "https://www.youtube-nocookie.com/embed/aqz-KE-bpKQ?rel=0"),
        ("http://m.youtube.com/shorts/aqz-KE-bpKQ", VIDEO, "/embed/aqz-KE-bpKQ?rel=0"),
        ("https://vimeo.com/76979871", "https://vimeo.com/76979871", "https://player.vimeo.com/video/76979871?dnt=1"),
        (
            "https://player.vimeo.com/video/76979871?h=8272103f6e&dnt=0",
            "https://vimeo.com/76979871/8272103f6e",
            "https://player.vimeo.com/video/76979871?h=8272103f6e&dnt=1",
        ),
        (
            f"https://www.srf.ch/play/tv/einstein/video/heute?urn=urn:srf:video:{SRF}",
            f"https://www.srf.ch/play/tv/redirect/detail/{SRF}",
            f"https://www.srf.ch/play/embed?urn=urn:srf:video:{SRF}",
        ),
        (MAP + "&bogus=1", MAP, "https://map.geo.admin.ch/#/embed?lang=de&center=2660000,1190000&z=1"),
        (
            "https://www.openstreetmap.org/?mlat=46.948&mlon=7.447#map=15/46.948/7.447",
            "https://www.openstreetmap.org/?mlat=46.94800&mlon=7.44700#map=15/46.94800/7.44700",
            "&layer=mapnik&marker=46.94800,7.44700",
        ),
        (f"https://www.google.com/maps/embed?pb={PB}", None, "https://www.google.com/maps/embed?pb=!1m18"),
    ],
)
def test_known_links_become_an_address_for_the_frame(pasted, link, src):
    found = read(pasted)
    assert found.link == link or link is None
    assert src in found.src and found.src.startswith(f"{found.provider.source}/")
    assert read(found.link) == found  # What is stored is read again on every page.


def test_only_the_address_is_taken_from_an_embed_code():
    code = (
        "<script>alert(1)</script><iframe onload='alert(2)' style='x' width=9 "
        'src="https://www.youtube.com/embed/aqz-KE-bpKQ?autoplay=1&amp;start=9"></iframe><script src="//evil.example">'
    )
    assert read(code).link == VIDEO + "&t=9s"
    for bad in (
        "<script src='https://www.youtube.com/watch?v=aqz-KE-bpKQ'></script>",
        "<iframe srcdoc='<script>alert(1)</script>'></iframe>",
        "<iframe src='javascript:alert(1)'></iframe>",
        "<iframe src='https://evil.example/embed/aqz-KE-bpKQ'></iframe>",
    ):
        with pytest.raises(EmbedError):
            read(bad)


@pytest.mark.parametrize(
    "hostile",
    [
        "",
        "javascript:alert(1)//www.youtube.com/watch?v=aqz-KE-bpKQ",
        "data:text/html,<iframe>",
        "ftp://www.youtube.com/watch?v=aqz-KE-bpKQ",
        "https://evil.example/watch?v=aqz-KE-bpKQ",
        "https://www.youtube.com.evil.example/watch?v=aqz-KE-bpKQ",
        "https://evil-youtube.com/watch?v=aqz-KE-bpKQ",
        "https://www.youtube.com@evil.example/watch?v=aqz-KE-bpKQ",
        "https://evil.example@www.youtube.com/watch?v=aqz-KE-bpKQ",
        "https://www.youtube.com:8443/watch?v=aqz-KE-bpKQ",
        "https://www.youtube.com./watch?v=aqz-KE-bpKQ",
        "https://www.yоutube.com/watch?v=aqz-KE-bpKQ",  # Cyrillic o
        "https://www.xn--yutube-wqf.com/watch?v=aqz-KE-bpKQ",
        "https://www.youtube%2Ecom/watch?v=aqz-KE-bpKQ",
        "https://www.youtube.com%2f@evil.example/watch?v=aqz-KE-bpKQ",
        "https://www.youtube.com\\@evil.example/watch?v=aqz-KE-bpKQ",
        "https://www.youtube.com/\nwatch?v=aqz-KE-bpKQ",
        "https://www.youtube.com/watch?v=aqz-KE-bpK%22",
        "https://www.youtube.com/watch?v=%22onload%3Dx",
        "https://www.youtube.com/embed/videoseries?list=PL123",
        "https://www.youtube.com/redirect?q=https://evil.example",
        "https://vimeo.com/76979871/../../evil",
        "https://www.srf.ch/news/schweiz",
        "https://www.srf.ch/play/embed?urn=urn:srf:video:x%26evil",
        "https://map.geo.admin.ch/api/evil#/map?z=1/../..#",
        "https://map.geo.admin.ch/#/map?layers=WMS%7Chttps://evil.example%7Cx",
        "https://map.geo.admin.ch/#/map?layers=KML%7Chttps://public.geo.admin.ch.evil.example/api/kml/files/a",
        "https://map.geo.admin.ch/?E=2600000&N=1200000",
        "https://www.openstreetmap.org/#map=15/nan/7",
        "https://www.openstreetmap.org/#map=15/99/7",
        "https://www.openstreetmap.org/user/evil",
        "https://www.google.com/maps/@46.9,7.4,15z",
        "https://www.google.com/url?q=https://evil.example",
        "https://www.google.com/maps/embed?pb=!1sBern",
        "https://s.geo.admin.ch/abc123",
        "https://www.youtube.com/watch?v=aqz-KE-bpKQ&x=" + "a" * 9000,
    ],
)
def test_hostile_and_useless_links_are_refused(hostile):
    with pytest.raises(EmbedError):
        read(hostile)


def test_a_drawing_loses_the_key_that_lets_others_change_it():
    link = MAP + "&layers=ch.astra.wanderland,,0.5;KML%7Chttps://public.geo.admin.ch/api/kml/files/abc_1@adminId=geheim"
    found = read(link)
    assert "geheim" not in found.link + found.src and "adminId" not in found.src
    assert "ch.astra.wanderland,,0.5;KML%7Chttps://public.geo.admin.ch/api/kml/files/abc_1" in found.src


# The block

pytestmark = pytest.mark.django_db


def test_editor_stores_the_link_and_never_the_code(admin_client, client):
    page = make_page(publish=False, blocks=[])
    code = (
        '<iframe src="https://www.youtube.com/embed/aqz-KE-bpKQ" onload="alert(1)"></iframe><script>alert(2)</script>'
    )
    assert admin_client.post(change_url(page), form_data(page, [embed(code)])).status_code == 302
    page.refresh_from_db()
    assert page.blocks[0]["data"]["url"] == VIDEO
    page.publish(None, "no")
    shown = client.get(page.path).content.decode()
    assert "alert(" not in shown and "onload" not in shown and "style=" not in shown


def test_clerk_must_say_whether_a_video_has_subtitles(admin_client, client):
    page = make_page(publish=False, blocks=[])
    response = admin_client.post(change_url(page), form_data(page, [embed(subtitles="")]))
    assert "ob das Video Untertitel hat" in response.content.decode()
    assert clean_blocks([embed(MAP, subtitles="no")])[0]["data"]["subtitles"] == ""
    hint = "Dieses Video hat keine Untertitel."
    assert hint in client.get(make_page("Ohne", blocks=[embed(subtitles="no")]).path).content.decode()
    assert hint not in client.get(make_page("Mit", blocks=[embed()]).path).content.decode()


def test_nothing_foreign_is_loaded_before_the_click(client):
    image = make_image()
    page = make_page(blocks=[embed(image=image.pk, text="Fünf Minuten.")])
    response = client.get(page.path)
    shown = response.content.decode()
    outside, inside = shown.split("<template>")
    frame, rest = inside.split("</template>")
    assert "youtube-nocookie" in frame and "youtube-nocookie" not in outside + rest
    assert 'referrerpolicy="strict-origin"' in frame and "sandbox=" in frame and 'title="Rundgang (YouTube)"' in frame
    assert "allow-top-navigation" not in frame and "allow-forms" not in frame
    assert "preconnect" not in shown and "dns-prefetch" not in shown and response["X-DNS-Prefetch-Control"] == "off"
    assert "YouTube (Google, USA) Ihre IP-Adresse" in outside and f'href="{VIDEO}"' in outside
    assert image.token in outside and "Fünf Minuten." in outside and "pages/embed.js" in outside


# Content Security Policy


def test_frames_are_allowed_per_page_and_provider(client):
    plain, both = make_page("Ohne"), make_page("Beide", blocks=[embed(), embed(uid="embed002"), embed(MAP, "karte001")])
    before = policy(client.get(plain.path))
    after = policy(client.get(both.path))
    assert "frame-src" not in before and before["default-src"] == "'none'"
    assert after.pop("frame-src") == "https://map.geo.admin.ch https://www.youtube-nocookie.com"
    assert after == before == policy(client.get("/datenschutz/"))
    assert "pages/embed.js" not in client.get(plain.path).content.decode()


def test_only_published_content_opens_the_policy(client):
    page = make_page(blocks=[text()])
    page.blocks = [embed()]
    page.save()
    assert "frame-src" not in policy(client.get(page.path))
    old = page.versions.get(number=1)
    preview = staff("view_page").get(f"/vorschau/entwurf/{page.pk}/")
    assert policy(preview)["frame-src"] == "https://www.youtube-nocookie.com"
    assert policy(preview)["frame-ancestors"] == "'self'"
    earlier = staff("view_page").get(f"/vorschau/entwurf/{page.pk}/?version={old.pk}")
    assert "frame-src" not in policy(earlier)
    page.publish(None, "no")
    main = lambda r: r.content.decode().split("<main")[1]  # noqa: E731
    public = client.get(page.path)
    assert main(public) == main(preview) and policy(public)["frame-src"] == policy(preview)["frame-src"]


# Settings and privacy page


def test_switched_off_provider_leaves_only_the_link(client, admin_client):
    page = make_page(blocks=[embed()])
    allow("vimeo")
    response = client.get(page.path)
    shown = response.content.decode()
    assert "frame-src" not in policy(response) and "<iframe" not in shown and "embed.js" not in shown
    assert "Rundgang" in shown and f'href="{VIDEO}"' in shown and "IP-Adresse" not in shown
    assert "YouTube" not in client.get("/datenschutz/").content.decode()
    # The rest of the page can still be edited, but the clerk is told.
    page.refresh_from_db()
    response = admin_client.post(change_url(page), form_data(page, title="Neu"), follow=True)
    body = response.content.decode()
    assert "Entwurf gespeichert" in body and "YouTube ist ausgeschaltet" in body
    allow("youtube")
    assert "frame-src" in policy(client.get(page.path))


def test_defaults_and_choice_of_providers(admin_client, commune):
    assert set(SiteConfig.load().embed_providers) == set(PROVIDERS) - {"googlemaps"}
    body = admin_client.get(reverse("admin:core_siteconfig_change", args=[1])).content.decode()
    assert body.count('name="embed_providers"') == len(PROVIDERS)


def test_privacy_page_names_what_is_public(client):
    url = "/datenschutz/"
    assert "bindet nichts von anderen Anbietern ein" in client.get(url).content.decode()
    draft = make_page(publish=False, blocks=[embed("https://vimeo.com/76979871")])
    page = make_page("Karte", blocks=[embed(MAP)])
    shown = client.get(url).content.decode()
    assert "map.geo.admin.ch" in shown and "Vimeo" not in shown and "bindet nichts" not in shown
    draft.publish(None, "no")
    page.withdraw()
    shown = client.get(url).content.decode()
    assert "Vimeo" in shown and "map.geo.admin.ch" not in shown


def test_comparison_and_search_use_words(client):
    old = make_page(blocks=[embed(subtitles="no")]).content
    new = json.loads(json.dumps(old))
    new["blocks"][0]["data"].update(subtitles="yes", url=MAP)
    labels = {d["label"]: str(d["text"]) for c in compare(old, new) for d in c["details"]}
    assert "<ins>Ja</ins>" in labels["Nur bei Videos: Hat es Untertitel?"]
    assert "map.geo.admin.ch" in labels["Adresse oder Einbettungscode"]
    assert "youtube" not in str(texts_of(old)).lower()


def test_tampered_content_is_hidden(client):
    page = make_page(publish=False, blocks=[embed()])
    page.blocks[0]["data"]["url"] = "javascript:alert(1)"
    page.save()
    shown = staff("view_page").get(f"/vorschau/entwurf/{page.pk}/")
    assert "javascript:" not in shown.content.decode() and "frame-src" not in policy(shown)


def test_deleted_picture_leaves_a_working_block(client):
    image = make_image()
    page = make_page(blocks=[embed(image=image.pk)])
    Media.objects.filter(pk=image.pk).delete()
    shown = client.get(page.path)
    assert shown.status_code == 200 and "data-toggle" in shown.content.decode()


def test_demo_has_a_real_map(client, demo):
    shown = client.get("/seiten/zu-fuss-unterwegs/")
    assert policy(shown)["frame-src"] == embeds.PROVIDERS["geoadmin"].source
    assert "Musterwil ist erfunden" in shown.content.decode()
