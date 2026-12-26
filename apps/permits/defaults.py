"""A first list of documents. It is a suggestion: the building office checks and changes it in the admin."""

ALWAYS, MAYBE = "always", "maybe"

SITE = (
    "Situationsplan",
    "Zeigt das Grundstück von oben, mit Vorhaben und Abständen.",
    ALWAYS,
    "Geometerbüro",
    True,
)
FLOOR = ("Grundrisse", "Zeigen jedes Geschoss von oben.", ALWAYS, "Architekturbüro", True)
CUT = ("Schnitte", "Zeigen das Gebäude, als wäre es aufgeschnitten.", ALWAYS, "Architekturbüro", True)
FRONT = ("Fassadenpläne", "Zeigen jede Seite von aussen.", ALWAYS, "Architekturbüro", True)
PHOTOS = ("Fotos von heute", "Zeigen das Grundstück oder Gebäude, bevor Sie bauen.", MAYBE, "", False)
ENERGY = ("Energienachweis", "Zeigt, wie gut gedämmt und womit geheizt wird.", MAYBE, "Energiefachperson", False)
DRAIN = (
    "Entwässerungsplan",
    "Zeigt, wohin Regenwasser und Abwasser fliessen.",
    MAYBE,
    "Sanitärbüro",
    True,
)
SKETCH = ("Skizze mit Massen", "Zeigt Länge, Breite und Höhe. Auch von Hand gezeichnet.", ALWAYS, "", False)
DATA = ("Datenblatt des Geräts", "Nennt Modell, Leistung und Lärm.", ALWAYS, "Lieferfirma", False)

KINDS = [
    ("Neu bauen", "Haus, Garage, grösserer Schopf", [SITE, FLOOR, CUT, FRONT, ENERGY, DRAIN, PHOTOS]),
    ("Anbauen oder umbauen", "Wintergarten, Dachausbau, Balkon", [SITE, FLOOR, CUT, FRONT, PHOTOS, ENERGY]),
    ("Etwas Kleines bauen", "Gartenhaus, Pergola, Unterstand", [SITE, SKETCH, PHOTOS]),
    ("Aussenraum verändern", "Zaun, Stützmauer, Parkplatz, Schwimmbecken", [SITE, SKETCH, PHOTOS, DRAIN]),
    ("Energie oder Heizung", "Wärmepumpe, Solaranlage, Kamin", [SITE, DATA, FRONT, PHOTOS]),
    ("Anders nutzen", "Praxis statt Wohnung, Laden statt Lager", [SITE, FLOOR, PHOTOS]),
    ("Abbrechen", "Haus, Garage oder Teile davon", [SITE, PHOTOS]),
    ("Etwas anderes", "Nichts davon passt", [SITE, SKETCH, PHOTOS]),
]


def create(kind_model, requirement_model):
    """Also called by the first migration, with its own version of the models."""
    if kind_model.objects.exists():
        return
    for i, (name, examples, documents) in enumerate(KINDS):
        kind = kind_model.objects.create(name=name, examples=examples, position=i)
        for j, (title, text, needed, who, is_plan) in enumerate(documents):
            requirement_model.objects.create(
                kind=kind, name=title, help_text=text, needed=needed, who_helps=who, is_plan=is_plan, position=j
            )
