"""Load addresses, the service of the canton and hazard maps now instead of next night."""

from django.core.management.base import BaseCommand, CommandError

from apps.core.models import SiteConfig
from apps.geo.models import Address, GeoState, HazardArea
from apps.geo.tasks import run


class Command(BaseCommand):
    help = __doc__

    def add_arguments(self, parser):
        parser.add_argument("--replace-demo", action="store_true", help="Delete invented data and load real data.")

    def handle(self, replace_demo=False, **options):
        bfs = SiteConfig.load().bfs_number
        if not bfs:
            raise CommandError("The BFS number of the commune is missing.")
        if GeoState.load().is_invented and not replace_demo:
            raise CommandError("Invented data is loaded. Use --replace-demo to replace it with real data.")
        state = run(bfs)
        self.stdout.write(f"{Address.objects.count()} addresses, {HazardArea.objects.count()} hazard areas")
        self.stdout.write(f"Service: {state.service or '-'}")
        for problem in filter(None, [state.register_error, state.service_error, state.hazards_error]):
            self.stderr.write(self.style.WARNING(problem))
