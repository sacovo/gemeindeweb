"""The whole dossier as one ZIP, written while it is sent. Nothing unencrypted touches the disk."""

import re
import zipfile

from django.utils import timezone

from apps.forms import crypto

from . import storage
from .models import Dossier, Snapshot


class _Pipe:
    """Takes what zipfile writes and hands it on. It cannot seek, so zipfile puts the sizes behind each file."""

    def __init__(self):
        self.waiting = []

    def write(self, data):
        self.waiting.append(bytes(data))
        return len(data)

    def flush(self):
        pass

    def take(self):
        data, self.waiting = b"".join(self.waiting), []
        return data


def _short(text):
    return re.sub(r"[^\w-]+", "_", text).strip("_")[:40]


def names(contents):
    """{file id: name in the ZIP}. Numbered, so two files with the same name both survive."""
    rows = {f["id"]: f for content in contents for f in content["files"]}
    return {
        pk: f"Unterlagen/{i:02d}_{_short(f['document'])}_{re.sub(r'[^\w .()-]', '_', f['name'])}"
        for i, (pk, f) in enumerate(rows.items(), 1)
    }


def stream(dossier, contents, files):
    """`contents` are the decrypted snapshots, `files` the sent files. Both were checked before."""
    pipe = _Pipe()
    in_zip = names(contents)
    checksums = []
    with zipfile.ZipFile(pipe, "w", zipfile.ZIP_STORED) as archive:
        for snapshot, content in zip(dossier.snapshots.all(), contents, strict=True):
            label = f"{'Gesuch' if dossier.is_application else 'Voranfrage'}_{dossier}_{snapshot.number}"
            archive.writestr(f"{label}.pdf", crypto.decrypt(snapshot.pdf_encrypted))
            archive.writestr(f"{label}.json", Snapshot.canonical(content))
            checksums += [f"{snapshot.pdf_sha256}  {label}.pdf", f"{snapshot.sha256}  {label}.json"]
            yield pipe.take()
        for file in files:
            name = in_zip[str(file.pk)]
            info = zipfile.ZipInfo(name, timezone.localtime(file.created_at).timetuple()[:6])
            with archive.open(info, "w", force_zip64=True) as target:
                for part in storage.read(file):
                    target.write(part)
                    yield pipe.take()
            checksums.append(f"{file.sha256}  {name}")
            yield pipe.take()
        archive.writestr("Pruefsummen_SHA256.txt", "\n".join(checksums) + "\n")
    yield pipe.take()
    # Only now has everything left the server.
    Dossier.objects.filter(pk=dossier.pk).update(downloaded_at=timezone.now())
