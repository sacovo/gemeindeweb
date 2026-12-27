"""Asks once more when the answer is "Nein" and something looks like personal data. The same everywhere.

    with Reader() as reader:
        review = Review(content.texts(obj), content.files(obj), seen=request.POST.getlist(SEEN), reader=reader)
    if review.question:   # show it with admin/pii/question.html, do not publish
    else:                 # publish, then review.save(obj)

The question carries a seal of exactly these texts and files. Only the server can make it, so a request that
skips the question has none, and a text that was changed needs a new one. Never publish because a request says that
the question was answered: only the seal in `_pii_seen` counts.

PersonalDataAdmin (apps/core/admin.py) does all this for its forms, and PublishDialogForm (forms.py) for a dialog. Use
Review yourself where publishing happens elsewhere.
"""

import hmac
import time
from contextlib import ExitStack
from dataclasses import replace

from django.conf import settings
from django.utils.crypto import salted_hmac
from django.utils.html import escape, format_html
from django.utils.safestring import mark_safe

from . import content, model, rules
from .check import LABELS, Check, check_file, check_text, describe
from .models import Confirmation, Hint

# Sent along by the templates in admin/pii
SEEN, FLAGGED, ANSWER = "_pii_seen", "_pii_flagged", "_pii_answer"
LOOK = "Bitte schauen Sie kurz nach, der Hinweis steht oben."
CONTEXT, MOST_LINES = 90, 25


def text_key(texts):
    """A keyed checksum: without SECRET_KEY nobody can try out names against it."""
    normal = "\0".join(" ".join(text.split()) for _label, text in texts)
    return salted_hmac("apps.pii.text", normal, algorithm="sha256").hexdigest()


def file_key(file):
    return salted_hmac("apps.pii.file", file.checksum, algorithm="sha256").hexdigest()


class Reader:
    """Checks several texts and files with one time limit for all, and starts the model once at most."""

    def __init__(self):
        self.stack, self.ask, self.failed = ExitStack(), None, False
        self.model_until = self.files_until = None

    def __enter__(self):
        return self

    def __exit__(self, *error):
        return self.stack.__exit__(*error)

    def _model(self):
        if self.failed or not settings.PII_SECONDS or not model.installed():
            return None
        now = time.monotonic()
        self.model_until = self.model_until or now + settings.PII_SECONDS
        try:
            if now > self.model_until:
                raise model.Unavailable("late")
            self.ask = self.ask or self.stack.enter_context(model.people(settings.PII_SECONDS))
        except model.Unavailable:
            self.failed = True
            return None
        return self.ask

    def _note(self, check):
        self.failed = self.failed or check.model_failed
        return replace(check, model_failed=self.failed and not check.with_model)

    def text(self, text):
        return self._note(check_text(text, seconds=0, ask=self._model()))

    def file(self, file):
        now = time.monotonic()
        self.files_until = self.files_until or now + settings.PII_PDF_SECONDS
        if now >= self.files_until:
            return Check(unread="Die Datei konnte nicht geprüft werden, es dauerte zu lange.")
        try:
            with file.open() as opened:
                return self._note(check_file(opened, seconds=0, ask=self._model(), pdf_seconds=self.files_until - now))
        except OSError:
            return Check(unread="Die Datei konnte nicht geprüft werden, sie lässt sich nicht öffnen.")

    def texts(self, texts):
        """One check for all fields: a role in one field explains a name in another."""
        whole, places = "", []
        for label, text in texts:
            places.append((label, len(whole), len(whole) + len(text)))
            whole += text + "\n\n"
        result = self.text(whole)
        for label, start, end in places:
            findings = tuple(
                rules.Finding(f.category, f.start - start, min(f.end, end) - start)
                for f in result.findings
                if start <= f.start < end
            )
            unread = result.unread if end > len(result.text) else ""
            yield label, replace(result, text=whole[start:end], findings=findings, unread=unread)


class Review:
    """One look at everything an object consists of.

    before: (texts, files) that got a "Nein" earlier. Then only new findings are a question. Unless `trust`,
    it counts only if that earlier text was confirmed or harmless.
    """

    def __init__(self, texts, files=(), *, seen=(), before=None, trust=False, reader=None):
        if reader is None:
            with Reader() as reader:
                return self.__init__(texts, files, seen=seen, before=before, trust=trust, reader=reader)
        self.texts_key = text_key(texts) if texts else ""
        file_keys = {file_key(file): file for file in files}
        self.keys = [k for k in (self.texts_key, *file_keys) if k]
        old_texts, old_files = before or ((), ())
        old_key, old_file_keys = text_key(old_texts), {file_key(f) for f in old_files}
        known = Confirmation.objects.known([*self.keys, old_key, *old_file_keys])
        if old_texts and not trust and old_key not in known:
            old_texts = ()
        if not trust:
            old_file_keys &= known

        self.checks, asks, self._confirm = [], [], []
        if texts and self.texts_key not in known:
            found = [(label, check) for label, check in reader.texts(texts) if check]
            old = "\n".join(text for _label, text in old_texts)
            new = [(label, check) for label, check in found if not old or _is_new(check, old)]
            self.checks += found
            asks += new
            if new or (found and old_key in known):
                self._confirm.append(self.texts_key)
        for key, file in file_keys.items():
            if key in known or key in old_file_keys:
                continue
            check = reader.file(file)
            if check:
                self.checks.append((file.label, check))
                asks.append((file.label, check))
                self._confirm.append(key)

        # The model is installed but did not answer: then "nothing found" is worth less, and people should know.
        self.model_failed = reader.failed
        self.token = salted_hmac("apps.pii.confirm", "\0".join(self.keys), algorithm="sha256").hexdigest()
        confirmed = any(hmac.compare_digest(self.token.encode(), str(given).encode()) for given in seen)
        self.question = _question(self.token, asks) if asks and not confirmed else None

    @classmethod
    def of(cls, obj, **kwargs):
        return cls(content.texts(obj), [*content.files(obj), *content.library(obj)], **kwargs)

    def covers(self, obj):
        """Is the object still the one that was looked at?"""
        texts = content.texts(obj)
        files = [file_key(f) for f in [*content.files(obj), *content.library(obj)]]
        return self.keys == [k for k in (text_key(texts) if texts else "", *dict.fromkeys(files)) if k]

    def save(self, obj):
        """After the answer "Nein" was saved. Keeps numbers and checksums, never what was found."""
        if self.question:
            raise ValueError("The question is still open.")
        for key in self._confirm:
            Confirmation.objects.get_or_create(key=key, defaults=Confirmation.target(obj))
        if self.checks:
            Hint.store(obj, [check for _label, check in self.checks], confirmed=True)
        else:
            Hint.objects.for_object(obj).delete()


def _is_new(check, old):
    return check.unread or any(check.text[f.start : f.end] not in old for f in check.findings)


def review_change(instance, *, seen=(), field="personal_data", no="no", texts=None, changed=True):
    """For a form, before it saves. None: the answer is not "Nein", or nothing changed since it was given."""
    if getattr(instance, field) != no:
        return None
    old = type(instance)._base_manager.filter(pk=instance.pk).first() if instance.pk else None
    asked = bool(old) and Hint.objects.for_object(old).open().exists()
    publishing = getattr(instance, "is_published", False) and not (old and old.is_published)
    if not (changed or asked or publishing):
        return None
    texts = content.texts(instance) if texts is None else texts
    files = [*content.files(instance), *content.library(instance)]
    before = None
    if old and not asked and getattr(old, field) == no:
        before = content.texts(old), [*content.files(old), *content.library(old)]
        same_files = {file_key(f) for f in files} <= {file_key(f) for f in before[1]}
        if not publishing and text_key(before[0]) == text_key(texts) and same_files:
            return None
    return Review(texts, files, seen=seen, before=before, trust=not publishing)


def _question(token, asks):
    counts = {}
    for _label, check in asks:
        for category, number in check.counts().items():
            counts[category] = counts.get(category, 0) + number
    officials = counts.pop(rules.OFFICIAL, 0)
    return {
        "prefix": "",
        "token": token,
        "found": describe(counts),
        "officials": describe({rules.OFFICIAL: officials}),
        "unread": list(dict.fromkeys(check.unread for _label, check in asks if check.unread)),
        "model_failed": any(check.model_failed for _label, check in asks),
        "places": [(label, excerpts(check.text, check.findings)) for label, check in asks if check.findings],
    }


def excerpts(text, findings):
    """The lines around the findings, with marks. Long lines are cut."""
    result, spans = [], sorted((f.start, f.end, f.category) for f in findings)
    position = 0
    while position < len(spans) and len(result) < MOST_LINES:
        start = max(text.rfind("\n", 0, spans[position][0]) + 1, spans[position][0] - CONTEXT)
        end = spans[position][1]
        html, cursor = "… " if start and text[start - 1] != "\n" else "", start
        while (
            position < len(spans) and spans[position][0] <= end + CONTEXT and "\n" not in text[end : spans[position][0]]
        ):
            first, last, category = spans[position]
            position += 1
            if first < cursor:
                continue
            html += escape(text[cursor:first]) + format_html(
                '<mark title="{}">{}</mark>', LABELS[category][0], text[first:last]
            )
            cursor = end = last
        line_end = text.find("\n", cursor)
        stop = min(line_end if line_end >= 0 else len(text), cursor + CONTEXT)
        html += escape(text[cursor:stop]) + (" …" if stop < (line_end if line_end >= 0 else len(text)) else "")
        result.append(mark_safe(html))  # noqa: S308 (every part is escaped above)
    return result
