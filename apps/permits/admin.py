from datetime import timedelta

from django import forms
from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.http import HttpResponse, HttpResponseNotAllowed, HttpResponseRedirect, StreamingHttpResponse
from django.shortcuts import get_object_or_404
from django.urls import path, reverse
from django.utils import timezone
from unfold.admin import ModelAdmin, StackedInline
from unfold.decorators import action, display
from unfold.enums import ActionVariant
from unfold.forms import BaseDialogForm
from unfold.widgets import UnfoldAdminTextareaWidget

from apps.core.admin import ContentAdmin, action_redirect
from apps.forms import crypto
from apps.forms.answers import file_size
from apps.forms.models import AccessLog
from apps.notices.models import Notice
from apps.precheck.engine import changes_since

from . import archive, services, steps, storage
from .models import DocumentRequest, Dossier, Mail, PermitSettings, ProjectKind, Requirement, expiry
from .views import download, harden

VARIANTS = {"Neu": "warning", "In Prüfung": "info", "Unterlagen verlangt": "info", "Erledigt": "success"}


class PermitSettingsForm(forms.ModelForm):
    class Meta:
        model = PermitSettings
        fields = ["level"]
        widgets = {"level": forms.RadioSelect}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if "level" in self.fields:
            self.fields["level"].choices = PermitSettings.Level.choices
        if "postal_address" in self.fields:
            self.fields["postal_address"].widget.attrs["rows"] = 4


@admin.register(PermitSettings)
class PermitSettingsAdmin(ModelAdmin):
    form = PermitSettingsForm
    autocomplete_fields = ["service"]
    conditional_fields = {"portal_url": "use_portal"}
    fieldsets = [
        ("Weg", {"fields": ["level", "use_portal", "portal_url", "service"]}),
        ("Unterschriebenes Gesuch", {"fields": ["postal_address", "copies"]}),
        ("Bauverwaltung", {"fields": ["notify_email", "display_place", "keep_days"]}),
    ]

    def changelist_view(self, request, extra_context=None):
        if not self.has_view_or_change_permission(request):
            raise PermissionDenied
        conf = PermitSettings.load()
        if conf.pk is None:
            conf.save()
        return HttpResponseRedirect(reverse("admin:permits_permitsettings_change", args=[1]))

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


class RequirementInline(StackedInline):
    model = Requirement
    extra = 0
    collapsible = True
    ordering_field = "position"
    fields = [("name", "needed"), "help_text", ("who_helps", "is_plan"), "position"]


@admin.register(ProjectKind)
class ProjectKindAdmin(ContentAdmin):
    list_display = ["name", "examples", "is_active", "checked_badge"]
    ordering_field = "position"
    hide_ordering_field = True
    inlines = [RequirementInline]
    fields = ["name", "examples", ("is_active", "checked_on")]

    @display(description="Liste", label={"Vorschlag": "warning", "Geprüft": "success"})
    def checked_badge(self, obj):
        return "Geprüft" if obj.checked_on else "Vorschlag"

    def get_status_banner(self, obj):
        if obj.checked_on:
            return {"label": "Geprüft", "variant": "success", "text": f"Geprüft am {obj.checked_on:%d.%m.%Y}."}
        text = "Diese Liste ist ein Vorschlag. Prüfen Sie die Unterlagen und tragen Sie das Datum ein."
        return {"label": "Vorschlag", "variant": "warning", "text": text}


class RequestDocumentsForm(BaseDialogForm):
    text = forms.CharField(
        label="Was brauchen Sie noch?",
        max_length=2000,
        widget=UnfoldAdminTextareaWidget(attrs={"rows": 5}),
        help_text="Die Person liest es hinter ihrem Link. In der E-Mail steht nur der Link.",
    )


class HandoverForm(BaseDialogForm):
    without_download = forms.BooleanField(
        label="Niemand hat das Dossier heruntergeladen. Trotzdem bestätigen und später löschen.", required=False
    )

    def __init__(self, request, object_id=None, *args, **kwargs):
        super().__init__(request, object_id, *args, **kwargs)
        self.downloaded = Dossier.objects.filter(pk=object_id, downloaded_at__isnull=False).exists()
        if self.downloaded:
            del self.fields["without_download"]

    def clean(self):
        data = super().clean()
        if not self.downloaded and not data.get("without_download"):
            raise ValidationError("Laden Sie das Dossier zuerst herunter, oder kreuzen Sie das Feld an.")
        return data


class DossierForm(forms.ModelForm):
    note = forms.CharField(
        label="Interne Notiz",
        required=False,
        max_length=4000,
        widget=UnfoldAdminTextareaWidget(attrs={"rows": 3}),
        help_text="Nur für die Verwaltung. Wird mit dem Dossier gelöscht.",
    )

    class Meta:
        model = Dossier
        fields = ["status", "signed_on"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if "status" in self.fields:
            self.fields["status"].choices = [c for c in Dossier.Status.choices if c[0] != Dossier.Status.DRAFT]
        if "note" not in self.fields:
            return
        try:
            self.initial["note"] = self.instance.note
        except crypto.Unreadable:
            self.fields["note"].disabled = True
            self.fields["note"].help_text = "Nicht lesbar, weil der Schlüssel fehlt."

    def clean_signed_on(self):
        day = self.cleaned_data["signed_on"]
        if day and day > timezone.localdate():
            raise ValidationError("Das Datum liegt in der Zukunft.")
        return day

    def save(self, commit=True):
        if "note" in self.changed_data:
            self.instance.note = self.cleaned_data["note"]
        return super().save(commit)


@admin.register(Dossier)
class DossierAdmin(ContentAdmin):
    """Reading always needs permits.view_dossier. Drafts are not shown: they belong to the people who write them."""

    form = DossierForm
    list_display = ["reference_display", "level", "status_badge", "submitted_at", "signed_on", "handover_display"]
    list_filter = ["status", "level"]
    search_fields = ["reference"]
    search_help_text = "Suche nach Referenznummer"
    date_hierarchy = "submitted_at"
    fieldsets = [("Bearbeitung", {"fields": [("status", "signed_on"), "note"]})]
    change_form_before_template = "admin/permits/dossier_before.html"
    actions_detail = ["request_documents", "draft_notice", "confirm_handover"]

    def has_view_permission(self, request, obj=None):
        return request.user.has_perm("permits.view_dossier")

    def has_change_permission(self, request, obj=None):
        return self.has_view_permission(request) and super().has_change_permission(request, obj)

    def has_notice_permission(self, request, obj=None):
        return self.has_view_permission(request) and request.user.has_perm("notices.add_notice")

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        """Dossiers end by handing them over, so that none disappears by a slip."""
        return False

    def get_queryset(self, request):
        return super().get_queryset(request).received()

    def get_search_results(self, request, queryset, search_term):
        letters = "".join(c for c in search_term.upper() if c.isalnum())
        found = queryset.filter(reference__contains=letters) if letters else queryset.none()
        return (found if search_term else queryset), False

    @display(description="Referenznummer", ordering="reference")
    def reference_display(self, obj):
        return obj.reference_text

    @display(description="Stand", label=VARIANTS)
    def status_badge(self, obj):
        return obj.get_status_display()

    @display(description="Übergabe", label={"Offen": "default", "Heruntergeladen": "info", "Nicht geladen": "danger"})
    def handover_display(self, obj):
        if not obj.handed_over_on:
            return "Heruntergeladen" if obj.downloaded_at else "Offen"
        if not obj.downloaded_at:
            return "Nicht geladen"
        return f"Übergeben, gelöscht am {obj.delete_on:%d.%m.%Y}"

    def get_urls(self):
        wrap = self.admin_site.admin_view
        return [
            path("<int:pk>/zip/", wrap(self.zip_view), name="permits_dossier_zip"),
            path("<int:pk>/pdf/<int:number>/", wrap(self.pdf_view), name="permits_dossier_pdf"),
            path("<int:pk>/datei/<uuid:file_pk>/", wrap(self.file_view), name="permits_dossier_file"),
            *super().get_urls(),
        ]

    def get_actions_detail(self, request, object_id):
        actions = super().get_actions_detail(request, object_id)
        dossier = Dossier.objects.filter(pk=object_id).first() if object_id else None
        if not dossier:
            return actions
        hidden = set()
        if not dossier.is_application:
            hidden.add("draft_notice")
        if dossier.handed_over_on:
            hidden.add("confirm_handover")
        names = {f"permits_dossier_{name}" for name in hidden}
        return [a for a in actions if a.action_name not in names]

    # Reading

    def render_change_form(self, request, context, *args, **kwargs):
        dossier = context.get("original")
        if dossier:
            AccessLog.record(request.user, AccessLog.Action.OPENED, [dossier])
            context.update(self.dossier_context(dossier))
        return super().render_change_form(request, context, *args, **kwargs)

    def dossier_context(self, dossier):
        try:
            entries = []
            for snapshot in dossier.snapshots.all():
                content, unchanged = services.read_snapshot(snapshot)
                rows = [{**f, "size": file_size(f["size"])} for f in content["files"]]
                changes = changes_since(content.get("precheck"))
                entries.append(
                    {
                        "snapshot": snapshot,
                        "content": content,
                        "files": rows,
                        "unchanged": unchanged,
                        "changes": changes,
                    }
                )
            asked = [{"text": r.text, "at": r.created_at, "answered": r.answered_at} for r in dossier.requests.all()]
        except crypto.Unreadable:
            entries, asked = None, []
        return {
            "dossier": dossier,
            "entries": entries,
            "asked": asked,
            "conf": PermitSettings.load(),
            "log": AccessLog.objects.filter(reference=dossier.reference)[:20],
        }

    def _get(self, request, pk):
        if not self.has_view_permission(request):
            raise PermissionDenied
        return get_object_or_404(self.get_queryset(request), pk=pk)

    def _unreadable(self, request, dossier):
        text = "Nicht lesbar: Der Schlüssel FORMS_KEY passt nicht, oder eine Datei fehlt auf dem Server."
        self.message_user(request, text, messages.ERROR)
        return HttpResponseRedirect(reverse("admin:permits_dossier_change", args=[dossier.pk]))

    def file_view(self, request, pk, file_pk):
        dossier = self._get(request, pk)
        file = get_object_or_404(dossier.files.filter(is_sent=True), pk=file_pk)
        try:
            response = download(file)
        except crypto.Unreadable:
            return self._unreadable(request, dossier)
        AccessLog.record(request.user, AccessLog.Action.FILE, [dossier])
        return response

    def pdf_view(self, request, pk, number):
        dossier = self._get(request, pk)
        snapshot = get_object_or_404(dossier.snapshots, number=number)
        try:
            content = crypto.decrypt(snapshot.pdf_encrypted)
        except crypto.Unreadable:
            return self._unreadable(request, dossier)
        AccessLog.record(request.user, AccessLog.Action.FILE, [dossier])
        return harden(HttpResponse(content, content_type="application/pdf"), f"{dossier}_{number}.pdf")

    def zip_view(self, request, pk):
        dossier = self._get(request, pk)
        files = list(dossier.files.filter(is_sent=True))
        try:
            contents = [services.read_snapshot(s)[0] for s in dossier.snapshots.all()]
            if not all(storage.is_whole(f) for f in files):
                raise crypto.Unreadable
        except crypto.Unreadable:
            return self._unreadable(request, dossier)
        AccessLog.record(request.user, AccessLog.Action.EXPORTED, [dossier])
        response = StreamingHttpResponse(archive.stream(dossier, contents, files), content_type="application/zip")
        return harden(response, f"{'Baugesuch' if dossier.is_application else 'Voranfrage'}_{dossier}.zip")

    # Acting

    def _back(self, request, pk):
        return action_redirect(request, reverse("admin:permits_dossier_change", args=[pk]))

    @action(
        description="Unterlagen verlangen",
        icon="forward_to_inbox",
        permissions=["change"],
        dialog={
            "title": "Unterlagen verlangen",
            "description": "Die Person erhält eine E-Mail mit ihrem Link.",
            "form_class": RequestDocumentsForm,
            "form_submit_text": "Senden",
        },
    )
    def request_documents(self, request, form, object_id):
        if request.method != "POST":
            return HttpResponseNotAllowed(["POST"])
        if not self.has_change_permission(request):
            raise PermissionDenied
        with transaction.atomic():
            dossier = get_object_or_404(self.get_queryset(request).select_for_update(), pk=object_id)
            if dossier.handed_over_on:
                self.message_user(request, "Das Dossier ist schon übergeben.", messages.ERROR)
                return self._back(request, dossier.pk)
            entry = DocumentRequest(dossier=dossier)
            entry.text = form.cleaned_data["text"]
            entry.save()
            dossier.status, dossier.link_until = Dossier.Status.WAITING, expiry(60)
            dossier.save()
            services.tell(dossier, Mail.Kind.REQUEST)
        self.message_user(request, "Gesendet. Die Person hat 60 Tage Zeit, der Link gilt so lange.", messages.SUCCESS)
        return self._back(request, dossier.pk)

    @action(
        description="Übergabe bestätigen",
        icon="move_to_inbox",
        variant=ActionVariant.WARNING,
        permissions=["change"],
        dialog={
            "title": "Übergabe bestätigen",
            "description": "Das Dossier liegt in Ihrem eigenen System. Hier wird es nach der Frist gelöscht.",
            "form_class": HandoverForm,
            "form_submit_text": "Bestätigen",
        },
    )
    def confirm_handover(self, request, form, object_id):
        if request.method != "POST":
            return HttpResponseNotAllowed(["POST"])
        if not self.has_change_permission(request):
            raise PermissionDenied
        today = timezone.localdate()
        due = today + timedelta(days=PermitSettings.load().keep_days)
        rows = self.get_queryset(request).filter(pk=object_id, handed_over_on=None)
        if rows.update(handed_over_on=today, delete_on=due, status=Dossier.Status.DONE):
            self.message_user(request, f"Bestätigt. Hier wird es am {due:%d.%m.%Y} gelöscht.", messages.SUCCESS)
        return self._back(request, object_id)

    @action(
        description="Mitteilung entwerfen",
        icon="gavel",
        permissions=["notice"],
        dialog={
            "title": "Amtliche Mitteilung entwerfen",
            "description": "Bauherrschaft, Standort und Auflageort werden übernommen. Veröffentlicht wird nichts.",
            "form_submit_text": "Entwurf anlegen",
        },
    )
    def draft_notice(self, request, form, object_id):
        if request.method != "POST":
            return HttpResponseNotAllowed(["POST"])
        if not self.has_notice_permission(request):
            raise PermissionDenied
        with transaction.atomic():
            dossier = get_object_or_404(self.get_queryset(request).filter(level=2).select_for_update(), pk=object_id)
            if not dossier.notice_id:
                try:
                    notice = notice_for(dossier, request.user)
                    notice.full_clean()
                except crypto.Unreadable:
                    self.message_user(request, "Nicht lesbar, weil der Schlüssel fehlt.", messages.ERROR)
                    return self._back(request, object_id)
                except ValidationError as error:
                    self.message_user(request, " ".join(error.messages), messages.ERROR)
                    return self._back(request, object_id)
                notice.save()
                Dossier.objects.filter(pk=dossier.pk).update(notice=notice)
                dossier.notice = notice
                AccessLog.record(request.user, AccessLog.Action.EXPORTED, [dossier])
        self.message_user(request, "Entwurf angelegt. Prüfen Sie Text und Daten, bevor Sie ihn veröffentlichen.")
        if request.user.has_perm("notices.view_notice") or request.user.has_perm("notices.change_notice"):
            return action_redirect(request, reverse("admin:notices_notice_change", args=[dossier.notice_id]))
        return self._back(request, object_id)


def notice_for(dossier, user):
    """A draft with what the dossier says. Dates and wording stay with the clerk."""
    values = steps.values(dossier)
    address = values.get("adresse") or {}
    town = f"{address.get('plz', '')} {address.get('ort', '')}".strip()
    names = ", ".join([values.get("name", ""), *steps.lines(values.get("weitere"))])
    applicant = ", ".join(filter(None, [names, address.get("strasse"), town]))
    conf, today = PermitSettings.load(), timezone.localdate()
    return Notice(
        kind=Notice.Kind.BUILDING,
        title=values.get("titel", "")[:200],
        applicant=applicant[:200],
        location=steps.location(dossier)[:200],
        display_place=(conf.display_place or conf.office)[:200],
        published_on=today,
        deadline=today + timedelta(days=30),
        contains_personal_data=True,
        public_until=today + timedelta(days=60),
        is_published=False,
        updated_by=user,
    )
