import json
from pathlib import Path

import pytest
from django.core.management import call_command
from django.test import Client
from django.utils import timezone

from apps.core.management.commands.load_commune import to_date
from apps.core.models import SiteConfig
from apps.news.models import Article
from apps.politics.models import Session
from apps.search.engine import indexed_models
from apps.services.models import Service

pytestmark = pytest.mark.django_db


def test_reset_removes_changes_and_keeps_addresses(demo):
    addresses = {str(o): o.get_absolute_url() for m in indexed_models() for o in m.objects.all()}
    Article.objects.create(title="Unfug")
    Service.objects.all().delete()
    SiteConfig.objects.update(name="Unfug")
    call_command("load_commune", "demo/musterwil", reset=True, verbosity=0)
    assert {str(o): o.get_absolute_url() for m in indexed_models() for o in m.objects.all()} == addresses
    assert SiteConfig.load().name == "Musterwil" and SiteConfig.load().building_department


def test_relative_dates():
    today = timezone.localdate()
    assert (to_date(3) - today).days == 3
    saturday = to_date("6 sa")
    assert saturday.weekday() == 5 and 6 <= (saturday - today).days <= 12


def test_sessions_and_business_are_linked(demo):
    assert Session.objects.upcoming().last().business.count() == 0
    assert Session.objects.filter(business__number="107").count() == 1


def test_placeholder_links_stay_in_the_demo(client, demo):
    page = client.get("/dienstleistungen/betreibungsauszug/").content.decode()
    assert 'href="/prototyp/#ende"' in page and 'href="https://example.org' not in page
    assert 'id="ende"' in client.get("/prototyp/").content.decode()


def test_demo_content_is_complete_and_leads_nowhere_real(demo):
    assert not Service.objects.filter(department=None).exists()
    assert not Service.objects.filter(topics=None).exists()
    for path in Path("demo/musterwil").glob("*.json"):
        text = path.read_text()
        json.loads(text)
        assert "http" not in text.replace("https://example.org/", ""), path


def test_public_demo_runs_without_admin(settings):
    """A fresh process, because addresses are read once at start."""
    import os
    import subprocess
    import sys

    code = "import django; django.setup(); from django.urls import resolve; resolve('/admin/')"
    env = {**os.environ, "DJANGO_SETTINGS_MODULE": "config.settings", "ADMIN_ENABLED": "0"}
    result = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, check=False)
    assert "Resolver404" in result.stderr


def test_no_trackers_or_foreign_hosts(demo):
    page = Client().get("/").content.decode()
    assert "src=" in page and 'src="http' not in page
