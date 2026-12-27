"""The way of a calendar from the upload to the page where the clerk checks it."""

import logging
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from apps.assist import gateway
from apps.assist.documents import page_images
from apps.assist.models import AssistSettings, CalendarImport, CalendarPage

from . import plans, proposal
from .privacy import redact
from .reader import read_reader
from .source import COLUMNS, SCAN, SYMBOLS, Source, Unreadable, read_pdf, read_text
from .task import CalendarText

logger = logging.getLogger(__name__)
State, Origin = CalendarImport.State, CalendarImport.Origin
BY_RULES = "Das Programm hat das Dokument ohne KI gelesen, nach festen Regeln."


def start_pdf(content, *, year, answer, user, use_reader=False):
    """Raises Unreadable with a sentence for the clerk if nothing can be done with the file."""
    config = AssistSettings.load()
    entry = CalendarImport(year=year, origin=Origin.PDF, has_personal_data=answer != gateway.Answer.NO, created_by=user)
    source = None
    try:
        source = read_pdf(content, year)
    except Unreadable as error:
        if str(error) != SCAN or not config.reader_is_ready:
            raise
    entry.is_scan = source is None or source.is_scan
    lost = source is not None and (
        SYMBOLS in source.warnings
        or COLUMNS in source.warnings
        and not any(line.from_table and line.is_clear() for line in source.lines)
        or not any(line.dates for line in source.lines)
    )
    if source:
        _store(entry, source)
    if config.reader_is_ready and (entry.is_scan or lost or use_reader):
        entry.state, entry.document = State.ASKING, content
        entry.save()
        return entry
    entry.save()
    if entry.is_scan:
        _keep_pictures(entry, content)
    _continue(entry, answer)
    return entry


def start_text(text, *, year, user):
    entry = CalendarImport(year=year, origin=Origin.TEXT, created_by=user)
    source = read_text(text, year)
    _store(entry, source)
    _read_with_rules(entry, source)
    return entry


def start_by_hand(*, year, user):
    return CalendarImport.objects.create(year=year, origin=Origin.HAND, created_by=user)


def read_document(entry, *, is_public, seen_by_clerk, answer):
    """The clerk has agreed that the document reader gets the file."""
    entry.state = State.READING
    entry.save(update_fields=["state"])
    _enqueue(entry, "read", is_public=is_public, seen_by_clerk=seen_by_clerk, answer=answer)


def without_reader(entry, answer):
    """Go on with what our own reader has found."""
    content = bytes(entry.document or b"")
    forget_document(entry)
    if entry.is_scan and content:
        _keep_pictures(entry, content)
    _continue(entry, answer)


def give_up_waiting(entry):
    """The clerk does not want to wait for the provider any longer."""
    with transaction.atomic():
        entry = CalendarImport.objects.select_for_update().get(pk=entry.pk)
        if entry.state == State.READING:
            entry.document = None
            _read_with_rules(entry, Source.load(entry.source), BY_RULES)


def _store(entry, source):
    found = redact(source)
    entry.source = source.data()
    if found:
        entry.notice = f"Aus den Zeilen entfernt: {found}. Für die Termine braucht es sie nicht."


def _continue(entry, answer):
    if AssistSettings.load().is_ready and entry.source.get("lines"):
        entry.state = State.READING
        entry.save()
        _enqueue(entry, "propose", answer=answer)
    else:
        _read_with_rules(entry, Source.load(entry.source), "" if entry.origin != Origin.PDF else BY_RULES)


def _enqueue(entry, step, **options):
    from apps.assist.tasks import read_calendar

    try:
        read_calendar.delay(entry.pk, step, **options)
    except Exception as error:  # the queue is not reachable, whatever the reason
        logger.warning("Could not queue a waste calendar: %s", type(error).__name__)
        give_up_waiting(entry)
    entry.refresh_from_db()


def work(pk, step, *, answer, is_public=False, seen_by_clerk=False):
    """In the worker. Whatever happens, the clerk gets a page to go on with."""
    entry = CalendarImport.objects.filter(pk=pk, state=State.READING).select_related("created_by").first()
    if not entry:
        return
    notes = [entry.notice] if entry.notice else []
    if step == "read":
        content = bytes(entry.document or b"")
        document = gateway.Document(content, answer=answer, is_public=is_public, seen_by_clerk=seen_by_clerk)
        try:
            source = read_reader(gateway.read_document(document, user=entry.created_by), entry.year)
            _store(entry, source)
            entry.is_scan = True
            notes = [entry.notice] if entry.notice else []
        except gateway.NoAnswer as refusal:
            notes.append(f"Der Dokumentleser hat nicht geholfen. {refusal}")
        finally:
            # Not kept a moment longer than needed
            CalendarImport.objects.filter(pk=pk).update(document=None)
            entry.document = None
        if answer == gateway.Answer.NO and entry.is_scan:
            _keep_pictures(entry, content)
    source = Source.load(entry.source)
    names = plans.names()
    groups, model = None, ""
    if source.lines and AssistSettings.load().is_ready:
        subject = CalendarText(source, entry.year, tuple(names.types), tuple(names.zones))
        try:
            reply = gateway.ask("waste_calendar", subject, user=entry.created_by, answer=answer)
            groups = proposal.read_answer(reply.text, source, entry.year, names)
            model = AssistSettings.load().writer.model
        except gateway.NoAnswer as refusal:
            notes.append(f"{refusal} {BY_RULES}")
        except proposal.Unusable:
            notes.append(f"Der Vorschlag war nicht brauchbar. {BY_RULES}")
    if groups is None:
        groups = proposal.read_with_rules(source, entry.year, names)
        if not notes or BY_RULES not in notes[-1]:
            notes.append(BY_RULES)
    _finish(entry, groups, model, " ".join(notes))


def _finish(entry, groups, model, notice):
    with transaction.atomic():
        current = CalendarImport.objects.select_for_update().get(pk=entry.pk)
        if current.state != State.READING:
            return  # the clerk went on without us
        current.source, current.is_scan, current.document = entry.source, entry.is_scan, None
        current.groups = [group.data() for group in groups]
        current.proposed_by, current.notice, current.state = model[:120], notice[:400], State.REVIEW
        current.save()


def _read_with_rules(entry, source, notice=""):
    entry.groups = [group.data() for group in proposal.read_with_rules(source, entry.year, plans.names())]
    entry.notice = " ".join(filter(None, [entry.notice, notice]))[:400]
    entry.state, entry.proposed_by = State.REVIEW, ""
    entry.save()


def _keep_pictures(entry, content):
    """For a scan the clerk compares every date with the page. Not if there are personal data on it."""
    if entry.has_personal_data or entry.pages.exists():
        return
    CalendarPage.objects.bulk_create(
        CalendarPage(calendar=entry, number=number, image=image) for number, image in enumerate(page_images(content), 1)
    )


def forget_document(entry):
    entry.document = None
    entry.save(update_fields=["document"])


def clean_up():
    """Nightly: documents that nobody decided about, imports nobody finished, pictures nobody needs any more."""
    now = timezone.now()
    CalendarImport.objects.filter(document__isnull=False, created_at__lt=now - timedelta(days=1)).update(document=None)
    last = CalendarImport.last_applied()
    old = CalendarImport.objects.filter(created_at__lt=now - timedelta(days=30))
    old.exclude(state=State.APPLIED).delete()
    CalendarPage.objects.filter(calendar__created_at__lt=now - timedelta(days=30)).delete()
    # Only the last import can be undone, the source of the others is no longer needed.
    old.exclude(pk=last.pk if last else None).update(source={}, before={}, after={})
