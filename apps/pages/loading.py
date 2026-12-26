"""Content for load_commune: a library and pages. They pass the same checks as in the admin."""

import hashlib
import re

from django.core.files import File
from django.utils.formats import date_format

from apps.core.loading import to_date
from apps.directory.models import Department
from apps.politics.models import Business, BusinessDocument
from apps.services.models import Topic

from .blocks import clean_blocks, new_uid
from .models import Media, Page

DATE = re.compile(r"^@(.+)\|(.+)$")


def remove_files():
    """Before a reset, as long as the rows still know their files."""
    Media.remove_all_files()


def load_pages(source):
    data, folder, files = source.read("pages", {}), source.folder / "media", {}
    for row in data.get("media", []):
        name = row.pop("file")
        with (folder / name).open("rb") as handle:
            checksum = hashlib.sha256(handle.read()).hexdigest()
            media = Media.objects.filter(checksum=checksum).first() or Media()
            for key, value in {"personal_data": "no", **row}.items():
                setattr(media, key, value)
            if not media.pk:
                media.store(File(handle, name=name))
            media.full_clean(exclude=["bytes"])
            media.save()
        files[name] = media
    for row in data.get("documents", []):
        BusinessDocument.objects.filter(business__number=row["business"], title=row["title"]).update(
            file=files[row["file"]], url=""
        )

    def value_of(key, value):
        """Names in the files become what the database knows them by."""
        if isinstance(value, list):
            return [{k: value_of(k, v) for k, v in item.items()} for item in value]
        if key in ("image", "file") and value:
            return files[value].pk
        if key == "department" and value:
            return Department.objects.get(slug=value).pk
        if key == "topic" and value:
            return Topic.objects.get(slug=value).pk
        if key == "url" and str(value).startswith("business:"):
            return Business.objects.get(number=value.removeprefix("business:")).get_absolute_url()
        date = DATE.match(value) if isinstance(value, str) else None
        if date:
            day = date[1]
            return date_format(to_date(int(day) if day.lstrip("-").isdigit() else day), date[2])
        return value

    def add(rows, parent=None):
        for position, row in enumerate(rows):
            children, slug = row.pop("children", []), row.pop("slug")
            page = Page.objects.filter(path=Page.path_for(parent, slug)).first() or Page(slug=slug, parent=parent)
            page.section = row.pop("section", page.section)
            page.position = position
            page.department = Department.objects.filter(slug=row.pop("department", None)).first()
            page.reviewed_on = to_date(row.pop("reviewed_on", 0))
            blocks = [
                {"id": new_uid(), "type": block.pop("type"), "data": {k: value_of(k, v) for k, v in block.items()}}
                for block in row.pop("blocks", [])
            ]
            page.blocks = clean_blocks(blocks)
            for key, value in row.items():
                setattr(page, key, value)
            page.save()
            page.publish(None, "no")
            add(children, page)

    add(data.get("pages", []))
