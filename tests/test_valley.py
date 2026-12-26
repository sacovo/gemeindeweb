import json

import pytest
from django.urls import reverse

from apps.core.models import SiteConfig
from apps.view3d.flights import STOPS, flight

ENTRY = {"file": "blick.webp", "width": 800, "height": 534}
MANIFEST = {
    "format": 1, "bfs": 782, "name": "Guttannen", "version": "2026-12-26", "load": 1_000_000, "start": {},
    "scene": {"file": "szene.json"}, "stills": [{"direction": "osten", "azimuth": 90, "small": ENTRY, "large": ENTRY}],
}  # fmt: skip


@pytest.fixture
def valley(demo, settings, tmp_path):
    def install(number=782):
        settings.VIEW3D_ROOT = tmp_path
        folder = tmp_path / str(number) / "2026-12-26"
        folder.mkdir(parents=True)
        (folder / "manifest.json").write_text(json.dumps({**MANIFEST, "bfs": number}))
        (tmp_path / "current.json").write_text(json.dumps({"bfs": number, "version": "2026-12-26"}))
        return reverse("valley")

    return install


def test_everything_is_in_the_page_without_javascript(client, valley):
    body = client.get(valley()).content.decode()
    for stop in STOPS:
        assert f'data-stop="{stop}"' in body and f'href="#{stop}"' in body
    assert 'name="q"' in body and reverse("services") in body and reverse("parcel") in body


def test_the_real_commune_is_named(client, valley):
    body = client.get(valley()).content.decode()
    assert "amtliche Daten der Gemeinde Guttannen" in body and "Musterwil ist erfunden" in body and "swisstopo" in body


def test_only_with_module_data_and_a_route(client, valley):
    assert client.get(valley(9999)).status_code == 404
    site = SiteConfig.load()
    site.modules = []
    site.save()
    assert client.get(reverse("valley")).status_code == 404


def test_switched_off_modules_leave_no_empty_stop(client, valley):
    url = valley()
    site = SiteConfig.load()
    site.modules = ["view3d"]
    site.save()
    body = client.get(url).content.decode()
    assert 'data-stop="dorf"' in body
    assert "#politik" not in body and "#bauen" not in body and reverse("rooms") not in body


def test_the_route_knows_every_stop_in_order():
    way = flight(782)
    assert [p["stop"] for p in way["path"] if "stop" in p] == list(STOPS)
    waters = [p["water"] for p in way["path"]]
    assert waters == sorted(waters) and waters[-1] <= len(way["water"]) - 1


def test_the_about_page_links_to_it_only_if_it_exists(client, valley):
    url = valley()
    assert f'href="{url}"' in client.get(reverse("about")).content.decode()
    assert f'href="{url}"' not in client.get(reverse("home")).content.decode()
    site = SiteConfig.load()
    site.modules = []
    site.save()
    assert f'href="{url}"' not in client.get(reverse("about")).content.decode()
