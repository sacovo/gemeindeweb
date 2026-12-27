import os
from pathlib import Path
from urllib.parse import unquote, urlparse

from django.core.exceptions import ImproperlyConfigured
from django.templatetags.static import static
from django.urls import reverse_lazy
from django.utils.module_loading import import_string

BASE_DIR = Path(__file__).resolve().parent.parent
DEBUG = os.environ.get("DEBUG", "0") == "1"
SECRET_KEY = os.environ.get("SECRET_KEY") or ("dev-only" if DEBUG else "")
if not SECRET_KEY:
    raise ImproperlyConfigured("Set SECRET_KEY, or DEBUG=1 for local development.")
if SECRET_KEY == "change-me" and not DEBUG:
    raise ImproperlyConfigured("SECRET_KEY is still the example from .env.example. Create one: openssl rand -hex 32")
ALLOWED_HOSTS = os.environ.get("ALLOWED_HOSTS", "localhost,127.0.0.1").split(",")
CSRF_TRUSTED_ORIGINS = [o for o in os.environ.get("CSRF_TRUSTED_ORIGINS", "").split(",") if o]
SITE_PASSWORD = os.environ.get("SITE_PASSWORD", "")
# Seal for official PDFs: a PKCS#12 file (.p12) and, if wanted, the address of a timestamp service.
SEAL_FILE = os.environ.get("SEAL_FILE", "")
SEAL_PASSWORD = os.environ.get("SEAL_PASSWORD", "")
SEAL_TIMESTAMP_URL = os.environ.get("SEAL_TIMESTAMP_URL", "")
# A public demo runs without the admin, and starts afresh every night.
ADMIN_ENABLED = os.environ.get("ADMIN_ENABLED", "1") == "1"
ADMIN_REQUIRE_2FA = os.environ.get("ADMIN_REQUIRE_2FA", "1") == "1"
if not ADMIN_REQUIRE_2FA and not DEBUG:
    raise ImproperlyConfigured("ADMIN_REQUIRE_2FA=0 is only allowed when DEBUG=1.")
ADMIN_TRUST_PROXY_IP = os.environ.get("TRUST_PROXY_HEADER", "0") == "1"
ADMIN_PROXY_IP_HEADER = os.environ.get("ADMIN_PROXY_IP_HEADER", "HTTP_X_FORWARDED_FOR")
ADMIN_RATE_LIMIT_PAIR_ATTEMPTS = int(os.environ.get("ADMIN_RATE_LIMIT_PAIR_ATTEMPTS", "5"))
ADMIN_RATE_LIMIT_IP_ATTEMPTS = int(os.environ.get("ADMIN_RATE_LIMIT_IP_ATTEMPTS", "50"))
ADMIN_RATE_LIMIT_ACCOUNT_ATTEMPTS = int(os.environ.get("ADMIN_RATE_LIMIT_ACCOUNT_ATTEMPTS", "50"))
ADMIN_RATE_LIMIT_OTP_ACCOUNT_ATTEMPTS = int(os.environ.get("ADMIN_RATE_LIMIT_OTP_ACCOUNT_ATTEMPTS", "10"))
ADMIN_RATE_LIMIT_WINDOW = int(os.environ.get("ADMIN_RATE_LIMIT_WINDOW", "900"))
OTP_TOTP_THROTTLE_FACTOR = 0
# Everybody logs in again after a working day, see apps.accounts.middleware.
SESSION_COOKIE_AGE = 12 * 60 * 60
# Nobody sees the second factor of somebody else, not even a superuser. Resetting it is possible and leaves a trace.
OTP_ADMIN_HIDE_SENSITIVE_DATA = True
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
    "django_otp",
    "django_otp.plugins.otp_totp",
    "apps.core",
    "apps.accounts",
    "apps.directory",
    "apps.services",
    "apps.waste",
    "apps.politics",
    "apps.votes",
    "apps.notices",
    "apps.publications",
    "apps.news",
    "apps.search",
    "apps.forms",
    "apps.pages",
    "apps.pii",
    "apps.geo",
    "apps.mcp",
    "apps.permits",
    "apps.precheck",
    "apps.view3d",
    "apps.assist",
    "apps.school",
    "apps.rooms",
    "apps.reports",
]
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "apps.core.middleware.RequestSizeMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "apps.core.middleware.SitePasswordMiddleware",
    "apps.core.middleware.PublicHeadersMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django_otp.middleware.OTPMiddleware",
    "apps.accounts.middleware.Admin2FAMiddleware",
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
        "PASSWORD": unquote(_db.password or ""),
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
# What runs every night is in the AppConfig of each app (beat_schedule), see apps/core/registration.py.

# Online forms
FORMS_KEY = os.environ.get("FORMS_KEY", "")
# Public read-only MCP endpoint (/mcp)
MCP_MAX_REQUEST_BYTES = int(os.environ.get("MCP_MAX_REQUEST_BYTES", "16384"))
MCP_RATE_LIMIT_IP = int(os.environ.get("MCP_RATE_LIMIT_IP", "60"))
MCP_RATE_LIMIT_GLOBAL = int(os.environ.get("MCP_RATE_LIMIT_GLOBAL", "600"))
MCP_CACHE_SECONDS = int(os.environ.get("MCP_CACHE_SECONDS", "60"))
# Only behind a proxy that sets X-Forwarded-For itself. Otherwise anyone could pretend to be someone else.
TRUST_PROXY_HEADER = os.environ.get("TRUST_PROXY_HEADER", "0") == "1"
# Links in emails
SITE_URL = (os.environ.get("SITE_URL") or (CSRF_TRUSTED_ORIGINS or ["http://localhost:8090"])[0]).rstrip("/")
EMAIL_BACKEND = f"django.core.mail.backends.{'console' if DEBUG else 'smtp'}.EmailBackend"
EMAIL_HOST = os.environ.get("EMAIL_HOST") or "localhost"
EMAIL_PORT = int(os.environ.get("EMAIL_PORT") or 587)
EMAIL_HOST_USER = os.environ.get("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = os.environ.get("EMAIL_HOST_PASSWORD", "")
EMAIL_USE_TLS = os.environ.get("EMAIL_USE_TLS", "1") == "1"
EMAIL_TIMEOUT = 10
DEFAULT_FROM_EMAIL = os.environ.get("DEFAULT_FROM_EMAIL") or "webmaster@localhost"
# A hanging Redis must not keep a visitor waiting until the entry is lost.
CACHES["default"]["OPTIONS"] = {"socket_connect_timeout": 2, "socket_timeout": 2}
CELERY_BROKER_TRANSPORT_OPTIONS = {"socket_connect_timeout": 2}

# Prepared data of the 3D view. On a server a folder outside the container, so that it survives an update.
VIEW3D_ROOT = Path(os.environ.get("VIEW3D_ROOT") or BASE_DIR / "var" / "view3d")

LOGIN_URL = "/admin/login/"

# AI help for clerks (apps.assist). Off until a superuser switches it on in the admin. Keys only come from here.
AI_API_KEY = os.environ.get("AI_API_KEY", "")
AI_PRODUCT_ID = os.environ.get("AI_PRODUCT_ID", "")
AI_MODEL = os.environ.get("AI_MODEL", "")
AI_BASE_URL = os.environ.get("AI_BASE_URL") or (
    f"https://api.infomaniak.com/2/ai/{AI_PRODUCT_ID}/openai/v1" if AI_PRODUCT_ID else ""
)
# Reads scans. Only the address with "eu" promises to stay in the EU.
AI_READER_KEY = os.environ.get("MISTRAL_API_KEY", "")
AI_READER_BASE_URL = os.environ.get("AI_READER_BASE_URL") or ("https://api.eu.mistral.ai/v1" if AI_READER_KEY else "")
AI_READER_MODEL = os.environ.get("AI_READER_MODEL") or ("mistral-ocr-latest" if AI_READER_KEY else "")
AI_READER_MAX_BYTES = 20 * 1024 * 1024
AI_SECONDS = 180
AI_SECONDS_LOCAL = 1200
AI_PAUSE = 3

# Hints about personal data (apps.pii). Rules always work. The model is optional and needs about 250 MB while it runs.
PII_MODEL_DIR = os.environ.get("PII_MODEL_DIR") or BASE_DIR / "models" / "pii"
PII_SECONDS = float(os.environ.get("PII_SECONDS", "6"))  # for the model when somebody saves; 0 turns it off
PII_PDF_SECONDS = 15

LOGIN_REDIRECT_URL = "/admin/"

LANGUAGE_CODE = "de-ch"
TIME_ZONE = "Europe/Zurich"
USE_I18N = True
USE_TZ = True

# Uploads are served by apps.pages.views.media_file, which checks dates and sets the type.
MEDIA_ROOT = os.environ.get("MEDIA_ROOT", BASE_DIR / "media")
FILE_UPLOAD_PERMISSIONS = 0o640
# Building dossiers, encrypted. Never served directly and never inside MEDIA_ROOT. It needs a volume and a backup.
PRIVATE_ROOT = os.environ.get("PRIVATE_ROOT", BASE_DIR / "private")
PERMITS_MAX_BYTES = int(os.environ.get("PERMITS_MAX_GB") or 20) * 1024**3
PERMITS_KEEP_FREE = 1024**3
# For the whole request. The largest form takes 30 MB of files and says so itself if there is a bit more.
MAX_REQUEST_BYTES = 100 * 1024 * 1024
# A long page has many small fields.
DATA_UPLOAD_MAX_NUMBER_FIELDS = 6000

STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STATICFILES_DIRS = [BASE_DIR / "static"]
if not DEBUG:
    STORAGES = {
        "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
        # Built as root, read by the app user: FILE_UPLOAD_PERMISSIONS is only meant for uploads.
        "staticfiles": {
            "BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage",
            "OPTIONS": {"file_permissions_mode": 0o644},
        },
    }
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SESSION_COOKIE_SECURE = CSRF_COOKIE_SECURE = True
    # Browsers remember it and refuse HTTP for this long, so whoever runs the site switches it on.
    SECURE_HSTS_SECONDS = int(os.environ.get("SECURE_HSTS_SECONDS") or 0)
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
        lambda request: static("css/accounts.css"),
    ],
    "ACCOUNT": {
        "navigation": [
            {"title": "Mein Konto", "link": reverse_lazy("accounts_my_account")},
            {"title": "Passwort ändern", "link": reverse_lazy("admin:password_change")},
        ],
    },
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
                    _item("Amtliche Ausgaben", "verified", "publications_issue", "apps.core.admin_nav.can_view_issues"),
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
                        "title": "Formulare",
                        "icon": "edit_document",
                        "link": _nav_call("apps.forms.nav.entry_link"),
                        "active": _nav_call("apps.forms.nav.is_active"),
                        "permission": "apps.forms.nav.can_view_area",
                        "badge": "apps.forms.nav.badge",
                        "badge_variant": "info",
                    },
                    {
                        "title": "Baugesuche",
                        "icon": "architecture",
                        "link": _nav_call("apps.permits.nav.entry_link"),
                        "active": _nav_call("apps.permits.nav.is_active"),
                        "permission": "apps.permits.nav.can_view_area",
                        "badge": "apps.permits.nav.badge",
                        "badge_variant": "info",
                    },
                    {
                        "title": "Räume",
                        "icon": "meeting_room",
                        "link": _nav_call("apps.rooms.nav.entry_link"),
                        "active": _nav_call("apps.rooms.nav.is_active"),
                        "permission": "apps.rooms.nav.can_view_area",
                        "badge": "apps.rooms.nav.badge",
                        "badge_variant": "info",
                    },
                    {
                        "title": "Schadenmeldungen",
                        "icon": "report_problem",
                        "link": _nav_call("apps.reports.nav.entry_link"),
                        "active": _nav_call("apps.reports.nav.is_active"),
                        "permission": "apps.reports.nav.can_view_area",
                        "badge": "apps.reports.nav.badge",
                        "badge_variant": "info",
                    },
                    {
                        "title": "Schulkalender",
                        "icon": "school",
                        "link": _nav_call("apps.school.nav.entry_link"),
                        "active": _nav_call("apps.school.nav.is_active"),
                        "permission": "apps.school.nav.can_view",
                        "badge": "apps.school.nav.badge",
                        "badge_variant": "warning",
                    },
                    {
                        "title": "Seiten",
                        "icon": "web",
                        "link": _nav_call("apps.core.admin_nav.pages_entry_link"),
                        "active": _nav_call("apps.core.admin_nav.is_pages_active"),
                        "permission": "apps.core.admin_nav.can_view_pages_area",
                    },
                    {
                        "title": "Aktuelles",
                        "icon": "newspaper",
                        "link": _nav_call("apps.core.admin_nav.news_entry_link"),
                        "active": _nav_call("apps.core.admin_nav.is_news_active"),
                        "permission": "apps.core.admin_nav.can_view_news_area",
                    },
                    _item("3D-Ansicht", "landscape", "view3d_place", "apps.view3d.nav.can_view_places"),
                    {
                        "title": "Politik",
                        "icon": "folder_open",
                        "link": _nav_call("apps.core.admin_nav.politics_entry_link"),
                        "active": _nav_call("apps.core.admin_nav.is_politics_active"),
                        "permission": "apps.core.admin_nav.can_view_politics_area",
                    },
                    {
                        "title": "Abstimmungen",
                        "icon": "how_to_vote",
                        "link": _nav_call("apps.votes.nav.entry_link"),
                        "active": _nav_call("apps.votes.nav.is_active"),
                        "permission": "apps.votes.nav.can_view_area",
                        "badge": "apps.votes.nav.review_badge",
                        "badge_variant": "danger",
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
                    _item("Grundstücksdaten", "map", "geo_geostate", "apps.geo.admin.can_view"),
                    _item("Suchbegriffe", "manage_search", "search_synonym", "apps.core.admin_nav.can_view_synonyms"),
                    _item(
                        "Weiterleitungen",
                        "alt_route",
                        "core_legacyredirect",
                        "apps.core.admin_nav.can_view_redirects",
                    ),
                    _item("KI-Hilfe", "auto_awesome", "assist_assistsettings", "apps.assist.nav.is_superuser"),
                    _item("Personendaten prüfen", "person_search", "pii_hint", "apps.pii.admin.can_view_hints"),
                    _item("Löschprotokoll", "auto_delete", "core_erasure", "apps.core.admin_nav.can_view_erasures"),
                    _item("Benutzer", "person", "auth_user", "apps.core.admin_nav.can_view_users"),
                    _item("Gruppen", "group", "auth_group", "apps.core.admin_nav.can_view_groups"),
                    _item(
                        "Sicherheitsprotokoll",
                        "shield",
                        "accounts_securityevent",
                        "apps.core.admin_nav.can_view_securityevents",
                    ),
                    _item(
                        "KI-Zugang (Aufrufe)",
                        "smart_toy",
                        "mcp_toolcallstat",
                        "apps.mcp.nav.can_view_stats",
                    ),
                ],
            },
        ],
    },
    "TABS": [
        {
            "models": ["pages.page", "pages.media"],
            "items": [
                {
                    "title": "Seiten",
                    "link": reverse_lazy("admin:pages_page_changelist"),
                    "permission": "apps.core.admin_nav.can_view_pages",
                },
                {
                    "title": "Mediathek",
                    "link": reverse_lazy("admin:pages_media_changelist"),
                    "permission": "apps.core.admin_nav.can_view_media",
                },
            ],
        },
        {
            "models": [
                "waste.schedule",
                "waste.collectiondate",
                "waste.wastetype",
                "waste.zone",
                "assist.calendarimport",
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
                {
                    "title": "Jahreskalender",
                    "link": reverse_lazy("admin:assist_calendarimport_changelist"),
                    "permission": "apps.assist.nav.can_read_calendar",
                },
            ],
        },
        {
            "models": ["assist.assistsettings", "assist.call", "assist.releaselog"],
            "items": [
                {
                    "title": "Einstellungen",
                    "link": reverse_lazy("admin:assist_assistsettings_changelist"),
                    "permission": "apps.assist.nav.is_superuser",
                },
                {
                    "title": "Anfragen",
                    "link": reverse_lazy("admin:assist_call_changelist"),
                    "permission": "apps.assist.nav.is_superuser",
                },
                {
                    "title": "Freigaben",
                    "link": reverse_lazy("admin:assist_releaselog_changelist"),
                    "permission": "apps.assist.nav.is_superuser",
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
            "models": ["forms.formdefinition", "forms.submission", "forms.accesslog"],
            "items": [
                {
                    "title": "Einträge",
                    "link": reverse_lazy("admin:forms_submission_changelist"),
                    "permission": "apps.forms.nav.can_view_submissions",
                },
                {
                    "title": "Formulare",
                    "link": reverse_lazy("admin:forms_formdefinition_changelist"),
                    "permission": "apps.forms.nav.can_view_forms",
                },
                {
                    "title": "Zugriffe",
                    "link": reverse_lazy("admin:forms_accesslog_changelist"),
                    "permission": "apps.forms.nav.can_view_log",
                },
            ],
        },
        {
            "models": ["view3d.place", "view3d.description"],
            "items": [
                {"title": "Orte", "link": reverse_lazy("admin:view3d_place_changelist")},
                {"title": "Beschreibung", "link": reverse_lazy("admin:view3d_description_changelist")},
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
        {
            "models": [
                "permits.dossier",
                "permits.projectkind",
                "permits.permitsettings",
                "precheck.zone",
                "precheck.measure",
            ],
            "items": [
                {
                    "title": "Dossiers",
                    "link": reverse_lazy("admin:permits_dossier_changelist"),
                    "permission": "apps.permits.nav.can_view_dossiers",
                },
                {
                    "title": "Arten und Unterlagen",
                    "link": reverse_lazy("admin:permits_projectkind_changelist"),
                    "permission": "apps.permits.nav.can_view_kinds",
                },
                {
                    "title": "Zonen und Regeln",
                    "link": reverse_lazy("admin:precheck_zone_changelist"),
                    "permission": "apps.permits.nav.can_view_zones",
                },
                {
                    "title": "Masse",
                    "link": reverse_lazy("admin:precheck_measure_changelist"),
                    "permission": "apps.permits.nav.can_view_measures",
                },
                {
                    "title": "Einstellungen",
                    "link": reverse_lazy("admin:permits_permitsettings_changelist"),
                    "permission": "apps.permits.nav.can_view_settings",
                },
            ],
        },
        {
            "models": ["school.schoolyear", "school.schoolcalendar"],
            "items": [
                {"title": "Schuljahre", "link": reverse_lazy("admin:school_schoolyear_changelist")},
                {"title": "Kalender", "link": reverse_lazy("admin:school_schoolcalendar_changelist")},
            ],
        },
        {
            "models": [
                "rooms.roomrequest",
                "rooms.booking",
                "rooms.series",
                "rooms.closure",
                "rooms.space",
                "rooms.building",
                "rooms.usergroup",
                "rooms.roomsettings",
            ],
            "items": [
                {"title": title, "link": reverse_lazy(f"admin:rooms_{name}"), "permission": f"apps.rooms.nav.{rule}"}
                for title, name, rule in [
                    ("Anfragen", "roomrequest_changelist", "can_view_requests"),
                    ("Wochenplan", "plan", "can_view_bookings"),
                    ("Reservationen", "booking_changelist", "can_view_bookings"),
                    ("Serien", "series_changelist", "can_view_bookings"),
                    ("Schliessungen", "closure_changelist", "can_view_bookings"),
                    ("Räume", "space_changelist", "can_view_rooms"),
                    ("Gebäude", "building_changelist", "can_view_rooms"),
                    ("Nutzergruppen", "usergroup_changelist", "can_view_rooms"),
                    ("Einstellungen", "roomsettings_changelist", "can_view_settings"),
                ]
            ],
        },
        {
            "models": ["reports.report", "reports.category", "reports.reportsettings"],
            "items": [
                {
                    "title": "Meldungen",
                    "link": reverse_lazy("admin:reports_report_changelist"),
                    "permission": "apps.reports.nav.can_view_reports",
                },
                {
                    "title": "Kategorien",
                    "link": reverse_lazy("admin:reports_category_changelist"),
                    "permission": "apps.reports.nav.can_view_categories",
                },
                {
                    "title": "Einstellungen",
                    "link": reverse_lazy("admin:reports_reportsettings_changelist"),
                    "permission": "apps.reports.nav.can_view_settings",
                },
            ],
        },
        {
            "models": ["votes.proposal", "votes.voteday", "votes.votesource"],
            "items": [
                {
                    "title": "Vorlagen",
                    "link": reverse_lazy("admin:votes_proposal_changelist"),
                    "permission": "apps.votes.nav.can_view_proposals",
                },
                {
                    "title": "Abstimmungstage",
                    "link": reverse_lazy("admin:votes_voteday_changelist"),
                    "permission": "apps.votes.nav.can_view_days",
                },
                {
                    "title": "Datenquellen",
                    "link": reverse_lazy("admin:votes_votesource_changelist"),
                    "permission": "apps.votes.nav.can_view_sources",
                },
            ],
        },
    ],
}
