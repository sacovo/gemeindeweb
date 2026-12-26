from datetime import timedelta

from django.apps import apps
from django.contrib import admin
from django.db.models import Count, Q
from django.urls import reverse
from django.utils import timezone

from apps.core.admin_nav import (
    can_change_siteconfig,
    can_view_articles,
    can_view_businesses,
    can_view_collectiondates,
    can_view_notices,
    can_view_schedules,
    can_view_services,
    can_view_sessions,
    siteconfig_link,
)
from apps.core.models import SiteConfig
from apps.core.personal_data import PersonalData
from apps.news.models import Article
from apps.notices.models import Notice
from apps.pii.admin import can_view_hints, open_hints
from apps.politics.models import Session
from apps.school.nav import reminders
from apps.services.models import Service
from apps.waste.models import CollectionDate, Schedule


def personal_data_queue(request, today):
    """What still needs an answer, and what is deleted soon, across all kinds of content."""
    unanswered, due = [], []
    for model in apps.get_models():
        name = model._meta.model_name
        if not issubclass(model, PersonalData) or not request.user.has_perm(f"{model._meta.app_label}.change_{name}"):
            continue
        if not admin.site.is_registered(model):
            continue
        url = reverse(f"admin:{model._meta.app_label}_{name}_changelist")
        count = model._default_manager.filter(personal_data="").count()
        if count:
            unanswered.append(
                {"label": model._meta.verbose_name_plural, "count": count, "url": f"{url}?personendaten=offen"}
            )
        soon = model._default_manager.filter(personal_data="yes", delete_on__lte=today + timedelta(days=14))
        for obj in soon.order_by("delete_on")[:5]:
            change = reverse(f"admin:{model._meta.app_label}_{name}_change", args=[obj.pk])
            due.append({"title": str(obj), "date": obj.delete_on, "url": change})
    hints = open_hints(request).count() if can_view_hints(request) else 0
    if not (unanswered or due or hints):
        return None
    return {"unanswered": unanswered, "due": sorted(due, key=lambda d: d["date"])[:8], "hints": hints}


def dashboard_callback(request, context):
    user = request.user
    today = timezone.localdate()
    soon = today + timedelta(days=7)
    config = SiteConfig.load()

    show_notices = can_view_notices(request)
    show_politics = can_view_sessions(request) or can_view_businesses(request)
    show_waste = can_view_collectiondates(request) or can_view_schedules(request)
    show_services = can_view_services(request)
    show_news = can_view_articles(request)

    quick_actions = []
    if user.has_perm("notices.add_notice"):
        quick_actions.append(
            {
                "title": "Amtliche Mitteilung erfassen",
                "icon": "gavel",
                "url": reverse("admin:notices_notice_add"),
                "primary": True,
            }
        )
    if can_view_collectiondates(request) and user.has_perm("waste.change_schedule"):
        quick_actions.append(
            {
                "title": "Sammeltag verschieben",
                "icon": "event_repeat",
                "url": reverse("admin:waste_collectiondate_changelist"),
            }
        )
    elif can_view_schedules(request):
        quick_actions.append(
            {
                "title": "Sammelpläne öffnen",
                "icon": "calendar_month",
                "url": reverse("admin:waste_schedule_changelist"),
            }
        )
    if can_view_services(request):
        quick_actions.append(
            {
                "title": "Dienstleistung bearbeiten",
                "icon": "task_alt",
                "url": reverse("admin:services_service_changelist"),
            }
        )
    if user.has_perm("news.add_article"):
        quick_actions.append(
            {
                "title": "Neuigkeit erfassen",
                "icon": "newspaper",
                "url": reverse("admin:news_article_add"),
            }
        )
    if can_view_businesses(request):
        quick_actions.append(
            {
                "title": "Dokumente zu Geschäft",
                "icon": "folder_open",
                "url": reverse("admin:politics_business_changelist"),
            }
        )
    if can_change_siteconfig(request):
        quick_actions.append(
            {
                "title": "Notfallmeldung",
                "icon": "warning",
                "url": siteconfig_link(request),
            }
        )

    notices_data = None
    if show_notices:
        notices_data = {
            "drafts": list(Notice.objects.drafts(today).order_by("published_on", "title")[:6]),
            "expiring": list(
                Notice.objects.public(today)
                .filter(Q(deadline__range=(today, soon)) | Q(public_until__range=(today, soon)))
                .order_by("deadline", "public_until")[:6]
            ),
            "scheduled": list(Notice.objects.scheduled(today).order_by("published_on")[:5]),
            "list_url": reverse("admin:notices_notice_changelist"),
            "drafts_url": f"{reverse('admin:notices_notice_changelist')}?status=entwurf",
        }

    politics_data = None
    if show_politics:
        next_session = Session.objects.upcoming().first() if can_view_sessions(request) else None
        missing_docs_count = 0
        missing_summary_count = 0
        if next_session and can_view_businesses(request):
            qs = next_session.business.annotate(doc_count=Count("documents"))
            missing_docs_count = qs.filter(doc_count=0).count()
            missing_summary_count = qs.filter(Q(summary="") | Q(summary__isnull=True)).count()
        politics_data = {
            "next_session": next_session,
            "business_count": next_session.business.count() if next_session else 0,
            "missing_docs_count": missing_docs_count,
            "missing_summary_count": missing_summary_count,
            "can_view_businesses": can_view_businesses(request),
            "business_url": reverse("admin:politics_business_changelist") if can_view_businesses(request) else "",
            "session_url": (
                reverse("admin:politics_session_change", args=[next_session.pk])
                if next_session and can_view_sessions(request)
                else ""
            ),
        }

    waste_data = None
    if show_waste:
        upcoming_collections = []
        if can_view_collectiondates(request):
            upcoming_collections = list(
                CollectionDate.objects.filter(date__range=(today, today + timedelta(days=14)))
                .select_related("waste_type", "zone")
                .order_by("date", "waste_type__name")[:8]
            )
        ending_schedules = []
        if can_view_schedules(request):
            ending_schedules = list(
                Schedule.objects.filter(ends_on__range=(today, today + timedelta(days=60)))
                .select_related("waste_type", "zone")
                .order_by("ends_on")[:5]
            )
        waste_data = {
            "upcoming_collections": upcoming_collections,
            "ending_schedules": ending_schedules,
            "can_view_collectiondates": can_view_collectiondates(request),
            "can_view_schedules": can_view_schedules(request),
            "collectiondates_url": (
                reverse("admin:waste_collectiondate_changelist") if can_view_collectiondates(request) else ""
            ),
            "schedules_url": reverse("admin:waste_schedule_changelist") if can_view_schedules(request) else "",
        }

    services_data = None
    if show_services:
        cutoff = today - timedelta(days=365)
        services_data = {
            "stale_count": Service.objects.filter(Q(reviewed_on__isnull=True) | Q(reviewed_on__lt=cutoff)).count(),
            "draft_count": Service.objects.filter(is_published=False).count(),
            "total_count": Service.objects.count(),
            "stale_url": f"{reverse('admin:services_service_changelist')}?review=due",
            "list_url": reverse("admin:services_service_changelist"),
        }

    news_data = None
    if show_news:
        news_data = {
            "scheduled": list(Article.objects.scheduled(today).order_by("published_on")[:5]),
            "list_url": reverse("admin:news_article_changelist"),
        }

    personal_data = personal_data_queue(request, today)
    can_edit_emergency = can_change_siteconfig(request)
    todo = reminders(request)
    has_any_card = any([show_notices, show_politics, show_waste, show_services, show_news, todo])

    context.update(
        {
            "dashboard_emergency_message": config.emergency_message,
            "dashboard_can_edit_emergency": can_edit_emergency,
            "dashboard_siteconfig_url": siteconfig_link(request) if can_edit_emergency else "",
            "dashboard_is_prototype": config.is_prototype,
            "dashboard_quick_actions": quick_actions,
            "dashboard_notices": notices_data,
            "dashboard_politics": politics_data,
            "dashboard_waste": waste_data,
            "dashboard_services": services_data,
            "dashboard_news": news_data,
            "dashboard_personal_data": personal_data,
            "dashboard_reminders": todo,
            "dashboard_has_any_card": has_any_card or bool(personal_data),
        }
    )
    return context
