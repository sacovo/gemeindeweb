from django.contrib import admin, messages
from django.contrib.contenttypes.models import ContentType
from django.urls import reverse
from django.utils.html import format_html
from unfold.admin import ModelAdmin
from unfold.decorators import display

from . import content
from .forms import with_check
from .models import Hint
from .review import ANSWER, FLAGGED

NOTHING = "Prüfung auf Personendaten: nichts gefunden. Sie ersetzt Ihren Blick nicht."
RULES_ONLY = " Nur mit festen Regeln geprüft, das Sprachmodell war nicht rechtzeitig bereit."


class PersonalDataCheckMixin:
    """For a ModelAdmin with the question: "Nein" comes back once if the texts look like personal data."""

    change_form_before_template = "admin/pii/form_before.html"
    pii_field, pii_no, pii_yes = "personal_data", "no", "yes"

    def pii_asks_in_form(self, obj):
        """False if the question belongs somewhere else, for example to publishing."""
        return True

    def get_form(self, request, obj=None, change=False, **kwargs):
        form = super().get_form(request, obj, change=change, **kwargs)
        return with_check(form, self.pii_field, self.pii_no) if self.pii_asks_in_form(obj) else form

    def get_formsets_with_inlines(self, request, obj=None):
        for formset, inline in super().get_formsets_with_inlines(request, obj):
            formset.form = with_check(formset.form)
            yield formset, inline

    def changeform_view(self, request, object_id=None, form_url="", extra_context=None):
        answer = request.POST.get(ANSWER) if request.method == "POST" else None
        if answer in ("yes", "no"):
            # The buttons below the question. After a yes the form comes back and asks for the date.
            request.POST = request.POST.copy()
            for prefix in request.POST.getlist(FLAGGED):
                field, value = (f"{prefix}-personal_data", answer) if prefix else (self.pii_field, None)
                value = value or (self.pii_yes if answer == "yes" else self.pii_no)
                if value is False:
                    request.POST.pop(field, None)
                else:
                    request.POST[field] = value
        return super().changeform_view(request, object_id, form_url, extra_context)

    def render_change_form(self, request, context, *args, **kwargs):
        form = context["adminform"].form
        holders = [form]
        for formset in context.get("inline_admin_formsets", ()):
            holders += [formset.formset, *formset.formset.forms]
        warnings = [h.pii for h in holders if getattr(h, "pii", None)]
        if not warnings and not form.is_bound and (pending := self.pii_pending(context.get("original"))):
            warnings = [pending]
        if warnings:
            context["pii_warnings"] = warnings
            if len(context.get("errors") or ()) <= len(warnings):
                # The question is not a mistake that somebody has to correct.
                context["errors"] = None
            # Which button was pressed first stays the same after the extra click.
            context["pii_button"] = next(
                (n for n in ("_continue", "_addanother", "_saveasnew") if n in request.POST), "_save"
            )
        return super().render_change_form(request, context, *args, **kwargs)

    def pii_pending(self, obj):
        """A question that is open since the object was saved."""
        return None

    def save_related(self, request, form, formsets, change):
        super().save_related(request, form, formsets, change)
        holders = [(form, form.instance)]
        for formset in formsets:
            holders += [(formset, formset.instance), *((f, f.instance) for f in formset.forms)]
        for holder, obj in holders:
            if not obj.pk:
                continue
            review = getattr(holder, "pii_review", None)
            if review:
                review.save(obj)
                if obj is form.instance:
                    self.pii_all_clear(request, review)
            elif self.pii_field in getattr(holder, "changed_data", ()):
                Hint.objects.for_object(obj).delete()

    def pii_all_clear(self, request, review):
        if not review.checks:
            messages.info(request, NOTHING + RULES_ONLY * review.model_failed)


def allowed_types(request):
    """Only content the person may edit."""
    models = {rows.model for rows in content.unclear()}
    return [
        ContentType.objects.get_for_model(model).pk
        for model in models
        if request.user.has_perm(f"{model._meta.app_label}.change_{model._meta.model_name}")
    ]


def can_view_hints(request):
    return request.user.is_active and request.user.is_staff and bool(allowed_types(request))


def open_hints(request):
    return Hint.objects.open().filter(content_type__in=allowed_types(request))


def edit_url(obj, request=None):
    """Where the answer can be changed: the form of the object, or of what it belongs to."""
    own = getattr(obj, "pii_admin_url", None)
    if own:
        return own(request)
    if admin.site.is_registered(type(obj)):
        return reverse(f"admin:{obj._meta.app_label}_{obj._meta.model_name}_change", args=[obj.pk])
    for field in obj._meta.concrete_fields:
        if field.many_to_one and admin.site.is_registered(field.related_model) and getattr(obj, field.name):
            return edit_url(getattr(obj, field.name), request)
    return ""


@admin.register(Hint)
class HintAdmin(ModelAdmin):
    """The list to work through. Titles come from the content itself and are not stored here."""

    list_display = ["kind", "found", "checked_at"]
    list_display_links = None
    list_per_page = 50
    actions = ["mark_seen"]
    list_before_template = "admin/pii/list_before.html"

    def get_queryset(self, request):
        return open_hints(request).select_related("content_type").prefetch_related("content")

    @admin.action(description="Als geprüft markieren")
    def mark_seen(self, request, queryset):
        """The answer of the content stays as it is. The hint returns if more is found later."""
        for hint in queryset:
            hint.confirmed_counts = {**hint.counts, "unread": int(hint.is_unread)}
            hint.is_open = False
            hint.save()
        self.message_user(request, "Markiert. Die Antwort beim Inhalt bleibt, wie sie ist.", messages.SUCCESS)

    def get_list_display(self, request):
        @display(description="Inhalt")
        def open_content(hint):
            if not hint.content:
                return "Gelöscht"
            url = edit_url(hint.content, request)
            return format_html('<a href="{}" class="underline">{}</a>', url, hint.content) if url else str(hint.content)

        return [open_content, *super().get_list_display(request)]

    @display(description="Art")
    def kind(self, hint):
        return hint.content_type.model_class()._meta.verbose_name

    @display(description="Wahrscheinlich enthalten")
    def found(self, hint):
        return hint.summary()

    def has_module_permission(self, request):
        return self.has_view_permission(request)

    def has_view_permission(self, request, obj=None):
        return can_view_hints(request)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
