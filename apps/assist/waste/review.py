"""What the clerk sees: old and new side by side, with the source and what the checks found."""

from dataclasses import dataclass, field

from .checks import DOUBT, STOP, absent_types, listed, unaccounted, unused_rhythms
from .dates import MONTHS, WEEKDAYS
from .groups import Group, iso
from .plans import confirmed_by, current, findings, hand_moves, missing_types, names, preselected, seal
from .source import REFUSALS, Source


@dataclass
class Card:
    index: int
    group: Group
    seal: str
    findings: list
    old: object
    moves: list
    lines: list
    months: list
    level: str
    preselected: bool
    # The earlier year with the same rhythm
    confirmed: int | None = None
    summary: str = ""
    counts: tuple = field(default=())

    @property
    def is_stopped(self):
        return self.level == STOP


def build(entry):
    """(cards that need a look, quiet cards, applied cards, what is left over)"""
    source = Source.load(entry.source)
    groups = [Group(**data) for data in entry.groups]
    cards = [_card(i, group, groups, source, entry) for i, group in enumerate(groups)]
    cards.sort(key=lambda c: (c.group.type_name, c.group.zone_name))
    ids = names().types
    left = [
        {"line": line, "days": listed(days, 8)}
        for line, days in unaccounted(groups, source)
        if line.is_clear() or entry.proposed_by  # pieces of neighbouring columns say nothing to anybody
    ]
    by_reader = [group for group in groups if group.lines or not group.by_hand]
    refused = not by_reader and any(warning in REFUSALS for warning in source.warnings)
    rest = {
        "refused": refused,
        # What was not understood would only be nonsense to read
        "days": [] if refused else left,
        "rhythms": []
        if refused
        else [line for line in unused_rhythms(groups, source, ids) if line.is_clear() or entry.proposed_by],
        "types": missing_types(groups, entry.year) if source.lines or groups else [],
        "absent": [(name, ids[name]) for name in absent_types(groups, ids)],
        "warnings": source.warnings,
    }
    open_cards = [c for c in cards if not c.group.applied]
    return (
        [c for c in open_cards if not c.preselected],
        [c for c in open_cards if c.preselected],
        [c for c in cards if c.group.applied],
        rest,
    )


def _card(index, group, groups, source, entry):
    old = current(group.type_id, group.zone_id, entry.year) if group.type_id else current(None, None, entry.year)
    found = findings(group, groups, source, entry.year, old) if not group.applied else []
    levels = {f.level for f in found}
    level = STOP if STOP in levels else DOUBT if DOUBT in levels else ""
    doubtful = {day for f in found if f.level in (STOP, DOUBT) for day in f.days}
    moves = [
        {"value": f"{group.key}|{original.isoformat()}", "text": text}
        for original, _, _, state, text in hand_moves(group, old, entry.year)
        if state == "keep"
    ]
    return Card(
        index=index,
        group=group,
        seal=seal(group, entry.year),
        findings=found,
        old=old,
        moves=moves,
        lines=[line for line in source.lines if line.number in group.lines],
        months=_months(group, old, entry.year, doubtful),
        level=level,
        preselected=preselected(group, found, entry.year, by_model=bool(entry.proposed_by)),
        confirmed=confirmed_by(group, entry.year) if not group.applied else None,
        summary=_difference(group, old, entry.year),
        counts=(len(old.days), len(group.days())),
    )


def _difference(group, old, year):
    if not old.days or old.year != year:
        return ""
    before, after = set(old.days), set(group.days())
    more, less = after - before, before - after
    if not more and not less:
        return "Gleich wie bisher."
    parts = [f"Neu dazu: {listed(more)}." if more else "", f"Fällt weg: {listed(less)}." if less else ""]
    return " ".join(filter(None, parts))


def _months(group, old, year, doubtful):
    """One row per month, both years next to each other. The replacement for 1 January may lie in December before."""
    after, before = group.days(), old.days
    same_year = old.year == year
    reasons = {iso(e["new"]): e["reason"] or "verschoben" for e in group.exceptions if e["new"]}
    rows = []
    keys = sorted({(d.year - year, d.month) for d in after} | {(d.year - (old.year or year), d.month) for d in before})
    for offset, month in keys:
        new = [d for d in after if (d.year - year, d.month) == (offset, month)]
        was = [d for d in before if (d.year - (old.year or year), d.month) == (offset, month)]
        rows.append(
            {
                "name": MONTHS[month - 1] + (f" {year + offset}" if offset else ""),
                "old": [{"text": _short(d), "gone": same_year and d not in after} for d in was],
                "new": [
                    {
                        "text": _short(d),
                        "added": same_year and bool(before) and d not in before,
                        "doubt": d in doubtful,
                        "reason": reasons.get(d, ""),
                    }
                    for d in new
                ],
                "differs": len(new) != len(was) if before else False,
            }
        )
    return rows


def _short(day):
    return f"{WEEKDAYS[day.weekday()][:2]} {day.day}."
