"""For assistants (part B of the AI spec). Not reachable from outside: the branch that offers it adds the endpoint."""

from datetime import timedelta

from django.conf import settings
from django.core.cache import cache
from django.urls import reverse
from django.utils import timezone

from . import steps
from .models import PermitSettings, PreparedDraft, ProjectKind, hashed, new_token

HOURS = 24
DEMO_SECONDS = 60 * 60


def fields(level):
    """What may be prepared: [{"key", "label", "help", "type", "options"}]. Files never are."""
    names = [name for name, _ in (steps.APPLICATION if level == 2 else steps.INQUIRY)]
    specs = [spec for name in names for spec in steps.QUESTIONS.get(name, [])]
    rows = [
        {"key": s["key"], "label": s["label"], "help": s["help"], "type": s["kind"], "options": s["options"]}
        for s in specs
    ]
    if level == 2:
        kinds = [k.name for k in ProjectKind.objects.filter(is_active=True)]
        rows.insert(0, {"key": "art", "label": "Was planen Sie?", "help": "", "type": "choice", "options": kinds})
    return rows


def prepare_draft(level, values):
    """Returns {"url", "expires_at", "ignored"} for a dossier of level 1 (inquiry) or 2 (application).

    `values` is {key: text}, with the keys of fields(level); an address is {"strasse", "plz", "ort"}. Unknown keys and
    values of the wrong shape end up in "ignored". Nothing is sent to the commune: the draft waits 24 hours,
    encrypted, and only becomes a dossier when the person opens the link, looks at it and saves.

    Raises ValueError when the commune does not offer this level. The caller limits how often it is called.
    """
    if level not in (1, 2) or (level == 2 and not PermitSettings.load().offers_application):
        raise ValueError("This commune does not offer this level.")
    allowed = {row["key"]: row for row in fields(level)}
    kept, ignored = {}, []
    for key, value in dict(values).items():
        kind = allowed.get(key, {}).get("type")
        if kind == "address" and isinstance(value, dict):
            kept[key] = {part: str(value.get(part, ""))[:120] for part in ("strasse", "plz", "ort")}
        elif kind and kind != "address" and isinstance(value, str | int | float):
            kept[key] = str(value)[:5000]
        else:
            ignored.append(str(key)[:60])
    token, expires = new_token(), timezone.now() + timedelta(hours=HOURS)
    content = {"level": level, "values": kept}
    if settings.DEMO_FOLDER:
        expires = timezone.now() + timedelta(seconds=DEMO_SECONDS)
        cache.set(f"permits:prepared:{hashed(token)}", content, DEMO_SECONDS)
    else:
        draft = PreparedDraft(token_hash=hashed(token), expires_at=expires)
        draft.values = content
        draft.save()
    return {
        "url": f"{settings.SITE_URL}{reverse('permit_prepared', args=[token])}",
        "expires_at": expires,
        "ignored": ignored,
    }


def load(token):
    if settings.DEMO_FOLDER:
        return cache.get(f"permits:prepared:{hashed(token)}")
    draft = PreparedDraft.objects.filter(token_hash=hashed(token), expires_at__gt=timezone.now()).first()
    return draft.values if draft else None


def forget(token):
    cache.delete(f"permits:prepared:{hashed(token)}")
    PreparedDraft.objects.filter(token_hash=hashed(token)).delete()
