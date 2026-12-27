"""Dates in German text, months also in French and Italian, and the public holidays that move collections."""

import re
from datetime import date, timedelta

WEEKDAYS = ["Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag"]
MONTHS = [
    "Januar", "Februar", "März", "April", "Mai", "Juni",
    "Juli", "August", "September", "Oktober", "November", "Dezember",
]  # fmt: skip
_MONTH_WORDS = {
    "jan": 1, "jän": 1, "feb": 2, "mär": 3, "mar": 3, "mrz": 3, "apr": 4, "mai": 5, "jun": 6, "jul": 7,
    "aug": 8, "sep": 9, "okt": 10, "nov": 11, "dez": 12,
    "fév": 2, "avr": 4, "juin": 6, "juil": 7, "aoû": 8, "oct": 10, "déc": 12,
    "gen": 1, "mag": 5, "giu": 6, "lug": 7, "ago": 8, "set": 9, "ott": 10, "dic": 12,
}  # fmt: skip
MONTH = (
    r"(?:Jan(?:uar)?|Jänner|Feb(?:r|ruar)?|März?|Mrz|Apr(?:il)?|Mai|Juni?|Juli?|Aug(?:ust)?|Sept?(?:ember)?|"
    r"Okt(?:ober)?|Nov(?:ember)?|Dez(?:ember)?|"
    # Some communes print their calendar in two languages.
    r"Janv(?:ier)?|Fév(?:r|rier)?|Mars|Avr(?:il)?|Juin|Juil(?:let)?|Août|Septembre|Oct(?:obre)?|Novembre|"
    r"Déc(?:embre)?|Gennaio|Febbraio|Marzo|Aprile|Maggio|Giugno|Luglio|Agosto|Settembre|Ottobre|Dicembre)"
)
WEEKDAY = r"(?:Montag|Dienstag|Mittwoch|Donnerstag|Freitag|Samstag|Sonnabend|Sonntag|Mo|Di|Mi|Do|Fr|Sa|So)(?![a-zäöü])"
_DAY = rf"(?<![\d.,:])(?:(?P<weekday>{WEEKDAY})[.,]?\s*(?:den\s+)?)?(?P<day>[0-3]?\d)"
# 06.01.2027, 6.1.27, 06.01.
_NUMBERS = re.compile(
    rf"{_DAY}\.\s?(?P<month>[01]?\d)(?:\.(?:\s?(?P<year>20\d\d|\d\d)(?![\d.:]))?|(?=\s*(?:/|,|;|und\b|$)))"
)
# 6. Januar 2027, 6. Jan.
_WORDS = re.compile(rf"{_DAY}\.?\s*(?P<name>{MONTH})\b\.?(?:\s*(?P<year>20\d\d))?(?!-\w)", re.IGNORECASE)
# "7. und 21. Januar", "8./9.6.": the days before share the month
_DAYS_BEFORE = re.compile(
    rf"(?:(?<![\d.,:])(?:{WEEKDAY}[.,]?\s*)?[0-3]?\d\.\s*(?:,|/|und\b|u\.|&|\+)\s*(?:(?:am|den)\s+)?)+$"
)
_DAY_BEFORE = re.compile(rf"(?:({WEEKDAY})[.,]?\s*)?([0-3]?\d)\.")
_TIME_AFTER = re.compile(r"\s*(?:[–-]\s*\d{1,2}[.:]\d\d\s*)?Uhr")
# "17-Liter-Sack 1.10", "60 Liter Fr. 3.10"
_PRICES = re.compile(r"\bCHF\b|\bFr\.\s?\d+\.\d\d\b|Franken|Liter|\bkg\b|Gebühr|Preis|Marke\b", re.IGNORECASE)
_MONEY_BEFORE = re.compile(r"(?:CHF|Fr\.|à|Tel\.?)\s*$")


def month_number(word):
    word = word.strip(" .:").lower()
    return _MONTH_WORDS.get(word[:4], _MONTH_WORDS.get(word[:3])) if re.fullmatch(MONTH, word, re.IGNORECASE) else None


def weekday_number(word):
    word = word.strip(" .,").lower()
    return next((i for i, name in enumerate(WEEKDAYS) if len(word) >= 2 and name.lower().startswith(word)), None)


def make(year, month, day):
    try:
        return date(year, month, day)
    except ValueError:
        return None


def find_full(text, year):
    """Dates with day and month: [(position, date or None if it does not exist, weekday or None, text)]."""
    found = []
    for pattern in (_NUMBERS, _WORDS):
        for match in pattern.finditer(text):
            parts = match.groupdict()
            month = month_number(parts["name"]) if parts.get("name") else int(parts["month"])
            if not 1 <= month <= 12 or not 1 <= int(parts["day"]) <= 31:
                continue
            if _MONEY_BEFORE.search(text[: match.start()]):
                continue
            # "10.12 Uhr" is a time, "10.12. 08.00 Uhr" is a date with a time.
            if not parts["year"] and not match[0].endswith(".") and _TIME_AFTER.match(text, match.end()):
                continue
            # Without the last dot it may as well be a price.
            if parts.get("month") and not parts["year"] and not match[0].endswith(".") and _PRICES.search(text):
                continue
            given = int(parts["year"]) % 100 + 2000 if parts["year"] else year
            weekday = weekday_number(parts["weekday"]) if parts["weekday"] else None
            found.append((match.start(), make(given, month, int(parts["day"])), weekday, match[0].strip()))
            before = _DAYS_BEFORE.search(text[: match.start()])
            for other in _DAY_BEFORE.finditer(before[0]) if before else ():
                named = weekday_number(other[1]) if other[1] else None
                position = before.start() + other.start()
                found.append((position, make(given, month, int(other[2])), named, other[0].strip()))
    return sorted(found, key=lambda f: f[0])


def easter(year):
    a, b, c = year % 19, year // 100, year % 100
    d = (19 * a + b - b // 4 - (b - (b + 8) // 25 + 1) // 3 + 15) % 30
    e = (32 + 2 * (b % 4) + 2 * (c // 4) - d - c % 4) % 7
    f = d + e - 7 * ((a + 11 * d + 22 * e) // 451) + 114
    return date(year, f // 31, f % 31 + 1)


def holidays(year):
    """Not every canton has all of them. They only decide where a person should look twice."""
    sunday = easter(year)
    return {
        date(year, 1, 1): "Neujahr",
        date(year, 1, 2): "Berchtoldstag",
        sunday - timedelta(days=2): "Karfreitag",
        sunday + timedelta(days=1): "Ostermontag",
        date(year, 5, 1): "Tag der Arbeit",
        sunday + timedelta(days=39): "Auffahrt",
        sunday + timedelta(days=50): "Pfingstmontag",
        sunday + timedelta(days=60): "Fronleichnam",
        date(year, 8, 1): "Bundesfeier",
        date(year, 8, 15): "Mariä Himmelfahrt",
        date(year, 11, 1): "Allerheiligen",
        date(year, 12, 8): "Mariä Empfängnis",
        date(year, 12, 25): "Weihnachten",
        date(year, 12, 26): "Stephanstag",
    }


# Holidays without collections almost everywhere
MAIN = {"Neujahr", "Karfreitag", "Ostermontag", "Auffahrt", "Pfingstmontag", "Bundesfeier", "Weihnachten"}


def holiday_near(day, days=4):
    """The name of a holiday close to a date. Collections of a whole week often move by a day."""
    around = {**holidays(day.year - 1), **holidays(day.year), **holidays(day.year + 1)}
    near = sorted((abs((other - day).days), name) for other, name in around.items() if abs((other - day).days) <= days)
    return near[0][1] if near else ""
