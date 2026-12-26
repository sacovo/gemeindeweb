"""Minimal iCalendar output (RFC 5545)."""

from datetime import UTC, timedelta

from django.http import HttpResponse
from django.utils import timezone


def _escape(text):
    return str(text).replace("\\", "\\\\").replace(";", r"\;").replace(",", r"\,").replace("\n", r"\n")


def _fold(line):
    out, current = [], b""
    for char in line:
        raw = char.encode()
        if len(current) + len(raw) > 74:
            out.append(current.decode())
            current = b" "
        current += raw
    return "\r\n".join([*out, current.decode()])


def calendar_response(name, events, filename, host):
    """events: dicts with uid, title, start (date or aware datetime), optional end (exclusive), location, description.

    Without an end, a date lasts one day and a time two hours.
    """
    stamp = timezone.now().astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//gemeindeweb//DE", f"X-WR-CALNAME:{_escape(name)}"]
    for e in events:
        start = e["start"]
        lines += ["BEGIN:VEVENT", f"UID:{e['uid']}@{host}", f"DTSTAMP:{stamp}"]
        if hasattr(start, "hour"):
            start = start.astimezone(UTC)
            end = e["end"].astimezone(UTC) if e.get("end") else start + timedelta(hours=2)
            lines += [f"DTSTART:{start:%Y%m%dT%H%M%SZ}", f"DTEND:{end:%Y%m%dT%H%M%SZ}"]
        else:
            lines += [
                f"DTSTART;VALUE=DATE:{start:%Y%m%d}",
                f"DTEND;VALUE=DATE:{e.get('end') or start + timedelta(days=1):%Y%m%d}",
                "TRANSP:TRANSPARENT",
            ]
        lines.append(f"SUMMARY:{_escape(e['title'])}")
        for key in ("location", "description"):
            if e.get(key):
                lines.append(f"{key.upper()}:{_escape(e[key])}")
        lines.append("END:VEVENT")
    lines.append("END:VCALENDAR")
    body = "\r\n".join(_fold(line) for line in lines) + "\r\n"
    return HttpResponse(
        body,
        content_type="text/calendar; charset=utf-8",
        headers={"Content-Disposition": f'inline; filename="{filename}"'},
    )
