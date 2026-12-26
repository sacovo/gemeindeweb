from celery import shared_task
from django.db.models import Q
from django.utils import timezone

from apps.core.personal_data import forget_traces

from .models import Notice


@shared_task
def purge_expired():
    """Remove personal data from expired notices. They are already invisible by then."""
    expired = Notice.objects.filter(contains_personal_data=True, public_until__lt=timezone.localdate()).exclude(
        Q(applicant="") & Q(body="") & Q(location="")
    )
    count = 0
    for notice in expired:
        forget_traces(notice)
        notice.title = f"{notice.get_kind_display()} (abgelaufen)"
        notice.applicant = notice.body = notice.location = ""
        notice.is_published = False
        notice.save()
        count += 1
    return count
