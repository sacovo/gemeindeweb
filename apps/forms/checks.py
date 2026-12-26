from django.conf import settings
from django.core.checks import Error, register
from django.core.exceptions import ImproperlyConfigured
from django.db import DatabaseError

from . import crypto


def key_problem():
    """An installation without forms needs no key. Before the first migration there is no table to ask."""
    if settings.FORMS_KEY:
        return None if crypto.available() else "FORMS_KEY is not a valid Fernet key."
    if settings.DEBUG or settings.DEMO_FOLDER:
        return None
    from .models import FormDefinition

    try:
        used = FormDefinition.objects.filter(is_published=True).exists()
    except DatabaseError:
        return None
    return "Published forms need FORMS_KEY, see README.md." if used else None


@register()
def check_key(app_configs, **kwargs):
    problem = key_problem()
    return [Error(problem, id="forms.E001")] if problem else []


def require_key():
    """Gunicorn does not run system checks, so wsgi.py asks here."""
    problem = key_problem()
    if problem:
        raise ImproperlyConfigured(problem)
