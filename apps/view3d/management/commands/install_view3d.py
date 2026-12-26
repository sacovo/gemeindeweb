"""Install a data set of the 3D view that was prepared elsewhere. Needs neither GDAL nor much memory.

python manage.py install_view3d https://…/view3d-782-2026-12-26.tar.gz --sha256 …
"""

import shutil
import tempfile
import urllib.request
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from apps.view3d import data


class Command(BaseCommand):
    help = __doc__

    def add_arguments(self, parser):
        parser.add_argument("archive", help="File or https address")
        parser.add_argument("--sha256", required=True)

    def handle(self, archive, sha256, **options):
        settings.VIEW3D_ROOT.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=settings.VIEW3D_ROOT, prefix="neu-") as folder:
            path = Path(archive)
            try:
                if "://" in archive:
                    if not archive.startswith("https://"):
                        raise CommandError("Nur https-Adressen.")
                    path = Path(folder) / "archive.tar.gz"
                    with urllib.request.urlopen(archive, timeout=60) as answer, path.open("wb") as out:
                        shutil.copyfileobj(answer, out)
                manifest = data.install(path, sha256)
            except (OSError, data.DataError) as error:
                raise CommandError(str(error)) from error
        self.stdout.write(self.style.SUCCESS(f"{manifest['name']}, Stand {manifest['version']}"))
