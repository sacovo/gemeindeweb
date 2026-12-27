"""A group is what a clerk confirms at once: one waste type in one zone for one year. Only data and dates here."""

import re
from dataclasses import asdict, dataclass, field
from datetime import date, timedelta

from .dates import WEEKDAYS

# Words that mean the same collection in different communes. They only decide whether a person should look again.
FAMILIES = {
    "kehricht": ("kehricht", "sack", "restabf", "hausmüll"),
    "sperrgut": ("sperr",),
    "grün": ("grün", "garten", "biogen", "kompost", "bioabf", "speiserest", "küchenabf"),
    "papier": ("papier", "zeitung"),
    "karton": ("karton",),
    "metall": ("metall", "alteisen"),
    "häcksel": ("häcksel",),
    "sonderabf": ("sonderabf", "gift"),
    "christb": ("christb", "weihnachtsb", "tannenb"),
    "textil": ("textil", "kleider"),
    "glas": ("glas",),
}


def families(text):
    text = text.lower()
    return {key for key, stems in FAMILIES.items() if any(stem in text for stem in stems)}


def mentions(name, text):
    """Does the text speak about this waste type? None if we do not know its name well enough to tell."""
    wanted = families(name)
    if wanted & families(text):
        return True
    words = [w for w in re.findall(r"\w{4,}", name.lower())]
    if any(word in text.lower() for word in words):
        return True
    return False if wanted or words else None


def mentions_zone(name, text):
    return bool(re.search(rf"(?<!\w){re.escape(name.lower())}(?!\w)", text.lower()))


@dataclass
class Group:
    type_id: int | None
    type_name: str
    zone_id: int | None = None
    zone_name: str = ""
    # {"weekday": 1, "from": "2027-01-01", "to": "2027-12-31"}
    weekly: list = field(default_factory=list)
    dates: list = field(default_factory=list)
    # {"original": iso, "new": iso or "", "reason": "", "computed": True if the document does not print the original}
    exceptions: list = field(default_factory=list)
    note: str = ""
    lines: list = field(default_factory=list)
    # Problems found while reading the answer: [text]
    problems: list = field(default_factory=list)
    # A person typed this group or changed it
    by_hand: bool = False
    applied: bool = False

    @property
    def key(self):
        return f"{self.type_id or self.type_name}-{self.zone_id or self.zone_name or 0}"

    @property
    def title(self):
        return f"{self.type_name}, {self.zone_name or 'ganze Gemeinde'}"

    def data(self):
        return asdict(self)

    def regular_days(self):
        """The days of the weekly rhythm, before exceptions."""
        return sorted({day for rule in self.weekly for day in weekly_days(rule)})

    def moved(self):
        return {iso(e["original"]): e for e in self.exceptions if e["original"]}

    def days(self):
        """What residents will see."""
        moved = self.moved()
        result = {day for day in self.regular_days() if day not in moved}
        result |= {day for day in map(iso, self.dates) if day not in moved}
        return sorted(result | {iso(e["new"]) for e in self.exceptions if e["new"]})

    def rhythm(self):
        parts = []
        for rule in self.weekly:
            start, end = iso(rule["from"]), iso(rule["to"])
            whole = (start.month, start.day, end.month, end.day) == (1, 1, 12, 31)
            span = "" if whole else f" vom {start:%d.%m.} bis {end:%d.%m.%Y}"
            parts.append(f"jeden {WEEKDAYS[rule['weekday']]}{span}")
        if self.dates:
            parts.append("ein einzelnes Datum" if len(self.dates) == 1 else f"{len(self.dates)} einzelne Daten")
        text = " und ".join(parts)
        return text[:1].upper() + text[1:]


def iso(text):
    return date.fromisoformat(text)


def weekly_days(rule):
    day, end = iso(rule["from"]), iso(rule["to"])
    day += timedelta(days=(rule["weekday"] - day.weekday()) % 7)
    while day <= end:
        yield day
        day += timedelta(days=7)


def whole_year(year):
    return {"from": f"{year}-01-01", "to": f"{year}-12-31"}


def tidy(group):
    """Sorts, removes repetitions and joins what says the same twice. Says so where a choice was made."""
    group.dates = sorted(set(group.dates))
    unique = {}
    for rule in group.weekly:
        unique[(rule["weekday"], rule["from"], rule["to"])] = rule
    group.weekly = [unique[key] for key in sorted(unique)]
    regular = set(group.regular_days())
    listed = {iso(day) for day in group.dates}
    kept, year = {}, group.weekly[0]["from"][:4] if group.weekly else ""
    for exception in group.exceptions:
        original = iso(exception["original"]) if exception["original"] else None
        new = iso(exception["new"]) if exception["new"] else None
        if original is None and new and new in listed and not regular:
            continue  # the list of days already has the moved one
        if original and original not in regular and original not in listed and new in listed:
            continue
        if original and new and year and exception["original"][:4] > year and exception["new"][:4] > year:
            continue  # belongs to the calendar of the next year
        if original and new and year and exception["new"][:4] == year < exception["original"][:4]:
            # The replacement for 1 January of the next year is an additional day of this one
            group.dates.append(exception["new"])
            continue
        kept[exception["original"], exception["new"]] = exception
    group.exceptions = sorted(kept.values(), key=lambda e: e["original"] or e["new"])
    new_days = {e["new"] for e in group.exceptions if e["new"]}
    # A moved day must not be listed as an extra day as well
    group.dates = sorted({day for day in group.dates if day not in new_days and iso(day) not in regular})
    return group
