from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from apps.accounts.services import reset_user_2fa


class Command(BaseCommand):
    help = "Reset the second factor and end all active sessions for a user."

    def add_arguments(self, parser):
        parser.add_argument("username")

    def handle(self, username, *args, **options):
        User = get_user_model()
        user = User.objects.filter(username=username).first()
        if user is None:
            raise CommandError(f"Benutzer «{username}» wurde nicht gefunden.")
        reset_user_2fa(user, actor=None)
        self.stdout.write(self.style.SUCCESS(f"Zweiter Faktor für «{username}» zurückgesetzt."))
