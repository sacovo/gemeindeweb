"""Prepare the 3D view of one commune from open data of swisstopo. Runs in its own container, about once a year.

docker compose run --rm view3d build_view3d 4082

Start it again after a failure: finished downloads are kept. Without a number it takes the one of this website.
"""

import json
import os
import shutil
import time
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from apps.view3d import data


class Command(BaseCommand):
    help = __doc__
    requires_system_checks = []

    def add_arguments(self, parser):
        parser.add_argument("number", type=int, nargs="?", help="BFS number of the commune")
        parser.add_argument("--texts", help="JSON file with description, places and start position")
        parser.add_argument("--fresh", action="store_true", help="Download everything again")
        parser.add_argument("--clean", action="store_true", help="Delete the downloads afterwards")

    def handle(self, number=None, texts=None, fresh=False, clean=False, **options):
        try:
            from apps.view3d.pipeline.build import Builder
        except ImportError as error:
            raise CommandError("Dieser Befehl läuft nur im Container «view3d», siehe README.") from error
        if not number:
            from apps.core.models import SiteConfig

            number = SiteConfig.load().bfs_number
        if not number:
            raise CommandError("Welche Gemeinde? Geben Sie die BFS-Nummer an.")
        folder = settings.VIEW3D_ROOT / str(number)
        work = folder / "work"
        # The yearly run must not find last year's downloads.
        if work.exists() and (fresh or self.is_old(work)):
            shutil.rmtree(work)
        work.mkdir(parents=True, exist_ok=True)
        started = work / "started"
        if not started.exists():
            started.touch()
        lock = work / "lock"
        try:
            descriptor = os.open(lock, os.O_CREAT | os.O_EXCL)
        except FileExistsError:
            raise CommandError(f"Läuft bereits. Falls nicht, löschen Sie {lock}.") from None
        os.close(descriptor)
        try:
            content = json.loads(Path(texts).read_text()) if texts else {}
            builder = Builder(number, settings.VIEW3D_ROOT, content, self.stdout.write, settings.BASE_DIR / "static")
            result = builder.build()
        finally:
            lock.unlink()
            for rest in folder.glob("neu-*"):
                shutil.rmtree(rest)
        archive, checksum = data.pack(result)
        data.activate(number, result.name)
        if clean:
            shutil.rmtree(work)
        self.stdout.write(self.style.SUCCESS(f"{result}\n{archive}\nSHA-256 {checksum}"))

    def is_old(self, work):
        started = work / "started"
        return not started.exists() or time.time() - started.stat().st_mtime > 30 * 86400
