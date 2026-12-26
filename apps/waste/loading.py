from apps.core.loading import redirect, to_date, to_slug

from .models import CollectionDate, Schedule, WasteType, Zone


def load_waste(source):
    data = source.read("waste", {})
    for row in data.get("zones", []):
        Zone.objects.update_or_create(slug=to_slug(row["name"]), defaults=row)
    for row in data.get("types", []):
        old = row.pop("old", "")
        obj, _ = WasteType.objects.update_or_create(slug=to_slug(row["name"]), defaults=row)
        redirect(old, obj)
    CollectionDate.objects.all().delete()
    Schedule.objects.all().delete()
    for row in data.get("schedules", []):
        schedule = Schedule.objects.create(
            waste_type=WasteType.objects.get(slug=row["type"]),
            zone=Zone.objects.filter(slug=row.get("zone")).first(),
            weekday=row["weekday"],
            starts_on=to_date(row["from"]),
            ends_on=to_date(row["to"]),
        )
        for original, new, reason in row.get("exceptions", []):
            schedule.exceptions.create(original_date=original, new_date=new, reason=reason)
        schedule.refresh_from_db()
        schedule.generate()
    for row in data.get("dates", []):
        for day in row["on"]:
            CollectionDate.objects.create(
                date=to_date(day),
                waste_type=WasteType.objects.get(slug=row["type"]),
                zone=Zone.objects.filter(slug=row.get("zone")).first(),
                note=row.get("note", ""),
            )
