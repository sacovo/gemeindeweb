"""Finds personal data in German municipal texts with patterns and lists of names. Plain Python, no model.

Names come from the statistics of the Federal Statistical Office: first names and surnames that at least
ten residents of Switzerland share (see data/README.txt).
"""

import re
import unicodedata
from dataclasses import dataclass, replace
from datetime import date
from functools import cache
from pathlib import Path

from . import offices
from .offices import ROLE

DATA = Path(__file__).parent / "data"

NAME, OFFICIAL, BIRTH, ADDRESS = "name", "official", "birth", "address"
PHONE, EMAIL, IBAN, AHV, PLATE = "phone", "email", "iban", "ahv", "plate"


@dataclass(frozen=True, slots=True)
class Finding:
    category: str
    start: int
    end: int


@cache
def names(kind):
    return frozenset((DATA / f"{kind}.txt").read_text(encoding="utf-8").split("\n"))


# --- Text as PDF files deliver it -------------------------------------------------------------------------------


class Text:
    """The text with words joined that a line break has split, and the way back to the original positions."""

    def __init__(self, original):
        out, places, i, n = [], [], 0, len(original)
        while i < n:
            char = original[i]
            if char == "­":
                i += 1
                continue
            if char in "-‐" and i and original[i - 1].isalpha():
                after = re.compile(r"[ \t]*\r?\n[ \t]*(?=[^\W\d_])").match(original, i + 1)
                if after:
                    if not original[after.end()].islower():
                        out.append("-")
                        places.append(i)
                    i = after.end()
                    continue
            j = i + 1
            while j < n and unicodedata.combining(original[j]):
                j += 1
            if j > i + 1:
                char = unicodedata.normalize("NFC", original[i:j])
            elif char in "    ":
                char = " "
            out.append(char)
            places.extend([i] * len(char))
            i = j
        self.text = "".join(out)
        self.places = [*places, n]

    def original(self, start, end):
        return self.places[start], self.places[end - 1] + 1 if end > start else self.places[start]


# --- Words that look like names and are none --------------------------------------------------------------------

STREET = (
    r"(?:strasse|straße|str\.|weg|gasse|gässli|platz|allee|rain|halde|matte?n?|ring|promenade|steig|graben|quai|"
    r"acker|hof|feld|grund|moos|ufer|park|zelg|wies|garten|brücke|höhe|berg|brunnen|steg)"
)
NOT_A_NAME = frozenset(
    """
    ab aber alle allen aller als also alt alte alten alter altes am an andere auch auf aus bei beim bis da dabei danach
    dann das dem den der des die dies diese dieser dieses doch dort du durch ein eine einem einen einer eines er es etwa
    für ganz gegen gut hat hier ihr ihre ihren im in ist ja je jede jeder jedes jetzt kein keine man mehr mein mit nach
    neu neue neuen neuer neues nicht noch nun nur ob oder ohne per pro seit sich sie sind so über um und uns unser
    unsere unter viele vom von vor war was weil weitere wenn wer wie wir wo zu zum zur zwei drei vier ende
    januar februar märz april mai juni juli august september oktober november dezember montag dienstag mittwoch
    donnerstag freitag samstag sonntag frühling sommer herbst winter ostern pfingsten weihnachten karfreitag
    frau herr herrn familie eheleute ehepaar name vorname nachname adresse strasse ort telefon mobile mail email datum
    jahrgang geburtsdatum nationalität beruf nummer seite stand liste zimmer klasse gruppe tor bus zone halle saal haus
    schule schulhaus kirche kapelle gemeinde gemeinderat stadt kanton bund kreis region dorf quartier markt post bahnhof
    platz weg gasse garten wald wiese berg tal see bach bad park hof feld grund graben linde stern sternen krone löwen
    verein turnverein kurs kinder jugend senioren eltern mutter vater tochter sohn bruder schwester gäste team chor
    musik konzert theater film buch spiel fest feier umzug lager reise ausflug lesung vortrag besuch projekt bau umbau
    neubau anbau ersatz abbruch sanierung bauherr bauherrschaft gesuch gesuchsteller gesuchstellerin parzelle lage
    vorhaben objekt auflage frist protokoll traktandum traktanden antrag beschluss kredit budget rechnung steuern
    kosten preis franken betrag konto löhne wahl abstimmung stimmen ja nein kontakt auskunft anmeldung info mitteilung
    hinweis dank bitte achtung schweiz europa san santa sankt saint val villa hotel café bar kiosk laden wasser strom
    gas holz papier glas metall karton abfall kehricht grüngut sturm nebel sonne regen schnee eis hund katze kunst
    kultur sport natur umwelt energie verkehr polizei feuerwehr spital heim amt werk werkhof bank meister lehrling
    leiter leiterin chef mitglied präsident präsidentin aktuar kassier pfarrer sekretariat dienst dienste
    schulstrasse portugal italien spanien serbien kosovo polen türkei kroatien eritrea syrien vietnam nigeria deutsch
    sri lanka rom paris wien berlin zürich bern basel luzern aarau genf lausanne chur zug bremgarten baden brugg olten
    thun biel männlich weiblich ledig verheiratet geschieden verwitwet geboren gestorben tel fax nr art abs zgb or
    web die mitte kandidat fraktion kommission stiftung genossenschaft gesellschaft geschäft firma restaurant
    bäckerei garage himmelfahrt fronleichnam allerheiligen
    """.split()  # noqa: SIM905
)
# As a first name these are usually something else: a month, a saint in a place name, a Swiss word.
WEAK_FIRST = frozenset("august april mai juni san santa may della la le val per mark wald alma stern china".split())
NOUN_ENDING = re.compile(
    r"(?:ung|ungen|keit|heit|schaft|schaften|tion|tionen|ismus|amt|haus|häuser|zentrum|verwaltung|kommission|dienst|"
    r"dienste|verein|strasse|straße|platz|weg|gasse|schule|halle|anlage|plan|gesuch|gesuche|termin|abend|zeit|"
    r"zeiten|gebäude|gebiet|arbeit|arbeiten|geld|kosten|gemeinde|rat|rätin|räte|leitung|leiter|leiterin|"
    r"woche|wochen|jahr|monat|ferien|karte|markt|verkehr|stelle|wohnung|formular|beitrag)$"
)
COMPANY = re.compile(
    r"\s{0,20}(?:[&+]\s{0,20}(?:Co\b|Partner|Söhne|Sohn|Cie)|und\s{1,20}(?:Söhne|Partner)\b|"
    r"(?:\w{1,40}\s{1,20}){0,2}?(?:AG|GmbH|KG|SA|Sàrl|Ltd|KlG|Stiftung|Holding)\b)"
)
THING_BEFORE = re.compile(
    r"(?:\b(?:Haus|Villa|Kirche|Pfarrkirche|Kapelle|Kloster|Schulhaus\w*|Schulhauses|Restaurant|Gasthof|Hotel|"
    r"Café|Bäckerei|Garage|Metzgerei|Aula|Sturm|Pfadi|Schloss|Burg|Heim|Alterszentrum|Stiftung|Bistro|Bar|Carrosserie|Velo|"
    r"Fonds|Preis|Platz|Zentrum|Firma|Pfarrei)|\bSt\.|\bSankt|\bSan|\bSanta|\bSte?\b)"
    r"[ \n]+(?:(?:Peter|Paul|Maria|Anna) und )?$"
)
STREET_AFTER = re.compile(r"[- ]?(?:Strasse|Straße|Weg|Platz|Gasse|Allee|Park|Brücke|Haus|Halle|Preis|Stiftung)\b")

# --- Patterns ---------------------------------------------------------------------------------------------------

UP = "A-ZÀ-ÖØ-ÞĀĂĄĆĈĊČĎĐĒĔĖĘĚĜĞĠĢĤĦĨĪĬĮİĴĶĹĻĽĿŁŃŅŇŌŎŐŒŔŖŘŚŜŞŠŢŤŦŨŪŬŮŰŲŴŶŸŹŻŽȘȚ"
WORD = re.compile(r"[^\W\d_]+(?:['’][^\W\d_]+)*(?:-[^\W\d_]+(?:['’][^\W\d_]+)*)*")
PARTICLE = frozenset("da das de del della dos di du el la le lo van von vom zu zur ter den der ben bin al".split())
SALUTATION = re.compile(
    rf"\b(?:Frau|Herrn?|Familien?|Fam\.|Eheleuten?|Ehepaar|Geschwister|Erbengemeinschaft|Witwe)[ \n]+"
    rf"(?:(?:Dr\.|Prof\.)[ ]+)?"
    rf"((?:[{UP}]\.[ ]?){{0,2}}"
    rf"(?:(?:von|van|de|da|di|del|dos|D[aeio]s?|Della?)[ ](?:la[ ]|der[ ])?)?[{UP}][\w'’-]{{1,40}})"
)
LABELLED = re.compile(
    rf"\b(?:Name|Vorname|Nachname|Halter(?:in)?|Mieter(?:in)?|Eigentümer(?:in)?|Gesuchsteller(?:in)?|Bauherr(?:in)?|"
    rf"Mietpartei|Dossier|Klient(?:in)?|Patient(?:in)?|Erblasser(?:in)?):?[ ]+((?:[{UP}]\.[ ]?)?[{UP}][\w'’-]{{2,}})"
)
MONTH = r"(?:Januar|Februar|März|April|Mai|Juni|Juli|August|September|Oktober|November|Dezember)"
YEAR = r"(?:19[0-9]\d|20[0-2]\d)"
DATE = rf"(?:\d{{1,2}}\.[ ]?\d{{1,2}}\.[ ]?(?:{YEAR}|\d\d\b)|\d{{1,2}}\.[ ]?{MONTH}[ ]{YEAR})"
BORN = re.compile(
    rf"(?:\bgeb(?:oren(?:en?|er)?|\.)?(?:[ ]+am)?|\b(?i:geburtsdatum|geburtstag|jahrgang|jg\.?)|\*)[ ]*[:|]?[ \n]*"
    rf"({DATE}|{YEAR})\b"
)
YEAR_AFTER = re.compile(rf"[ \n]{{0,40}}[,;(/]?[ \n]{{0,20}}(?:weiblich|männlich|w|m)?,?[ \n]{{0,20}}({DATE}|{YEAR})\b")
# A column with years of birth: the year stands in a cell of its own after the name.
YEAR_COLUMN = re.compile(r"(?i)(?:\t|\|)[ ]*(?:jahrgang|jg\.?|geb[^\t|\n]{0,12}|geburtsdatum)\b")
YEAR_CELL = re.compile(rf"[ ]*[\t|][ ]*({DATE}|{YEAR})[ ]*(?=[\t|\n]|$)")
DATE_BEFORE = re.compile(rf"({DATE})[ ]{{1,12}}$")
AGE = re.compile(r"\b\d{1,3}-?[Jj]ährige[rnm]?\b")
STREET_ADDRESS = re.compile(
    rf"(?<![\w.'’-])(?:(?:Am|Im|In der|Zum|Zur|Alte|Obere[rs]?|Untere[rs]?|Hintere[rs]?|Mittlere[rs]?|"
    rf"Neue|Kleine|Grosse)[ ])?"
    rf"[{UP}][\w.'’-]{{0,40}}[^\W\d_][.]?(?:[ ](?:Strasse|Weg|Platz|Gasse|Rain))?,?[ ]+\d{{1,3}}[ ]?[a-h]?\b"
    rf"(?![.:]\d|[ ]?%|\.[ ]?(?:{MONTH}|[a-zäöü]))"
    rf"(?:,?[ \n]+(?:CH-)?[1-9]\d{{3}}[ \n]+[{UP}][\w-]+)?"
)
# With postcode and place it is an address, whatever the street is called.
FULL_ADDRESS = re.compile(
    rf"(?<![\w.'’-])(?:[{UP}][\w.'’-]{{1,30}}[ ]){{0,2}}[{UP}][\w.'’-]{{1,40}}[ ]\d{{1,3}}[ ]?[a-h]?,"
    rf"[ \n](?:CH-)?[1-9]\d{{3}}[ \n][{UP}][\w-]+"
)
SMALL_ADDRESS = re.compile(
    rf"\b[a-zäöü-]{{2,30}}{STREET}[ ]?\d{{1,3}}[a-h]?\b(?!\.\d)(?:,[ ]?(?:\d{{4}}[ ])?[a-zäöü]{{3,30}})?"
)
PHONE_NUMBER = re.compile(
    r"(?<!\d)(?<!\d\.)(?:(?:\+|00)41[ ]?(?:\(0\)[ ]?)?|0)"
    r"([1-9]\d)[ /.-]?\d{3}[ .-]?\d\d[ .-]?\d\d(?!\d)"
)
EMAIL_ADDRESS = re.compile(r"(?<![\w.+-])[\w.+-]{1,64}@[\w-]{1,63}(?:\.[\w-]{1,63}){1,5}")
PRIVATE_MAIL = re.compile(
    r"@(?:gmail|googlemail|gmx|bluewin|sunrise|hispeed|hotmail|outlook|icloud|yahoo|proton|protonmail|swissonline)\."
)
POST_ACCOUNT = re.compile(r"(?<![\d-])[1-9]\d-\d{3,6}-\d(?![\d-])")
ON_CALL = re.compile(r"(?i)amt\b|dienst|pikett|verwaltung|werkhof")
IBAN_NUMBER = re.compile(r"\b(?:CH|LI)\d\d(?:[ ]?[0-9A-Z]{4}){4}[ ]?[0-9A-Z]\b")
AHV_NUMBER = re.compile(r"\b756[. ]?\d{4}[. ]?\d{4}[. ]?\d\d\b")
PLATE_NUMBER = re.compile(
    r"\b(?:AG|AI|AR|BE|BL|BS|FR|GE|GL|GR|JU|LU|NE|NW|OW|SG|SH|SO|SZ|TG|TI|UR|VD|VS|ZG|ZH)[ -]?"
    r"(?:\d{1,3}['’ ]\d{3}|\d{2,6})\b"
)
CAR = re.compile(r"[Kk]ontrollschild|[Kk]ennzeichen|Nummernschild|Autonummer|Fahrzeug|Halter|\bPW\b|Personenwagen")
ORGANISATION = re.compile(r"[Gg]emeinde|Verein|verein|Stiftung|\bAG\b|GmbH|Finanzverwaltung|Genossenschaft|Verband")


def _digits(value):
    return re.sub(r"\D", "", value)


def valid_ahv(value):
    digits = [int(d) for d in _digits(value)]
    return len(digits) == 13 and sum(d * (3 if i % 2 else 1) for i, d in enumerate(digits)) % 10 == 0


def valid_iban(value):
    value = value.replace(" ", "")
    return int("".join(str(int(c, 36)) for c in value[4:] + value[:4])) % 97 == 1


# --- Names ------------------------------------------------------------------------------------------------------


@dataclass(slots=True)
class Token:
    text: str
    start: int
    end: int

    @property
    def plain(self):
        if len(self.text) > 1 and self.text.isupper():
            return "-".join(part.capitalize() for part in self.text.split("-"))
        return self.text


def _ordinary(word):
    low = word.lower()
    return low in NOT_A_NAME or bool(NOUN_ENDING.search(low))


def _plain_letters(word):
    """The statistics write some foreign names without their accents."""
    word = word.translate(str.maketrans("ıđłøĐŁØ", "idloDLO"))
    return "".join(c for c in unicodedata.normalize("NFD", word) if not unicodedata.combining(c))


def _listed(word, kind):
    return word in names(kind) or _plain_letters(word) in names(kind)


@cache
def _first(word):
    if word.lower() in NOT_A_NAME or word.lower() in WEAK_FIRST:
        return False
    return _listed(word, "first") or ("-" in word and all(_listed(part, "first") for part in word.split("-")))


@cache
def _last(word):
    if _ordinary(word) or (len(word) > 11 and re.fullmatch(ROLE, word)):
        return False
    parts = word.split("-")
    return _listed(word, "last") or (len(parts) > 1 and any(_listed(p, "last") and not _ordinary(p) for p in parts))


def _runs(text):
    """Capitalised words that follow each other, with particles such as "von" between them."""
    run = []
    for match in WORD.finditer(text):
        token = Token(match.group(), match.start(), match.end())
        gap = text[run[-1].end : token.start] if run else ""
        joined = bool(run) and (re.fullmatch(r"[ ]{1,20}|[ ]?\n[ ]?|,[ \n]|\.[ ]", gap) is not None)
        if joined and gap.startswith(".") and len(run[-1].text) > 1:
            joined = False
        is_name_like = token.text[0].isupper() or token.text in PARTICLE
        if run and (not joined or not is_name_like):
            yield run
            run = []
        if is_name_like and (run or token.text[0].isupper() or token.text in {"von", "de", "da", "van"}):
            run.append(token)
    if run:
        yield run


def _names_in(run, text):
    """First name and surname next to each other, in either order."""
    i = 0
    while i < len(run):
        j, first, last = i, False, False
        while j < len(run):
            token = run[j]
            comma = j > i and "," in text[run[j - 1].end : token.start]
            word = token.plain
            small = token.text in PARTICLE
            initial = len(token.text) == 1 and text[token.end : token.end + 1] == "."
            is_first, is_last = _first(word), _last(word)
            if small and j + 1 < len(run) and (_last(run[j + 1].plain) or _first(run[j + 1].plain)):
                j += 1
                continue
            if not (is_first or is_last or (initial and first)):
                break
            if comma and (first or not is_first or not last):
                break
            if j - i >= 5:
                break
            # A word that is both (Peter, Simon) completes whatever is missing.
            if is_first and not first:
                first = True
            elif is_last:
                last = True
            j += 1
        if first and last:
            yield run[i].start, run[j - 1].end
            i = j
        else:
            i += 1


def _unknown_surnames(run, text):
    """A common first name with a word that is on no list. Rare surnames are often foreign ones."""
    for one, two in zip(run, run[1:], strict=False):
        if re.search(r"[,\n]", text[one.end : two.start]) or not _first(one.plain):
            continue
        word = two.plain
        if two.text in PARTICLE or len(word) < 3 or _ordinary(word) or _first(word) or _last(word):
            continue
        if STREET_AFTER.match(text, two.end) or re.search(STREET + "$", word.lower()):
            continue
        yield one.start, two.end


PERSONAL_LIST = re.compile(r"[Ee]inbürger|[Bb]ürgerrecht|[Ss]taatsangehörig|[Jj]ahrgang|[Gg]eburt|\bgeb\.")
DATED_ENTRY = re.compile(
    rf"(?<![\w'’-])([{UP}][\w'’-]{{1,40}}(?:,?[ ]{{1,20}}[{UP}][\w'’-]{{1,40}}){{1,3}})"
    rf"(?:[ ]{{0,20}},[ ]{{0,20}}|[ ]{{1,20}})(?:{DATE}|{YEAR})\b"
)


KINSHIP = re.compile(
    rf"\b(?:Kind(?:er|ern)?|Sohn|Tochter|Söhne|Töchter|Bruder|Schwester|Ehefrau|Ehemann|"
    rf"[Ss]eine Frau|[Ii]hr(?:em)? Mann|"
    rf"[Mm]utter|[Vv]ater|Enkel(?:in)?)(?:[ \n](?:der|des|von))?[ \n]([{UP}][\w-]{{2,30}})(?![\w-])"
)
BORN_AS = re.compile(rf"\bgeborene[rn]?[ \n]([{UP}][\w'’-]{{2,40}})(?=[ ]*[,;.)\n])")
CONCERNS = re.compile(
    rf"\b(?:[Ee]insprache|[Aa]ntrag|[Gg]esuch|[Rr]ekurs|[Bb]eschwerde|[Aa]nfrage)[ \n](?:von[ \n])?"
    rf"([{UP}][\w'’-]{{2,40}})(?![\w-])"
)
# "Keller, Anna" as an entry of its own, not in the middle of an enumeration.
REVERSED = re.compile(
    rf"(?:^|(?<=[\n\t|:;(])|(?<=[•–-][ ])|(?<=von[ ])|(?<=wird[ ]))[ ]*"
    rf"((?:(?:[Vv]on|[Dd]e|[Dd]i|[Dd]a|[Dd]os)[ ])?[{UP}][\w'’-]{{1,40}}"
    rf"(?:[ ](?:(?:da|de|do|dos|von|van)[ ])?[{UP}][\w'’-]{{1,40}}){{0,2}},[ ]?[{UP}][\w-]{{1,30}}"
    rf"(?:[ ][{UP}][\w-]{{1,30}})?)(?=[ ]*(?:[\t\n|(–;]|,[ ]?(?:geb|Jg|\d)|$))"
)
INITIALS = rf"(?!St\.)[{UP}][a-z]?\.(?:[ -]?[{UP}]\.)?"
PARTICLES = r"(?:(?:von|van|de|da|di|del|dos|Von|Van|De|Da|Di|Del|Dos)[ ](?:der[ ]|la[ ])?)?"
INITIAL_FIRST = re.compile(rf"(?<![\w.])(?<!z\.[ ])({INITIALS}[ ]?{PARTICLES}([{UP}][\w'’-]{{1,40}}))")
WITH_INITIAL = re.compile(rf",?[ ][{UP}]\.")
ONLY_INITIALS = re.compile(rf"(?<![\w.])([{UP}]\.[ ][{UP}]\.)(?=[ ]?[,(][ ]?(?:geb\b|Jg\b|[{UP}][\w-]+[ ]\d))")
INITIAL_WITH_YEAR = re.compile(
    rf"(?<![\w.])({INITIALS}[ ]{PARTICLES}[{UP}][\w'’-]{{1,40}})(?=[ ]?[,(][ ]?(?:geb|Jg)\b)"
)
CELL_NAME = re.compile(rf"[ ]*([{UP}][\w'’-]{{1,40}}(?:,?[ ][{UP}][\w'’-]{{1,40}}){{1,3}})[ ]*(?=$|[(–,-])")


def _small_letters(text):
    """Pairs of first name and surname in a text typed without capitals."""
    words = list(WORD.finditer(text))
    if len(words) < 8 or sum(w.group()[0].isupper() for w in words) > len(words) / 20:
        return
    for one, two in zip(words, words[1:], strict=False):
        if text[one.end() : two.start()] not in (" ", ",", ", ") or min(len(one.group()), len(two.group())) < 3:
            continue
        a, b = ("-".join(p.capitalize() for p in w.group().split("-")) for w in (one, two))
        if (
            _ordinary(a)
            or _ordinary(b)
            or COMPANY.match(text[two.end() :][:80].replace(" ag", " AG").replace("gmbh", "GmbH"))
        ):
            continue
        if _first(a) and _last(b) and "," not in text[one.end() : two.start()] or _last(a) and _first(b):
            yield one.start(), two.end()


def _same_column(text, spans):
    """Lists of people: an entry built like its neighbours is a name too, even if no list knows it."""
    starts = {s for s, _e in spans}
    for block in offices.blocks(text):
        columns = {}
        for row, (start, line) in enumerate(block):
            item = offices.ITEM.match(line)
            for number, cell in enumerate(re.finditer(r"[^\t|]+", line[item.end() :] if item else line)):
                if not row and not item:
                    continue  # the head of a table
                offset = start + (item.end() if item else 0) + cell.start()
                columns.setdefault(number, []).append((offset, cell.group()))
        for cells in columns.values():
            known = [any(o + i in starts for i in range(3)) for o, _c in cells]
            if len(cells) < 3 or 2 * sum(known) < len(cells):
                continue
            for (offset, cell), is_known in zip(cells, known, strict=True):
                match = None if is_known else CELL_NAME.match(cell)
                if not match or COMPANY.search(match.group(1)) or COMPANY.match(cell, match.end(1)):
                    continue
                if not any(_ordinary(w) for w in WORD.findall(match.group(1))):
                    yield offset + match.start(1), offset + match.end(1)


def _find_names(text):
    spans = []
    # Lists of people: any two words with a year of birth, even if no list knows the name.
    if PERSONAL_LIST.search(text):
        for match in DATED_ENTRY.finditer(text):
            words = [w for w in re.split(r"[ ,]+", match.group(1)) if w]
            if not any(_ordinary(w) for w in words) and not re.search(MONTH, match.group(1)):
                spans.append(match.span(1))
    for run in _runs(text):
        spans += _names_in(run, text)
        spans += _unknown_surnames(run, text)
    spans += _small_letters(text)
    for match in SALUTATION.finditer(text):
        word = match.group(1).split()[-1].split(".")[-1]
        if not _ordinary(word) and not re.fullmatch(ROLE, word):
            spans.append((match.start(1), match.end(1)))
    for match in LABELLED.finditer(text):
        word = match.group(1).split(".")[-1].strip()
        if _last(word) or _first(word):
            spans.append(match.span(1))
    for match in REVERSED.finditer(text):
        family, first = (part.split()[-1 if part[0] != " " else 0] for part in match.group(1).split(",", 1))
        listed = _listed(family, "last") or _listed(family, "first") or _last(family)
        if _first(first) and not NOUN_ENDING.search(family.lower()) or listed and _listed(first, "first"):
            spans.append(match.span(1))
    # Shortened names: "Emma K.", "Ch. Keller"
    for match in re.finditer(rf"(?<![\w-])([{UP}][\w-]{{1,40}})[ ]([{UP}])\.(?!\w|[ ]?[{UP}]\w*\.)", text):
        if _first(match.group(1)):
            spans.append(match.span())
    spans += [match.span(1) for match in INITIAL_FIRST.finditer(text) if _last(match.group(2))]
    spans += [match.span(1) for pattern in (ONLY_INITIALS, INITIAL_WITH_YEAR) for match in pattern.finditer(text)]
    spans += [match.span(1) for match in KINSHIP.finditer(text) if _first(match.group(1))]
    for pattern in (BORN_AS, CONCERNS):
        spans += [match.span(1) for match in pattern.finditer(text) if _last(match.group(1))]
    # "Tobias und Nadine Wüthrich", "K. und E. Schnyder"
    for start, _end in list(spans):
        before = re.search(
            rf"(?<![\w.])([{UP}][\w-]+|[{UP}]\.)[ \n]+(?:und|&)[ \n]+$", text[max(0, start - 40) : start]
        )
        if before and (before.group(1).endswith(".") or _first(before.group(1))):
            spans.append((start - len(before.group()), start))
    # "Hans Keller und Vreni"
    for _start, end in list(spans):
        after = re.compile(rf"[ \n]+(?:und|&|mit)[ \n]+([{UP}][\w-]+)(?![\w-]|[ ][{UP}])").match(text, end)
        if after and _first(after.group(1)):
            spans.append((end, after.end()))
    spans += _same_column(text, spans)
    return [(_real_start(text, start, end), end) for start, end in spans]


def _real_start(text, start, end):
    """ "Gesuch von Anna Keller", "BRUNNENMEISTER URS KELLER": the first word is no part of the name."""
    match = re.match(r"([^\W\d_]+)[ \n]+([^\W\d_]+)[ \n]+[^\W\d_]", text[start:end])
    if match and _first(offices.soften(match.group(2))):
        if match.group(1) == "von" or re.fullmatch(ROLE, offices.soften(match.group(1))):
            return start + match.start(2)
    return start


def _again(text, people):
    """The surname alone, for somebody who is named in full elsewhere in the text."""
    surnames = {_surname(text[s:e]) for s, e in people if re.search(r"[ \n]", text[s:e])}
    for match in WORD.finditer(text) if surnames else ():
        if match.group() in surnames and not offices.touching(people, *match.span()):
            yield match.span()


def _surname(name):
    """ "Anna Keller" and "Keller, Anna"."""
    words = WORD.findall(name.split(",")[0])
    return words[-1] if words else name


def _is_thing(text, start, end):
    """Companies, buildings and streets carry the names of people."""
    if COMPANY.match(text, end) or STREET_AFTER.match(text, end):
        return True
    return bool(THING_BEFORE.search(text[max(0, start - 45) : start]))


def merge(spans):
    result = []
    for start, end in sorted(spans):
        if result and start <= result[-1][1]:
            result[-1][1] = max(result[-1][1], end)
        else:
            result.append([start, end])
    return [tuple(span) for span in result]


def _role_with_surname(text):
    """ "Gemeinderat Prisi", "Motion Stoll": only the surname, which is on the list."""
    for match in re.finditer(rf"\b{ROLE}[ \n]+([{UP}][\w'’-]{{1,40}})", text):
        if _last(match.group(1)):
            yield match.span(1)


def _near(spans, start, end, distance):
    return any(s < end + distance and e > start - distance for s, e in spans)


def find(text, model=None):
    """Findings with positions in the text. `model(text)` may add names, as positions in the text it is given."""
    prepared = Text(text)
    body = prepared.text
    spans = [(s, e) for s, e in _find_names(body) if not _is_thing(body, s, e)]
    if model:
        more = [(_skip_words(body, s, e), e) for s, e in model(body) if _plausible(body[s:e])]
        more = [(s, e) for s, e in more if not _is_thing(body, s, e)]
        # A single word may be a brand or a plant. It counts next to an initial or where somebody is named in full.
        full = bool(spans) or any(len(WORD.findall(body[s:e])) > 1 for s, e in more)
        spans += [(s, e) for s, e in more if full or len(WORD.findall(body[s:e])) > 1 or WITH_INITIAL.match(body, e)]
    titled = list(_role_with_surname(body))
    people = merge(spans)
    people = merge(people + [(s, e) for s, e in _again(body, people + titled) if not _is_thing(body, s, e)])
    in_office = offices.find(body, people)
    # The same person further down: the full name again, or the surname alone.
    full = {_key(body[s:e]) for s, e in in_office}
    surnames = {_surname(body[s:e]) for s, e in in_office} | {body[s:e] for s, e in titled}
    official = [
        span
        for span in people
        if span in in_office or _key(body[slice(*span)]) in full or body[slice(*span)] in surnames
    ]
    known = set(official)
    official += [span for span in titled if not offices.touching(people, *span)]
    private = [span for span in people if span not in known]

    found = [Finding(NAME, *span) for span in private] + [Finding(OFFICIAL, *span) for span in official]
    found += _details(body, private, official)
    found.sort(key=lambda f: (f.start, f.end))
    return [replace(f, start=s, end=e) for f in found for s, e in [prepared.original(f.start, f.end)]]


def _key(name):
    return frozenset(WORD.findall(name))


def _skip_words(text, start, end):
    """ "Gesuch von Anna Keller": the model sometimes marks the words before the name too."""
    match = re.match(r"([^\W\d_]+)[ ](?:(?:von|der|des)[ ])?(?=[^\W\d_])", text[start:end])
    return start + match.end() if match and _ordinary(match.group(1)) else start


def _plausible(name):
    """Models also mark offices, streets and ordinary words as persons."""
    if re.search(r"\d", name):
        return False
    words = WORD.findall(name)
    return any(w[0].isupper() and len(w) > 1 and not _ordinary(w) and not re.fullmatch(ROLE, w) for w in words)


def _details(text, private, official):
    everyone = private + official
    births = [match.span(1) for match in BORN.finditer(text)]
    for start, end in everyone:
        after = YEAR_AFTER.match(text, end)
        if after:
            births.append(after.span(1))
        before = DATE_BEFORE.search(text[max(0, start - 30) : start])
        if before:
            offset = max(0, start - 30)
            births.append((offset + before.start(1), offset + before.end(1)))
    if YEAR_COLUMN.search(text):
        births += [cell.span(1) for _start, end in everyone if (cell := YEAR_CELL.match(text, end))]
    this_year = date.today().year
    births = [(s, e) for s, e in births if not (y := re.search(r"\d{4}$", text[s:e])) or int(y.group()) <= this_year]
    births += [m.span() for m in AGE.finditer(text) if _near(private, *m.span(), 60)]
    yield from (Finding(BIRTH, *span) for span in merge(births))

    streets = [m.span() for m in STREET_ADDRESS.finditer(text)]
    places = [(s, e) for s, e in streets if re.search(rf"(?i){STREET}$", re.split(r",?[ ]+\d", text[s:e])[0])]
    places += [m.span() for pattern in (FULL_ADDRESS, SMALL_ADDRESS) for m in pattern.finditer(text)]
    for start, end in merge(places):
        if _near(private, start, end, 140) and not text.startswith("Postfach", start):
            yield Finding(ADDRESS, start, end)
    for match in PHONE_NUMBER.finditer(text):
        mobile = match.group(1) in {"75", "76", "77", "78", "79"}
        on_call = ON_CALL.search(text[max(0, match.start() - 60) : match.start()])
        if _near(private, *match.span(), 80) or (mobile and not on_call and not _near(official, *match.span(), 80)):
            yield Finding(PHONE, *match.span())
    for match in EMAIL_ADDRESS.finditer(text):
        parts = [p.capitalize() for p in re.split(r"[._\d-]+", match.group().split("@")[0]) if p]
        if any(_first(p) for p in parts) and not _near(official, *match.span(), 80):
            yield Finding(EMAIL, *match.span())
        elif PRIVATE_MAIL.search(match.group()) or (
            _near(private, *match.span(), 60) and any(_listed(p, "last") for p in parts)
        ):
            yield Finding(EMAIL, *match.span())
    for match in IBAN_NUMBER.finditer(text):
        if valid_iban(match.group()):
            around = text[max(0, match.start() - 80) : match.end() + 60]
            if _near(private, *match.span(), 80) or "Privatkonto" in around or not ORGANISATION.search(around):
                yield Finding(IBAN, *match.span())
    for match in POST_ACCOUNT.finditer(text):
        around = text[max(0, match.start() - 60) : match.end() + 30]
        if _near(private, *match.span(), 80) and not ORGANISATION.search(around):
            yield Finding(IBAN, *match.span())
    for match in AHV_NUMBER.finditer(text):
        if valid_ahv(match.group()):
            yield Finding(AHV, *match.span())
    for match in PLATE_NUMBER.finditer(text):
        if CAR.search(text[max(0, match.start() - 60) : match.end() + 40]):
            yield Finding(PLATE, *match.span())
