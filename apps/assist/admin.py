import secrets

from django import forms
from django.conf import settings
from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import Http404, HttpResponse, HttpResponseNotAllowed, HttpResponseRedirect
from django.shortcuts import get_object_or_404
from django.template.response import TemplateResponse
from django.urls import path, reverse
from django.utils.html import escape
from unfold.admin import ModelAdmin
from unfold.decorators import display
from unfold.widgets import UnfoldAdminTextareaWidget

from apps.pii.check import check_text
from apps.politics.models import Business

from . import summary
from .gateway import REASONS, Answer, DataClass, is_released
from .models import AssistSettings, CalendarImport, CalendarPage, Call, Region, Release, ReleaseLog, Role
from .nav import can_read_calendar
from .tasks import suggest_summary
from .waste import forms as waste_forms
from .waste import imports, plans, review
from .waste.groups import Group
from .waste.source import Unreadable

State = CalendarImport.State


class SuperuserAdmin(ModelAdmin):
    """Settings and logs of the AI help. No permission can be given for them, only superusers get in."""

    actions = None

    class Media:
        css = {"all": ["assist/assist.css"]}

    def _allowed(self, request):
        return request.user.is_active and request.user.is_staff and request.user.is_superuser

    def has_module_permission(self, request):
        return self._allowed(request)

    def has_view_permission(self, request, obj=None):
        return self._allowed(request)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(AssistSettings)
class AssistSettingsAdmin(SuperuserAdmin):
    change_form_before_template = "admin/assist/settings_before.html"
    fieldsets = [
        (None, {"fields": ["is_on"]}),
        ("Anbieter für Texte", {"fields": ["region", "address", "model"]}),
        ("Dokumentleser", {"fields": ["reader_on", "reader_region", "reader_address", "reader_model"]}),
        ("Grenzen", {"fields": ["monthly_requests", "monthly_tokens", "public_elsewhere"]}),
    ]
    conditional_fields = {
        "reader_region": "reader_on == true",
        "reader_address": "reader_on == true",
        "reader_model": "reader_on == true",
    }

    def has_change_permission(self, request, obj=None):
        return self._allowed(request)

    def get_urls(self):
        view = self.admin_site.admin_view(summary_view)
        return [path("zusammenfassung/<int:pk>/", view, name="assist_summary"), *super().get_urls()]

    def changelist_view(self, request, extra_context=None):
        if not self._allowed(request):
            raise PermissionDenied
        AssistSettings.objects.get_or_create(pk=1)
        return HttpResponseRedirect(reverse("admin:assist_assistsettings_change", args=[1]))

    def changeform_view(self, request, object_id=None, form_url="", extra_context=None):
        config = AssistSettings.load()
        requests, tokens = Call.objects.used()
        context = {
            "used": {"requests": requests, "tokens": tokens},
            "config": config,
            "keys": [
                ("Anbieter für Texte", "AI_API_KEY", bool(settings.AI_API_KEY), bool(config.writer.key)),
                ("Dokumentleser", "MISTRAL_API_KEY", bool(settings.AI_READER_KEY), bool(config.reader.key)),
            ],
            "releases": [
                {
                    "role": role.label,
                    "target": config.target(role),
                    "release": (release := Release.objects.filter(role=role).first()),
                    "problem": release.problem(config.target(role)) if release else "",
                    "possible": config.target(role).region in (Region.SWISS, Region.EU),
                    "url": reverse("admin:assist_release_release", args=[role.value]),
                }
                for role in Role
                if role == Role.WRITER or config.reader_on
            ],
        }
        return super().changeform_view(request, object_id, form_url, {**(extra_context or {}), **context})

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        before = set(Release.objects.filter(withdrawn_at=None).values_list("role", flat=True))
        Release.withdraw_moved(obj, request.user)
        if before - set(Release.objects.filter(withdrawn_at=None).values_list("role", flat=True)):
            self.message_user(
                request, "Adresse oder Land haben geändert. Die Freigabe ist zurückgezogen.", messages.WARNING
            )


class SummaryForm(forms.Form):
    summary = forms.CharField(
        label="Worum geht es?", max_length=1500, widget=UnfoldAdminTextareaWidget(attrs={"rows": 7}), required=False
    )


def summary_view(request, pk):
    """A suggestion next to an empty field. Only what the clerk writes or takes over is saved."""
    if not request.user.has_perm("politics.change_business"):
        raise PermissionDenied
    business = get_object_or_404(Business.objects.not_expired(), pk=pk)
    back = reverse("admin:politics_business_change", args=[pk])
    if business.summary.strip():
        messages.info(request, "Dieses Geschäft hat schon eine Kurzbeschreibung.")
        return HttpResponseRedirect(back)
    token = request.GET.get("auftrag", "")
    form = SummaryForm(request.POST or None)
    if request.method == "POST" and "ask" in request.POST:
        token = secrets.token_urlsafe(16)
        try:
            suggest_summary.delay(pk, request.user.pk, token)
        except Exception:  # the queue is not reachable, whatever the reason
            messages.error(request, "Der Auftrag konnte nicht gestartet werden. Schreiben Sie den Text selbst.")
            return HttpResponseRedirect(request.path)
        return HttpResponseRedirect(f"{request.path}?auftrag={token}")
    result = summary.result(token) if token else None
    if result and result.get("business") != pk:
        raise Http404
    if request.method == "POST" and "take" in request.POST and result and result.get("sentences"):
        form = SummaryForm(initial={"summary": " ".join(result["sentences"])})
    elif request.method == "POST" and form.is_valid():
        text = form.cleaned_data["summary"].strip()
        check = check_text(text)
        if not text:
            form.add_error("summary", "Das Feld ist noch leer.")
        elif check.level == "warning" and business.personal_data == "no":
            form.add_error("summary", f"{check.message} Ändern Sie den Text, oder speichern Sie ihn beim Geschäft.")
        else:
            business.summary = "".join(f"<p>{escape(part)}</p>" for part in text.split("\n") if part.strip())
            business.save(update_fields=["summary"])
            messages.success(request, "Kurzbeschreibung gespeichert.")
            return HttpResponseRedirect(back)
    config = AssistSettings.load()
    context = {
        **admin.site.each_context(request),
        "title": "Kurzbeschreibung",
        "business": business,
        "back": back,
        "form": form,
        "token": token,
        "result": result,
        "writer": str(config.writer) if config.is_ready else "",
        "has_text": bool(summary.document_text(business)) if not token else True,
        "media": forms.Media(css={"all": ["pages/editor.css", "assist/assist.css"]}),
    }
    response = TemplateResponse(request, "assist/summary.html", context)
    if token and not result and request.method == "GET":
        response["Refresh"] = "3"
    return response


class ReleaseForm(forms.ModelForm):
    class Meta:
        model = Release
        fields = [
            "level",
            "signed_on",
            "valid_until",
            "filed_at",
            "no_training",
            "storage",
            "storage_days",
            "places_checked_on",
            "assessed_on",
            "assessed_by",
        ]

    def clean(self):
        data = super().clean()
        if self.errors:
            return data
        for name, value in data.items():
            setattr(self.instance, name, value)
        for name in self.instance.missing():
            text = "Bitte angeben. Ohne diese Angabe gibt es keine Freigabe."
            if data.get(name) and name not in ("no_training",):
                text = "Dieses Datum liegt in der Zukunft."
            self.add_error(name, text)
        return data


@admin.register(Release)
class ReleaseAdmin(SuperuserAdmin):
    """One page per provider. Saving releases, one button withdraws."""

    form = ReleaseForm
    list_display = ["role", "level", "valid_until", "state"]
    change_form_before_template = "admin/assist/release_before.html"
    change_form_outer_after_template = "admin/assist/release_after.html"
    fieldsets = [
        (None, {"fields": ["level"]}),
        ("Vertrag", {"fields": ["signed_on", "valid_until", "filed_at", "no_training"]}),
        ("Speicherung", {"fields": ["storage", "storage_days"]}),
        ("Prüfung", {"fields": ["places_checked_on", "assessed_on", "assessed_by"]}),
    ]
    conditional_fields = {"storage_days": "storage == 'days'"}

    def has_change_permission(self, request, obj=None):
        return self._allowed(request)

    def has_add_permission(self, request):
        return self._allowed(request) and hasattr(request, "release_role")

    @display(description="Stand")
    def state(self, obj):
        return obj.problem(AssistSettings.load().target(obj.role)) or "Gilt"

    def get_urls(self):
        view = self.admin_site.admin_view
        return [
            path("anbieter/<str:role>/", view(self.release), name="assist_release_release"),
            path("<int:object_id>/zurueckziehen/", view(self.withdraw), name="assist_release_withdraw"),
            *super().get_urls(),
        ]

    def release(self, request, role):
        if not self._allowed(request):
            raise PermissionDenied
        if role not in Role.values:
            raise Http404
        if AssistSettings.load().target(role).region not in (Region.SWISS, Region.EU):
            self.message_user(
                request, "Freigeben lässt sich nur ein Anbieter in der Schweiz oder der EU.", messages.ERROR
            )
            return HttpResponseRedirect(reverse("admin:assist_assistsettings_changelist"))
        request.release_role = role
        existing = Release.objects.filter(role=role).first()
        return self.changeform_view(request, str(existing.pk) if existing else None)

    def changeform_view(self, request, object_id=None, form_url="", extra_context=None):
        existing = Release.objects.filter(pk=object_id).first() if object_id else None
        role = existing.role if existing else getattr(request, "release_role", None)
        if not role:
            raise Http404
        config = AssistSettings.load()
        context = {
            "target": config.target(role),
            "role": Role(role).label,
            "problem": existing.problem(config.target(role)) if existing else "",
        }
        return super().changeform_view(request, object_id, form_url, {**(extra_context or {}), **context})

    def save_model(self, request, obj, form, change):
        if not self._allowed(request):
            raise PermissionDenied
        if not obj.role:
            obj.role = request.release_role
        target = AssistSettings.load().target(obj.role)
        if target.region not in (Region.SWISS, Region.EU):
            raise PermissionDenied
        renewed = not change or bool(obj.withdrawn_at) or (obj.address, obj.region) != (target.url, target.region)
        obj.address, obj.region, obj.withdrawn_at = target.url, target.region, None
        super().save_model(request, obj, form, change)
        names = [str(Release._meta.get_field(name).verbose_name) for name in form.changed_data]
        ReleaseLog.objects.create(
            user=request.user,
            role=obj.role,
            action=ReleaseLog.Action.RELEASED if renewed else ReleaseLog.Action.CHANGED,
            detail=f"{target}: {obj.get_level_display()}. Vertrag bis {obj.valid_until:%d.%m.%Y}."
            + (f" Geändert: {', '.join(names)}." if names and not renewed else ""),
        )

    def _done(self):
        return HttpResponseRedirect(reverse("admin:assist_assistsettings_changelist"))

    def response_add(self, request, obj, post_url_continue=None):
        self.message_user(request, "Freigabe gespeichert.", messages.SUCCESS)
        return self._done()

    def response_change(self, request, obj):
        return self.response_add(request, obj)

    def withdraw(self, request, object_id):
        if request.method != "POST":
            return HttpResponseNotAllowed(["POST"])
        if not self._allowed(request):
            raise PermissionDenied
        get_object_or_404(Release, pk=object_id).withdraw(request.user, "Von Hand zurückgezogen")
        self.message_user(request, "Zurückgezogen. Es geht nur noch Öffentliches an diesen Anbieter.", messages.SUCCESS)
        return self._done()


@admin.register(ReleaseLog)
class ReleaseLogAdmin(SuperuserAdmin):
    list_display = ["at", "role", "action", "detail", "user"]
    list_filter = ["role", "action"]


@admin.register(Call)
class CallAdmin(SuperuserAdmin):
    list_display = [
        "at",
        "task",
        "host",
        "model",
        "region",
        "data_class",
        "size",
        "tokens",
        "result_badge",
        "why",
        "user",
    ]
    list_filter = ["result", "task", "region"]
    date_hierarchy = "at"

    @display(description="Tokens")
    def tokens(self, obj):
        return f"{obj.pages} Seiten" if obj.pages else f"{obj.tokens_in} + {obj.tokens_out}"

    @display(
        description="Ergebnis",
        label={"Beantwortet": "success", "Fehlgeschlagen": "danger", "Nicht gesendet": "warning", "Unterwegs": "info"},
    )
    def result_badge(self, obj):
        return obj.get_result_display()

    @display(description="Grund")
    def why(self, obj):
        return REASONS.get(obj.reason, "").split(". ")[0] or "-"


@admin.register(CalendarImport)
class CalendarImportAdmin(ModelAdmin):
    list_display = ["year", "state_badge", "origin", "created_at", "created_by"]
    list_display_links = ["year"]
    actions = None
    list_before_template = "admin/assist/list_before.html"

    class Media:
        css = {"all": ["pages/editor.css", "assist/assist.css"]}

    @display(
        description="Stand",
        label={
            "Zu prüfen": "warning",
            "Übernommen": "success",
            "Rückgängig gemacht": "default",
            "Wird gelesen": "info",
            "Frage offen": "warning",
        },
    )
    def state_badge(self, obj):
        return obj.get_state_display()

    def has_module_permission(self, request):
        return can_read_calendar(request)

    def has_view_permission(self, request, obj=None):
        return can_read_calendar(request)

    def has_add_permission(self, request):
        return can_read_calendar(request)

    def has_change_permission(self, request, obj=None):
        return can_read_calendar(request)

    def has_delete_permission(self, request, obj=None):
        return False

    def get_queryset(self, request):
        return super().get_queryset(request).defer("document", "source", "groups", "before", "after")

    def get_urls(self):
        def view(function):
            def guarded(request, *args, **kwargs):
                if not can_read_calendar(request):
                    raise PermissionDenied
                return function(request, *args, **kwargs)

            return self.admin_site.admin_view(guarded)

        base, name = "<int:pk>/", "assist_calendarimport_"
        return [
            path("add/", view(self.start), name=f"{name}add"),
            path(f"{base}change/", view(self.show), name=f"{name}change"),
            path(f"{base}dokumentleser/", view(self.ask_reader), name=f"{name}reader"),
            path(f"{base}weiter/", view(self.go_on), name=f"{name}go_on"),
            path(f"{base}uebernehmen/", view(self.apply), name=f"{name}apply"),
            path(f"{base}rueckgaengig/", view(self.undo), name=f"{name}undo"),
            path(f"{base}eintrag/neu/", view(self.edit), name=f"{name}add_group"),
            path(f"{base}eintrag/<int:index>/", view(self.edit), name=f"{name}edit_group"),
            path(f"{base}seite/<int:number>/", view(self.page), name=f"{name}page"),
            *super().get_urls(),
        ]

    # Pages

    def respond(self, request, template, title, **context):
        context = {
            **self.admin_site.each_context(request),
            "opts": self.model._meta,
            "title": title,
            "media": self.media,
            **context,
        }
        return TemplateResponse(request, f"assist/{template}.html", context)

    def to(self, entry, name="change", *args):
        return HttpResponseRedirect(reverse(f"admin:assist_calendarimport_{name}", args=[entry.pk, *args]))

    def start(self, request):
        config = AssistSettings.load()
        reader = str(config.reader) if config.reader_is_ready else ""
        which = request.POST.get("way") if request.method == "POST" else None
        pdf = waste_forms.PdfForm(
            request.POST if which == "pdf" else None, request.FILES if which == "pdf" else None, reader=reader
        )
        text = waste_forms.TextForm(request.POST if which == "text" else None, prefix="text")
        hand = waste_forms.YearForm(request.POST if which == "hand" else None, prefix="hand")
        if which == "pdf" and pdf.is_valid():
            data = pdf.cleaned_data
            try:
                entry = imports.start_pdf(
                    data["file"].read(),
                    year=data["year"],
                    answer=data["personal"],
                    user=request.user,
                    use_reader=data.get("use_reader", False),
                )
                request.session[f"assist-answer-{entry.pk}"] = data["personal"]
                return self.to(entry)
            except Unreadable as error:
                pdf.add_error("file", f"{error} Oben können Sie die Termine eintippen oder als Liste einfügen.")
        elif which == "text" and text.is_valid():
            return self.to(
                imports.start_text(text.cleaned_data["text"], year=text.cleaned_data["year"], user=request.user)
            )
        elif which == "hand" and hand.is_valid():
            return self.to(imports.start_by_hand(year=hand.cleaned_data["year"], user=request.user))
        writer = str(config.writer) if config.is_ready else ""
        return self.respond(
            request, "start", "Neuer Abfallkalender", pdf=pdf, text=text, hand=hand, writer=writer, reader=reader
        )

    def _entry(self, pk):
        return get_object_or_404(CalendarImport, pk=pk)

    def show(self, request, pk):
        entry = self._entry(pk)
        if entry.state == State.READING:
            response = self.respond(request, "reading", f"{entry}", entry=entry, writer=AssistSettings.load())
            response["Refresh"] = "4"
            return response
        if entry.state == State.ASKING:
            return self.to(entry, "reader")
        look, quiet, applied, rest = review.build(entry)
        last = CalendarImport.last_applied()
        return self.respond(
            request,
            "review",
            f"{entry}",
            entry=entry,
            look=[card for card in look if card.level],
            compare=[card for card in look if not card.level],
            quiet=quiet,
            applied=applied,
            rest=rest,
            pages=list(entry.pages.values_list("number", flat=True)),
            is_open=entry.state in (State.REVIEW, State.APPLIED),
            can_undo=last is not None and last.pk == entry.pk and bool(entry.before),
            changed=plans.changed_since(entry) if last is not None and last.pk == entry.pk else [],
        )

    def _answer(self, request, entry):
        """What the clerk said at the upload. Somebody else going on with it counts as no answer."""
        if entry.has_personal_data:
            return request.session.get(f"assist-answer-{entry.pk}", Answer.SENSITIVE)
        return Answer.NO

    def ask_reader(self, request, pk):
        entry = self._entry(pk)
        if entry.state != State.ASKING:
            return self.to(entry)
        config = AssistSettings.load()
        form = waste_forms.ReaderForm(request.POST or None)
        # With a recorded release the clerk has less to confirm.
        if is_released(DataClass.INTERNAL, Role.READER):
            del form.fields["is_public"]
        if not entry.is_scan or is_released(DataClass.PERSONAL, Role.READER):
            del form.fields["seen"]
        if request.method == "POST" and form.is_valid():
            if not config.reader_is_ready:
                self.message_user(request, "Der Dokumentleser ist ausgeschaltet.", messages.ERROR)
            elif not all(form.cleaned_data.values()):
                form.add_error(None, "Bitte bestätigen, oder ohne Dokumentleser weitergehen.")
            else:
                imports.read_document(
                    entry,
                    is_public=form.cleaned_data.get("is_public", False),
                    seen_by_clerk=form.cleaned_data.get("seen", False),
                    answer=self._answer(request, entry),
                )
                return self.to(entry)
        return self.respond(
            request,
            "ask_reader",
            f"{entry}",
            entry=entry,
            form=form,
            reader=config.reader,
            lines=len(entry.source.get("lines", [])),
            warnings=entry.source.get("warnings", []),
        )

    def go_on(self, request, pk):
        """Without the document reader, or without waiting any longer."""
        if request.method != "POST":
            return HttpResponseNotAllowed(["POST"])
        entry = self._entry(pk)
        if entry.state == State.ASKING:
            imports.without_reader(entry, self._answer(request, entry))
        elif entry.state == State.READING:
            imports.give_up_waiting(entry)
        return self.to(entry)

    def apply(self, request, pk):
        if request.method != "POST":
            return HttpResponseNotAllowed(["POST"])
        entry = self._entry(pk)
        chosen = dict(value.rsplit("|", 1) for value in request.POST.getlist("group") if "|" in value)
        keep = {tuple(value.rsplit("|", 1)) for value in request.POST.getlist("keep") if "|" in value}
        if not chosen:
            self.message_user(request, "Bitte mindestens einen Eintrag ankreuzen.", messages.WARNING)
            return self.to(entry)
        try:
            done = plans.apply(entry.pk, chosen, keep_moves=keep)
        except plans.Stale as error:
            self.message_user(request, f"Nichts geändert. {error}", messages.ERROR)
            return self.to(entry)
        if done:
            names = ", ".join(f"{group.title} ({len(group.days())} Tage)" for group in done)
            self.message_user(request, f"Übernommen: {names}.", messages.SUCCESS)
            self.log_change(request, entry, f"Übernommen: {names}"[:500])
        return self.to(entry)

    def undo(self, request, pk):
        if request.method != "POST":
            return HttpResponseNotAllowed(["POST"])
        entry = self._entry(pk)
        try:
            plans.undo(entry.pk, even_if_changed="changed" in request.POST)
        except plans.Stale as error:
            self.message_user(request, str(error), messages.ERROR)
            return self.to(entry)
        self.log_change(request, entry, "Rückgängig gemacht")
        self.message_user(request, "Rückgängig gemacht. Die früheren Sammelpläne gelten wieder.", messages.SUCCESS)
        return self.to(entry)

    def edit(self, request, pk, index=None):
        entry = self._entry(pk)
        if entry.state not in (State.REVIEW, State.APPLIED):
            return self.to(entry)
        groups = [Group(**data) for data in entry.groups]
        if index is not None and (index >= len(groups) or groups[index].applied):
            return self.to(entry)
        group = groups[index] if index is not None else None
        mark = plans.seal(group, entry.year) if group else ""
        main, weekly, exceptions = waste_forms.initial(group) if group else ({}, [], [])
        if not group and request.GET.get("abfallart", "").isdigit():
            main = {"waste_type": int(request.GET["abfallart"])}
        data = request.POST if request.method == "POST" else None
        form = waste_forms.GroupForm(data, initial=main, year=entry.year)
        weeks = waste_forms.WeeklyFormSet(data, initial=weekly, prefix="woche")
        moves = waste_forms.ExceptionFormSet(data, initial=exceptions, prefix="ausnahme")
        if data is not None and "remove" in data and group:
            self._replace(entry.pk, index, None, mark)
            self.message_user(request, f"Eintrag {group.title} entfernt.", messages.SUCCESS)
            return self.to(entry)
        if data is not None and all([form.is_valid(), weeks.is_valid(), moves.is_valid()]):
            new = waste_forms.to_group(form, weeks, moves, entry.year, group)
            if any(g.key == new.key for i, g in enumerate(groups) if i != index):
                form.add_error("waste_type", "Dafür gibt es schon einen Eintrag. Bearbeiten Sie jenen.")
            elif not new.days():
                form.add_error("dates", "Bitte einen Wochentag oder einzelne Sammeltage angeben.")
            elif not self._replace(entry.pk, index, new, data.get("mark", "")):
                form.add_error(None, "Der Eintrag wurde inzwischen geändert. Bitte neu öffnen.")
            else:
                self.message_user(request, f"Eintrag {new.title} gespeichert, noch nicht übernommen.", messages.SUCCESS)
                return self.to(entry)
        lines = [line for line in entry.source.get("lines", []) if group and line["number"] in group.lines]
        return self.respond(
            request,
            "edit",
            group.title if group else "Neuer Eintrag",
            entry=entry,
            # Not "group": the admin's own templates use that name
            can_remove=group is not None,
            form=form,
            weeks=weeks,
            moves=moves,
            mark=data.get("mark", "") if data is not None else mark,
            lines=lines,
        )

    @staticmethod
    @transaction.atomic
    def _replace(pk, index, new, mark):
        entry = CalendarImport.objects.select_for_update().get(pk=pk)
        groups = [Group(**data) for data in entry.groups]
        if index is None:
            groups.append(new)
        elif index >= len(groups) or groups[index].applied or plans.seal(groups[index], entry.year) != mark:
            return False
        elif new:
            groups[index] = new
        else:
            del groups[index]
        entry.groups = [group.data() for group in groups]
        entry.save(update_fields=["groups"])
        return True

    def page(self, request, pk, number):
        page = get_object_or_404(CalendarPage, calendar_id=pk, number=number)
        response = HttpResponse(bytes(page.image), content_type="image/jpeg")
        response["Cache-Control"] = "private, max-age=600"
        response["X-Content-Type-Options"] = "nosniff"
        return response
