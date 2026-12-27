"""Categories and invented reports for load_commune."""

from datetime import datetime, time, timedelta

from django.utils import timezone

from apps.core.loading import switch_on, to_date
from apps.directory.models import Department
from apps.geo import maps
from apps.services.models import Service

from . import services
from .models import Category, Report, ReportSettings, hashed, new_token


def load_reports(source):
    data = source.read("reports", {})
    if not data:
        return
    switch_on("reports")
    conf = data["settings"]
    conf["service"] = Service.objects.filter(slug=conf.pop("service", "")).first()
    conf["department"] = Department.objects.filter(slug=conf.pop("department", "")).first()
    conf["not_ours"] = "\n".join(conf.get("not_ours", []))
    ReportSettings.objects.update_or_create(pk=1, defaults=conf)
    categories = {}
    for position, row in enumerate(data["categories"]):
        key, name = row.pop("key"), row.pop("name")
        row["department"] = Department.objects.filter(slug=row.pop("department", "")).first()
        categories[key], _ = Category.objects.update_or_create(name=name, defaults={"position": position, **row})
    if not Report.objects.exists():
        for row in data.get("reports", []):
            _report(row, categories)


def _report(row, categories):
    conf, area, day = ReportSettings.load(), maps.Area.load(), to_date(row["day"])
    at = timezone.make_aware(datetime.combine(day, time.fromisoformat(row.get("time", "09:00"))))
    report = Report(
        category=categories[row["category"]],
        status=row.get("status", "new"),
        is_public=row.get("is_public", True),
        public_text=row.get("public_text", ""),
        answer=row.get("answer", ""),
        seen_count=row.get("seen", 0),
        created_at=at,
        contact_until=day + timedelta(days=conf.contact_days),
    )
    if "place" in row and area:
        report.east, report.north = row["place"]
        report.street = area.street(report.east, report.north)
    if "closed" in row:
        report.closed_on = to_date(row["closed"])
        report.delete_on = report.closed_on + timedelta(days=conf.keep_days)
    # The public demo has no admin and stores nothing about people, also nothing invented.
    if services.can_store():
        report.renew_link()
        report.data = {"text": row.get("text") or row.get("public_text", ""), "place": row.get("words", "")}
        report.all_contact = row.get("contact", {})
    else:
        report.token_hash = hashed(new_token())
    report.save()
