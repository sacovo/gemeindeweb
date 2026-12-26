from datetime import datetime, time

from django.utils import timezone

from apps.core.loading import redirect, to_date

from .models import Business, Session


def load_politics(source):
    data = source.read("politics", {})
    for row in data.get("sessions", []):
        start = timezone.make_aware(datetime.combine(to_date(row.pop("date")), time.fromisoformat(row.pop("time"))))
        old = row.pop("old", "")
        obj, _ = Session.objects.update_or_create(starts_at=start, defaults=row)
        redirect(old, obj)
    for row in data.get("business", []):
        old, documents, sessions = row.pop("old", ""), row.pop("documents", []), row.pop("sessions", [])
        row["date"] = to_date(row["date"])
        row.setdefault("personal_data", "no")
        obj, _ = Business.objects.update_or_create(number=row.pop("number"), defaults=row)
        obj.documents.all().delete()
        for doc in documents:
            obj.documents.create(**{"personal_data": "no", **doc})
        obj.sessions.set(Session.objects.filter(starts_at__date__in=[to_date(s) for s in sessions]))
        redirect(old, obj)
