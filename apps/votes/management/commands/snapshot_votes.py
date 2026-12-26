import json
from datetime import date, timedelta
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from apps.votes.importer import ImportPayloadError
from apps.votes.snapshot import FILE, build


class Command(BaseCommand):
    help = "Schreibt die echten Resultate der Beispielgemeinde in den Ordner einer Demo (votes_bfs.json)."

    def add_arguments(self, parser):
        parser.add_argument("folder", help="Ordner mit site.json, zum Beispiel demo/musterwil")
        parser.add_argument("--since", type=date.fromisoformat, help="Erster Tag (YYYY-MM-DD). Standard: vor 2 Jahren.")

    def handle(self, folder, since=None, **options):
        site = json.loads((Path(folder) / "site.json").read_text())
        number, name = site.get("bfs_number"), site.get("example_place")
        if not number or not name:
            raise CommandError("In site.json fehlen bfs_number und example_place.")
        since = since or timezone.localdate() - timedelta(days=2 * 365)
        try:
            snapshot = build(number, name, since, log=self.stdout.write)
        except ImportPayloadError as error:
            raise CommandError(f"Nichts geändert. {error}") from error
        path = Path(folder) / FILE
        path.write_text(json.dumps(snapshot, ensure_ascii=False, indent=1) + "\n")
        self.stdout.write(self.style.SUCCESS(f"{len(snapshot['files'])} Dateien des BFS in {path}"))
