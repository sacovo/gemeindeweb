"""Which texts and files belong to an object, and which objects are public without a clear answer.

A model can say it itself:
    pii_texts()     [(label, text)], if its text is not in plain fields
    pii_files()     [File], if its files are not in a FileField
    pii_library()   [File], files of the library it uses. Checked when somebody answers, but not in the
                    nightly scan, because the library is scanned on its own
    pii_public()    class method, a queryset with what visitors can see. The nightly scan looks at nothing else
    pii_admin_url() where the answer can be changed, if that is not the object's own form
"""

import hashlib
from collections.abc import Callable
from dataclasses import dataclass

from django.apps import apps
from django.db import models

from apps.core.models import HtmlField
from apps.core.personal_data import PersonalData

from .check import plain


@dataclass(frozen=True)
class File:
    label: str
    checksum: str  # SHA-256 of the content
    open: Callable  # returns an open binary file


def models_with_question():
    return [m for m in apps.get_models() if issubclass(m, PersonalData)]


def _text_fields(model):
    for field in model._meta.concrete_fields:
        if isinstance(field, (models.CharField, models.TextField)) and not (
            field.choices or not field.editable or isinstance(field, (models.URLField, models.SlugField))
        ):
            yield field


def _value(obj, field):
    value = getattr(obj, field.attname) or ""
    # As it will be stored, so that a text has the same checksum in the form and afterwards.
    return field.sanitise(value) if isinstance(field, HtmlField) else value


def texts(obj):
    if hasattr(obj, "pii_texts"):
        pairs = obj.pii_texts()
    else:
        pairs = [(str(f.verbose_name), _value(obj, f)) for f in _text_fields(type(obj))]
    return as_text(pairs)


def as_text(pairs):
    return [(label, plain(str(value))) for label, value in pairs if value]


def files(obj):
    if hasattr(obj, "pii_files"):
        return obj.pii_files()
    fields = [f for f in obj._meta.concrete_fields if isinstance(f, models.FileField)]
    return [_from_field(getattr(obj, f.attname)) for f in fields if getattr(obj, f.attname)]


def _from_field(file):
    with file.open("rb") as opened:
        checksum = hashlib.file_digest(opened, "sha256").hexdigest()
    return File("Datei", checksum, lambda: file.open("rb"))


def library(obj):
    return obj.pii_library() if hasattr(obj, "pii_library") else []


def unclear():
    """Querysets of public content whose question is open or answered with "Nein"."""
    for model in models_with_question():
        if hasattr(model, "pii_public"):
            rows = model.pii_public()
        else:
            rows = model._default_manager.all()
        yield rows.exclude(personal_data=PersonalData.Answer.YES)
    # Official notices had their own question before the common one existed.
    yield apps.get_model("notices.Notice").objects.public().filter(contains_personal_data=False)
