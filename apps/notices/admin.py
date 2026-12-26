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
from unfold.forms import BaseDialogForm

from apps.core.admin import ContentAdmin, action_redirect

from .models import Notice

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

    def __init__(self, *args, **kwargs):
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
        published = data.get("published_on")
        if not published:
            return data
        before = self.initial.get("published_on") if self.instance.pk else None
        if before and before != published:
            for name in ("deadline", "public_until"):
                if data.get(name) and name not in self.changed_data:
                    data[name] += published - before
        if data.get("kind") == Notice.Kind.BUILDING and not data.get("deadline") and "deadline" not in self.errors:
            data["deadline"] = published + timedelta(days=30)
        if data.get("contains_personal_data") and not data.get("public_until") and "public_until" not in self.errors:
            data["public_until"] = (data.get("deadline") or published) + timedelta(days=30)
        return data


class NoticePublishForm(BaseDialogForm):
    form_before_template = "admin/notices/publish_dialog_before.html"

    def get_before_template_context(self, request, object_id=None):
        notice = Notice.objects.filter(pk=object_id).first()
        return {"notice": notice}


@admin.register(Notice)
class NoticeAdmin(ContentAdmin):
    form = NoticeAdminForm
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
        "applicant": "kind == 'baugesuch'",
        "display_place": "kind == 'baugesuch'",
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

    def get_fieldsets(self, request, obj=None):
        fieldsets = list(super().get_fieldsets(request, obj))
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
        else:
            text = "Noch nicht auf der Website sichtbar."
        return {"label": label, "variant": variant, "text": text + deadline}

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
        hidden = "publish_notice" if notice.is_published else "unpublish_notice"
        hidden_name = f"{self.model._meta.app_label}_{self.model._meta.model_name}_{hidden}"
        return [a for a in actions if a.action_name != hidden_name]

    @action(
        description="Jetzt veröffentlichen",
        icon="publish",
        variant=ActionVariant.SUCCESS,
        permissions=["notices.change_notice"],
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
        if not request.user.has_perm("notices.change_notice"):
            raise PermissionDenied
        notice = get_object_or_404(Notice, pk=object_id)
        notice.is_published = True
        try:
            notice.full_clean()
        except ValidationError as exc:
            self.message_user(request, "; ".join(exc.messages), messages.ERROR)
            return action_redirect(request, reverse("admin:notices_notice_change", args=[notice.pk]))
        notice.save()
        self.message_user(request, f"Status: {STATUS_LABELS[notice.publication_status()]}.", messages.SUCCESS)
        return action_redirect(request, reverse("admin:notices_notice_change", args=[notice.pk]))

    @action(
        description="Zurückziehen",
        icon="unpublished",
        variant=ActionVariant.WARNING,
        permissions=["notices.change_notice"],
        dialog={
            "title": "Mitteilung zurückziehen",
            "description": "Die Mitteilung wird sofort als Entwurf gespeichert und von der Website entfernt.",
            "form_submit_text": "Zurückziehen",
        },
    )
    def unpublish_notice(self, request, form, object_id):
        if request.method != "POST":
            return HttpResponseNotAllowed(["POST"])
        if not request.user.has_perm("notices.change_notice"):
            raise PermissionDenied
        notice = get_object_or_404(Notice, pk=object_id)
        notice.is_published = False
        notice.save()
        self.message_user(request, "Mitteilung zurückgezogen.", messages.SUCCESS)
        return action_redirect(request, reverse("admin:notices_notice_change", args=[notice.pk]))
