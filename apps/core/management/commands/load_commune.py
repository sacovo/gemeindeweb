"""Load the content of a commune from a folder of JSON files. Safe to run again."""

import json
from datetime import date, datetime, time, timedelta
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone
from django.utils.text import slugify

from apps.core.models import LegacyRedirect, OpeningHours, SiteConfig
from apps.directory.models import Department
from apps.news.models import Article, Event
from apps.notices.models import Notice
from apps.politics.models import Business, Session
from apps.search import engine
from apps.search.models import Synonym
from apps.services.models import Service, Topic
from apps.waste.models import CollectionDate, Schedule, WasteType, Zone


def to_date(value):
    """ISO date, or a number of days relative to today for examples."""
    return timezone.localdate() + timedelta(days=value) if isinstance(value, int) else date.fromisoformat(value)


def to_slug(text):
    return slugify(engine.fold(text))[:100]


class Command(BaseCommand):
    help = __doc__

    def add_arguments(self, parser):
        parser.add_argument("folder")

    def handle(self, folder, **options):
        self.folder = Path(folder)
        if not (self.folder / "site.json").exists():
            raise CommandError(f"{folder}/site.json not found")
        with transaction.atomic():
            for step in (
                "site",
                "departments",
                "topics",
                "services",
                "waste",
                "politics",
                "notices",
                "news",
                "events",
                "synonyms",
            ):
                getattr(self, step)(self.read(step))
        engine.rebuild()
        self.stdout.write(self.style.SUCCESS(f"{SiteConfig.load()} geladen"))

    def read(self, name):
        path = self.folder / f"{name}.json"
        return json.loads(path.read_text()) if path.exists() else ({} if name in ("site", "waste", "politics") else [])

    def redirect(self, old, obj):
        if old:
            LegacyRedirect.objects.update_or_create(old_path=old, defaults={"new_path": obj.get_absolute_url()})

    def site(self, data):
        hours = data.pop("hours", [])
        site, _ = SiteConfig.objects.update_or_create(pk=1, defaults=data)
        site.hours.all().delete()
        for weekday, opens, closes in hours:
            OpeningHours.objects.create(
                site=site, weekday=weekday, opens=time.fromisoformat(opens), closes=time.fromisoformat(closes)
            )

    def departments(self, rows):
        for row in rows:
            old = row.pop("old", "")
            obj, _ = Department.objects.update_or_create(slug=row.pop("slug", to_slug(row["name"])), defaults=row)
            self.redirect(old, obj)

    def topics(self, rows):
        for i, row in enumerate(rows):
            old = row.pop("old", "")
            obj, _ = Topic.objects.update_or_create(
                slug=row.pop("slug", to_slug(row["name"])), defaults={"position": i, **row}
            )
            self.redirect(old, obj)

    def services(self, rows):
        for row in rows:
            old, topics, dep = row.pop("old", ""), row.pop("topics", []), row.pop("department", None)
            row["department"] = Department.objects.filter(slug=dep).first() if dep else None
            obj, _ = Service.objects.update_or_create(slug=row.pop("slug", to_slug(row["title"])), defaults=row)
            obj.topics.set(Topic.objects.filter(slug__in=topics))
            self.redirect(old, obj)

    def waste(self, data):
        for row in data.get("zones", []):
            Zone.objects.update_or_create(slug=to_slug(row["name"]), defaults=row)
        for row in data.get("types", []):
            old = row.pop("old", "")
            obj, _ = WasteType.objects.update_or_create(slug=to_slug(row["name"]), defaults=row)
            self.redirect(old, obj)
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

    def politics(self, data):
        for row in data.get("sessions", []):
            start = timezone.make_aware(datetime.combine(to_date(row.pop("date")), time.fromisoformat(row.pop("time"))))
            old = row.pop("old", "")
            obj, _ = Session.objects.update_or_create(starts_at=start, defaults=row)
            self.redirect(old, obj)
        for row in data.get("business", []):
            old, documents, sessions = row.pop("old", ""), row.pop("documents", []), row.pop("sessions", [])
            row["date"] = to_date(row["date"])
            obj, _ = Business.objects.update_or_create(number=row.pop("number"), defaults=row)
            obj.documents.all().delete()
            for doc in documents:
                obj.documents.create(**doc)
            obj.sessions.set(Session.objects.filter(starts_at__date__in=[to_date(s) for s in sessions]))
            self.redirect(old, obj)

    def notices(self, rows):
        Notice.objects.filter(is_example=True).delete()
        for row in rows:
            for key in ("published_on", "deadline", "public_until"):
                if key in row:
                    row[key] = to_date(row[key])
            notice = Notice(is_published=True, is_example=True, **row)
            notice.full_clean()
            notice.save()

    def news(self, rows):
        for row in rows:
            old, row["published_on"] = row.pop("old", ""), to_date(row["published_on"])
            obj, _ = Article.objects.update_or_create(
                title=row.pop("title"), published_on=row.pop("published_on"), defaults=row
            )
            self.redirect(old, obj)

    def events(self, rows):
        for row in rows:
            old = row.pop("old", "")
            row["ends_on"] = to_date(row["ends_on"]) if row.get("ends_on") is not None else None
            obj, _ = Event.objects.update_or_create(
                title=row.pop("title"), starts_on=to_date(row.pop("starts_on")), defaults=row
            )
            self.redirect(old, obj)

    def synonyms(self, rows):
        for term, meanings in rows:
            Synonym.objects.update_or_create(term=term, defaults={"meanings": meanings})
