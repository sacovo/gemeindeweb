from django.core.management.base import BaseCommand

from apps.pii import model
from apps.pii.models import Hint
from apps.pii.tasks import scan


class Command(BaseCommand):
    help = "Lists public content that probably contains personal data although the answer is missing or 'Nein'."

    def handle(self, **options):
        if not model.installed():
            self.stdout.write("Ohne Sprachmodell, nur mit festen Regeln.")
        checked = {}
        for obj, hint in scan():
            checked[obj._meta.label_lower, obj.pk] = hint
            if hint.is_open:
                # Number and counts, not the title: titles often contain names, and this output may end in a log.
                self.stdout.write(f"{obj._meta.verbose_name} {obj.pk}: {hint.summary()}")
        self.stdout.write(f"{len(checked)} geprüft, {Hint.objects.open().count()} zum Nachsehen.")
