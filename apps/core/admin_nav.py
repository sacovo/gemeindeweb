from datetime import timedelta

from django.db.models import Q
from django.urls import reverse
from django.utils import timezone

from apps.core.models import SiteConfig
from apps.notices.models import Notice


def _has_any_model_perm(request, app_label, *models):
    user = request.user
    if not user.is_authenticated or not user.is_staff:
        return False
    for model in models:
        for action in ("view", "change", "add"):
            if user.has_perm(f"{app_label}.{action}_{model}"):
                return True
    return False


def can_view_dashboard(request):
    return request.user.is_authenticated and request.user.is_staff


def can_view_issues(request):
    return _has_any_model_perm(request, "publications", "issue")


def can_view_erasures(request):
    return _has_any_model_perm(request, "core", "erasure")


def can_view_notices(request):
    return _has_any_model_perm(request, "notices", "notice")


def can_view_schedules(request):
    return _has_any_model_perm(request, "waste", "schedule")


def can_view_collectiondates(request):
    return _has_any_model_perm(request, "waste", "collectiondate")


def can_view_wastetypes(request):
    return _has_any_model_perm(request, "waste", "wastetype")


def can_view_zones(request):
    return _has_any_model_perm(request, "waste", "zone")


def can_view_waste(request):
    return _has_any_model_perm(request, "waste", "schedule", "collectiondate", "wastetype", "zone")


def can_view_services(request):
    return _has_any_model_perm(request, "services", "service")


def can_view_topics(request):
    return _has_any_model_perm(request, "services", "topic")


def can_view_departments(request):
    return _has_any_model_perm(request, "directory", "department")


def can_view_services_area(request):
    return can_view_services(request) or can_view_topics(request) or can_view_departments(request)


def can_view_articles(request):
    return _has_any_model_perm(request, "news", "article")


def can_view_events(request):
    return _has_any_model_perm(request, "news", "event")


def can_view_news_area(request):
    return can_view_articles(request) or can_view_events(request)


def can_view_businesses(request):
    return _has_any_model_perm(request, "politics", "business")


def can_view_sessions(request):
    return _has_any_model_perm(request, "politics", "session")


def can_view_politics_area(request):
    return can_view_businesses(request) or can_view_sessions(request)


def can_view_siteconfig(request):
    return _has_any_model_perm(request, "core", "siteconfig")


def can_change_siteconfig(request):
    user = request.user
    return user.is_authenticated and user.is_staff and user.has_perm("core.change_siteconfig")


def can_view_synonyms(request):
    return _has_any_model_perm(request, "search", "synonym")


def can_view_redirects(request):
    return _has_any_model_perm(request, "core", "legacyredirect")


def can_view_users(request):
    return _has_any_model_perm(request, "auth", "user")


def can_view_groups(request):
    return _has_any_model_perm(request, "auth", "group")


def can_view_securityevents(request):
    return _has_any_model_perm(request, "accounts", "securityevent")


def _first_allowed_url(request, candidates):
    for check, url_name in candidates:
        if check(request):
            return reverse(url_name)
    return reverse("admin:index")


def waste_entry_link(request):
    return _first_allowed_url(
        request,
        [
            (can_view_schedules, "admin:waste_schedule_changelist"),
            (can_view_collectiondates, "admin:waste_collectiondate_changelist"),
            (can_view_wastetypes, "admin:waste_wastetype_changelist"),
            (can_view_zones, "admin:waste_zone_changelist"),
        ],
    )


def services_entry_link(request):
    return _first_allowed_url(
        request,
        [
            (can_view_services, "admin:services_service_changelist"),
            (can_view_topics, "admin:services_topic_changelist"),
            (can_view_departments, "admin:directory_department_changelist"),
        ],
    )


def news_entry_link(request):
    return _first_allowed_url(
        request,
        [
            (can_view_articles, "admin:news_article_changelist"),
            (can_view_events, "admin:news_event_changelist"),
        ],
    )


def politics_entry_link(request):
    return _first_allowed_url(
        request,
        [
            (can_view_businesses, "admin:politics_business_changelist"),
            (can_view_sessions, "admin:politics_session_changelist"),
        ],
    )


def siteconfig_link(request):
    config = SiteConfig.objects.first()
    if config:
        return reverse("admin:core_siteconfig_change", args=[config.pk])
    return reverse("admin:core_siteconfig_changelist")


def is_waste_active(request):
    return request.path.startswith(("/admin/waste/", "/admin/assist/calendarimport/"))


def is_services_active(request):
    return request.path.startswith("/admin/services/") or request.path.startswith("/admin/directory/")


def is_news_active(request):
    return request.path.startswith("/admin/news/")


def is_politics_active(request):
    return request.path.startswith("/admin/politics/")


def is_siteconfig_active(request):
    return request.path.startswith("/admin/core/siteconfig/")


def notices_badge(request):
    if not can_view_notices(request):
        return ""
    today = timezone.localdate()
    soon = today + timedelta(days=7)
    drafts = Notice.objects.drafts(today).count()
    expiring = (
        Notice.objects.public(today)
        .filter(Q(deadline__range=(today, soon)) | Q(public_until__range=(today, soon)))
        .count()
    )
    total = drafts + expiring
    return str(total) if total else ""


def emergency_badge(request):
    if not can_view_siteconfig(request):
        return ""
    return "AKTIV" if SiteConfig.load().emergency_message else ""


def can_view_pages(request):
    return _has_any_model_perm(request, "pages", "page")


def can_view_media(request):
    return _has_any_model_perm(request, "pages", "media")


def can_view_pages_area(request):
    return can_view_pages(request) or can_view_media(request)


def pages_entry_link(request):
    return _first_allowed_url(
        request,
        [(can_view_pages, "admin:pages_page_changelist"), (can_view_media, "admin:pages_media_changelist")],
    )


def is_pages_active(request):
    return request.path.startswith("/admin/pages/")
