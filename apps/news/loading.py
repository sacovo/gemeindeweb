from apps.core.loading import redirect, to_date

from .models import Article, Event


def load_news(source):
    for row in source.read("news"):
        old, row["published_on"] = row.pop("old", ""), to_date(row["published_on"])
        row.setdefault("personal_data", "no")
        obj, _ = Article.objects.update_or_create(
            title=row.pop("title"), published_on=row.pop("published_on"), defaults=row
        )
        redirect(old, obj)
    for row in source.read("events"):
        old = row.pop("old", "")
        row.setdefault("personal_data", "no")
        row["ends_on"] = to_date(row["ends_on"]) if row.get("ends_on") is not None else None
        obj, _ = Event.objects.update_or_create(
            title=row.pop("title"), starts_on=to_date(row.pop("starts_on")), defaults=row
        )
        redirect(old, obj)
