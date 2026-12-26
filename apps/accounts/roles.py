"""The preset roles. The AppConfig of each app says which it brings and what each role may do in it.

Roles are written down in `roles`, permissions in `role_permissions`, see apps/core/registration.py.
"""

from django.contrib.auth.models import Group, Permission
from django.db import transaction

from apps.core.registration import declared

from .models import RoleMeta


def _presets():
    """The roles of all apps, each with the permissions that any app declares for it."""
    presets = {role["slug"]: {**role, "permissions": []} for _, roles in declared("roles") for role in roles}
    for _, permissions in declared("role_permissions"):
        for slug, names in permissions.items():
            presets[slug]["permissions"] += names
    return sorted(presets.values(), key=lambda role: role["position"])


ROLE_PRESETS = _presets()

ROLE_DESCRIPTIONS = {preset["name"]: preset["description"] for preset in ROLE_PRESETS}


def _resolve_permission(spec):
    app_label, _, codename = spec.partition(".")
    return Permission.objects.filter(content_type__app_label=app_label, codename=codename).first()


@transaction.atomic
def sync_roles():
    """Create or update preset role groups without undoing manual administrator edits."""
    summary = []
    for preset in ROLE_PRESETS:
        group, created = Group.objects.get_or_create(name=preset["name"])
        meta, _ = RoleMeta.objects.get_or_create(
            group=group,
            defaults={
                "slug": preset["slug"],
                "description": preset["description"],
                "synced_permissions": [],
            },
        )
        if not meta.description:
            meta.description = preset["description"]
        synced = set(meta.synced_permissions or [])
        added = 0
        skipped = 0
        for spec in preset["permissions"]:
            if spec in synced:
                # Already synced once; do not re-add if an administrator removed it by hand.
                continue
            perm = _resolve_permission(spec)
            if perm is None:
                skipped += 1
                continue
            group.permissions.add(perm)
            synced.add(spec)
            added += 1
        meta.synced_permissions = sorted(synced)
        meta.description = preset["description"]
        meta.save(update_fields=["description", "synced_permissions"])
        summary.append((group.name, created, added, skipped))
    return summary
