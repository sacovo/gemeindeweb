"""From confirmed groups to collection plans, and back."""

import hashlib
import json
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from apps.assist.models import CalendarImport
from apps.waste.models import CollectionDate, Schedule, ScheduleException, WasteType, Zone

from .checks import DOUBT, INFO, Finding, Old, check_group, day_text, is_doubtful, same_rhythm
from .groups import Group, iso, whole_year
from .proposal import Names
from .source import Source


class Stale(Exception):
    """Somebody changed the plans or the proposal in the meantime. The message is for the clerk."""


def names():
    """The commune's collected waste types and its zones."""
    return Names(
        dict(WasteType.objects.filter(is_collected=True).values_list("name", "pk")),
        dict(Zone.objects.values_list("name", "pk")),
    )


def _period(year):
    span = whole_year(year)
    return iso(span["from"]), iso(span["to"])


def _schedules(type_id, zone_id, year):
    start, end = _period(year)
    return Schedule.objects.filter(waste_type_id=type_id, zone_id=zone_id, starts_on__lte=end, ends_on__gte=start)


def _single(type_id, zone_id, year):
    start, end = _period(year)
    return CollectionDate.objects.filter(
        waste_type_id=type_id, zone_id=zone_id, schedule=None, date__gte=start, date__lte=end
    )


def _days(type_id, zone_id, year):
    """Generated days belong to the year of their plan, also when 1 January was moved to December."""
    start, end = _period(year)
    rows = CollectionDate.objects.filter(waste_type_id=type_id, zone_id=zone_id, date__gte=start, date__lte=end)
    days = set(rows.values_list("date", flat=True))
    moved = ScheduleException.objects.filter(
        schedule__in=_schedules(type_id, zone_id, year), original_date__gte=start, original_date__lte=end
    )
    return sorted(days | {e.new_date for e in moved if e.new_date and e.new_date < start})


def current(type_id, zone_id, year):
    """What the website shows for that year, or for the year before if there is nothing yet."""
    for wanted in (year, year - 1):
        days = _days(type_id, zone_id, wanted)
        if not days:
            continue
        start, end = _period(wanted)
        schedules = list(_schedules(type_id, zone_id, wanted).prefetch_related("exceptions"))
        single = list(_single(type_id, zone_id, wanted))
        shown = Group(
            type_id,
            "",
            weekly=[
                {
                    "weekday": s.weekday,
                    "from": max(s.starts_on, start).isoformat(),
                    "to": min(s.ends_on, end).isoformat(),
                }
                for s in schedules
            ],
            dates=[d.date.isoformat() for d in single],
        )
        moves = [
            (e.original_date, e.new_date, e.reason)
            for s in schedules
            for e in s.exceptions.all()
            if start <= e.original_date <= end
        ]
        return Old(wanted, days, shown.rhythm(), moves, [(d.date, d.note) for d in single if d.note])
    return Old()


def hand_moves(group, old, year):
    """Moves that somebody entered by hand: [(original, new, reason, what happens, sentence)].

    "same": the new calendar has them as well. "keep": they still fit and stay unless the clerk says otherwise.
    "lost": they cannot stay, and the clerk has to know.
    """
    if old.year != year:
        return []
    days, moved = set(group.days()), group.moved()
    result = []
    for original, new, reason in old.moves:
        text = f"{day_text(original)} → {day_text(new) if new else 'fällt aus'}" + (f" ({reason})" if reason else "")
        if original not in days and (new is None or new in days):
            result.append((original, new, reason, "same", text))
        elif original in group.regular_days() and original not in moved:
            result.append((original, new, reason, "keep", text))
        else:
            result.append((original, new, reason, "lost", text))
    return result


def lost_notes(group, old, year):
    """Single days with a note that the new calendar does not have, or has without the note."""
    if old.year != year:
        return []
    days = set(group.days())
    return [f"{day_text(day)}: {note}" for day, note in old.notes if day not in days or note != group.note]


def findings(group, groups, source, year, old):
    result = check_group(group, groups, source, year, old, tuple(names().zones))
    lost = [text for *_, state, text in hand_moves(group, old, year) if state == "lost"]
    if lost:
        text = f"Von Hand verschoben, im neuen Kalender anders: {'; '.join(lost)}."
        result.insert(0, Finding(DOUBT, text))
    notes = lost_notes(group, old, year)
    if notes:
        more = f" und {len(notes) - 3} weitere" if len(notes) > 3 else ""
        result.append(Finding(INFO, f"Diese Hinweise fallen weg: {'; '.join(notes[:3])}{more}."))
    both = (
        CollectionDate.objects.filter(waste_type_id=group.type_id, date__year=year)
        .exclude(zone_id=group.zone_id)
        .filter(zone_id__isnull=bool(group.zone_id))
        if group.type_id
        else CollectionDate.objects.none()
    )
    if both.exists():
        where = "die ganze Gemeinde" if group.zone_id else "einzelne Zonen"
        result.append(Finding(DOUBT, f"Für {where} sind schon Sammeltage dieser Abfallart da. Einwohner sehen beides."))
    return result


def state_of(type_id, zone_id, year):
    """Everything that applying would replace, as plain data."""
    return {
        "schedules": [
            {
                "weekday": s.weekday,
                "from": s.starts_on.isoformat(),
                "to": s.ends_on.isoformat(),
                "exceptions": [
                    [e.original_date.isoformat(), e.new_date.isoformat() if e.new_date else "", e.reason]
                    for e in s.exceptions.all()
                ],
            }
            for s in _schedules(type_id, zone_id, year).order_by("weekday", "starts_on", "ends_on", "pk")
        ],
        "dates": [[d.date.isoformat(), d.note] for d in _single(type_id, zone_id, year).order_by("date", "note", "pk")],
    }


def _print(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()[:24]


def seal(group, year):
    """What the clerk has seen. If the plan or the proposal changes, the seal does not fit any more."""
    state = state_of(group.type_id, group.zone_id, year) if group.type_id else {}
    return _print([group.data(), state])


@transaction.atomic
def apply(pk, chosen, *, keep_moves):
    """Writes the chosen groups: {key: seal}. All of them or none.

    keep_moves: ("key", original day) for the moves by hand that stay.
    """
    entry = CalendarImport.objects.select_for_update().get(pk=pk)
    if entry.state not in (CalendarImport.State.REVIEW, CalendarImport.State.APPLIED):
        raise Stale("Dieser Import ist abgeschlossen.")
    # One import at a time, also against somebody else's
    list(WasteType.objects.select_for_update().order_by("pk"))
    source = Source.load(entry.source)
    groups = [Group(**data) for data in entry.groups]
    done = []
    for group in groups:
        if group.key not in chosen or group.applied:
            continue
        if chosen[group.key] != seal(group, entry.year):
            raise Stale(f"{group.title}: Der Plan wurde inzwischen geändert. Bitte sehen Sie ihn nochmals an.")
        old = current(group.type_id, group.zone_id, entry.year)
        if any(f.level == "stop" for f in findings(group, groups, source, entry.year, old)):
            raise Stale(f"{group.title}: Bitte zuerst korrigieren.")
        kept = [
            {"original": o.isoformat(), "new": n.isoformat() if n else "", "reason": r, "computed": False}
            for o, n, r, state, _ in hand_moves(group, old, entry.year)
            if state == "keep" and (group.key, o.isoformat()) in keep_moves
        ]
        entry.before.setdefault(group.key, state_of(group.type_id, group.zone_id, entry.year))
        group.exceptions = sorted([*group.exceptions, *kept], key=lambda e: e["original"])
        _clear(group.type_id, group.zone_id, entry.year)
        _write(group)
        group.applied = True
        entry.after[group.key] = _print(state_of(group.type_id, group.zone_id, entry.year))
        done.append(group)
    if done:
        entry.groups = [group.data() for group in groups]
        entry.state, entry.applied_at = CalendarImport.State.APPLIED, timezone.now()
        entry.save()
    return done


def _clear(type_id, zone_id, year):
    """Plans that reach into other years keep their part there."""
    start, end = _period(year)
    for schedule in _schedules(type_id, zone_id, year):
        exceptions = list(schedule.exceptions.all())
        for first, last in (
            (schedule.starts_on, start - timedelta(days=1)),
            (end + timedelta(days=1), schedule.ends_on),
        ):
            if first <= last and (first < start or last > end):
                part = Schedule.objects.create(
                    waste_type_id=type_id, zone_id=zone_id, weekday=schedule.weekday, starts_on=first, ends_on=last
                )
                for e in exceptions:
                    if first <= e.original_date <= last:
                        part.exceptions.create(original_date=e.original_date, new_date=e.new_date, reason=e.reason)
                part.generate()
        schedule.delete()
    _single(type_id, zone_id, year).delete()


def _write(group):
    moved = group.moved()
    placed = set()
    for rule in group.weekly:
        schedule = Schedule.objects.create(
            waste_type_id=group.type_id,
            zone_id=group.zone_id,
            weekday=rule["weekday"],
            starts_on=iso(rule["from"]),
            ends_on=iso(rule["to"]),
        )
        for day in schedule.dates():
            exception = moved.get(day[0])
            if exception and day[0] not in placed:
                placed.add(day[0])
                schedule.exceptions.create(
                    original_date=day[0],
                    new_date=iso(exception["new"]) if exception["new"] else None,
                    reason=exception["reason"][:100],
                )
        # dates() has already read the exceptions once
        Schedule.objects.get(pk=schedule.pk).generate()
    single = []
    for text in group.dates:
        exception = moved.get(iso(text)) if iso(text) not in placed else None
        if exception and not exception["new"]:
            continue
        day = iso(exception["new"]) if exception else iso(text)
        note = (exception["reason"] or "verschoben") if exception else group.note
        single.append(CollectionDate(date=day, note=note[:160], waste_type_id=group.type_id, zone_id=group.zone_id))
    CollectionDate.objects.bulk_create(single)


def _ids(key, groups):
    return next((g.type_id, g.zone_id) for g in groups if g.key == key)


def changed_since(entry):
    """Titles of the groups whose plans somebody changed after the import. Undoing would remove that work."""
    groups = [Group(**data) for data in entry.groups]
    return [
        next(g.title for g in groups if g.key == key)
        for key, mark in entry.after.items()
        if _print(state_of(*_ids(key, groups), entry.year)) != mark
    ]


@transaction.atomic
def undo(pk, *, even_if_changed=False):
    entry = CalendarImport.objects.select_for_update().get(pk=pk)
    list(WasteType.objects.select_for_update().order_by("pk"))
    last = CalendarImport.last_applied()
    if entry.state != CalendarImport.State.APPLIED or last is None or last.pk != entry.pk:
        raise Stale("Nur der letzte Import lässt sich rückgängig machen.")
    if not entry.before:
        raise Stale("Dieser Import ist zu alt, der frühere Stand ist nicht mehr gespeichert.")
    if changed_since(entry) and not even_if_changed:
        raise Stale("Seit dem Import wurde etwas geändert. Bitte bestätigen Sie, dass das verloren geht.")
    groups = [Group(**data) for data in entry.groups]
    for key, state in entry.before.items():
        type_id, zone_id = _ids(key, groups)
        if (
            not WasteType.objects.filter(pk=type_id).exists()
            or zone_id
            and not Zone.objects.filter(pk=zone_id).exists()
        ):
            continue  # deleted in the meantime, nothing to bring back to
        _remove_all(type_id, zone_id, entry.year, state)
        for plan in state["schedules"]:
            schedule = Schedule.objects.create(
                waste_type_id=type_id,
                zone_id=zone_id,
                weekday=plan["weekday"],
                starts_on=iso(plan["from"]),
                ends_on=iso(plan["to"]),
            )
            for original, new, reason in plan["exceptions"]:
                schedule.exceptions.create(original_date=original, new_date=new or None, reason=reason)
            Schedule.objects.get(pk=schedule.pk).generate()
        CollectionDate.objects.bulk_create(
            CollectionDate(date=iso(day), note=note, waste_type_id=type_id, zone_id=zone_id)
            for day, note in state["dates"]
        )
    entry.state = CalendarImport.State.UNDONE
    entry.save(update_fields=["state"])
    return entry


def _remove_all(type_id, zone_id, year, state):
    """The plans of the import, and the parts in other years that _clear() split off from the old plans."""
    _schedules(type_id, zone_id, year).delete()
    _single(type_id, zone_id, year).delete()
    start, end = _period(year)
    for plan in state["schedules"]:
        parts = Schedule.objects.filter(waste_type_id=type_id, zone_id=zone_id, weekday=plan["weekday"])
        if iso(plan["from"]) < start:
            parts.filter(starts_on=plan["from"], ends_on=start - timedelta(days=1)).delete()
        if iso(plan["to"]) > end:
            parts.filter(starts_on=end + timedelta(days=1), ends_on=plan["to"]).delete()


def missing_types(groups, year):
    """Collected waste types that are on the website but not in the proposal. They stay as they are."""
    have = {(g.type_id, g.zone_id) for g in groups}
    result = []
    types, zones = names().types, {pk: name for name, pk in names().zones.items()}
    for name, pk in types.items():
        for zone_id in [None, *zones]:
            if (pk, zone_id) not in have and _days(pk, zone_id, year):
                result.append(f"{name}, {zones.get(zone_id, 'ganze Gemeinde')}")
        if not any(g.type_id == pk for g in groups) and not any(r.startswith(f"{name}, ") for r in result):
            result.append(name)
    return result


def preselected(group, found, year=None, *, by_model=False):
    """Only what no check has a question about, and never from a scan or for a missing waste type.

    Without a model an earlier year has to confirm it as well: the rules do not notice what they have misread.
    What somebody has just typed in is their own word.
    """
    if group.applied or is_doubtful(found):
        return False
    typed = group.by_hand and not group.lines
    return typed or by_model or bool(confirmed_by(group, year))


def confirmed_by(group, year):
    """The last year on the website with this waste type and zone, if it has the same rhythm. Otherwise None."""
    if not group.type_id or not year:
        return None
    for before in range(year - 1, year - 4, -1):
        days = _days(group.type_id, group.zone_id, before)
        if days:
            return before if same_rhythm(days, group.days()) else None
    return None
