"""Settings, lists and invented dossiers for load_commune."""

from django.conf import settings

from apps.core.loading import switch_on
from apps.forms import crypto
from apps.precheck import dossier as precheck
from apps.precheck import engine
from apps.services.models import Service

from . import defaults, services
from .models import Dossier, PermitSettings, ProjectKind, Requirement


def load_permits(source):
    data = source.read("permits", {})
    defaults.create(ProjectKind, Requirement)
    if not data:
        return
    switch_on("permits")
    values = data["settings"]
    values["service"] = Service.objects.filter(slug=values.pop("service", "")).first()
    PermitSettings.objects.update_or_create(pk=1, defaults=values)
    # Examples show the building office its side. The public demo has no admin and stores nothing.
    if not settings.ADMIN_ENABLED or settings.DEMO_FOLDER or not crypto.available() or Dossier.objects.exists():
        return
    for row in data.get("examples", []):
        kind = ProjectKind.objects.filter(name=row.get("kind")).first()
        dossier = services.start(row["level"], row["fields"]["email"], row["fields"], kind.pk if kind else None)
        dossier.mails.all().delete()
        with services.editing(dossier.token) as example:
            if row.get("precheck") and precheck.is_offered():
                _compare(example, kind, row["precheck"])
            services.submit(example)
        dossier.mails.all().delete()


def _compare(dossier, kind, answers):
    """Like the person did it in the step before sending."""
    site = precheck.site_of(dossier, lambda egrid: True)
    place = engine.locate(site, kind)
    entry = engine.Numbers(engine.questions(place), answers)
    fingerprint = place.zone.fingerprint() if place.zone else ""
    precheck.keep(dossier, precheck.basis_of(dossier), site, None, entry, fingerprint)
