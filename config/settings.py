import os
from pathlib import Path
from urllib.parse import urlparse

from celery.schedules import crontab
from django.core.exceptions import ImproperlyConfigured
from django.urls import reverse_lazy

BASE_DIR = Path(__file__).resolve().parent.parent
DEBUG = os.environ.get("DEBUG", "0") == "1"
SECRET_KEY = os.environ.get("SECRET_KEY") or ("dev-only" if DEBUG else "")
if not SECRET_KEY:
    raise ImproperlyConfigured("Set SECRET_KEY, or DEBUG=1 for local development.")
ALLOWED_HOSTS = os.environ.get("ALLOWED_HOSTS", "localhost,127.0.0.1").split(",")
CSRF_TRUSTED_ORIGINS = [o for o in os.environ.get("CSRF_TRUSTED_ORIGINS", "").split(",") if o]
SITE_PASSWORD = os.environ.get("SITE_PASSWORD", "")

INSTALLED_APPS = [
    "unfold",
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.postgres",
    "unfold.contrib.forms",
    "django_htmx",
    "apps.core",
    "apps.directory",
    "apps.services",
    "apps.waste",
    "apps.politics",
    "apps.notices",
    "apps.news",
    "apps.search",
]
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "apps.core.middleware.SitePasswordMiddleware",
    "apps.core.middleware.PublicHeadersMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "django_htmx.middleware.HtmxMiddleware",
    "apps.core.middleware.LegacyRedirectMiddleware",
]
ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"
TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "apps.core.context.site",
            ]
        },
    }
]

_db = urlparse(os.environ.get("DATABASE_URL", "postgres://gemeinde:gemeinde@localhost:5432/gemeinde"))
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": _db.path.lstrip("/"),
        "USER": _db.username,
        "PASSWORD": _db.password,
        "HOST": _db.hostname,
        "PORT": _db.port or 5432,
        "CONN_MAX_AGE": 60,
    }
}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": f"django.contrib.auth.password_validation.{n}"}
    for n in ("UserAttributeSimilarityValidator", "MinimumLengthValidator", "CommonPasswordValidator")
]

REDIS_URL = os.environ.get("REDIS_URL", "redis://localhost:6379/0")
CACHES = {"default": {"BACKEND": "django.core.cache.backends.redis.RedisCache", "LOCATION": REDIS_URL}}
CELERY_BROKER_URL = REDIS_URL
CELERY_TASK_IGNORE_RESULT = True
CELERY_TIMEZONE = "Europe/Zurich"
CELERY_BEAT_SCHEDULE = {
    "expire-notices": {"task": "apps.notices.tasks.purge_expired", "schedule": crontab(minute=5, hour=0)},
    "waste-dates": {"task": "apps.waste.tasks.extend_calendars", "schedule": crontab(minute=0, hour=3, day_of_week=1)},
    "rebuild-search": {"task": "apps.search.tasks.rebuild", "schedule": crontab(minute=30, hour=3)},
}

LANGUAGE_CODE = "de-ch"
TIME_ZONE = "Europe/Zurich"
USE_I18N = True
USE_TZ = True

STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STATICFILES_DIRS = [BASE_DIR / "static"]
if not DEBUG:
    STORAGES = {
        "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
        "staticfiles": {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"},
    }
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SESSION_COOKIE_SECURE = CSRF_COOKIE_SECURE = True
SECURE_REFERRER_POLICY = "strict-origin-when-cross-origin"


def _item(title, icon, name):
    return {"title": title, "icon": icon, "link": reverse_lazy(f"admin:{name}_changelist")}


UNFOLD = {
    "SITE_TITLE": "Gemeindeweb",
    "SITE_HEADER": "Gemeindeweb",
    "SITE_SYMBOL": "account_balance",
    "SHOW_VIEW_ON_SITE": True,
    "SIDEBAR": {
        "show_search": True,
        "navigation": [
            {
                "title": "Inhalte",
                "items": [
                    _item("Dienstleistungen", "task_alt", "services_service"),
                    _item("Themen", "category", "services_topic"),
                    _item("Neuigkeiten", "newspaper", "news_article"),
                    _item("Veranstaltungen", "event", "news_event"),
                    _item("Abteilungen", "groups", "directory_department"),
                ],
            },
            {
                "title": "Amtliches",
                "items": [
                    _item("Amtliche Mitteilungen", "gavel", "notices_notice"),
                    _item("Sitzungen", "event_seat", "politics_session"),
                    _item("Geschäfte", "folder_open", "politics_business"),
                ],
            },
            {
                "title": "Entsorgung",
                "items": [
                    _item("Abfallarten", "delete", "waste_wastetype"),
                    _item("Sammelpläne", "calendar_month", "waste_schedule"),
                    _item("Sammeltage", "today", "waste_collectiondate"),
                    _item("Zonen", "map", "waste_zone"),
                ],
            },
            {
                "title": "Einstellungen",
                "items": [
                    _item("Gemeinde", "settings", "core_siteconfig"),
                    _item("Suchbegriffe", "manage_search", "search_synonym"),
                    _item("Weiterleitungen", "alt_route", "core_legacyredirect"),
                    _item("Benutzer", "person", "auth_user"),
                ],
            },
        ],
    },
}
