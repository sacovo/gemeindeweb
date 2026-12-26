"""Takes names, phone numbers and the like out of the lines before they are stored or sent. Dates do not need them."""

import re

from apps.pii import rules
from apps.pii.check import check_text, describe

_ADDRESSES = re.compile(r"\S+@\S+|(?:https?://|www\.)\S+|(?:\+41|\b0\d\d)[\s/]?\d{3}[\s/.]?\d\d[\s/.]?\d\d\b")
GAP = "[…]"


def redact(source):
    """Returns what was found in words, without repeating it."""
    counts = {}
    for line in source.lines:
        line.text = _ADDRESSES.sub(GAP, line.text)
    text = "\n".join(line.text for line in source.lines)
    # People in office are taken out as well. A waste calendar does not need them.
    findings = sorted(check_text(text).findings, key=lambda f: f.start)
    start = 0
    for line in source.lines:
        end = start + len(line.text)
        inside = [f for f in findings if f.start < end and f.end > start]
        new, cursor = "", start
        for finding in inside:
            if finding.start < cursor and finding.end <= cursor:
                continue
            new += text[cursor : max(finding.start, cursor)] + GAP
            cursor = min(max(finding.end, cursor), end)
            counts[finding.category] = counts.get(finding.category, 0) + 1
        line.text = new + text[cursor:end]
        start = end + 1
    counts.pop(rules.OFFICIAL, None)
    return describe(counts)
