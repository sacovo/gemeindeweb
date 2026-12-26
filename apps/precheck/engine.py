"""Compares numbers with the rules of a zone. Plain arithmetic: the same input always gives the same result.

There are three answers. "office" is the one for every doubt: something is missing, cannot be measured or special.
No text here may say or suggest that something is allowed, will be approved or needs no permit. Rules count only as long
as somebody in the office has confirmed them (Zone.is_checked).
"""

import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from django.utils import timezone
from django.utils.formats import date_format

from apps.forms.answers import Entry, Question, ask

from . import matching
from .measures import FLAT, IN_WORDS, OTHER, PARCEL, PARCEL_KIND, show
from .models import Measure, Rule, Zone, lines

WITHIN, OUTSIDE, OFFICE = "within", "outside", "office"
STATES = {
    WITHIN: "Innerhalb der Regel",
    OUTSIDE: "Ausserhalb der Regel",
    OFFICE: "Die Bauverwaltung schaut es an",
}
UNSURE = "Weiss ich nicht"
SLOPE, SPECIAL = "gelaende", "besonderes"
LEVEL = "Nein, es ist flach"
UNITS = {
    "m": r"m|meter|metern",
    "m²": r"m2|m²|qm|quadratmeter|quadratmetern",
    "Grad": r"°|grad",
    "": r"",
}
NUMBER = re.compile(r"(\d{1,3}(?:['’ ]\d{3})+|\d{1,9})(?:[.,](\d{1,4}))?")


def read_number(text, unit):
    """A Decimal, or None. 9.5, 9,5, 1'680 and "9.5 m" are fine; "950 cm" and "1.234,5" are not."""
    text = re.sub(r"\s+", " ", text.replace(" ", " ")).strip().lower()
    match = re.fullmatch(rf"([0-9.,'’ ]*[0-9]) ?(?:{UNITS[unit]})?", text)
    number = NUMBER.fullmatch(match[1]) if match else None
    if not number:
        return None
    return Decimal(f"{re.sub(r'[^0-9]', '', number[1])}.{number[2] or 0}")


class MeasureQuestion(Question):
    """May always stay empty: whatever is missing goes to the building office."""

    marked_optional = False

    def __init__(self, spec, kind=None):
        super().__init__(spec)
        self.measure_kind = kind

    @property
    def choices(self):
        return [c for c in super().choices if c["value"]]

    @property
    def limit_text(self):
        return ""

    def _check_number(self):
        kind = self.measure_kind
        self.value = ""
        number = read_number(self.raw, kind.unit)
        if number is None:
            example = {"m": "9.5", "Grad": "30", "": "2"}.get(kind.unit, "120")
            return self.error(f"{self.label}: Bitte nur eine Zahl. Beispiel: {example}")
        if not kind.low <= number <= kind.high:
            limits = f"von {show(kind.low)} bis {show(kind.high)}"
            return self.error(f"{self.label}: {show(number)} kann nicht stimmen. Möglich ist {limits}.")
        self.value = str(number)

    @property
    def number(self):
        return Decimal(self.value) if self.value and not self.errors else None


class Numbers(Entry):
    """What the person typed, for exactly the questions these rules need."""

    def __init__(self, questions, source=None, post=None):
        self.questions = questions
        self.by_key = {q.key: q for q in questions}
        for q in questions:
            if post is not None:
                q.read(post, {}, None)
            elif isinstance((source or {}).get(q.key), str):
                q.raw = source[q.key]
        for q in questions:
            q.check()

    @property
    def raw(self):
        return {q.key: q.raw for q in self.questions if q.raw}

    def number(self, key):
        return self.by_key[key].number if key in self.by_key else None

    def choice(self, key):
        q = self.by_key.get(key)
        return q.value if q and q.value and not q.errors else ""


# The place


@dataclass
class Place:
    """The zone and how we know it. Without a zone, `reason` says why, or `must_choose` that the person has to."""

    site: dict
    zone: Zone | None = None
    is_own_choice: bool = False
    reason: str = ""
    must_choose: bool = False
    rules: list = field(default_factory=list)

    @property
    def is_checked(self):
        return bool(self.zone and self.zone.is_checked)


NO_SITE = {"status": "none", "problem": "", "number": "", "area": None, "date": "", "zones": [], "concerns": []}
NO_SITE |= {"asks": "special"}
SEVERAL = {**NO_SITE, "status": "several"}


def locate(site, kind, chosen=None):
    zones = list(Zone.objects.prefetch_related("rules__measure", "rules__kinds"))
    place = Place(site)
    texts = [z["text"] for z in site["zones"]]
    found = [matching.match(z["text"], z["type_code"], zones) for z in site["zones"]]
    if site["status"] == "several":
        place.reason = "Ihr Vorhaben betrifft mehrere Grundstücke."
    elif found and all(found) and len({z.pk for z in found}) == 1:
        place.zone = found[0]
    elif len(found) > 1:
        place.reason = f"Auf dem Grundstück gelten mehrere Zonen: {', '.join(dict.fromkeys(texts))}."
    elif found:
        place.reason = f"Für die Zone «{texts[0]}» hat die Gemeinde hier keine Regeln hinterlegt."
    else:
        place.zone = next((z for z in zones if str(z.pk) == str(chosen or "")), None)
        place.is_own_choice, place.must_choose = bool(place.zone), not place.zone
    if place.zone and kind:
        place.rules = [r for r in place.zone.rules.all() if kind.pk in {k.pk for k in r.kinds.all()}]
        # The zone was loaded with everything. Going back to it from a rule must not ask the database again.
        for rule in place.rules:
            rule.zone = place.zone
        if not place.rules:
            place.reason = f"Für «{kind}» hat die Gemeinde in dieser Zone keine Masse hinterlegt."
        elif not place.is_checked:
            place.reason = "Die Bauverwaltung hat die Regeln dieser Zone noch nicht geprüft."
    return place


# The questions


def questions(place):
    """Only what the rules of this zone need."""
    asked, slope, last_ratio = [], False, 0
    for measure, rules in _by_measure(place.rules):
        if all(r.comparison == Rule.Comparison.OFFICE for r in rules):
            continue
        kind, how = measure.kind, f"So wird gemessen: {rules[0].explanation}"
        if kind.choice:
            options = [*measure.choices, OTHER, UNSURE]
            asked.append(MeasureQuestion(ask("choice", measure.key, measure.name, options=options, help=how), kind))
        else:
            label = (kind.ratio or measure.name) + IN_WORDS[kind.unit]
            if kind.ratio:
                how = f"Für: {measure.name}. {how}"
            asked.append(MeasureQuestion(ask("number", measure.key, label, help=how), kind))
        slope |= measure.slope_matters
        if kind.ratio:
            last_ratio = len(asked)
    if last_ratio:
        total = place.site["area"]
        text = "Strassen, Wald und Gewässer zählen oft nicht mit. Fragen Sie im Zweifel die Bauverwaltung."
        if total:
            text = f"Laut Auszug ist das Grundstück {show(round(total), 'm²')} gross. {text}"
        label = PARCEL_KIND.ratio + IN_WORDS[PARCEL_KIND.unit]
        asked.insert(last_ratio, MeasureQuestion(ask("number", PARCEL, label, help=text), PARCEL_KIND))
    if slope:
        options = [LEVEL, "Ja", UNSURE]
        asked.append(MeasureQuestion(ask("choice", SLOPE, "Ist das Gelände dort geneigt?", options=options)))
    if asked and place.site["asks"]:
        label, text = {
            "special": (
                "Gilt für das Grundstück etwas Besonderes?",
                "Zum Beispiel ein geschütztes Gebäude, ein Gefahrengebiet, ein Gestaltungsplan oder zwei Zonen.",
            ),
            "protected": ("Steht auf dem Grundstück ein geschütztes Gebäude?", "Der Auszug sagt dazu nichts."),
        }[place.site["asks"]]
        asked.append(MeasureQuestion(ask("choice", SPECIAL, label, options=["Nein", "Ja", UNSURE], help=text)))
    for q in asked:
        q.required = False
    return asked


def _by_measure(rules):
    groups = defaultdict(list)
    for rule in rules:
        groups[rule.measure].append(rule)
    return sorted(groups.items(), key=lambda row: (row[0].position, row[0].pk))


# The comparison


def ratio_text(part, total, limits, percent):
    """Rounded, but with as many digits as it takes to stay on the right side of the limit."""
    value = part / total * (100 if percent else 1)
    for digits in range(1 if percent else 2, 12):
        rounded = round(value, digits)
        if all((rounded > x) == (value > x) and (rounded < x) == (value < x) for x in limits):
            break
    return show(rounded, "%" if percent else "")


def _line(rules, measure, entry, place, reasons):
    """One rule with its result: (what the person entered, state, why)."""
    rule, kind = rules[0], measure.kind
    comparison = Rule.Comparison
    if len(rules) > 1:
        return "", OFFICE, "Für dieses Mass sind mehrere Regeln hinterlegt."
    if rule.comparison == comparison.OFFICE:
        return "", OFFICE, "Das lässt sich nicht mit Zahlen vergleichen."

    yours, limits = "", [n for n in (rule.minimum, rule.maximum) if n is not None]
    number, state = None, ""
    if kind.choice:
        yours = entry.choice(measure.key)
        if not yours or yours in (UNSURE, OTHER):
            return yours, OFFICE, "" if yours else "Ihre Angabe fehlt."
    else:
        number = entry.number(measure.key)
        if number is None:
            return "", OFFICE, "Ihre Angabe fehlt."
        yours = show(number, kind.unit)
        if kind.ratio:
            total = entry.number(PARCEL)
            if not total:
                return yours, OFFICE, "Die Fläche des Grundstücks fehlt."
            yours = f"{ratio_text(number, total, limits, measure.as_percent)} ({yours} von {show(total, 'm²')})"

    # A rule that is not complete cannot be compared with. The admin refuses it, imported data may still hold it.
    if not rule.text:
        return yours, OFFICE, "Diese Regel ist nicht vollständig hinterlegt."
    if reasons:
        return yours, OFFICE, reasons[0]
    if measure.slope_matters and entry.choice(SLOPE) != LEVEL:
        known = entry.choice(SLOPE) == "Ja"
        text = "Am Hang wird anders gemessen." if known else "Es ist offen, ob das Gelände geneigt ist."
        return yours, OFFICE, text
    if kind.distance and any(c["scope"] == "distance" for c in place.site["concerns"]):
        return yours, OFFICE, "Auf dem Grundstück gelten besondere Linien. Oft ist mehr Abstand nötig."
    if kind.ratio:
        if place.site["area"] and total > Decimal(str(place.site["area"])) + 1:
            return yours, OFFICE, "Die Fläche ist grösser als das Grundstück im Auszug."
        if measure.key in ("ueberbauung", "gruen") and number > total:
            return yours, OFFICE, "Die Fläche ist grösser als das Grundstück."
        # Multiplied instead of divided, so that exactly on the limit stays exact.
        number, limits = number * (100 if measure.as_percent else 1), [x * total for x in limits]
    if measure.key == "dachneigung" and entry.choice("dachform") == FLAT:
        return yours, OFFICE, "Sie planen ein Flachdach. Ob diese Regel dafür gilt, weiss die Bauverwaltung."

    if kind.choice:
        if yours not in measure.choices or set(lines(rule.allowed)) - set(measure.choices):
            return yours, OFFICE, "Diese Auswahl hat sich geändert."
        state = yours in lines(rule.allowed)
    elif rule.comparison == comparison.MAXIMUM:
        state = number <= limits[0]
    elif rule.comparison == comparison.MINIMUM:
        state = number >= limits[0]
    else:
        state = limits[0] <= number <= limits[1]
    if state:
        return yours, WITHIN, ""
    return yours, OUTSIDE, "Ändern Sie den Plan, oder fragen Sie die Bauverwaltung nach einer Ausnahme."


def whole_parcel(place, entry):
    """Why ordinary limits may not count here at all."""
    special = [c["title"] for c in place.site["concerns"] if c["scope"] == "all"]
    reasons = [f"{title}: Hier können andere Regeln gelten." for title in special]
    if place.site["asks"] and (answer := entry.choice(SPECIAL)) != "Nein":
        reasons.append(
            "Für das Grundstück gilt etwas Besonderes."
            if answer == "Ja"
            else "Es ist offen, ob für das Grundstück etwas Besonderes gilt."
        )
    return reasons


def unasked(answers):
    """Numbers we cannot compare still help the office."""
    names = dict(Measure.objects.values_list("key", "name"))
    return [
        {"measure": names[key], "key": key, "yours": text, "rule": "", "article": "", "url": "", "how": ""}
        | {"state": OFFICE, "state_text": STATES[OFFICE], "why": "Dazu gibt es im Moment keine Regel zum Vergleichen."}
        for key, text in answers.items()
        if key in names
    ]


def day_text(day):
    return date_format(day, "j. F Y") if day else ""


def compare(place, kind, entry):
    """The result as plain data, complete enough to be read in ten years without our tables."""
    zone = place.zone
    points = [{"title": c["title"], "text": c["text"]} for c in place.site["concerns"]]
    if place.reason:
        points.insert(0, {"title": "Keine Zahlen verglichen", "text": place.reason})
    rows = []
    if zone and not place.reason:
        reasons = whole_parcel(place, entry)
        for measure, rules in _by_measure(place.rules):
            yours, state, why = _line(rules, measure, entry, place, reasons)
            rows += [
                {
                    "measure": measure.name,
                    "key": measure.key,
                    "yours": yours or "keine Angabe",
                    "rule": rule.text or "nicht vollständig hinterlegt",
                    "article": rule.article,
                    "url": rule.link,
                    "how": rule.explanation,
                    "state": state,
                    "state_text": STATES[state],
                    "why": why,
                }
                for rule in rules
            ]
    else:
        rows = unasked({q.key: q.raw for q in entry.questions if q.raw})
    return {
        "zone": str(zone) if zone else ", ".join(z["text"] for z in place.site["zones"]),
        "zone_pk": zone.pk if zone else None,
        "own_choice": place.is_own_choice,
        "kind": str(kind),
        "kind_pk": kind.pk,
        "compared_on": day_text(timezone.localdate()),
        "checked_on": day_text(zone.checked_on) if place.is_checked else "",
        "extract_date": day_text(date.fromisoformat(place.site["date"]) if place.site["date"] else None),
        "facts": [[q.label, q.raw] for q in entry.questions if q.key in (PARCEL, SLOPE, SPECIAL) and q.raw],
        "points": points,
        "lines": rows,
        "counts": {state: sum(r["state"] == state for r in rows) for state in STATES},
        "sum": zone.fingerprint() if zone else "",
        "invented": bool(zone and zone.is_invented),
    }


def changes_since(result):
    """What the commune changed in the rules after this result: [] or sentences for the office."""
    if not result or not result["zone_pk"]:
        return []
    zone = Zone.objects.prefetch_related("rules__measure", "rules__kinds").filter(pk=result["zone_pk"]).first()
    if not zone:
        return [f"Die Zone «{result['zone']}» gibt es in der Verwaltung nicht mehr."]
    if zone.fingerprint() == result["sum"]:
        return []
    then, now = defaultdict(list), defaultdict(list)
    for row in result["lines"]:
        if row["rule"]:
            then[row["measure"]].append(f"{row['rule']}, {row['article']}")
    for rule in zone.rules.all():
        if result["kind_pk"] in {k.pk for k in rule.kinds.all()}:
            now[rule.measure.name].append(f"{rule.text or 'nicht vollständig hinterlegt'}, {rule.article}")
    found = [
        f"{name}: damals {' und '.join(then[name]) or 'keine Regel'}; heute {' und '.join(now[name]) or 'keine Regel'}."
        for name in dict.fromkeys([*then, *now])
        if sorted(then[name]) != sorted(now[name])
    ]
    return found or ["Geändert wurden nur Erklärungen, Links, Namen der Zone oder Regeln für andere Vorhaben."]
