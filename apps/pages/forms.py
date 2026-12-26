from django import forms
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone
from unfold.widgets import (
    DATETIME_CLASSES,
    UnfoldAdminFileFieldWidget,
    UnfoldAdminIntegerFieldWidget,
    UnfoldAdminSelectWidget,
    UnfoldAdminTextareaWidget,
    UnfoldAdminTextInputWidget,
    UnfoldBooleanWidget,
)

from apps.core.models import SiteConfig
from apps.core.personal_data import PersonalData

from . import files
from .blocks import BLOCKS, MAX_BLOCKS, BoundBlock, from_data, from_post, media_ids
from .compare import compare
from .models import MAX_LEVELS, Media, Page, make_slug

ANSWERS = [("", "Bitte wählen"), *PersonalData.Answer.choices]


class DayWidget(forms.DateInput):
    """The browser's own date field. It also works in a dialog that is loaded later."""

    input_type = "date"

    def __init__(self):
        super().__init__(attrs={"class": " ".join(DATETIME_CLASSES)}, format="%Y-%m-%d")


def date_field(label, **kwargs):
    return forms.DateField(label=label, required=False, widget=DayWidget(), **kwargs)


# The editor as one form field


class BlocksWidget(forms.Widget):
    template_name = "pages/editor/editor.html"

    def value_from_datadict(self, data, files, name):
        return from_post(data)

    def value_omitted_from_data(self, data, files, name):
        return False

    def get_context(self, name, value, attrs):
        context = super().get_context(name, None, attrs)
        value = value or []
        bound = value if value and isinstance(value[0], BoundBlock) else from_data(value)
        kinds = [
            {
                "kind": kind,
                "empty": BoundBlock(kind, "bbbb"),
                "item": BoundBlock(kind, "bbbb").bind_item("iiii") if kind.item_form else None,
            }
            for kind in BLOCKS.values()
        ]
        context.update(blocks=bound, kinds=kinds, upload_form=MediaUploadForm(auto_id="neu_%s"))
        return context


class BlocksField(forms.Field):
    widget = BlocksWidget

    def clean(self, value):
        valid = [bound.is_valid() for bound in value]
        if len(value) > MAX_BLOCKS:
            raise ValidationError(f"Höchstens {MAX_BLOCKS} Abschnitte. Teilen Sie den Inhalt auf mehrere Seiten auf.")
        if not all(valid):
            raise ValidationError(
                "Einige Abschnitte sind noch nicht vollständig. Sie sind unten geöffnet und markiert."
            )
        return [bound.cleaned() for bound in value]

    def has_changed(self, initial, data):
        return not all([b.is_valid() for b in data]) or [b.cleaned() for b in data] != (initial or [])


def place_choices(page=None):
    """Sections, and the pages in them up to the level where another one still fits."""
    name = SiteConfig.load().name
    pages = Page.objects.in_tree_order()
    depth = 1
    if page and page.pk:
        pages = pages.exclude(path__startswith=page.path)
        depth = max([p.level for p in page.descendants()] or [page.level]) - page.level + 1
    groups = []
    for value, label in Page.Section.choices:
        label = f"Leben in {name}" if value == Page.Section.LIVING else label
        rows = [(f"in:{value}", f"{label}, oberste Ebene")]
        rows += [
            (str(p.pk), f"{'– ' * p.level}{p.title}")
            for p in pages
            if p.section == value and p.level + depth <= MAX_LEVELS
        ]
        groups.append((label, rows))
    return groups


class PlaceMixin:
    def read_place(self, value):
        """(parent, section)"""
        if value.startswith("in:"):
            return None, value[3:]
        parent = Page.objects.get(pk=value)
        return parent, parent.section


class PageForm(PlaceMixin, forms.ModelForm):
    blocks = BlocksField(label="Inhalt", required=False)
    revision = forms.IntegerField(widget=forms.HiddenInput, required=False)
    overwrite = forms.BooleanField(widget=forms.HiddenInput, required=False)
    place = forms.ChoiceField(
        label="Wo soll die Seite stehen?",
        widget=UnfoldAdminSelectWidget(),
        help_text="Später änderbar unter «Adresse ändern».",
    )

    class Meta:
        model = Page
        fields = [
            "title",
            "summary",
            "blocks",
            "menu_title",
            "department",
            "keywords",
            "reviewed_on",
            "personal_data",
            "delete_on",
        ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.conflict = None
        self.fields["revision"].initial = self.instance.revision
        if "place" in self.fields:
            self.fields["place"].choices = place_choices()

    def clean(self):
        data = super().clean()
        if self.instance.pk:
            self.check_revision(data)
        personal = Media.objects.filter(pk__in=media_ids(data.get("blocks") or []), personal_data="yes")
        if data.get("personal_data") == "no" and personal:
            self.add_error(
                "personal_data",
                f"Die Datei «{personal[0]}» enthält Personendaten. Darum gilt das auch für diese Seite.",
            )
        return data

    def check_revision(self, data):
        """Runs inside the transaction of the save, so nobody can slip in between."""
        if not transaction.get_connection().in_atomic_block:
            return
        current = (
            Page.objects.select_for_update(of=("self",))
            .select_related("updated_by", "department")
            .get(pk=self.instance.pk)
        )
        self.current = current
        if data.get("revision") == current.revision or data.get("overwrite"):
            return
        mine = {
            **current.content,
            **{k: data[k] for k in Page.CONTENT if k in data},
            "department": data["department"].pk if data.get("department") else None,
            "reviewed_on": data["reviewed_on"].isoformat() if data.get("reviewed_on") else None,
        }
        self.conflict = {"page": current, "changes": compare(current.content, mine) if "blocks" in data else []}
        raise ValidationError("Nicht gespeichert: Jemand anderes hat diese Seite inzwischen geändert.", code="conflict")


class MoveForm(PlaceMixin, forms.Form):
    place = forms.ChoiceField(label="Wo steht die Seite?", widget=UnfoldAdminSelectWidget())
    slug = forms.CharField(
        label="Letzter Teil der Adresse",
        max_length=80,
        widget=UnfoldAdminTextInputWidget(),
        help_text="Kurz und ohne Leerzeichen. Umlaute werden umgeschrieben.",
    )
    position = forms.IntegerField(
        label="Reihenfolge",
        min_value=0,
        max_value=999,
        required=False,
        widget=UnfoldAdminIntegerFieldWidget(),
        help_text="Kleine Zahlen stehen in Listen zuerst, gleiche nach Alphabet.",
    )

    def __init__(self, *args, page, **kwargs):
        self.page = page
        place = str(page.parent_id) if page.parent_id else f"in:{page.section}"
        super().__init__(*args, initial={"place": place, "slug": page.slug, "position": page.position}, **kwargs)
        self.fields["place"].choices = place_choices(page)

    def clean_slug(self):
        return make_slug(self.cleaned_data["slug"])

    def clean_position(self):
        return self.cleaned_data["position"] or 0

    def clean(self):
        data = super().clean()
        if data.get("place") and data.get("slug"):
            data["parent"], data["section"] = self.read_place(data["place"])
            self.page.check_place(data["parent"], data["slug"])
        return data


class PublishForm(forms.Form):
    revision = forms.IntegerField(widget=forms.HiddenInput)
    personal_data = forms.ChoiceField(
        label="Enthält Personendaten?",
        choices=ANSWERS,
        required=False,
        widget=UnfoldAdminSelectWidget(),
        help_text=Page._meta.get_field("personal_data").help_text,
    )
    delete_on = date_field(
        "Löschen am",
        help_text="Ab diesem Tag ist die Seite nicht mehr öffentlich. Danach wird sie mit allen Versionen gelöscht.",
    )
    public_from = date_field("Öffentlich ab", help_text="Leer: sofort.")
    public_until = date_field("Öffentlich bis", help_text="Leer: ohne Ende. Der letzte Tag zählt mit.")

    def clean_public_from(self):
        value = self.cleaned_data["public_from"]
        if value and value < timezone.localdate():
            raise ValidationError("Dieses Datum ist vorbei.")
        return value


# Library


class MediaForm(forms.ModelForm):
    class Meta:
        model = Media
        fields = ["title", "alt", "is_decorative", "personal_data", "delete_on"]


class MediaUploadForm(forms.ModelForm):
    """Used by the library and inside the editor. A file exists only once every question is answered."""

    upload = forms.FileField(
        label="Datei",
        widget=UnfoldAdminFileFieldWidget(attrs={"accept": ".jpg,.jpeg,.png,.webp,.pdf"}),
        help_text=(
            "Bild (JPG, PNG, WebP bis 15 MB) oder PDF bis 20 MB."
            " Aufnahmeort und andere versteckte Angaben im Bild werden entfernt."
        ),
        error_messages={"required": "Bitte wählen Sie eine Datei."},
    )

    class Meta:
        model = Media
        fields = ["upload", "title", "alt", "is_decorative", "personal_data", "delete_on"]
        widgets = {
            "title": UnfoldAdminTextInputWidget(),
            "alt": UnfoldAdminTextareaWidget(attrs={"rows": 2}),
            "is_decorative": UnfoldBooleanWidget(),
            "personal_data": UnfoldAdminSelectWidget(),
            "delete_on": DayWidget(),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["personal_data"].choices = ANSWERS

    def clean_upload(self):
        upload = self.cleaned_data["upload"]
        # Known before the model checks itself, because only images need a description.
        self.instance.kind = files.sniff(upload)
        if self.instance.is_image:
            files.check_image(upload)
        return upload

    def save(self, commit=True):
        try:
            self.instance.store(self.cleaned_data["upload"])
            return super().save(commit)
        except Exception:
            # A file without its row would never be erased.
            self.instance.remove_files()
            raise
