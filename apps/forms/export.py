"""CSV for Excel in Switzerland: semicolons and a byte order mark, so that umlauts survive."""

import csv
import io

from django.utils import timezone

from .answers import show

# Excel and LibreOffice run a cell that starts like this. The wide forms count as well.
RISKY = ("=", "+", "-", "@", "|", "%", "\t", "\r", "\n", "＝", "＋", "－", "＠")


def safe(value, kind=""):
    text = str(value)
    if kind == "number":  # Checked when it was entered, so -5 stays a number.
        return text
    return f"'{text}" if text.lstrip("  '\"").startswith(RISKY) or text.startswith(RISKY) else text


def to_csv(submissions):
    """One column per question. If its wording changed, there are two, so that no answer moves under a new question."""
    columns, rows = {}, []
    for entry in submissions:
        answers, cells = entry.answers, {}
        for field in entry.definition["fields"]:
            column = (field["key"], field["label"])
            columns.setdefault(column, None)
            value = answers.get(field["key"])
            if value not in (None, "", [], {}):
                shown = value if field["kind"] == "date" else show(field["kind"], value)
                cells[column] = safe(shown, field["kind"])
        received = timezone.localtime(entry.created_at).strftime("%Y-%m-%d %H:%M")
        rows.append(([entry.reference_text, received, entry.get_status_display(), safe(entry.note)], cells))
    out = io.StringIO()
    writer = csv.writer(out, delimiter=";", quoting=csv.QUOTE_ALL)
    writer.writerow(["Referenznummer", "Eingegangen", "Stand", "Notiz", *(safe(label) for _, label in columns)])
    for fixed, cells in rows:
        writer.writerow([*fixed, *(cells.get(column, "") for column in columns)])
    return "﻿" + out.getvalue()
