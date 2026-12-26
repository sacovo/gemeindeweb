"""The building blocks of a page.

A block is a form, a template and a few words. It is stored as {"id", "type", "data"}, lists inside it as
data["items"]. To add one, subclass Block, decorate it with @register and import the module when Django starts.
"""

import re
import secrets

import nh3
from django import forms
from django.core.exceptions import ValidationError
from django.db.models import Model
from django.utils.datastructures import MultiValueDict
from django.utils.html import strip_tags
from django.utils.safestring import mark_safe
from unfold.widgets import (
    UnfoldAdminSelectWidget,
    UnfoldAdminTextareaWidget,
    UnfoldAdminTextInputWidget,
)

from apps.core.models import SiteConfig
from apps.directory.models import Department
from apps.news.models import Article, Event
from apps.pii.check import plain
from apps.services.models import Service, Topic

from . import embeds
from .models import Media

UID = re.compile(r"^[a-z0-9]{4,16}$")
MAX_BLOCKS = 60
TAGS = {"p", "br", "strong", "em", "ul", "ol", "li", "a"}
SCHEMES = ("https://", "http://", "mailto:", "tel:")


def new_uid():
    return secrets.token_hex(4)


def clean_html(html):
    """Text, lists and links. No headings: their level depends on the page, so blocks set them."""
    html = re.sub(r"<(/?)(?:div|h[1-6]|blockquote|pre)\b", r"<\1p", html or "")
    html = re.sub(r"<(/?)b\b", r"<\1strong", re.sub(r"<(/?)i\b", r"<\1em", html))
    html = nh3.clean(
        html, tags=TAGS, attributes={"a": {"href"}}, url_schemes={"http", "https", "mailto", "tel"}, link_rel=None
    )

    def paragraphs(match):
        parts = re.split(r"(?:\s*<br>\s*){2,}", match[1])
        parts = [re.sub(r"^(?:\s|<br>|&nbsp;)+|(?:\s|<br>|&nbsp;)+$", "", part) for part in parts]
        return "".join(f"<p>{part}</p>" for part in parts if part)

    html = re.sub(r"<p>(.*?)</p>", paragraphs, html, flags=re.S).strip()
    return html if not html or html.startswith(("<p>", "<ul>", "<ol>")) else f"<p>{html}</p>"


# Fields


class RichWidget(forms.HiddenInput):
    """Unfold's editor. The label is repeated for screen readers, because the real field is hidden."""

    input_type = "text"
    template_name = "pages/editor/rich.html"


class RichField(forms.CharField):
    widget = RichWidget

    def clean(self, value):
        value = clean_html(value)
        if self.required and not strip_tags(value).strip():
            raise ValidationError(self.error_messages["required"])
        return value


class MediaPicker(forms.TextInput):
    template_name = "pages/editor/media.html"

    def get_context(self, name, value, attrs):
        context = super().get_context(name, value, attrs)
        media = Media.objects.filter(pk=value).first() if str(value or "").isdigit() else None
        context.update(media=media, kind=self.kind, is_gone=bool(value) and not media)
        return context


class MediaField(forms.ModelChoiceField):
    def __init__(self, kind, **kwargs):
        self.kind = kind
        noun = "ein Bild" if kind == "image" else "eine Datei"
        errors = {
            "required": f"Bitte wählen Sie {noun}.",
            "invalid_choice": f"Bitte wählen Sie {noun}, das es noch gibt.",
        }
        if kind == "pdf":
            errors["invalid_choice"] = "Bitte wählen Sie eine Datei, die es noch gibt."
        super().__init__(Media.objects.filter(kind=kind), widget=MediaPicker, error_messages=errors, **kwargs)
        self.widget.kind = kind

    def get_queryset(self):
        return self._queryset.not_expired()

    queryset = property(get_queryset, forms.ModelChoiceField.queryset.fset)


class LinkField(forms.CharField):
    """A page on this website (/leben/) or a full address. People also paste www.… and e-mail addresses."""

    def clean(self, value):
        value = super().clean(value)
        if not value or value.startswith(SCHEMES) or re.match(r"^/(?!/)\S*$", value):
            return value
        if re.match(r"^[^\s@/:]+@[^\s@/:]+\.\w+$", value):
            return f"mailto:{value}"
        if re.match(r"^[\w-]+(\.[\w-]+)+(/\S*)?$", value):
            return f"https://{value}"
        raise ValidationError("Das ist keine Adresse. Zum Beispiel: https://www.example.org oder /entsorgung/")


class EmbedField(LinkField):
    """Keeps the ordinary link that apps.pages.embeds builds, never what was pasted."""

    def clean(self, value):
        value = forms.CharField.clean(self, value)
        try:
            return embeds.read(value).link
        except embeds.EmbedError as error:
            raise ValidationError(str(error)) from error


def line(label, required=True, length=120, **kwargs):
    return forms.CharField(
        label=label, required=required, max_length=length, widget=UnfoldAdminTextInputWidget(), **kwargs
    )


def area(label, required=True, length=2000, rows=3, **kwargs):
    widget = UnfoldAdminTextareaWidget(attrs={"rows": rows})
    return forms.CharField(label=label, required=required, max_length=length, widget=widget, **kwargs)


def choice(label, choices, **kwargs):
    kwargs.setdefault("initial", choices[0][0])
    return forms.ChoiceField(label=label, choices=choices, widget=UnfoldAdminSelectWidget(), **kwargs)


def link(label="Adresse", **kwargs):
    widget = UnfoldAdminTextInputWidget(attrs={"list": "seiten-adressen"})
    kwargs.setdefault("help_text", "Titel tippen und Seite wählen, oder eine ganze Adresse einfügen.")
    return LinkField(label=label, max_length=500, widget=widget, **kwargs)


def heading(required=False, **kwargs):
    kwargs.setdefault("help_text", "" if required else "Freiwillig.")
    return line("Überschrift", required=required, **kwargs)


class BlockForm(forms.Form):
    """Conditional fields: {"topic": ("source", "services")} shows topic only if source is services."""

    conditions = {}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, use_required_attribute=False, **kwargs)
        for name, field in self.fields.items():
            if isinstance(field, (RichField, MediaField)):
                field.widget.attrs.update(field=name, label=field.label)
            else:
                field.widget.attrs.update({"data-field": name, "autocomplete": "off"})

    def rows(self):
        """Fields with what the editor needs to show or hide them."""
        for bound in self:
            source, value = self.conditions.get(bound.name, ("", ""))
            yield {"field": bound, "source": source, "value": value}

    def clean(self):
        data = super().clean()
        for name, (source, value) in self.conditions.items():
            if data.get(source) != value:
                # Not visible, so it can neither be wrong nor kept.
                self.errors.pop(name, None)
                data[name] = None
            elif not data.get(name) and name not in self.errors:
                self.add_error(name, "Bitte wählen Sie etwas aus.")
        return data


# Blocks

BLOCKS = {}


def register(cls):
    BLOCKS[cls.key] = cls()
    return cls


class Block:
    key = ""
    label = ""
    hint = ""  # When to use it, in a few words
    icon = "article"  # Material Symbols
    form = BlockForm
    item_form = None
    item_label = "Punkt"
    min_items = 1
    max_items = 40
    template = ""

    @property
    def template_name(self):
        return self.template or f"pages/blocks/{self.key}.html"

    def context(self, data):
        """What the template needs beyond the data. None hides the block, for example if its file is gone."""
        return data


@register
class Text(Block):
    key, label, icon = "text", "Text", "notes"
    hint = "Absätze, Listen und Links"

    class form(BlockForm):
        title = heading()
        body = RichField(label="Text")

    def context(self, data):
        return {**data, "body": mark_safe(clean_html(data["body"]))}


@register
class ImageText(Block):
    key, label, icon = "image_text", "Bild mit Text", "art_track"
    hint = "Ein Bild, daneben der Text dazu"

    class form(BlockForm):
        title = heading()
        image = MediaField("image", label="Bild")
        body = RichField(label="Text")
        side = choice("Das Bild steht", [("left", "Links vom Text"), ("right", "Rechts vom Text")])

    def context(self, data):
        # Without its image the text still says something.
        return {**data, "body": mark_safe(clean_html(data["body"]))}


@register
class Gallery(Block):
    key, label, icon = "gallery", "Bilder", "gallery_thumbnail"
    hint = "Ein grosses Bild oder mehrere zusammen"
    item_label, max_items = "Bild", 24

    class form(BlockForm):
        title = heading()

    class item_form(BlockForm):
        image = MediaField("image", label="Bild")
        caption = line("Bildlegende", required=False, length=200, help_text="Freiwillig. Steht unter dem Bild.")

    def context(self, data):
        items = [i for i in data["items"] if i["image"]]
        return {**data, "items": items} if items else None


@register
class Facts(Block):
    key, label, icon = "facts", "Eckdaten", "list_alt"
    hint = "Begriff und Angabe: Kosten, Ort, Dauer"
    item_label = "Angabe"

    class form(BlockForm):
        title = heading()

    class item_form(BlockForm):
        term = line("Begriff", length=60)
        value = line("Angabe", length=200)


@register
class Steps(Block):
    key, label, icon = "steps", "Schritte", "format_list_numbered"
    hint = "Nummeriert, wenn die Reihenfolge zählt"
    item_label = "Schritt"

    class form(BlockForm):
        title = heading()

    class item_form(BlockForm):
        title = line("Was ist zu tun?")
        text = area("Erklärung", required=False, length=600, rows=2)
        url = link("Link dazu", required=False)
        link_label = line("Text des Links", required=False, length=80, help_text="Zum Beispiel: Umzug melden.")


@register
class Notice(Block):
    key, label, icon = "notice", "Hinweis", "info"
    hint = "Ein Kasten für das, was niemand übersehen darf"

    class form(BlockForm):
        title = heading(required=True)
        text = area("Text", required=False, length=600)
        tone = choice("Art", [("info", "Gut zu wissen"), ("warning", "Wichtig, mit Warnzeichen")])


@register
class Questions(Block):
    key, label, icon = "questions", "Fragen und Antworten", "quiz"
    hint = "Zum Aufklappen, eine Frage pro Zeile"
    item_label = "Frage"

    class form(BlockForm):
        title = heading()

    class item_form(BlockForm):
        question = line("Frage", length=200)
        answer = area("Antwort", rows=4)


@register
class Links(Block):
    key, label, icon = "links", "Links und Dokumente", "link"
    hint = "Andere Seiten oder PDF aus der Mediathek"
    item_label = "Link oder Dokument"

    class form(BlockForm):
        title = heading()

    class item_form(BlockForm):
        kind = choice("Was ist es?", [("url", "Link"), ("file", "PDF aus der Mediathek")])
        label = line("Text", length=160)
        url = link()
        file = MediaField("pdf", label="PDF")
        url.required = file.required = False
        conditions = {"url": ("kind", "url"), "file": ("kind", "file")}

    def context(self, data):
        items = [i for i in data["items"] if i["url"] or i["file"]]
        return {**data, "items": items} if items else None


@register
class Contact(Block):
    key, label, icon = "contact", "Kontakt", "call"
    hint = "Telefon und E-Mail einer Abteilung"

    class form(BlockForm):
        title = heading()
        department = forms.ModelChoiceField(
            Department.objects.all(), label="Abteilung", widget=UnfoldAdminSelectWidget(), empty_label="Bitte wählen"
        )

    def context(self, data):
        department = Department.objects.filter(pk=data["department"]).first()
        return {**data, "department": department} if department else None


@register
class SystemList(Block):
    key, label, icon = "list", "Automatische Liste", "sync"
    hint = "Termine, Neuigkeiten oder Dienstleistungen, immer aktuell"

    class form(BlockForm):
        title = heading(required=True)
        source = choice(
            "Zeigt",
            [
                ("events", "Nächste Veranstaltungen"),
                ("news", "Neuste Mitteilungen aus Aktuelles"),
                ("services", "Dienstleistungen zu einem Thema"),
            ],
        )
        topic = forms.ModelChoiceField(
            Topic.objects.all(),
            label="Thema",
            required=False,
            widget=UnfoldAdminSelectWidget(),
            empty_label="Bitte wählen",
        )
        count = choice("Höchstens", [("3", "3 Einträge"), ("5", "5 Einträge"), ("10", "10 Einträge")])
        conditions = {"topic": ("source", "services")}

    def context(self, data):
        count = int(data["count"])
        if data["source"] == "events":
            return {**data, "events": [e.agenda_row for e in Event.objects.starting()[:count]]}
        if data["source"] == "news":
            return {**data, "articles": Article.objects.published()[:count]}
        topic = Topic.objects.filter(pk=data["topic"]).first()
        services = Service.objects.published().in_topic(topic)[:count] if topic else []
        return {**data, "topic": topic, "services": services} if services else None


@register
class Timeline(Block):
    key, label, icon = "timeline", "Zeitplan", "timeline"
    hint = "Etappen eines Projekts, die jetzige fällt auf"
    item_label = "Etappe"

    class form(BlockForm):
        title = heading()

    class item_form(BlockForm):
        when = line("Wann", length=60, help_text="Zum Beispiel: Frühling 2028.")
        title = line("Etappe")
        text = area("Erklärung", required=False, length=600, rows=2)
        state = choice("Stand", [("planned", "Geplant"), ("current", "Läuft jetzt"), ("done", "Abgeschlossen")])
        url = link("Link dazu", required=False)
        link_label = line("Text des Links", required=False, length=80, help_text="Zum Beispiel: Zum Geschäft.")


def embed_of(link):
    """The embed behind a stored link and whether the commune allows its provider, or (None, False)."""
    try:
        embed = embeds.read(link)
    except embeds.EmbedError:
        return None, False
    return embed, embed.provider.key in SiteConfig.load().embed_providers


@register
class EmbedBlock(Block):
    key, label, icon = "embed", "Video oder Karte einbetten", "smart_display"
    hint = "Von YouTube, map.geo.admin.ch und anderen, lädt erst nach einem Klick"
    template = "pages/blocks/embed.html"

    class form(BlockForm):
        title = heading(
            required=True, help_text="Sagt, was zu sehen ist. Zum Beispiel: Rundgang durch die neue Mehrzweckhalle."
        )
        url = EmbedField(
            label="Adresse oder Einbettungscode",
            widget=UnfoldAdminTextareaWidget(attrs={"rows": 2, "spellcheck": "false"}),
        )
        subtitles = choice(
            "Nur bei Videos: Hat es Untertitel?",
            [("", "Bitte wählen"), ("yes", "Ja"), ("no", "Nein"), ("silent", "Im Video wird nicht gesprochen")],
            required=False,
            help_text="Bei «Nein» steht ein Hinweis beim Video.",
        )
        text = area(
            "Ein Satz dazu", required=False, length=400, rows=2, help_text="Freiwillig. Das Wichtigste in Worten."
        )
        image = MediaField(
            "image", label="Vorschaubild", required=False, help_text="Freiwillig. Wir holen keines beim Anbieter."
        )

        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            allowed = SiteConfig.load().embed_providers
            names = ", ".join(p.name for p in embeds.PROVIDERS.values() if p.key in allowed)
            note = f"Möglich sind: {names}." if names else "Die Gemeinde hat alle Anbieter ausgeschaltet."
            embed, is_on = embed_of(self["url"].value())
            if embed and not is_on:
                note = f"{embed.provider.name} ist ausgeschaltet. Besucherinnen und Besucher sehen nur den Link."
            self.fields["url"].help_text = note

        def clean(self):
            data = super().clean()
            if not data.get("url"):
                return data
            if not embeds.read(data["url"]).provider.is_video:
                data["subtitles"] = ""
            elif not data.get("subtitles"):
                self.add_error("subtitles", "Bitte wählen Sie aus, ob das Video Untertitel hat.")
            return data

    def context(self, data):
        embed, is_on = embed_of(data.get("url"))
        return {**data, "embed": embed, "is_on": is_on} if embed else None


def frame_sources(shown):
    """For the CSP: hosts of the frames in what render_list() returned."""
    return sorted(
        {b["data"]["embed"].provider.source for b in shown if b["key"] == EmbedBlock.key and b["data"]["is_on"]}
    )


def switched_off(blocks):
    """Names of providers that a content uses although the commune does not allow them."""
    found = [embed_of(b["data"].get("url")) for b in blocks if b["type"] == EmbedBlock.key]
    return sorted({embed.provider.name for embed, is_on in found if embed and not is_on})


# From the editor to plain data and back


def as_json(value):
    return value.pk if isinstance(value, Model) else value


class BoundBlock:
    """A block in the editor, with its forms filled from storage or from what was just posted."""

    def __init__(self, kind, uid, post=None, data=None):
        self.kind, self.uid, self.errors = kind, uid, []
        self.prefix = f"b-{uid}"
        self.form = kind.form(prefix=self.prefix, data=post, initial=data)
        self.items = []
        if kind.item_form:
            uids = (
                post.getlist(f"{self.prefix}-item")
                if post is not None
                else [i["id"] for i in (data or {}).get("items", [])]
            )
            stored = {i["id"]: i for i in (data or {}).get("items", [])}
            self.items = [self.bind_item(u, post, stored.get(u)) for u in dict.fromkeys(uids) if is_uid(u)]

    def bind_item(self, uid, post=None, data=None):
        form = self.kind.item_form(prefix=f"{self.prefix}-i-{uid}", data=post, initial=data, empty_permitted=True)
        return {"uid": uid, "form": form}

    @property
    def filled(self):
        """Lines left empty are not an error. They are left out."""
        return [i for i in self.items if i["form"].has_changed()]

    def is_valid(self):
        valid = self.form.is_valid()
        valid = all([i["form"].is_valid() for i in self.filled]) and valid
        self.errors = []
        if self.kind.item_form and len(self.filled) < self.kind.min_items:
            self.errors.append(f"Hier fehlt noch etwas: {self.kind.item_label}.")
        if len(self.items) > self.kind.max_items:
            self.errors.append(f"Höchstens {self.kind.max_items} Einträge.")
        return valid and not self.errors

    @property
    def has_errors(self):
        return bool(self.form.errors or self.errors or any(i["form"].errors for i in self.items))

    def cleaned(self):
        data = {k: as_json(v) for k, v in self.form.cleaned_data.items()}
        if self.kind.item_form:
            data["items"] = [
                {"id": i["uid"], **{k: as_json(v) for k, v in i["form"].cleaned_data.items()}} for i in self.filled
            ]
        return {"id": self.uid, "type": self.kind.key, "data": data}

    @property
    def excerpt(self):
        """One line that tells closed blocks apart."""
        forms_ = [self.form, *(i["form"] for i in self.items[:4])]
        words = []
        for form in forms_:
            for name in ("title", "body", "term", "question", "label", "caption", "text"):
                value = form[name].value() if name in form.fields else ""
                if value:
                    words.append(" ".join(strip_tags(str(value).replace("<", " <")).split()))
                    break
        return " · ".join(words)[:140]


def is_uid(value):
    return bool(UID.match(value))


def from_post(post):
    """Order comes from the order of the hidden "blocks" inputs, so moving a block needs no renumbering."""
    bound, seen = [], set()
    for entry in post.getlist("blocks"):
        uid, _, key = entry.partition(":")
        if key in BLOCKS and is_uid(uid) and uid not in seen:
            seen.add(uid)
            bound.append(BoundBlock(BLOCKS[key], uid, post=post))
    return bound


def from_data(blocks):
    return [BoundBlock(BLOCKS[b["type"]], b["id"], data=b["data"]) for b in blocks if b["type"] in BLOCKS]


def as_post(blocks):
    """Stored data in the form a browser would send it."""
    post = MultiValueDict()

    def put(prefix, values):
        for name, value in values.items():
            if name not in ("id", "items") and value not in (None, "", False):
                post[f"{prefix}-{name}"] = str(value)

    for block in blocks:
        uid = block.setdefault("id", new_uid())
        post.appendlist("blocks", f"{uid}:{block['type']}")
        put(f"b-{uid}", block["data"])
        for item in block["data"].get("items", []):
            item.setdefault("id", new_uid())
            post.appendlist(f"b-{uid}-item", item["id"])
            put(f"b-{uid}-i-{item['id']}", item)
    return post


def clean_blocks(blocks):
    """The same checks as in the editor, for data from elsewhere. Raises ValidationError."""
    cleaned = []
    for bound in from_post(as_post(blocks)):
        if not bound.is_valid():
            raise ValidationError(f"Der Abschnitt «{bound.excerpt or bound.kind.label}» ist noch nicht vollständig.")
        cleaned.append(bound.cleaned())
    return cleaned


def _values(blocks, field_type):
    """(form field name, value holder) for every field of a type, in blocks and their items."""
    for block in blocks:
        kind = BLOCKS.get(block.get("type"))
        if not kind:
            continue
        for form, holders in ((kind.form, [block["data"]]), (kind.item_form, block["data"].get("items", []))):
            for name, field in form.base_fields.items() if form else ():
                if isinstance(field, field_type):
                    for holder in holders:
                        yield name, field, holder


def sanitise(blocks):
    """Runs on every save, whichever way the content came in."""
    for name, _, holder in _values(blocks, RichField):
        holder[name] = clean_html(holder.get(name))
    return blocks


def media_ids(blocks):
    return {holder[name] for name, _, holder in _values(blocks, MediaField) if holder.get(name)}


def text_of(blocks):
    """All words of a page, for the search."""
    fields = _values(blocks, forms.CharField)
    return " ".join(str(h[n]) for n, f, h in fields if h.get(n) and not isinstance(f, LinkField))


def texts_of(content):
    """[(label, text)] for the check for personal data. One line per field, so that names keep apart."""
    names = {"title": "Titel", "menu_title": "Kurzer Titel", "summary": "Kurz gesagt", "keywords": "Suchbegriffe"}
    pairs = [(label, content[name]) for name, label in names.items()]
    for block in content["blocks"]:
        lines = []
        for name, field, holder in _values([block], forms.CharField):
            value = str(holder.get(name) or "")
            if isinstance(field, LinkField):
                value = value.partition(":")[2] if value.startswith(("mailto:", "tel:")) else ""
            elif isinstance(field, RichField):
                # Addresses behind links are public as well.
                value = plain("\n".join([value, *re.findall(r'href="(?:mailto|tel):([^"]+)"', value)]))
            lines.append(value)
        if block["type"] in BLOCKS:
            pairs.append((BLOCKS[block["type"]].label, "\n".join(filter(None, lines))))
    return pairs


def render_list(blocks):
    """What the public template loops over. Heading levels follow from the order: nobody has to think of them."""
    media = {m.pk: m for m in Media.objects.not_expired().filter(pk__in=media_ids(blocks))}
    shown, has_heading = [], False
    for block in blocks:
        kind = BLOCKS.get(block["type"])
        if not kind:
            continue
        data = {**block["data"]}
        if kind.item_form:
            data["items"] = [{**item} for item in data["items"]]
        for name, _, holder in _values([{**block, "data": data}], MediaField):
            holder[name] = media.get(holder.get(name))
        data = kind.context(data)
        if data is None:
            continue
        has_heading = has_heading or bool(data.get("title"))
        shown.append(
            {
                "id": block["id"],
                "key": kind.key,
                "template": kind.template_name,
                "level": 3 if has_heading else 2,
                "data": data,
            }
        )
    return shown
