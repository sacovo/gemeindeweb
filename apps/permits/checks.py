from django.conf import settings
from django.core.checks import Error, register
from django.db import DatabaseError

from apps.forms import crypto


@register()
def check_key(app_configs, **kwargs):
    """Dossiers are encrypted with FORMS_KEY. Without it the public pages say that they are not available."""
    if crypto.available() or settings.DEMO_FOLDER:
        return []
    from apps.core.modules import is_enabled

    try:
        used = is_enabled("permits")
    except DatabaseError:  # Before the first migration
        return []
    return [Error("The module permits needs FORMS_KEY, see README.md.", id="permits.E001")] if used else []
