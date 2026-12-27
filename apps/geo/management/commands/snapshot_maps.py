import json
from pathlib import Path
from urllib.parse import urlencode

from django.core.management.base import BaseCommand, CommandError

from apps.geo import client, maps


class Command(BaseCommand):
    help = "Speichert die Karten der Beispielgemeinde im Ordner einer Demo. Der Ausschnitt steht in maps.json."

    def add_arguments(self, parser):
        parser.add_argument("folder", help="Ordner mit maps.json, zum Beispiel demo/musterwil")

    def handle(self, folder, **options):
        folder = Path(folder)
        for sheet in json.loads((folder / "maps.json").read_text())["sheets"]:
            west, south, east, north = sheet["box"]
            scale = maps.SCALES[sheet["level"]]
            size = round((east - west) / scale), round((north - south) / scale)
            query = urlencode(maps.question(sheet["box"], size, maps.layer(sheet["level"])))
            try:
                # Not client.fetch: that one refuses as long as a demo is loaded.
                answer = client._send(client.MAPS, f"/?{query}", client.HEADERS, 30, 10_000_000)
                content = maps.read_answer(answer.body)
            except (client.SourceError, OSError) as error:
                raise CommandError(f"Keine Karte erhalten: {error}") from error
            (folder / "geo" / sheet["file"]).write_bytes(content)
            self.stdout.write(self.style.SUCCESS(f"{sheet['file']}: {len(content) // 1024} KB"))
