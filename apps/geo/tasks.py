import random

from celery import shared_task
from django.utils import timezone

from apps.core.models import SiteConfig

from . import hazards, maps, register
from .models import GeoState, ParcelExtract
from .parcels import KEEP


@shared_task
def nightly():
    """Not all communes at the same minute."""
    if not GeoState.load().is_invented:
        ParcelExtract.objects.filter(fetched_at__lt=timezone.now() - KEEP).delete()
    maps.forget_old()
    if maps.is_used():
        update.apply_async(countdown=random.randint(0, 45 * 60))


@shared_task
def update():
    """Addresses, service of the canton, hazard maps. Each keeps its last good data on failure."""
    bfs, state = SiteConfig.load().bfs_number, GeoState.load()
    if state.is_invented or not bfs:
        return False
    run(bfs)
    return True


def run(bfs):
    state = GeoState.load()
    if state.bfs_number != bfs or state.is_invented:
        state = register.forget(state)
        state.bfs_number = bfs
        state.save()
    register.update(state, bfs)
    register.update_place(state, bfs)
    hazards.update(state, state.canton)
    return state
