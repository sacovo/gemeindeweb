import re
import threading
from datetime import UTC, date, datetime, time, timedelta

import pytest
from cryptography.fernet import Fernet
from django.contrib.auth.models import Permission, User
from django.core import mail
from django.core.cache import cache
from django.db import IntegrityError, connection, transaction
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from apps.core.models import Erasure, SiteConfig
from apps.directory.models import Department
from apps.forms import spam
from apps.forms.models import AccessLog
from apps.rooms import mails, services, tasks
from apps.rooms.availability import House, span
from apps.rooms.dates import Clock
from apps.rooms.models import (
    Booking,
    Building,
    Closure,
    Mail,
    OpeningTime,
    RoomRequest,
    RoomSettings,
    Rule,
    Series,
    Slot,
    Space,
    Tariff,
    UserGroup,
    deletion_day,
)
from apps.school.models import SchoolCalendar
from apps.search.engine import rebuild, search
from apps.services.models import Service

pytestmark = pytest.mark.django_db
NOW = datetime(2027, 1, 4, 9, 0, tzinfo=UTC)  # A Monday, the first day of school after Christmas
SECRETS = ["Rosa Geheim", "rosa@example.org", "079 000 00 01", "Scheidungsfest", "Bitte diskret"]
FORM = {
    "datum": "2027-01-23",
    "von": "18:00",
    "bis": "22:00",
    "personen": "40",
    "anlass": SECRETS[3],
    "name": SECRETS[0],
    "email": SECRETS[1],
    "telefon": SECRETS[2],
    "nachricht": SECRETS[4],
}


@pytest.fixture(autouse=True)
def world(settings, monkeypatch, db):
    """A hall in two parts and a small room, all days from 8 to 23, on Fridays and Saturdays until 2."""
    cache.clear()
    settings.FORMS_KEY = Fernet.generate_key().decode()
    settings.SITE_URL = "https://testwil.example.org"
    monkeypatch.setattr(spam, "MIN_SECONDS", 0)
    monkeypatch.setattr(timezone, "now", lambda: NOW)
    office = Department.objects.create(name="Kanzlei", slug="kanzlei", email="kanzlei@example.org", phone="+41 00 1")
    SiteConfig.objects.create(name="Testwil", modules=["rooms", "school", "assistants"])
    RoomSettings(department=office).save()
    calendar = SchoolCalendar.objects.create(name="Primarschule", slug="primar", source="Schulpflege", is_default=True)
    year = calendar.years.create(starts_on=date(2026, 8, 10), ends_on=date(2027, 7, 2))
    for kind, name, start, end in [
        ("holidays", "Sportferien", date(2027, 2, 1), date(2027, 2, 12)),
        ("public", "Karfreitag", date(2027, 3, 26), date(2027, 3, 26)),
        ("free", "Weiterbildung", date(2027, 3, 9), date(2027, 3, 9)),
        ("holidays", "Sommerferien", date(2027, 7, 3), date(2027, 8, 15)),
    ]:
        year.days.create(kind=kind, name=name, starts_on=start, ends_on=end)
    UserGroup.objects.create(name="Schule", position=0, may_request=False)
    UserGroup.objects.create(name="Vereine", position=1, may_repeat=True)
    UserGroup.objects.create(name="Private", position=2)
    house = Building.objects.create(name="Schulhaus")
    hall = Space.objects.create(building=house, name="Halle", slug="halle", capacity=200)
    for day in range(7):
        closes = time(2, 0) if day in (4, 5) else time(23, 0)
        OpeningTime.objects.create(space=hall, weekday=day, opens=time(8, 0), closes=closes)
    Space.objects.create(building=house, name="Teil A", slug="teil-a", parent=hall, capacity=90)
    Space.objects.create(building=house, name="Teil B", slug="teil-b", parent=hall, capacity=90)
    room = Space.objects.create(building=house, name="Zimmer", slug="zimmer", capacity=50, min_days=2)
    for day in range(7):
        OpeningTime.objects.create(space=room, weekday=day, opens=time(8, 0), closes=time(23, 0))


def room(slug="halle"):
    return Space.objects.get(slug=slug)


def group(name="Vereine"):
    return UserGroup.objects.get(name=name)


def book(day, begins, ends, slug="halle", who="Private", **values):
    starts_at, ends_at = span(day, time.fromisoformat(begins), time.fromisoformat(ends))
    data = values.pop("data", {})
    booking = Booking(space=room(slug), group=group(who), starts_at=starts_at, ends_at=ends_at, **values)
    booking.data, booking.delete_on = data, deletion_day(day)
    booking.save()
    return booking


def series(slug="halle", who="Vereine", days=(1,), begins="14:00", ends="16:00", first=None, last=None, **values):
    data = values.pop("data", {})
    obj = Series(
        space=room(slug),
        group=group(who),
        weekdays=list(days),
        begins=time.fromisoformat(begins),
        ends=time.fromisoformat(ends),
        starts_on=first or date(2027, 1, 4),
        ends_on=last or date(2027, 7, 2),
        calendar=SchoolCalendar.objects.get(),
        **values,
    )
    obj.data, obj.delete_on = data, deletion_day(obj.ends_on)
    obj.save()
    return obj, services.regenerate(obj)


def days_of(obj, status="confirmed"):
    return [timezone.localdate(b.starts_at) for b in obj.bookings.filter(status=status).order_by("starts_at")]


def wish(day="2027-01-23", begins="18:00", ends="22:00", slug="halle", who="Private", last=None, **data):
    day = date.fromisoformat(day)
    request = RoomRequest(
        space=room(slug),
        group=group(who),
        people=40,
        starts_on=day,
        ends_on=date.fromisoformat(last) if last else day,
        weekdays=[day.weekday()],
        begins=time.fromisoformat(begins),
        ends=time.fromisoformat(ends),
        rule=Rule.TERM if last else Rule.ALWAYS,
        on_public_holidays=not last,
        calendar=SchoolCalendar.objects.get() if last else None,
    )
    request.data = {"name": SECRETS[0], "email": SECRETS[1], "phone": SECRETS[2], "occasion": SECRETS[3]} | data
    return services.submit(request)


def staff(*names):
    user = User.objects.create_user(f"clerk{User.objects.count()}", is_staff=True)
    user.user_permissions.set(Permission.objects.filter(content_type__app_label="rooms", codename__in=names))
    client = Client()
    client.force_login(user)
    return client


def clerk():
    names = Permission.objects.filter(content_type__app_label="rooms").values_list("codename", flat=True)
    return staff(*names)


def ask(client, slug="halle", step="senden", **values):
    """Fills in the form like a browser: open the page, then send."""
    url = f"/raeume/{slug}/anfragen/"
    token = re.search(r'name="seite" value="([^"]+)"', client.get(url).content.decode())[1]
    data = {**FORM, "gruppe": group("Private").pk, "seite": token, "schritt": step} | values
    return client.post(url, data)


# The guarantee: two confirmed bookings never overlap


def test_the_database_refuses_overlaps_without_any_code_of_ours():
    book(date(2027, 1, 23), "18:00", "22:00")
    for begins, ends in (("21:59", "23:00"), ("17:00", "18:01"), ("19:00", "20:00"), ("10:00", "23:00")):
        with pytest.raises(IntegrityError), transaction.atomic():
            book(date(2027, 1, 23), begins, ends)
    book(date(2027, 1, 23), "22:00", "23:00")  # Touching is fine
    book(date(2027, 1, 23), "16:00", "18:00")
    with pytest.raises(IntegrityError), transaction.atomic():
        Booking.objects.filter(starts_at__hour=16).update(ends_at=NOW + timedelta(days=30))
    other = book(date(2027, 1, 24), "18:00", "22:00", status="cancelled")
    book(date(2027, 1, 24), "18:00", "22:00")
    with pytest.raises(IntegrityError), transaction.atomic():
        Booking.objects.filter(pk=other.pk).update(status="confirmed")


def test_the_whole_hall_blocks_its_parts_and_the_other_way_round():
    day = date(2027, 1, 23)
    book(day, "10:00", "12:00", "teil-a")
    book(day, "10:00", "12:00", "teil-b")  # Both parts at the same time are fine
    with pytest.raises(IntegrityError), transaction.atomic():
        book(day, "11:00", "13:00", "halle")
    book(day, "14:00", "16:00", "halle")
    for slug in ("teil-a", "teil-b"):
        with pytest.raises(IntegrityError), transaction.atomic():
            book(day, "15:00", "17:00", slug)
    book(day, "14:00", "16:00", "zimmer")


def test_setting_up_and_cleaning_up_count():
    day = date(2027, 1, 23)
    book(day, "14:00", "16:00", setup_minutes=30, cleanup_minutes=15)
    with pytest.raises(IntegrityError), transaction.atomic():
        book(day, "16:00", "17:00")
    with pytest.raises(IntegrityError), transaction.atomic():
        book(day, "16:15", "17:00", setup_minutes=1)
    book(day, "16:15", "17:00")
    book(day, "13:00", "13:30")


def test_dividing_a_hall_later_keeps_the_guarantee():
    day = date(2027, 1, 23)
    booking = book(day, "10:00", "12:00", "zimmer")
    part = Space.objects.create(building=booking.space.building, name="Ecke", slug="ecke", parent=booking.space)
    assert [s.unit for s in Slot.objects.all()] == [part]
    with pytest.raises(IntegrityError), transaction.atomic():
        book(day, "11:00", "13:00", "ecke")
    part.delete()
    assert [s.unit for s in Slot.objects.all()] == [booking.space]
    # A room that is taken at the same time cannot become a part.
    other = Space.objects.create(building=booking.space.building, name="Bar", slug="bar")
    Space.objects.create(building=booking.space.building, name="Rest", slug="rest", parent=booking.space)
    book(day, "11:00", "13:00", "bar")
    with pytest.raises(IntegrityError), transaction.atomic():
        Space.objects.filter(pk=other.pk).update(parent=booking.space)


def test_moving_a_room_in_the_admin_explains_the_conflict():
    day = date(2027, 1, 23)
    book(day, "10:00", "12:00", "zimmer")
    bar = Space.objects.create(building=room().building, name="Bar", slug="bar")
    book(day, "11:00", "13:00", "bar")
    data = {"name": "Bar", "slug": "bar", "building": bar.building_id, "parent": room("zimmer").pk, "position": 0}
    data |= {"min_minutes": 60, "max_minutes": 600, "min_days": 1, "max_days": 300, "setup_minutes": 0}
    data |= {"cleanup_minutes": 0, "is_public": "on"}
    for prefix in ("openings", "tariffs"):
        data |= {f"{prefix}-TOTAL_FORMS": 0, f"{prefix}-INITIAL_FORMS": 0}
    answer = clerk().post(reverse("admin:rooms_space_change", args=[bar.pk]), data, follow=True)
    assert "zur gleichen Zeit reserviert" in answer.content.decode()
    bar.refresh_from_db()
    assert bar.parent is None


@pytest.mark.django_db(transaction=True)
def test_two_clerks_confirm_at_the_same_moment(monkeypatch):
    requests = [wish(), wish(begins="20:00", ends="23:00", slug="teil-a")]
    # Without our own lock only the database is left to decide.
    for lock in (services.lock, *[lambda: None] * 8):
        monkeypatch.setattr(services, "lock", lock)
        Booking.objects.all().delete()
        RoomRequest.objects.update(status="new")
        barrier, results = threading.Barrier(2), []

        def confirm(pk, barrier=barrier, results=results):
            try:
                with transaction.atomic():
                    request = RoomRequest.objects.select_related("space", "group").get(pk=pk)
                    barrier.wait(5)
                    services.confirm(request, [request.starts_on])
                results.append("ok")
            except services.Taken:
                results.append("taken")
            finally:
                connection.close()

        threads = [threading.Thread(target=confirm, args=[r.pk]) for r in requests]
        [t.start() for t in threads]
        [t.join(20) for t in threads]
        assert sorted(results) == ["ok", "taken"]
        assert Booking.objects.filter(status="confirmed").count() == 1
        assert sorted(RoomRequest.objects.values_list("status", flat=True)) == ["confirmed", "new"]


# Dates of a series


def test_training_on_tuesdays_during_terms():
    obj, report = series()
    days = days_of(obj)
    assert days[0] == date(2027, 1, 5) and all(d.weekday() == 1 for d in days)
    assert not {date(2027, 2, 2), date(2027, 2, 9)} & set(days) and date(2027, 2, 16) in days
    assert date(2027, 3, 9) in days  # A single day off for the school does not stop a club
    assert ("Sportferien") in {reason for _, reason in report.left_out}
    lesson, _ = series("zimmer", "Schule", rule=Rule.SCHOOL)
    assert date(2027, 3, 9) not in days_of(lesson)


def test_public_holidays_and_holidays_can_count_or_not():
    friday, _ = series("zimmer", days=[4], rule=Rule.ALWAYS)
    assert date(2027, 3, 26) not in days_of(friday) and date(2027, 2, 5) in days_of(friday)
    friday.on_public_holidays = True
    friday.save()
    services.regenerate(friday)
    assert date(2027, 3, 26) in days_of(friday)


def test_the_weekend_before_the_holidays_belongs_to_them():
    saturday, _ = series("zimmer", days=[5])
    assert date(2027, 1, 30) not in days_of(saturday) and date(2027, 1, 23) in days_of(saturday)


def test_every_second_week_and_several_weekdays():
    obj, _ = series(days=[1, 3], interval=2, last=date(2027, 1, 29))
    assert days_of(obj) == [date(2027, 1, n) for n in (5, 7, 19, 21)]


def test_local_time_stays_when_the_clocks_change():
    obj, _ = series(days=[6], begins="01:30", ends="03:30", rule=Rule.ALWAYS, first=date(2027, 3, 21))
    before, change = obj.bookings.order_by("starts_at")[:2]
    assert (before.ends_at - before.starts_at) == timedelta(hours=2)
    assert (change.ends_at - change.starts_at) == timedelta(hours=1)  # 28 March, two o'clock does not exist
    summer, _ = series("zimmer", days=[1])
    hours = {b.starts_at.hour for b in summer.bookings.all()}
    assert hours == {12, 13} and {timezone.localtime(b.starts_at).hour for b in summer.bookings.all()} == {14}
    winter = span(date(2027, 10, 31), time(1, 30), time(3, 30))
    assert winter[1] - winter[0] == timedelta(hours=3)
    night = span(date(2027, 3, 27), time(22, 0), time(4, 0))
    assert night[1] - night[0] == timedelta(hours=5)


def test_buffers_are_real_minutes_when_the_clocks_change():
    book(date(2027, 3, 28), "03:00", "04:00", "zimmer", setup_minutes=60)
    book(date(2027, 3, 28), "00:00", "01:00", "zimmer")
    with pytest.raises(IntegrityError), transaction.atomic():
        book(date(2027, 3, 28), "00:30", "01:30", "zimmer")


def test_across_the_turn_of_the_year(monkeypatch):
    monkeypatch.setattr(timezone, "now", lambda: datetime(2026, 12, 1, tzinfo=UTC))
    year = SchoolCalendar.objects.get().years.get()
    year.days.create(kind="holidays", name="Weihnachtsferien", starts_on=date(2026, 12, 24), ends_on=date(2027, 1, 3))
    obj, _ = series(first=date(2026, 12, 14), last=date(2027, 1, 15), days=[1])
    assert days_of(obj) == [date(2026, 12, 15), date(2026, 12, 22), date(2027, 1, 5), date(2027, 1, 12)]


def test_dates_after_the_last_entered_school_year_wait_for_it():
    obj, report = series(last=date(2027, 10, 1))
    assert days_of(obj)[-1] == date(2027, 6, 29)
    assert any(reason == "Schuljahr noch nicht erfasst" for _, reason in report.left_out)
    page = clerk().get("/admin/rooms/series/").content.decode()
    assert "Schuljahr noch nicht erfasst ist" in page and "17.08.2027" in page
    calendar = SchoolCalendar.objects.get()
    calendar.years.create(starts_on=date(2027, 8, 16), ends_on=date(2028, 6, 30))
    from apps.school import hooks

    with transaction.atomic():
        effects = hooks.changed(calendar, inform=False)
    assert "Kommt dazu (7)" in effects[0].lines[0] and days_of(obj)[-1] == date(2027, 9, 28)


def test_a_taken_date_is_left_out_and_nobody_is_displaced():
    private = book(date(2027, 1, 12), "15:00", "17:00", "teil-a")
    obj, report = series()
    assert [c.occurrence.day for c in report.clashes] == [date(2027, 1, 12)]
    assert days_of(obj, "skipped") == [date(2027, 1, 12)]
    private.refresh_from_db()
    assert private.status == "confirmed"
    assert "Vorrang hat die neue Reservation: Vereine vor Private" in report.clashes[0].priority(obj.group)


def test_moved_and_cancelled_dates_survive_later_changes():
    obj, _ = series()
    moved, cancelled = obj.bookings.order_by("starts_at")[1:3]
    services.move(moved, room("zimmer"), *span(date(2027, 1, 13), time(18), time(20)))
    services.cancel(cancelled)
    obj.public_name, obj.is_public = "FC Test", True
    obj.save()
    services.regenerate(obj)
    moved.refresh_from_db()
    cancelled.refresh_from_db()
    assert moved.space.slug == "zimmer" and moved.is_public and cancelled.status == "cancelled"
    assert date(2027, 1, 12) not in days_of(obj) and date(2027, 1, 19) not in days_of(obj)
    obj.begins = time(13, 0)
    obj.save()
    report = services.regenerate(obj)
    moved.refresh_from_db()
    assert moved.space.slug == "zimmer" and report.added and obj.bookings.filter(status="cancelled").count() == 1


def test_the_past_of_a_series_does_not_change(monkeypatch):
    obj, _ = series()
    monkeypatch.setattr(timezone, "now", lambda: datetime(2027, 1, 20, 12, tzinfo=UTC))
    obj.begins, obj.space = time(13, 0), room("zimmer")
    obj.save()
    services.regenerate(obj)
    old = obj.bookings.filter(starts_at__lt=timezone.now())
    assert old.count() == 3 and {b.space.slug for b in old} == {"halle"}


# School dates and closures changed afterwards


def test_changed_school_dates_show_conflicts_before_anything_is_saved(settings):
    obj, _ = series(data={"email": "club@example.org", "organisation": "Geheimer Club"})
    book(date(2027, 2, 2), "14:00", "18:00", who="Private", data={"name": SECRETS[0]})
    year = SchoolCalendar.objects.get().years.get()
    user = User.objects.create_superuser("chef", password="x")
    client = Client()
    client.force_login(user)
    url = reverse("admin:school_schoolyear_change", args=[year.pk])
    from .test_school import _values

    page = client.get(url)
    data = _values(page) | {"schritt": "speichern"}
    row = next(k for k, v in data.items() if v == "Sportferien").removesuffix("-name")
    data |= {f"{row}-starts_on": "2027-02-08", f"{row}-ends_on": "2027-02-19"}
    before = days_of(obj)
    asked = client.post(url, data)
    text = asked.content.decode()
    assert "Fällt weg (1): Di 16.2.27" in text
    assert "Schon besetzt, wird ausgelassen: Dienstag, 2. Februar 2027" in text
    assert SECRETS[0] not in text and "Geheimer Club" not in text  # Whoever plans school does not see who reserved
    assert days_of(obj) == before and not Mail.objects.exists()
    data |= {"gesehen": asked.context["seal"], "informieren": "1"}
    assert client.post(url, data).status_code == 302
    after = days_of(obj)
    assert date(2027, 2, 16) not in after and date(2027, 2, 2) not in after
    assert days_of(obj, "skipped") == [date(2027, 2, 2)]
    assert [m.to for m in mail.outbox] == [] or mail.outbox[0].to == ["club@example.org"]
    assert Mail.objects.count() == 1


def test_a_closure_shows_what_it_means_first():
    obj, _ = series()
    single = book(date(2027, 1, 13), "10:00", "12:00", "teil-a", data={"name": "Frau X", "email": "x@example.org"})
    kept = book(date(2027, 1, 13), "10:00", "12:00", "teil-b", data={"name": "Herr Y"})
    client = clerk()
    data = {"reason": "Boden neu", "starts_on": "2027-01-11", "ends_on": "2027-01-15", "space": room("teil-a").pk}
    url = reverse("admin:rooms_closure_add")
    asked = client.post(url, data)
    page = asked.content.decode()
    assert "Fällt weg (1)" in page and "Frau X" in page and "Herr Y" not in page and not Closure.objects.exists()
    data |= {"gesehen": asked.context["seal"], "informieren": "1", "absagen": [single.pk]}
    assert client.post(url, data).status_code == 302
    single.refresh_from_db()
    kept.refresh_from_db()
    assert single.status == "cancelled" and "Boden neu" in single.reason and kept.status == "confirmed"
    assert date(2027, 1, 12) not in days_of(obj)
    # Without the closure the date comes back, again only after a look.
    change = reverse("admin:rooms_closure_change", args=[Closure.objects.get().pk])
    asked = client.post(change, {"schritt": "loeschen"})
    assert "Kommt dazu (1)" in asked.content.decode() and Closure.objects.exists()
    client.post(change, {"schritt": "loeschen", "gesehen": asked.context["seal"]})
    assert date(2027, 1, 12) in days_of(obj) and not Closure.objects.exists()


# Free or occupied


def test_a_day_is_cut_into_free_and_occupied():
    hall = room("zimmer")
    hall.setup_minutes, hall.cleanup_minutes = 30, 15
    hall.save()
    book(date(2027, 1, 23), "14:00", "16:00", "zimmer", setup_minutes=30, cleanup_minutes=15)
    book(date(2027, 1, 23), "18:00", "19:00", "zimmer", is_public=True, public_name="Chor")
    _, _, parts = House().days(room("zimmer"), date(2027, 1, 23), 1)[0]
    found = [(p.text, p.is_free, p.names) for p in parts]
    # Whatever is free leaves room for setting up and cleaning up on both sides.
    assert found == [
        ("08.00 bis 13.15", True, []),
        ("13.15 bis 16.45", False, []),
        ("16.45 bis 17.45", True, []),
        ("17.45 bis 19.30", False, ["Chor"]),
        ("19.30 bis 23.00", True, []),
    ]
    house = House()
    for p in parts:
        if p.is_free:
            assert house.is_free(room("zimmer"), p.start, p.end) and house.is_open(room("zimmer"), p.start, p.end)


def test_too_short_gaps_are_not_offered_and_nights_belong_to_the_evening():
    book(date(2027, 1, 22), "08:00", "14:00")
    book(date(2027, 1, 22), "14:30", "20:00")
    _, _, parts = House().days(room(), date(2027, 1, 22), 1)[0]
    assert [(p.text, p.is_free) for p in parts] == [("08.00 bis 20.00", False), ("20.00 bis 02.00", True)]
    assert House().is_open(room(), *span(date(2027, 1, 22), time(23), time(1)))
    assert House().is_open(room(), *span(date(2027, 1, 23), time(0), time(1)))
    assert not House().is_open(room(), *span(date(2027, 1, 24), time(23), time(1)))


def test_the_public_page_says_when_a_room_is_free(client):
    book(date(2027, 1, 9), "18:00", "02:00")
    book(date(2027, 1, 9), "09:00", "11:00", "teil-a", is_public=True, public_name="Flohmarkt")
    page = client.get("/raeume/halle/?ab=2027-01-09").content.decode()
    assert "Samstag, 9. Januar" in page and "<strong>Frei</strong> 11.00 bis 18.00 Uhr" in page
    assert "Besetzt 18.00 bis 02.00 Uhr" in page and "Flohmarkt" in page and "Teil B" in page
    assert "<style" not in page and "style=" not in page and "onclick" not in page
    weekend = client.get("/raeume/halle/?ab=2027-01-09&tage=wochenende").content.decode()
    assert "Montag," not in weekend and "Sonntag, 10. Januar" in weekend
    Closure.objects.create(reason="Grundreinigung", starts_on=date(2027, 1, 11), ends_on=date(2027, 1, 12))
    assert "Geschlossen: Grundreinigung" in client.get("/raeume/halle/?ab=2027-01-09").content.decode()
    for odd in ("ab=unsinn", "ab=0001-01-01", "ab=9999-12-31", "ab=2027-02-31"):
        assert client.get(f"/raeume/halle/?{odd}").status_code == 200


def test_which_room_is_free_for_80_people(client):
    book(date(2027, 1, 23), "18:00", "22:00", "teil-a")
    query = "/raeume/?datum=2027-01-23&von=19:00&bis=21:00&personen=80"
    page = client.get(query)
    free = [r["space"].name for r in page.context["rows"] if r["free"] and r["fits"]]
    assert free == ["Teil B"] and "Ein passender Raum ist frei." in page.content.decode()
    assert "Zu klein" in page.content.decode()
    page = client.get("/raeume/?datum=2027-01-23").content.decode()
    assert "Frei 08.00 bis 18.00 Uhr" in page
    assert client.get("/raeume/?datum=").status_code == 422
    assert "beide Zeiten" in client.get("/raeume/?datum=2027-01-23&von=19:00").content.decode()
    assert "schon vorbei" in client.get("/raeume/?datum=2026-01-23").content.decode()


def test_module_off_and_hidden_rooms(client):
    Space.objects.filter(slug="zimmer").update(is_public=False)
    assert client.get("/raeume/zimmer/").status_code == 404 and "Zimmer" not in client.get("/raeume/").content.decode()
    assert client.get("/raeume/zimmer/belegung.ics").status_code == 404
    SiteConfig.objects.update(modules=[])
    token = "x" * 43
    for path in ("", "halle/", "halle/anfragen/", "halle/belegung.ics", f"anfrage/{token}/", f"hauswart/{token}/"):
        assert client.get(f"/raeume/{path}").status_code == 404
    # The dates of the school page are needed here as well, whether it is public or not.
    SiteConfig.objects.update(modules=["rooms"])
    obj, _ = series()
    assert date(2027, 2, 2) not in days_of(obj)


def test_thousands_of_bookings_do_not_slow_down_the_public_page(client, django_assert_max_num_queries):
    start = datetime(2027, 1, 4, 7, tzinfo=UTC)
    rows = [
        Booking(
            space=space,
            group=group(),
            starts_at=start + timedelta(hours=3 * n),
            ends_at=start + timedelta(hours=3 * n + 2),
            delete_on=date(2030, 1, 1),
        )
        for space in (room("teil-a"), room("teil-b"), room("zimmer"))
        for n in range(1500)
    ]
    Booking.objects.bulk_create(rows, batch_size=500)
    with connection.cursor() as cursor:
        cursor.execute("ANALYZE rooms_slot")
    import time as clock

    for path in ("halle/", "halle/?tage=wochenende", "?datum=2027-03-20", "halle/belegung.ics"):
        client.get(f"/raeume/{path}")
        with django_assert_max_num_queries(16):
            begin = clock.perf_counter()
            assert client.get(f"/raeume/{path}").status_code == 200
            assert clock.perf_counter() - begin < 1.0, path


# Asking


def test_a_request_is_not_a_booking(client):
    check = ask(client, step="pruefen")
    page = check.content.decode()
    assert "Das ist eine Anfrage und keine Reservation." in page and not RoomRequest.objects.exists()
    sent = ask(client)
    request = RoomRequest.objects.get()
    assert sent.status_code == 302 and sent.url == request.private_path() and not Booking.objects.exists()
    page = client.get(sent.url)
    assert "Das ist noch keine Reservation." in page.content.decode() and page["Referrer-Policy"] == "no-referrer"
    assert "no-store" in page["Cache-Control"] and "noindex" in page["X-Robots-Tag"]
    # Others still see the time as free.
    assert "Frei 08.00 bis 02.00 Uhr" in client.get("/raeume/?datum=2027-01-23").content.decode()


def test_what_people_wrote_is_encrypted_and_not_in_mails(client, django_capture_on_commit_callbacks):
    with django_capture_on_commit_callbacks(execute=True):
        ask(client)
    with connection.cursor() as cursor:
        for table in ("rooms_roomrequest", "rooms_mail"):
            cursor.execute(f"SELECT {table}::text FROM {table}")
            rows = " ".join(row[0] for row in cursor.fetchall())
            for secret in SECRETS:
                assert secret not in rows and secret.encode().hex() not in rows
    request = RoomRequest.objects.get()
    person, office = sorted(mail.outbox, key=lambda m: m.to[0] != SECRETS[1])
    assert person.to == [SECRETS[1]] and request.link in person.body and "noch keine Reservation" in person.body
    assert office.to == ["kanzlei@example.org"] and request.token not in office.body
    assert not any(secret in office.body + office.subject for secret in SECRETS)
    assert not any(secret in person.body + person.subject for secret in SECRETS)
    assert Mail.objects.filter(sent_at=None).count() == 0 and Mail.objects.first().content == {}


def test_errors_lead_to_a_field_that_takes_the_focus(client):
    page = ask(client, gruppe="", personen="").content.decode()
    for target in ("id_gruppe_0", "f-personen"):
        assert f'<a href="#{target}">' in page and re.search(rf'<input[^>]* id="{target}"', page), target
    described = re.search(r'<fieldset class="field wrong" id="f-gruppe-feld" aria-describedby="([^"]+)"', page)[1]
    assert all(f'id="{name}"' in page for name in described.split())


def test_sending_twice_makes_one_request(client):
    url = "/raeume/halle/anfragen/"
    token = re.search(r'name="seite" value="([^"]+)"', client.get(url).content.decode())[1]
    data = {**FORM, "gruppe": group("Private").pk, "seite": token, "schritt": "senden"}
    assert client.post(url, data).url == client.post(url, data).url and RoomRequest.objects.count() == 1


def test_a_taken_time_offers_others(client):
    book(date(2027, 1, 23), "17:00", "20:00", "halle")
    answer = ask(client, slug="teil-a")
    page = answer.content.decode()
    assert answer.status_code == 409 and "schon besetzt" in page and not RoomRequest.objects.exists()
    assert "Samstag, 23. Januar 2027, 20.00 bis 00.00 Uhr" in page and "Freitag, 22. Januar 2027, 18.00 bis" in page
    assert "Zimmer, bis 50 Personen" in page and "Teil B" not in page
    assert 'value="Rosa Geheim"' in page  # Nothing has to be typed again


@pytest.mark.parametrize(
    ("change", "text"),
    [
        ({"datum": "2027-01-05"}, "Dafür ist es zu spät"),
        ({"datum": "2028-06-01"}, "Das ist zu früh"),
        ({"datum": "2026-06-01"}, "schon vorbei"),
        ({"datum": "Samstag"}, "Beispiel: 31.12.2026"),
        ({"von": "06:00", "bis": "09:00"}, "von 08.00 bis 02.00 Uhr"),
        ({"bis": "18:30"}, "mindestens 1 Stunde"),
        ({"von": "08:00", "bis": "23:00"}, "höchstens 12 Stunden"),
        ({"personen": "900"}, "höchstens 200 Personen"),
        ({"email": "rosa"}, "name@example.org"),
        ({"von": "25:99"}, "Beispiel: 14:00"),
        ({"gruppe": ""}, "Bitte wählen Sie etwas aus"),
        ({"wiederholen": "1", "letztmals": "2027-03-23"}, "Regelmässige Termine gibt es online nicht"),
        ({"webseite": "spam"}, "leer bleiben"),
    ],
)
def test_rules_of_the_room(client, change, text):
    answer = ask(client, **change)
    assert answer.status_code == 422 and text in answer.content.decode() and not RoomRequest.objects.exists()


def test_who_may_request(client):
    school = group("Schule")
    assert "Bitte" in ask(client, gruppe=school.pk).content.decode() and not RoomRequest.objects.exists()
    room().groups.set([group("Vereine")])
    page = client.get("/raeume/halle/anfragen/").content.decode()
    assert "Vereine" in page and "Private" not in page
    Space.objects.filter(slug="halle").update(may_request=False)
    assert client.get("/raeume/halle/anfragen/").status_code == 404


def test_people_type_times_in_many_ways(client):
    ask(client, von="18.00", bis="2200")
    request = RoomRequest.objects.get()
    assert (request.begins, request.ends) == (time(18), time(22))


def test_the_estimate_is_marked_as_not_binding(client):
    Tariff.objects.create(space=room(), group=group("Private"), base=100, per_hour=20, note="Mit Reinigung")
    page = ask(client, step="pruefen").content.decode()
    assert "Voraussichtlich 180 Franken" in page and "nicht verbindlich" in page and "Mit Reinigung" in page


def test_a_club_asks_for_a_regular_time(client):
    book(date(2027, 1, 26), "18:00", "20:00")
    data = {"datum": "2027-01-19", "wiederholen": "1", "letztmals": "2027-03-02", "gruppe": group().pk}
    page = ask(client, step="pruefen", **data).content.decode()
    assert "4 von 5 Terminen sind frei" in page and "26. Januar 2027" in page and "2 Tage fallen weg" in page
    ask(client, **data)
    assert not RoomRequest.objects.get().is_single


def test_demo_stores_nothing_and_shows_the_result(client, settings):
    settings.DEMO_FOLDER, settings.FORMS_KEY, settings.DEBUG = "demo/musterwil", "", False
    assert "Geben Sie keine echten Daten ein" in client.get("/raeume/halle/anfragen/").content.decode()
    sent = ask(client)
    assert sent.status_code == 302 and not RoomRequest.objects.exists() and not Mail.objects.exists()
    page = client.get(sent.url).content.decode()
    assert "So sähe die Bestätigung aus" in page and "Samstag, 23. Januar 2027, 18.00 bis 22.00 Uhr" in page
    from django.core import signing

    token = sent.url.split("/demo-")[1].strip("/")
    assert not any(secret in str(signing.loads(token, salt="rooms.demo")) for secret in SECRETS)
    assert client.post(f"{sent.url}zurueckziehen/").status_code == 302
    assert client.get("/raeume/anfrage/demo-unsinn/").status_code == 410


def test_without_a_key_nothing_is_lost_silently(client, settings):
    settings.FORMS_KEY, settings.DEBUG = "", False
    assert ask(client).status_code == 503 and client.get("/raeume/halle/").status_code == 200


# The private link


def test_guessed_and_expired_links_open_nothing(client):
    request = wish()
    pages = ["", "antworten/", "vorschlag/", "zurueckziehen/"]
    for token in ("x", "a" * 43, request.token[:-1], request.reference, str(request.pk), request.token_hash):
        for page in pages:
            assert client.post(f"/raeume/anfrage/{token}/{page}").status_code in (405, 410), (token, page)
        assert client.get(f"/raeume/anfrage/{token}/").status_code == 410
    RoomRequest.objects.update(delete_on=timezone.localdate())
    for page in pages:
        assert client.post(f"/raeume/anfrage/{request.token}/{page}").status_code in (405, 410)
    assert client.get(f"/raeume/anfrage/{request.token}/").status_code == 410
    request.refresh_from_db()
    assert request.status == "new"


def test_a_question_is_answered_behind_the_link(client):
    request = wish()
    services.ask(request, "Brauchen Sie die Küche?")
    page = client.get(request.private_path()).content.decode()
    assert "Brauchen Sie die Küche?" in page
    assert client.post(f"{request.private_path()}antworten/", {"antwort": " "}).status_code == 422
    client.post(f"{request.private_path()}antworten/", {"antwort": "Ja, gerne."})
    request.refresh_from_db()
    assert request.status == "new" and "Ja, gerne." in clerk().get(_url(request)).content.decode()


def test_an_offer_only_counts_after_both_sides_agreed(client):
    request = wish()
    services.ask(request, "", (room("zimmer"), date(2027, 1, 24), time(14), time(18)))
    page = client.get(request.private_path()).content.decode()
    assert "Zimmer, Sonntag, 24. Januar 2027, 14.00 bis 18.00 Uhr" in page
    taken = book(date(2027, 1, 24), "15:00", "16:00", "zimmer")
    assert client.post(f"{request.private_path()}vorschlag/").status_code == 409
    taken.delete()
    client.post(f"{request.private_path()}vorschlag/")
    request.refresh_from_db()
    assert request.space.slug == "zimmer" and request.status == "new" and not Booking.objects.exists()


def test_withdrawing_frees_the_time_at_once(client):
    request = wish("2027-01-19", who="Vereine", last="2027-03-02")
    services.confirm(request, [date(2027, 1, 19), date(2027, 1, 26)])
    assert Slot.objects.count() == 4
    assert "Reservation absagen?" in client.get(f"{request.private_path()}zurueckziehen/").content.decode()
    assert Slot.objects.count() == 4  # Opening the page does nothing
    client.post(f"{request.private_path()}zurueckziehen/")
    request.refresh_from_db()
    assert request.status == "withdrawn" and not Slot.objects.exists()
    from apps.school import hooks

    with transaction.atomic():
        hooks.changed(SchoolCalendar.objects.get(), inform=False)
    assert not Slot.objects.exists()


# The clerk


def _url(request):
    return reverse("admin:rooms_roomrequest_change", args=[request.pk])


def test_confirming_a_single_request(client, django_capture_on_commit_callbacks):
    request, desk = wish(), clerk()
    page = desk.get(_url(request)).content.decode()
    assert SECRETS[0] in page and "Die Zeit ist frei." in page
    assert AccessLog.objects.filter(reference=request.reference).count() == 1
    with django_capture_on_commit_callbacks(execute=True):
        assert desk.post(_url(request), {"schritt": "bestaetigen", "nachricht": "Schlüssel 12"}).status_code == 302
    booking = Booking.objects.get()
    assert booking.request == request and booking.people == 40 and not booking.is_public
    page = client.get(request.private_path()).content.decode()
    assert "Ihre Reservation ist bestätigt" in page and "Schlüssel 12" in page
    assert "bestätigt" in mail.outbox[-1].subject and "Schlüssel" not in mail.outbox[-1].body
    again = desk.post(_url(request), {"schritt": "bestaetigen"}).content.decode()
    assert "schon entschieden" in again and Booking.objects.count() == 1


def test_a_conflict_needs_an_explicit_decision_and_informs(client, django_capture_on_commit_callbacks):
    first = wish(name="Erste Person", email="erste@example.org")
    services.confirm(first, [first.starts_on])
    second, desk = wish(begins="20:00", ends="23:00", who="Vereine"), clerk()
    page = desk.get(_url(second)).content.decode()
    assert "Diese Zeit ist schon besetzt." in page and "Scheidungsfest" in page
    assert "Vorrang hat die neue Reservation: Vereine vor Private." in page and "Freie Zeiten in der Nähe" in page
    old = Booking.objects.get()
    assert "Schon besetzt" in desk.post(_url(second), {"schritt": "bestaetigen"}).content.decode()
    refused = desk.post(_url(second), {"schritt": "bestaetigen", "absagen": old.pk}).content.decode()
    assert "Schreiben Sie einen Satz" in refused and Booking.objects.get().status == "confirmed"
    with django_capture_on_commit_callbacks(execute=True):
        desk.post(_url(second), {"schritt": "bestaetigen", "absagen": old.pk, "grund": "Theater hat Vorrang."})
    old.refresh_from_db()
    assert old.status == "cancelled" and Booking.objects.filter(status="confirmed").count() == 1
    assert ["erste@example.org"] in [m.to for m in mail.outbox]
    assert "Theater hat Vorrang." in client.get(first.private_path()).content.decode()


def test_confirming_a_part_of_a_regular_request(client):
    blocked = book(date(2027, 1, 26), "18:00", "20:00", data={"name": "Ohne Mail"})
    request, desk = wish("2027-01-19", who="Vereine", last="2027-03-02"), clerk()
    page = desk.get(_url(request))
    assert [d["value"] for d in page.context["dates"] if d["chosen"]] == [
        "2027-01-19",
        *("2027-02-16", "2027-02-23"),
    ] + ["2027-03-02"]
    desk.post(_url(request), {"schritt": "bestaetigen", "tage": ["2027-01-19", "2027-02-23"]})
    request.refresh_from_db()
    obj = Series.objects.get()
    assert request.status == "partly" and days_of(obj) == [date(2027, 1, 19), date(2027, 2, 23)]
    assert len(days_of(obj, "skipped")) == 3
    page = client.get(request.private_path()).content.decode()
    assert "Ein Teil der Termine ist bestätigt" in page and "Nicht möglich oder abgesagt" in page
    blocked.refresh_from_db()
    assert blocked.status == "confirmed"
    # Left out dates do not come back when the school dates change.
    services.regenerate(obj)
    assert len(days_of(obj)) == 2


def test_other_requests_for_the_same_time_are_shown():
    one, two = wish(), wish(begins="19:00", ends="21:00", slug="teil-a", who="Vereine", occasion="Probe")
    wish("2027-01-24")
    page = clerk().get(_url(one)).content.decode()
    assert "weitere Anfragen" in page and str(two) in page and "Hat Vorrang vor dieser Anfrage" in page


def test_declining_needs_a_reason():
    request, desk = wish(), clerk()
    assert "Bitte schreiben Sie" in desk.post(_url(request), {"schritt": "ablehnen"}).content.decode()
    desk.post(_url(request), {"schritt": "ablehnen", "nachricht": "Die Halle wird saniert."})
    request.refresh_from_db()
    assert request.status == "declined"


SERIES = {"interval": "1", "starts_on": "2027-01-05", "ends_on": "2027-07-02", "begins": "14:00", "ends": "16:00"}


def _series_data(**values):
    data = {**SERIES, "space": room().pk, "group": group().pk, "occasion": "Training", "rule": "term"}
    return data | {"calendar": SchoolCalendar.objects.get().pk} | values


def test_entering_a_series_shows_everything_first():
    taken = book(date(2027, 1, 12), "15:00", "17:00", data={"name": "Frau X", "email": "x@example.org"})
    desk, url = clerk(), reverse("admin:rooms_series_add")
    asked = desk.post(url, _series_data())
    page = asked.content.decode()
    assert "Schon besetzt" in page and "Frau X" in page and "23 Termine werden reserviert" in page
    assert "Sportferien" in page and not Series.objects.exists()
    seen = {"gesehen": asked.context["seal"]}
    # Changed after looking: look again.
    assert desk.post(url, _series_data(ends="17:00", **seen)).status_code == 200 and not Series.objects.exists()
    assert desk.post(url, _series_data(**seen)).status_code == 302
    obj = Series.objects.get()
    assert len(days_of(obj)) == 23 and days_of(obj, "skipped") == [date(2027, 1, 12)]
    Series.objects.all().delete()
    data = _series_data(**seen, absagen=[taken.pk], grund="Training", informieren="1")
    assert desk.post(url, data).status_code == 302
    taken.refresh_from_db()
    assert taken.status == "cancelled" and len(days_of(Series.objects.get())) == 24 and Mail.objects.count() == 1


def test_all_shown_conflicts_can_be_decided_at_once():
    old, _ = series(who="Private", begins="15:00", ends="17:00")
    desk, url = clerk(), reverse("admin:rooms_series_add")
    asked = desk.post(url, _series_data())
    assert "Alle 24 besetzten Termine absagen" in asked.content.decode()
    # Not on the screen yet, so it does not count.
    assert desk.post(url, _series_data(absagen_alle="1")).status_code == 200 and len(days_of(old)) == 24
    desk.post(url, _series_data(absagen_alle="1", gesehen=asked.context["seal"]))
    assert not days_of(old) and len(days_of(Series.objects.exclude(pk=old.pk).get())) == 24


def test_changing_a_series_shows_what_changes():
    obj, _ = series()
    book(date(2027, 1, 13), "14:00", "16:00", data={"name": "Frau X"})
    desk, url = clerk(), reverse("admin:rooms_series_change", args=[obj.pk])
    asked = desk.post(url, _series_data(weekdays=[2]))
    page = asked.content.decode()
    assert "Frau X" in page and "bisherige fallen weg" in page and days_of(obj)[0] == date(2027, 1, 5)
    desk.post(url, _series_data(weekdays=[2], gesehen=asked.context["seal"]))
    assert days_of(obj)[:2] == [date(2027, 1, 6), date(2027, 1, 20)]


def test_reserving_once_and_the_name_of_a_person():
    desk, url = clerk(), reverse("admin:rooms_booking_add")
    data = _series_data(interval="0", starts_on="2027-01-20", ends_on="")
    assert desk.post(url, data).status_code == 302
    booking = Booking.objects.get()
    assert booking.label == "Training" and booking.series is None
    clash = desk.post(url, data).content.decode()
    assert "Schon besetzt" in clash and "Freie Zeiten in der Nähe" in clash and Booking.objects.count() == 1
    named = data | {"starts_on": "2027-01-21", "is_public": "on", "public_name": "Herr Hans Muster"}
    asked = desk.post(url, named)
    assert "Namen einer Person" in asked.content.decode() and Booking.objects.count() == 1
    assert desk.post(url, named | {"gesehen": asked.context["seal"]}).status_code == 302
    odd = desk.post(url, data | {"starts_on": "2027-01-22", "begins": "05:00", "ends": "07:00"}).content.decode()
    assert "ausserhalb der Benutzungszeiten" in odd


def test_a_single_date_cannot_be_moved_onto_another_booking():
    obj, _ = series()
    book(date(2027, 1, 14), "14:00", "16:00", "teil-b", data={"name": "Frau X"})
    first = obj.bookings.order_by("starts_at").first()
    desk, url = clerk(), reverse("admin:rooms_booking_change", args=[first.pk])
    data = {"schritt": "verschieben", "space": room().pk, "day": "2027-01-14", "begins": "15:00", "ends": "17:00"}
    page = desk.post(url, data).content.decode()
    assert "Dann ist schon besetzt: Frau X" in page
    first.refresh_from_db()
    assert timezone.localdate(first.starts_at) == date(2027, 1, 5)
    assert desk.post(url, data | {"begins": "16:00", "ends": "18:00"}).status_code == 302
    first.refresh_from_db()
    assert first.is_moved and first.series == obj and len(days_of(obj)) == 24
    # A little later on the same day is not a conflict with itself.
    assert desk.post(url, data | {"begins": "17:00", "ends": "19:00"}).status_code == 302


def test_cancelling_one_date_keeps_the_series(django_capture_on_commit_callbacks):
    obj, _ = series(data={"email": "club@example.org", "organisation": "FC"})
    first = obj.bookings.order_by("starts_at").first()
    url = reverse("admin:rooms_booking_change", args=[first.pk])
    with django_capture_on_commit_callbacks(execute=True):
        clerk().post(url, {"schritt": "absagen", "grund": "Heizung defekt", "informieren": "1"})
    first.refresh_from_db()
    assert first.status == "cancelled" and len(days_of(obj)) == 23
    assert mail.outbox[0].to == ["club@example.org"] and "Heizung defekt" in mail.outbox[0].body


def test_an_event_is_only_made_by_a_clerk_and_asks_the_usual_question():
    booking = book(date(2027, 1, 23), "18:00", "22:00", is_public=True, public_name="Konzert")
    user = User.objects.create_superuser("chef", password="x")
    client = Client()
    client.force_login(user)
    page = client.get(reverse("admin:rooms_booking_change", args=[booking.pk]))
    from apps.news.models import Event

    assert not Event.objects.exists() and "title=Konzert" in page.context["event_url"]
    form = client.get(page.context["event_url"]).content.decode()
    assert 'value="Konzert"' in form and "23.01.2027" in form and "Enthält Personendaten?" in form


def test_the_week_plan_shows_bookings_requests_and_blocked_parts():
    book(date(2027, 1, 20), "10:00", "12:00", data={"organisation": "Chor"})
    wish("2027-01-22")
    page = clerk().get("/admin/rooms/booking/wochenplan/?ab=2027-01-20").content.decode()
    assert "Chor" in page and "Anfrage: " in page and page.count("belegt durch") == 2
    assert clerk().get("/admin/rooms/booking/wochenplan/?ab=quatsch&gebaeude=x").status_code == 200


def test_permissions(client):
    request, booking = wish(), book(date(2027, 1, 24), "10:00", "12:00")
    obj, _ = series()
    urls = [
        _url(request),
        reverse("admin:rooms_booking_change", args=[booking.pk]),
        reverse("admin:rooms_series_change", args=[obj.pk]),
        reverse("admin:rooms_booking_add"),
        reverse("admin:rooms_series_add"),
        reverse("admin:rooms_closure_add"),
        "/admin/rooms/booking/wochenplan/",
        "/admin/rooms/roomrequest/",
        "/admin/rooms/booking/",
        "/admin/rooms/roomsettings/",
    ]
    nobody = staff("view_space")
    for url in urls:
        assert nobody.get(url).status_code == 403, url
        assert client.get(url).status_code == 302, url
    reader = staff("view_roomrequest", "view_booking")
    assert reader.get(_url(request)).status_code == 200
    for step in ("bestaetigen", "ablehnen", "link", "notiz"):
        assert reader.post(_url(request), {"schritt": step, "nachricht": "x"}).status_code == 403
    assert reader.post(urls[1], {"schritt": "absagen"}).status_code == 403
    assert reader.post(reverse("admin:rooms_roomrequest_delete", args=[request.pk]), {"post": "yes"}).status_code == 403
    # Nobody gets a private link through Django's "view on site".
    from django.contrib.contenttypes.models import ContentType

    for item in (request, booking, obj, request.space.building):
        kind = ContentType.objects.get_for_model(item)
        assert nobody.get(f"/admin/r/{kind.pk}/{item.pk}/").status_code == 404


# Nothing private in public


def test_nothing_private_anywhere_in_public(client):
    from .test_mcp import _call_tool

    request = wish()
    services.confirm(request, [request.starts_on], message="Vertraulich")
    secret = {"organisation": "Geheimer Verein", "name": SECRETS[0], "occasion": SECRETS[3]}
    book(date(2027, 1, 24), "10:00", "12:00", data=secret, public_name="Nicht freigegeben")
    book(date(2027, 1, 24), "14:00", "16:00", is_public=True, public_name="Offenes Turnier", data=secret)
    series("zimmer", data=secret, public_name="Auch nicht freigegeben")
    rebuild()
    paths = ["", "?datum=2027-01-23", "halle/?ab=2027-01-20", "halle/belegung.ics", "zimmer/", "zimmer/belegung.ics"]
    texts = {path: client.get(f"/raeume/{path}").content.decode() for path in paths}
    texts["suche"] = client.get("/suche/?q=Turnier").content.decode() + client.get("/suche/?q=Geheim").content.decode()
    calls = [
        ("list_rooms", {}),
        ("find_free_rooms", {"date": "2027-01-24"}),
        ("room_free_times", {"room": "halle", "date": "2027-01-20"}),
        ("search", {"query": "Halle"}),
    ]
    for name, args in calls:
        texts[name] = str(_call_tool(client, name, args).json())
    hidden = [
        *SECRETS,
        "Geheimer Verein",
        "reigegeben",
        "Vertraulich",
        request.reference,
        str(request),
        "Private (",
        "x-",
    ]
    for path, text in texts.items():
        for word in hidden[:-2]:
            assert word not in text, (path, word)
    assert "Offenes Turnier" in texts["halle/?ab=2027-01-20"] and "Offenes Turnier" in texts["halle/belegung.ics"]
    # Assistants only hear free or occupied, not even public names.
    assert "Offenes Turnier" not in texts["room_free_times"] and "occupied" in texts["room_free_times"]


def test_search_finds_rooms_but_no_reservations(client):
    book(date(2027, 1, 24), "14:00", "16:00", is_public=True, public_name="Sommernachtsball")
    rebuild()
    assert [h.title for h in search("Zimmer")] == ["Zimmer"] and not search("Sommernachtsball")


def test_assistant_tools(client):
    from .test_mcp import _call_tool

    book(date(2027, 1, 23), "18:00", "22:00", "teil-a")

    def call(name, **args):
        return _call_tool(client, name, args).json()["result"]

    found = call("find_free_rooms", date="2027-01-23", people=80, **{"from": "19:00", "until": "21:00"})
    assert [r["name"] for r in found["structuredContent"]["free_rooms"]] == ["Teil B"]
    day = call("room_free_times", room="Teil A", date="2027-01-23", days=1)["structuredContent"]["days"][0]
    assert day["times"][1] == {"from": "18:00", "until": "22:00", "state": "occupied"}
    for args in ({"date": "2027-01-23", "from": "19:00"}, {"date": "2020-01-01"}, {"date": "x"}):
        assert call("find_free_rooms", **args)["isError"]
    assert call("room_free_times", room="Unsinn")["isError"]
    SiteConfig.objects.update(modules=["assistants"])
    cache.clear()
    assert "error" in _call_tool(client, "list_rooms").json()


def test_the_list_for_the_caretaker(client):
    building = Building.objects.get()
    building.renew_feed()
    building.save()
    contact = {"name": "Frau X", "phone": "+41 00 7", "occasion": SECRETS[3], "email": "x@example.org"}
    book(date(2027, 1, 6), "18:00", "22:00", data=contact, for_caretaker=True, setup_minutes=30, people=70)
    book(date(2027, 1, 7), "18:00", "22:00", data={**contact, "name": "Herr Y"}, is_public=False)
    path = f"/raeume/hauswart/{building.feed_token}/"
    page = client.get(path).content.decode()
    assert "Frau X, +41 00 7" in page and "Offen ab 17.30" in page and "70" in page
    assert "Herr Y" not in page and SECRETS[3] not in page and "x@example.org" not in page
    feed = client.get(f"{path}termine.ics").content.decode()
    assert "Frau X" not in feed and "Halle: Private" in feed and "Offen ab 17.30 Uhr" in feed
    assert client.get("/raeume/hauswart/falsch/").status_code == 410
    desk = clerk()
    url = reverse("admin:rooms_building_renew_feed", args=[building.pk])
    assert desk.post(url, {"_form_submitted": "on"}).status_code in (204, 302)
    assert client.get(path).status_code == 410
    change = reverse("admin:rooms_building_change", args=[building.pk])
    assert "/raeume/hauswart/" in desk.get(change).content.decode()
    assert "/raeume/hauswart/" not in staff("view_building").get(change).content.decode()


# Deleting


def test_personal_data_goes_after_the_last_date(monkeypatch):
    request, declined = wish(), wish("2027-05-08")
    services.confirm(request, [request.starts_on])
    services.decline(declined, "Nein")
    request.refresh_from_db()
    declined.refresh_from_db()
    assert request.delete_on == date(2027, 2, 22) and declined.delete_on == date(2027, 2, 3)
    booking = Booking.objects.get()
    services.move(booking, booking.space, *span(date(2027, 3, 6), time(18), time(22)))
    request.refresh_from_db()
    assert request.delete_on == date(2027, 4, 5)
    single = book(date(2027, 1, 10), "10:00", "12:00", data={"name": SECRETS[0]})
    obj, _ = series("zimmer", data={"name": SECRETS[0]})
    monkeypatch.setattr(timezone, "now", lambda: datetime(2027, 4, 5, 3, tzinfo=UTC))
    assert tasks.nightly() == 3
    assert not RoomRequest.objects.exists() and not Booking.objects.filter(pk__in=[booking.pk, single.pk]).exists()
    assert Series.objects.filter(pk=obj.pk).exists() and Erasure.objects.count() == 3
    monkeypatch.setattr(timezone, "now", lambda: datetime(2027, 8, 2, 3, tzinfo=UTC))
    tasks.nightly()
    assert not Series.objects.exists() and not Booking.objects.exists()


def test_mails_wait_until_they_are_sent(monkeypatch):
    request = wish()
    Mail.objects.all().delete()
    mails.tell(request, "link")
    Mail.objects.update(created_at=NOW - timedelta(minutes=10))
    monkeypatch.setattr("django.core.mail.EmailMessage.send", lambda self: 1 / 0)
    tasks.send_open_mails()
    assert Mail.objects.get().sent_at is None and Mail.objects.get().content["to"] == SECRETS[1]
    monkeypatch.undo()
    monkeypatch.setattr(timezone, "now", lambda: NOW)


def test_wrong_key_is_explained(client, settings):
    request, booking = wish(), book(date(2027, 1, 24), "10:00", "12:00", data={"name": "X"})
    token = request.token
    settings.FORMS_KEY = Fernet.generate_key().decode()
    assert client.get(f"/raeume/anfrage/{token}/").status_code == 503
    desk = clerk()
    assert desk.get(_url(request)).status_code == 302
    assert "Nicht lesbar" in desk.get("/admin/rooms/booking/wochenplan/?ab=2027-01-24").content.decode()
    assert desk.get(reverse("admin:rooms_booking_change", args=[booking.pk])).status_code == 200


# Together


def test_the_service_leads_to_the_rooms(client):
    service = Service.objects.create(
        title="Raum mieten", slug="raum", summary="x", action="contact", department=Department.objects.first()
    )
    RoomSettings.objects.update(service=service)
    assert 'href="/raeume/"' in client.get("/dienstleistungen/raum/").content.decode()
    SiteConfig.objects.update(modules=[])
    assert 'href="/raeume/"' not in client.get("/dienstleistungen/raum/").content.decode()


def test_the_demo_has_everything_to_try(client, monkeypatch, settings):
    from django.core.management import call_command

    monkeypatch.undo()
    settings.CELERY_TASK_ALWAYS_EAGER, settings.ADMIN_REQUIRE_2FA = True, False
    settings.SITE_PASSWORD = ""
    settings.FORMS_KEY = Fernet.generate_key().decode()
    call_command("load_commune", "demo/musterwil", reset=True, verbosity=0)
    assert Booking.objects.filter(status="confirmed").count() > 30
    asked = RoomRequest.objects.get(space__slug="mehrzweckhalle")
    clock = Clock()
    space = clock.house.spaces[asked.space_id]
    assert services.clashes(clock.house, space, clock.dates(asked).wanted)  # One conflict to solve
    assert client.get("/raeume/").status_code == 200
    assert 'href="/raeume/"' in client.get("/dienstleistungen/raum-oder-turnhalle-mieten/").content.decode()
    # The public demo has no admin and keeps nothing about people.
    settings.DEMO_FOLDER, settings.ADMIN_ENABLED = "demo/musterwil", False
    call_command("load_commune", "demo/musterwil", reset=True, verbosity=0)
    assert not RoomRequest.objects.exists() and Booking.objects.exists()
    assert not Booking.objects.exclude(data_encrypted=b"").exists()
    assert not Series.objects.exclude(data_encrypted=b"").exists()


def test_every_part_of_the_desk_is_reachable_from_the_week_plan():
    page = clerk().get("/admin/rooms/booking/wochenplan/").content.decode()
    assert "Schliessungen" in page and "Nutzergruppen" in page and "/admin/rooms/roomrequest/" in page
