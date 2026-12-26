from datetime import date, timedelta

import pytest
from django.utils import timezone

from apps.waste.models import CollectionDate, Schedule, WasteType, Zone

pytestmark = pytest.mark.django_db


@pytest.fixture
def friday():
    waste_type = WasteType.objects.create(name="Kehricht", slug="kehricht")
    zone = Zone.objects.create(name="Zone 2", slug="zone-2")
    return Schedule.objects.create(
        waste_type=waste_type, zone=zone, weekday=4, starts_on=date(2027, 3, 1), ends_on=date(2027, 4, 9)
    )


def test_dates_and_holiday_exception(friday):
    friday.exceptions.create(original_date=date(2027, 3, 26), new_date=date(2027, 3, 25), reason="Karfreitag")
    friday.generate()
    days = list(friday.generated.values_list("date", flat=True))
    assert days == [
        date(2027, 3, 5),
        date(2027, 3, 12),
        date(2027, 3, 19),
        date(2027, 3, 25),
        date(2027, 4, 2),
        date(2027, 4, 9),
    ]


def test_cancelled_without_replacement_and_no_duplicates(friday):
    friday.exceptions.create(original_date=date(2027, 3, 26))
    friday.generate()
    friday.generate()
    assert friday.generated.count() == 5


def test_zone_filter_keeps_dates_for_everyone(friday):
    other = Zone.objects.create(name="Zone 1", slug="zone-1")
    CollectionDate.objects.create(date=date(2027, 3, 6), waste_type=friday.waste_type)
    friday.generate()
    assert CollectionDate.objects.for_zone(other).count() == 1


def test_calendar_and_remembered_zone(client, friday):
    soon = timezone.localdate() + timedelta(days=3)
    CollectionDate.objects.create(
        date=soon, waste_type=friday.waste_type, zone=friday.zone, note="früher, wegen Ostern"
    )
    body = client.get("/entsorgung/kalender.ics?zone=zone-2").content.decode()
    assert f"DTSTART;VALUE=DATE:{soon:%Y%m%d}\r\n" in body and "früher\\, wegen Ostern" in body
    assert all(len(line.encode()) <= 75 for line in body.split("\r\n"))
    assert client.get("/entsorgung/?zone=zone-2").cookies["zone"].value == "zone-2"
    assert "Sammeltage für Zone 2" in client.get("/entsorgung/").content.decode()


def test_home_shows_one_entry_for_the_next_collection_day(friday):
    from apps.core.views import next_collection

    paper = WasteType.objects.create(name="Altpapier", slug="altpapier")
    other = Zone.objects.create(name="Zone 1", slug="zone-1")
    soon = timezone.localdate() + timedelta(days=2)
    CollectionDate.objects.create(date=soon, waste_type=friday.waste_type, zone=friday.zone, note="statt Freitag")
    CollectionDate.objects.create(date=soon, waste_type=paper)
    CollectionDate.objects.create(date=soon + timedelta(days=1), waste_type=friday.waste_type, zone=other)
    entry = next_collection(None)
    assert (entry["date"], entry["title"]) == (soon, "Altpapier, Kehricht")
    assert entry["meta"] == "Ganze Gemeinde, Zone 2, statt Freitag"
    assert next_collection(other)["title"] == "Altpapier"


def test_no_collection_dates_is_fine(client):
    assert client.get("/").status_code == client.get("/leben/").status_code == 200
