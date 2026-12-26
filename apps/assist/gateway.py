"""The only exit. Nothing else in this project sends data to an AI provider.

ask() sends a text, read_document() a whole PDF.

Callers never hand over a text. They name a task and an object of the type this task accepts, and the task itself
picks the fields. So nothing from forms, accounts or logs can be passed, not even by mistake. Those apps never import
apps.assist, and nothing here imports them. Only provider.py opens a connection.

A new task is a Task that accepts one type of object, and is listed in _tasks(): one place shows everything that may
leave the server. A model only proposes. Read its answer with code that takes known fields in a known form, check it
(see waste/checks.py), and save nothing before a person has confirmed it. Tests use a fake provider, never the network.
"""

import io
import ipaddress
import socket
import time
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass
from urllib.parse import urlsplit

from django.conf import settings
from django.db import transaction
from django.db.models import TextChoices

from apps.pii import rules
from apps.pii.check import check_file, check_text

from . import provider
from .models import AssistSettings, Call, Region, Release, Role


class DataClass(TextChoices):
    PUBLIC = "public", "Öffentlich"
    INTERNAL = "internal", "Interner Entwurf"
    PERSONAL = "personal", "Personendaten"
    SENSITIVE = "sensitive", "Besonders schützenswert"


YES, COMMUNE, RELEASE, NO = "yes", "commune", "release", "no"
# The table "What may go where" of the specification.
# COMMUNE: a switch in the settings. RELEASE: recorded contract and assessment, see models.Release.
RULES = {
    DataClass.PUBLIC: {Region.LOCAL: YES, Region.SWISS: YES, Region.EU: YES, Region.OTHER: COMMUNE},
    DataClass.INTERNAL: {Region.LOCAL: YES, Region.SWISS: RELEASE, Region.EU: RELEASE, Region.OTHER: NO},
    DataClass.PERSONAL: {Region.LOCAL: YES, Region.SWISS: RELEASE, Region.EU: RELEASE, Region.OTHER: NO},
    DataClass.SENSITIVE: {Region.LOCAL: YES, Region.SWISS: NO, Region.EU: NO, Region.OTHER: NO},
}
# Levels a release covers
_COVERS = {
    Release.Level.INTERNAL: {DataClass.INTERNAL},
    Release.Level.PERSONAL: {DataClass.INTERNAL, DataClass.PERSONAL},
}

_WHO = "Freigeben kann das nur die Administration (Superuser) unter «KI-Hilfe»."
REASONS = {
    "off": "Die KI-Hilfe ist ausgeschaltet.",
    "incomplete": "Die KI-Hilfe ist noch nicht fertig eingerichtet.",
    "permission": "Dafür fehlt Ihnen das Recht.",
    "wrong_material": "Diese Art von Daten darf nicht gesendet werden.",
    "empty": "Es gibt keinen Text zum Lesen.",
    "size": "Das Dokument ist zu lang.",
    "public": f"An diesen Anbieter darf nichts gehen, auch nichts Öffentliches. {_WHO}",
    "internal": f"Dieser Text ist nicht öffentlich und der Anbieter dafür nicht freigegeben. {_WHO}",
    "personal": f"Der Text enthält wohl Personendaten, und der Anbieter ist dafür nicht freigegeben. {_WHO}",
    "sensitive": "Besonders schützenswerte Personendaten verlassen den eigenen Server nie. Das kann niemand ändern.",
    "unchecked": "Der Text konnte nicht vollständig auf Personendaten geprüft werden. Darum wurde er nicht gesendet.",
    "confirm": "Einen Scan kann das Programm nicht auf Personendaten prüfen. Das müssen Sie bestätigen.",
    "address": "Die Adresse des Anbieters ist nicht erlaubt.",
    "requests": "Die Anfragen für diesen Monat sind aufgebraucht.",
    "tokens": "Die Tokens für diesen Monat sind aufgebraucht.",
    "key": "Der Anbieter hat den Schlüssel nicht angenommen.",
    "busy": "Der Anbieter ist überlastet.",
    "unreachable": "Der Anbieter ist nicht erreichbar.",
    "timeout": "Der Anbieter hat zu lange gebraucht.",
    "certificate": "Das Zertifikat des Anbieters ist ungültig.",
    "rejected": "Der Anbieter hat die Anfrage abgelehnt.",
    "too_long": "Die Antwort war zu lang.",
    "format": "Die Antwort war nicht lesbar.",
    "stopped": "Die KI-Hilfe wurde inzwischen ausgeschaltet oder geändert.",
}


class NoAnswer(Exception):
    """Refused or failed. str() is a sentence for the clerk."""

    def __init__(self, reason):
        super().__init__(REASONS[reason])
        self.reason = reason


@dataclass(frozen=True)
class Task:
    label: str
    permission: str
    data_class: DataClass
    # Returns the type of object the task accepts
    accepts: Callable
    # Turns such an object into messages
    messages: Callable
    schema: dict
    max_chars: int
    max_output: int


def _tasks():
    from .summary import SUMMARY
    from .waste.task import WASTE_CALENDAR

    return {"waste_calendar": WASTE_CALENDAR, "business_summary": SUMMARY}


class Answer(TextChoices):
    """To the question whether a document contains personal data."""

    NO = "no", "Nein"
    YES = "yes", "Ja, gewöhnliche (Namen, Adressen)"
    SENSITIVE = "sensitive", "Ja, besonders schützenswerte (Gesundheit, Sozialhilfe, Strafen)"


@dataclass(frozen=True)
class Document:
    """A waste calendar as PDF, with what the clerk said about it."""

    content: bytes
    # The answer to "Enthält es Personendaten?": Answer, None if nobody answered
    answer: str | None = None
    # "Dieses Dokument ist öffentlich oder wird veröffentlicht"
    is_public: bool = False
    # "Ich habe nachgesehen, es stehen keine Privatpersonen darin". Needed if the text cannot be checked here
    seen_by_clerk: bool = False


READ = "read_document"
READ_PERMISSION = "waste.change_schedule"


def ask(name, subject, *, user, answer=None):
    """Sends one task to the configured provider, or raises NoAnswer.

    answer: what the clerk said to "Enthält es Personendaten?". Without one, the strictest rule applies.
    """
    task = _tasks()[name]
    config = AssistSettings.load()
    target = config.writer
    call = _new_call(name, target, user)
    with _noting_refusal(call):
        messages = _prepare(task, subject, user, config, answer, call)
        _reserve(call, call.size // 3, task.max_output)

    def attempt(seconds):
        return provider.chat(target, messages=messages, schema=task.schema, max_output=task.max_output, seconds=seconds)

    result = _send(call, target, attempt)
    call.tokens_in = result.tokens_in or call.tokens_in
    call.tokens_out = result.tokens_out or len(result.text) // 3
    call.save()
    return result


def read_document(document, *, user):
    """Sends a whole PDF to the document reader, or raises NoAnswer."""
    config = AssistSettings.load()
    target = config.reader
    call = _new_call(READ, target, user)
    with _noting_refusal(call):
        _prepare_document(document, user, config, call)
        _reserve(call, 0, 0)
    pages = _send(
        call, target, lambda seconds: provider.read_document(target, content=document.content, seconds=seconds)
    )
    call.pages = min(len(pages), 1000)
    call.save()
    return pages


def _new_call(name, target, user):
    return Call(
        task=name, user=user, host=target.host, model=target.model, region=target.region, result=Call.Result.REFUSED
    )


@contextmanager
def _noting_refusal(call):
    try:
        yield
    except NoAnswer as refusal:
        call.reason = refusal.reason
        call.save()
        raise


def _prepare(task, subject, user, config, answer, call):
    """Everything that is decided before something leaves the server."""
    if not config.is_on:
        raise NoAnswer("off")
    if not config.is_ready:
        raise NoAnswer("incomplete")
    if not user or not user.has_perm(task.permission):
        raise NoAnswer("permission")
    if type(subject) is not task.accepts():
        raise NoAnswer("wrong_material")
    messages = task.messages(subject)
    # Instructions are ours. What comes from the document is in the last message.
    text = messages[-1]["content"]
    call.size = sum(len(m["content"]) for m in messages)
    if not text.strip():
        raise NoAnswer("empty")
    if len(text) > task.max_chars:
        raise NoAnswer("size")
    call.data_class = _classify(task, text, answer, config.region)
    _check_target(call.data_class, Role.WRITER, config, user)
    return messages


def _prepare_document(document, user, config, call):
    if not config.is_on:
        raise NoAnswer("off")
    if not config.reader_is_ready:
        raise NoAnswer("incomplete")
    if not user or not user.has_perm(READ_PERMISSION):
        raise NoAnswer("permission")
    if type(document) is not Document or b"%PDF-" not in document.content[:1024]:
        raise NoAnswer("wrong_material")
    call.size = len(document.content)
    if call.size > settings.AI_READER_MAX_BYTES:
        raise NoAnswer("size")
    call.data_class = DataClass.PUBLIC if document.is_public is True else DataClass.INTERNAL
    check = check_file(io.BytesIO(document.content))
    if document.answer not in (Answer.NO, Answer.YES) or rules.AHV in check.counts():
        call.data_class = DataClass.SENSITIVE
    elif document.answer == Answer.YES or check.private:
        call.data_class = DataClass.PERSONAL
    elif (check.unread or check.model_failed) and not document.seen_by_clerk:
        # With a release for personal data there is nothing to confirm.
        if not _may_go(DataClass.PERSONAL, Role.READER, config):
            raise NoAnswer("confirm")
    _check_target(call.data_class, Role.READER, config, user)


def _check_target(data_class, role, config, user):
    # Also notices when the address in the environment has changed.
    Release.withdraw_moved(config, user)
    if not _may_go(data_class, role, config):
        raise NoAnswer(str(data_class))
    target = config.target(role)
    if target.promises_no_place:
        raise NoAnswer("address")
    _check_address(target.url, Region(target.region))


def _classify(task, text, answer, region):
    """The clerk's answer or the local check: whichever is stricter."""
    check = check_text(text)
    if answer not in (Answer.NO, Answer.YES) or rules.AHV in check.counts() or task.data_class == DataClass.SENSITIVE:
        return DataClass.SENSITIVE
    if answer == Answer.YES or check.level == "warning" or task.data_class == DataClass.PERSONAL:
        return DataClass.PERSONAL
    if (check.unread or check.model_failed) and region != Region.LOCAL:
        raise NoAnswer("unchecked")
    # People in office may be named in what is already public, not in a draft.
    if check.level == "officials" and task.data_class != DataClass.PUBLIC:
        return DataClass.PERSONAL
    return task.data_class


def _may_go(data_class, role, config):
    """Decided for every request anew. A contract that has ended counts from the next day on."""
    target = config.target(role)
    rule = RULES[data_class][target.region]
    if rule == RELEASE:
        release = Release.objects.filter(role=role).first()
        return bool(release and not release.problem(target) and data_class in _COVERS.get(release.level, ()))
    return rule == YES or rule == COMMUNE and config.public_elsewhere


def is_released(data_class, role):
    """For pages that ask the clerk only what is necessary."""
    return bool(_may_go(data_class, role, AssistSettings.load()))


def _check_address(url, region):
    """ "Own server" must really be one, and everybody else needs an encrypted connection."""
    parts = urlsplit(url)
    if not parts.hostname or parts.username or parts.password or parts.query or parts.fragment:
        raise NoAnswer("address")
    if region != Region.LOCAL:
        if parts.scheme != "https":
            raise NoAnswer("address")
        return
    try:
        port = parts.port or (443 if parts.scheme == "https" else 80)
        found = {info[4][0] for info in socket.getaddrinfo(parts.hostname, port, type=socket.SOCK_STREAM)}
    except (OSError, ValueError):
        raise NoAnswer("unreachable") from None
    if not found or not all(ipaddress.ip_address(a.split("%")[0]).is_private for a in found):
        raise NoAnswer("address")


def _reserve(call, estimate, max_output):
    """Counts the request before it is sent, so that several at once cannot exceed the limit."""
    with transaction.atomic():
        config = AssistSettings.objects.select_for_update().get(pk=1)
        requests, tokens = Call.objects.used()
        if requests + 1 > config.monthly_requests:
            raise NoAnswer("requests")
        if tokens + estimate + max_output > config.monthly_tokens:
            raise NoAnswer("tokens")
        call.result, call.attempts, call.tokens_in = Call.Result.SENT, 1, estimate
        call.save()


def _send(call, target, attempt):
    start = time.monotonic()
    call.result, call.reason = Call.Result.FAILED, "unreachable"
    try:
        answer = _attempts(call, target, attempt)
        call.result, call.reason = Call.Result.OK, ""
        return answer
    except provider.ProviderError as error:
        call.reason = error.reason
        raise NoAnswer(error.reason) from None
    finally:
        call.milliseconds = int((time.monotonic() - start) * 1000)
        call.save()


def _attempts(call, target, attempt):
    """At most two."""
    seconds = settings.AI_SECONDS_LOCAL if target.region == Region.LOCAL else settings.AI_SECONDS
    try:
        return attempt(seconds)
    except provider.ProviderError as error:
        if not error.again:
            raise
        time.sleep(settings.AI_PAUSE)
        config = AssistSettings.load()
        if not config.is_on:
            raise provider.ProviderError("stopped") from None
        if target not in (config.writer, config.reader):
            raise provider.ProviderError("stopped") from None
        if Call.objects.used()[0] + 1 > config.monthly_requests:
            raise
    call.attempts = 2
    call.save(update_fields=["attempts"])
    return attempt(seconds)
