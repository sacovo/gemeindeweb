"""Files: limited while they arrive, checked by content, kept encrypted."""

import re
from io import BytesIO
from pathlib import PurePath

from django.core.files.uploadedfile import InMemoryUploadedFile
from django.core.files.uploadhandler import FileUploadHandler
from django.db.models import Sum

from . import crypto
from .models import Upload

MAX_FILE = 10 * 1024 * 1024
MAX_REQUEST = 30 * 1024 * 1024
# All files together that wait for a form to be sent. They are in the database, which must not fill the disk.
MAX_WAITING = 2 * 1024 * 1024 * 1024
FULL = "Im Moment können wir keine Dateien annehmen. Versuchen Sie es später nochmals oder melden Sie sich bei uns."
TYPES = [
    (b"%PDF-", "application/pdf", ".pdf"),
    (b"\xff\xd8\xff", "image/jpeg", ".jpg"),
    (b"\x89PNG\r\n\x1a\n", "image/png", ".png"),
]
SUFFIXES = {"application/pdf": {".pdf"}, "image/jpeg": {".jpg", ".jpeg"}, "image/png": {".png"}}
ACCEPT = ".pdf,.jpg,.jpeg,.png,application/pdf,image/jpeg,image/png"


class LimitedUploadHandler(FileUploadHandler):
    """Drops what is too large but reads on, so that the other fields of the form are not lost."""

    def __init__(self, request=None):
        super().__init__(request)
        self.total = 0

    def new_file(self, *args, **kwargs):
        super().new_file(*args, **kwargs)
        self.buffer, self.too_large = BytesIO(), False

    def receive_data_chunk(self, raw_data, start):
        if self.too_large:
            return
        self.total += len(raw_data)
        self.buffer.write(raw_data)
        if self.buffer.tell() > MAX_FILE or self.total > MAX_REQUEST:
            self.total -= self.buffer.tell()
            self.buffer, self.too_large = BytesIO(), True

    def file_complete(self, file_size):
        self.buffer.seek(0)
        file = InMemoryUploadedFile(self.buffer, self.field_name, self.file_name, "", file_size, None)
        file.too_large = self.too_large
        return file


def detect(content):
    """The type by content. The name and the type sent by the browser prove nothing."""
    return next(((mime, suffix) for magic, mime, suffix in TYPES if content.startswith(magic)), (None, None))


def stored_name(file):
    """Harmless, and with an ending that fits the content."""
    mime, suffix = detect(file.open().read(16))
    stem = re.sub(r"[^\w .()-]", "_", PurePath(file.name).stem).strip(" .")[:80] or "Datei"
    given = PurePath(file.name).suffix.lower()
    return stem + (given if given in SUFFIXES[mime] else suffix)


def problem(file):
    if file.too_large:
        return f"«{file.name}» ist zu gross. Möglich sind 10 MB pro Datei und 30 MB zusammen."
    if not file.size:
        return f"«{file.name}» ist leer."
    file.seek(0)
    if not detect(file.read(16))[0]:
        return f"«{file.name}» ist kein PDF, JPG oder PNG."
    return None


def has_room(size):
    waiting = Upload.objects.filter(submission=None).aggregate(total=Sum("size"))["total"] or 0
    return waiting + size <= MAX_WAITING


def store(file, form, key):
    content = file.open().read()
    return Upload.objects.create(
        form=form,
        field_key=key,
        content_type=detect(content)[0],
        size=len(content),
        name_encrypted=crypto.encrypt(stored_name(file).encode()),
        content_encrypted=crypto.encrypt(content),
    )
