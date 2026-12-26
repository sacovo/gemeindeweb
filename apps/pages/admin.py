from datetime import timedelta

from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Q
from django.http import Http404, HttpResponseNotAllowed, HttpResponseRedirect, JsonResponse
from django.shortcuts import get_object_or_404
from django.template.response import TemplateResponse
from django.urls import path, reverse
from django.utils import timezone
from django.utils.html import format_html, format_html_join
from django.utils.safestring import mark_safe
from django.views.decorators.http import require_GET, require_POST
from unfold.decorators import action, display
from unfold.widgets import UnfoldAdminTextareaWidget

from apps.core.admin import PersonalDataAdmin
from apps.core.models import SiteConfig
from apps.core.personal_data import forget_traces
from apps.pii import content
from apps.pii.models import Hint
from apps.pii.review import ANSWER, LOOK, SEEN, Review
from apps.search.models import SearchEntry

from .blocks import switched_off, texts_of
from .compare import compare
from .forms import MediaForm, MediaUploadForm, MoveForm, PageForm, PublishForm, date_field
from .models import Media, Page, PageVersion, empty_content
from .usage import pages_with_gone_files, usage_map, usage_of
from .views import SHARE_SECONDS, file_response, share_token

STATES = {
    "oeffentlich": ("Öffentlich", "success"),
    "geplant": ("Geplant", "info"),
    "entwurf": ("Entwurf", "warning"),
    "zurueckgezogen": ("Zurückgezogen", "default"),
    "abgelaufen": ("Abgelaufen", "danger"),
}


class StateFilter(admin.SimpleListFilter):
    title = "Status"
    parameter_name = "status"

    def lookups(self, request, model_admin):
        return [(key, label) for key, (label, _) in STATES.items()]

    def queryset(self, request, queryset):
        if self.value() not in STATES:
            return queryset
        return queryset.filter(pk__in=[p.pk for p in queryset.with_versions() if p.state == self.value()])


class ReviewFilter(admin.SimpleListFilter):
    title = "Prüfung"
    parameter_name = "pruefung"

    def lookups(self, request, model_admin):
        return [("offen", "Nicht geprüft oder älter als ein Jahr")]

    def queryset(self, request, queryset):
        if self.value() != "offen":
            return queryset
        return queryset.filter(Q(reviewed_on=None) | Q(reviewed_on__lt=timezone.localdate() - timedelta(days=365)))


@admin.register(Page)
class PageAdmin(PersonalDataAdmin):
    form = PageForm
    list_display = ["tree_title", "state_badge", "section_name", "department", "updated_at", "reviewed_on"]
    list_display_links = ["tree_title"]
    list_filter = [StateFilter, "section", "department", ReviewFilter]
    list_select_related = ["department"]
    list_before_template = "pages/admin/gone_files.html"
    search_fields = ["title", "menu_title", "keywords"]
    autocomplete_fields = ["department"]
    list_per_page = 200
    actions = None
    actions_detail = [
        "show_preview",
        "show_versions",
        {"title": "Mehr", "icon": "more_horiz", "items": ["change_address", "withdraw"]},
    ]
    change_form_before_template = "pages/admin/change_before.html"

    class Media:
        css = {"all": ["unfold/forms/css/trix/trix.css", "pages/editor.css"]}
        js = ["unfold/forms/js/trix/trix.js", "pages/editor.js"]

    # Who may do what

    def has_publish_permission(self, request, obj=None):
        return request.user.has_perm("pages.publish_page")

    def pii_asks_in_form(self, obj):
        """Drafts are never held up. Publishing asks."""
        return False

    def has_change_permission(self, request, obj=None):
        allowed = super().has_change_permission(request, obj)
        return allowed and not (isinstance(obj, Page) and obj.is_expired)

    def has_delete_permission(self, request, obj=None):
        """What the public knows can only be removed by those who may publish, and not while it is public."""
        allowed = super().has_delete_permission(request, obj)
        if allowed and isinstance(obj, Page) and obj.was_published:
            return self.has_publish_permission(request) and obj.live_since is None
        return allowed

    def may_move(self, request, page):
        """Moving takes the pages below along, so one public page among them is enough."""
        if not self.has_change_permission(request, page):
            return False
        public = any(p.was_published for p in [page, *page.descendants()])
        return self.has_publish_permission(request) or not public

    # List

    def get_queryset(self, request):
        return super().get_queryset(request).with_versions()

    def get_ordering(self, request):
        return Page.tree_order()

    def changelist_view(self, request, extra_context=None):
        return super().changelist_view(request, {"gone_files": pages_with_gone_files(), **(extra_context or {})})

    @display(description="Seite", ordering="path")
    def tree_title(self, obj):
        return format_html('<span class="tree tree-{}">{}</span>', obj.level, obj.menu_title or obj.title)

    @display(description="Status", label={label: variant for label, variant in STATES.values()})
    def state_badge(self, obj):
        return STATES[obj.state][0]

    @display(description="Bereich", ordering="section")
    def section_name(self, obj):
        return obj.get_section_display()

    # Form

    def get_fieldsets(self, request, obj=None):
        settings = ["menu_title", "department", "keywords", "reviewed_on"]
        fieldsets = [(None, {"fields": ["title", "summary"] if obj else ["title", "place", "summary"]})]
        fieldsets.append(("Inhalt", {"fields": ["blocks"]}))
        fieldsets.append(("Angaben zur Seite", {"fields": settings}))
        if not (obj and obj.was_published):
            # Afterwards the answer belongs to what is public, so it can only change by publishing.
            fieldsets.append(("Personendaten", {"fields": ["personal_data", "delete_on"]}))
        return fieldsets

    def get_form(self, request, obj=None, change=False, **kwargs):
        form = super().get_form(request, obj, change=change, **kwargs)
        if obj:
            form.base_fields.pop("place", None)
        return form

    def get_status_banner(self, obj):
        label, variant = STATES[obj.state]
        live, upcoming = obj.live_version(), obj.next_version()
        text = "Noch nicht auf der Website. Nur Sie und Ihre Kolleginnen und Kollegen sehen die Seite."
        if live:
            text = f"Version {live.number}, veröffentlicht am {timezone.localtime(live.created_at):%d.%m.%Y}."
            if live.public_until:
                text += f" Sichtbar bis {live.public_until:%d.%m.%Y}."
            if obj.has_changes and not upcoming:
                text += " Ihr Entwurf enthält Änderungen, die noch nicht öffentlich sind."
        if upcoming:
            planned = f"Version {upcoming.number} erscheint am {upcoming.public_from:%d.%m.%Y}."
            text = f"{text} {planned}" if live else planned
        elif obj.state == "zurueckgezogen":
            text = "Nicht mehr auf der Website. Der Entwurf und alle Versionen sind noch da."
        elif obj.state == "abgelaufen":
            text = "Nicht mehr auf der Website, das Enddatum ist vorbei."
        if obj.is_expired:
            text = "Nicht mehr öffentlich. Die Seite wird in der nächsten Nacht mit allen Versionen gelöscht."
        elif obj.personal_data == "yes":
            text += f" Personendaten: Die Seite wird am {obj.delete_on:%d.%m.%Y} gelöscht."
        if obj.restored_from:
            text += (
                f" Dieser Entwurf stammt aus {obj.restored_from} mit Personendaten"
                f" und wird am {obj.restored_from.delete_on:%d.%m.%Y} geleert,"
                " wenn Sie ihn nicht vorher veröffentlichen."
            )
        return {"label": label, "variant": variant, "text": text}

    def get_view_on_site_url(self, obj=None):
        return obj.path if obj and obj.live_version() else None

    def render_change_form(self, request, context, add=False, change=False, form_url="", obj=None):
        form = context["adminform"].form
        context.update(
            conflict=getattr(form, "conflict", None),
            may_publish=self.has_publish_permission(request),
            gone_count=next((g["count"] for g in pages_with_gone_files() if obj and g["page"].pk == obj.pk), 0),
            addresses=link_suggestions(obj),
        )
        return super().render_change_form(request, context, add, change, form_url, obj)

    def save_model(self, request, obj, form, change):
        if not change:
            obj.parent, obj.section = form.read_place(form.cleaned_data["place"])
        elif form.cleaned_data.get("overwrite") and form.current.revision != form.cleaned_data.get("revision"):
            form.current.keep_draft(request.user)
        obj.revision = (form.current.revision if change else 0) + 1
        obj.updated_by = request.user
        super().save_model(request, obj, form, change)

    def construct_change_message(self, request, form, formsets, add=False):
        """Field names only. Content in the history would survive its deletion."""
        return "Entwurf erstellt." if add else "Entwurf gespeichert."

    def response_add(self, request, obj, post_url_continue=None):
        return self.after_save(request, obj)

    def response_change(self, request, obj):
        return self.after_save(request, obj)

    def after_save(self, request, obj):
        for name in switched_off(obj.blocks):
            text = f"{name} ist ausgeschaltet. Auf der Seite steht nur der Link dorthin."
            self.message_user(request, text, messages.WARNING)
        target = "show_preview" if "_preview" in request.POST else "publish" if "_publish" in request.POST else None
        if target:
            return HttpResponseRedirect(self.url(target, obj))
        note = " Die öffentliche Seite bleibt, wie sie ist." if obj.live_version() else ""
        self.message_user(request, f"Entwurf gespeichert.{note}", messages.SUCCESS)
        return HttpResponseRedirect(self.url("change", obj))

    # Steps around the form

    def url(self, name, obj, *args):
        return reverse(f"admin:pages_page_{name}", args=[obj.pk, *args])

    def get_urls(self):
        view = self.admin_site.admin_view
        return [
            path("<int:object_id>/veroeffentlichen/", view(self.publish), name="pages_page_publish"),
            path("<int:object_id>/versionen/<int:version_id>/", view(self.restore), name="pages_page_restore"),
            *super().get_urls(),
        ]

    def get_actions_detail(self, request, object_id):
        actions = super().get_actions_detail(request, object_id)
        page = Page.objects.filter(pk=object_id).first() if str(object_id).isdigit() else None
        if not page:
            return actions
        hidden = set()
        if page.live_since is None:
            hidden.add("pages_page_withdraw")
        if not self.may_move(request, page):
            hidden.add("pages_page_change_address")
        if not page.versions.exists():
            hidden.add("pages_page_show_versions")
        return [a for a in actions if a.action_name not in hidden]

    def respond(self, request, page, template, title, **context):
        context = {
            **self.admin_site.each_context(request),
            "opts": self.model._meta,
            "page": page,
            "original": page,
            "title": title,
            "back_url": self.url("change", page),
            "state": dict(zip(("label", "variant"), STATES[page.state], strict=True)),
            "media": self.media,
            **context,
        }
        return TemplateResponse(request, f"pages/admin/{template}.html", context)

    def current_page(self, object_id):
        return get_object_or_404(Page.objects.not_expired(), pk=object_id)

    @action(description="Vorschau", icon="visibility", url_path="vorschau", permissions=["view"])
    def show_preview(self, request, object_id):
        page = self.current_page(object_id)
        version = None
        if request.GET.get("version", "").isdigit():
            version = get_object_or_404(PageVersion.objects.not_expired(), page=page, pk=request.GET["version"])
        share_url = ""
        if not version and self.has_change_permission(request, page):
            share_url = request.build_absolute_uri(reverse("page_shared", args=[share_token(page)]))
        return self.respond(
            request,
            page,
            "preview",
            f"Vorschau: {version}" if version else "Vorschau",
            version=version,
            frame_url=reverse("page_preview", args=[page.pk]) + (f"?version={version.pk}" if version else ""),
            share_url=share_url,
            share_until=timezone.now() + timedelta(seconds=SHARE_SECONDS),
            may_publish=self.has_publish_permission(request) and not version,
        )

    def publish(self, request, object_id):
        page = self.current_page(object_id)
        if not self.has_publish_permission(request):
            raise PermissionDenied
        files = page.personal_files()
        # Every publication asks again: new text may bring new names. Only a yes is remembered.
        initial = {"revision": page.revision}
        source = page.restored_from or page
        if source.personal_data == "yes" or files:
            known = source.delete_on or (files[0].delete_on if files else None)
            initial.update(personal_data="yes", delete_on=known)
        posted = request.POST.copy() if request.method == "POST" else None
        if posted and posted.get(ANSWER) in ("yes", "no"):
            posted["personal_data"] = posted[ANSWER]
        form = PublishForm(posted, initial=initial)
        review = None
        if files:
            form.fields["personal_data"].choices = [("yes", "Ja")]
        if form.is_valid():
            data = form.cleaned_data
            if data["revision"] != page.revision:
                messages.warning(
                    request, "Der Entwurf wurde gerade geändert. Bitte prüfen Sie die Änderungen noch einmal."
                )
                return HttpResponseRedirect(self.url("publish", page))
            if data["personal_data"] == "no":
                review = self.review(page, request.POST.getlist(SEEN))
                if review.question:
                    form.add_error("personal_data", LOOK)
        if form.is_valid():
            try:
                version = page.publish(
                    request.user, data["personal_data"], data["delete_on"], data["public_from"], data["public_until"]
                )
            except ValidationError as error:
                for name, errors in error.message_dict.items() if hasattr(error, "error_dict") else ((None, error),):
                    form.add_error(name if name in form.fields else None, errors)
                page = self.current_page(object_id)
            else:
                if review:
                    review.save(page)
                    self.pii_all_clear(request, review)
                else:
                    Hint.objects.for_object(page).delete()
                self.log_change(request, page, f"Version {version.number} veröffentlicht.")
                when = f"Sie erscheint am {version.public_from:%d.%m.%Y}."
                text = "Die Seite ist jetzt öffentlich." if version.public_from <= timezone.localdate() else when
                messages.success(request, text)
                return HttpResponseRedirect(self.url("change", page))
        last = page.published[0] if page.was_published else None
        hidden_parents = [a for a in page.ancestors() if not a.live_version()]
        return self.respond(
            request,
            page,
            "publish",
            "Veröffentlichen",
            form=form,
            pii=review.question if review else None,
            last=last,
            changes=compare(last.content, page.content) if last else [],
            files=files,
            hidden_parent=hidden_parents[0] if hidden_parents else None,
        )

    def review(self, page, seen):
        """Everything the new version would show. What was confirmed for the last one is not a question again."""
        last = page.published[0] if page.was_published else None
        before = (content.as_text(texts_of(last.content)), page.pdfs(last.content)) if last else None
        texts = content.as_text(texts_of(page.content))
        return Review(texts, page.pdfs(page.content), seen=seen, before=before)

    @action(description="Zurückziehen", icon="visibility_off", url_path="zurueckziehen", permissions=["publish"])
    def withdraw(self, request, object_id):
        page = self.current_page(object_id)
        if not self.has_publish_permission(request):
            raise PermissionDenied
        if request.method == "POST":
            page.withdraw()
            self.log_change(request, page, "Zurückgezogen.")
            messages.success(request, "Die Seite ist nicht mehr öffentlich.")
            return HttpResponseRedirect(self.url("change", page))
        children = [c for c in page.children.all() if c.live_version()]
        return self.respond(request, page, "withdraw", "Zurückziehen", public_children=children)

    @action(description="Versionen", icon="history", url_path="versionen", permissions=["view"])
    def show_versions(self, request, object_id):
        page = self.current_page(object_id)
        versions = list(page.versions.not_expired())
        published = [v for v in versions if v.number]
        live = page.live_version()
        rows = []
        for i, version in enumerate(published):
            older = published[i + 1] if i + 1 < len(published) else None
            changes = compare(older.content if older else empty_content(), version.content) if older else []
            rows.append({"version": version, "changes": changes, "older": older, "is_live": version == live})
        return self.respond(
            request,
            page,
            "versions",
            "Versionen",
            rows=rows,
            drafts=[v for v in versions if not v.number],
            draft_changes=compare(published[0].content, page.content) if published else [],
            may_change=self.has_change_permission(request, page),
        )

    def restore(self, request, object_id, version_id):
        if request.method != "POST":
            return HttpResponseNotAllowed(["POST"])
        page = self.current_page(object_id)
        if not self.has_change_permission(request, page):
            raise PermissionDenied
        version = get_object_or_404(PageVersion.objects.not_expired(), page=page, pk=version_id)
        page.restore(version, request.user)
        self.log_change(request, page, f"{version} als Entwurf übernommen.")
        messages.success(request, f"{version} ist jetzt Ihr Entwurf. Die öffentliche Seite bleibt, wie sie ist.")
        return HttpResponseRedirect(self.url("change", page))

    @action(description="Adresse ändern", icon="drive_file_move", url_path="adresse", permissions=["change"])
    def change_address(self, request, object_id):
        page = self.current_page(object_id)
        if not self.may_move(request, page):
            raise PermissionDenied
        form = MoveForm(request.POST or None, page=page)
        if form.is_valid():
            data, before = form.cleaned_data, page.path
            page.move(data["parent"], data["section"], data["slug"], data["position"])
            self.log_change(request, page, "Adresse geändert.")
            text = f"Neue Adresse: {page.path} Die alte leitet weiter." if page.path != before else "Gespeichert."
            messages.success(request, text)
            return HttpResponseRedirect(self.url("change", page))
        return self.respond(request, page, "address", "Adresse ändern", form=form, below=page.descendants().count())


def link_suggestions(page=None):
    """Addresses of this website, offered while typing a link."""
    fixed = [("/entsorgung/", "Entsorgung"), ("/veranstaltungen/", "Veranstaltungen"), ("/politik/", "Politik")]
    kinds = ("Dienstleistung", "Thema", "Seite", "Verwaltung")
    entries = SearchEntry.objects.filter(kind__in=kinds).order_by("title").values_list("url", "title")
    return [(url, title) for url, title in [*fixed, *entries] if not page or url != page.path]


@admin.register(Media)
class MediaAdmin(PersonalDataAdmin):
    list_display = ["thumbnail", "title", "kind", "personal_data", "delete_on", "uploaded_at"]
    list_display_links = ["title"]
    list_filter = ["kind"]
    list_before_template = "pages/admin/gone_files.html"
    search_fields = ["title", "alt"]
    actions = None
    readonly_fields = ["shown_file", "shown_usage"]

    class Media:
        css = {"all": ["pages/editor.css"]}

    def get_form(self, request, obj=None, change=False, **kwargs):
        kwargs["form"] = MediaForm if obj else MediaUploadForm
        return super().get_form(request, obj, change=change, **kwargs)

    def get_fieldsets(self, request, obj=None):
        words = ["title"] if obj and not obj.is_image else ["title", "alt", "is_decorative"]
        personal = ("Personendaten", {"fields": ["personal_data", "delete_on"]})
        if not obj:
            return [(None, {"fields": ["upload", *words]}), personal]
        return [(None, {"fields": ["shown_file", *words]}), personal, ("Verwendet", {"fields": ["shown_usage"]})]

    def formfield_for_dbfield(self, db_field, request, **kwargs):
        if db_field.name == "alt":
            kwargs["widget"] = UnfoldAdminTextareaWidget(attrs={"rows": 2})
        return super().formfield_for_dbfield(db_field, request, **kwargs)

    def pii_asks_in_form(self, obj):
        """A browser does not send a file twice. So a new file is saved first, and asked about afterwards."""
        return obj is not None

    def save_model(self, request, obj, form, change):
        if change:
            return super().save_model(request, obj, form, change)
        obj.uploaded_by = request.user
        review = keep_upload(obj, lambda: super(MediaAdmin, self).save_model(request, obj, form, change))
        if review and not review.question:
            self.pii_all_clear(request, review)

    def response_add(self, request, obj, post_url_continue=None):
        if obj.personal_data:
            return super().response_add(request, obj, post_url_continue)
        return HttpResponseRedirect(reverse("admin:pages_media_change", args=[obj.pk]))

    def pii_pending(self, obj):
        """The question that is still open since the upload."""
        return Review.of(obj).question if obj and not obj.personal_data else None

    def render_change_form(self, request, context, *args, **kwargs):
        if context.get("original") and not context["original"].personal_data:
            context["pii_note"] = "Die Datei ist hochgeladen, aber noch nicht verwendbar."
        return super().render_change_form(request, context, *args, **kwargs)

    def get_status_banner(self, obj):
        if obj.personal_data:
            return None
        until = timezone.localdate(obj.uploaded_at) + timedelta(days=SiteConfig.load().upload_answer_days)
        return {
            "label": "Noch nicht verwendbar",
            "variant": "warning",
            "text": "Die Frage nach Personendaten ist offen."
            f" Ohne Antwort wird die Datei am {until:%d.%m.%Y} gelöscht.",
        }

    def construct_change_message(self, request, form, formsets, add=False):
        return "Hochgeladen." if add else "Angaben geändert."

    def changelist_view(self, request, extra_context=None):
        return super().changelist_view(request, {"gone_files": pages_with_gone_files(), **(extra_context or {})})

    def get_list_display(self, request):
        """The usage of all files is read once per list, not once per row."""
        usage = usage_map()

        @display(description="Verwendet")
        def used_in(obj):
            count = len(usage.get(obj.pk, []))
            return f"{count}-mal" if count else "Nirgends"

        columns = list(super().get_list_display(request))
        return [*columns[:3], used_in, *columns[3:]]

    def has_delete_permission(self, request, obj=None):
        allowed = super().has_delete_permission(request, obj)
        return allowed and not (isinstance(obj, Media) and usage_of(obj))

    @display(description="Vorschau")
    def thumbnail(self, obj):
        if obj.is_image:
            return format_html('<img class="media-thumb" src="{}" alt="{}" loading="lazy">', obj.thumb, obj.title)
        return mark_safe(
            '<span class="media-thumb"><span class="material-symbols-outlined" aria-hidden="true">picture_as_pdf</span>'
            '<span class="vh-admin">PDF</span></span>'
        )

    @display(description="Datei")
    def shown_file(self, obj):
        image = format_html('<img class="media-large" src="{}" alt="">', obj.url) if obj.is_image else ""
        return format_html('{}<a class="media-open" href="{}" target="_blank">{} öffnen</a>', image, obj.url, obj.info)

    @display(description="Hier eingebaut")
    def shown_usage(self, obj):
        rows = usage_of(obj)
        if not rows:
            return "Nirgends. Sie können die Datei löschen."
        items = format_html_join(
            "", '<li><a href="{}">{}</a> ({})</li>', ((r["url"], r["title"], r["note"]) for r in rows)
        )
        return format_html(
            '<ul class="media-usage">{}</ul>Löschen geht erst, wenn die Datei nirgends mehr steht.', items
        )

    # Inside the editor

    def get_urls(self):
        view = self.admin_site.admin_view
        return [
            path("auswahl/", view(require_GET(self.choose)), name="pages_media_choose"),
            path("hochladen/", view(require_POST(self.upload)), name="pages_media_upload"),
            path("<int:object_id>/antwort/", view(require_POST(self.answer)), name="pages_media_answer"),
            path("<int:object_id>/datei/<str:name>", view(require_GET(self.original)), name="pages_media_original"),
            *super().get_urls(),
        ]

    def choose(self, request):
        if not (request.user.has_perm("pages.change_page") or self.has_view_permission(request)):
            raise PermissionDenied
        kind = "pdf" if request.GET.get("kind") == "pdf" else "image"
        rows = Media.objects.not_expired().filter(kind=kind)
        query = request.GET.get("q", "").strip()
        if query:
            rows = rows.filter(Q(title__icontains=query) | Q(alt__icontains=query))
        return TemplateResponse(request, "pages/editor/choices.html", {"rows": rows[:60], "query": query, "kind": kind})

    def upload(self, request):
        """Answers with the new file, or with the form and what is still missing."""
        if not self.has_add_permission(request):
            raise PermissionDenied
        form = MediaUploadForm(request.POST, request.FILES, auto_id="neu_%s")
        wanted = request.POST.get("kind")
        if form.is_valid() and wanted and form.instance.kind != wanted:
            form.add_error("upload", "Hier braucht es ein Bild." if wanted == "image" else "Hier braucht es ein PDF.")
        if not form.is_valid():
            return TemplateResponse(request, "pages/editor/upload.html", {"form": form}, status=422)
        form.instance.uploaded_by = request.user
        review = keep_upload(form.instance, form.save)
        self.log_addition(request, form.instance, "Hochgeladen.")
        return self.next_step(request, form.instance, review)

    def answer(self, request, object_id):
        """The answer to the question after an upload in the editor."""
        media = get_object_or_404(Media, pk=object_id, personal_data="")
        own = media.uploaded_by_id == request.user.pk and self.has_add_permission(request)
        if not (own or self.has_change_permission(request, media)):
            raise PermissionDenied
        answer, review = request.POST.get(ANSWER), Review.of(media, seen=request.POST.getlist(SEEN))
        if answer == "delete":
            forget_traces(media)
            media.erase()
            return JsonResponse({"deleted": True})
        if answer == "no" and not review.question:
            media.personal_data = "no"
            media.save()
            review.save(media)
            return self.next_step(request, media, review)
        if answer == "yes":
            field = date_field("Löschen am")
            try:
                media.personal_data, media.delete_on = "yes", field.clean(request.POST.get("delete_on"))
                media.clean()
            except ValidationError as error:
                media.personal_data = ""
                return self.next_step(request, media, None, date_error=" ".join(error.messages))
            media.save()
            return self.next_step(request, media, None)
        return self.next_step(request, media, review)

    def next_step(self, request, media, review, date_error=""):
        if media.personal_data:
            return JsonResponse({"id": media.pk, "title": media.title, "thumb": media.thumb, "info": media.info})
        context = {"media": media, "q": review.question if review else None, "date_error": date_error}
        return TemplateResponse(request, "pages/editor/question.html", context, status=202)

    def original(self, request, object_id, name):
        """A file that is not public yet, for those who have to answer the question."""
        media = get_object_or_404(Media, pk=object_id)
        if media.is_expired:
            raise Http404
        if not self.has_view_permission(request, media):
            raise PermissionDenied
        return file_response(media, name)


def keep_upload(media, save):
    """Saves a new file. A "Nein" counts only after the check, so until then the question stays open."""
    if media.personal_data != "no":
        save()
        return None
    media.personal_data = ""
    save()
    review = Review.of(media)
    if not review.question:
        media.personal_data = "no"
        media.save()
        review.save(media)
    return review
