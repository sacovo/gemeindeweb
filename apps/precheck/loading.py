"""Zones and rules for load_commune, from precheck.json."""

from apps.core.loading import to_date
from apps.permits import defaults
from apps.permits.models import ProjectKind, Requirement

from . import measures
from .models import Measure, Rule, Zone


def load_precheck(source):
    data = source.read("precheck", {})
    defaults.create(ProjectKind, Requirement)
    measures.create(Measure)
    if not data:
        return
    for key, values in data.get("measures", {}).items():
        Measure.objects.filter(key=key).update(**values)
    known = {m.key: m for m in Measure.objects.all()}
    kinds = {k.name: k for k in ProjectKind.objects.all()}
    groups = {name: [kinds[k] for k in names] for name, names in data["kinds"].items()}
    for position, row in enumerate(data["zones"]):
        rules, checked = row.pop("rules"), row.pop("checked_on", None)
        zone, _ = Zone.objects.update_or_create(
            name=row.pop("name"), defaults={**row, "position": position, "is_invented": data.get("invented", False)}
        )
        zone.rules.all().delete()
        for place, values in enumerate(rules):
            group, measure = values.pop("for"), known[values.pop("measure")]
            rule = Rule(zone=zone, measure=measure, position=place, **values)
            rule.clean_fields()
            rule.clean()
            rule.save()
            rule.kinds.set(groups[group])
        if checked is not None:
            # Read again, so that numbers look the way the database keeps them.
            Zone.objects.get(pk=zone.pk).confirm(to_date(checked))
