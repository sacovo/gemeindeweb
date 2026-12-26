from django.db import transaction
from django.db.models.signals import post_delete, post_save
from django.dispatch import receiver

from .tasks import index


@receiver([post_save, post_delete])
def update_index(sender, instance, raw=False, **kwargs):
    if raw or not hasattr(sender, "search_document"):
        return
    label, pk = sender._meta.label_lower, instance.pk
    transaction.on_commit(lambda: index.delay(label, pk), robust=True)
