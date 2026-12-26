from django.conf import settings
from django.core.checks import Warning, register
from django.db import DatabaseError

from apps.forms import crypto


@register()
def check_key(app_configs, **kwargs):
    """Without the key the module still shows free times, but nobody can send a request."""
    if settings.DEMO_FOLDER or crypto.available():
        return []
    from apps.core.modules import is_enabled

    try:
        used = is_enabled("rooms")
    except DatabaseError:
        return []
    return [Warning("The rooms module needs FORMS_KEY to accept requests.", id="rooms.W001")] if used else []
