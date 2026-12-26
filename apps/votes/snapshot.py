"""Official results in a file, for a demo that has to start without network.

The file keeps the field names and numbers of the Federal Statistical Office and goes through the same import and
the same checks as a download. It is an extract: one commune, its canton and Switzerland.
"""

import json
import time

from django.db import transaction
from django.utils import timezone

from .importer import (
    ImportPayloadError,
    _find_commune_in_vorlage,
    discover_resources,
    http_fetch,
    import_vote_payload,
)
from .models import DATASETS, Proposal, VoteSource

FILE = "votes_bfs.json"
KINDS = ((VoteSource.Kind.NATIONAL, Proposal.Level.NATIONAL), (VoteSource.Kind.CANTONAL, Proposal.Level.CANTONAL))
LICENCE = (
    "Nicht unter der EUPL dieses Repositorys. Es gelten die Nutzungsbedingungen von opendata.swiss: freie Nutzung, "
    "Quellenangabe mit Autor, Titel und Link, kommerzielle Nutzung nur mit Bewilligung des BFS (poku@bfs.admin.ch)."
)


def _german(vorlage):
    titles = [t for t in vorlage.get("vorlagenTitel") or [] if t.get("langKey") == "de"]
    return titles or vorlage.get("vorlagenTitel")


def extract(payload, number, level):
    """The part of an official file that concerns one commune. None if its canton did not vote."""
    head = {key: payload.get(key) for key in ("abstimmtag", "timestamp")}
    if level == Proposal.Level.NATIONAL:
        proposals = []
        for vorlage in payload["schweiz"]["vorlagen"]:
            canton, commune = _find_commune_in_vorlage(vorlage, number, is_national=True)
            if not commune:
                raise ImportPayloadError(f"{head['abstimmtag']}: Die Gemeinde {number} fehlt.")
            place = {key: canton[key] for key in ("geoLevelnummer", "geoLevelname", "resultat")}
            proposals.append(
                {**vorlage, "vorlagenTitel": _german(vorlage), "kantone": [{**place, "gemeinden": [commune]}]}
            )
        return {**head, "schweiz": {"geoLevelname": "Schweiz", "vorlagen": proposals}}
    for canton in payload["kantone"]:
        proposals = []
        for vorlage in canton.get("vorlagen") or []:
            commune = _find_commune_in_vorlage(vorlage, number, is_national=False)[1]
            if commune:
                rest = {key: value for key, value in vorlage.items() if key not in ("bezirke", "zaehlkreise")}
                proposals.append({**rest, "vorlagenTitel": _german(vorlage), "gemeinden": [commune]})
        if proposals:
            place = {key: canton[key] for key in ("geoLevelnummer", "geoLevelname")}
            return {**head, "kantone": [{**place, "vorlagen": proposals}]}
    return None


def _problem(payload, number, level):
    """Try the import without keeping anything."""
    with transaction.atomic():
        day, stats = import_vote_payload(payload, number, level)
        interim = any(p.is_interim for p in day.proposals.filter(level=level, source=Proposal.Source.BFS))
        transaction.set_rollback(True)
    if stats["quarantined"] or stats["skipped"]:
        return "Zahlen nicht plausibel"
    return "noch nicht ausgezählt" if interim else ""


def build(number, name, since, *, fetcher=http_fetch, delay=0.5, log=print):
    """Fetch all vote days from a date on. One request per file, and only when somebody starts it."""
    files = []
    for kind, level in KINDS:
        for day, url in discover_resources(kind, fetcher=fetcher):
            if not since <= day <= timezone.localdate():
                continue
            time.sleep(delay)
            payload = extract(fetcher(url)[1], number, level)
            if not payload:
                continue
            if problem := _problem(payload, number, level):
                log(f"{day} {level}: weggelassen, {problem}")
                continue
            files.append({"level": str(level), "url": url, "data": payload})
    if not files:
        raise ImportPayloadError("Keine Resultate gefunden.")
    return {
        "source": "Bundesamt für Statistik (BFS), opendata.swiss",
        "datasets": {str(level): DATASETS[level] for _, level in KINDS},
        "licence": LICENCE,
        "note": f"Echte Resultate, Auszug für {name} (BFS-Nummer {number}). Zahlen und Feldnamen unverändert.",
        "fetched_on": timezone.localdate().isoformat(),
        "bfs_number": number,
        "files": files,
    }


def load(path):
    """Import the file, if there is one. Never uses the network."""
    if not path.exists():
        return
    snapshot = json.loads(path.read_text())
    for entry in snapshot["files"]:
        import_vote_payload(entry["data"], snapshot["bfs_number"], entry["level"], source_url=entry["url"])
