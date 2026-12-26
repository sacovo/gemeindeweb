"""What can be compared. The set is fixed, because each entry needs its own question and sometimes a calculation.

Names and explanations are only suggestions: the commune changes them in the admin, in the table Measure.
"""

from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True)
class Kind:
    """`low` and `high` catch slips, they are no building rules."""

    unit: str
    low: Decimal = Decimal(0)
    high: Decimal = Decimal(1000)
    # An area that is divided by the area of the parcel. The question then asks for the area in plain words.
    ratio: str = ""
    choice: bool = False
    # Building lines can ask for more than the ordinary distance.
    distance: bool = False


SQUARE = "m²"
IN_WORDS = {"m": " in Metern", SQUARE: " in Quadratmetern", "Grad": " in Grad", "": ""}
KINDS = {
    "hoehe": Kind("m", Decimal("0.5"), Decimal(200)),
    "fassadenhoehe": Kind("m", Decimal("0.5"), Decimal(200)),
    "geschosse": Kind("", Decimal(1), Decimal(60)),
    "grenzabstand_klein": Kind("m", distance=True),
    "grenzabstand_gross": Kind("m", distance=True),
    "laenge": Kind("m", Decimal("0.5")),
    "grundflaeche": Kind(SQUARE, Decimal("0.5"), Decimal(100000)),
    "ueberbauung": Kind(SQUARE, Decimal(1), Decimal(1000000), "Fläche aller Gebäude auf dem Grundstück"),
    "nutzung": Kind(SQUARE, Decimal(1), Decimal(1000000), "Geschossfläche aller Gebäude"),
    "gruen": Kind(SQUARE, Decimal(0), Decimal(1000000), "Grünfläche"),
    "dachform": Kind("", choice=True),
    "dachneigung": Kind("Grad", Decimal(0), Decimal(90)),
}
FLAT = "Flachdach"
OTHER = "Andere Form"
PARCEL = "grundstueck"
PARCEL_KIND = Kind(SQUARE, Decimal(20), Decimal(10000000), "Anrechenbare Fläche des Grundstücks")

# key, name, explanation, measured differently on a slope
DEFAULTS = [
    (
        "hoehe",
        "Gesamthöhe",
        "Vom Boden, wie er vor dem Bauen war, bis zum höchsten Punkt des Dachs. Steht auf dem Schnitt.",
        True,
    ),
    (
        "fassadenhoehe",
        "Fassadenhöhe",
        "Vom Boden, wie er vor dem Bauen war, bis dort, wo die Fassade auf das Dach trifft. Steht auf dem Schnitt.",
        True,
    ),
    (
        "geschosse",
        "Vollgeschosse",
        "Alle Stockwerke ohne Keller, Dachgeschoss und Attika.",
        True,
    ),
    (
        "grenzabstand_klein",
        "Kleiner Grenzabstand",
        "Von der Fassade waagrecht und auf dem kürzesten Weg bis zur Grenze. Es zählt die Seite, die der Grenze am "
        "nächsten ist. Steht auf dem Situationsplan.",
        False,
    ),
    (
        "grenzabstand_gross",
        "Grosser Grenzabstand",
        "Gleich gemessen, aber auf der Hauptwohnseite. Das ist meistens die Seite gegen Süden, mit den grossen "
        "Fenstern.",
        False,
    ),
    ("laenge", "Gebäudelänge", "Die längste Seite des Gebäudes von oben gesehen, ohne kleine Anbauten.", False),
    ("grundflaeche", "Grundfläche", "Länge mal Breite des Gebäudes, aussen gemessen.", False),
    (
        "ueberbauung",
        "Überbauungsziffer",
        "Die Fläche aller Gebäude auf dem Grundstück, bestehende und neue, von oben gesehen. Geteilt durch die "
        "anrechenbare Fläche des Grundstücks.",
        False,
    ),
    (
        "nutzung",
        "Geschossflächenziffer",
        "Die Flächen aller Stockwerke zusammen, bestehende und neue. Geteilt durch die anrechenbare Fläche des "
        "Grundstücks.",
        False,
    ),
    (
        "gruen",
        "Grünflächenziffer",
        "Die Fläche, die nach dem Bauen bepflanzt und nicht befestigt ist. Geteilt durch die anrechenbare Fläche des "
        "Grundstücks.",
        False,
    ),
    ("dachform", "Dachform", "Es zählt das Dach des Hauptgebäudes.", False),
    ("dachneigung", "Dachneigung", "Der Winkel zwischen Dach und Boden. Ein flaches Dach hat 0 Grad.", False),
]
ROOFS = "Satteldach\nWalmdach\nPultdach\nFlachdach\nMansarddach"


def create(model):
    """Adds what is missing. Texts that are there already belong to the commune."""
    for position, (key, name, explanation, slope) in enumerate(DEFAULTS):
        values = {"name": name, "explanation": explanation, "slope_matters": slope, "position": position}
        if key == "dachform":
            values["options"] = ROOFS
        model.objects.get_or_create(key=key, defaults=values)


def show(number, unit=""):
    """1680.50 becomes 1'680.5. Never shortened, so that a value and its limit can be compared by eye."""
    text = f"{Decimal(number):,f}".replace(",", "'")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return f"{text} {unit}".strip()
