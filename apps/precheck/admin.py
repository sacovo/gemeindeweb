from django import forms
from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import models, transaction
from django.forms.models import BaseInlineFormSet
from django.http import HttpResponseNotAllowed
from django.shortcuts import get_object_or_404
from django.urls import reverse
from django.utils import timezone
from unfold.admin import StackedInline
from unfold.decorators import action, display
from unfold.enums import ActionVariant
from unfold.forms import BaseDialogForm
from unfold.widgets import UnfoldAdminTextareaWidget

from apps.core.admin import ContentAdmin, action_redirect
from apps.services.admin import SafeCheckboxSelectMultipleWidget

from .models import Measure, Rule, Zone

SHORT = {models.TextField: {"widget": UnfoldAdminTextareaWidget(attrs={"rows": 2})}}


class RuleFormSet(BaseInlineFormSet):
    def clean(self):
        super().clean()
        seen = set()
        for form in self.forms:
            data = getattr(form, "cleaned_data", None) or {}
            if not data.get("measure") or data.get("DELETE"):
                continue
            for kind in data.get("kinds") or []:
                if (data["measure"].pk, kind.pk) in seen:
                    text = f"Für «{kind}» gibt es schon eine Regel zum Mass «{data['measure']}»."
                    form.add_error("kinds", text)
                    raise ValidationError(text)
                seen.add((data["measure"].pk, kind.pk))


class RuleInline(StackedInline):
    model = Rule
    formset = RuleFormSet
    extra = 0
    collapsible = True
    ordering_field = "position"
    fields = [
        ("measure", "comparison"),
        ("minimum", "maximum"),
        "allowed",
        "kinds",
        ("article", "url"),
        "measured",
        "position",
    ]
    formfield_overrides = SHORT

    def get_queryset(self, request):
        return super().get_queryset(request).select_related("measure", "zone").prefetch_related("kinds")

    def formfield_for_manytomany(self, db_field, request, **kwargs):
        if db_field.name == "kinds":
            kwargs["widget"] = SafeCheckboxSelectMultipleWidget()
        return super().formfield_for_manytomany(db_field, request, **kwargs)


class ConfirmForm(BaseDialogForm):
    checked_on = forms.DateField(
        label="Regeln geprüft am",
        initial=timezone.localdate,
        widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}),
    )
    # What the clerk had on screen
    seen = forms.CharField(widget=forms.HiddenInput, required=False)
    confirmed = forms.BooleanField(
        label="Alle Zahlen, Artikel und Erklärungen dieser Zone stimmen mit der gültigen Bauordnung überein."
    )

    def __init__(self, request, object_id=None, *args, **kwargs):
        super().__init__(request, object_id, *args, **kwargs)
        self.zone = Zone.objects.filter(pk=object_id).first()
        if not self.is_bound and self.zone:
            self.fields["seen"].initial = self.zone.fingerprint()

    def clean_checked_on(self):
        day = self.cleaned_data["checked_on"]
        if day > timezone.localdate():
            raise ValidationError("Das Datum liegt in der Zukunft.")
        return day

    def clean(self):
        data = super().clean()
        if self.zone and data.get("seen") != self.zone.fingerprint():
            raise ValidationError("Jemand hat die Regeln inzwischen geändert. Laden Sie die Seite neu.")
        return data


@admin.register(Zone)
class ZoneAdmin(ContentAdmin):
    list_display = ["name", "code", "type_codes", "rule_count", "checked_badge"]
    ordering_field = "position"
    hide_ordering_field = True
    inlines = [RuleInline]
    fields = [("name", "code"), "type_codes", "aliases", "url"]
    formfield_overrides = {**ContentAdmin.formfield_overrides, **SHORT}
    actions_detail = ["confirm_rules"]

    @display(description="Regeln")
    def rule_count(self, obj):
        return obj.rules.count()

    @display(description="Stand", label={"Nicht geprüft": "warning", "Geprüft": "success"})
    def checked_badge(self, obj):
        return "Geprüft" if obj.is_checked else "Nicht geprüft"

    def get_status_banner(self, obj):
        if obj.is_checked:
            text = f"Geprüft am {obj.checked_on:%d.%m.%Y}. Die Website vergleicht mit diesen Regeln."
            return {"label": "Geprüft", "variant": "success", "text": text}
        text = "Die Website zeigt für diese Zone nichts an, bis Sie die Regeln als geprüft bestätigen."
        return {"label": "Nicht geprüft", "variant": "warning", "text": text}

    def save_related(self, request, form, formsets, change):
        super().save_related(request, form, formsets, change)
        zone = Zone.objects.get(pk=form.instance.pk)
        if zone.withdraw_if_changed():
            text = "Die Regeln haben sich geändert. Bitte prüfen und bestätigen Sie sie neu."
            self.message_user(request, text, messages.WARNING)

    @action(
        description="Regeln als geprüft bestätigen",
        icon="verified",
        variant=ActionVariant.PRIMARY,
        permissions=["change"],
        dialog={
            "title": "Regeln als geprüft bestätigen",
            "description": "Danach vergleicht die Website mit diesen Regeln. Jede Änderung hebt die Bestätigung auf.",
            "form_class": ConfirmForm,
            "form_submit_text": "Bestätigen",
        },
    )
    def confirm_rules(self, request, form, object_id):
        if request.method != "POST":
            return HttpResponseNotAllowed(["POST"])
        if not self.has_change_permission(request):
            raise PermissionDenied
        with transaction.atomic():
            zone = get_object_or_404(Zone.objects.select_for_update(), pk=object_id)
            if zone.fingerprint() == form.cleaned_data["seen"]:
                zone.confirm(form.cleaned_data["checked_on"])
                self.message_user(request, f"Bestätigt. «{zone}» ist jetzt auf der Website.", messages.SUCCESS)
        return action_redirect(request, reverse("admin:precheck_zone_change", args=[object_id]))


@admin.register(Measure)
class MeasureAdmin(ContentAdmin):
    """Names and explanations. The set itself is fixed, because each one needs its own question."""

    list_display = ["name", "explanation"]
    formfield_overrides = SHORT

    def get_fields(self, request, obj=None):
        fields = ["name", "explanation"]
        if obj and obj.kind.ratio:
            fields.append("as_percent")
        if obj and obj.kind.choice:
            fields.append("options")
        return [*fields, "slope_matters"]

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        zones = [z for z in Zone.objects.filter(rules__measure=obj).distinct() if z.withdraw_if_changed()]
        if zones:
            names = ", ".join(map(str, zones))
            self.message_user(request, f"Bitte neu prüfen und bestätigen: {names}.", messages.WARNING)
