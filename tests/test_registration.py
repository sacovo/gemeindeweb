"""What the apps say about themselves in their AppConfig, see apps/core/registration.py."""

from types import SimpleNamespace

import pytest
from django.apps import apps
from django.core.exceptions import ImproperlyConfigured
from django.utils.module_loading import import_string

from apps.core import registration
from config.celery import app as celery


def test_the_schedule_of_every_app_reaches_celery():
    schedule = celery.conf.beat_schedule
    assert {"erase-personal-data", "erase-attachments", "expire-notices", "forms-delete"} <= schedule.keys()
    for entry in schedule.values():
        assert import_string(entry["task"]).name == entry["task"]


def test_two_apps_cannot_use_the_same_name_in_the_schedule(monkeypatch):
    monkeypatch.setattr(apps.get_app_config("news"), "beat_schedule", {"expire-notices": {}}, raising=False)
    with pytest.raises(ImproperlyConfigured, match="expire-notices"):
        apps.get_app_config("core").ready()


def test_content_is_loaded_after_what_it_needs(monkeypatch):
    names = [config.label for config, _ in registration.in_loading_order()]
    assert names.index("precheck") < names.index("permits") and names[0] == "core"
    one, two = (SimpleNamespace(name=n, load_after=[m]) for n, m in (("a", "b"), ("b", "a")))
    monkeypatch.setattr(registration, "declared", lambda name: [(one, ""), (two, "")])
    with pytest.raises(ValueError, match="circle"):
        registration.in_loading_order()
