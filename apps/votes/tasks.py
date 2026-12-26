from datetime import time

from celery import shared_task
from django.conf import settings
from django.core.cache import cache
from django.utils import timezone

from apps.core.models import SiteConfig
from apps.core.modules import is_enabled

from .importer import ImportPayloadError, discover_resources, sync_votes
from .models import Proposal, VoteDay, VoteSource

POLL_START = time(11, 30)
POLL_END = time(20, 0)


def _today_is_vote_day(today):
    if VoteDay.objects.filter(date=today).exists():
        return True
    cache_key = f"votes:sunday_discovery:{today.isoformat()}"
    if cache.get(cache_key):
        return False
    cache.set(cache_key, True, timeout=3600)
    found = False
    for kind in (VoteSource.Kind.NATIONAL, VoteSource.Kind.CANTONAL):
        try:
            resources = discover_resources(kind)
        except ImportPayloadError:
            continue
        for vote_date, _url in resources:
            if vote_date >= today:
                VoteDay.objects.get_or_create(date=vote_date, defaults={"source": VoteDay.Source.BFS})
            if vote_date == today:
                found = True
    return found


def _today_already_final(today):
    qs = Proposal.objects.filter(day__date=today, source=Proposal.Source.BFS)
    return qs.exists() and not qs.filter(is_final=False).exists()


@shared_task
def sync_votes_daily():
    """Daily refresh of latest votes and upcoming voting dates."""
    if settings.DEMO_FOLDER or not is_enabled("votes"):
        return None
    site = SiteConfig.load()
    bfs = site.bfs_number
    # Results of an example commune come from a file. No copy of the demo has to ask for them on its own.
    if not bfs or site.example_place:
        return None
    return sync_votes(bfs, limit=2)


@shared_task
def poll_vote_sunday(now=None):
    """Run every 10 minutes on Sundays between 11:30 and 20:00 Zurich time."""
    if settings.DEMO_FOLDER or not is_enabled("votes"):
        return None
    site = SiteConfig.load()
    bfs = site.bfs_number
    # Results of an example commune come from a file. No copy of the demo has to ask for them on its own.
    if not bfs or site.example_place:
        return None
    local_now = timezone.localtime(now)
    if local_now.weekday() != 6 or not (POLL_START <= local_now.time() <= POLL_END):
        return None
    today = local_now.date()
    if not _today_is_vote_day(today):
        return None
    if _today_already_final(today):
        return None
    return sync_votes(bfs, target_date=today)
