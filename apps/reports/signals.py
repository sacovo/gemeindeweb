from django.db import transaction
from django.db.models.signals import post_save
from django.dispatch import receiver

from apps.core.models import SiteConfig
from apps.search.tasks import index

from .models import Category


@receiver(post_save, sender=SiteConfig)
@receiver(post_save, sender=Category)
def show_page_in_search(sender, raw=False, **kwargs):
    """The page appears in the search as soon as the module is switched on, with the names of the categories."""
    if not raw:
        transaction.on_commit(lambda: index.delay("reports.reportsettings", 1), robust=True)
