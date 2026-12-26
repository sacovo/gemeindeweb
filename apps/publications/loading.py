from apps.core.loading import to_date
from apps.notices.models import Notice

from .models import Issue
from .services import publish


def load_issues(source):
    """Issues are only published once: afterwards they cannot change."""
    for row in source.read("publications"):
        issue = Issue(date=to_date(row["date"]))
        if Issue.objects.filter(date=issue.date).exists():
            continue
        issue.save()
        issue.notices.set(Notice.objects.filter(title__in=row["notices"], is_example=True))
        publish(issue, person="Demo", backdated=True)
