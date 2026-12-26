from django.core.management.base import BaseCommand, CommandError

from apps.pii import model


class Command(BaseCommand):
    help = "Downloads the optional language model (about 100 MB) or checks its files. Nothing else ever downloads it."

    def add_arguments(self, parser):
        parser.add_argument("action", choices=["fetch", "check"])

    def handle(self, action, **options):
        if action == "fetch":
            try:
                model.fetch()
            except (OSError, ValueError) as error:
                raise CommandError(f"Nicht geladen: {error}") from error
        wrong = model.verify()
        if wrong:
            raise CommandError(f"Fehlt oder ist nicht die erwartete Datei: {', '.join(wrong)}")
        self.stdout.write(f"{model.REPOSITORY} {model.REVISION[:8]} in {model.folder()} ist in Ordnung.")
        if not model.installed():
            self.stdout.write("Es fehlen noch die Pakete: uv sync --extra pii")
