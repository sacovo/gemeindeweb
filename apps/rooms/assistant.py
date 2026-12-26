"""What assistants may know: free or occupied. Public names stay on the website, so nothing here reads them."""

from datetime import time, timedelta

from django.urls import reverse
from django.utils import timezone

from apps.core.modules import is_enabled
from apps.mcp.tools import (
    READ_ONLY_ANNOTATIONS,
    ToolInputError,
    abs_url,
    date_arg,
    envelope,
    int_arg,
    render_result,
    str_arg,
)

from .availability import DAY, House, at, fits, span
from .models import Space

ROOMS_NOTE = (
    "Only free or occupied times are shown, never who uses a room. A request on the website is not a booking until the "
    "municipality confirms it."
)


def room_facts(space):
    return {
        "name": space.name,
        "slug": space.slug,
        "building": space.building.name,
        "part_of": space.parent.name if space.parent_id else None,
        "summary": space.summary,
        "capacity": space.capacity,
        "equipment": space.equipment_list,
        "access": space.accessibility,
        "can_be_requested_online": space.may_request,
        "tariffs_not_binding": [{"group": t.group.name, "price": t.text, "note": t.note} for t in _tariffs(space)],
    }


def _tariffs(space):
    return space.tariffs.select_related("group")


def _clock(value):
    return f"{timezone.localtime(value):%H:%M}"


def wanted_span(day, begins, ends):
    """Raises ValueError with a text for the assistant."""
    today = timezone.localdate()
    if day is None:
        raise ValueError("Parameter 'date' is required.")
    if not today <= day <= today + timedelta(days=1100):
        raise ValueError("Parameter 'date' must be today or later, at most three years ahead.")
    if not begins and not ends:
        return None
    try:
        return span(day, time.fromisoformat(begins), time.fromisoformat(ends))
    except ValueError as error:
        raise ValueError("Parameters 'from' and 'until' are both needed, in HH:MM format.") from error


def free_rooms(day, wanted, people):
    house = House()
    rooms = [s for s in house.public() if fits(s, people)]
    busy = house.busy(rooms, at(day, time.min) - DAY, at(day + DAY, time.min) + DAY)
    for space in rooms:
        free = [p for p in house.day_parts(space, day, busy[space.pk]) if p.is_free]
        if wanted and not (house.is_open(space, *wanted) and house.is_free(space, *wanted, busy[space.pk])):
            continue
        if free or wanted:
            yield {
                "name": space.name,
                "building": space.building.name,
                "capacity": space.capacity,
                "free": [{"from": _clock(p.start), "until": _clock(p.end)} for p in free],
                "url": space.get_absolute_url(),
            }


def day_facts(house, space, first, count):
    return [
        {
            "date": day.isoformat(),
            "closed": bool(closure) or not parts,
            "times": [
                {"from": _clock(p.start), "until": _clock(p.end), "state": "free" if p.is_free else "occupied"}
                for p in parts
            ],
        }
        for day, closure, parts in house.days(space, first, count)
    ]


def tool_list_rooms(request, site, args):
    people = int_arg(args, "people", None, min_value=1, max_value=9999)
    rooms = [
        {**room_facts(s), "url": abs_url(request, s.get_absolute_url())} for s in House().public() if fits(s, people)
    ]
    body = envelope(request, site, {"rooms": rooms, "note": ROOMS_NOTE}, url_path=reverse("rooms"))
    return render_result(body, f"{len(rooms)} Räume und Hallen.")


def tool_find_free_rooms(request, site, args):
    day = date_arg(args, "date")
    people = int_arg(args, "people", None, min_value=1, max_value=9999)
    try:
        wanted = wanted_span(day, str_arg(args, "from", max_length=5), str_arg(args, "until", max_length=5))
    except ValueError as error:
        raise ToolInputError(str(error)) from error
    rooms = [{**facts, "url": abs_url(request, facts["url"])} for facts in free_rooms(day, wanted, people)]
    payload = {"date": day.isoformat(), "free_rooms": rooms, "note": ROOMS_NOTE}
    body = envelope(request, site, payload, url_path=reverse("rooms"))
    return render_result(body, f"{len(rooms)} Räume sind am {day:%d.%m.%Y} frei.")


def tool_room_free_times(request, site, args):
    slug = str_arg(args, "room", required=True, max_length=80)
    days = int_arg(args, "days", 7, min_value=1, max_value=14)
    today = timezone.localdate()
    first = date_arg(args, "date") or today
    if not today <= first <= today + timedelta(days=1100):
        raise ToolInputError("Parameter 'date' must be today or later, at most three years ahead.")
    house = House()
    space = next((s for s in house.public() if slug.lower() in (s.slug, s.name.lower())), None)
    if space is None:
        names = ", ".join(s.slug for s in house.public())
        raise ToolInputError(f"Unknown room '{slug}'. Available rooms: {names or 'none'}.")
    payload = {"room": room_facts(space), "days": day_facts(house, space, first, days), "note": ROOMS_NOTE}
    body = envelope(request, site, payload, url_path=space.get_absolute_url())
    return render_result(body, f"Freie Zeiten: {space.name}.")


def _space_hit(pk):
    space = Space.objects.filter(pk=pk, is_public=True).first() if is_enabled("rooms") else None
    return space and {"title": space.name, "summary": space.summary, "url": space.get_absolute_url()}


TOOLS = [
    {
        "name": "list_rooms",
        "position": 130,
        "title": "List rooms and halls",
        "description": "List rooms and halls of the municipality that can be used, with size, equipment and tariffs.",
        "german_summary": "Listet Räume und Hallen mit Grösse, Ausstattung und Tarifen.",
        "requires_module": "rooms",
        "inputSchema": {
            "type": "object",
            "properties": {
                "people": {"type": "integer", "minimum": 1, "maximum": 9999, "description": "Minimum capacity."},
            },
            "additionalProperties": False,
        },
        "annotations": READ_ONLY_ANNOTATIONS,
        "handler": tool_list_rooms,
    },
    {
        "name": "find_free_rooms",
        "position": 150,
        "title": "Find free rooms on a date",
        "description": (
            "Return rooms that are free on a date, optionally at a time and for a number of people. Shows only free "
            "times, never who uses a room."
        ),
        "german_summary": "Zeigt, welche Räume an einem Tag frei sind. Nie, wer sie sonst benützt.",
        "requires_module": "rooms",
        "inputSchema": {
            "type": "object",
            "properties": {
                "date": {"type": "string", "description": "Date in YYYY-MM-DD format."},
                "from": {"type": "string", "description": "Optional start, HH:MM local time. Needs 'until'."},
                "until": {"type": "string", "description": "Optional end, HH:MM. Earlier than 'from': next day."},
                "people": {"type": "integer", "minimum": 1, "maximum": 9999},
            },
            "required": ["date"],
            "additionalProperties": False,
        },
        "annotations": READ_ONLY_ANNOTATIONS,
        "handler": tool_find_free_rooms,
    },
    {
        "name": "room_free_times",
        "position": 160,
        "title": "Free times of one room",
        "description": "Return the free and occupied times of one room for up to 14 days. Never who uses it.",
        "german_summary": "Zeigt freie und besetzte Zeiten eines Raums. Nie, wer ihn benützt.",
        "requires_module": "rooms",
        "inputSchema": {
            "type": "object",
            "properties": {
                "room": {"type": "string", "description": "Slug or name of the room from list_rooms."},
                "date": {"type": "string", "description": "First day in YYYY-MM-DD format. Default: today."},
                "days": {"type": "integer", "minimum": 1, "maximum": 14, "default": 7},
            },
            "required": ["room"],
            "additionalProperties": False,
        },
        "annotations": READ_ONLY_ANNOTATIONS,
        "handler": tool_room_free_times,
    },
]
SEARCH_HITS = {"rooms.space": _space_hit}
