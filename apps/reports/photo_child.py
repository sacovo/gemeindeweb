"""Makes our two copies of one photo from stdin, in a process of its own with limits, and without settings or secrets.

A small file can ask for hours of work or all of the memory. Such a file ends here and not the website.
"""

import io
import resource
import sys
import warnings
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from PIL import Image, ImageOps  # noqa: E402

from apps.pages.files import IMAGE_FORMATS, MAX_PIXELS, to_srgb  # noqa: E402

LARGE, SMALL = 1600, 480


def webp(image, longest):
    copy = image.copy()
    copy.thumbnail((longest, longest), Image.Resampling.LANCZOS)
    out = io.BytesIO()
    copy.save(out, "WEBP", quality=75, method=4, exif=b"", xmp=b"", icc_profile=None)
    return out.getvalue()


def copies(content):
    """(small, large), or None if the photo has too many pixels."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", Image.DecompressionBombWarning)
        image = Image.open(io.BytesIO(content), formats=IMAGE_FORMATS)
    # The header is enough to refuse an image that would fill the memory.
    if image.width * image.height > MAX_PIXELS:
        return None
    image.draft("RGB", (LARGE, LARGE))  # Reads a large JPEG at a smaller size, which saves most of the memory
    image = to_srgb(ImageOps.exif_transpose(image))
    if image.mode == "RGBA":
        # Under a transparent part the old pixels are often still there. Whoever erased something means it.
        image = Image.alpha_composite(Image.new("RGBA", image.size, "white"), image)
    image = image.convert("RGB")
    image.info.clear()
    return webp(image, SMALL), webp(image, LARGE)


if __name__ == "__main__":
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))
    resource.setrlimit(resource.RLIMIT_CPU, (10, 10))
    resource.setrlimit(resource.RLIMIT_AS, (1000 * 1024**2, 1000 * 1024**2))
    try:
        found = copies(sys.stdin.buffer.read())
    except Exception:
        sys.exit(1)
    if found is None:
        sys.exit(2)
    small, large = found
    sys.stdout.buffer.write(len(small).to_bytes(4) + small + large)
