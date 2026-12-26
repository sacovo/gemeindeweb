from dataclasses import dataclass

from apps.assist.gateway import DataClass, Task

from .proposal import INSTRUCTIONS, SCHEMA, document_text, example
from .source import Source


@dataclass(frozen=True)
class CalendarText:
    """The lines of a waste calendar and the commune's own names for types and zones."""

    source: Source
    year: int
    types: tuple
    zones: tuple


def _messages(subject):
    lines, answer = example(subject.year)
    return [
        {"role": "system", "content": f"{INSTRUCTIONS}\n\nBeispiel:\n{lines}\n\nAntwort:\n{answer}"},
        {"role": "user", "content": document_text(subject.source, subject.year, subject.types, subject.zones)},
    ]


WASTE_CALENDAR = Task(
    label="Abfallkalender einlesen",
    permission="waste.change_schedule",
    data_class=DataClass.PUBLIC,
    accepts=lambda: CalendarText,
    messages=_messages,
    schema=SCHEMA,
    max_chars=60_000,
    max_output=8_000,
)
