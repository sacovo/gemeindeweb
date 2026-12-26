from datetime import timedelta

import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.notices.models import Notice
from apps.notices.tasks import purge_expired
from apps.search.engine import index_object, search

pytestmark = pytest.mark.django_db


def make(**kwargs):
    today = timezone.localdate()
    values = {
        "kind": "baugesuch",
        "title": "Neubau Carport",
        "applicant": "Familie Beispiel",
        "location": "Testweg 1",
        "display_place": "Gemeindehaus",
        "published_on": today,
        "public_until": today + timedelta(days=60),
        "is_published": True,
        **kwargs,
    }
    return Notice(**values)


def test_expired_notice_is_gone_even_without_worker(client):
    today = timezone.localdate()
    notice = make(published_on=today - timedelta(days=90), public_until=today - timedelta(days=1))
    notice.save()
    assert client.get(notice.get_absolute_url()).status_code == 404
    assert client.get(f"{notice.get_absolute_url()}frist.ics").status_code == 404
    assert "Carport" not in client.get("/mitteilungen/").content.decode()
    assert "Carport" not in client.get("/").content.decode()


def test_expired_notice_is_not_searchable_with_a_stale_index():
    notice = make()
    notice.save()
    index_object(Notice, notice.pk)
    assert search("Carport")
    from apps.search.models import SearchEntry

    SearchEntry.objects.update(visible_until=timezone.localdate() - timedelta(days=1))
    assert not search("Carport")


def test_visible_on_the_last_day(client):
    notice = make(public_until=timezone.localdate())
    notice.save()
    assert client.get(notice.get_absolute_url()).status_code == 200


def test_future_and_draft_notices_are_hidden(client):
    future = make(published_on=timezone.localdate() + timedelta(days=1))
    draft = make(is_published=False)
    for notice in (future, draft):
        notice.save()
        assert client.get(notice.get_absolute_url()).status_code == 404


def test_personal_data_needs_an_expiry_date():
    with pytest.raises(ValidationError):
        make(public_until=None).full_clean()
    with pytest.raises(IntegrityError), transaction.atomic():
        make(public_until=None).save()


def test_building_application_gets_30_days_and_required_fields():
    notice = make()
    notice.full_clean()
    assert notice.deadline == notice.published_on + timedelta(days=30)
    with pytest.raises(ValidationError):
        make(applicant="").full_clean()


def test_cannot_disappear_before_the_deadline():
    with pytest.raises(ValidationError):
        make(public_until=timezone.localdate() + timedelta(days=5)).full_clean()


def test_purge_removes_names_only_after_expiry():
    today = timezone.localdate()
    old = make(published_on=today - timedelta(days=90), public_until=today - timedelta(days=1), body="<p>x</p>")
    current = make()
    old.save()
    current.save()
    assert purge_expired() == 1
    old.refresh_from_db()
    current.refresh_from_db()
    assert (old.applicant, old.location, old.body) == ("", "", "") and "Carport" not in old.title
    assert current.applicant == "Familie Beispiel"
    assert purge_expired() == 0


def test_deadline_steps_and_calendar(client, commune):
    today = timezone.localdate()
    notice = make(deadline=today + timedelta(days=18))
    notice.save()
    body = client.get(notice.get_absolute_url()).content.decode()
    for text in ("Einwendungen bis", "Noch 18 Tage", "So erheben Sie Einwendung", "0000 Musterwil", "Bauverwaltung"):
        assert text in body, text
    calendar = client.get(f"{notice.get_absolute_url()}frist.ics")
    entry = calendar.content.decode()
    assert f"DTSTART;VALUE=DATE:{notice.deadline:%Y%m%d}" in entry and "Einwendungen: Neubau Carport" in entry
    assert "Beispiel" not in entry


def test_after_the_deadline_nobody_is_invited_to_object(client, commune):
    today = timezone.localdate()
    notice = make(published_on=today - timedelta(days=40), deadline=today - timedelta(days=10))
    notice.save()
    body = client.get(notice.get_absolute_url()).content.decode()
    assert "Frist abgelaufen" in body and "So erheben Sie" not in body and "frist.ics" not in body


def test_notice_without_a_deadline(client, commune):
    notice = make(kind="andere")
    notice.save()
    assert client.get(notice.get_absolute_url()).status_code == 200
    assert client.get(f"{notice.get_absolute_url()}frist.ics").status_code == 404
