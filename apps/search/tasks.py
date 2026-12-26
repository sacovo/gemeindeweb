from celery import shared_task
from django.apps import apps

from . import engine


@shared_task
def index(label, pk):
    engine.index_object(apps.get_model(label), pk)


@shared_task
def rebuild():
    engine.rebuild()
