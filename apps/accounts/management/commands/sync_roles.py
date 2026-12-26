from django.core.management.base import BaseCommand

from apps.accounts.roles import sync_roles


class Command(BaseCommand):
    help = "Create or update preset role groups without removing manual administrator changes."

    def handle(self, *args, **options):
        for name, created, added, skipped in sync_roles():
            state = "erstellt" if created else "geprüft"
            self.stdout.write(f"{name}: {state} ({added} Rechte hinzugefügt, {skipped} noch nicht vorhanden)")
