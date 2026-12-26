"""Checks uploads by their content and turns images into small, clean copies."""

import io
import warnings

from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from PIL import Image, ImageCms, ImageOps

IMAGE_FORMATS = ("JPEG", "PNG", "WEBP")
MAX_IMAGE_BYTES = 15 * 1024 * 1024
MAX_PDF_BYTES = 20 * 1024 * 1024
MAX_PIXELS = 50_000_000
WIDTHS = (480, 960, 1600)
QUALITY = 80


def sniff(upload):
    """'image' or 'pdf', decided by the content. The name and the browser's claim are ignored."""
    upload.seek(0)
    head = upload.read(12)
    if head.startswith(b"%PDF-"):
        upload.seek(max(0, upload.size - 2048))
        if b"%%EOF" not in upload.read():
            raise ValidationError(
                "Dieses PDF ist unvollständig. Bitte speichern Sie es neu und versuchen Sie es noch einmal."
            )
        if upload.size > MAX_PDF_BYTES:
            raise ValidationError("Dieses PDF ist grösser als 20 MB. Bitte verkleinern Sie es.")
        return "pdf"
    if head.startswith((b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n")) or (head[:4] == b"RIFF" and head[8:12] == b"WEBP"):
        if upload.size > MAX_IMAGE_BYTES:
            raise ValidationError("Dieses Bild ist grösser als 15 MB. Bitte verkleinern Sie es.")
        return "image"
    raise ValidationError("Möglich sind Bilder (JPG, PNG, WebP) und PDF-Dateien.")


def _open(upload):
    upload.seek(0)
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", Image.DecompressionBombWarning)
            image = Image.open(upload, formats=IMAGE_FORMATS)
        # The header is enough to refuse an image that would fill the memory.
        if image.width * image.height > MAX_PIXELS:
            raise ValidationError("Dieses Bild hat mehr als 50 Millionen Bildpunkte. Bitte verkleinern Sie es.")
        image.load()
    except ValidationError:
        raise
    except Exception as error:
        raise ValidationError("Dieses Bild lässt sich nicht lesen. Ist die Datei beschädigt?") from error
    return image


def check_image(upload):
    """So that a broken image is refused in the form, not while it is being stored."""
    _open(upload)


def _to_srgb(image):
    """Phones store other colour spaces. The profile is dropped with the rest, so convert first."""
    profile = image.info.get("icc_profile")
    mode = "RGBA" if image.mode in ("RGBA", "LA", "PA") or "transparency" in image.info else "RGB"
    if profile and image.mode in ("RGB", "RGBA", "CMYK", "L"):
        try:
            source = ImageCms.ImageCmsProfile(io.BytesIO(profile))
            return ImageCms.profileToProfile(image, source, ImageCms.createProfile("sRGB"), outputMode=mode)
        except (ImageCms.PyCMSError, ValueError, OSError):
            pass
    return image.convert(mode)


def resized(upload):
    """[(width, height, file)] from small to large. Only pixels survive: no EXIF, no location, no original."""
    image = _to_srgb(ImageOps.exif_transpose(_open(upload)))
    image.info.clear()
    widths = [w for w in WIDTHS if w < image.width] + [min(image.width, WIDTHS[-1])]
    result = []
    for width in dict.fromkeys(widths):
        height = max(1, round(image.height * width / image.width))
        copy = image if width == image.width else image.resize((width, height), Image.Resampling.LANCZOS)
        out = io.BytesIO()
        copy.save(out, "WEBP", quality=QUALITY, method=5, exif=b"", xmp=b"", icc_profile=None)
        result.append((width, height, ContentFile(out.getvalue())))
    return result
