"""The public demo stores no dossier. What people type stays in the cache for an hour, files are never kept."""

from django.core.cache import cache

from .models import Dossier, DossierFile, hashed

SECONDS = 60 * 60
FIELDS = ["level", "reference", "status", "token_hash", "delete_on", "link_until", "submitted_at", "created_at"]


def _key(token):
    return f"permits:demo:{hashed(token)}"


def save(dossier):
    state = {name: getattr(dossier, name) for name in FIELDS}
    state["data"] = dossier.data
    state["files"] = [
        {
            "id": f.id,
            "name": f.name,
            "info": f.info,
            "size": f.size,
            "sha256": f.sha256,
            "content_type": f.content_type,
            "requirement_id": f.requirement_id,
            "is_sent": f.is_sent,
        }
        for f in dossier.demo_files
    ]
    cache.set(_key(dossier.token), state, SECONDS)


def load(token):
    state = cache.get(_key(token))
    if not state:
        return None
    dossier = Dossier(**{name: state[name] for name in FIELDS})
    dossier.token, dossier.data = token, state["data"]
    dossier.demo_files = []
    for row in state["files"]:
        file = DossierFile(is_complete=True, **{k: v for k, v in row.items() if k not in ("name", "info")})
        file.name, file.info = row["name"], row["info"]
        dossier.demo_files.append(file)
    return dossier


def remove(dossier):
    cache.delete(_key(dossier.token))
