"""What people enter on the website. Errors say what to do."""

from django import forms

from apps.geo import maps
from apps.geo.models import Address
from apps.geo.search import search

from .models import Category, Report

TEXT, PLACE_TEXT = 1000, 300


class DetailsForm(forms.Form):
    """The last step. Only the description is needed."""

    beschreibung = forms.CharField(
        label="Was haben Sie gesehen?",
        max_length=TEXT,
        help_text="Zum Beispiel: Die Lampe flackert seit Montag. Bitte keine Namen und keine Kontrollschilder.",
        widget=forms.Textarea(attrs={"rows": 5}),
        error_messages={"required": "Bitte beschreiben Sie kurz, was Sie gesehen haben."},
    )
    name = forms.CharField(label="Name", max_length=100, required=False)
    email = forms.EmailField(
        label="E-Mail",
        max_length=254,
        required=False,
        help_text="Dann schicken wir Ihnen den Link und melden uns, wenn sich der Stand ändert.",
        error_messages={"invalid": "Bitte prüfen Sie die Adresse. Beispiel: name@example.org"},
    )
    telefon = forms.CharField(label="Telefon", max_length=30, required=False, help_text="Nur für Rückfragen.")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name, value in (("name", "name"), ("email", "email"), ("telefon", "tel")):
            self.fields[name].widget.attrs["autocomplete"] = value
        self.fields["telefon"].widget.input_type = "tel"

    @property
    def problems(self):
        """[(field id, label, text)] for the summary on top."""
        return [(f"f-{name}", self.fields[name].label, text) for name, texts in self.errors.items() for text in texts]

    @property
    def contact(self):
        data = self.cleaned_data
        found = {"name": data["name"], "email": data["email"], "phone": data["telefon"]}
        return found if any(found.values()) else {}


class Place:
    """The first step: what and where. The whole state travels with the form, nothing is stored.

    Each button on the map sends the form. The server answers with the same page, so the map works without JavaScript.
    """

    def __init__(self, post):
        self.area = maps.Area.load()
        self.categories = Category.objects.filter(is_active=True)
        self.category = self.categories.filter(pk=_number(post.get("kategorie"))).first()
        self.text = " ".join(post.get("ort", "").split())[:PLACE_TEXT]
        self.query = post.get("q", "").strip()[:100]
        self.point, self.choices, self.note, self.errors = None, [], "", {}
        self.view = self.area.read(post.get("ansicht")) if self.area else None
        east, north = _number(post.get("ost")), _number(post.get("nord"))
        if self.area and east is not None and north is not None and self.area.contains(east, north):
            self.point = (east, north)

    def act(self, post):
        """Does what a button of the map says. False if it was none of them."""
        if not self.area:
            return False
        step = post.get("schritt", "")
        if "karte.x" in post:
            self._tap(_number(post["karte.x"]) or 0, _number(post.get("karte.y")) or 0)
        elif post.get("adresse"):
            self._choose(Address.objects.filter(pk=_number(post["adresse"])).first())
        elif post.get("standort"):
            self._locate(post["standort"])
        elif step == "suchen":
            self.find()
        elif step.startswith("ansicht-"):
            self.view = self.area.read(step.removeprefix("ansicht-"))
        else:
            return False
        return True

    def _set(self, east, north, level):
        self.point = (round(east), round(north))
        self.view = self.area.view_at(level, *self.point)

    def _tap(self, x, y):
        """Each tap also goes one step closer, so the second one is exact."""
        # A keyboard has no position and sends 0, 0.
        point = self.view.point(x, y) if x or y else self.view.middle
        self._set(*point, self.view.level - 1)
        self.note = f"Der Punkt ist gesetzt{self._near()}." + (
            "" if self.view.is_aerial and not self.view.level else " Tippen Sie nochmals, wenn er nicht genau stimmt."
        )

    def _near(self):
        return f", in der Nähe: {self.street}" if self.street else ""

    def _choose(self, address):
        if address is None:
            return
        east, north = self.area.place(address)
        if self.area.contains(east, north):
            self._set(east, north, 0)
            self.query = address.line
            self.note = f"Der Punkt ist bei {address.line}. Tippen Sie auf die genaue Stelle, wenn sie daneben liegt."

    def _locate(self, value):
        try:
            east, north = maps.from_wgs84(*(float(part) for part in value.split(",")))
            inside = self.area.contains(east, north)
        except (ValueError, TypeError, OverflowError):
            inside = False
        if inside:
            self._set(east, north, 0)
            self.note = "Der Punkt ist bei Ihrem Standort. Tippen Sie auf die genaue Stelle, wenn sie daneben liegt."
        else:
            self.note = "Ihr Standort liegt nicht auf dieser Karte. Suchen Sie eine Adresse, oder tippen Sie."

    def find(self):
        """The address somebody typed. One clear match sets the point."""
        if len(self.query) < 2:
            self.note = "Bitte geben Sie eine Strasse ein."
            return
        found = search(self.query, limit=12)
        rows = [r["address"] for r in found["rows"] if r["address"].street]
        if len(rows) == 1 and not found["missing"]:
            self._choose(rows[0])
        elif rows:
            self.choices = rows
            self.note = "Welche Adresse meinen Sie?"
            if found["missing"]:
                self.note = f"Hausnummer {found['missing']} steht nicht im Register. Welche Adresse liegt am nächsten?"
        else:
            self.note = "Diese Adresse kennen wir nicht. Tippen Sie auf die Karte, oder beschreiben Sie den Ort."

    def is_valid(self):
        if not self.category:
            self.errors["kategorie"] = "Bitte wählen Sie, worum es geht."
        if not self.point and not self.text and self.query and self.area:
            self.find()
        if not self.point and not self.text and not self.choices:
            self.errors["ort"] = "Bitte setzen Sie einen Punkt auf die Karte, oder beschreiben Sie den Ort."
            if not self.area:
                self.errors["ort"] = "Bitte beschreiben Sie den Ort."
        elif not self.point and not self.text:
            self.errors["ort"] = "Bitte wählen Sie eine der Adressen."
        return not self.errors

    @property
    def street(self):
        return self.area.street(*self.point) if self.point else ""

    @property
    def pin(self):
        return self.view.pixel(*self.point) if self.point else None

    @property
    def around(self):
        return self.area.around(self.view)

    @property
    def problems(self):
        labels = {"kategorie": "Worum geht es?", "ort": "Wo ist es?"}
        return [(f"f-{name}", labels[name], text) for name, text in self.errors.items()]

    def report(self):
        """An unsaved report."""
        east, north = self.point or (None, None)
        return Report(category=self.category, east=east, north=north, street=self.street)


def _number(value):
    try:
        number = int(value or "")
    except ValueError:
        return None
    return number if abs(number) < 10_000_000 else None
