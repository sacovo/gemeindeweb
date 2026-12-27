"""Everything that changes a dossier. The views only talk to these functions, also in the public demo."""

import hashlib
import json
import re
from contextlib import contextmanager
from pathlib import PurePath

from django.conf import settings
from django.core.cache import cache
from django.core.exceptions import ObjectDoesNotExist
from django.db import DatabaseError, transaction
from django.db.models import BigIntegerField, Case, F, Sum, When
from django.utils import timezone

from apps.core.models import SiteConfig
from apps.forms import crypto, uploads
from apps.precheck import dossier as precheck
from apps.publications import pdf

from . import completeness, demo, inspection, steps, storage, tasks
from .models import (
    Dossier,
    DossierFile,
    Mail,
    PermitSettings,
    Requirement,
    Snapshot,
    expiry,
    hashed,
)

MAX_FILE = 50 * 1024 * 1024
MAX_DOSSIER = 300 * 1024 * 1024
MAX_FILES = 60


class Refused(Exception):
    """Something the person can understand and act on. The text is shown to them."""

    def __init__(self, text, status=422):
        super().__init__(text)
        self.text, self.status = text, status


class Wait(Exception):
    """This part does not fit. `next` is the one we are waiting for."""

    def __init__(self, next_part):
        super().__init__(next_part)
        self.next = next_part


def is_demo():
    return bool(settings.DEMO_FOLDER)


def available():
    return is_demo() or crypto.available()


# Opening and changing


def load(token):
    """The dossier behind a link, or None. Links are compared by checksum, so timing tells nothing."""
    if is_demo():
        return demo.load(token)
    return Dossier.objects.live().filter(token_hash=hashed(token), link_until__gt=timezone.localdate()).first()


@contextmanager
def editing(token):
    """Locks the dossier, so that two people never overwrite each other unnoticed."""
    if is_demo():
        dossier = demo.load(token)
        if dossier is None:
            raise ObjectDoesNotExist
        yield dossier
        demo.save(dossier)
        return
    with transaction.atomic():
        rows = Dossier.objects.live().select_for_update()
        dossier = rows.get(token_hash=hashed(token), link_until__gt=timezone.localdate())
        yield dossier
        dossier.save()


def start(level, email, fields=None, kind=None):
    dossier = Dossier(level=level)
    dossier.data = {"email": email, "fields": {**(fields or {}), "email": email}, "kind": kind}
    dossier.renew_link()
    dossier.touch()
    if is_demo():
        dossier.demo_files = []
        demo.save(dossier)
        return dossier
    with transaction.atomic():
        while Dossier.objects.filter(reference=dossier.reference).exists():
            dossier.reference = Dossier._meta.get_field("reference").get_default()
        dossier.save()
        tell(dossier, Mail.Kind.LINK)
    return dossier


def tell(dossier, kind):
    if is_demo():
        return
    mail = Mail.objects.create(dossier=dossier, kind=kind)
    transaction.on_commit(lambda: tasks.queue(mail.pk), robust=True)


def discard(dossier):
    """The person deletes the draft."""
    from apps.core.personal_data import erase

    demo.remove(dossier) if is_demo() else erase(dossier)


# Files


def files(dossier, unfinished=False):
    if is_demo():
        return list(dossier.demo_files)
    rows = dossier.files.select_related("requirement").defer("key_encrypted")
    return list(rows if unfinished else rows.filter(is_complete=True))


def may_upload(dossier):
    return dossier.is_draft or dossier.status == Dossier.Status.WAITING


def clean_name(name):
    """Only the last piece, only harmless characters. The ending is added once the content is known."""
    last = re.split(r"[\\/]", name or "")[-1]
    return re.sub(r"[^\w .()-]", "_", last).strip(" .")[:100] or "Datei"


def with_ending(name, mime, ending):
    path = PurePath(name)
    if path.suffix.lower() in uploads.SUFFIXES[mime]:
        return name
    return (path.stem if path.suffix else name) + ending


def _requirement(dossier, value):
    kind = completeness.kind_of(dossier)
    if not (value and str(value).isdigit() and kind):
        return None
    return Requirement.objects.filter(pk=value, kind=kind).first()


def _check_size(dossier, size):
    if size <= 0:
        raise Refused("Die Datei ist leer.")
    if size > MAX_FILE:
        raise Refused("Die Datei ist zu gross. Möglich sind 50 MB pro Datei.", 413)
    rows = files(dossier, unfinished=True)
    if len(rows) >= MAX_FILES:
        raise Refused(f"Möglich sind höchstens {MAX_FILES} Dateien.")
    if sum(f.size for f in rows) + size > MAX_DOSSIER:
        raise Refused("Zusammen sind höchstens 300 MB möglich. Entfernen Sie zuerst eine Datei.", 413)


def _check_room(size):
    """Counts what has arrived. Announcing files costs nothing, so it must not take the space of others."""
    arrived = Case(When(is_complete=True, then=F("size")), default=F("parts") * storage.PART)
    total = DossierFile.objects.aggregate(total=Sum(arrived, output_field=BigIntegerField()))["total"] or 0
    if not storage.has_room(size) or total + size > settings.PERMITS_MAX_BYTES:
        raise Refused(FULL, 507)


FULL = (
    "Wir können im Moment keine Dateien annehmen. Ihre Angaben und die bisherigen Dateien sind gespeichert. "
    "Versuchen Sie es später nochmals oder rufen Sie uns an."
)
WRONG_TYPE = "Diese Datei ist kein PDF, JPG oder PNG. Speichern Sie Pläne als PDF, Fotos als JPG."


@transaction.atomic
def begin_upload(dossier, name, size, slot, mark=""):
    """Starts an upload, or finds the same one again after an interruption."""
    # Waits while the dossier is being sent. A file that slips in would be missing in what was sent.
    dossier.status = Dossier.objects.select_for_update().values_list("status", flat=True).get(pk=dossier.pk)
    if not may_upload(dossier):
        raise Refused("Dieses Dossier ist schon gesendet.", 409)
    mark = hashlib.sha256(f"{mark}:{name}:{size}:{slot}".encode()).hexdigest()
    earlier = dossier.files.filter(is_complete=False, mark=mark).first()
    if earlier:
        return earlier
    _check_size(dossier, size)
    _check_room(size)
    file = DossierFile(dossier=dossier, requirement=_requirement(dossier, slot), size=size, mark=mark)
    file.name, file.key_text = clean_name(name), storage.new_key().hex()
    file.save()
    dossier.touch()
    return file


def add_part(dossier, file_pk, index, data, until=None):
    """Returns the file. Parts arrive in order; one that is there already does no harm."""
    if not may_upload(dossier):
        raise Refused("Dieses Dossier ist schon gesendet.", 409)
    with transaction.atomic():
        file = dossier.files.select_for_update().get(pk=file_pk)
        if index < file.parts or file.is_complete:
            return file
        if index != file.parts or len(data) != storage.part_size(file.size, index):
            raise Wait(file.parts)
        wrong = index == 0 and not uploads.detect(data[:16])[0]
        if not wrong:
            _check_room(len(data))
            try:
                storage.write(file, index, data)
            except storage.Full as error:
                raise Refused(FULL, 507) from error
            if index == 0:
                file.content_type, ending = uploads.detect(data[:16])
                file.name = with_ending(file.name, file.content_type, ending)
            file.parts += 1
            file.save()
    if wrong:
        remove_file(dossier, file)
        raise Refused(WRONG_TYPE, 415)
    if file.parts == storage.parts_of(file.size):
        _finish_upload(file, until)
    return file


def _finish_upload(file, until=None):
    digest = hashlib.sha256()
    for part in storage.read(file):
        digest.update(part)
    file.sha256, file.is_complete = digest.hexdigest(), True
    file.info = inspection.inspect(storage.read(file), until)
    try:
        file.save(force_update=True)
    except DatabaseError as error:  # Removed or sent without it in the meantime
        raise Refused("Diese Datei wurde inzwischen entfernt.", 409) from error


def add_whole(dossier, upload, slot, until=None):
    """An ordinary file field, for browsers without JavaScript. `upload` comes from LimitedUploadHandler."""
    if not may_upload(dossier):
        raise Refused("Dieses Dossier ist schon gesendet.", 409)
    if upload.too_large:
        raise Refused("Die Datei ist zu gross. Ohne JavaScript sind 10 MB pro Datei und 30 MB zusammen möglich.", 413)
    _check_size(dossier, upload.size)
    if is_demo():
        return _pretend(dossier, upload, slot, until)
    file = begin_upload(dossier, upload.name, upload.size, slot, mark=f"{timezone.now()}")
    try:
        for index in range(storage.parts_of(upload.size)):
            upload.seek(index * storage.PART)
            file = add_part(dossier, file.pk, index, upload.read(storage.PART), until)
    except Refused as error:
        if DossierFile.objects.filter(pk=file.pk).exists():
            remove_file(dossier, file)
        raise error
    return file


def _pretend(dossier, upload, slot, until=None):
    """Looks at the file, remembers name and size, and forgets the content."""
    content = upload.open().read()
    mime, ending = uploads.detect(content)
    if not mime:
        raise Refused(WRONG_TYPE, 415)
    file = DossierFile(size=upload.size, content_type=mime, requirement=_requirement(dossier, slot), is_complete=True)
    file.name = with_ending(clean_name(upload.name), mime, ending)
    file.sha256, file.info = hashlib.sha256(content).hexdigest(), inspection.inspect([content], until)
    dossier.demo_files.append(file)
    return file


def find_file(dossier, pk):
    """Only among the files of this dossier. The number of a file opens nothing on its own."""
    if is_demo():
        return next((f for f in dossier.demo_files if f.pk == pk), None)
    return dossier.files.filter(pk=pk).first()


def remove_file(dossier, file):
    if file.is_sent or not may_upload(dossier):
        raise Refused("Diese Datei ist schon gesendet und bleibt im Dossier.", 409)
    if is_demo():
        dossier.demo_files = [f for f in dossier.demo_files if f.pk != file.pk]
        return
    DossierFile.objects.filter(pk=file.pk).delete()
    transaction.on_commit(lambda: storage.remove(file))


# Sending


def content_of(dossier, rows, message="", number=1):
    kind = completeness.kind_of(dossier) if dossier.is_application else None
    found = completeness.check(dossier, rows)
    sections = []
    for name, title, entry in steps.entries(dossier):
        lines = [[q.label, q.text] for q in entry.answered]
        if name == "was" and kind:
            lines.insert(0, ["Art des Vorhabens", kind.name])
        sections.append([title, lines])
    slots = completeness.slots(dossier, rows)
    # Only in the first one. Later rules must not turn up next to documents that were sent afterwards.
    compared = precheck.for_sending(dossier, kind) if number == 1 else None
    return {
        "format": 1,
        "commune": SiteConfig.load().full_name,
        "reference": dossier.reference_text,
        "level": dossier.level,
        "sections": sections,
        "files": [
            {
                "id": str(f.pk),
                "document": slot["name"],
                "name": f.name,
                "size": f.size,
                "type": f.content_type,
                "sha256": f.sha256,
                "seen": completeness.seen(f),
            }
            for slot in slots
            for f in slot["files"]
        ],
        "not_needed": [[s["name"], s["not_needed"]] for s in slots if s["not_needed"] and not s["files"]],
        "open": [p.text for p in found["missing"]] + [p.text for p in found["unclear"]],
        "signatures": [list(row) for row in steps.signatures(dossier)] if dossier.is_application else [],
        "message": message,
        "precheck": compared,
    }


def render_pdf(content, checksum, sent_at, number=1):
    context = {
        "content": content,
        "checksum": checksum,
        "sent_at": sent_at,
        "number": number,
        "site": SiteConfig.load(),
        "permit_settings": PermitSettings.load(),
        "demo": is_demo(),
    }
    return pdf.render("permits/dossier_pdf.html", context)


def _snapshot(dossier, message=""):
    now = timezone.now()
    # First, so that a part arriving right now cannot finish a file that is not in the list.
    for file in dossier.files.filter(is_complete=False):
        remove_file(dossier, file)
    rows = files(dossier)
    number = dossier.snapshots.count() + 1
    content = {**content_of(dossier, rows, message, number), "number": number, "sent_at": now.isoformat()}
    canonical = Snapshot.canonical(content)
    checksum = hashlib.sha256(canonical).hexdigest()
    document = render_pdf(content, checksum, now, number)
    dossier.files.filter(pk__in=[f.pk for f in rows]).update(is_sent=True)
    return Snapshot.objects.create(
        dossier=dossier,
        number=number,
        sent_at=now,
        content_encrypted=crypto.encrypt(canonical),
        sha256=checksum,
        pdf_encrypted=crypto.encrypt(document),
        pdf_sha256=hashlib.sha256(document).hexdigest(),
    )


def submit(dossier):
    """Call inside editing(). Freezes what was sent and tells both sides."""
    if not dossier.is_draft:
        return
    if completeness.check(dossier, files(dossier))["blocked"]:
        raise Refused("Es fehlen noch Angaben.")
    if dossier.is_application and not PermitSettings.load().offers_application:
        raise Refused("Gesuche nimmt die Gemeinde hier nicht mehr an. Ihre Angaben bleiben bis zum Ablauf gespeichert.")
    dossier.submitted_at = timezone.now()
    if is_demo():
        dossier.status = Dossier.Status.NEW
        for file in dossier.demo_files:
            file.is_sent = True
        return
    _snapshot(dossier)
    dossier.status = Dossier.Status.NEW
    dossier.delete_on, dossier.link_until = None, expiry(60)
    tell(dossier, Mail.Kind.RECEIVED)
    tell(dossier, Mail.Kind.OFFICE)


def supplement(dossier, message):
    """Documents the building office asked for."""
    if dossier.status != Dossier.Status.WAITING:
        raise Refused("Im Moment braucht die Bauverwaltung nichts Weiteres.", 409)
    if not message and not dossier.files.filter(is_complete=True, is_sent=False).exists():
        raise Refused("Laden Sie zuerst eine Datei hoch, oder schreiben Sie eine Antwort.")
    _snapshot(dossier, message)
    dossier.requests.filter(answered_at=None).update(answered_at=timezone.now())
    dossier.status = Dossier.Status.NEW
    dossier.downloaded_at = None
    tell(dossier, Mail.Kind.OFFICE)


def demo_pdf(dossier):
    content = content_of(dossier, files(dossier)) | {"number": 1, "sent_at": dossier.submitted_at.isoformat()}
    checksum = hashlib.sha256(Snapshot.canonical(content)).hexdigest()
    # Nothing changes after sending, and drawing it is a lot of work for a click.
    key = f"permits:demo-pdf:{checksum}"
    document = cache.get(key)
    if document is None:
        document = render_pdf(content, checksum, dossier.submitted_at)
        cache.set(key, document, demo.SECONDS)
    return document


def read_snapshot(snapshot):
    """(content, unchanged). Raises crypto.Unreadable when no key fits."""
    canonical = crypto.decrypt(snapshot.content_encrypted)
    return json.loads(canonical), hashlib.sha256(canonical).hexdigest() == snapshot.sha256
