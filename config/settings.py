import os
from pathlib import Path
from urllib.parse import urlparse

from celery.schedules import crontab
from django.core.exceptions import ImproperlyConfigured
from django.templatetags.static import static
from django.urls import reverse_lazy
from django.utils.module_loading import import_string

BASE_DIR = Path(__file__).resolve().parent.parent
DEBUG = os.environ.get("DEBUG", "0") == "1"
SECRET_KEY = os.environ.get("SECRET_KEY") or ("dev-only" if DEBUG else "")
if not SECRET_KEY:
    raise ImproperlyConfigured("Set SECRET_KEY, or DEBUG=1 for local development.")
ALLOWED_HOSTS = os.environ.get("ALLOWED_HOSTS", "localhost,127.0.0.1").split(",")
CSRF_TRUSTED_ORIGINS = [o for o in os.environ.get("CSRF_TRUSTED_ORIGINS", "").split(",") if o]
SITE_PASSWORD = os.environ.get("SITE_PASSWORD", "")
# A public demo runs without the admin, and starts afresh every night.
ADMIN_ENABLED = os.environ.get("ADMIN_ENABLED", "1") == "1"
DEMO_FOLDER = os.environ.get("DEMO_FOLDER", "")
SOURCE_URL = os.environ.get("SOURCE_URL", "https://github.com/sacovo/gemeindeweb")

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

if DEMO_FOLDER:
    CELERY_BEAT_SCHEDULE["reset-demo"] = {
        "task": "apps.core.tasks.reset_demo",
        "schedule": crontab(minute=1, hour=0),
    }

LOGIN_REDIRECT_URL = "/admin/"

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


def _item(title, icon, name, permission=None):
    item = {"title": title, "icon": icon, "link": reverse_lazy(f"admin:{name}_changelist")}
    if permission:
        item["permission"] = permission
    return item


def _nav_call(dotted_path):
    def _resolver(request):
        return import_string(dotted_path)(request)

    return _resolver


UNFOLD = {
    "SITE_TITLE": "apps.core.admin_theme.site_title",
    "SITE_HEADER": "apps.core.admin_theme.site_header",
    "SITE_SUBHEADER": "apps.core.admin_theme.site_subheader",
    "SITE_SYMBOL": "account_balance",
    "SHOW_VIEW_ON_SITE": True,
    "THEME_BASE": "stone",
    "THEME_ACCENT": "neutral",
    "ENVIRONMENT": "apps.core.admin_theme.environment_callback",
    "DASHBOARD_CALLBACK": "apps.core.admin_dashboard.dashboard_callback",
    "STYLES": [
        lambda request: "/theme.css",
        lambda request: static("css/admin.css"),
    ],
    "COMMAND": {
        "search_models": True,
        "show_history": True,
    },
    "SIDEBAR": {
        "show_search": True,
        "show_all_applications": False,
        "navigation": [
            {
                "title": "Tägliche Arbeit",
                "items": [
                    {
                        "title": "Übersicht",
                        "icon": "dashboard",
                        "link": reverse_lazy("admin:index"),
                        "permission": "apps.core.admin_nav.can_view_dashboard",
                    },
                    {
                        "title": "Amtliche Mitteilungen",
                        "icon": "gavel",
                        "link": reverse_lazy("admin:notices_notice_changelist"),
                        "permission": "apps.core.admin_nav.can_view_notices",
                        "badge": "apps.core.admin_nav.notices_badge",
                        "badge_variant": "warning",
                    },
                    {
                        "title": "Entsorgung",
                        "icon": "calendar_month",
                        "link": _nav_call("apps.core.admin_nav.waste_entry_link"),
                        "active": _nav_call("apps.core.admin_nav.is_waste_active"),
                        "permission": "apps.core.admin_nav.can_view_waste",
                    },
                    {
                        "title": "Dienstleistungen",
                        "icon": "task_alt",
                        "link": _nav_call("apps.core.admin_nav.services_entry_link"),
                        "active": _nav_call("apps.core.admin_nav.is_services_active"),
                        "permission": "apps.core.admin_nav.can_view_services_area",
                    },
                    {
                        "title": "Aktuelles",
                        "icon": "newspaper",
                        "link": _nav_call("apps.core.admin_nav.news_entry_link"),
                        "active": _nav_call("apps.core.admin_nav.is_news_active"),
                        "permission": "apps.core.admin_nav.can_view_news_area",
                    },
                    {
                        "title": "Politik",
                        "icon": "folder_open",
                        "link": _nav_call("apps.core.admin_nav.politics_entry_link"),
                        "active": _nav_call("apps.core.admin_nav.is_politics_active"),
                        "permission": "apps.core.admin_nav.can_view_politics_area",
                    },
                ],
            },
            {
                "title": "Notfall & Betrieb",
                "separator": True,
                "items": [
                    {
                        "title": "Notfallmeldung",
                        "icon": "warning",
                        "link": _nav_call("apps.core.admin_nav.siteconfig_link"),
                        "active": _nav_call("apps.core.admin_nav.is_siteconfig_active"),
                        "permission": "apps.core.admin_nav.can_view_siteconfig",
                        "badge": "apps.core.admin_nav.emergency_badge",
                        "badge_variant": "danger",
                        "badge_style": "solid",
                    },
                ],
            },
            {
                "title": "Stammdaten & Technik",
                "separator": True,
                "collapsible": True,
                "items": [
                    {
                        "title": "Gemeinde",
                        "icon": "settings",
                        "link": _nav_call("apps.core.admin_nav.siteconfig_link"),
                        "active": _nav_call("apps.core.admin_nav.is_siteconfig_active"),
                        "permission": "apps.core.admin_nav.can_view_siteconfig",
                    },
                    _item("Suchbegriffe", "manage_search", "search_synonym", "apps.core.admin_nav.can_view_synonyms"),
                    _item(
                        "Weiterleitungen",
                        "alt_route",
                        "core_legacyredirect",
                        "apps.core.admin_nav.can_view_redirects",
                    ),
                    _item("Benutzer", "person", "auth_user", "apps.core.admin_nav.can_view_users"),
                    _item("Gruppen", "group", "auth_group", "apps.core.admin_nav.can_view_groups"),
                ],
            },
        ],
    },
    "TABS": [
        {
            "models": [
                "waste.schedule",
                "waste.collectiondate",
                "waste.wastetype",
                "waste.zone",
            ],
            "items": [
                {
                    "title": "Sammelpläne",
                    "link": reverse_lazy("admin:waste_schedule_changelist"),
                    "permission": "apps.core.admin_nav.can_view_schedules",
                },
                {
                    "title": "Sammeltage",
                    "link": reverse_lazy("admin:waste_collectiondate_changelist"),
                    "permission": "apps.core.admin_nav.can_view_collectiondates",
                },
                {
                    "title": "Abfallarten",
                    "link": reverse_lazy("admin:waste_wastetype_changelist"),
                    "permission": "apps.core.admin_nav.can_view_wastetypes",
                },
                {
                    "title": "Zonen",
                    "link": reverse_lazy("admin:waste_zone_changelist"),
                    "permission": "apps.core.admin_nav.can_view_zones",
                },
            ],
        },
        {
            "models": [
                "services.service",
                "services.topic",
                "directory.department",
            ],
            "items": [
                {
                    "title": "Dienstleistungen",
                    "link": reverse_lazy("admin:services_service_changelist"),
                    "permission": "apps.core.admin_nav.can_view_services",
                },
                {
                    "title": "Themen",
                    "link": reverse_lazy("admin:services_topic_changelist"),
                    "permission": "apps.core.admin_nav.can_view_topics",
                },
                {
                    "title": "Abteilungen",
                    "link": reverse_lazy("admin:directory_department_changelist"),
                    "permission": "apps.core.admin_nav.can_view_departments",
                },
            ],
        },
        {
            "models": [
                "news.article",
                "news.event",
            ],
            "items": [
                {
                    "title": "Neuigkeiten",
                    "link": reverse_lazy("admin:news_article_changelist"),
                    "permission": "apps.core.admin_nav.can_view_articles",
                },
                {
                    "title": "Veranstaltungen",
                    "link": reverse_lazy("admin:news_event_changelist"),
                    "permission": "apps.core.admin_nav.can_view_events",
                },
            ],
        },
        {
            "models": [
                "politics.business",
                "politics.session",
            ],
            "items": [
                {
                    "title": "Geschäfte",
                    "link": reverse_lazy("admin:politics_business_changelist"),
                    "permission": "apps.core.admin_nav.can_view_businesses",
                },
                {
                    "title": "Sitzungen",
                    "link": reverse_lazy("admin:politics_session_changelist"),
                    "permission": "apps.core.admin_nav.can_view_sessions",
                },
            ],
        },
    ],
}
