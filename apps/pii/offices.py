"""Tells people in office from private people by what stands around the name: the function, the kind of table or list.

A private person taken for an official is the worse mistake: it weakens the warning. So every rule here needs a word
that names a function, and none applies where the same line or table speaks of applicants, birth years or homes.
"""

import re
from bisect import bisect_left

COUNCIL = (
    r"(?:Gemeinde|Stadt|Kirchgemeinde|Kirchen|Schul|Kantons|Regierungs|National|Stände|Gross|Einwohner|Bundes|Land|"
    r"Amts|Bezirks|Ober)"
)
ROLE = (
    rf"(?:(?:Vize|Alt-?|Stv\. )?{COUNCIL}?-?(?:[Rr]at|[Rr]ätin)"
    r"|(?:Vize|Alt-?|Stv\. )?(?:[A-ZÄÖÜ][a-zäöü]{1,25}-?)?(?:[Aa]mmann|[Pp]räsident|[Ss]chreiber|[Vv]orsteher|"
    r"[Vv]erwalter|[Ll]eiter|[Kk]ommandant|[Rr]ichter|[Pp]fleger|[Ss]ekretär|[Bb]eamt|[Ff]örster|[Cc]hef|[Ii]nspektor|"
    r"[Pp]farrer|[Dd]iakon|[Aa]nwalt|[Nn]otar|[Rr]ektor|[Dd]irektor|[Ww]eibel|[Kk]anzler)(?:in|er|en|e)?"
    r"|(?:Haus|Schulhaus|Forst|Strassen|Material|Platz|Geräte|Bade?)wart(?:in)?"
    r"|(?:Brunnen|Bürger|Werk|Kloster)meister(?:in)?"
    r"|Bauvorstand|(?:Amts|Berufs)?(?:[Bb]eistand|[Bb]eiständin)|Vorständin|Wildhüter(?:in)?|Sigrist(?:in)?"
    r"|(?:Zug|Geschäfts|Betriebs|Protokoll)führer(?:in)?|Fourier(?:in)?"
    r"|Vizeammann|Vorsitz|Stadträtin|Präsidium|Stellvertret(?:er|erin)|Co-Leit(?:er|erin|ung)|Leitung"
    r"|Aktuar(?:in|iat)?|Kassier(?:in)?|Major|Hauptmann|Oberleutnant|Sachbearbeit(?:er|erin|ung)"
    r"|Fachspezialist(?:in)?|Referent(?:in)?|Motion|Postulat|Interpellation|Protokoll(?:führung)?)"
)
# Professions and ranks count only directly before the name. After it, they often describe a private person.
PROFESSION = (
    r"(?:(?:[A-ZÄÖÜ][a-zäöü]{1,25})?(?:[Ll]ehrer|[Bb]erater|[Ss]ozialarbeiter|[Aa]rchitekt|[Pp]laner|[Bb]ildner|"
    r"[Tt]herapeut|[Ss]eelsorger|[Mm]usiker|[Kk]atechet|[Pp]sycholog|[Ll]ogopäd)(?:in|e)?|"
    r"(?:[A-ZÄÖÜ][a-zäöü]{1,25})?[Ll]ehrperson|Pfrn?\.|Hptm\.?|Oblt\.?|Lt\.?|Wm\.?|Kpl\.?|Four\.?|Dr\. (?:med|iur)\.)"
)
PARTY = r"(?:SP|SVP|FDP|EVP|GLP|EDU|BDP|CVP|GPS|glp|Grüne|GRÜNE|Die Mitte|Mitte|Die Grünen|Grünliberale)"
# A part of the administration: "Gemeindekanzlei", "Bausekretariat", "Einwohnerdienste".
UNIT = (
    r"(?:(?:[A-ZÄÖÜ][a-zäöü]{2,25})?(?:[Kk]anzlei|[Vv]erwaltung|[Ss]ekretariat|[Pp]olizei|[Dd]ienste|[a-zäöü]amt|"
    r"[Kk]ommission)|Werkhof|Abteilung|Ressort)"
)
TITLE = r"(?:(?:Frau|Herrn?|Dr\.|Prof\.|lic\. iur\.|iur\.|Major|Hauptmann|Hptm|Oblt|Lt)[ \n]+)*"
# "Gemeinderat" is also the council as a whole, so words in between do not count for it.
BEFORE = re.compile(
    rf"(?:\b(?:{ROLE}|{PROFESSION}),?[ \n]+{TITLE}"
    rf"|\b{ROLE}(?:[ ]+[A-ZÄÖÜ][\w/-]+){{0,2}}(?:[ ]\([^()\n]{{1,30}}\))?"
    rf"(?:[ ]*:[ \n]*|[ ]{{2,}}|[ \n]+(?:heisst|ist)[ \n]+)(?:(?:Frau|Herrn?)[ ]+)?"
    rf"|\b(?:[Aa]ls|[Zz]um|[Zz]ur)[ \n](?:neue[nr]?[ \n])?{ROLE}[ \n](?:wird|wurde|ist|amtet)[ \n]{TITLE}"
    rf"|\b(?:Leitung|Vorsitz|Präsidium|Nachfolge)[ \n]von[ \n]{TITLE}"
    rf"|\b{UNIT}(?:[ ][A-ZÄÖÜ][\w-]+)?[ ]?[,(][ ]?"
    r"|\b(?:Sachbearbeitung|Visum|Prot\.|Protokoll|Moderation|z\. ?Hd\.|(?:Geprüft|Bewilligt|Freigegeben)[ ]durch)"
    rf"(?:[ ]von)?:?[ ]+{TITLE})$"
)
AFTER = re.compile(
    rf"(?:[ \n]{{0,20}},[ \n]{{0,20}}(?:(?:neue|neuer|bisherige|bisheriger|unsere|unser)[ ])?|"
    r"[ \n]{1,20}\(|[ ]{2,40}|[ ]{0,20}\n[ ]{0,20})"
    rf"(?:{ROLE}|{PARTY}\b)|[ \n]{{0,20}}[(,/][ ]{{0,20}}(?:\w{{1,40}}[ ])?{PARTY}\b"
    rf"|[ ]?[,(][ ]?{UNIT}\b"
    # Taking over or leaving an office
    r"|[ \n]die[ \n](?:Leitung|Geschäftsleitung|Amtsführung)\b"
    r"|,[ \n](?:der|die)[ \n][^.\n]{0,60}(?:Ruhestand|Pension|Amtsjahr|Amtszeit|Ressort)"
    rf"|[^.;:|\t]{{0,40}}[ \n](?:als|zur|zum)[ \n](?:neue[nr]?[ \n])?{ROLE}\b"
)
PRIVATE = re.compile(
    r"(?i:gesuchst|bauherr|einsprech|einsprache von|wohnhaft|wohnort|wohnsitz|wohnadresse|"
    r"privat|geboren|geburt|jahrgang|"
    r"verst[oa]rben|jubilar|\bhalter|eigentümer|klient|erblasser|\berben|nachbar|einbürger|lehrbetrieb|rangliste|"
    r"gratul)|\bgeb\.|\bJg\b"
)
ATTENDANCE = re.compile(r"(?m)^[ \t•–-]*(?:Anwesend|Anw\.|Entschuldigt|Entsch\.|Abwesend|Vorsitz)[^:\n]{0,30}:[^\n]*")
ELECTED = re.compile(r"\bGewählt (?:sind|ist|wurden?)[^\n]{0,60}:[ ]*\n(?:[^\n]+\n?)+")
HEADER = re.compile(
    r"\b(?:Ressort|Funktion|Amt|Grad|Charge|Vorsteh|Stellvertretung|Departement|Abteilung|Pikett)|\bStv\b"
)
CELLS = re.compile(r"\t|\||[ ]{2,}")
ITEM = re.compile(r"[ \t]*(?:[•*–-]|\d{1,2}[.)])[ \t]")
# Short entries of a list, no sentences: minutes also use bullets.
ENTRY = re.compile(rf"(?={ITEM.pattern})[^\n]{{3,60}}$")
OFFICE_MAIL = re.compile(
    r"[^@]{0,90}?(?<![\w.+-])(?P<box>(?:info|kanzlei|gemeinde|verwaltung|bau|schul|sekretariat|sozial|"
    r"finanz|steuer|werkhof|feuerwehr|forst|umwelt|personal|einwohner|zivilstand|pfarr|praesid|praxis|liegenschaft)"
    r"[\w-]*)@"
)


def soften(text):
    """Text in capitals or in small letters only, written the usual way. The length stays the same."""
    if text.islower():
        changed = re.sub(r"[^\W\d_]+", lambda m: m.group()[0].upper() + m.group()[1:], text)
    else:
        changed = re.sub(r"[^\W\d_]{4,}", lambda m: m.group().capitalize() if m.group().isupper() else m.group(), text)
    return changed if len(changed) == len(text) else text


def within(spans, start, end):
    """Those of the sorted `spans` that lie between two positions."""
    first = last = bisect_left(spans, (start, start))
    while last < len(spans) and spans[last][1] <= end:
        last += 1
    return spans[first:last]


def _inside(areas, start, end):
    """Whether one of the sorted `areas` holds the passage. Returns where it begins, or None."""
    index = bisect_left(areas, (start + 1,)) - 1
    return areas[index][0] if index >= 0 and end <= areas[index][1] else None


def touching(spans, start, end):
    """Whether one of the sorted `spans`, which do not overlap, shares a letter with the passage."""
    index = bisect_left(spans, (end,)) - 1
    return index >= 0 and spans[index][1] > start


def _lines(text):
    start = 0
    for line in text.split("\n"):
        yield start, line
        start += len(line) + 1


def _blocks(text, belongs):
    """Lines next to each other for which `belongs` is true."""
    block = []
    for start, line in _lines(text):
        if belongs(line):
            block.append((start, line))
        elif block:
            yield block
            block = []
    if block:
        yield block


def blocks(text):
    """Tables and lists. Lines without cells or bullets stand between them."""
    yield from _blocks(text, lambda line: bool(ITEM.match(line) or re.search(r"[\t|]", line)))


def _tables(text):
    for block in _blocks(text, lambda line: bool(CELLS.search(line.strip()))):
        header = block[0][1]
        if len(block) > 1 and HEADER.search(header) and not PRIVATE.search(header):
            yield block[0][0], block[-1][0] + len(block[-1][1])


def _signatures(text, people):
    """Names side by side, with their functions in the line above or below."""
    lines = [(start, line) for start, line in _lines(text) if line.strip()]
    for number, (start, line) in enumerate(lines):
        inside = within(people, start, start + len(line))
        if len(inside) < 2 or sum(e - s for s, e in inside) < len(re.sub(r"\s", "", line)):
            continue
        around = [lines[i][1] for i in (number - 1, number + 1) if 0 <= i < len(lines)]
        if any(len(re.findall(rf"\b{ROLE}", soften(other))) >= len(inside) for other in around):
            yield start, start + len(line)


def find(text, people):
    """Those of `people` (positions) who are named because of their office."""
    people = sorted(people)
    kinds = [list(_tables(text)), list(_signatures(text, people))]
    kinds.append([m.span() for m in ELECTED.finditer(text) if not PRIVATE.search(m.group())])
    attendance = [m.span() for m in ATTENDANCE.finditer(text)]
    result = set()
    for start, end in people:
        before = soften(text[max(0, start - 70) : start])
        after = soften(text[end : end + 110])
        if BEFORE.search(before) or AFTER.match(after) or any(_inside(k, start, end) is not None for k in kinds):
            result.add((start, end))
            continue
        line = _inside(attendance, start, end)
        if line is not None and not PRIVATE.search(text[max(line, start - 30) : start]):
            result.add((start, end))
        else:
            mail = OFFICE_MAIL.match(text[end : end + 160])
            line = text.rfind("\n", 0, start) + 1
            if mail and not PRIVATE.search(text[line : end + mail.end()]):
                result.add((start, end))
    for block in _blocks(text, lambda line: bool(ENTRY.match(line))):
        start, end = block[0][0], block[-1][0] + len(block[-1][1])
        inside = within(people, start, end)
        if inside and 3 * len(result.intersection(inside)) >= len(inside) and not PRIVATE.search(text[start:end]):
            result.update(p for p in inside if ITEM.match(text, text.rfind("\n", 0, p[0]) + 1).end() == p[0])
    return result
