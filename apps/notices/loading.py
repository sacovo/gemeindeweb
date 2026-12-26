from apps.core.loading import to_date

from .models import Notice


def load_notices(source):
    Notice.objects.filter(is_example=True).delete()
    for row in source.read("notices"):
        for key in ("published_on", "deadline", "public_until"):
            if key in row:
                row[key] = to_date(row[key])
        notice = Notice(is_published=True, is_example=True, **row)
        notice.full_clean()
        notice.save()
