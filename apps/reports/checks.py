from django.conf import settings
from django.core.checks import Warning, register
from django.db import DatabaseError

from apps.forms import crypto


@register()
def check_key(app_configs, **kwargs):
    """Without the key the module still shows reports, but nobody can send one."""
    if settings.DEMO_FOLDER or crypto.available():
        return []
    from apps.core.modules import is_enabled

    try:
        used = is_enabled("reports")
    except DatabaseError:
        return []
    return [Warning("The reports module needs FORMS_KEY to accept reports.", id="reports.W001")] if used else []
