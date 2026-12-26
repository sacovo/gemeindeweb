import gzip
import io
import json
import tarfile

import pytest
from django.core.exceptions import ValidationError
from django.core.management import CommandError, call_command
from django.urls import reverse

from apps.core.models import SiteConfig
from apps.view3d import data
from apps.view3d.admin import parse_coordinates
from apps.view3d.models import Description, Place

pytestmark = pytest.mark.django_db
SIZE = {"width": 4, "height": 3, "bytes": 3, "sha256": ""}


def dataset(root, version="2027-01-05", number=9999, name="Beispielwil"):
    folder = root / str(number) / version
    folder.mkdir(parents=True)
    (folder / "bild.abc.webp").write_bytes(b"bild")
    (folder / "szene.abc.json.gz").write_bytes(gzip.compress(b'{"a":1}'))
    picture = {"small": {**SIZE, "file": "bild.abc.webp"}, "large": {**SIZE, "file": "bild.abc.webp"}}
    manifest = {
        "format": 1,
        "bfs": number,
        "name": name,
        "version": version,
        "description": "Ein Dorf am Bach.",
        "metres_per_pixel": 2.0,
        "facts": {"area": 12.5, "low": 380, "high": 12400, "rises": "Osten", "buildings": 4838},
        "places": [{"name": "Dorfplatz", "text": "", "east": 2600500, "north": 1200500, "distance": 600}],
        "bbox": [2600000, 1200000, 2601000, 1201000],
        "scene": {**SIZE, "file": "szene.abc.json"},
        "load": 1_355_000,
        "start": {"azimuth": 90},
        "stills": [{"direction": d, "azimuth": a, **picture} for d, a in (("sueden", 0), ("osten", 90))],
        "maps": [{"year": 1864, **picture}, {"year": 1950, **picture}],
        "sources": [{"name": "Luftbild", "state": "2024", "credit": "© swisstopo"}],
        "files": {p.name: {"bytes": 1, "sha256": data.sha256(p)} for p in folder.iterdir()},
    }
    (folder / "manifest.json").write_text(json.dumps(manifest))
    return folder


@pytest.fixture
def root(settings, tmp_path):
    settings.VIEW3D_ROOT = tmp_path / "view3d"
    settings.VIEW3D_ROOT.mkdir()
    SiteConfig.objects.create(name="Musterwil", modules=["view3d"], bfs_number=9999)
    return settings.VIEW3D_ROOT


@pytest.fixture
def installed(root):
    folder = dataset(root)
    data.activate(9999, folder.name)
    return folder


def test_without_data_the_page_says_so_and_nothing_links_to_it(client, root):
    body = client.get("/leben/3d/").content.decode()
    assert "noch nicht vorbereitet" in body and "view3d.js" not in body
    assert "/leben/3d/" not in client.get("/leben/").content.decode()


def test_with_data_the_page_works_through_links_alone(client, installed):
    body = client.get("/leben/3d/").content.decode()
    assert "Beispielwil in 3D" in body and "lädt 1,5 MB" in body and "Blick von Osten" in body
    assert "4838" in body and "12’400 m" in body and "© swisstopo" in body and "Ein Dorf am Bach." in body
    assert "gültig im Jahr 1950" in client.get("/leben/3d/?jahr=1950").content.decode()
    assert "Blick von Süden" in client.get("/leben/3d/?blick=sueden").content.decode()
    assert client.get("/leben/3d/?blick=x&jahr=y").status_code == 200
    assert "three" not in client.get("/leben/").content.decode()
    assert "/leben/3d/" in client.get("/leben/").content.decode()


def test_the_module_can_be_switched_off(client, installed):
    SiteConfig.objects.update(modules=[])
    assert client.get("/leben/3d/").status_code == 404
    assert client.get("/leben/3d/daten/9999/2027-01-05/bild.abc.webp").status_code == 404
    assert "/leben/3d/" not in client.get("/leben/").content.decode()


@pytest.mark.parametrize(
    ("number", "example", "label"),
    [(9999, "", None), (9999, "Hierwil", "Hierwil"), (None, "", "Beispielwil"), (1, "Anderswil", "Beispielwil")],
)
def test_a_foreign_commune_is_always_labelled(client, installed, number, example, label):
    SiteConfig.objects.update(bfs_number=number, example_place=example)
    body = client.get("/leben/3d/").content.decode()
    if label:
        assert f"Echte amtliche Daten der Gemeinde {label} als Beispiel. Musterwil ist erfunden." in body
    else:
        assert "Echte amtliche Daten" not in body


def test_without_a_pointer_the_number_of_the_site_decides(client, root):
    dataset(root)
    assert "Beispielwil in 3D" in client.get("/leben/3d/").content.decode()


def test_files_are_cached_for_good_and_nothing_else_is_served(client, installed):
    address = "/leben/3d/daten/9999/2027-01-05/"
    answer = client.get(address + "bild.abc.webp")
    assert b"".join(answer.streaming_content) == b"bild" and "immutable" in answer["Cache-Control"]
    assert answer["Content-Type"] == "image/webp" and "default-src 'none'" in answer["Content-Security-Policy"]
    packed = client.get(address + "szene.abc.json", headers={"accept-encoding": "gzip"})
    assert packed["Content-Encoding"] == "gzip" and "Accept-Encoding" in packed["Vary"]
    assert client.get(address + "szene.abc.json").content == b'{"a":1}'
    assert client.get(address + "bild.abc.webp", headers={"if-none-match": answer["ETag"]}).status_code == 304
    for name in ("manifest.json", "szene.abc.json.gz2", "..", "fehlt.webp"):
        assert client.get(address + name).status_code == 404


def test_own_places_and_words_replace_the_supplied_ones(client, installed):
    Place.objects.create(name="Schulhaus", east=2600100, north=1200100)
    Description(text="Eigene Worte.").save()
    body = client.get("/leben/3d/").content.decode()
    assert "Schulhaus" in body and "Dorfplatz" not in body and "Eigene Worte." in body


def test_a_clerk_pastes_coordinates(admin_client, installed):
    url = reverse("admin:view3d_place_add")
    form = {"name": "Bahnhof", "text": "", "distance": 600, "azimuth": 0, "position": 0}
    outside = admin_client.post(url, {**form, "coordinates": "2’700’000, 1’200’500"})
    assert "liegt nicht in der Gemeinde Beispielwil" in outside.content.decode()
    assert admin_client.post(url, {**form, "coordinates": "2’600’700, 1’200’500"}).status_code == 302
    assert (Place.objects.get().east, Place.objects.get().north) == (2600700, 1200500)
    assert "Beispielwil" in admin_client.get(reverse("admin:view3d_place_changelist")).content.decode()


def test_coordinates_as_the_federal_map_shows_them():
    assert parse_coordinates("2'665'125.5, 1'167'473.1") == [2665125, 1167473]
    for wrong in ("46.65, 8.28", "1167473, 2665125", "2665125", ""):
        with pytest.raises(ValidationError):
            parse_coordinates(wrong)


def test_an_archive_is_checked_before_it_is_shown(client, root, tmp_path):
    archive, checksum = data.pack(dataset(tmp_path / "anderswo"))
    with pytest.raises(CommandError, match="Prüfsumme"):
        call_command("install_view3d", str(archive), sha256="0" * 64)
    assert data.current() is None
    call_command("install_view3d", str(archive), sha256=checksum)
    assert data.current()["name"] == "Beispielwil" and (root / "9999" / "2027-01-05" / "bild.abc.webp").exists()
    assert not list(root.glob("neu-*"))
    with pytest.raises(CommandError, match="https"):
        call_command("install_view3d", "http://example.org/x.tar.gz", sha256=checksum)


def test_a_damaged_or_hostile_archive_changes_nothing(root, tmp_path):
    folder = dataset(tmp_path / "a")
    (folder / "bild.abc.webp").write_bytes(b"anders")
    archive, checksum = data.pack(folder)
    with pytest.raises(data.DataError, match="beschädigt"):
        data.install(archive, checksum)
    hostile = tmp_path / "b.tar.gz"
    with tarfile.open(hostile, "w:gz") as tar:
        entry = tarfile.TarInfo("../../boese")
        entry.size = 1
        tar.addfile(entry, io.BytesIO(b"x"))
    with pytest.raises(CommandError):
        call_command("install_view3d", str(hostile), sha256=data.sha256(hostile))
    assert data.current() is None and not (tmp_path / "boese").exists()


def test_two_versions_stay_for_visitors_with_an_open_page(root):
    for version in ("2025-01-01", "2026-01-01", "2027-01-01"):
        dataset(root, version)
        data.activate(9999, version)
    assert data.versions(root / "9999") == ["2027-01-01", "2026-01-01"]


def test_the_demo_reset_clears_places(demo):
    Place.objects.create(name="x", east=2600000, north=1200000)
    call_command("load_commune", "demo/musterwil", reset=True, verbosity=0)
    assert not Place.objects.exists()


def test_the_file_format_survives_a_round_trip():
    np = pytest.importorskip("numpy", reason="only in the container that prepares the data")
    from apps.view3d.pipeline import encode

    z = np.array([[400.0, 4270.3, 500], [0, 0, 7000.1]])
    mask = np.array([[False, True, True], [False, False, True]])
    values, inside = encode.decode_heights(encode.heights(z, mask), 2, 3)
    assert (inside == mask).all() and np.allclose(values[1, 2], (7000.1 * 10 % 65536) / 10)
    assert np.allclose(values[0, 1:], [4270.3, 500])
    cube = [[[0, 0, 400], [10, 0, 400], [0, 10, 400]], [[0, 0, 406], [0, 10, 406], [10, 0, 406]]]
    corner, ground, points, index = encode.roof(cube)
    assert ground == 400 and len(points) == 3 and points[:, 2].tolist() == [12, 12, 12] and len(index) == 1
