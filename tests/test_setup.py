"""What a newcomer runs into while setting up a commune."""

import json
import os
import subprocess
import sys

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from apps.directory.models import Department
from apps.notices.models import Notice


def write(folder, **files):
    files.setdefault("site", {"name": "Quellmatt", "full_name": "Gemeinde Quellmatt"})
    for name, content in files.items():
        (folder / f"{name}.json").write_text(content if isinstance(content, str) else json.dumps(content))
    return folder


SERVICE = {"title": "Holz bestellen", "summary": "Aus dem Wald."}


@pytest.mark.parametrize(
    "files, expected",
    [
        ({"site": "{"}, "site.json: Expecting"),
        ({"site": {"name": "Quellmatt", "accent": "#ffff00"}}, "site.json: Diese Farbe"),
        (
            {"services": [{**SERVICE, "department": "forst"}]},
            "services.json: Abteilung «forst» gibt es nicht. Vorhanden: bauamt",
        ),
        ({"services": [{**SERVICE, "topics": ["wald"]}]}, "services.json: Thema «wald» gibt es nicht"),
        ({"services": [{"summary": "Ohne Titel"}]}, "services.json: Angabe 'title' fehlt"),
        ({"services": [{**SERVICE, "titel": "Tippfehler"}]}, "services.json: "),
        (
            {
                "waste": {
                    "zones": [{"name": "Dorf"}],
                    "types": [{"name": "Kehricht"}],
                    "dates": [{"type": "kehricht", "zone": "drof", "on": ["2027-01-04"]}],
                }
            },
            "waste.json: Zone «drof» gibt es nicht. Vorhanden: dorf",
        ),
    ],
)
def test_mistakes_name_the_file_and_the_word(db, tmp_path, files, expected):
    """A wrong zone used to become a date for the whole commune, without a word."""
    write(tmp_path, departments=[{"name": "Bauamt"}], **files)
    with pytest.raises(CommandError) as error:
        call_command("load_commune", str(tmp_path), verbosity=0)
    assert expected in str(error.value)
    assert not Department.objects.exists()


def test_warns_when_another_commune_is_still_there(db, tmp_path, capsys):
    call_command("load_commune", "tests/commune", verbosity=0)
    capsys.readouterr()
    call_command("load_commune", str(write(tmp_path)))
    assert "--reset" in capsys.readouterr().err
    call_command("load_commune", str(tmp_path), reset=True)
    assert "--reset" not in capsys.readouterr().err


def test_new_accounts_can_log_in(admin_client):
    form = admin_client.get("/admin/auth/user/add/").context["adminform"].form
    assert form["is_staff"].value() is True


def test_drafts_have_no_link_to_the_website(admin_client):
    notice = Notice.objects.create(kind="beschluss", title="Beschluss", contains_personal_data=False)
    assert notice.get_absolute_url() not in admin_client.get(f"/admin/notices/notice/{notice.pk}/change/").text


def settings_with(**env):
    code = "from config import settings; print(settings.DATABASES['default']['PASSWORD'])"
    env = {"PATH": os.environ["PATH"], **env}
    return subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True)


def test_production_refuses_the_example_key():
    result = settings_with(DEBUG="0", SECRET_KEY="change-me")
    assert result.returncode and "SECRET_KEY" in result.stderr


def test_database_password_may_contain_encoded_characters():
    result = settings_with(DEBUG="0", SECRET_KEY="x", DATABASE_URL="postgres://a:p%40ss%2Fw@db/a")
    assert result.stdout.strip() == "p@ss/w"
