import logging
import time

from celery import shared_task
from django.contrib.contenttypes.models import ContentType

from . import content, model
from .check import check_file, check_text
from .models import Confirmation, Hint
from .review import file_key, text_key

logger = logging.getLogger(__name__)


def scan(pause=0.0, seconds=20):
    """Goes through public content and yields (object, hint). Reads the text again every time, stores only counts."""
    try:
        with model.people(seconds) as ask:
            yield from _scan(pause, ask)
    except model.Unavailable:
        # Not installed, or it broke while starting or in the middle: once more from the start with rules only.
        yield from _scan(pause, None)


def _scan(pause, ask):
    seen = {}
    for rows in content.unclear():
        kind = ContentType.objects.get_for_model(rows.model)
        for obj in rows.iterator(chunk_size=100):
            seen.setdefault(kind.pk, set()).add(obj.pk)
            try:
                yield obj, scan_object(obj, ask)
            except model.Unavailable:
                raise
            except Exception as error:
                # The message of an exception can contain the text.
                logger.error("Could not check %s %s: %s", obj._meta.label, obj.pk, type(error).__name__)  # noqa: TRY400
            time.sleep(pause)
    # Deleted since, expired, or answered with "Ja".
    for hint in Hint.objects.only("content_type_id", "object_id").iterator():
        if hint.object_id not in seen.get(hint.content_type_id, ()):
            hint.delete()
    for kind in ContentType.objects.filter(pk__in=Confirmation.objects.values("content_type")):
        existing = kind.model_class()._base_manager.values("pk")
        Confirmation.objects.filter(content_type=kind).exclude(object_id__in=existing).delete()


def scan_object(obj, ask=None):
    """What somebody has confirmed word for word is not listed again."""
    texts, files = content.texts(obj), content.files(obj)
    known = Confirmation.objects.known([text_key(texts), *(file_key(f) for f in files)])
    checks = []
    if text_key(texts) not in known:
        whole = "\n\n".join(text for _label, text in texts)
        checks.append(_strictly(check_text(whole, seconds=0, ask=ask), ask))
    for file in files:
        if file_key(file) in known:
            continue
        try:
            with file.open() as opened:
                checks.append(_strictly(check_file(opened, seconds=0, ask=ask), ask))
        except OSError:
            continue
    return Hint.store(obj, checks)


def _strictly(check, ask):
    if ask and check.model_failed:
        raise model.Unavailable("stopped")
    return check


@shared_task(ignore_result=True)
def scan_public_content():
    """Nightly, with pauses, so that it never keeps the server busy."""
    return sum(1 for _obj, hint in scan(pause=0.2) if hint.is_open)
