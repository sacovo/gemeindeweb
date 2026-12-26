"""Finds personal data in German municipal texts with patterns and lists of names. Plain Python, no model.

Names come from the statistics of the Federal Statistical Office: first names and surnames that at least
ten residents of Switzerland share (see data/README.txt).
"""

import re
import unicodedata
from dataclasses import dataclass, replace
from functools import cache
from pathlib import Path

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
    bäckerei garage
    """.split()  # noqa: SIM905
)
# As a first name these are usually something else: a month, a saint in a place name, a Swiss word.
WEAK_FIRST = frozenset("august april mai juni san santa may della la le val per mark wald alma stern china".split())
NOUN_ENDING = re.compile(
    r"(?:ung|ungen|keit|heit|schaft|schaften|tion|tionen|ismus|amt|haus|häuser|zentrum|verwaltung|kommission|dienst|"
    r"dienste|verein|strasse|straße|platz|weg|gasse|schule|halle|anlage|plan|gesuch|gesuche|termin|abend|zeit|"
    r"zeiten|gebäude|gebiet|arbeit|arbeiten|geld|kosten|gemeinde|rat|rätin|räte|leitung|leiter|leiterin|"
    r"woche|wochen|jahr|monat|ferien|karte|markt|verkehr|stelle|wohnung)$"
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

# --- Offices and functions --------------------------------------------------------------------------------------

ROLE = (
    r"(?:(?:Vize|Alt-?|Stv\. )?(?:Gemeinde|Stadt|Kirchgemeinde|Kirchen|Schul|Kantons|Regierungs|National|Stände|Gross|"
    r"Einwohner|Bundes|Land|Kommissions|Fraktions|Bezirks|Verbands|Bau|Finanz|Amts|Bereichs|Abteilungs|Ressort|"
    r"Geschäfts|Projekt|Werkhof|Feuerwehr|Friedens|Ober|Betriebs|Heim|Zentrums|Dienst|Sozial|Steuer|Zivilstands|"
    r"Betreibungs|Forst|Revier|Dorf|Vereins|Partei|Klassen|Gerichts)?"
    r"-?(?:[Aa]mmann|[Pp]räsident|[Rr]at|[Rr]ätin|[Ss]chreiber|[Vv]orsteher|[Vv]erwalter|[Ll]eiter|[Kk]ommandant|"
    r"[Rr]ichter|[Pp]fleger|[Ss]ekretär|[Bb]eamt|[Ff]örster|[Cc]hef|[Ii]nspektor|[Pp]farrer|[Dd]iakon|[Ss]taatsanwalt|"
    r"[Nn]otar|[Rr]ektor|[Dd]irektor|[Ww]eibel|[Kk]anzler)(?:in|er|e)?"
    r"|Vizeammann|Vorsitz|Stadträtin|Präsidium|Stellvertret(?:er|erin)|Co-Leit(?:er|erin|ung)|Leitung|Aktuar(?:in)?"
    r"|Kassier(?:in)?|Major|Hauptmann|Oberleutnant|Sachbearbeiter(?:in)?|Fachspezialist(?:in)?|Referent(?:in)?"
    r"|Motion|Postulat|Interpellation|Protokoll(?:führer|führerin|führung)?)"
)
PARTY = r"(?:SP|SVP|FDP|EVP|GLP|EDU|BDP|CVP|GPS|glp|Grüne|GRÜNE|Die Mitte|Mitte|Die Grünen|Grünliberale)"
# "Gemeinderat" is also the council as a whole, so words in between do not count for it.
ROLE_BEFORE = re.compile(
    rf"(?:\b{ROLE},?[ \n]+(?:(?:Frau|Herrn?|Dr\.|Prof\.|lic\. iur\.|Major|Hauptmann)[ \n]+)*"
    rf"|\b{ROLE}(?:[ ]+[A-ZÄÖÜ][\w/-]+){{0,2}}(?:[ ]*:[ \n]*|[ ]{{2,}}|[ \n]+(?:heisst|ist)[ \n]+)"
    rf"(?:(?:Frau|Herrn?)[ ]+)?)$"
)
ROLE_AFTER = re.compile(
    rf"(?:[ \n]{{0,20}},[ \n]{{0,20}}(?:(?:neue|neuer|bisherige|bisheriger|unsere|unser)[ ])?|"
    r"[ \n]{1,20}\(|[ ]{2,40}|[ ]{0,20}\n[ ]{0,20})"
    rf"(?:{ROLE}|{PARTY}\b)|[ \n]{{0,20}}[(,/][ ]{{0,20}}(?:\w{{1,40}}[ ])?{PARTY}\b"
)

# --- Patterns ---------------------------------------------------------------------------------------------------

UP = "A-ZÀ-ÖØ-ÞĀĂĄĆĈĊČĎĐĒĔĖĘĚĜĞĠĢĤĦĨĪĬĮİĴĶĹĻĽĿŁŃŅŇŌŎŐŒŔŖŘŚŜŞŠŢŤŦŨŪŬŮŰŲŴŶŸŹŻŽȘȚ"
WORD = re.compile(r"[^\W\d_]+(?:['’][^\W\d_]+)*(?:-[^\W\d_]+(?:['’][^\W\d_]+)*)*")
PARTICLE = frozenset("da das de del della dos di du el la le lo van von vom zu zur ter den der ben bin al".split())
SALUTATION = re.compile(
    rf"\b(?:Frau|Herrn?|Familien?|Eheleuten?|Ehepaar|Geschwister|Erbengemeinschaft|Witwe)[ \n]+"
    rf"(?:(?:Dr\.|Prof\.)[ ]+)?((?:[{UP}]\.[ ]?){{0,2}}[{UP}][\w'’-]{{1,40}})"
)
LABELLED = re.compile(
    rf"\b(?:Name|Vorname|Nachname|Halter(?:in)?|Mieter(?:in)?|Eigentümer(?:in)?|Gesuchsteller(?:in)?|Bauherr(?:in)?|"
    rf"Mietpartei|Dossier|Klient(?:in)?|Patient(?:in)?|Erblasser(?:in)?):?[ ]+((?:[{UP}]\.[ ]?)?[{UP}][\w'’-]{{2,}})"
)
MONTH = r"(?:Januar|Februar|März|April|Mai|Juni|Juli|August|September|Oktober|November|Dezember)"
YEAR = r"(?:19[0-9]\d|20[0-2]\d)"
DATE = rf"(?:\d{{1,2}}\.[ ]?\d{{1,2}}\.[ ]?(?:{YEAR}|\d\d\b)|\d{{1,2}}\.[ ]?{MONTH}[ ]{YEAR})"
BORN = re.compile(
    rf"(?:\bgeb(?:oren(?:en?|er)?|\.)?(?:[ ]+am)?|\bGeburtsdatum|\bGeburtstag|\b[Jj]ahrgang|\bJg\.?|\*)[ ]*:?[ \n]*"
    rf"({DATE}|{YEAR})\b"
)
YEAR_AFTER = re.compile(rf"[ \n]{{0,40}}[,;(/]?[ \n]{{0,20}}(?:weiblich|männlich|w|m)?,?[ \n]{{0,20}}({DATE}|{YEAR})\b")
DATE_BEFORE = re.compile(rf"({DATE})[ ]{{1,12}}$")
AGE = re.compile(r"\b\d{1,3}-?[Jj]ährige[rnm]?\b")
STREET_ADDRESS = re.compile(
    rf"(?<![\w.'’-])(?:(?:Am|Im|In der|Zum|Zur|Alte|Obere[rs]?|Untere[rs]?|Hintere[rs]?|Mittlere[rs]?|"
    rf"Neue|Kleine|Grosse)[ ])?"
    rf"[{UP}][\w.'’-]{{0,40}}[^\W\d_][.]?(?:[ ](?:Strasse|Weg|Platz|Gasse|Rain))?,?[ ]+\d{{1,3}}[ ]?[a-h]?\b"
    rf"(?![.:]\d|[ ]?%|\.[ ])"
    rf"(?:,?[ \n]+(?:CH-)?[1-9]\d{{3}}[ \n]+[{UP}][\w-]+)?"
)
PHONE_NUMBER = re.compile(
    r"(?<![\d.])(?:(?:\+|00)41[ ]?(?:\(0\)[ ]?)?|0)"
    r"([1-9]\d)[ /.-]?\d{3}[ .-]?\d\d[ .-]?\d\d(?!\d)"
)
EMAIL_ADDRESS = re.compile(r"(?<![\w.+-])[\w.+-]{1,64}@[\w-]{1,63}(?:\.[\w-]{1,63}){1,5}")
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
    if _ordinary(word):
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
        if "," in text[one.end : two.start] or not _first(one.plain):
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
    for match in SALUTATION.finditer(text):
        word = match.group(1).split()[-1].split(".")[-1]
        if not _ordinary(word) and not re.fullmatch(ROLE, word):
            spans.append((match.start(1), match.end(1)))
    for match in LABELLED.finditer(text):
        word = match.group(1).split(".")[-1].strip()
        if _last(word) or _first(word):
            spans.append(match.span(1))
    # Shortened names: "Emma K." and "A. Keller"
    for match in re.finditer(rf"(?<![\w-])([{UP}][\w-]{{1,40}})[ ]([{UP}])\.(?!\w|[ ]?[{UP}]\w*\.)", text):
        if _first(match.group(1)):
            spans.append(match.span())
    for match in re.finditer(rf"(?<![\w.])[{UP}]\.[ ]?([{UP}][\w'’-]{{1,40}})", text):
        if _last(match.group(1)):
            spans.append(match.span())
    # "Tobias und Nadine Wüthrich"
    for start, _end in list(spans):
        before = re.search(rf"\b([{UP}][\w-]+)[ \n]+(?:und|&)[ \n]+$", text[max(0, start - 40) : start])
        if before and _first(before.group(1)):
            spans.append((start - len(before.group()), start))
    # "Hans Keller und Vreni, Dorfstrasse 4"
    for _start, end in list(spans):
        after = re.compile(rf"[ \n]+(?:und|&)[ \n]+([{UP}][\w-]+)(?=[ ]*[,;\n])").match(text, end)
        if after and _first(after.group(1)):
            spans.append((end, after.end()))
    return spans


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


def _has_role(text, start, end):
    before = ROLE_BEFORE.search(text[max(0, start - 70) : start])
    return bool(before or ROLE_AFTER.match(text, end))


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
        spans += [(s, e) for s, e in model(body) if _plausible(body[s:e]) and not _is_thing(body, s, e)]
    offices = list(_role_with_surname(body))
    people = merge(spans)
    surnames = {body[s:e].split()[-1] for s, e in people if _has_role(body, s, e)}
    surnames |= {body[s:e] for s, e in offices}
    official = [span for span in people if body[span[0] : span[1]].split()[-1] in surnames]
    official += [span for span in offices if not _near(people, *span, 0)]
    private = [span for span in people if span not in official]

    found = [Finding(NAME, *span) for span in private] + [Finding(OFFICIAL, *span) for span in official]
    found += _details(body, private, official)
    found.sort(key=lambda f: (f.start, f.end))
    return [replace(f, start=s, end=e) for f in found for s, e in [prepared.original(f.start, f.end)]]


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
    births += [m.span() for m in AGE.finditer(text) if _near(private, *m.span(), 60)]
    yield from (Finding(BIRTH, *span) for span in merge(births))

    for match in STREET_ADDRESS.finditer(text):
        word = re.split(r",?[ ]+\d", match.group())[0]
        if re.search(rf"(?i){STREET}$", word) and _near(private, *match.span(), 140):
            yield Finding(ADDRESS, *match.span())
    for match in PHONE_NUMBER.finditer(text):
        mobile = match.group(1) in {"75", "76", "77", "78", "79"}
        if _near(private, *match.span(), 80) or (mobile and not _near(official, *match.span(), 80)):
            yield Finding(PHONE, *match.span())
    for match in EMAIL_ADDRESS.finditer(text):
        parts = [p.capitalize() for p in re.split(r"[._\d-]+", match.group().split("@")[0]) if p]
        if any(_first(p) for p in parts) and not _near(official, *match.span(), 80):
            yield Finding(EMAIL, *match.span())
        elif _near(private, *match.span(), 60) and any(p in names("last") for p in parts):
            yield Finding(EMAIL, *match.span())
    for match in IBAN_NUMBER.finditer(text):
        if valid_iban(match.group()):
            around = text[max(0, match.start() - 80) : match.end() + 60]
            if _near(private, *match.span(), 80) or not ORGANISATION.search(around):
                yield Finding(IBAN, *match.span())
    for match in AHV_NUMBER.finditer(text):
        if valid_ahv(match.group()):
            yield Finding(AHV, *match.span())
    for match in PLATE_NUMBER.finditer(text):
        if CAR.search(text[max(0, match.start() - 60) : match.end() + 40]):
            yield Finding(PLATE, *match.span())
