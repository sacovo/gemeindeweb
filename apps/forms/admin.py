from urllib.parse import quote

from django import forms
from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Count, F, Q
from django.db.models.functions import Greatest
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404
from django.template.response import TemplateResponse
from django.urls import path, reverse
from django.utils import timezone
from django.utils.html import format_html
from unfold.admin import ModelAdmin, StackedInline
from unfold.decorators import action, display
from unfold.forms import PaginationInlineFormSet
from unfold.widgets import UnfoldAdminSelectWidget, UnfoldAdminTextareaWidget

from apps.core.admin import ContentAdmin, PersonalDataAdmin
from apps.core.personal_data import erase
from apps.pii import content
from apps.pii.review import LOOK, SEEN, review_change

from . import crypto
from .answers import file_size, show
from .export import to_csv
from .models import AccessLog, FormDefinition, FormField, Submission, Upload, purge

STATES = {
    "draft": ("Entwurf", "warning", "Noch nicht auf der Website sichtbar."),
    "early": ("Geplant", "info", ""),
    "open": ("Offen", "success", "Kann auf der Website ausgefüllt werden."),
    "closed": ("Geschlossen", "danger", ""),
    "full": ("Voll", "danger", ""),
}


class FieldForm(forms.ModelForm):
    """The condition is one list: question and answer together, so that nothing can be mistyped."""

    condition = forms.ChoiceField(
        label="Nur zeigen, wenn",
        required=False,
        widget=UnfoldAdminSelectWidget,
        help_text="Zur Wahl stehen gespeicherte Auswahlfelder. Neue zuerst speichern.",
    )

    class Meta:
        model = FormField
        fields = [
            "kind", "label", "help_text", "required", "options", "minimum", "maximum",
            "days", "autofill", "send_confirmation", "position",
        ]  # fmt: skip

    def __init__(self, *args, conditions=(), **kwargs):
        super().__init__(*args, **kwargs)
        own = f"{self.instance.pk}:"
        self.fields["condition"].choices = [("", "Immer zeigen")] + [
            c for c in conditions if not (self.instance.pk and c[0].startswith(own))
        ]
        if self.instance.show_if_id:
            self.initial["condition"] = f"{self.instance.show_if_id}:{self.instance.show_if_value}"

    def save(self, commit=True):
        pk, _, value = self.cleaned_data.get("condition", "").partition(":")
        self.instance.show_if_id = int(pk) if pk else None
        self.instance.show_if_value = value
        return super().save(commit)


class FieldFormSet(PaginationInlineFormSet):
    """Also asks about personal data, because only here title, texts and all fields are known together."""

    pii = pii_review = None

    def get_form_kwargs(self, index):
        if not hasattr(self, "_conditions"):
            fields = self.instance.fields.filter(kind__in=["choice", "multi"]) if self.instance.pk else []
            self._conditions = [(f"{f.pk}:{o}", f"{f.label}: {o}") for f in fields for o in f.option_list]
        return {**super().get_form_kwargs(index), "conditions": self._conditions}

    def clean(self):
        super().clean()
        rows = [f for f in self.forms if f.has_changed() or f.instance.pk]
        rows = [f for f in rows if getattr(f, "cleaned_data", None) and not f.cleaned_data.get("DELETE")]
        rows.sort(key=lambda f: (f.cleaned_data.get("position") is None, f.cleaned_data.get("position") or 0))
        if self.instance.is_published and not rows:
            raise ValidationError("Das Formular braucht mindestens ein Feld, bevor es veröffentlicht wird.")
        earlier = {}
        for place, row in enumerate(rows):
            row.cleaned_data["position"] = row.instance.position = place
            pk, _, value = (row.cleaned_data.get("condition") or "").partition(":")
            if pk and pk not in earlier:
                row.add_error("condition", "Dieses Auswahlfeld muss weiter oben stehen und bestehen bleiben.")
            elif pk and value not in earlier[pk]:
                row.add_error("condition", f"Die Antwort «{value}» gibt es dort nicht mehr.")
            if row.instance.pk and row.cleaned_data.get("kind") in ("choice", "multi"):
                earlier[str(row.instance.pk)] = row.instance.option_list
        marked = [r for r in rows if r.cleaned_data.get("send_confirmation") and r.cleaned_data.get("kind") == "email"]
        for row in marked[1:]:
            row.add_error("send_confirmation", "Die Bestätigung geht nur an eine Adresse.")
        if not any(row.errors for row in self.forms):
            self.check_personal_data([row.instance for row in rows])

    def check_personal_data(self, fields):
        texts = content.as_text(self.instance.pii_texts(fields))
        self.pii_review = review_change(self.instance, seen=self.data.getlist(SEEN), texts=texts)
        if self.pii_review and self.pii_review.question:
            self.pii = self.pii_review.question
            raise ValidationError(LOOK)


class FieldInline(StackedInline):
    model = FormField
    form = FieldForm
    formset = FieldFormSet
    fk_name = "form"
    extra = 0
    max_num = 60
    collapsible = True
    ordering_field = "position"
    fields = [
        ("kind", "required"),
        ("label", "help_text"),
        "options",
        ("minimum", "maximum"),
        "days",
        "autofill",
        "send_confirmation",
        "condition",
        "position",
    ]

    def formfield_for_dbfield(self, db_field, request, **kwargs):
        if db_field.name == "position":
            return forms.IntegerField(required=False, widget=forms.HiddenInput)
        field = super().formfield_for_dbfield(db_field, request, **kwargs)
        if db_field.name == "options":
            field.widget.attrs["rows"] = 5
        return field


@admin.register(FormDefinition)
class FormDefinitionAdmin(PersonalDataAdmin):
    list_display = ["title", "state_badge", "department", "entries", "open_until"]
    list_filter = ["is_published", "department"]
    search_fields = ["title"]
    prepopulated_fields = {"slug": ["title"]}
    autocomplete_fields = ["department"]
    inlines = [FieldInline]
    fieldsets = [
        (None, {"fields": [("title", "slug"), "intro", "department", "is_published"]}),
        ("Wann ist es offen?", {"fields": [("open_from", "open_until"), "max_entries"]}),
        ("Absenden", {"fields": ["check_step", "confirmation", "notify_email"]}),
        ("Datenschutz", {"fields": [("privacy", "keep_days"), ("personal_data", "delete_on")]}),
    ]

    class Media:
        js = ["js/forms-admin.js"]

    def pii_asks_in_form(self, obj):
        """FieldFormSet asks, together with the texts of the fields."""
        return False

    def formfield_for_dbfield(self, db_field, request, **kwargs):
        field = super().formfield_for_dbfield(db_field, request, **kwargs)
        if db_field.name in ("intro", "confirmation"):
            field.widget.attrs["rows"] = 3
        if db_field.name == "slug":
            field.label = "Adresse der Seite"
            field.help_text = "Entsteht aus dem Titel. Später nicht mehr ändern, sonst gehen Links verloren."
        if db_field.name == "personal_data":
            field.label = "Enthält der Text des Formulars Personendaten?"
            field.help_text = "Zum Beispiel den Namen einer Kontaktperson. Einträge zählen nicht dazu."
        if db_field.name == "delete_on":
            field.label = "Formular löschen am"
            field.help_text = "Ab diesem Tag nicht mehr öffentlich. Gelöscht wird es, sobald alle Einträge weg sind."
        return field

    def get_queryset(self, request):
        live = Q(submissions__delete_on__gt=timezone.localdate())
        new = live & Q(submissions__status="new")
        rows = super().get_queryset(request)
        return rows.annotate(live_count=Count("submissions", live), new_count=Count("submissions", new))

    @display(description="Stand", label={label: variant for label, variant, _ in STATES.values()})
    def state_badge(self, obj):
        return STATES[obj.state][0]

    @display(description="Einträge")
    def entries(self, obj):
        text = f"{obj.live_count}" + (f" ({obj.new_count} neu)" if obj.new_count else "")
        if obj.max_entries:
            text += f", {obj.entry_count} von {obj.max_entries} vergeben"
        if not obj.live_count:
            return text
        url = f"{reverse('admin:forms_submission_changelist')}?form__id__exact={obj.pk}"
        return format_html('<a href="{}" class="underline">{}</a>', url, text)

    def get_status_banner(self, obj):
        label, variant, text = STATES[obj.state]
        return {"label": label, "variant": variant, "text": text or obj.state_text}

    def get_deleted_objects(self, objs, request):
        """Overdue entries are invisible, so they must not block anything."""
        for obj in objs:
            purge(obj)
        return super().get_deleted_objects(objs, request)

    def delete_model(self, request, obj):
        # A date means that names may be in the title, so the history is cleared as well.
        erase(obj) if obj.delete_on else obj.delete()

    def delete_queryset(self, request, queryset):
        for obj in queryset:
            self.delete_model(request, obj)


class SubmissionForm(forms.ModelForm):
    note = forms.CharField(
        label="Interne Notiz",
        required=False,
        max_length=2000,
        widget=UnfoldAdminTextareaWidget(attrs={"rows": 3}),
        help_text="Nur für die Verwaltung. Wird mit dem Eintrag gelöscht.",
    )

    class Meta:
        model = Submission
        fields = ["status"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if "note" not in self.fields:
            return
        try:
            self.initial["note"] = self.instance.note
        except crypto.Unreadable:
            self.fields["note"].disabled = True
            self.fields["note"].help_text = "Nicht lesbar, weil der Schlüssel fehlt."

    def save(self, commit=True):
        if "note" in self.changed_data:
            self.instance.note = self.cleaned_data["note"]
        return super().save(commit)


@admin.register(Submission)
class SubmissionAdmin(ContentAdmin):
    """Reading always needs forms.view_submission. Django would also let people in who may only change or delete."""

    form = SubmissionForm
    list_display = ["reference_display", "form", "status_badge", "created_at", "delete_on"]
    list_filter = ["form", "status"]
    list_select_related = ["form"]
    search_fields = ["reference"]
    search_help_text = "Suche nach Referenznummer"
    date_hierarchy = "created_at"
    actions = ["export_csv"]
    fieldsets = [("Bearbeitung", {"fields": ["status", "note"]})]
    change_form_before_template = "admin/forms/submission_before.html"

    def has_view_permission(self, request, obj=None):
        return request.user.has_perm("forms.view_submission")

    def has_change_permission(self, request, obj=None):
        return self.has_view_permission(request) and super().has_change_permission(request, obj)

    def has_delete_permission(self, request, obj=None):
        return self.has_view_permission(request) and super().has_delete_permission(request, obj)

    def has_add_permission(self, request):
        return False

    def get_queryset(self, request):
        return super().get_queryset(request).live()

    def get_search_results(self, request, queryset, search_term):
        letters = "".join(c for c in search_term.upper() if c.isalnum())
        found = queryset.filter(reference__contains=letters) if letters else queryset.none()
        return (found if search_term else queryset), False

    @display(description="Referenznummer", ordering="reference")
    def reference_display(self, obj):
        return obj.reference_text

    @display(description="Stand", label={"Neu": "warning", "In Arbeit": "info", "Erledigt": "success"})
    def status_badge(self, obj):
        return obj.get_status_display()

    def get_urls(self):
        view = self.admin_site.admin_view(self.download_view)
        return [
            path("<int:object_id>/datei/<int:upload_id>/", view, name="forms_submission_file"),
            *super().get_urls(),
        ]

    # Reading one entry

    def render_change_form(self, request, context, *args, **kwargs):
        """The only place that shows answers. Whoever gets here has passed the permission check of Django."""
        entry = context.get("original")
        if entry:
            AccessLog.record(request.user, AccessLog.Action.OPENED, [entry])
            context.update(self.entry_context(entry))
        return super().render_change_form(request, context, *args, **kwargs)

    def entry_context(self, entry):
        uploads = {}
        for upload in entry.uploads.defer("content_encrypted"):
            uploads.setdefault(upload.field_key, []).append(upload)
        rows = []
        try:
            answers = entry.answers
            for field in entry.definition["fields"]:
                if field["key"] not in answers:
                    continue
                files = [
                    {
                        "name": u.name,
                        "size": file_size(u.size),
                        "url": reverse("admin:forms_submission_file", args=[entry.pk, u.pk]),
                    }
                    for u in uploads.get(field["key"], [])
                ]
                text = show(field["kind"], answers[field["key"]])
                rows.append({"label": field["label"], "text": text, "kind": field["kind"], "files": files})
        except crypto.Unreadable:
            rows = None
        return {
            "entry": entry,
            "entry_rows": rows,
            "entry_log": AccessLog.objects.filter(reference=entry.reference)[:20],
        }

    def download_view(self, request, object_id, upload_id):
        if not self.has_view_permission(request):
            raise PermissionDenied
        entry = get_object_or_404(self.get_queryset(request), pk=object_id)
        upload = get_object_or_404(Upload, pk=upload_id, submission=entry)
        try:
            name, content = upload.name, crypto.decrypt(upload.content_encrypted)
        except crypto.Unreadable as error:
            raise Http404("FORMS_KEY does not fit") from error
        AccessLog.record(request.user, AccessLog.Action.FILE, [entry])
        return attachment(content, upload.content_type, name)

    # Export

    @action(description="Als CSV exportieren", permissions=["view"])
    def export_csv(self, request, queryset):
        """Two steps, because the copy leaves the protected area and nobody deletes it automatically."""
        entries = list(queryset.select_related("form").order_by("created_at"))
        if not entries:
            return None
        if len({e.form_id for e in entries}) > 1:
            self.message_user(request, "Bitte nur Einträge eines einzigen Formulars wählen.", messages.ERROR)
            return None
        due = min(e.delete_on for e in entries)
        if "bestaetigt" not in request.POST:
            context = {
                **self.admin_site.each_context(request),
                "title": "Einträge exportieren",
                "opts": self.model._meta,
                "entries": entries,
                "form_title": entries[0].form.title,
                "due": due,
                "action": request.POST.get("action"),
            }
            return TemplateResponse(request, "admin/forms/export.html", context)
        try:
            content = to_csv(entries)
        except crypto.Unreadable:
            self.message_user(request, "Nicht lesbar: Der Schlüssel FORMS_KEY passt nicht.", messages.ERROR)
            return None
        AccessLog.record(request.user, AccessLog.Action.EXPORTED, entries)
        name = f"{entries[0].form.slug}_loeschen-bis-{due:%Y-%m-%d}.csv"
        return attachment(content.encode(), "text/csv; charset=utf-8", name)

    # Deleting by hand

    def delete_model(self, request, obj):
        AccessLog.record(request.user, AccessLog.Action.DELETED, [obj])
        # A place that is given back is free again. Automatic deletion leaves the count alone.
        FormDefinition.objects.filter(pk=obj.form_id).update(entry_count=Greatest(F("entry_count") - 1, 0))
        erase(obj)

    def delete_queryset(self, request, queryset):
        for obj in queryset:
            self.delete_model(request, obj)


@admin.register(AccessLog)
class AccessLogAdmin(ModelAdmin):
    list_display = ["at", "username", "action", "reference_display"]
    list_filter = ["action"]
    search_fields = ["reference", "username"]

    @display(description="Referenznummer")
    def reference_display(self, obj):
        return obj.reference_text

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


def attachment(content, content_type, name):
    ascii_name = name.encode("ascii", "replace").decode().replace("?", "_").replace('"', "_")
    return HttpResponse(
        content,
        content_type=content_type,
        headers={
            "Content-Disposition": f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(name)}",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'; sandbox",
            "Cache-Control": "private, no-store",
        },
    )
