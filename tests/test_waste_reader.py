"""Layouts of printed calendars that once led to wrong or silently missing days. All of them are invented."""

import base64
import io
from datetime import date, timedelta

import pytest

from apps.assist.waste import checks, proposal
from apps.assist.waste.dates import find_full
from apps.assist.waste.groups import Group
from apps.assist.waste.source import COLUMNS, FOREIGN, NOTHING, PICTURES, SYMBOLS, read_pdf, read_text

NAMES = proposal.Names({"Kehricht": 1, "Grüngut": 2, "Sonderabfall": 3, "Häckseldienst": 4, "Verre": 5}, {})


MONTHS = ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober", "November"]
MONTHS += ["Dezember"]


def read(source):
    """{type: (days, does a check have a doubt?)}"""
    groups = proposal.read_with_rules(source, 2027, NAMES)
    return {g.type_name: (g.days(), checks.is_doubtful(checks.check_group(g, groups, source, 2027))) for g in groups}


def pdf(html):
    from weasyprint import HTML

    return read_pdf(HTML(string=f"<style>td, th {{ border: 1px solid; padding: 4px }}</style>{html}").write_pdf(), 2027)


@pytest.mark.parametrize(
    "text, days",
    [
        ("7. und 21. Januar 2027", [(1, 7), (1, 21)]),
        ("Mi 3., Mi 10. und Mi 17. März", [(3, 3), (3, 10), (3, 17)]),
        ("8./9.6.2027", [(6, 8), (6, 9)]),
        ("17.01. / 11.04.", [(1, 17), (4, 11)]),
        ("Kosten 12.50, 3. Januar", [(1, 3)]),
        ("22.–26. März", [(3, 26)]),  # a period, see checks._PERIOD
    ],
)
def test_days_that_share_a_month(text, days):
    assert [f[1] for f in find_full(text, 2027)] == [date(2027, m, d) for m, d in days]


def test_phone_number_beside_a_table_is_no_day():
    months = ["Januar", "Februar", "März", "April", "Mai", "Juni"]
    lines = ["Monat        Grüngut          Häckseldienst", ""]
    lines += [f"{m:<12} {4 + i}. / {18 + i}." for i, m in enumerate(months)]
    lines[5] += "            031 000 70 30"
    found = read(read_text("\n".join(lines), 2027))
    assert "Häckseldienst" not in found
    assert len(found["Grüngut"][0]) == 12


def test_weekday_in_a_sentence_is_no_rhythm():
    """52 invented Tuesdays, already ticked, came from a footnote like this one."""
    sentence = "Sind es sehr grosse Mengen, wird die Tour am Dienstag fertig gefahren, vor allem im Herbst."
    assert read(read_text(f"Sonderabfall: {sentence}", 2027))["Sonderabfall"][1]
    for text in (
        "jeden Dienstag",
        "Dienstag",
        "Die Abfuhr findet jeweils am Dienstag ab 7 Uhr in allen Quartieren statt",
    ):
        assert not read(read_text(f"Sonderabfall: {text}", 2027))["Sonderabfall"][1]


def test_second_weekday_from_another_sentence_is_marked():
    both = read_text("Grüngut: jeden Dienstag und Mittwoch", 2027)
    mixed = read_text(
        "Grüngut: jeden Dienstag. Schädliche Pflanzen gehören in den Kehricht (jeweils am Mittwoch)", 2027
    )
    assert not read(both)["Grüngut"][1]
    assert read(mixed)["Grüngut"][1]


def test_large_heading_beside_small_text():
    """The middle of the large heading lies below the small text, which then went to the heading before."""
    row = "<div style='position:absolute;left:{}px;top:{}px;font-size:{}px'>{}</div>"
    html = ""
    for i, (name, when) in enumerate([("Häckseldienst", "kostenpflichtig"), ("Hauskehricht", "jeden Dienstag")]):
        html += row.format(0, 100 * i, 24, name) + row.format(330, 100 * i, 11, when)
    assert list(read(pdf(html))) == ["Kehricht"]


def test_calendar_in_french_is_never_ticked():
    heads = ["Janv.", "Févr.", "Mars", "Avr.", "Mai", "Juin", "Juil.", "Août", "Sept.", "Oct.", "Nov.", "Déc."]
    table = "".join(f"<th>{h}</th>" for h in heads), "".join(f"<td>{d}.</td>" for d in range(5, 17))
    text = "Les déchets sont ramassés dans la commune et les sacs du ménage sont pour la collecte du lundi et du jeudi."
    source = pdf(f"<table><tr><th></th>{table[0]}</tr><tr><td>Verre</td>{table[1]}</tr></table><p>{text}</p>")
    assert FOREIGN in source.warnings
    days, doubtful = read(source)["Verre"]
    assert [d.month for d in days] == list(range(1, 13)) and doubtful


def test_pdf_without_any_date_says_so():
    assert NOTHING in read_text("Bitte trennen Sie Ihren Abfall. Danke für die Mithilfe.", 2027).warnings
    assert not read_text("Kehricht: jeden Dienstag", 2027).warnings


def by_place(source, zones):
    names = proposal.Names(NAMES.types, zones)
    return {(g.type_name, g.zone_name): g for g in proposal.read_with_rules(source, 2027, names)}


def table(rows, head=""):
    return (
        "<table>"
        + head
        + "".join("<tr>" + "".join(f"<td>{c}</td>" for c in row) + "</tr>" for row in rows)
        + "</table>"
    )


def test_places_below_one_waste_type():
    """The labels stand beside the lines of the table. Rows without a type once took it from a heading far above."""
    head = "<tr><td class=no></td>" + "".join(f"<th>{m[:3]}.</th>" for m in MONTHS) + "</tr>"
    rows = [
        ("Grüngut – Oberdorf", 5),
        ("<span style='padding-left:58px'>– Unterdorf</span>", 6),
        ("<span style='padding-left:58px'>– Hinterberg</span>", 7),
        ("Häckseldienst", 8),
    ]
    body = "".join(
        f"<tr><td class=no style='width:200px'>{label}</td>" + f"<td>{day}.</td>" * 12 + "</tr>" for label, day in rows
    )
    style = "@page{size:A3 landscape} .no{border:0;white-space:nowrap} td{font-size:9px}"
    html = f"<style>{style}</style><h2>Kehricht</h2><table>{head}{body}</table>"
    found = by_place(pdf(html), {"Oberdorf": 1, "Unterdorf": 2})
    assert {key: g.days()[0].day for key, g in found.items()} == {
        ("Grüngut", "Oberdorf"): 5,
        ("Grüngut", "Unterdorf"): 6,
        # A place the commune does not have is no reason to mix it with the others.
        ("Grüngut", "Hinterberg"): 7,
        ("Häckseldienst", ""): 8,
    }
    assert found["Grüngut", "Hinterberg"].zone_id is None


def test_several_dates_in_one_cell():
    rows = [("", "Kehricht", "Grüngut", "Häckseldienst")]
    for month, name in enumerate(MONTHS, 1):
        more = f"<br>{20 + month % 3}.{month:02}.2027" if month != 7 else ""
        extra = "<br>Do 25.03.2027" if month == 3 else ""
        rows.append(
            (
                name,
                f"jeden Freitag{extra}",
                f"{month % 3 + 5}.{month:02}.2027{more}",
                "9.11.2027" if month == 11 else "",
            )
        )
    groups = by_place(pdf(table(rows)), {})
    assert len(groups["Grüngut", ""].days()) == 23
    assert groups["Häckseldienst", ""].days() == [date(2027, 11, 9)]
    waste = groups["Kehricht", ""]
    assert [rule["weekday"] for rule in waste.weekly] == [4] and not waste.dates
    # Good Friday, 26 March 2027
    assert [(e["original"], e["new"]) for e in waste.exceptions] == [("2027-03-26", "2027-03-25")]


@pytest.mark.parametrize("ruled", [True, False])
@pytest.mark.parametrize("align", ["top", "middle"])
def test_second_day_goes_to_its_own_month(ruled, align):
    """Without lines it may be unclear to which month a day belongs. Then it is left out and marked, never guessed."""
    border = "" if ruled else "border:0;"
    html = f"<style>td{{{border}vertical-align:{align};padding:6px 14px!important}}</style>"
    rows = [("", "Kehricht", "Grüngut", "Häckseldienst")]
    rows += [(m, f"{i + 1}.", f"{i + 1}.<br>{i + 13}.", "") for i, m in enumerate(MONTHS)]
    source = pdf(html + table(rows))
    days, doubtful = read(source)["Grüngut"]
    right = {date(2027, m, d) for m in range(1, 13) for d in (m, m + 12)}
    assert set(days) <= right
    assert set(days) == right or doubtful


def test_written_month_beats_the_row():
    rows = [("", "Grüngut", "Häckseldienst")]
    rows += [
        (m, f"{3 + i}. / {17 + i}.", ["4. März 2027", "2. September 2027"][i] if i < 2 else "")
        for i, m in enumerate(MONTHS[:9])
    ]
    found = read(pdf(table(rows)))
    assert found["Häckseldienst"][0] == [date(2027, 3, 4), date(2027, 9, 2)]
    assert len(found["Grüngut"][0]) == 18


@pytest.mark.parametrize(
    "text",
    [
        "17-Liter-Sack 1.10 / 35-Liter-Sack 2.10",
        "60 Liter Fr. 3.10",
        "Anmeldung bis montags 11.30 Uhr, danach nicht mehr",
        "Ab dem 1. Januar 2027 nimmt die Anlage nur noch Fahrzeuge mit Kipper an",
        "Feiertage: 1. Jan.: Neujahr / 26. März: Karfreitag / 29. März: Ostermontag / 6. Mai: Auffahrt",
    ],
)
def test_prices_limits_and_holidays_are_no_collections(text):
    assert not read(read_text(f"Kehricht: {text}", 2027))


def test_weekly_rule_that_changes_during_the_year():
    rows = [("", "Kehricht", "Grüngut", "Häckseldienst")]
    for i, name in enumerate(MONTHS):
        rows.append((name, "jeden Freitag" if i < 6 else "jeden Montag", f"{i + 2}.", ""))
    waste = by_place(pdf(table(rows)), {})["Kehricht", ""]
    assert [(r["weekday"], r["from"], r["to"]) for r in waste.weekly] == [
        (0, "2027-07-01", "2027-12-31"),
        (4, "2027-01-01", "2027-06-30"),
    ]


def test_season_in_a_sentence():
    source = read_text("Grüngut: jeden Mittwoch ab 7. April bis 27. Oktober 2027", 2027)
    (group,) = proposal.read_with_rules(source, 2027, NAMES)
    assert group.weekly == [{"weekday": 2, "from": "2027-04-07", "to": "2027-10-27"}] and not group.dates
    assert checks.is_doubtful(checks.check_group(group, [group], source, 2027))


def test_weeks_with_a_holiday_are_no_list_of_holidays():
    text = (
        "jeweils am Donnerstag. Auffahrts-Woche: Mittwoch, 5. Mai 2027. Weihnachts-Woche: Mittwoch, 22. Dezember 2027."
    )
    text += " Karfreitags-Woche: Mittwoch, 24. März 2027"
    (group,) = proposal.read_with_rules(read_text(f"Kehricht: {text}", 2027), 2027, NAMES)
    assert group.weekly[0]["weekday"] == 3 and len(group.exceptions) == 3


def test_cell_with_a_day_a_time_and_a_place():
    rows = [("", *MONTHS[:6])]
    rows.append(("Sonderabfall", "", "Di 16. 08.00 – 11.30 Uhr Sammelstelle beim Werkhof", "", "", "", ""))
    rows.append(("Grüngut", "4.", "5.", "6.", "7.", "8.", "Säcke bis 60 Liter kosten 12.-- pro Stück"))
    found = read(pdf(table(rows)))
    assert found["Sonderabfall"][0] == [date(2027, 2, 16)]
    assert [d.month for d in found["Grüngut"][0]] == [1, 2, 3, 4, 5]


def test_second_weekday_says_when_to_put_it_out():
    found = proposal.read_with_rules(
        read_text("Kehricht: jeden Mittwoch, Säcke jeweils ab Dienstag bereitstellen", 2027), 2027, NAMES
    )
    assert [rule["weekday"] for group in found for rule in group.weekly] == [2]


def test_limits_stay_visible():
    """A day that is left out is named, because "ab 5. April" may be a collection after all."""
    source = read_text("Häckseldienst: 8. November 2027, ab 5. April 2027", 2027)
    (group,) = proposal.read_with_rules(source, 2027, NAMES)
    assert group.dates == ["2027-11-08"]
    assert any("05.04.2027" in f.text for f in checks.check_group(group, [group], source, 2027))


def test_date_of_another_waste_type_is_marked():
    days, doubtful = read(read_text("Häckseldienst\n   Kehricht wird am 12. Januar 2027 mitgenommen", 2027)).get(
        "Häckseldienst", ([], True)
    )
    assert doubtful


def sheet(cell, weekday=lambda day: "Mo Di Mi Do Fr Sa So".split()[day.weekday()]):
    """A year as twelve lists of days. cell(day) is what stands beside a day."""
    columns = []
    for month in range(1, 13):
        lines = [f"<b>{MONTHS[month - 1]}</b>"]
        for number in range(1, 32):
            try:
                day = date(2027, month, number)
            except ValueError:
                break
            lines.append(f"<span>{weekday(day)}</span> <span>{number}</span> <i>{cell(day)}</i>")
        columns.append("<td>" + "<br>".join(lines) + "</td>")
    style = "@page{size:A3 landscape;margin:1cm} td{border:0!important;font-size:11px;line-height:18px;width:110px;"
    style += "vertical-align:top} i{font-style:normal;padding-left:8px}"
    return f"<style>{style}</style><table><tr>{''.join(columns)}</tr></table>"


@pytest.mark.parametrize("letters", [False, True])
def test_sheet_with_symbols_is_refused(letters):
    """Drawings leave no text. The few words on the sheet and beside it must not become a calendar."""
    square = "<u style='display:inline-block;width:9px;height:9px;background:green'></u>"
    options = {"weekday": lambda day: "MDMDFSS"[day.weekday()]} if letters else {}
    html = sheet(lambda day: "Neujahr" if day == date(2027, 1, 1) else square if day.weekday() == 3 else "", **options)
    source = pdf(html + "<p>Häckseldienst: Der Baum wird am 12. Januar abgeholt.</p>")
    assert SYMBOLS in source.warnings
    assert not read(source)


def test_sheet_with_words_is_still_read():
    source = pdf(sheet(lambda day: "K" if day.weekday() == 1 else "") + "<p>K = Kehricht</p>")
    assert SYMBOLS not in source.warnings


def boxes(texts, columns):
    cells = "".join(f"<div style='float:left;width:{96 // columns}%;margin-right:1%'>{t}</div>" for t in texts)
    return f"<style>@page{{size:A3 landscape}} div{{font-size:11px}}</style>{cells}"


def test_leaflet_in_columns_is_refused():
    what = "Zeitungen und Hefte gebündelt bereitstellen.<br>" * 14
    texts = [f"<h3>{name}</h3>{what}Wann: {when}" for name, when in [
        ("Kehricht", "jeden Mittwoch morgen"), ("Grüngut", "am 9. September 2027 abends"),
        ("Sonderabfall", "am 3. April 2027 nachmittags"), ("Häckseldienst", "jeden Freitag bis Mittag"),
    ]]  # fmt: skip
    source = pdf(boxes(texts, 4))
    assert COLUMNS in source.warnings
    assert not read(source)
    # A model still gets the lines, but what it makes of them is marked.
    line = next(line for line in source.lines if line.mixed)
    group = Group(1, "Kehricht", weekly=[{"weekday": 2, "from": "2027-01-01", "to": "2027-12-31"}], lines=[line.number])
    assert checks.is_doubtful(checks.check_group(group, [group], source, 2027))


def test_two_columns_and_wide_tables_are_no_leaflet():
    text = "Bitte stellen Sie alles gebündelt bereit.<br>" * 14
    assert COLUMNS not in pdf(boxes([f"<h3>Kehricht</h3>{text}jeden Dienstag", text], 2)).warnings
    wide = [
        ("Kehricht und Sperrgut zusammen", "jeden Dienstag am frühen Morgen", "bei den bekannten Sammelstellen")
    ] * 15
    source = pdf(table(wide))
    assert COLUMNS not in source.warnings
    assert len(read(source)["Kehricht"][0]) == 52


def test_calendar_as_a_picture_says_so():
    from PIL import Image

    out = io.BytesIO()
    Image.new("RGB", (60, 60), "green").save(out, "PNG")
    picture = (
        f"<img style='width:100%;height:600px' src='data:image/png;base64,{base64.b64encode(out.getvalue()).decode()}'>"
    )
    text = "<p>Unser Kalender zeigt alle Sammlungen in der Gemeinde. Danke, dass Sie Ihren Abfall trennen.</p>"
    assert pdf(text + picture).warnings == [PICTURES]


def days(year, weekday, count=60, step=7, without=()):
    first = next(date(year, 1, d) for d in range(1, 8) if date(year, 1, d).weekday() == weekday)
    every = [first + timedelta(days=step * i) for i in range(count)]
    return [day for day in every if day.year == year and day not in without]


def test_when_an_earlier_year_confirms():
    # 2026 has 53 Thursdays, 2027 has 52
    assert checks.same_rhythm(days(2026, 3), days(2027, 3))
    # Easter Monday moved to Tuesday in one year only
    moved = [*days(2027, 0, without=[date(2027, 3, 29)]), date(2027, 3, 30)]
    assert checks.same_rhythm(days(2026, 0), moved)
    assert not checks.same_rhythm(days(2026, 3), days(2027, 2))
    assert not checks.same_rhythm(days(2026, 3), days(2027, 3, count=50))
    # One of twelve is missing
    assert checks.same_rhythm(days(2026, 2, 12, 28), days(2027, 2, 12, 28))
    assert not checks.same_rhythm(days(2026, 2, 12, 28), days(2027, 2, 11, 28))
    assert not checks.same_rhythm([], [])
