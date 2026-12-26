"""What an app brings along. It says so in its AppConfig, so that a new app is not added to any shared list.

All attributes are optional, and names are written out with their full path:

    content_models = ["Building"]           emptied by `load_commune --reset`, with everything that points to them
    content_loader = "apps.rooms.loading.load_rooms"
                                            called by load_commune with a Source, see apps/core/loading.py
    load_after = ["apps.school"]            only if it needs content of an app further down in INSTALLED_APPS
    before_reset = "apps.pages.loading.remove_files"
                                            for what TRUNCATE does not remove, such as files
    assistant = "apps.rooms.assistant"      tools for AI assistants, see apps/mcp/tools.py
    roles = [{"slug", "position", "name", "description"}]
    role_permissions = {"raeume": ["rooms.view_booking"]}
                                            what the roles may do, see apps/accounts/roles.py
    beat_schedule = {"rooms-nightly": {"task", "schedule"}}
                                            what runs at a certain time, like CELERY_BEAT_SCHEDULE

Shared code goes through the apps in the order of INSTALLED_APPS.
"""

from importlib import import_module

from django.apps import apps


def declared(name):
    """[(app config, value)] of the apps that have this attribute."""
    return [(config, getattr(config, name)) for config in apps.get_app_configs() if hasattr(config, name)]


def declared_modules(name):
    return [import_module(path) for _, path in declared(name)]


def in_loading_order():
    """[(app config, content_loader)], each after the apps in its load_after."""
    waiting, ordered = declared("content_loader"), []
    while waiting:
        names = {config.name for config, _ in waiting}
        ready = next((e for e in waiting if names.isdisjoint(getattr(e[0], "load_after", ()))), None)
        if ready is None:
            raise ValueError(f"load_after goes in a circle: {', '.join(sorted(names))}")
        waiting.remove(ready)
        ordered.append(ready)
    return ordered
