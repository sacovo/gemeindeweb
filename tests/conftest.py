import pytest
from django.core.management import call_command


@pytest.fixture(autouse=True)
def _settings(settings):
    settings.CELERY_TASK_ALWAYS_EAGER = True
    settings.SITE_PASSWORD = ""
    settings.ADMIN_REQUIRE_2FA = False
    settings.CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
    from config.celery import app

    app.conf.task_always_eager = True


@pytest.fixture
def commune(db):
    call_command("load_commune", "tests/commune", verbosity=0)


@pytest.fixture
def demo(db):
    call_command("load_commune", "demo/musterwil", reset=True, verbosity=0)
