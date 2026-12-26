"""Load the content of a commune from a folder of JSON files. Safe to run again."""

from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction
from django.utils.module_loading import import_string

from apps.core.loading import Source
from apps.core.models import SiteConfig
from apps.core.registration import declared, in_loading_order
from apps.search import engine


class Command(BaseCommand):
    help = __doc__

    def add_arguments(self, parser):
        parser.add_argument("folder")
        parser.add_argument("--reset", action="store_true", help="Delete all content first. Page addresses stay.")

    def handle(self, folder, reset=False, **options):
        source = Source(folder)
        if not (source.folder / "site.json").exists():
            raise CommandError(f"{folder}/site.json not found")
        with transaction.atomic():
            if reset:
                self.delete_content()
            for _, loader in in_loading_order():
                import_string(loader)(source)
        engine.rebuild()
        self.stdout.write(self.style.SUCCESS(f"{SiteConfig.load()} geladen"))

    def delete_content(self):
        """Numbering starts again as well, so that links to a demo survive its nightly reset."""
        for _, clean_up in declared("before_reset"):
            import_string(clean_up)()
        models = [config.get_model(name) for config, names in declared("content_models") for name in names]
        tables = ", ".join(connection.ops.quote_name(m._meta.db_table) for m in models)
        with connection.cursor() as cursor:
            cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
            # The order does not matter: all tables are emptied at once, with whatever points to them.
            cursor.execute(f"TRUNCATE {tables} RESTART IDENTITY CASCADE")
