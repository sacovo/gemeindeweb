"""Invented municipal texts with marked personal data. Used by the tests and to compare detectors.

Files: private.txt (private persons), official.txt (only people in office), none.txt (no personal data, many traps).
`### genre` starts a text, `{n:...}` marks a passage. Two of five texts were used while writing the rules ("dev"),
the other three only for the final measurement ("test").

independent.txt has texts by language models that knew nothing about the rules, so its numbers are closer to real use.
Its heading is `### id label split`. "seen" texts were used to improve the rules, "untouched" ones only to measure.
"""

import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

MARKS = {
    "n": "name",
    "o": "official",
    "b": "birth",
    "a": "address",
    "p": "phone",
    "e": "email",
    "i": "iban",
    "v": "ahv",
    "k": "plate",
}


@dataclass(frozen=True)
class Document:
    id: str
    label: str  # private, official or none
    genre: str
    split: str
    text: str
    marks: tuple  # (category, start, end)


def _read(marked, keep=True):
    """The text without marks, and the marks as positions."""
    text, marks, end = "", [], 0
    for match in re.finditer(r"\{([nobapeivk]):([^}]*)\}", marked):
        text += marked[end : match.start()]
        if keep:
            marks.append((MARKS[match.group(1)], len(text), len(text) + len(match.group(2))))
        text += match.group(2)
        end = match.end()
    return (text + marked[end:]).rstrip("\n"), tuple(marks)


def _parts(name):
    content = (Path(__file__).parent / f"{name}.txt").read_text(encoding="utf-8")
    for block in re.split(r"^### ", content, flags=re.M)[1:]:
        heading, _, marked = block.partition("\n")
        yield heading, marked


def load():
    for label in ("private", "official", "none"):
        for number, (genre, marked) in enumerate(_parts(label)):
            # Numbers in negative texts are marked for their checksum only.
            text, marks = _read(marked, keep=label != "none")
            split = "dev" if number % 5 < 2 else "test"
            yield Document(f"{label}-{number + 1}", label, genre, split, text, marks)


def load_independent():
    for heading, marked in _parts("independent"):
        name, label, split = heading.split()
        yield Document(name, label, "", split, *_read(marked))


def measure(check, documents):
    """`check(text)` returns findings with category, start and end. A soft finding has the category "official"."""
    docs, alarms, found, marked = Counter(), Counter(), Counter(), Counter()
    missed = {"private": [], "alarm": []}
    for doc in documents:
        findings = check(doc.text)
        kinds = {f.category for f in findings}
        strong = bool(kinds - {"official"})
        docs[doc.label] += 1
        docs[doc.label, "strong"] += strong
        docs[doc.label, "any"] += bool(kinds)
        if doc.label == "private" and not strong:
            missed["private"].append(doc.id)
        if doc.label != "private":
            for kind in kinds - {"official"}:
                alarms[kind] += 1
            if strong:
                missed["alarm"].append(doc.id)
        for category, start, end in doc.marks:
            marked[category] += 1
            same = {category} | ({"name", "official"} if category in {"name", "official"} else set())
            found[category] += any(f.category in same and f.start < end and f.end > start for f in findings)
    return {"docs": docs, "alarms": alarms, "found": found, "marked": marked, "missed": missed}


def report(result):
    d = result["docs"]
    rows = [f"private: {d['private', 'strong']}/{d['private']} warned, {d['private', 'any']} with any hint"]
    rows.append(f"official: {d['official', 'strong']}/{d['official']} warned, {d['official', 'any']} with any hint")
    rows.append(f"none: {d['none', 'strong']}/{d['none']} warned, {d['none', 'any']} with any hint")
    rows.append("passages: " + ", ".join(f"{c} {result['found'][c]}/{n}" for c, n in sorted(result["marked"].items())))
    rows.append("false alarms by category: " + (", ".join(f"{c} {n}" for c, n in result["alarms"].items()) or "none"))
    return "\n".join(rows)
