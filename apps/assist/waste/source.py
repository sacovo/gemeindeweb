"""Turns the words of a PDF, or pasted text, into numbered lines with real dates.

Waste calendars hide the month in a column heading or show a whole year as a sheet. Working out which date a "09."
stands for is geometry, not language, so ordinary code does it. Each line then carries the dates it contains, and
later checks compare every proposal with them.
"""

import json
import re
import subprocess
from collections import Counter
from dataclasses import asdict, dataclass, field
from datetime import date
from statistics import median

from apps.assist.documents import child

from .dates import MONTH, MONTHS, WEEKDAY, WEEKDAYS, find_full, holidays, make, month_number, weekday_number
from .groups import families

MAX_PAGES = 30
MAX_BYTES = 20 * 1024 * 1024
MAX_LINES = 250
MAX_LINE = 1500
SECONDS = 20

SHEET = "Kalenderblatt, Tage mit «"
SCAN = "Das PDF enthält nur Bilder ohne Text, zum Beispiel einen Scan."
SYMBOLS = "Dieser Kalender zeigt die Abfuhren als Symbole oder Farben. Die kann das Programm nicht lesen."
COLUMNS = (
    "In diesem PDF stehen mehrere Textspalten nebeneinander. Das Programm weiss dort nicht sicher, welcher Termin zu "
    "welcher Abfallart gehört. Darum fehlen Termine oder sind unsicher."
)
PICTURES = "Der Kalender in diesem PDF ist wahrscheinlich ein Bild ohne Text. Bilder kann das Programm nicht lesen."

NOTHING = "Das Programm hat keine Termine gefunden."
# Why a document cannot be read. If nothing else was found, the page says only this and leads to typing.
REFUSALS = (SYMBOLS, COLUMNS, PICTURES, NOTHING)
FOREIGN = (
    "Das Dokument scheint nicht auf Deutsch zu sein. Wochentage und Sätze in anderen Sprachen versteht das Programm "
    "nicht, darum fehlen wahrscheinlich Termine."
)

_GERMAN = re.compile(r"\b(?:der|die|das|und|ist|nicht|mit|für|wird|werden|bei|oder|jeden)\b", re.IGNORECASE)
_OTHER = re.compile(
    r"\b(?:les|la|et|du|est|pour|dans|sont|sur|di|il|della|dei|per|sono|gli|delle|non|con)\b", re.IGNORECASE
)
_PHONE = re.compile(r"(?<!\d)(?:\+41 ?|0)\d\d[ /]+\d{3} \d\d \d\d(?!\d)")
_DAY = re.compile(r"([0-3]?\d)\.?\*?")
_DAYS = re.compile(rf"(?:(?P<weekday>{WEEKDAY})\.?,?\s*)?(?<![\d.:])(?P<day>\d{{1,2}})(?P<dot>\.(?!\d))?(?![\d:])")
_HOURS = re.compile(r"Öffnungszeit|geöffnet|geschlossen", re.IGNORECASE)
_TIMES = re.compile(r"\d{1,2}[.:]\d\d\s*(?:Uhr)?\s*(?:[–-]|bis)\s*\d{1,2}[.:]\d\d")
_COLLECTION = re.compile(r"\bjede|jeweils|abfuhr|samml", re.IGNORECASE)
_WEEKDAY_SPAN = re.compile(rf"\b{WEEKDAY}\.?\s*(?:[–-]|bis)\s*{WEEKDAY}")
_WEEKDAY = re.compile(
    r"\b(?:(?:Mon|Diens|Donners|Frei|Sams|Sonn)tage?s?|Mittwochs?)(?:(?:vor|nach)mittags?|morgens?|abends?)?\b",
    re.IGNORECASE,
)
# "NEU seit 01.01.2025", "Stand 12.11.2025"
_NOT_A_DAY = re.compile(r"\b(?:seit|Stand|Ausgabe)\s*:?\s*$", re.IGNORECASE)
# "Sperrgut ab Dienstag bereitstellen", "Anmeldung bis montags": when to put it out, not when it is collected
_LIMIT_WEEKDAY = re.compile(rf"\b(?:ab|bis)\s+(?:am\s+|zum\s+)?(?:{'|'.join(WEEKDAYS)})s?\b", re.IGNORECASE)
_DATED_WEEKDAY = re.compile(rf"{WEEKDAY}[.,]?\s*(?:den\s+)?\d{{1,2}}\.")
# Words that say that a rhythm does not hold every week
IRREGULAR = re.compile(
    r"alle (?:zwei|2|drei|3|vier|4|14)\b|14-?täg|monatlich|pro Monat|im Monat|winter|sommer|ausser|ferien|"
    r"siehe (?:spez|kalender|daten)|gleichen? (?:zeit|dat|tag|termin)",
    re.IGNORECASE,
)
_REGULAR = r"(?:\bjede[nrs]?|\bjeweils|wöchentlich|(?:Abfuhr|Sammel)tag)\b"
_ONLY_DATE = re.compile(rf"(?:{WEEKDAY}[.,]?\s*)?\d{{1,2}}\.\d{{1,2}}\.(?:\d\d){{0,2}}")
_RHYTHM = re.compile(
    r"wöchentlich|täglich\b|alle (?:zwei|2|drei|3|vier|4) Wochen|Ausweich|Ersatz|Ausfall|"
    r"gleichen? (?:Zeit|Dat|Tag|Termin)",
    re.IGNORECASE,
)
_HOLIDAY_LABEL = re.compile(
    "|".join(
        [
            *{name for name in holidays(2027).values()},
            "Nationalfei",
            "Ostern",
            "Ostersonntag",
            "Pfingsten",
            "Weihnacht",
            "Heiligabend",
            "Silvester",
            "Fronleich",
            "Stefanstag",
            "Fasnacht",
        ]
    ),
    re.IGNORECASE,
)


class Unreadable(Exception):
    """The message is for the clerk."""


@dataclass
class Line:
    text: str
    page: int = 1
    # ISO dates in the line, with the weekday (0 to 6) printed next to them, if any
    dates: list = field(default_factory=list)
    # As printed, for days that do not exist
    impossible: list = field(default_factory=list)
    # [[from, to]], where a table says that something applies to several months
    ranges: list = field(default_factory=list)
    # The dates come from a table or sheet. Do not look for more in the text: "01. 08." are two days there
    from_table: bool = False
    # What belongs together is not certain, mostly because columns of text stand side by side
    mixed: bool = False
    # The village or zone that a table names after the waste type: "Papier – Dorf"
    place: str = ""
    number: int = 0

    def days(self):
        return {date.fromisoformat(day) for day, _ in self.dates}

    def weekdays(self, without_dates=False):
        """Weekdays named in words: "jeden Dienstag", "mittwochs". Optionally not those that belong to a date."""
        text = _LIMIT_WEEKDAY.sub(" ", self.text)
        text = _DATED_WEEKDAY.sub(" ", text) if without_dates else text
        return {weekday_number(word[:5]) for word in _WEEKDAY.findall(text)}

    def says_weekly(self, weekday):
        """Is this about every week? "Die Tour wird am Dienstag fertig gefahren" is not, "Kehricht | Dienstag" is."""
        name = WEEKDAYS[weekday]
        if re.search(rf"{name}s\b|{name}(?:vor|nach)mittags\b", self.text, re.IGNORECASE):
            return True
        if re.search(rf"{_REGULAR}[^.;()]{{0,60}}\b{name}|{name}[^.;()]{{0,20}}{_REGULAR}", self.text, re.IGNORECASE):
            return True
        label = self.text.rpartition(" | ")[0]
        if len(re.findall(r"\w{3,}", label)) > 8:
            return False  # more likely two things that only stand side by side
        short = [part for part in re.split(r" [|/] |: ", self.text) if len(re.findall(r"\w{3,}", part)) <= 6]
        return any(name.lower() in part.lower() for part in short)

    def names_both(self, first, second):
        """ "Dienstag und Freitag", but not "jeden Mittwoch ... (Säcke am Donnerstag)"."""
        joined = r"(?:\w*)\s*(?:und|sowie|oder|,|/|&|\+)\s*(?:(?:jeden|am|jeweils)\s+)*"
        a, b = WEEKDAYS[first], WEEKDAYS[second]
        return bool(re.search(rf"{a}{joined}{b}|{b}{joined}{a}", self.text, re.IGNORECASE))

    def has_name(self):
        """Does a table line begin with the name of a collection, not with pieces of sentences from around it?"""
        return len(re.findall(r"[^\W\d_]{3,}", self.text.split(" | ")[0])) <= 8

    def is_clear(self):
        """Clear enough for fixed rules, and for a person to make sense of."""
        return not self.mixed or self.from_table and self.has_name()

    def is_weekly(self):
        return bool(re.search(r"\bjede[nrs]? |wöchentlich", self.text, re.IGNORECASE))


@dataclass
class Source:
    lines: list
    # The year the document seems to be about
    year: int | None = None
    warnings: list = field(default_factory=list)
    # The text was guessed from a picture, by a scanner or a document reader. Nothing here can confirm it.
    is_scan: bool = False

    def data(self):
        return asdict(self)

    @classmethod
    def load(cls, data):
        lines = [Line(**line) for line in data.get("lines", [])]
        return cls(lines, data.get("year"), data.get("warnings", []), data.get("is_scan", False))


@dataclass(frozen=True)
class Word:
    text: str
    x0: float
    x1: float
    top: float
    bottom: float

    @property
    def mid(self):
        return (self.top + self.bottom) / 2

    @property
    def center(self):
        return (self.x0 + self.x1) / 2


def read_pdf(content, year):
    if len(content) > MAX_BYTES:
        raise Unreadable("Das PDF ist zu gross. Möglich sind 20 MB.")
    process = child("words", MAX_PAGES)
    try:
        answer, _ = process.communicate(content, timeout=SECONDS)
        result = json.loads(answer)
    except subprocess.TimeoutExpired:
        process.kill()
        process.communicate()
        raise Unreadable(
            "Das Lesen dauerte zu lange. Vielleicht hilft ein PDF nur mit den Seiten des Kalenders."
        ) from None
    except ValueError:
        result = {"error": "broken"}
    if result.get("error") == "encrypted":
        raise Unreadable("Das PDF ist mit einem Passwort geschützt.")
    if "error" in result:
        raise Unreadable("Das PDF lässt sich nicht lesen. Vielleicht ist es beschädigt.")
    pages = [([Word(*w) for w in page["words"]], page["tables"]) for page in result["pages"]]
    if sum(c.isalpha() for words, _ in pages for w in words for c in w.text) < 40:
        raise Unreadable(SCAN)
    source = read_pages(pages, year)
    if NOTHING in source.warnings and any(page["picture"] for page in result["pages"]):
        source.warnings[source.warnings.index(NOTHING)] = PICTURES
    source.is_scan = any(page["scanned"] for page in result["pages"])
    if result["total"] > len(pages):
        source.warnings.append(f"Gelesen wurden nur die ersten {len(pages)} von {result['total']} Seiten.")
    return source


def read_text(text, year):
    """Pasted text goes the same way, with one unit per character."""
    words = []
    for number, line in enumerate(text[:60_000].expandtabs(8).splitlines()[:1000]):
        words += [
            Word(m[0], m.start() * 5, m.end() * 5, number * 12, number * 12 + 10) for m in re.finditer(r"\S+", line)
        ]
    return read_pages([(words, [])], year, is_typed=True)


def read_pages(pages, year, is_typed=False):
    source = Source([], document_year(pages))
    symbols, days, labelled, lists, mixed = 0, 0, 0, 0, False
    everything = [[part for w in words for part in _split(w)] for words, _ in pages]
    for number, (words, tables) in enumerate(pages, 1):
        words = _without_phones([part for w in words if w.x1 > w.x0 for part in _split(w)])
        found, used = [], set()
        for reader in (_sheets, _month_columns, _month_rows):
            rest = [w for w in words if w not in used]
            lines, taken = reader(rest, tables, year, [words, *everything])
            found += lines
            used |= taken
        rest = [w for w in words if w not in used]
        symbols += _symbol_sheets(rest)
        for number_of_days, with_label in _day_lists(words):
            lists, days, labelled = lists + 1, days + number_of_days, labelled + with_label
        texts = _text_lines(rest, tables, year)
        texts += _left_out(words, found + texts, year)
        if not is_typed and _has_text_columns(words, tables):
            for line in texts + [line for line in found if not line.has_name()]:
                line.mixed = True
            mixed = True
        found += texts
        for line in found:
            line.page = number
            line.text = re.sub(r"\s+", " ", line.text).strip()[:MAX_LINE]
        source.lines += found
    source.lines = _join_sheets(source.lines)
    if symbols >= 6 or lists >= 3 and labelled < 0.05 * days:
        source.warnings.append(SYMBOLS)
    elif mixed:
        source.warnings.append(COLUMNS)
    text = " ".join(w.text for words in everything for w in words)
    if len(_OTHER.findall(text)) > max(4, 2 * len(_GERMAN.findall(text))):
        source.warnings.append(FOREIGN)
    if not any(line.dates or line.weekdays() for line in source.lines):
        source.warnings.append(NOTHING)
    if len(source.lines) > MAX_LINES:
        source.warnings.append("Das Dokument ist sehr lang. Nur der Anfang wurde gelesen.")
        source.lines = source.lines[:MAX_LINES]
    for number, line in enumerate(source.lines, 1):
        line.number = number
    return source


def _split(word):
    """ "01DO" are two words set close together."""
    match = re.fullmatch(rf"(\d{{1,2}}\.?)({WEEKDAY}\.?)", word.text, re.IGNORECASE)
    if not match:
        return [word]
    middle = word.x0 + (word.x1 - word.x0) * len(match[1]) / len(word.text)
    return [
        Word(match[1], word.x0, middle, word.top, word.bottom),
        Word(match[2], middle, word.x1, word.top, word.bottom),
    ]


def _without_phones(words):
    """The end of "031 924 70 30" next to a table looks like the 30th."""
    phones = set()
    for row in rows(words):
        text, starts = "", []
        for word in row:
            starts.append(len(text))
            text += word.text + " "
        for match in _PHONE.finditer(text):
            phones |= {w for w, start in zip(row, starts, strict=True) if match.start() <= start < match.end()}
    return [w for w in words if w not in phones]


def _join_sheets(lines):
    """January to June and July to December are often on two pages."""
    result, sheets = [], {}
    for line in lines:
        first = sheets.setdefault(line.text.split("»")[0], line) if line.text.startswith(SHEET) else line
        if first is not line:
            first.text += ", " + line.text.partition(": ")[2]
            first.dates += line.dates
            first.impossible += line.impossible
        else:
            result.append(line)
    return result


def document_year(pages):
    years = Counter()
    for words, _ in pages:
        for word in words:
            for match in re.findall(r"(?<!\d)20[2-4]\d(?!\d)", word.text):
                # A large title counts more than a print date
                years[int(match)] += word.bottom - word.top
    return years.most_common(1)[0][0] if years else None


def rows(words):
    """Words that stand on the same height, from left to right."""
    result = []
    for word in sorted(words, key=lambda w: (w.mid, w.x0)):
        if result and abs(word.mid - result[-1][0].mid) < 0.45 * (word.bottom - word.top):
            result[-1].append(word)
        else:
            result.append([word])
    return [sorted(row, key=lambda w: w.x0) for row in result]


def segments(row, gap=1.6):
    """Parts of a row that are separated by a wide gap."""
    parts = [[row[0]]]
    for word in row[1:]:
        if word.x0 - parts[-1][-1].x1 > gap * (word.bottom - word.top):
            parts.append([word])
        else:
            parts[-1].append(word)
    return parts


def text_of(words):
    return " ".join(w.text for row in rows(words) for w in row)


def _headers(words):
    """Rows with at least three month names as headings: [(top, [(month, word)])]."""
    result = []
    for row in rows(words):
        months = [(month_number(w.text), w) for w in row]
        months = [(m, w) for m, w in months if m]
        numbers = [m for m, _ in months]
        # Not "05. Januar 2026   11. Mai 2026   14. September 2026"
        if len(months) >= max(3, len(row) / 2) and numbers == sorted(set(numbers)):
            result.append((row[0].mid, months))
    return result


def _below(words, headers, index):
    """Words between a heading and the next one."""
    top = max(w.bottom for _, w in headers[index][1]) - 1
    end = headers[index + 1][0] - 5 if index + 1 < len(headers) else float("inf")
    return [w for w in words if top < w.mid < end]


def _sheets(words, tables, year, everything):
    """A year as columns of days: "06 DI HAUSKEHRICHT". One line for each label."""
    headers, labels, used = _headers(words), {}, set()
    for index, (_, months) in enumerate(headers):
        below = _below(words, headers, index)
        days = []
        for row in rows(below):
            for first, second in zip(row, row[1:], strict=False):
                # "06 DI" or "Di 6"
                if weekday_number(first.text) is not None and _DAY.fullmatch(second.text):
                    if re.fullmatch(rf"{WEEKDAY}[.,]?", first.text, re.IGNORECASE):
                        first, second = second, first
                day, weekday = _DAY.fullmatch(first.text), weekday_number(second.text)
                if day and weekday is not None and re.fullmatch(rf"{WEEKDAY}[.,]?", second.text, re.IGNORECASE):
                    if max(first.x0, second.x0) - min(first.x1, second.x1) < 20:
                        days.append((int(day[1]), weekday, first, second))
        if len(days) < 28 * len(months) * 0.7:
            continue
        starts = []
        for x in sorted(min(first.x0, second.x0) for _, _, first, second in days):
            if not starts or x - starts[-1][-1] > 12:
                starts.append([x])
            else:
                starts[-1].append(x)
        starts = [min(group) for group in starts if len(group) > 10]
        if len(starts) != len(months):
            continue
        height = median(b[2].mid - a[2].mid for a, b in zip(days, days[1:], strict=False) if b[2].mid > a[2].mid + 3)
        wrong_year = _fitting(days, starts, months, year) < 0.7 * len(days)
        seen = set()
        for day, weekday, first, second in days:
            begin, end = min(first.x0, second.x0), max(first.x1, second.x1)
            column = max((i for i, x in enumerate(starts) if x <= begin + 2), default=0)
            # "1. Donnerstag im Monat" below the sheet is no day of it. A sheet of another year is, the checks notice.
            date_ = make(year, months[column][0], day)
            if (column, day) in seen or date_ and date_.weekday() != weekday and len(seen) > 20 and not wrong_year:
                continue
            seen.add((column, day))
            right = starts[column + 1] - 1 if column + 1 < len(starts) else float("inf")
            cell = [w for w in below if end - 1 <= w.x0 < right and abs(w.mid - first.mid) < 0.55 * height]
            used |= {first, second, *cell}
            label = re.sub(r"(?:^|\s)\d+(?=\s|$)", " ", text_of(cell)).strip()
            if not label or _HOLIDAY_LABEL.search(label) and len(label) > 4:
                # "Ostermontag K": a holiday may still have a collection
                label = " ".join(p for p in _HOLIDAY_LABEL.sub(" ", label).split() if len(p) <= 2 and p.isupper())
            if not re.search(r"[^\W\d_ªº]", label):
                continue  # a character of a font with symbols
            tokens = label.split()
            for part in tokens if tokens and all(len(t) <= 2 for t in tokens) else [label] if label else []:
                labels.setdefault(part, []).append((make(year, months[column][0], day), weekday, first))
        used |= {w for _, w in months}
    lines = []
    for label, found in labels.items():
        meaning = _legend(label, labels, everything, used)
        text = f"{SHEET}{label}»" + (f" ({label} = {meaning})" if meaning else "")
        text += ": " + ", ".join(f"{d:%d.%m.}" for d in sorted(d for d, _, _ in found if d))
        line = Line(text, dates=[[d.isoformat(), weekday] for d, weekday, _ in found if d], from_table=True)
        line.impossible = [word.text for d, _, word in found if not d]
        line.dates.sort()
        lines.append(line)
    return lines, used


def _fitting(days, starts, months, year):
    """How many days have the weekday that is printed next to them."""
    count = 0
    for day, weekday, first, second in days:
        column = max((i for i, x in enumerate(starts) if x <= min(first.x0, second.x0) + 2), default=0)
        found = make(year, months[column][0], day)
        count += bool(found and found.weekday() == weekday)
    return count


def _legend(label, labels, pages, used):
    """What a letter stands for: "K   Hauskehricht und Sperrgut"."""
    if len(label) > 3:
        return ""
    for row in (row for words in pages for row in rows([w for w in words if w not in used])):
        for i, word in enumerate(row[:-1]):
            if word.text.strip(":=") != label or not re.match(r"[=:–-]?$|[A-ZÄÖÜ][a-zäöü]{3}", row[i + 1].text):
                continue
            meaning = [row[i + 1]]
            for following in row[i + 2 :]:
                if following.text in labels or following.x0 - meaning[-1].x1 > 20:
                    break
                meaning.append(following)
            return " ".join(w.text for w in meaning).strip("=:–- ")
    return ""


def _days_in(words, month, year):
    """ "09.", "Mi 7.", "12. / 26.", "22.–26." below a month: [(date or None, weekday, text)]."""
    text = " ".join(w.text for w in words)
    # "4. März 2026" in the row of January: a month that is written there beats the one of the table
    found = []
    for _, day, weekday, written in find_full(text, year):
        if re.search(rf"\d\.?\s*{MONTH}\b|\.\s?20\d\d$", written, re.IGNORECASE):
            found.append((day, weekday, written))
            text = text.replace(written, " ", 1)
    if found and not re.search(r"\d", text):
        return found
    if len(re.findall(r"[^\W\d_]{3,}", _LONG_WEEKDAY.sub("", text))) >= 3:
        # Sentences have sizes and prices in them. "Di 16. 08.00 – 11.30 Uhr Sammelstelle Dorf" begins with its day.
        first = _FIRST_DAYS.match(text)
        if not first:
            return found
        text = first[0]
    # "13", "24*", "2+": some tables do without dots
    bare = bool(re.fullmatch(r"(?:\d{1,2}\s?[*+]?\s*)+", text))
    if bare and any(not 1 <= int(number) <= 31 for number in re.findall(r"\d+", text)):
        return []
    for match in _DAYS.finditer(text):
        # "70 30" is part of a phone number, "11. / 25" has lost a dot.
        if bare or match["dot"] or match["weekday"] or text[: match.start()].rstrip().endswith("/"):
            day = int(match["day"])
            if 1 <= day <= 31:
                weekday = weekday_number(match["weekday"]) if match["weekday"] else None
                found.append((make(year, month, day), weekday, f"{day}. {MONTHS[month - 1]}"))
    return found


_FIRST_DAYS = re.compile(rf"(?:(?:{WEEKDAY}[.,]?\s*)?\d{{1,2}}\.(?!\d)\s*(?:/|,|und)?\s*)+")
_LONG_WEEKDAY = re.compile("|".join(WEEKDAYS))


def _line_of_days(label, cells):
    """One line for a row (or column) of a table with months: cells = [(month, words, found)]."""
    line = Line(label, from_table=True)
    texts = {}
    for month, words, found in cells:
        texts.setdefault(month, []).append(text_of(words))
        line.dates += [[d.isoformat(), weekday] for d, weekday, _ in found if d]
        line.impossible += [text for d, _, text in found if not d]
    for month, parts in texts.items():
        line.text += f" | {MONTHS[month - 1]}: {' '.join(parts)}"
    return line


def _month_columns(words, tables, year, everything):
    """Months as headings of columns, a waste type in each row."""
    headers, lines, used = _headers(words), [], set()
    for index, (_, months) in enumerate(headers):
        below = _below(words, headers, index)
        table = next((t for t in tables if len(t) > 3 and all(_cell_at(t, w) for _, w in months)), None)
        if table:
            new, taken = _ruled(table, months, below, year)
        else:
            new, taken = _unruled(months, below, year)
        heading = _heading_above(months[0][1], _headings(rows(words)))
        has_labels = any(re.search(r"\w", line.text.split(" | ")[0]) for line in new)
        for line in new:
            # In a table where the other rows have a label, the heading above is not about this row.
            if heading and not has_labels and not re.search(r"\w", line.text.split(" | ")[0]):
                line.text = f"{text_of(heading)} | {line.text.lstrip(' |')}"
        if new:
            lines += new
            used |= taken | {w for _, w in months}
    return lines, used


def _cell_at(cells, word):
    inside = [c for c in cells if c[0] - 1 <= word.center <= c[2] + 1 and c[1] - 1 <= word.mid <= c[3] + 1]
    return min(inside, key=lambda c: (c[2] - c[0]) * (c[3] - c[1]), default=None)


def _ruled(table, months, below, year):
    left = months[0][1].center
    contents = {}
    for word in below:
        cell = _cell_at(table, word)
        if cell:
            contents.setdefault(tuple(cell), []).append(word)
    edge = min((c[0] for c in table if any(c[0] <= w.center <= c[2] for _, w in months)), default=left)
    inside_cells = {word for words in contents.values() for word in words}
    # Text on the left without lines around it
    loose = [w for w in below if w not in inside_cells and w.x1 <= edge + 2]
    by_row, spans, used, starts = {}, [], set(), {}
    for cell, inside in contents.items():
        covered = [m for m, w in months if cell[0] <= w.center <= cell[2]]
        labels = _labels(contents, cell, left)
        if not labels:
            labels = [part for part in [[w for w in loose if cell[1] - 1 <= w.mid <= cell[3] + 1]] if part]
        # "Oberdorf, Unter- / Hinterdorf" on two lines
        label = re.sub(r"(\w-) (?=[A-ZÄÖÜ])", r"\1", " | ".join(text_of(words) for words in labels))[:200]
        if labels:
            starts[cell[1], label] = min(w.x0 for words in labels for w in words)
        if len(covered) == 1:
            found = _days_in(inside, covered[0], year) if len(inside) < 30 else []
            if found:
                by_row.setdefault((cell[1], cell[3], label), []).append((covered[0], inside, found))
                used |= set(inside).union(*labels)
        elif len(covered) > 1 and re.search(r"(?<!\d)\d{1,2}\.(?!\d)", text_of(inside)):
            # Two columns drawn as one, although the days stand below their own month
            by_month = {}
            for word in inside:
                month = min(months, key=lambda m: abs(m[1].center - word.center))[0]
                by_month.setdefault(month, []).append(word)
            for month, group in by_month.items():
                found = _days_in(group, month, year)
                if found:
                    by_row.setdefault((cell[1], cell[3], label), []).append((month, group, found))
            used |= set(inside)
        elif len(covered) > 1:
            text = f"{label} | {MONTHS[covered[0] - 1]} bis {MONTHS[covered[-1] - 1]}: {text_of(inside)}"
            end = make(year, covered[-1] + 1, 1) or date(year + 1, 1, 1)
            spans.append(
                Line(
                    text,
                    ranges=[[date(year, covered[0], 1).isoformat(), date.fromordinal(end.toordinal() - 1).isoformat()]],
                )
            )
            used |= set(inside)
    merged, names = {}, _full_labels(starts)
    for (top, _, label), group in sorted(by_row.items()):
        full, place = names.get((top, label), (label, ""))
        merged.setdefault((full or top, place), []).extend(group)
    lines = []
    for (label, place), group in merged.items():
        line = _line_of_days(label if isinstance(label, str) else "", sorted(group, key=lambda c: c[0]))
        line.place = place
        lines.append(line)
    return lines + spans, used


def _full_labels(starts):
    """ "Papier – Dorf", "– Berg" further right in the next row: {(top, label): (whole label, place)}."""
    result, head, head_x = {}, "", 0
    for (top, label), x in sorted(starts.items()):
        place = label.strip(" –—-|")
        if place and head and x > head_x + 8 and not families(label):
            result[top, label] = (f"{head} – {place}", place)
            continue
        first, separator, place = re.sub(r"\s[–—-]\s", " | ", label).partition(" | ")
        # Only a waste type has places. A label without one starts anew, and nothing is carried on from above.
        head, head_x = (first if families(first) else ""), x
        result[top, label] = (label, place if separator and head and not families(place) else "")
    return result


def _labels(contents, cell, left):
    """The cells to the left, on the same height."""
    middle = (cell[1] + cell[3]) / 2
    return [words for c, words in sorted(contents.items()) if c[2] <= left and c[1] <= middle <= c[3]]


def _unruled(months, below, year):
    """No lines: a number belongs to the nearest month, and to the nearest text on the left."""
    pitch = min(b[1].center - a[1].center for a, b in zip(months, months[1:], strict=False))
    left = months[0][1].center - pitch / 2
    labels = [part for row in rows([w for w in below if w.x1 < left + 2]) for part in segments(row)]
    result, used, last = {}, set(), months[0][1].mid
    for row in rows([w for w in below if w.center > left]):
        if row[0].mid - last > 60:
            break  # other text further down the page
        cells = {}
        for word in row:
            month, heading = min(months, key=lambda m: abs(m[1].center - word.center))
            if abs(heading.center - word.center) < pitch / 2:
                cells.setdefault(month, []).append(word)
        found = {m: _days_in(ws, m, year) for m, ws in cells.items() if re.search(r"(?<!\d)\d{1,2}\.", text_of(ws))}
        found = {m: days for m, days in found.items() if days}
        near = [p for p in labels if abs(p[0].mid - row[0].mid) < 40]
        if not found:
            continue
        last = row[0].mid
        # Without a text on the left the heading above names it, see _month_columns()
        label = min(near, key=lambda p: abs(p[0].mid - row[0].mid), default=[Word("", 0, 0, 0, 0)])
        for month, days in found.items():
            result.setdefault((label[0].mid, text_of(label)), []).append((month, cells[month], days))
            used |= set(cells[month])
    return [
        _line_of_days(label, sorted(cells, key=lambda c: c[0])) for (_, label), cells in sorted(result.items())
    ], used


def _month_rows(words, tables, year, everything):
    """A month in each row, a waste type in each column."""
    found = []
    for row in rows(words):
        if not month_number(row[0].text):
            continue
        # "Januar 6. / 20.   Juli 7. / 21.": every month starts anew
        pieces = []
        for before, word in zip([None, *row], row, strict=False):
            # "Januar   4. März 2026": the second one belongs to a date
            in_date = before and re.fullmatch(r"\d{1,2}\.", before.text) and word.x0 - before.x1 < 6
            if month_number(word.text) and not in_date:
                pieces.append([word])
            else:
                pieces[-1].append(word)
        found += [(month_number(p[0].text), p) for p in pieces if _CELL.search(text_of(p[1:]))]
    # In a cell with two dates the name of the month may stand between them, alone on its height.
    if len(found) >= 3:
        have, edge = {m for m, _ in found}, found[0][1][0].x0
        alone = [r for r in rows(words) if len(r) == 1 and month_number(r[0].text) and abs(r[0].x0 - edge) < 3]
        found += [(month_number(r[0].text), r) for r in alone if month_number(r[0].text) not in have]
        found.sort(key=lambda f: f[1][0].mid)
    # Text like "Mai 2027" does not come three times, each month once and below the other.
    if len(found) < 3 or len({m for m, _ in found}) != len(found):
        return [], set()
    by_edge = {}
    for month, piece in found:
        by_edge.setdefault(round(piece[0].x0 / 40), []).append(month)
    if any(months != sorted(months) for months in by_edge.values()):
        return [], set()
    first_top = min(row[0].top for _, row in found)
    parts = [(month, part) for month, row in found for part in _by_cell(row[1:], tables)]
    unsure = False
    if len(by_edge) == 1:
        more, unsure = _further_rows(words, found, tables)
        parts += more
    parts = [(month, part, _days_in(part, month, year)) for month, part in parts]
    weekly = [p for p in parts if _EVERY.fullmatch(text_of(p[1]))]
    parts = [p for p in parts if p[2] and not any(c.isalpha() for c in _WITHOUT_NAMES.sub("", text_of(p[1])))]
    # Two half years side by side are one collection: measure from the month, not from the edge of the page.
    if len(by_edge) > 1:
        lines = _half_years(parts, words, first_top)
        used = {w for _, row in found for w in row}
        return lines, used
    columns, taken = [], {w for _, part, _ in parts + weekly for w in part}
    for item in sorted(parts + weekly, key=lambda p: (p[1][0].x0 + p[1][-1].x1) / 2):
        center = (item[1][0].x0 + item[1][-1].x1) / 2
        if columns and center - columns[-1][0] < 30:
            columns[-1][1].append(item)
        else:
            columns.append([center, [item]])
    lines, used = [], set()
    for i, (center, items) in enumerate(columns):
        x0 = min(p[0].x0 for _, p, _ in items)
        x1 = max(p[-1].x1 for _, p, _ in items)
        low = (columns[i - 1][0] + center) / 2 if i else x0 - 40
        high = (columns[i + 1][0] + center) / 2 if i + 1 < len(columns) else x1 + 25
        heading = [w for w in words if low < w.center < high and first_top - 130 < w.top < first_top - 2]
        heading = [w for w in heading if w not in taken]
        cells = sorted((item for item in items if item[2]), key=lambda c: c[0])
        label = re.sub(r"\b20\d\d\b", "", text_of(heading)).strip()
        every = {(month_, text_of(part)) for month_, part, days in items if not days}
        new = _every_week(label, every, cells, year)
        for line in new:
            line.mixed = unsure
        lines += new
        used |= {w for _, part, _ in items for w in part} | set(heading)
    return lines, used | {row[0] for _, row in found}


_WITH_MONTH = re.compile(rf"\d\.\s?(?:[01]?\d\.\s?20\d\d|{MONTH})", re.IGNORECASE)


def _by_cell(row, tables):
    """Parts of a row, also where two cells of a ruled table stand close together."""
    result = []
    for part in segments(row, gap=0.9) if row else []:
        last = None
        for word in part:
            cell = next((c for c in (_cell_at(t, word) for t in tables) if c), None)
            if word is part[0] or cell != last:
                result.append([])
            result[-1].append(word)
            last = cell
    return result


def _further_rows(words, found, tables):
    """The other dates of a cell stand on rows without the name of the month: (parts, is something left out?)."""
    names = [row[0] for _, row in found]
    pitch = median([b.mid - a.mid for a, b in zip(names, names[1:], strict=False)])
    cells = [next((c for c in (_cell_at(t, name) for t in tables) if c), None) for name in names]
    result, unsure = [], False
    for row in rows(words):
        middle = row[0].mid
        near = min(range(len(names)), key=lambda i: abs(names[i].mid - middle))
        if abs(names[near].mid - middle) < 0.45 * (names[near].bottom - names[near].top):
            continue
        inside = next((i for i, c in enumerate(cells) if c and c[1] <= middle <= c[3]), None)
        month = found[near if inside is None else inside][0]
        # Below the month and nearer to it than to the next one: true whether cells are set from the top or centred.
        sure = inside is not None or 0 < middle - names[near].mid < pitch / 2
        if inside is None and not names[0].mid - pitch < middle < names[-1].mid + pitch:
            continue
        right = [w for w in row if w.x0 > names[near].x1]
        for part in _by_cell(right, tables):
            if sure or _WITH_MONTH.search(text_of(part)):
                result.append((month, part))
            else:
                unsure = unsure or bool(re.fullmatch(r"[\d./ ]+", text_of(part)))
    return result, unsure


def _every_week(label, every, cells, year):
    """ "jeden Freitag" in the cells of several months is one rule for these months: one line for each such stretch."""
    runs = []
    for month, text in sorted(every):
        if runs and runs[-1][1] == text and runs[-1][0][-1] == month - 1:
            runs[-1][0].append(month)
        else:
            runs.append(([month], text))
    lines = []
    for months, text in runs:
        line = _line_of_days(f"{label} | {text}", [c for c in cells if c[0] in months])
        cells = [c for c in cells if c[0] not in months]
        end = make(year, months[-1] + 1, 1) or date(year + 1, 1, 1)
        line.ranges = [[date(year, months[0], 1).isoformat(), date.fromordinal(end.toordinal() - 1).isoformat()]]
        lines.append(line)
    return lines + ([_line_of_days(label, cells)] if cells else [])


def _half_years(parts, words, first_top):
    """Only one collection fits here, named by the heading above."""
    if len({month for month, _, _ in parts}) != len(parts):
        return []
    left = min(part[0].x0 for _, part, _ in parts)
    heading = _heading_above(Word("", left, left, first_top, first_top), _headings(rows(words)))
    return [_line_of_days(text_of(heading) if heading else "", sorted(parts, key=lambda c: c[0]))]


_WITHOUT_NAMES = re.compile(f"{WEEKDAY}|{MONTH}")
_EVERY = re.compile(f"(?:jeden|jeweils am) (?:{'|'.join(WEEKDAYS)})", re.IGNORECASE)
_CELL = re.compile(rf"(?<!\d)\d{{1,2}}\.|{_EVERY.pattern}", re.IGNORECASE)


def _left_out(words, lines, year):
    """A second, simple look: no complete date of the page may be missing from the lines."""
    known = {day for line in lines for day in line.days()}
    result = []
    for row in rows(words):
        text = " ".join(w.text for w in row)
        if re.search(r"\d\.\d\d\.\d\d", text) and ".indd" not in text and not re.search(r"\d\d:\d\d$", text):
            missing = [day for _, day, _, _ in find_full(text, year) if day and day not in known]
            if missing:
                result.append(_text_line("", text, year))
    return result


def _symbol_sheets(words):
    """How many small month sheets with the headings Mo to So there are."""
    text = " ".join(w.text for row in rows(words) for w in row)
    return len(re.findall(r"\bMo\.? Di\.? Mi\.? Do\.? Fr\.? Sa\.? So\b", text))


# "Mo", "DI" and in narrow sheets only "M"
_DAY_NAME = re.compile(rf"{WEEKDAY}\.?|[MDFS]", re.IGNORECASE)


def _day_lists(words):
    """Months as lists of days, 1 to 31 below each other: [(days, days with a word beside them)].

    A sheet where hardly any day has a word shows the collections as symbols or colours.
    """
    numbers = {}
    for word in words:
        if match := re.fullmatch(r"[MDFS]?[oira]?(\d{1,2})\.?", word.text):  # also "M11", set close together
            numbers.setdefault(int(match[1]), []).append(word)
    lists = []
    for start in numbers.get(1, []):
        chain = [start]
        while len(chain) < 31:
            last = chain[-1]
            below = [
                w
                for w in numbers.get(len(chain) + 1, [])
                if min(abs(w.x0 - last.x0), abs(w.x1 - last.x1)) < 8
                and 0 < w.mid - last.mid < 4 * (last.bottom - last.top)
            ]
            if not below:
                break
            chain.append(min(below, key=lambda w: w.mid - last.mid))
        if len(chain) >= 28:
            lists.append(chain)
    all_days = {day for chain in lists for day in chain}
    by_day = {}
    for row in rows(words):
        day = None
        for word, following in zip(row, [*row[1:], None], strict=True):
            if word in all_days:
                day = word
            elif day and not (following in all_days and following.x0 - word.x1 < 15 and _DAY_NAME.fullmatch(word.text)):
                by_day.setdefault(day, []).append(word.text)
    result = []
    for chain in lists:
        labels = [" ".join(t for t in by_day.get(day, []) if not _DAY_NAME.fullmatch(t)) for day in chain]
        named = [text for text in labels if re.search(r"[^\W\d_ªº]", text) and not _HOLIDAY_LABEL.search(text)]
        result.append((len(chain), len(named)))
    return result


def _has_text_columns(words, tables):
    """A leaflet with boxes side by side. Reading along the rows mixes them.

    The cells of one table are no columns, unless they are as tall as the boxes of a leaflet.
    """
    if not words:
        return False
    tallest = 10 * median(w.bottom - w.top for w in words)
    cells = [[c for c in table if c[3] - c[1] < tallest] for table in tables]
    count = 0
    for row in rows(words):
        places = set()
        for i, part in enumerate(segments(row)):
            if sum(len(re.findall(r"[^\W\d_]", w.text)) > 2 for w in part) >= 3:
                table = next((n for n, t in enumerate(cells) if _cell_at(t, part[0])), None)
                places.add(("text", i) if table is None else ("table", table))
        count += len(places) >= 3
    return count >= 10


def _relevant(text, year):
    if ".indd" in text or re.search(r"\d\d\.\d\d\.\d\d \d\d:\d\d$", text):
        return False  # printer's marks
    if find_full(text, year):
        return True
    if _WEEKDAY_SPAN.search(text) or _HOURS.search(text) or _TIMES.search(text) and not _COLLECTION.search(text):
        return False
    return bool(_WEEKDAY.search(text) or re.search(rf"\bjeden {WEEKDAY}", text) or _RHYTHM.search(text))


def _text_line(label, text, year):
    # "*27. Mai" points to a footnote. The check for personal data would take it for a date of birth.
    text = re.sub(r"\*\s?(?=\d{1,2}\.)", "", text)
    line = Line(f"{label} | {text}" if label else text)
    for position, day, weekday, written in find_full(text, year):
        if _NOT_A_DAY.search(text[:position]):
            continue
        if day:
            line.dates.append([day.isoformat(), weekday])
        else:
            line.impossible.append(written)
    return line


_TITLE = re.compile(r"(?=(?:\S+\s?){1,6}$)[A-ZÄÖÜ][^\d]*[\w)]")


def _text_lines(words, tables, year):
    """What is left: sentences, lists and tables without months. The label is the text further left."""
    lines, outside, cells = [], [], {}
    headings = _headings(rows(words))
    usable = [t for t in tables if len(t) > 1]
    for word in words:
        inside = [c for c in (_cell_at(t, word) for t in usable) if c]
        if inside:
            cell = min(inside, key=lambda c: (c[2] - c[0]) * (c[3] - c[1]))
            cells.setdefault(tuple(cell), []).append(word)
        else:
            outside.append(word)
    for cell, inside in sorted(cells.items(), key=lambda c: (c[0][1], c[0][0])):
        everything = [" ".join(w.text for w in row) for row in rows(inside)]
        kept = [text for text in everything if _relevant(text, year)]
        if not kept:
            continue
        if len(everything) <= 3:
            # Short enough to keep the words around it
            kept = everything
        elif everything[0] not in kept and _TITLE.fullmatch(everything[0]):
            kept.insert(0, everything[0])
        label = " | ".join(
            text_of(ws)[:90]
            for c, ws in sorted(cells.items())
            if c[2] <= cell[0] + 2 and min(c[3], cell[3]) - max(c[1], cell[1]) > 3 and len(ws) < 60
        )[:200]
        if not label:
            heading = _heading_above(rows(inside)[0][0], headings)
            label = " ".join(w.text for w in heading) if heading and heading[0] not in inside else ""
        if len(kept) > 25:
            lines += [_text_line(label, text, year) for text in kept]
        else:
            lines.append(_text_line(label, " / ".join(kept), year))
    # The last row of a table is no heading for the text below it.
    free = set(outside)
    lines += _blocks(outside, [h for h in headings if h[0] in free], year)
    return lines


def _blocks(words, headings, year):
    """Running text and lists: everything below a heading becomes one line, "Altpapier | Sa 09.05.26 / Sa 07.11.26"."""
    everything = rows(words)
    blocks, keep = {}, []
    for row in everything:
        by_heading = {}
        for part in segments(row):
            heading = _heading_above(part[0], headings)
            if heading is not None and part[0] is heading[0]:
                continue  # but not what stands beside it: "Hauskehricht      jeden Dienstag"
            by_heading.setdefault(heading and id(heading), (heading, []))[1].extend(part)
        for heading, part in by_heading.values():
            text = " ".join(w.text for w in part)
            if not _relevant(text, year):
                continue
            # "Altpapier: 09.01.2027" names itself, whatever stands above.
            alone = heading is None or ":" in text[:60] and families(text.split(":")[0])
            blocks.setdefault(id(part) if alone else id(heading), (None if alone else heading, []))[1].append(text)
            keep.append(part)  # so that id() stays unique
    lines = []
    for heading, texts in blocks.values():
        label = " ".join(w.text for w in heading) if heading else ""
        size, group = 0, []
        for text in texts:
            if size + len(text) > MAX_LINE - 200:
                lines.append(_text_line(label, " / ".join(group), year))
                size, group = 0, []
            group.append(text)
            size += len(text) + 3
        lines.append(_text_line(label, " / ".join(group), year))
    return lines


def _headings(everything):
    """Short lines with space above, that do not end like a sentence."""
    result = []
    for i, row in enumerate(everything):
        first = segments(row)[0]
        text = " ".join(w.text for w in first)
        height = row[0].bottom - row[0].top
        above = [w.bottom for other in everything[max(0, i - 4) : i] for w in other if w.x0 < first[-1].x1 + 40]
        space = not above or row[0].top - max(above) > 0.45 * height
        if space and _TITLE.fullmatch(text) and not _WEEKDAY.search(text):
            if not month_number(first[0].text):
                result.append(first)
    return result


def _heading_above(word, headings):
    """The nearest one, unless it clearly belongs to another column further right.

    A heading in large letters may have its middle below that of the small text beside it.
    """
    above = [h for h in headings if h[0].x0 <= word.x0 + 100 and (h[0].mid <= word.mid + 1 or h[0].top <= word.mid)]
    return max(above, key=lambda h: h[0].mid, default=None)


def weekday_name(number):
    return WEEKDAYS[number]
