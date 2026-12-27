"""Reads, checks and shows the answers to a form definition. The browser is never trusted: only what the
definition contains is read, and the rule "only if an earlier choice is X" is applied here again."""

import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from django.core import signing
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.utils import timezone
from django.utils.formats import date_format

from . import uploads
from .models import MAX_OPTIONS, Upload

KEPT_SALT = "forms.kept"
DEFAULT_FILES = 3
# Far above every limit of a field, so that people still see what they typed and how much too long it is.
LONGEST_RAW = 20_000
ADDRESS = [
    ("strasse", "Strasse und Hausnummer", "address-line1", "text", 120),
    ("plz", "PLZ", "postal-code", "numeric", 5),
    ("ort", "Ort", "address-level2", "text", 80),
]


def one_line(text):
    return " ".join(re.sub(r"[\x00-\x1f\x7f]", " ", text[:LONGEST_RAW]).split())


def many_lines(text):
    text = text[:LONGEST_RAW].replace("\r\n", "\n").replace("\r", "\n")
    return re.sub(r"[\x00-\x09\x0b-\x1f\x7f]", " ", text).strip()


def file_size(size):
    return f"{size / 1024 / 1024:.1f} MB" if size >= 1024 * 1024 else f"{max(1, round(size / 1024))} KB"


def show(kind, value):
    """An answer as text, for people."""
    if value in (None, "", [], {}):
        return "–"
    if kind == "date":
        return date_format(date.fromisoformat(value), "j. F Y")
    if kind == "consent":
        return "Ja" if value else "Nein"
    if kind == "multi":
        return "\n".join(value)
    if kind == "address":
        return f"{value['strasse']}\n{value['plz']} {value['ort']}".strip()
    if kind == "file":
        return "\n".join(f["name"] for f in value)
    return str(value)


def ask(kind, key, label, **values):
    """A question that is written in code, in the form FormField.spec() gives those of the clerks."""
    empty = {"help": "", "required": True, "options": [], "minimum": None, "maximum": None, "days": "", "autofill": ""}
    return {
        **empty,
        "send_confirmation": False,
        "show_if": "",
        "show_if_value": "",
        "useful": "",
        "kind": kind,
        "key": key,
        "label": label,
        **values,
    }


class Question:
    """One field with what was entered and what is wrong with it."""

    # Says "(freiwillig)" next to the label
    marked_optional = True

    def __init__(self, spec):
        self.spec = spec
        self.key, self.kind, self.label = spec["key"], spec["kind"], spec["label"]
        self.required, self.help, self.options = spec["required"], spec["help"], spec["options"]
        self.minimum, self.maximum = spec["minimum"], spec["maximum"]
        self.raw = {} if self.kind == "address" else [] if self.kind == "multi" else ""
        self.value = None
        self.shown = True
        self.condition = ""
        self.errors = []  # (id of the input, text)
        self.kept, self.new = [], []

    # Reading

    def read(self, post, files, form):
        if self.kind == "address":
            self.raw = {name: one_line(post.get(f"{self.key}-{name}", "")) for name, *_ in ADDRESS}
        elif self.kind == "multi":
            self.raw = [one_line(v) for v in post.getlist(self.key)[: MAX_OPTIONS + 1]]
        elif self.kind == "file":
            removed = post.getlist(f"{self.key}-weg")
            for token in dict.fromkeys(post.getlist(f"{self.key}-datei")):
                if token in removed:
                    continue
                try:
                    pk, form_pk, key, name, size = signing.loads(token, salt=KEPT_SALT, max_age=24 * 60 * 60)
                except (signing.BadSignature, ValueError, TypeError):
                    self.error("Eine Datei ist nicht mehr vorhanden. Bitte wählen Sie sie nochmals.")
                    continue
                if (form_pk, key) == (form.pk, self.key):
                    self.kept.append({"id": pk, "name": name, "size": size, "token": token})
            self.new = files.getlist(self.key)
        elif self.kind == "long":
            self.raw = many_lines(post.get(self.key, ""))
        else:
            self.raw = one_line(post.get(self.key, ""))

    @property
    def filled(self):
        return any(self.raw.values()) if self.kind == "address" else bool(self.raw or self.kept or self.new)

    # Checking

    def error(self, text, part=""):
        self.errors.append((f"{self.key}-{part}" if part else self.anchor, text))

    def check(self):
        if self.kind == "file":
            return self._check_files()
        if self.errors:
            return
        if not self.filled:
            if self.required:
                self._missing()
            self.value = {"multi": [], "address": {}, "consent": False}.get(self.kind, "")
            return
        getattr(self, f"_check_{self.kind}")()

    def _missing(self):
        if self.kind == "address":
            return self._check_address()
        self.error(
            {
                "choice": f"Bitte wählen Sie eine Antwort: {self.label}",
                "multi": f"Bitte wählen Sie mindestens eine Antwort: {self.label}",
                "consent": f"Bitte kreuzen Sie an: {self.label}",
            }.get(self.kind, f"Bitte ausfüllen: {self.label}")
        )

    def _check_text(self):
        if len(self.raw) > self.max_length:
            self.error(f"{self.label}: höchstens {self.max_length} Zeichen, jetzt sind es {len(self.raw)}.")
        self.value = self.raw

    _check_long = _check_text

    def _check_email(self):
        try:
            if len(self.raw) > 254:
                raise ValidationError("")
            validate_email(self.raw)
        except ValidationError:
            self.error(f"{self.label}: Diese Adresse stimmt nicht. Beispiel: name@example.org")
        self.value = self.raw

    def _check_phone(self):
        digits = sum(c.isdigit() for c in self.raw)
        if not re.fullmatch(r"\+?[0-9 ()/.\-]+", self.raw) or not 7 <= digits <= 15:
            self.error(f"{self.label}: Diese Nummer stimmt nicht. Beispiel: 079 000 00 00")
        self.value = self.raw

    def _check_number(self):
        text = re.sub(r"[ '’]", "", self.raw).replace(",", ".")
        try:
            if not re.fullmatch(r"-?[0-9]{1,12}(\.[0-9]{1,6})?", text):
                raise InvalidOperation
            number = Decimal(text)
        except InvalidOperation:
            return self.error(f"{self.label}: Bitte geben Sie eine Zahl ein.")
        if self.minimum is not None and number < self.minimum:
            self.error(f"{self.label}: Die Zahl muss mindestens {self.minimum} sein.")
        elif self.maximum is not None and number > self.maximum:
            self.error(f"{self.label}: Die Zahl darf höchstens {self.maximum} sein.")
        self.value = text

    def _check_date(self):
        day = None
        for pattern in ("%Y-%m-%d", "%d.%m.%Y"):
            try:
                day = datetime.strptime(self.raw.replace(" ", ""), pattern).date()
            except ValueError:
                continue
        if not day or not 1900 <= day.year <= 2200:
            return self.error(f"{self.label}: Dieses Datum stimmt nicht. Beispiel: 31.12.2026")
        today = timezone.localdate()
        if self.spec["days"] == "past" and day > today:
            self.error(f"{self.label}: Das Datum darf nicht in der Zukunft liegen.")
        elif self.spec["days"] == "future" and day < today:
            self.error(f"{self.label}: Das Datum darf nicht in der Vergangenheit liegen.")
        self.raw = self.value = day.isoformat()

    def _check_choice(self):
        if self.raw not in self.options:
            return self.error(f"Bitte wählen Sie eine der Antworten: {self.label}")
        self.value = self.raw

    def _check_multi(self):
        if set(self.raw) - set(self.options):
            return self.error(f"Bitte wählen Sie nur aus den Antworten: {self.label}")
        self.value = [o for o in self.options if o in self.raw]
        if self.maximum and len(self.value) > self.maximum:
            self.error(f"{self.label}: Bitte wählen Sie höchstens {self.maximum}.")

    def _check_consent(self):
        self.value = True

    def _check_address(self):
        for name, label, _, _, limit in ADDRESS:
            text = self.raw.get(name, "")
            if not text:
                self.error(f"Bitte ausfüllen: {label}", name)
            elif len(text) > limit and name != "plz":
                self.error(f"{label}: höchstens {limit} Zeichen.", name)
            elif name == "plz" and not re.fullmatch(r"[0-9]{4,5}", text):
                self.error("PLZ: Bitte geben Sie vier Ziffern ein.", name)
        self.value = self.raw

    def _check_files(self):
        good = []
        for file in self.new:
            text = uploads.problem(file)
            if text:
                self.error(text)
            elif len(self.kept) + len(good) >= self.max_files:
                self.error(f"Möglich: {self.files_text}. Nicht übernommen wurde «{file.name}».")
            else:
                good.append(file)
        self.kept, self.new = self.kept[: self.max_files], good
        if self.required and not self.errors and not self.kept and not self.new:
            self.error(f"Bitte wählen Sie eine Datei: {self.label}")

    def forget_files(self):
        """New files that nobody has checked must not be stored. True if there were any."""
        found, self.new = bool(self.new), []
        return found

    def keep_files(self, form, store):
        """Browsers forget chosen files when a form comes back, so they stay on the server until it is sent.

        Without store (demo, draft) only the name is remembered, inside the page."""
        for file in self.new:
            if store and not uploads.has_room(file.size):
                self.error(uploads.FULL)
                break
            name = uploads.stored_name(file)
            pk = uploads.store(file, form, self.key).pk if store else None
            token = signing.dumps([pk, form.pk, self.key, name, file.size], salt=KEPT_SALT)
            self.kept.append({"id": pk, "name": name, "size": file.size, "token": token})
        self.new = []

    @property
    def file_answer(self):
        return [{"name": f["name"], "size": f["size"]} for f in self.kept] + [
            {"name": uploads.stored_name(f), "size": f.size} for f in self.new
        ]

    # Showing

    @property
    def anchor(self):
        """The first input of the field, where links from the list of errors lead."""
        return f"{self.key}-{ADDRESS[0][0]}" if self.kind == "address" else self.key

    @property
    def text(self):
        return show(self.kind, self.file_answer if self.kind == "file" else self.value)

    @property
    def is_group(self):
        return self.kind in ("multi", "address") or (self.kind == "choice" and not self.as_select)

    @property
    def as_select(self):
        return self.kind == "choice" and len(self.options) > 8

    @property
    def choices(self):
        options = [(o, o) for o in self.options]
        if self.kind == "choice" and not self.as_select and not self.required:
            options.append(("", "Keine Angabe"))
        chosen = self.raw if self.kind == "multi" else [self.raw]
        return [
            {"id": f"{self.key}-{i}" if i else self.key, "value": value, "label": label, "checked": value in chosen}
            for i, (value, label) in enumerate(options)
        ]

    @property
    def parts(self):
        wrong = dict(self.errors)
        return [
            {
                "id": f"{self.key}-{name}",
                "label": label,
                "autocomplete": autocomplete,
                "inputmode": mode,
                "maxlength": limit,
                "value": self.raw.get(name, ""),
                "error": wrong.get(f"{self.key}-{name}"),
            }
            for name, label, autocomplete, mode, limit in ADDRESS
        ]

    @property
    def field_errors(self):
        """Errors of the field as a whole. An address shows its own at each input."""
        return [] if self.kind == "address" else [text for _, text in self.errors]

    @property
    def described_by(self):
        ids = [
            (self.condition, "wann"),
            (self.help or self.limit_text, "hilfe"),
            (self.field_errors, "fehler"),
        ]
        return " ".join(f"{self.key}-{name}" for wanted, name in ids if wanted)

    @property
    def input_type(self):
        return {"email": "email", "phone": "tel", "date": "date"}.get(self.kind, "text")

    @property
    def autocomplete(self):
        return {"email": "email", "phone": "tel"}.get(self.kind, self.spec["autofill"])

    @property
    def inputmode(self):
        if self.kind == "number":
            # Phones offer no minus on their number pad.
            return "text" if self.minimum is None or self.minimum < 0 else "decimal"
        return {"email": "email", "phone": "tel"}.get(self.kind, "")

    @property
    def max_length(self):
        return {"text": self.maximum or 200, "long": self.maximum or 4000, "email": 254, "phone": 30}.get(self.kind)

    @property
    def max_files(self):
        return self.maximum or DEFAULT_FILES

    @property
    def files_text(self):
        return "1 Datei" if self.max_files == 1 else f"bis {self.max_files} Dateien"

    @property
    def limit_text(self):
        if self.kind == "file":
            return f"{self.files_text[0].upper()}{self.files_text[1:]}, PDF, JPG oder PNG, je höchstens 10 MB."
        if self.kind == "multi" and self.maximum:
            return f"Höchstens {self.maximum} Antworten."
        if self.kind == "number" and None not in (self.minimum, self.maximum):
            return f"Von {self.minimum} bis {self.maximum}."
        return ""

    @property
    def first_day(self):
        return timezone.localdate().isoformat() if self.spec["days"] == "future" else ""

    @property
    def last_day(self):
        return timezone.localdate().isoformat() if self.spec["days"] == "past" else ""

    @property
    def hidden_pairs(self):
        """What the check page has to carry on."""
        if self.kind == "file":
            return [(f"{self.key}-datei", f["token"]) for f in self.kept]
        if self.kind == "address":
            return [(f"{self.key}-{name}", text) for name, text in self.raw.items()]
        return [(self.key, v) for v in (self.raw if self.kind == "multi" else [self.raw]) if v]


class Entry:
    """A filled in form. Not stored yet."""

    def __init__(self, form, post=None, files=None):
        self.form = form
        self.definition = form.definition()
        self.questions = [Question(spec) for spec in self.definition["fields"]]
        self.by_key = {q.key: q for q in self.questions}
        for q in self.questions:
            parent = self.by_key.get(q.spec["show_if"])
            if parent:
                wanted = q.spec["show_if_value"]
                q.condition = f"Nur ausfüllen, wenn bei «{parent.label}» die Antwort «{wanted}» gewählt ist."
        if post is None:
            return
        for q in self.questions:
            q.read(post, files, form)
        for q in self.questions:
            self._check(q)

    def _check(self, q):
        parent = self.by_key.get(q.spec["show_if"])
        if not parent:
            return q.check()
        if parent.errors:
            q.forget_files()
            return  # The earlier answer comes first. Until then nothing can be said about this one.
        chosen = parent.value if isinstance(parent.value, list) else [parent.value]
        q.shown = parent.shown and q.spec["show_if_value"] in chosen
        if q.shown:
            q.check()
        elif q.filled:
            q.forget_files()
            q.error(
                f"«{q.label}» gilt nur, wenn bei «{parent.label}» die Antwort «{q.spec['show_if_value']}» "
                "gewählt ist. Bitte leeren Sie das Feld oder ändern Sie die Antwort."
            )

    @property
    def errors(self):
        return [{"id": anchor, "text": text} for q in self.questions for anchor, text in q.errors]

    @property
    def answered(self):
        return [q for q in self.questions if q.shown]

    @property
    def answers(self):
        return {q.key: q.file_answer if q.kind == "file" else q.value for q in self.answered}

    @property
    def has_files(self):
        return any(q.kind == "file" for q in self.questions)

    @property
    def hidden_pairs(self):
        return [pair for q in self.answered for pair in q.hidden_pairs]

    def clear_errors(self):
        for q in self.questions:
            q.errors = []

    def forget_files(self):
        for q in self.questions:
            if q.forget_files():
                q.error("Bitte wählen Sie die Dateien nochmals.")

    def keep_files(self, store):
        for q in self.questions:
            q.keep_files(self.form, store)

    def upload_ids(self):
        return [f["id"] for q in self.answered for f in q.kept]

    def drop_lost_files(self):
        """Files that were deleted or already belong to an entry have to be chosen again."""
        free = Upload.objects.filter(pk__in=self.upload_ids(), form=self.form, submission=None)
        there = set(free.values_list("pk", flat=True))
        for q in self.questions:
            lost = [f for f in q.kept if f["id"] not in there]
            if lost:
                q.kept = [f for f in q.kept if f["id"] in there]
                q.error("Diese Dateien bitte nochmals wählen: " + ", ".join(f["name"] for f in lost))
