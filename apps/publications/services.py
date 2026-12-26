import hashlib

from django.core.exceptions import ValidationError
from django.db import connection, transaction
from django.db.models import Max
from django.utils import timezone

from apps.core.models import SiteConfig
from apps.core.personal_data import forget_traces
from apps.notices.models import Notice
from apps.pii.review import Reader, Review

from . import pdf
from .models import Document, Issue

ORDER = list(Notice.Kind.values)


def in_order(notices):
    return sorted(notices, key=lambda n: (ORDER.index(n.kind), n.title))


def _move_to(notice, day):
    """Deadlines count from the day the issue appears."""
    if notice.published_on != day:
        shift = day - notice.published_on
        for name in ("deadline", "public_until"):
            if getattr(notice, name):
                setattr(notice, name, getattr(notice, name) + shift)
        notice.published_on = day


def entries(notices):
    """Position 0 is for the issue. Notices with personal data get their own PDF and number."""
    rows, position = [], 0
    for notice in in_order(notices):
        if notice.contains_personal_data:
            position += 1
        rows.append({"notice": notice, "attachment": position if notice.contains_personal_data else None})
    return rows


def _context(issue, rows, **extra):
    return {"issue": issue, "rows": rows, "site": SiteConfig.load(), **extra}


def preview(issue):
    """Everything in one PDF, marked as a draft."""
    notices = list(issue.notices.all())
    for notice in notices:
        _move_to(notice, issue.date)
    rows = [{"notice": r["notice"], "attachment": None} for r in entries(notices)]
    return pdf.render("publications/issue_pdf.html", _context(issue, rows, draft=True))


def problems(issue, backdated=False, user=None):
    """What stands in the way of publishing, in words a clerk can act on."""
    found = []
    if issue.published_at:
        found.append("Diese Ausgabe ist schon veröffentlicht.")
    if issue.date < timezone.localdate() and not backdated:
        found.append("Das Erscheinungsdatum liegt in der Vergangenheit.")
    notices = list(issue.notices.all())
    if not notices:
        found.append("Die Ausgabe enthält noch keine Mitteilung.")
    four_eyes = user is not None and SiteConfig.load().four_eyes_notices
    for notice in notices:
        if four_eyes and not notice.is_published and notice.updated_by_id == user.pk:
            found.append(
                f"«{notice}» haben Sie selbst zuletzt bearbeitet. Eine zweite Person muss die Ausgabe veröffentlichen."
            )
        if notice.issues.filter(published_at__isnull=False).exclude(pk=issue.pk).exists():
            found.append(f"«{notice}» ist schon in einer anderen Ausgabe erschienen.")
            continue
        _move_to(notice, issue.date)
        try:
            notice.full_clean()
        except ValidationError as error:
            found.append(f"«{notice}»: {' '.join(error.messages)}")
        else:
            if notice.public_until and notice.public_until < issue.date:
                found.append(f"«{notice}» läuft ab, bevor die Ausgabe erscheint.")
    return found


def look(issue, seen=()):
    """[(notice, review)] for every notice that is said to have no personal data. It would stay in the PDF for good."""
    with Reader() as reader:
        notices = in_order(issue.notices.filter(contains_personal_data=False))
        return [(notice, Review.of(notice, seen=seen, reader=reader)) for notice in notices]


def _still_open(notices, looks):
    """Checks what is locked now against what was looked at before."""
    reviews = {notice.pk: review for notice, review in looks}
    for notice in notices:
        review = reviews.get(notice.pk)
        if notice.contains_personal_data:
            continue
        if not review or not review.covers(notice):
            yield f"«{notice}» wurde gerade geändert. Bitte noch einmal prüfen."
        elif review.question:
            yield f"«{notice}»: Bitte zuerst die Frage nach Personendaten beantworten."


@transaction.atomic
def publish(issue, person="", backdated=False, user=None, looks=None):
    """All or nothing: number, notices, PDFs and seals. Only demo content may be backdated, and is not questioned."""
    if looks is None and not backdated:
        looks = look(issue)
    with connection.cursor() as cursor:
        # Two people publishing at once would otherwise get the same number.
        cursor.execute("SELECT pg_advisory_xact_lock(hashtext('publications.issue'))")
    issue = Issue.objects.select_for_update().get(pk=issue.pk)
    if found := problems(issue, backdated, user):
        raise ValidationError(found)

    issue.year = issue.date.year
    issue.number = (Issue.objects.filter(year=issue.year).aggregate(n=Max("number"))["n"] or 0) + 1
    issue.published_at, issue.published_by = timezone.now(), person
    notices = list(issue.notices.select_for_update())
    if not backdated and (found := list(_still_open(notices, looks))):
        raise ValidationError(found)
    for notice in notices:
        _move_to(notice, issue.date)
        notice.full_clean()
        if not notice.is_published:
            notice.is_published, notice.published_by = True, user
        notice.save()
    issue.save()

    rows = entries(notices)
    _store(issue, 0, None, pdf.render("publications/issue_pdf.html", _context(issue, rows)))
    for row in rows:
        if row["attachment"]:
            single = _context(issue, [{"notice": row["notice"], "attachment": None}], attachment=row["attachment"])
            _store(issue, row["attachment"], row["notice"], pdf.render("publications/issue_pdf.html", single))
    for notice, review in looks or ():
        review.save(notice)
    return issue


def _store(issue, position, notice, content):
    content, signer = pdf.seal(content, reason=f"Amtliche Ausgabe {issue.label}")
    return Document.objects.create(
        issue=issue,
        position=position,
        notice=notice,
        content=content,
        size=len(content),
        sha256=hashlib.sha256(content).hexdigest(),
        signed_by=signer,
        public_until=notice.public_until if notice else None,
    )


def find(content):
    return (
        Document.objects.select_related("issue")
        .filter(sha256=hashlib.sha256(content).hexdigest(), issue__in=Issue.objects.public())
        .first()
    )


@transaction.atomic
def erase_document(document):
    from apps.core.models import Erasure

    forget_traces(document)
    document.content, document.erased_at = b"", timezone.now()
    document.save(update_fields=["content", "erased_at"])
    Erasure.objects.create(kind="Beilage zur Ausgabe", object_id=document.pk, due_on=document.public_until)
