"""check_text() for texts, check_file() for uploads. Both answer with a Check and never raise for bad input.

Show `check.message` to the person who uploads if there is a level. "unread" (a scan or a broken file) must never look
like "nothing found". Only warn: the person decides. A browser does not send a file twice, so save an upload
unpublished first, then show the warning and ask.

Findings are personal data themselves. Never store or log them, only `check.counts()` and the keyed checksum in
models.Confirmation.
"""

import html
import json
import re
import subprocess
from collections import Counter
from dataclasses import dataclass, field

from django.conf import settings

from . import model, rules

# Raise this when rules or model change: stored results of an older version are checked again.
VERSION = "2"
MAX_CHARS = 300_000
MAX_CHARS_MODEL = 60_000
MAX_BYTES = 30 * 1024 * 1024
MAX_PAGES = 200

LABELS = {
    rules.NAME: ("Name", "Namen"),
    rules.BIRTH: ("Geburts- oder Altersangabe", "Geburts- oder Altersangaben"),
    rules.ADDRESS: ("Adresse", "Adressen"),
    rules.PHONE: ("Telefonnummer", "Telefonnummern"),
    rules.EMAIL: ("E-Mail-Adresse", "E-Mail-Adressen"),
    rules.IBAN: ("Kontonummer (IBAN)", "Kontonummern (IBAN)"),
    rules.AHV: ("AHV-Nummer", "AHV-Nummern"),
    rules.PLATE: ("Kontrollschild", "Kontrollschilder"),
    rules.OFFICIAL: ("Name mit Amt oder Funktion", "Namen mit Amt oder Funktion"),
}


@dataclass(frozen=True)
class Check:
    """What was found and how thoroughly. Without findings it is still no proof that there is nothing."""

    text: str = field(repr=False, default="")
    findings: tuple = field(repr=False, default=())
    # Why something could not be checked, in words for the person who uploads. Empty if all was read.
    unread: str = ""
    # True: with the model. False: rules only.
    with_model: bool = False
    # Rules only, although a model is installed.
    model_failed: bool = False

    @property
    def private(self):
        return [f for f in self.findings if f.category != rules.OFFICIAL]

    @property
    def level(self):
        """ "warning", "officials" (probably only people in office), "unread" or "" (nothing found)."""
        if self.private:
            return "warning"
        if self.unread:
            return "unread"
        return "officials" if self.findings else ""

    def counts(self):
        return dict(Counter(f.category for f in self.findings))

    def __bool__(self):
        return bool(self.level)

    @property
    def message(self):
        note = " Nur mit festen Regeln geprüft, das Sprachmodell war nicht rechtzeitig bereit." * self.model_failed
        unread = f" {self.unread}" if self.unread else ""
        if self.level == "warning":
            return f"Enthält wahrscheinlich Personendaten: {describe(self.counts())}.{unread}{note}"
        if self.level == "unread":
            return f"{self.unread} Bitte selbst nachsehen.{note}"
        if self.level == "officials":
            return f"Vermutlich nur Personen in amtlicher Funktion: {describe(self.counts())}.{note}"
        return f"Nichts gefunden, die Prüfung ersetzt Ihren Blick nicht.{note}"


def describe(counts):
    """ "3 Namen, 1 Adresse" """
    parts = [f"{counts[c]} {LABELS[c][counts[c] != 1]}" for c in LABELS if counts.get(c)]
    return ", ".join(parts)


def plain(value):
    """Rich text as lines, so that words of two table cells do not run together."""
    if "<" not in value:
        return html.unescape(value)
    value = re.sub(r"(?i)<\s*/?\s*(?:p|br|div|li|ul|ol|h\d|tr|table|blockquote)\b[^>]*>", "\n", value)
    value = re.sub(r"(?i)<\s*/?\s*t[dh]\b[^>]*>", "  ", value)
    value = html.unescape(re.sub(r"<[^>]*>", "", value))
    return re.sub(r"\n\s*\n+", "\n", value).strip()


def check_text(text, *, seconds=None, ask=None):
    """Findings by category with positions in the text.

    The model gets `seconds` (default PII_SECONDS, 0 for rules only). `ask` is a running model, see model.people().
    """
    seconds = settings.PII_SECONDS if seconds is None else seconds
    unread = "Der Text ist sehr lang und konnte nur am Anfang geprüft werden." if len(text) > MAX_CHARS else ""
    text = text[:MAX_CHARS]
    if len(text) < 3:
        return Check(text, unread=unread)
    failed = False
    if ask or (seconds and model.installed()):
        try:
            if ask:
                return Check(text, _find(text, ask), unread, with_model=True)
            with model.people(seconds) as started:
                return Check(text, _find(text, started), unread, with_model=True)
        except model.Unavailable:
            failed = True
    return Check(text, tuple(rules.find(text)), unread, model_failed=failed)


def _find(text, ask):
    return tuple(rules.find(text, lambda body: ask(body[:MAX_CHARS_MODEL])))


def check_file(file, *, seconds=None, ask=None, pdf_seconds=None):
    """For uploads: a Django file or any open binary file. Knows PDF and plain text, says so if it cannot read it."""
    if (getattr(file, "size", None) or 0) > MAX_BYTES:
        return Check(unread="Die Datei ist zu gross und konnte nicht geprüft werden.")
    try:
        file.seek(0)
        content = file.read(MAX_BYTES + 1)
        file.seek(0)
    except (OSError, ValueError):
        return Check(unread="Die Datei konnte nicht geprüft werden, sie lässt sich nicht öffnen.")
    if len(content) > MAX_BYTES:
        return Check(unread="Die Datei ist zu gross und konnte nicht geprüft werden.")
    if b"%PDF-" not in content[:1024]:
        try:
            if b"\0" in content:
                raise ValueError
            return check_text(content.decode("utf-8-sig"), seconds=seconds, ask=ask)
        except ValueError:
            return Check(unread="Die Datei konnte nicht geprüft werden. Möglich ist das nur bei PDF und Text.")
    text, unread = read_pdf(content, pdf_seconds)
    result = check_text(text, seconds=seconds, ask=ask)
    return Check(result.text, result.findings, unread or result.unread, result.with_model, result.model_failed)


def read_pdf(content, seconds=None):
    """The text and what could not be read. Runs in a process with limits for time and memory."""
    process = model.child("pdf", MAX_PAGES, MAX_CHARS)
    try:
        answer, _ = process.communicate(content, timeout=settings.PII_PDF_SECONDS if seconds is None else seconds)
        result = json.loads(answer)
    except subprocess.TimeoutExpired:
        process.kill()
        process.communicate()
        return "", "Das PDF konnte nicht geprüft werden, es dauerte zu lange."
    except ValueError:
        result = {"error": "broken"}
    if result.get("error") == "encrypted":
        return "", "Das PDF konnte nicht geprüft werden, es ist mit einem Passwort geschützt."
    if "error" in result or not result["pages"]:
        return "", "Das PDF konnte nicht geprüft werden, es ist beschädigt oder zu umfangreich."
    pages, missing = result["pages"], result["pages"] - result["read"] + result["unreadable"]
    if missing == pages:
        return result[
            "text"
        ], "Das PDF konnte nicht geprüft werden, es enthält nur Bilder ohne Text (zum Beispiel ein Scan)."
    if missing:
        return result[
            "text"
        ], f"{missing} von {pages} Seiten konnten nicht geprüft werden, sie enthalten keinen lesbaren Text."
    return result["text"], ""
