"""Says what is missing, what is unclear and who helps. Never whether something is allowed or needs a permit."""

from dataclasses import dataclass

from apps.precheck import dossier as precheck

from . import steps
from .models import ProjectKind, Requirement


@dataclass
class Point:
    text: str
    step: str
    anchor: str = ""
    help: str = ""
    # Without these the building office could not even answer.
    blocks: bool = False


def kind_of(dossier):
    pk = dossier.data.get("kind")
    return ProjectKind.objects.filter(pk=pk).prefetch_related("requirements").first() if pk else None


def slots(dossier, files):
    """The documents for this kind of project, each with its files. The last one takes everything else."""
    kind = kind_of(dossier) if dossier.is_application else None
    requirements = list(kind.requirements.all()) if kind else []
    known = {r.pk for r in requirements}
    skipped = dossier.data.get("not_needed", {})
    rows = [
        {
            "requirement": r,
            "id": str(r.pk),
            "name": r.name,
            "files": [f for f in files if f.requirement_id == r.pk],
            "not_needed": skipped.get(str(r.pk), ""),
        }
        for r in requirements
    ]
    rest = [f for f in files if f.requirement_id not in known]
    name = "Weitere Unterlagen" if dossier.is_application else "Skizzen, Pläne und Fotos"
    return [*rows, {"requirement": None, "id": "", "name": name, "files": rest, "not_needed": ""}]


def check(dossier, files):
    missing, unclear, done = [], [], []
    if dossier.is_application and not kind_of(dossier):
        missing.append(Point("Wählen Sie, was Sie planen.", "was", "art", blocks=True))
    for name, title, entry in steps.entries(dossier):
        before = len(missing) + len(unclear)
        for q in entry.answered:
            for anchor, text in q.errors:
                missing.append(Point(text, name, anchor, blocks=True))
            if q.spec["useful"] and not q.filled:
                unclear.append(Point(q.spec["useful"], name, q.anchor))
        for q in entry.questions:
            if not q.shown:
                missing += [Point(text, name, anchor, blocks=True) for anchor, text in q.errors]
        if len(missing) + len(unclear) == before:
            done.append(title)

    for slot in slots(dossier, files):
        r = slot["requirement"]
        anchor = f"unterlage-{slot['id'] or 'weitere'}"
        for file in slot["files"]:
            if not file.is_complete:
                text = f"«{file.name}» ist nicht ganz angekommen. Laden Sie die Datei nochmals hoch."
                missing.append(Point(text, "unterlagen", anchor))
            for text in hints(file, r):
                unclear.append(Point(f"«{file.name}»: {text}", "unterlagen", anchor))
        if not r or any(f.is_complete for f in slot["files"]):
            continue
        helper = f"Wer hilft: {r.who_helps}." if r.who_helps else ""
        if slot["not_needed"]:
            text = f"{r.name}: Sie schreiben, das brauche es nicht. Die Bauverwaltung schaut es an."
            unclear.append(Point(text, "unterlagen", anchor))
        elif r.needed == Requirement.Needed.ALWAYS:
            missing.append(Point(f"Es fehlt: {r.name}.", "unterlagen", anchor, helper))
        else:
            text = f"{r.name}: Je nach Vorhaben nötig. Fragen Sie im Zweifel die Bauverwaltung."
            unclear.append(Point(text, "unterlagen", anchor, helper))
    if dossier.is_application and precheck.stored(dossier) and precheck.is_offered():
        if precheck.is_outdated(dossier):
            text = "Ort oder Art des Vorhabens haben sich geändert. Die Vorprüfung passt nicht mehr dazu."
            unclear.append(Point(text, precheck.STEP, "inhalt-vorpruefung"))
        else:
            done.append(precheck.TITLE)
    if not dossier.is_application and not files:
        unclear.append(Point("Eine Skizze oder ein Foto hilft beim Antworten.", "unterlagen", "unterlage-weitere"))
    return {"missing": missing, "unclear": unclear, "done": done, "blocked": [p for p in missing if p.blocks]}


def hints(file, requirement=None):
    """What a machine can see in a file. Always a hint, never a reason to refuse it."""
    info = file.info
    problem = {
        "encrypted": "Die Datei ist mit einem Passwort geschützt. Speichern Sie sie ohne Passwort.",
        "broken": "Wir konnten die Datei nicht öffnen. Schauen Sie nach, ob sie bei Ihnen aufgeht.",
        "slow": "Die Datei ist sehr umfangreich, wir konnten sie nicht prüfen.",
    }.get(info.get("problem"))
    if problem:
        return [problem]
    found = []
    if requirement and requirement.is_plan and info.get("pages") and not info.get("scales"):
        found.append("Wir haben keinen Massstab gefunden. Schauen Sie nach, ob er auf dem Plan steht.")
    if info.get("small"):
        found.append("Das Bild ist klein. Lässt sich alles gut erkennen?")
    return found


def seen(file):
    """What was read, in one line: "2 Seiten, A3, Massstab 1:100"."""
    info = file.info
    parts = []
    if info.get("pages"):
        parts.append(f"{info['pages']} Seite{'n' if info['pages'] != 1 else ''}")
    parts += info.get("formats", [])
    if info.get("scales"):
        parts.append(f"Massstab {', '.join(info['scales'])}")
    if info.get("pixels"):
        parts.append(f"{info['pixels'][0]} × {info['pixels'][1]} Bildpunkte")
    return ", ".join(parts)
