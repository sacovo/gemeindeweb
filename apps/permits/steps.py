"""The questions of a dossier. They use the fields of apps.forms, so they look and behave like every other form."""

from apps.forms.answers import Entry, Question, ask
from apps.precheck import dossier as precheck

INQUIRY = [
    ("anfrage", "Ihr Vorhaben"),
    ("unterlagen", "Skizzen und Fotos"),
    ("abschliessen", "Prüfen und senden"),
]
APPLICATION = [
    ("was", "Was ist geplant?"),
    ("wo", "Wo?"),
    ("wer", "Wer?"),
    ("beschrieb", "Beschrieb"),
    ("unterlagen", "Unterlagen"),
    ("pruefen", "Vollständig?"),
    ("abschliessen", "Abschliessen"),
]


def of(dossier):
    return for_level(dossier.level)


def for_level(level):
    if level != 2:
        return INQUIRY
    if not precheck.is_offered():
        return APPLICATION
    place = [name for name, _ in APPLICATION].index("pruefen")
    return [*APPLICATION[:place], (precheck.STEP, precheck.TITLE), *APPLICATION[place:]]


OWNER = ["Ja, mir allein", "Nein, anderen oder mehreren zusammen"]
AUTHOR = ["Ich selbst", "Ein Architekturbüro oder jemand anderes"]
TITLE = ask("text", "titel", "Das Vorhaben in wenigen Worten", maximum=120, help="Zum Beispiel: Wintergarten anbauen.")
PARCEL_HELP = "Steht im Grundbuchauszug und auf dem Situationsplan. Mehrere mit Komma trennen."
EMAIL = ask("email", "email", "E-Mail", help="Hierhin kommen Link, Rückfragen und Bestätigung.")

QUESTIONS = {
    "anfrage": [
        TITLE,
        ask("long", "beschrieb", "Beschreiben Sie, was Sie vorhaben", maximum=3000, help="Was, wie gross, wofür?"),
        ask("text", "strasse", "Adresse oder Ort", help="Ohne Adresse: Beschreiben Sie, wo es ist."),
        ask("text", "parzelle", "Parzellennummer", required=False, maximum=80, help=PARCEL_HELP),
        ask("long", "frage", "Was möchten Sie wissen?", maximum=1000, help="Etwa: Braucht es eine Bewilligung?"),
        ask("text", "name", "Ihr Vor- und Nachname", autofill="name"),
        EMAIL,
        ask("phone", "telefon", "Telefon", required=False, help="Für Rückfragen."),
    ],
    "was": [TITLE],
    "wo": [
        ask("text", "strasse", "Strasse und Hausnummer", help="Ohne Adresse: Beschreiben Sie, wo es ist."),
        ask("text", "parzelle", "Parzellennummer", maximum=80, help=PARCEL_HELP),
    ],
    "wer": [
        ask("text", "name", "Bauherrschaft: Vor- und Nachname oder Firma", autofill="name"),
        ask("address", "adresse", "Adresse der Bauherrschaft"),
        EMAIL,
        ask("phone", "telefon", "Telefon"),
        ask(
            "long",
            "weitere",
            "Weitere Personen der Bauherrschaft",
            required=False,
            maximum=600,
            help="Eine Person pro Zeile. Alle unterschreiben.",
        ),
        ask("choice", "eigentum", "Gehört Ihnen das Grundstück?", options=OWNER),
        ask(
            "long",
            "eigentuemer",
            "Wem gehört das Grundstück?",
            maximum=1000,
            help="Name und Adresse, eine Person pro Zeile. Alle unterschreiben.",
            show_if="eigentum",
            show_if_value=OWNER[1],
        ),
        ask("choice", "projekt", "Wer hat das Projekt gezeichnet?", options=AUTHOR),
        ask(
            "text",
            "verfasser",
            "Name und Adresse des Büros oder der Person",
            maximum=240,
            show_if="projekt",
            show_if_value=AUTHOR[1],
        ),
        ask(
            "text",
            "verfasser_kontakt",
            "Telefon oder E-Mail des Büros",
            required=False,
            maximum=120,
            useful="Der Kontakt des Büros fehlt. Er hilft bei Fragen zu den Plänen.",
            show_if="projekt",
            show_if_value=AUTHOR[1],
        ),
    ],
    "beschrieb": [
        ask("long", "beschrieb", "Beschreiben Sie das Vorhaben", maximum=5000, help="Was bauen Sie, womit und wofür?"),
        ask(
            "text",
            "material",
            "Material und Farbe aussen",
            required=False,
            maximum=240,
            useful="Material und Farbe aussen fehlen.",
        ),
        ask(
            "number",
            "flaeche",
            "Grundfläche in Quadratmetern",
            required=False,
            minimum=0,
            maximum=100000,
            useful="Die Grundfläche fehlt. Sie steht oft auf dem Grundriss.",
        ),
        ask(
            "number",
            "hoehe",
            "Höhe in Metern",
            required=False,
            minimum=0,
            maximum=300,
            useful="Die Höhe fehlt. Sie steht oft auf dem Schnitt.",
        ),
        ask(
            "number",
            "kosten",
            "Baukosten in Franken, geschätzt",
            required=False,
            minimum=0,
            maximum=1000000000,
            useful="Die Baukosten fehlen. Eine Schätzung genügt.",
        ),
        ask("date", "beginn", "Gewünschter Baubeginn", required=False, days="future"),
    ],
}
KEYS = {spec["key"] for specs in QUESTIONS.values() for spec in specs}


class StepEntry(Entry):
    """The answers of one step, from the browser or from the dossier."""

    def __init__(self, name, stored, post=None):
        self.name = name
        self.questions = [Question(spec) for spec in QUESTIONS.get(name, [])]
        self.by_key = {q.key: q for q in self.questions}
        for q in self.questions:
            if parent := self.by_key.get(q.spec["show_if"]):
                wanted = q.spec["show_if_value"]
                q.condition = f"Nur ausfüllen, wenn bei «{parent.label}» die Antwort «{wanted}» gewählt ist."
            if post is not None:
                q.read(post, {}, None)
            elif q.key in stored and isinstance(stored[q.key], type(q.raw)):
                q.raw = stored[q.key]
        for q in self.questions:
            self._check(q)
        self.open = [q for q in self.questions if q.shown and q.required and not q.filled]

    @property
    def raw(self):
        return {q.key: q.raw for q in self.questions}

    def only_wrong(self):
        """People may leave things open and come back. While saving, only real mistakes are shown."""
        for q in self.open:
            q.errors = []
        return self


def entries(dossier):
    stored = dossier.data.get("fields", {})
    return [(name, title, StepEntry(name, stored)) for name, title in of(dossier) if name in QUESTIONS]


def values(dossier):
    """Checked answers, {key: value}."""
    return {q.key: q.value for _, _, entry in entries(dossier) for q in entry.answered}


def lines(text):
    return [line.strip() for line in (text or "").splitlines() if line.strip()]


def signatures(dossier):
    """Everybody who has to sign, as (role, name)."""
    v = values(dossier)
    people = [("Bauherrschaft", name) for name in [v.get("name", ""), *lines(v.get("weitere"))]]
    owners = lines(v.get("eigentuemer")) if v.get("eigentum") == OWNER[1] else [v.get("name", "")]
    people += [("Grundeigentum", name) for name in owners]
    people.append(("Projekt", v.get("verfasser") if v.get("projekt") == AUTHOR[1] else v.get("name", "")))
    return [(role, name) for role, name in people if name]


def location(dossier):
    v = values(dossier)
    parcel = v.get("parzelle")
    return ", ".join(filter(None, [v.get("strasse"), f"Parzelle {parcel}" if parcel else ""]))
