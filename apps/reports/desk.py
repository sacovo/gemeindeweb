"""The clerk's page for one report, and the buttons in the list."""

from django import forms
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import Http404, HttpResponseNotAllowed, HttpResponseRedirect
from django.template.response import TemplateResponse
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme

from apps.forms import crypto
from apps.forms.models import AccessLog
from apps.geo import maps
from apps.pii.check import check_text
from apps.pii.review import SEEN, Review

from . import services
from .models import Category, Report
from .views import photo_response

QUICK = [(Report.Status.PROGRESS, "In Arbeit"), (Report.Status.DONE, "Erledigt")]


class Asks(Exception):
    """Something looks like personal data. The clerk has to look once more."""

    def __init__(self, question):
        self.question = question


def _may(request, name):
    if not request.user.has_perm(f"reports.{name}_report"):
        raise PermissionDenied


def _inform(request, report, told):
    if told:
        messages.success(request, f"{report}: {report.get_status_display()}. Die Person erhält eine E-Mail.")
    else:
        messages.success(request, f"{report}: {report.get_status_display()}.")


def quick_status(model_admin, request):
    """One click in the list. The filters stay as they were."""
    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])
    _may(request, "change")
    key, _, status = request.POST.get("ziel", "").partition(":")
    if not key.isdigit() or status not in dict(QUICK):
        raise Http404
    with transaction.atomic():
        report = Report.objects.live().select_for_update().filter(pk=int(key)).first()
        if report is None:
            raise Http404
        try:
            _inform(request, report, services.set_status(report, status))
        except crypto.Unreadable:
            messages.error(request, "Diese Meldung ist nicht lesbar: Der Schlüssel FORMS_KEY passt nicht.")
            return HttpResponseRedirect(reverse("admin:reports_report_changelist"))
        model_admin.log_change(request, report, f"Stand: {report.get_status_display()}")
    back = request.headers.get("Referer", "")
    if not url_has_allowed_host_and_scheme(back, {request.get_host()}, require_https=request.is_secure()):
        back = reverse("admin:reports_report_changelist")
    return HttpResponseRedirect(back)


def photo(request, pk, photo, size):
    _may(request, "view")
    report = Report.objects.live().filter(pk=pk).first()
    try:
        return photo_response(report.photos.filter(pk=photo).first() if report else None, size)
    except crypto.Unreadable as error:
        raise Http404 from error


def decide(model_admin, request, pk):
    """Everything about one report on one page."""
    _may(request, "view")
    rows = Report.objects.live().select_related("category__department")
    report = rows.filter(pk=pk).first()
    if report is None:
        return model_admin._get_obj_does_not_exist_redirect(request, model_admin.opts, pk)
    try:
        report.data, report.contact, report.note  # noqa: B018 (reads all of it once)
    except crypto.Unreadable:
        messages.error(request, "Diese Meldung ist nicht lesbar: Der Schlüssel FORMS_KEY passt nicht.")
        return HttpResponseRedirect(reverse("admin:reports_report_changelist"))
    problem, question = "", None
    if request.method == "POST":
        _may(request, "change")
        try:
            with transaction.atomic():
                fresh = rows.select_for_update(of=("self",)).get(pk=pk)
                done = _act(request, fresh)
                model_admin.log_change(request, fresh, done)
            return HttpResponseRedirect(reverse("admin:reports_report_change", args=[pk]))
        except forms.ValidationError as error:
            problem = error.message
        except Asks as asks:
            question = asks.question
    else:
        AccessLog.record(request.user, AccessLog.Action.OPENED, [report])
    post = request.POST
    area = maps.Area.load()
    view = area.view_at(0, report.east, report.north) if area and report.is_on_map else None
    texts = " ".join(filter(None, [report.data.get("text"), report.data.get("place")]))
    context = {
        **model_admin.admin_site.each_context(request),
        "opts": model_admin.opts,
        "title": f"Meldung {report}",
        "subtitle": report.get_status_display(),
        "original": report,
        "report": report,
        "view": view,
        "pin": view.pixel(report.east, report.north) if view else None,
        "photos": report.photos.only("pk", "is_public"),
        "public_photos": report.photos.filter(is_public=True).count(),
        "chosen": post.getlist("fotos") if "text" in post else None,
        "shows_text": "text_zeigen" in post if "text" in post else bool(report.public_text),
        "text": post.get("text", report.public_text or report.data.get("text", "")),
        "answer": post.get("antwort", report.answer),
        "status": post.get("stand", report.status),
        "statuses": Report.Status.choices,
        "categories": Category.objects.all(),
        "hint": check_text(texts),
        "problem": problem,
        "question": question,
        "step": post.get("schritt", ""),
        "is_visible": Report.objects.public().filter(pk=pk).exists(),
        "may_change": request.user.has_perm("reports.change_report"),
        "log": AccessLog.objects.filter(reference=report.reference)[:20],
    }
    request.current_app = model_admin.admin_site.name
    return TemplateResponse(request, "admin/reports/report.html", context)


def _act(request, report):
    """Returns what the history says about it, never what somebody typed."""
    post, step = request.POST, request.POST.get("schritt")
    if step == "stand":
        return _status(request, report)
    if step == "freigeben":
        return _release(request, report)
    if step == "sperren":
        services.release(report, "", [])
        messages.success(request, "Text und Fotos sind nicht mehr öffentlich.")
        return "Text und Fotos gesperrt"
    if step in ("zeigen", "verbergen"):
        report.is_public = step == "zeigen"
        report.save()
        messages.success(request, "Die Meldung ist öffentlich." if report.is_public else "Die Meldung ist verborgen.")
        return "Öffentlich gezeigt" if report.is_public else "Verborgen"
    if step == "kategorie":
        category = Category.objects.filter(pk=post.get("kategorie") if post.get("kategorie", "").isdigit() else 0)
        if not category:
            raise forms.ValidationError("Bitte wählen Sie eine Kategorie.")
        services.pass_to(report, category[0])
        messages.success(request, f"Zuständig ist jetzt: {category[0].office or 'niemand Bestimmtes'}.")
        return f"Kategorie: {category[0]}"
    if step == "notiz":
        report.note = post.get("notiz", "")[:4000]
        report.save()
        messages.success(request, "Notiz gespeichert.")
        return "Notiz geändert"
    raise forms.ValidationError("Diese Aktion gibt es nicht.")


def _clean(text):
    return "\n".join(line.rstrip() for line in text.strip().splitlines())[:1000]


def _reviewed(request, report, public_text, answer):
    """What everybody can read goes through the same check as all other content."""
    texts = [(label, text) for label, text in (("Text", public_text), ("Antwort", answer)) if text]
    review = Review(texts, seen=request.POST.getlist(SEEN))
    if review.question:
        raise Asks(review.question)
    return review


def _status(request, report):
    status, answer = request.POST.get("stand"), _clean(request.POST.get("antwort", ""))
    if status not in Report.Status.values:
        raise forms.ValidationError("Bitte wählen Sie einen Stand.")
    if status in (Report.Status.PASSED_ON, Report.Status.NO_ACTION) and not answer:
        raise forms.ValidationError("Bitte schreiben Sie dazu einen Satz: An wen ging es, oder warum tun wir nichts?")
    review = _reviewed(request, report, report.public_text, answer)
    told = services.set_status(report, status, answer)
    review.save(report)
    _inform(request, report, told)
    return f"Stand: {report.get_status_display()}"


def _release(request, report):
    text = _clean(request.POST.get("text", "")) if request.POST.get("text_zeigen") else ""
    photos = [int(pk) for pk in request.POST.getlist("fotos") if pk.isdigit() and len(pk) < 18]
    if not text and not photos:
        raise forms.ValidationError("Bitte wählen Sie, was öffentlich werden soll.")
    answer = request.POST.get("personendaten")
    if answer == "yes":
        raise forms.ValidationError(
            "Dann bleibt es intern. Nehmen Sie die Personendaten aus dem Text, oder lassen Sie das Foto weg."
        )
    if answer != "no":
        raise forms.ValidationError("Bitte beantworten Sie die Frage nach den Personendaten.")
    review = _reviewed(request, report, text, report.answer)
    services.release(report, text, photos)
    review.save(report)
    messages.success(request, "Freigegeben." if report.is_public else "Freigegeben. Die Meldung selbst ist verborgen.")
    return "Text oder Fotos freigegeben"
