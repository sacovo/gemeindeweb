from apps.core.loading import to_date, to_slug
from apps.directory.loading import department
from apps.services.models import Service

from .models import FormDefinition


def load_forms(source):
    """Conditions name an earlier field by its label: ["Wo?", "Andere"]."""
    for row in source.read("forms"):
        services, fields = row.pop("services", []), row.pop("fields")
        row["department"] = department(row.get("department"))
        for key in ("open_from", "open_until"):
            if key in row:
                row[key] = to_date(row[key])
        values = {"personal_data": "no", "is_published": True, **row}
        obj, _ = FormDefinition.objects.update_or_create(slug=to_slug(row["title"]), defaults=values)
        obj.fields.all().delete()
        known = {}
        for i, field in enumerate(fields):
            parent, value = field.pop("show_if", (None, ""))
            field["options"] = "\n".join(field.get("options", []))
            entry = obj.fields.model(
                form=obj, position=i, show_if=known[parent] if parent else None, show_if_value=value, **field
            )
            entry.full_clean()
            entry.save()
            known[entry.label] = entry
        Service.objects.filter(slug__in=services).update(form=obj)
