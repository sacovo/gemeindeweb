from datetime import date

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from apps.core.models import SiteConfig
from apps.votes.importer import sync_votes


class Command(BaseCommand):
    help = "Importiert eidgenössische und kantonale Abstimmungsresultate vom BFS (opendata.swiss)."

    def add_arguments(self, parser):
        parser.add_argument("--bfs", type=int, help="BFS-Gemeindenummer (Standard: aus den Seiteneinstellungen).")
        parser.add_argument("--history", action="store_true", help="Alle verfügbaren vergangenen Abstimmungen laden.")
        parser.add_argument("--limit", type=int, default=2, help="Anzahl neuster Abstimmungstage (ohne --history).")
        parser.add_argument("--date", help="Nur einen Abstimmungstag laden (YYYY-MM-DD).")
        parser.add_argument("--delay", type=float, default=0.3, help="Wartezeit in Sekunden zwischen Dateien.")
        parser.add_argument("--force", action="store_true", help="Auch bereits definitive Tage erneut abrufen.")

    def handle(self, *args, **options):
        if settings.DEMO_FOLDER:
            self.stdout.write("Im Demo-Modus (DEMO_FOLDER gesetzt) werden keine Bundesdaten abgerufen.")
            return
        bfs = options["bfs"] or SiteConfig.load().bfs_number
        if not bfs:
            raise CommandError("Keine BFS-Nummer gesetzt. Bitte --bfs angeben oder in den Einstellungen pflegen.")
        target_date = None
        if options["date"]:
            try:
                target_date = date.fromisoformat(options["date"])
            except ValueError as exc:
                raise CommandError("Ungültiges Datum. Erwartet: YYYY-MM-DD.") from exc

        summary = sync_votes(
            bfs,
            history=options["history"],
            limit=options["limit"],
            target_date=target_date,
            delay=options["delay"],
            force=options["force"],
        )
        msg = (
            f"BFS {bfs}: {summary['created']} neu, {summary['updated']} aktualisiert, "
            f"{summary['quarantined']} zurückgehalten, {summary['not_modified']} unverändert, "
            f"{summary['skipped']} übersprungen."
        )
        self.stdout.write(self.style.SUCCESS(msg) if not summary["errors"] else self.style.WARNING(msg))
        for err in summary["errors"]:
            self.stderr.write(err)
