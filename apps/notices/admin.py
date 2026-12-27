from datetime import timedelta

from django import forms
from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import HttpResponseNotAllowed
from django.shortcuts import get_object_or_404
from django.urls import reverse
from django.utils import timezone
from unfold.decorators import action, display
from unfold.enums import ActionVariant

from apps.core.admin import ContentAdmin, action_redirect
from apps.core.models import SiteConfig
from apps.geo.helper import add_to as add_parcel_search
from apps.pii.admin import PersonalDataCheckMixin
from apps.pii.forms import PublishDialogForm
from apps.pii.review import Review

from .models import Notice

OFFICIAL_FIELDS = (
    "kind",
    "title",
    "body",
    "applicant",
    "location",
    "display_place",
    "published_on",
    "deadline",
    "contains_personal_data",
    "public_until",
)

STATUS_LABELS = {
    "oeffentlich": "Öffentlich",
    "geplant": "Geplant",
    "entwurf": "Entwurf",
    "abgelaufen": "Abgelaufen",
}

STATUS_VARIANTS = {
    "oeffentlich": "success",
    "geplant": "info",
    "entwurf": "warning",
    "abgelaufen": "danger",
}


class NoticeStatusFilter(admin.SimpleListFilter):
    title = "Status"
    parameter_name = "status"

    def lookups(self, request, model_admin):
        return [
            ("oeffentlich", "Öffentlich"),
            ("entwurf", "Entwurf"),
            ("geplant", "Geplant"),
            ("abgelaufen", "Abgelaufen"),
        ]

    def queryset(self, request, queryset):
        value = self.value()
        if value == "oeffentlich":
            return queryset.public()
        if value == "entwurf":
            return queryset.drafts()
        if value == "geplant":
            return queryset.scheduled()
        if value == "abgelaufen":
            return queryset.expired()
        return queryset


class NoticeAdminForm(forms.ModelForm):
    class Meta:
        model = Notice
        fields = [
            "kind",
            "title",
            "body",
            "applicant",
            "location",
            "display_place",
            "published_on",
            "deadline",
            "contains_personal_data",
            "public_until",
            "is_example",
            "is_published",
        ]

    def __init__(self, *args, user=None, **kwargs):
        self.user = user
        super().__init__(*args, **kwargs)
        help_texts = {
            "applicant": "Pflicht bei Baugesuch.",
            "location": "Pflicht bei Baugesuch, sonst freiwillig.",
            "display_place": "Pflicht bei Baugesuch, z. B. Bauverwaltung.",
            "deadline": "Vorschlag bei Baugesuch, wenn leer: 30 Tage ab Publikation.",
            "public_until": "Vorschlag, wenn leer: 30 Tage nach der Frist. Danach nicht mehr öffentlich.",
            "contains_personal_data": "Personendaten werden nach Ablauf automatisch entfernt.",
        }
        for name, text in help_texts.items():
            if name in self.fields:
                self.fields[name].help_text = text

    def clean(self):
        """Dates follow the publication date, so that a later start never shortens a deadline."""
        data = super().clean()
        previous_obj = Notice.objects.filter(pk=self.instance.pk).first() if self.instance.pk else None
        if previous_obj and previous_obj.is_published and self.is_bound:
            if any(field in self.data for field in OFFICIAL_FIELDS):
                raise ValidationError(
                    "Veröffentlichte Mitteilungen können nicht geändert werden. Zum Ändern zuerst zurückziehen."
                )
        published = data.get("published_on")
        if published:
            before = self.initial.get("published_on") if self.instance.pk else None
            if before and before != published:
                for name in ("deadline", "public_until"):
                    if data.get(name) and name not in self.changed_data:
                        data[name] += published - before
            if data.get("kind") == Notice.Kind.BUILDING and not data.get("deadline") and "deadline" not in self.errors:
                data["deadline"] = published + timedelta(days=30)
            if (
                data.get("contains_personal_data")
                and not data.get("public_until")
                and "public_until" not in self.errors
            ):
                data["public_until"] = (data.get("deadline") or published) + timedelta(days=30)

        if self.user is not None and "is_published" in self.fields:
            previous = bool(self.instance.is_published) if self.instance.pk else False
            requested = bool(data.get("is_published"))
            if requested != previous:
                if not self.user.has_perm("notices.publish_notice"):
                    raise ValidationError("Sie haben keine Berechtigung zum Veröffentlichen oder Zurückziehen.")
                if requested and SiteConfig.load().four_eyes_notices:
                    if not self.instance.pk or self.instance.updated_by_id == self.user.pk:
                        raise ValidationError(
                            "Vier-Augen-Prinzip: Eine zweite Person muss diese Mitteilung veröffentlichen."
                        )
        return data


class NoticePublishForm(PublishDialogForm):
    form_before_template = "admin/notices/publish_dialog_before.html"

    def get_reviews(self, seen):
        notice = Notice.objects.filter(pk=self.object_id, contains_personal_data=False).first()
        return [Review.of(notice, seen=seen)] if notice else []

    def get_before_template_context(self, request, object_id=None):
        notice = Notice.objects.filter(pk=object_id).first()
        questions = [review.question for review in self.look() if review.question]
        return {"notice": notice, "questions": questions, "missing": self.is_bound and questions}


@admin.register(Notice)
class NoticeAdmin(PersonalDataCheckMixin, ContentAdmin):
    form = NoticeAdminForm
    pii_field, pii_no, pii_yes = "contains_personal_data", False, "on"
    list_display = [
        "title",
        "kind",
        "status_badge",
        "published_on",
        "deadline_display",
        "public_until",
        "personal_data_badge",
    ]
    list_filter = [NoticeStatusFilter, "kind", "contains_personal_data"]
    search_fields = ["title", "location"]
    date_hierarchy = "published_on"
    conditional_fields = {
        "applicant": "typeof kind === 'undefined' || kind == 'baugesuch'",
        "display_place": "typeof kind === 'undefined' || kind == 'baugesuch'",
    }
    actions_detail = ["publish_notice", "unpublish_notice"]
    fieldsets = [
        (None, {"fields": ["kind", "title", "applicant", "location", "display_place", "body"]}),
        (
            "Fristen & Datenschutz",
            {"fields": [("published_on", "deadline"), ("contains_personal_data", "public_until")]},
        ),
        ("Veröffentlichung", {"fields": ["is_published"]}),
    ]

    def get_form(self, request, obj=None, **kwargs):
        base_form = super().get_form(request, obj, **kwargs)

        class UserBoundNoticeForm(base_form):
            def __init__(self, *args, **kw):
                kw["user"] = request.user
                super().__init__(*args, **kw)

        return add_parcel_search(UserBoundNoticeForm)

    def get_view_on_site_url(self, obj=None):
        return obj.get_absolute_url() if obj and obj.publication_status() == "oeffentlich" else None

    def has_publish_permission(self, request, obj=None):
        return request.user.has_perm("notices.publish_notice")

    def _blocked_by_four_eyes(self, request, obj):
        if not SiteConfig.load().four_eyes_notices:
            return False
        if obj is None:
            return True
        return obj.updated_by_id == request.user.pk

    def get_readonly_fields(self, request, obj=None):
        readonly = list(super().get_readonly_fields(request, obj))
        if obj is not None and obj.is_published:
            for field in OFFICIAL_FIELDS:
                if field not in readonly:
                    readonly.append(field)
        for field in ("updated_by_display", "published_by_display"):
            if field not in readonly:
                readonly.append(field)
        cannot_publish = not self.has_publish_permission(request, obj)
        four_eyes_blocked = not (obj and obj.is_published) and self._blocked_by_four_eyes(request, obj)
        if cannot_publish or four_eyes_blocked:
            if "is_published" not in readonly:
                readonly.append("is_published")
        return readonly

    def get_fieldsets(self, request, obj=None):
        main_fields = ["kind", "title", "applicant", "location", "display_place", "body"]
        if obj is not None and obj.is_published and obj.kind != Notice.Kind.BUILDING:
            main_fields = ["kind", "title", "location", "body"]
        pub_fields = (
            ["is_published", ("updated_by_display", "published_by_display")] if obj is not None else ["is_published"]
        )
        fieldsets = [
            (None, {"fields": main_fields}),
            (
                "Fristen & Datenschutz",
                {"fields": [("published_on", "deadline"), ("contains_personal_data", "public_until")]},
            ),
            ("Veröffentlichung", {"fields": pub_fields}),
        ]
        if request.user.is_superuser or (obj is not None and obj.is_example):
            fieldsets.append(("Prototyp", {"classes": ["collapse"], "fields": ["is_example"]}))
        return fieldsets

    def get_changeform_initial_data(self, request):
        initial = super().get_changeform_initial_data(request)
        return {
            "kind": Notice.Kind.BUILDING,
            "published_on": timezone.localdate(),
            "contains_personal_data": True,
            "is_published": False,
            **initial,
        }

    def save_model(self, request, obj, form, change):
        previous = Notice.objects.filter(pk=obj.pk).first() if change and obj.pk else None
        was_published = bool(previous and previous.is_published)

        if was_published and any(getattr(obj, f) != getattr(previous, f) for f in OFFICIAL_FIELDS):
            raise PermissionDenied("Zum Ändern zuerst zurückziehen.")

        if not self.has_publish_permission(request, obj):
            obj.is_published = was_published
        elif obj.is_published and not was_published and self._blocked_by_four_eyes(request, previous):
            raise PermissionDenied

        obj.updated_by = request.user
        if obj.is_published and not was_published:
            obj.published_by = request.user
        elif not obj.is_published:
            obj.published_by = None

        super().save_model(request, obj, form, change)

    def get_status_banner(self, obj):
        status = obj.publication_status()
        label = STATUS_LABELS[status]
        deadline = f" Frist bis {obj.deadline:%d.%m.%Y}." if obj.deadline else ""
        variant = STATUS_VARIANTS[status]
        if status == "oeffentlich":
            if obj.public_until:
                text = f"Sichtbar bis {obj.public_until:%d.%m.%Y}, danach automatisch ausgeblendet."
            else:
                text = "Aktuell auf der Website sichtbar."
        elif status == "geplant":
            text = f"Wird ab {obj.published_on:%d.%m.%Y} automatisch auf der Website angezeigt."
        elif status == "abgelaufen":
            text = "Auf der Website nicht mehr sichtbar."
        elif SiteConfig.load().four_eyes_notices and obj.updated_by_id and obj.updated_by:
            text = f"Entwurf von {obj.updated_by.username}: muss von einer zweiten Person veröffentlicht werden."
        else:
            text = "Noch nicht auf der Website sichtbar."
        if obj.is_published:
            text = f"{text} Zum Ändern zuerst zurückziehen."
        return {"label": label, "variant": variant, "text": text + deadline}

    @display(description="Zuletzt bearbeitet von")
    def updated_by_display(self, obj):
        return obj.updated_by.username if obj.updated_by_id and obj.updated_by else "–"

    @display(description="Veröffentlicht von")
    def published_by_display(self, obj):
        return obj.published_by.username if obj.published_by_id and obj.published_by else "–"

    @display(
        description="Status",
        label={
            "Öffentlich": "success",
            "Geplant": "info",
            "Entwurf": "warning",
            "Abgelaufen": "danger",
        },
    )
    def status_badge(self, obj):
        return STATUS_LABELS[obj.publication_status()]

    @display(description="Frist", ordering="deadline")
    def deadline_display(self, obj):
        if not obj.deadline:
            return "-"
        days = obj.days_left
        if days is None:
            return obj.deadline.strftime("%d.%m.%Y")
        if days > 1:
            note = f"noch {days} Tage"
        elif days == 1:
            note = "noch 1 Tag"
        elif days == 0:
            note = "heute"
        else:
            note = "abgelaufen"
        return f"{obj.deadline:%d.%m.%Y} ({note})"

    @display(
        description="Datenschutz",
        label={
            "Personendaten": "info",
            "Ohne Personendaten": "default",
        },
    )
    def personal_data_badge(self, obj):
        return "Personendaten" if obj.contains_personal_data else "Ohne Personendaten"

    def get_actions_detail(self, request, object_id):
        actions = super().get_actions_detail(request, object_id)
        if not object_id:
            return actions
        notice = Notice.objects.filter(pk=object_id).first()
        if not notice:
            return actions
        hidden = {"publish_notice" if notice.is_published else "unpublish_notice"}
        if not notice.is_published and self._blocked_by_four_eyes(request, notice):
            hidden.add("publish_notice")
        hidden_names = {f"{self.model._meta.app_label}_{self.model._meta.model_name}_{name}" for name in hidden}
        return [a for a in actions if a.action_name not in hidden_names]

    @action(
        description="Jetzt veröffentlichen",
        icon="publish",
        variant=ActionVariant.SUCCESS,
        permissions=["publish"],
        dialog={
            "title": "Mitteilung veröffentlichen",
            "description": "Die Mitteilung wird gemäss Publikations- und Ablaufdatum sichtbar.",
            "form_class": NoticePublishForm,
            "form_submit_text": "Veröffentlichen",
        },
    )
    def publish_notice(self, request, form, object_id):
        if request.method != "POST":
            return HttpResponseNotAllowed(["POST"])
        if not request.user.has_perm("notices.publish_notice"):
            raise PermissionDenied
        notice = get_object_or_404(Notice, pk=object_id)
        if self._blocked_by_four_eyes(request, notice):
            raise PermissionDenied
        reviews = form.look()
        if not notice.contains_personal_data and not (reviews and reviews[0].covers(notice)):
            self.message_user(
                request, "Die Mitteilung wurde gerade geändert. Bitte noch einmal prüfen.", messages.ERROR
            )
            return action_redirect(request, reverse("admin:notices_notice_change", args=[notice.pk]))
        notice.is_published = True
        notice.published_by = request.user
        try:
            notice.full_clean()
        except ValidationError as exc:
            self.message_user(request, "; ".join(exc.messages), messages.ERROR)
            return action_redirect(request, reverse("admin:notices_notice_change", args=[notice.pk]))
        notice.save()
        if not notice.contains_personal_data:
            reviews[0].save(notice)
        self.message_user(request, f"Status: {STATUS_LABELS[notice.publication_status()]}.", messages.SUCCESS)
        return action_redirect(request, reverse("admin:notices_notice_change", args=[notice.pk]))

    @action(
        description="Zurückziehen",
        icon="unpublished",
        variant=ActionVariant.WARNING,
        permissions=["publish"],
        dialog={
            "title": "Mitteilung zurückziehen",
            "description": "Die Mitteilung wird sofort als Entwurf gespeichert und von der Website entfernt.",
            "form_submit_text": "Zurückziehen",
        },
    )
    def unpublish_notice(self, request, form, object_id):
        if request.method != "POST":
            return HttpResponseNotAllowed(["POST"])
        if not request.user.has_perm("notices.publish_notice"):
            raise PermissionDenied
        notice = get_object_or_404(Notice, pk=object_id)
        notice.is_published = False
        notice.published_by = None
        notice.save()
        self.message_user(request, "Mitteilung zurückgezogen.", messages.SUCCESS)
        return action_redirect(request, reverse("admin:notices_notice_change", args=[notice.pk]))
