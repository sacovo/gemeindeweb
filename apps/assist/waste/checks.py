"""Ordinary code that looks for mistakes, whether a model, simple rules or a person wrote the entry.

STOP keeps a group from being applied, DOUBT marks it and it is not preselected, INFO only explains.
"""

import re
from collections import Counter
from dataclasses import dataclass, field

from .dates import MAIN, MONTHS, WEEKDAYS, holiday_near, holidays
from .groups import families, iso, mentions, mentions_zone, weekly_days, whole_year
from .source import FOREIGN, IRREGULAR, SHEET, SYMBOLS

STOP, DOUBT, INFO = "stop", "doubt", "info"
# "22.–26. März": a period, of which only the ends are printed
_PERIOD = re.compile(r"\d\.?\s?[–-]\s?\d{1,2}\.(?!\d)|\d\.\s?bis\s(?:zum\s)?\d{1,2}\.")


@dataclass(frozen=True)
class Finding:
    level: str
    text: str
    # The days this is about, to mark them in the list
    days: tuple = ()


@dataclass
class Old:
    """What is on the website now for the same waste type and zone."""

    year: int | None = None
    days: list = field(default_factory=list)
    rhythm: str = ""
    # [(original, new or None, reason)] moved by hand
    moves: list = field(default_factory=list)
    # [(day, note)] single days with a note
    notes: list = field(default_factory=list)


def day_text(day):
    return f"{WEEKDAYS[day.weekday()][:2]} {day:%d.%m.%Y}"


def listed(days, most=4):
    days = sorted(days)
    text = ", ".join(day_text(day) for day in days[:most])
    return text + (f" und {len(days) - most} weitere" if len(days) > most else "")


def check_group(group, groups, source, year, old=None, zones=()):
    findings = [Finding(DOUBT, text) for text in group.problems]
    if not group.type_id:
        findings.append(Finding(STOP, f"«{group.type_name}» gibt es bei Ihnen nicht. Wählen Sie eine Abfallart."))
    if group.zone_name and not group.zone_id:
        findings.append(Finding(STOP, f"«{group.zone_name}» gibt es bei Ihnen nicht. Wählen Sie eine Zone."))
    findings += _calendar(group, year)
    findings += _exceptions(group)
    findings += _rhythm(group, source, year)
    if source.lines and not group.by_hand:
        findings += _source(group, groups, source, zones)
    findings += _neighbours(group, groups, zones)
    if old:
        findings += _old(group, old, year)
    if source.is_scan and not group.by_hand:
        findings.append(Finding(DOUBT, "Aus einem Bild gelesen. Vergleichen Sie jedes Datum mit der Seite."))
    if FOREIGN in source.warnings and not group.by_hand:
        findings.append(
            Finding(DOUBT, "Nicht auf Deutsch, darum vielleicht unvollständig. Vergleichen Sie jeden Monat.")
        )
    if not group.by_hand:
        cited = [line for line in source.lines if line.number in group.lines]
        if any(line.mixed for line in cited):
            findings.append(
                Finding(
                    DOUBT, "Nicht sicher, was hier zusammengehört. Passen die Termine zur Abfallart, und sind es alle?"
                )
            )
        if SYMBOLS in source.warnings and not any(line.from_table for line in cited):
            findings.append(Finding(DOUBT, "Der Kalender arbeitet mit Symbolen, darum fehlen hier vielleicht Termine."))
    if source.year and source.year != year:
        findings.append(Finding(DOUBT, f"Das Dokument scheint vom Jahr {source.year} zu sein."))
    order = {STOP: 0, DOUBT: 1, INFO: 2}
    unique = {(f.level, f.text): f for f in findings}
    return sorted(unique.values(), key=lambda f: order[f.level])


def _calendar(group, year):
    days = group.days()
    if not days:
        return [Finding(STOP, "Es ist kein Sammeltag erfasst.")]
    moved_to = {iso(e["new"]) for e in group.exceptions if e["new"]}
    # The replacement for 1 January may lie in the old year
    outside = [d for d in days if d.year != year and not (d in moved_to and _close_to_year(d, year))]
    result = []
    if outside:
        result.append(Finding(DOUBT, f"Nicht im Jahr {year}: {listed(outside)}.", tuple(outside)))
    sundays = [d for d in days if d.weekday() == 6]
    if sundays:
        result.append(Finding(DOUBT, f"Sonntag: {listed(sundays)}.", tuple(sundays)))
    return result


def _close_to_year(day, year):
    return abs((day - iso(f"{year}-01-01")).days) <= 7 or abs((day - iso(f"{year}-12-31")).days) <= 7


def _exceptions(group):
    result = []
    regular = set(group.regular_days()) | {iso(day) for day in group.dates}
    seen = {}
    for exception in group.exceptions:
        original = iso(exception["original"]) if exception["original"] else None
        new = iso(exception["new"]) if exception["new"] else None
        if not original:
            result.append(Finding(STOP, f"Für welchen Tag ist der {day_text(new)} der Ersatz?", (new,)))
            continue
        if original not in regular:
            result.append(
                Finding(STOP, f"Der {day_text(original)} ist kein Sammeltag und kann nicht ausfallen.", (original,))
            )
        elif new and new in regular:
            result.append(
                Finding(
                    DOUBT, f"Am {day_text(new)}, dem Ersatz für {day_text(original)}, ist ohnehin Sammlung.", (new,)
                )
            )
        if exception.get("computed"):
            result.append(
                Finding(INFO, f"Der ausfallende Tag {day_text(original)} ist berechnet, gedruckt ist nur der Ersatz.")
            )
        if new and abs((new - original).days) > 8:
            result.append(Finding(DOUBT, f"Vom {day_text(original)} auf den {day_text(new)} ist es weit.", (new,)))
        if not holiday_near(original):
            result.append(
                Finding(DOUBT, f"Kein Feiertag um den {day_text(original)}, trotzdem fällt er aus.", (new or original,))
            )
        if new and new in seen:
            result.append(Finding(DOUBT, f"Der {day_text(new)} ersetzt zwei Tage.", (new,)))
        seen[new] = original
    return result


def _rhythm(group, source, year):
    """Weekly rhythm, single days and holidays must fit together."""
    result = []
    lines = [line for line in source.lines if line.number in group.lines]
    in_table = {day for line in lines if line.from_table for day in line.days()}
    against = [iso(e["original"]) for e in group.exceptions if e["original"] and iso(e["original"]) in in_table]
    if against:
        text = f"Laut Tabelle ist dann Sammlung, trotzdem soll sie ausfallen: {listed(against)}."
        result.append(Finding(DOUBT, text, tuple(against)))
    moved = group.moved()
    printed = {day for line in lines for day in line.days()}
    beside = [iso(day) for day in group.dates if in_table and iso(day) in printed and iso(day) not in in_table]
    if beside and len(in_table) >= 5:
        text = f"Steht nicht in der Tabelle, nur im Text daneben: {listed(beside)}."
        result.append(Finding(DOUBT, text, tuple(beside)))
    names = {**holidays(year)}
    regular = [day for day in group.days() if day in names and day not in printed]
    main = [day for day in regular if names[day] in MAIN]
    if main:
        text = ", ".join(f"{day_text(day)} ({names[day]})" for day in main)
        result.append(Finding(DOUBT, f"Sammlung an einem Feiertag: {text}.", tuple(main)))
    extra = [iso(day) for day in group.dates]
    if group.weekly and extra:
        by_week = {day.isocalendar()[:2]: day for day in group.regular_days() if day not in moved}
        twice = [day for day in extra if day.isocalendar()[:2] in by_week]
        if twice:
            result.append(
                Finding(DOUBT, f"Zwei Sammlungen in einer Woche: {listed(twice)}. Ist das ein Ersatz?", tuple(twice))
            )
    for i, rule in enumerate(group.weekly):
        days = set(weekly_days(rule))
        for other in group.weekly[i + 1 :]:
            together = any(line.names_both(rule["weekday"], other["weekday"]) for line in lines)
            if rule["weekday"] != other["weekday"] and together:
                continue  # "Dienstag und Freitag"
            if days and set(weekly_days(other)) and rule["from"] <= other["to"] and other["from"] <= rule["to"]:
                result.append(Finding(DOUBT, "Zwei wöchentliche Rhythmen gelten gleichzeitig."))
    result += _odd_days(extra if not group.weekly else [])
    months = {day.month for day in group.days() if day.year == year}
    empty = [MONTHS[month - 1] for month in range(1, 13) if month not in months]
    if not group.weekly and len(months) >= 8 and empty:
        result.append(Finding(DOUBT, f"Kein Termin im {' und '.join(empty)}. Fehlt da etwas?"))
    originals = [e["original"] for e in group.exceptions if e["original"]]
    if len(originals) != len(set(originals)):
        result.append(Finding(DOUBT, "Ein Tag hat zwei Ersatzdaten."))
    return result


def _odd_days(days):
    """Four Mondays and a Saturday: the Saturday probably belongs to something else, unless a holiday explains it."""
    if len(days) < 3:
        return []
    weekdays = [day.weekday() for day in days]
    usual = max(set(weekdays), key=weekdays.count)
    odd = [day for day in days if day.weekday() != usual]
    if len(days) >= 5 and len(odd) > len(days) / 2:
        # Also what it looks like when a table was read with the wrong months
        return [Finding(DOUBT, "Die Tage fallen auf ganz verschiedene Wochentage. Stimmen die Monate?")]
    if not odd or len(odd) > max(1, len(days) // 4):
        return []
    strange = [day for day in odd if not holiday_near(day)]
    result = []
    if strange:
        result.append(Finding(DOUBT, f"Nicht am üblichen {WEEKDAYS[usual]}: {listed(strange)}.", tuple(strange)))
    if len(strange) < len(odd):
        rest = [day for day in odd if day not in strange]
        text = f"Um einen Feiertag nicht am üblichen {WEEKDAYS[usual]}: {listed(rest)}."
        result.append(Finding(INFO, text, tuple(rest)))
    return result


def _source(group, groups, source, zones):
    """Every day must stand in a line about this waste type, and every day of such a line must be used."""
    result = []
    lines = [line for line in source.lines if line.number in group.lines]
    if not lines:
        return [Finding(DOUBT, "Der Eintrag nennt keine Quelle im Dokument.")]
    printed = {}
    for line in lines:
        for day, weekday in line.dates:
            printed.setdefault(iso(day), []).append((line, weekday))
    days = [iso(day) for day in group.dates]
    days += [iso(e["new"]) for e in group.exceptions if e["new"]]
    days += [iso(e["original"]) for e in group.exceptions if e["original"] and not e.get("computed")]
    missing = [day for day in days if day not in printed]
    elsewhere = {day for line in source.lines for day in line.days()}
    invented = [day for day in missing if day not in elsewhere]
    if invented:
        result.append(Finding(DOUBT, f"Steht nicht im Dokument: {listed(invented)}.", tuple(invented)))
    wrong_line = [day for day in missing if day in elsewhere]
    if wrong_line:
        result.append(Finding(DOUBT, f"Steht nicht in der Quellzeile: {listed(wrong_line)}.", tuple(wrong_line)))
    mismatch = [
        day for day in days if day in printed and all(w is not None and w != day.weekday() for _, w in printed[day])
    ]
    if mismatch:
        result.append(Finding(DOUBT, f"Im Dokument steht ein anderer Wochentag: {listed(mismatch)}.", tuple(mismatch)))
    for line in lines:
        if line.impossible:
            result.append(
                Finding(DOUBT, f"Im Dokument steht ein Datum, das es nicht gibt: {', '.join(line.impossible)}.")
            )
        if _PERIOD.search(line.text) and line.dates:
            result.append(
                Finding(DOUBT, "Im Dokument steht ein Zeitraum («22.–26.»). Erfasst sind nur Anfang und Ende.")
            )
    result += _other_lines(group, groups, source)
    result += _attribution(group, lines, printed, days, zones)
    result += _weekly_source(group, lines)
    numbers = set(group.lines)
    used = {day for other in groups if numbers & set(other.lines) for day in used_days(other)}
    own = used_days(group)
    almost_all = len([day for day in printed if day in own]) >= 0.8 * len(printed)
    left = {day for day in printed if day not in used or almost_all and day not in own}
    if left:
        result.append(Finding(DOUBT, f"In der Quellzeile stehen weitere Daten: {listed(left)}."))
    return result


def _other_lines(group, groups, source):
    """A line that begins with this waste type and has dates must not be left aside."""
    cited = {number for other in groups if other.type_id == group.type_id for number in other.lines}
    for line in source.lines:
        start = re.split(r": | \| | / ", line.text)[0]
        if line.number not in cited and line.dates and families(start) & families(group.type_name):
            return [Finding(DOUBT, f"Nicht verwendet ist die Zeile «{line.text[:80]} …».")]
        # "Hauskehricht | Sperrgut | Abfuhren am Donnerstag": both, although only one entry says so
        label = line.text.rpartition(" | ")[0]
        if line.number not in cited and mentions_zone(group.type_name, label[:300]) and line.weekdays(True):
            return [Finding(DOUBT, f"«{group.type_name}» steht auch in der Zeile «{line.text[-80:]}».")]
    return []


def _attribution(group, lines, printed, days, zones):
    result = []
    supporting = [line for line in lines if mentions(group.type_name, line.text) is not False]
    if group.type_id and not supporting:
        result.append(Finding(DOUBT, f"In der Quellzeile steht nichts von «{group.type_name}»."))
    elif group.type_id:
        foreign = [d for d in days if d in printed and not any(line in supporting for line, _ in printed[d])]
        if foreign:
            text = f"Diese Tage stehen in einer Zeile ohne «{group.type_name}»: {listed(foreign)}."
            result.append(Finding(DOUBT, text, tuple(foreign)))
    for line in lines:
        # "Häckseldienst | Die Christbäume werden am 12. Januar mitgenommen"
        sentence = line.text.partition(" | ")[2]
        others, own = families(sentence), families(group.type_name)
        if line.dates and not line.from_table and own and others and not own & others:
            result.append(Finding(DOUBT, "Neben dem Datum steht eine andere Abfallart. Gehört es dazu?"))
    named = {zone for zone in zones for line in lines if mentions_zone(zone, line.text)}
    if named and group.zone_name not in named:
        result.append(Finding(DOUBT, f"In der Quellzeile steht {' und '.join(sorted(named))}."))
    if group.zone_id and not named:
        result.append(Finding(DOUBT, f"In der Quellzeile steht nichts von «{group.zone_name}»."))
    return result


def _weekly_source(group, lines):
    if not group.weekly:
        # Is a weekly rhythm missing? "jeden Dienstag", or a weekday on which none of the printed days falls
        for line in lines:
            named = line.weekdays(without_dates=True)
            days = [day for day in line.days() if day in {iso(d) for d in group.dates}]
            if len(named) == 1 and len(days) >= 3 and sum(day.weekday() in named for day in days) < len(days) / 2:
                name = WEEKDAYS[next(iter(named))]
                return [Finding(DOUBT, f"In der Quellzeile steht {name}, die meisten Daten fallen auf andere Tage.")]
            if line.text.startswith(SHEET) or IRREGULAR.search(line.text) or len(named) != 1:
                continue
            if line.is_weekly() or line.dates and not any(day.weekday() in named for day in line.days()):
                return [Finding(DOUBT, "Die Quellzeile spricht von einer regelmässigen Sammlung.")]
        return []
    result = []
    for rule in group.weekly:
        name = WEEKDAYS[rule["weekday"]]
        naming = [line for line in lines if rule["weekday"] in line.weekdays()]
        if not naming:
            result.append(Finding(DOUBT, f"In der Quellzeile steht kein {name}."))
        elif not any(line.says_weekly(rule["weekday"]) for line in naming):
            result.append(Finding(DOUBT, f"Gilt das wirklich jeden {name}? Die Quellzeile sagt es nicht ausdrücklich."))
        span = [rule["from"], rule["to"]]
        year = int(rule["from"][:4])
        by_table = any(span in line.ranges for line in naming)
        whole = span == list(whole_year(year).values())
        if not by_table and not whole:
            text = f"Stimmt der Zeitraum vom {iso(span[0]):%d.%m.} bis {iso(span[1]):%d.%m.}?"
            result.append(Finding(DOUBT, f"{text} Er steht so nicht im Dokument."))
        if not by_table and any(IRREGULAR.search(line.text) for line in naming):
            result.append(Finding(DOUBT, "Vielleicht nicht jede Woche: Lesen Sie die Quellzeile."))
        ranges = [r for line in lines for r in line.ranges if r != list(whole_year(year).values())]
        if whole and ranges:
            result.append(Finding(DOUBT, "Im Dokument gilt der Rhythmus nur für einen Teil des Jahres."))
        printed = {day for line in lines for day in line.days() if day.weekday() == rule["weekday"]}
        inside = {day for day in weekly_days(rule) if day in printed}
        expected = len(list(weekly_days(rule)))
        # Three printed Wednesdays in a year of Wednesdays: a list, not a rhythm
        moved = set(group.moved())
        in_table = {day for line in lines if line.from_table for day in line.days()}
        if (len(inside - moved) >= 3 or inside & in_table) and len(inside) < expected - len(moved):
            text = f"Jede Woche wären es {expected} Tage, im Dokument stehen {len(inside)} einzelne."
            result.append(Finding(DOUBT, text))
    return result


def _neighbours(group, groups, zones):
    """The same waste type in the other groups."""
    result = []
    same = [g for g in groups if g is not group and g.type_id and g.type_id == group.type_id]
    if group.zone_name and any(not g.zone_name for g in same) or not group.zone_name and any(g.zone_name for g in same):
        result.append(
            Finding(DOUBT, "Diese Abfallart ist für die ganze Gemeinde und zusätzlich für eine Zone erfasst.")
        )
    if group.zone_id and not any(not g.zone_name for g in same):
        missing = [z for z in zones if z != group.zone_name and z not in {g.zone_name for g in same}]
        if missing:
            result.append(Finding(DOUBT, f"Für {' und '.join(missing)} fehlt diese Abfallart."))
    return result


def _old(group, old, year):
    """Compared with what is on the website."""
    result = []
    new, before = len(group.days()), len(old.days)
    months = {day.month for day in old.days}
    if before and len(months) >= 11 or before and old.year == year:
        if abs(new - before) >= max(2, before * 0.1):
            result.append(Finding(DOUBT, f"Bisher {before} Sammlungen im Jahr, neu {new}."))
    elif before:
        result.append(Finding(INFO, "Der bisherige Kalender deckt nicht das ganze Jahr ab, die Anzahl sagt wenig."))
    return result


def same_rhythm(before, after):
    """Do two years have the same number of collections on the same weekdays?

    A weekday comes 52 or 53 times a year, so a weekly or fortnightly collection may differ by one day per weekday,
    and only that. With fewer than 24 days in the year (twice a month) every single one has to be there.
    A day that a holiday has moved counts for its usual weekday, because holidays move from year to year.
    """
    old, new = _by_weekday(before), _by_weekday(after)
    if not old or set(old) != set(new):
        return False
    few = min(len(before), len(after)) < 24
    return all(abs(old[weekday] - new[weekday]) <= (0 if few else 1) for weekday in old)


def _by_weekday(days):
    usual = {day.weekday() for day in days if not holiday_near(day)} or {day.weekday() for day in days}
    return Counter(min(usual, key=lambda w: min((w - day.weekday()) % 7, (day.weekday() - w) % 7)) for day in days)


def used_days(group):
    days = {iso(day) for day in group.dates} | set(group.regular_days())
    for exception in group.exceptions:
        days |= {iso(exception[key]) for key in ("original", "new") if exception[key]}
    return days


def unaccounted(groups, source):
    """Days in the document that no entry uses: [(line, [days])]."""
    used = {}
    for group in groups:
        for number in group.lines:
            used.setdefault(number, set()).update(used_days(group))
    everywhere = {day for days in used.values() for day in days}
    result = []
    for line in source.lines:
        # A day counts for its own line only. The same day of another collection does not cover it.
        covered = used.get(line.number, set())
        days = [day for day in sorted(line.days()) if day not in covered]
        if any(g.by_hand for g in groups):
            days = [day for day in days if day not in everywhere]
        if days:
            result.append((line, days))
    return result


def unused_rhythms(groups, source, type_names):
    """Lines about a known collection with a weekday that no entry uses."""
    cited = {number for group in groups for number in group.lines}
    known = set().union(*(families(name) for name in type_names)) if type_names else set()
    covered = {(family, rule["weekday"]) for g in groups for rule in g.weekly for family in families(g.type_name)}
    # In a calendar sheet the days are there, only without a rule
    covered |= {(family, iso(d).weekday()) for g in groups for d in g.dates for family in families(g.type_name)}
    result = []
    for line in source.lines:
        named = families(line.text) & known
        if line.number in cited or line.dates or not named or not line.weekdays():
            continue
        if all((family, weekday) in covered for family in named for weekday in line.weekdays()):
            continue
        result.append(line)
    return result


def absent_types(groups, type_names):
    """Collected waste types without any entry."""
    return [name for name in type_names if not any(g.type_name == name for g in groups)]


def is_doubtful(findings):
    return any(f.level in (STOP, DOUBT) for f in findings)
