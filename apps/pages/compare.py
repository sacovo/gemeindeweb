"""What differs between two contents, in words a clerk would use. Nothing is stored."""

import re
from difflib import SequenceMatcher

from django import forms
from django.utils.formats import date_format
from django.utils.html import format_html, format_html_join, strip_tags

from apps.directory.models import Department

from .blocks import BLOCKS, MediaField
from .models import Media

FIELDS = {
    "title": "Titel",
    "menu_title": "Kurzer Titel",
    "summary": "Kurz gesagt",
    "keywords": "Suchbegriffe",
    "department": "Zuständig",
    "reviewed_on": "Zuletzt geprüft",
}
CONTEXT = 6  # unchanged words shown around a change


def _plain(value):
    text = re.sub(r'<a href="([^"]*)">(.*?)</a>', r"\2 (\1)", str(value), flags=re.S)
    text = re.sub(r"</(p|li)>", " ", text.replace("<br>", " ").replace("<li>", "• "))
    return " ".join(strip_tags(text).split()).replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">")


def _words(old, new):
    """Old and new text in one line, with <del> and <ins>. Long unchanged parts are shortened."""
    before, after = _plain(old).split(), _plain(new).split()
    parts = []
    codes = SequenceMatcher(None, before, after, autojunk=False).get_opcodes()
    for position, (tag, a1, a2, b1, b2) in enumerate(codes):
        if tag == "equal":
            words = before[a1:a2]
            first, last = position == 0, position == len(codes) - 1
            keep_start, keep_end = 0 if first else CONTEXT, 0 if last else CONTEXT
            if len(words) > keep_start + keep_end + 1:
                tail = words[-keep_end:] if keep_end else []
                words = [*words[:keep_start], "…", *tail]
            parts.append(("{}", " ".join(words)))
            continue
        if a2 > a1:
            parts.append(("<del>{}</del>", " ".join(before[a1:a2])))
        if b2 > b1:
            parts.append(("<ins>{}</ins>", " ".join(after[b1:b2])))
    return format_html_join(" ", "{}", ((format_html(template, text),) for template, text in parts))


def _readable(field, value):
    """Numbers and codes become what the editor shows."""
    if value in (None, "", False):
        return ""
    if isinstance(field, MediaField):
        media = Media.objects.not_expired().filter(pk=value).first()
        return media.title if media else "gelöschte Datei"
    if isinstance(field, forms.ModelChoiceField):
        return str(field.queryset.filter(pk=value).first() or "gelöscht")
    if isinstance(field, forms.ChoiceField):
        return dict(field.choices).get(value, value)
    return value


def _changes(form, old, new):
    details = []
    for name, field in form.base_fields.items():
        before, after = _readable(field, old.get(name)), _readable(field, new.get(name))
        if _plain(before) != _plain(after):
            details.append({"label": field.label, "text": _words(before, after)})
    return details


def _name(data):
    for key in ("title", "term", "question", "label", "caption", "body", "text"):
        if data.get(key):
            words = _plain(data[key]).split()
            return " ".join(words[:7]) + (" …" if len(words) > 7 else "")
    return ""


def _label(block):
    kind = BLOCKS.get(block["type"])
    label, name = kind.label if kind else "Abschnitt", _name(block["data"])
    if not name and block["data"].get("items"):
        name = _name(block["data"]["items"][0])
    return f"{label} «{name}»" if name else label


def _reordered(old, new):
    before, after = [i["id"] for i in old], [i["id"] for i in new]
    return [i for i in before if i in after] != [i for i in after if i in before]


def _item_changes(kind, old, new):
    details = []
    before, after = {i["id"]: i for i in old}, {i["id"]: i for i in new}
    for uid, item in before.items():
        if uid not in after:
            details.append({"label": f"{kind.item_label} entfernt", "text": format_html("<del>{}</del>", _name(item))})
    for uid, item in after.items():
        if uid not in before:
            details.append({"label": f"{kind.item_label} neu", "text": format_html("<ins>{}</ins>", _name(item))})
        else:
            for change in _changes(kind.item_form, before[uid], item):
                details.append(
                    {"label": f"{_name(item) or kind.item_label}: {change['label']}", "text": change["text"]}
                )
    if _reordered(old, new):
        details.append({"label": "Reihenfolge", "text": "geändert"})
    return details


def compare(old, new):
    """[{"kind": "added" | "changed" | "removed" | "moved", "verb", "label", "details"}]"""
    result = []

    def add(kind, label, details=()):
        verbs = {"added": "Neu", "changed": "Geändert", "removed": "Entfernt", "moved": "Verschoben"}
        result.append({"kind": kind, "verb": verbs[kind], "label": label, "details": list(details)})

    for name, label in FIELDS.items():
        before, after = old.get(name) or "", new.get(name) or ""
        if before == after:
            continue
        if name == "department":
            names = dict(Department.objects.filter(pk__in=[v for v in (before, after) if v]).values_list("pk", "name"))
            before, after = names.get(before, ""), names.get(after, "")
        if name == "reviewed_on":
            from datetime import date

            before, after = (date_format(date.fromisoformat(v), "j. F Y") if v else "" for v in (before, after))
        add("changed", label, [{"label": "", "text": _words(before, after)}])

    before, after = {b["id"]: b for b in old["blocks"]}, {b["id"]: b for b in new["blocks"]}
    for uid, block in after.items():
        kind = BLOCKS.get(block["type"])
        if uid not in before:
            add("added", _label(block))
        elif kind and before[uid]["data"] != block["data"]:
            details = _changes(kind.form, before[uid]["data"], block["data"])
            if kind.item_form:
                details += _item_changes(kind, before[uid]["data"].get("items", []), block["data"].get("items", []))
            if details:
                add("changed", _label(block), details)
    for uid, block in before.items():
        if uid not in after:
            add("removed", _label(block))
    if _reordered(old["blocks"], new["blocks"]):
        add("moved", "Die Reihenfolge der Abschnitte ist anders.")
    return result
