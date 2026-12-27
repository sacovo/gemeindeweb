import hashlib
import json
import logging
from datetime import timedelta

from django.conf import settings
from django.core import signing
from django.db import transaction
from django.db.models import F
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

from apps.accounts.middleware import require_verified_staff_response

from . import crypto, spam, uploads
from .answers import Entry
from .models import FormDefinition, Submission
from .tasks import send_mails

logger = logging.getLogger(__name__)
DONE_SALT = "forms.done"
HONEYPOT = "webseite"


class NotOpen(Exception):
    pass


class FilesLost(Exception):
    pass


def may_see_draft(request):
    """The password alone is not enough, also outside the admin."""
    allowed = request.user.has_perm("forms.view_formdefinition")
    return allowed and require_verified_staff_response(request, require_login=True) is None


def version(entry):
    return hashlib.sha256(json.dumps(entry.definition["fields"], sort_keys=True).encode()).hexdigest()[:12]


def store(entry, nonce):
    """The lock on the form makes the count exact, also when two people send at the same moment."""
    with transaction.atomic():
        form = FormDefinition.objects.select_for_update().get(pk=entry.form.pk)
        existing = Submission.objects.filter(nonce=nonce).first()
        if existing:
            return existing, False
        if form.state != "open":
            raise NotOpen
        reference = Submission.new_reference()
        while Submission.objects.filter(reference=reference).exists():
            reference = Submission.new_reference()
        now = timezone.now()
        submission = Submission(
            form=form,
            reference=reference,
            nonce=nonce,
            definition=entry.definition,
            created_at=now,
            delete_on=timezone.localdate(now) + timedelta(days=form.keep_days),
        )
        submission.answers = entry.answers
        submission.save()
        ids = entry.upload_ids()
        attached = uploads.Upload.objects.filter(pk__in=ids, form=form, submission=None).update(submission=submission)
        if attached != len(ids):
            raise FilesLost
        FormDefinition.objects.filter(pk=form.pk).update(entry_count=F("entry_count") + 1)
        transaction.on_commit(lambda: queue_mails(submission.pk), robust=True)
    return submission, True


def queue_mails(pk):
    """The entry is safe already. If the queue is down, send_open_mails finds it later."""
    try:
        send_mails.apply_async((pk,), retry=False)
    except Exception as error:
        logger.warning("Queue not reachable, mail for entry %s follows later: %s", pk, type(error).__name__)


def same_answers(submission, entry):
    try:
        return submission.answers == entry.answers
    except crypto.Unreadable:
        return True


# No CSRF cookie: nobody is logged in here, so there are no rights to abuse. A visitor who blocks cookies would lose
# the whole input. The signed token of each page takes over the part that matters.
@csrf_exempt
@never_cache
@require_http_methods(["GET", "HEAD", "POST"])
def form(request, slug):
    obj = get_object_or_404(
        FormDefinition.objects.not_expired().select_related("department").prefetch_related("fields"), slug=slug
    )
    draft = not obj.is_published
    if draft and not may_see_draft(request):
        raise Http404
    page = {
        "form": obj,
        "demo": bool(settings.DEMO_FOLDER),
        "draft": draft,
        "honeypot": HONEYPOT,
        "service": obj.services.filter(is_published=True).first(),
        "accept": uploads.ACCEPT,
    }
    if request.method != "POST":
        if obj.state not in ("open", "draft"):
            return render(request, "forms/closed.html", page)
        entry = Entry(obj)
        return show(request, page, entry, spam.new_token(obj, version(entry)))
    # Has to happen before anything touches request.POST.
    request.upload_handlers = [uploads.LimitedUploadHandler(request)]
    return receive(request, page, Entry(obj, request.POST, request.FILES), dry=page["demo"] or draft)


def show(request, page, entry, token, problems=(), status=200, honeypot=False):
    context = {**page, "entry": entry, "token": token, "problems": problems, "show_honeypot": honeypot}
    return render(request, "forms/form.html", context, status=status)


def receive(request, page, entry, dry):
    obj, post = page["form"], request.POST
    token = post.get("seite", "")
    known = spam.read_token(obj, token)

    # Sent twice, or changed after going back? This comes first: the second click may find the form full.
    if known and not dry:
        earlier = Submission.objects.live().filter(nonce=known[1], form=obj).first()
        if earlier:
            if same_answers(earlier, entry):
                return done(obj, earlier.reference_text)
            entry.drop_lost_files()
            text = (
                f"Dieses Formular haben Sie schon gesendet (Referenznummer {earlier}). "
                "Möchten Sie die geänderten Angaben als neuen Eintrag senden? Dann senden Sie sie nochmals ab."
            )
            return show(request, page, entry, spam.new_token(obj, version(entry), waited=True), [text], 409)
    if obj.state not in ("open", "draft"):
        return render(request, "forms/closed.html", {**page, "entry": entry}, status=409)
    if not dry and not crypto.available():
        logger.error("A form was sent but FORMS_KEY is missing or wrong.")
        text = "Wir können Ihre Angaben im Moment nicht speichern. Bitte melden Sie sich bei uns."
        return show(request, page, entry, token, [text], 503)

    problems, status = [], 422
    if not known:
        token = spam.new_token(obj, version(entry), waited=True)
        problems.append("Diese Seite war lange offen. Bitte prüfen Sie Ihre Angaben und senden Sie sie nochmals.")
    elif known[0] != version(entry):
        token = spam.new_token(obj, version(entry), waited=True)
        problems.append("Das Formular wurde inzwischen geändert. Bitte prüfen Sie Ihre Angaben.")
    elif known[2] < spam.MIN_SECONDS:
        problems.append("Das ging sehr schnell. Bitte prüfen Sie Ihre Angaben und senden Sie sie nochmals.")
    trapped = bool(post.get(HONEYPOT))
    if trapped:
        problems.append(
            "Ein Feld, das leer bleiben muss, war ausgefüllt. Es ist jetzt leer, bitte senden Sie nochmals."
        )

    if not dry and spam.limited(request, "post", spam.POSTS_PER_HOUR):
        return too_many(request, page, entry, token)
    if known and known[2] >= spam.MIN_SECONDS and not trapped:
        entry.keep_files(store=not dry)
    else:
        # Space in the database only for those who passed the checks above.
        entry.forget_files()
    if problems or entry.errors:
        return show(request, page, entry, token, problems, status, trapped)
    step = post.get("schritt")
    if step == "zurueck":
        return show(request, page, entry, token)
    if obj.check_step and step != "senden":
        return render(request, "forms/check.html", {**page, "entry": entry, "token": token})
    if dry:
        return done(obj, "")
    if spam.limited(request, "entry", spam.ENTRIES_PER_HOUR):
        return too_many(request, page, entry, token)
    try:
        submission, _ = store(entry, known[1])
    except NotOpen:
        obj.refresh_from_db()
        return render(request, "forms/closed.html", {**page, "entry": entry}, status=409)
    except FilesLost:
        entry.drop_lost_files()
        return show(request, page, entry, token, status=status)
    return done(obj, submission.reference_text)


def too_many(request, page, entry, token):
    text = (
        "Von Ihrem Internetanschluss kamen in der letzten Stunde sehr viele Einträge. "
        "Ihre Angaben sind noch da, aber nicht gesendet. Versuchen Sie es in einer Stunde nochmals oder rufen Sie an."
    )
    if any(q.new for q in entry.questions):
        text += " Neue Dateien müssen Sie dann nochmals wählen."
    return show(request, page, entry, token, [text], 429)


def done(obj, reference):
    return redirect("form_done", slug=obj.slug, token=signing.dumps(reference, salt=DONE_SALT))


@never_cache
def form_done(request, slug, token):
    """The address holds only the reference number, signed, so that nobody can try out numbers."""
    try:
        reference = signing.loads(token, salt=DONE_SALT)
    except signing.BadSignature as error:
        raise Http404 from error
    obj = get_object_or_404(FormDefinition.objects.not_expired().select_related("department"), slug=slug)
    submission = Submission.objects.live().filter(reference=reference.replace("-", ""), form=obj).first()
    try:
        mail = bool(submission and submission.confirmation_address)
    except crypto.Unreadable:
        mail = False
    context = {
        "form": obj,
        "reference": reference,
        "submission": submission,
        "demo": bool(settings.DEMO_FOLDER),
        "mail": mail,
    }
    return render(request, "forms/done.html", context)
