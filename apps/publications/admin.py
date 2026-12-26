import io
import zipfile

from django import forms
from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Q
from django.http import HttpResponse, HttpResponseNotAllowed
from django.shortcuts import get_object_or_404
from django.urls import path, reverse
from django.utils import timezone
from unfold.decorators import action, display
from unfold.enums import ActionVariant

from apps.core.admin import ContentAdmin, action_redirect
from apps.notices.models import Notice
from apps.pii.forms import PublishDialogForm

from . import pdf, services
from .models import Issue


class IssueForm(forms.ModelForm):
    class Meta:
        model = Issue
        fields = ["date", "notices"]
        help_texts = {
            "date": "Fristen zählen ab diesem Tag.",
            "notices": "Zur Wahl steht, was noch in keiner Ausgabe erschienen und nicht abgelaufen ist.",
        }
        widgets = {"notices": forms.CheckboxSelectMultiple}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if "notices" in self.fields:
            field = self.fields["notices"]
            field.queryset = (
                Notice.objects.exclude(issues__published_at__isnull=False)
                .filter(Q(public_until=None) | Q(public_until__gte=timezone.localdate()))
                .order_by("kind", "title")
            )
            field.label_from_instance = lambda n: (
                f"{n.get_kind_display()}: {n.title}" + (", eigene Beilage" if n.contains_personal_data else "")
            )


class PublishForm(PublishDialogForm):
    form_before_template = "admin/publications/publish_before.html"

    def get_reviews(self, seen):
        issue = Issue.objects.filter(pk=self.object_id, published_at=None).first()
        self.looks = services.look(issue, seen) if issue else []
        return [review for _notice, review in self.looks]

    def get_before_template_context(self, request, object_id=None):
        issue = Issue.objects.filter(pk=object_id).first()
        if not issue:
            return {}
        self.look()
        questions = [(notice, review.question) for notice, review in self.looks if review.question]
        return {
            "issue": issue,
            "questions": questions,
            "missing": self.is_bound and questions,
            "problems": services.problems(issue, user=request.user),
            "rows": services.entries(issue.notices.all()),
            "sealed": pdf.can_seal(),
        }


@admin.register(Issue)
class IssueAdmin(ContentAdmin):
    form = IssueForm
    list_display = ["__str__", "date", "status_badge", "notice_count", "archive_badge"]
    date_hierarchy = "date"
    fields = ["date", "notices"]
    actions_detail = ["preview_issue", "publish_issue", "download_archive"]

    def get_urls(self):
        return [
            path("<int:pk>/vorschau.pdf", self.admin_site.admin_view(self.preview_pdf), name="publications_issue_pdf"),
            path("<int:pk>/archiv.zip", self.admin_site.admin_view(self.archive_zip), name="publications_issue_zip"),
            *super().get_urls(),
        ]

    def has_publish_issue_permission(self, request, object_id=None):
        return request.user.has_perm("publications.publish_issue") and request.user.has_perm("notices.publish_notice")

    def has_change_permission(self, request, obj=None):
        return super().has_change_permission(request, obj) and not (obj and obj.published_at)

    def has_delete_permission(self, request, obj=None):
        return super().has_delete_permission(request, obj) and not (obj and obj.published_at)

    def get_actions(self, request):
        # Deleting in bulk would skip the check for published issues.
        return {k: v for k, v in super().get_actions(request).items() if k != "delete_selected"}

    @display(description="Status", label={"Entwurf": "warning", "Geplant": "info", "Erschienen": "success"})
    def status_badge(self, obj):
        if not obj.published_at:
            return "Entwurf"
        return "Geplant" if obj.date > timezone.localdate() else "Erschienen"

    @display(description="Mitteilungen")
    def notice_count(self, obj):
        return obj.notices.count()

    @display(description="Archiv", label={"Abgelegt": "success", "Noch ablegen": "warning"})
    def archive_badge(self, obj):
        if obj.published_at:
            return "Abgelegt" if obj.archived_at else "Noch ablegen"

    def get_status_banner(self, obj):
        if not obj.published_at:
            text = "Noch nicht erschienen. Prüfen Sie die Vorschau, dann veröffentlichen Sie."
            return {"label": "Entwurf", "variant": "warning", "text": text}
        text = f"Nummer {obj.label}, lässt sich nicht mehr ändern."
        if not obj.archived_at:
            text += " Legen Sie das Archiv ab, bevor Beilagen gelöscht werden."
        return {"label": self.status_badge(obj), "variant": "success", "text": text}

    def get_actions_detail(self, request, object_id):
        issue = Issue.objects.filter(pk=object_id).first()
        hidden = {"download_archive"} if not issue or not issue.published_at else {"preview_issue", "publish_issue"}
        return [a for a in super().get_actions_detail(request, object_id) if not a.action_name.endswith(tuple(hidden))]

    @action(description="Vorschau als PDF", icon="visibility", permissions=["view"])
    def preview_issue(self, request, object_id):
        return action_redirect(request, reverse("admin:publications_issue_pdf", args=[object_id]))

    @action(description="Archiv herunterladen", icon="archive", permissions=["publish_issue"])
    def download_archive(self, request, object_id):
        return action_redirect(request, reverse("admin:publications_issue_zip", args=[object_id]))

    @action(
        description="Ausgabe veröffentlichen",
        icon="verified",
        variant=ActionVariant.SUCCESS,
        permissions=["publish_issue"],
        dialog={
            "title": "Ausgabe veröffentlichen",
            "description": "Danach lassen sich Ausgabe und Mitteilungen nicht mehr ändern.",
            "form_class": PublishForm,
            "form_submit_text": "Veröffentlichen",
        },
    )
    def publish_issue(self, request, form, object_id):
        if request.method != "POST":
            return HttpResponseNotAllowed(["POST"])
        if not self.has_publish_issue_permission(request):
            raise PermissionDenied
        issue = get_object_or_404(Issue, pk=object_id)
        try:
            name = request.user.get_full_name() or request.user.get_username()
            form.look()
            issue = services.publish(issue, person=name, user=request.user, looks=form.looks)
        except ValidationError as error:
            for message in error.messages:
                self.message_user(request, message, messages.ERROR)
        else:
            self.message_user(request, f"{issue} ist veröffentlicht.", messages.SUCCESS)
        return action_redirect(request, reverse("admin:publications_issue_change", args=[object_id]))

    def preview_pdf(self, request, pk):
        if not self.has_view_permission(request):
            raise PermissionDenied
        issue = get_object_or_404(Issue, pk=pk, published_at=None)
        response = HttpResponse(services.preview(issue), content_type="application/pdf")
        response["Content-Disposition"] = 'inline; filename="entwurf.pdf"'
        response["Cache-Control"] = "no-store"
        return response

    def archive_zip(self, request, pk):
        """All originals for the commune's records, which are kept outside this website."""
        if not self.has_publish_issue_permission(request):
            raise PermissionDenied
        issue = get_object_or_404(Issue, pk=pk, published_at__isnull=False)
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            sums = []
            for doc in issue.documents.select_related("issue"):
                sums.append(f"{doc.sha256}  {doc.filename}{' (gelöscht)' if doc.erased_at else ''}\n")
                if not doc.erased_at:
                    archive.writestr(doc.filename, bytes(doc.content))
            archive.writestr("sha256.txt", "".join(sums))
        if not issue.archived_at:
            Issue.objects.filter(pk=pk).update(archived_at=timezone.now())
        response = HttpResponse(buffer.getvalue(), content_type="application/zip")
        response["Content-Disposition"] = f'attachment; filename="amtliche-ausgabe-{issue.year}-{issue.number:02d}.zip"'
        response["Cache-Control"] = "no-store"
        return response
