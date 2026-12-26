"""Looks at one PDF or picture on stdin, in a process of its own with limits, and without Django.

Prints one JSON object per line, the most reliable facts first, so that a time limit only costs the rest.
"""

import io
import json
import re
import resource
import sys

SCALE = re.compile(r"\b1\s?:\s?(\d{1,2}[' ’]?\d{3}|\d{1,4})\b")
# "1:30" may be a time of day, so only the scales that plans really use are read.
SCALES = {5, 10, 20, 25, 50, 100, 200, 250, 500, 1000, 2000, 2500, 5000, 10000, 25000}
FORMATS = {"A0": (841, 1189), "A1": (594, 841), "A2": (420, 594), "A3": (297, 420), "A4": (210, 297), "A5": (148, 210)}


def say(**facts):
    print(json.dumps(facts), flush=True)


def paper(width, height):
    short, long = sorted((width, height))
    for name, (a, b) in FORMATS.items():
        if abs(short - a) <= 6 and abs(long - b) <= 6:
            return name
    return f"{round(short / 10)} × {round(long / 10)} cm"


def look_at_pdf(content):
    from pypdf import PdfReader

    try:
        reader = PdfReader(io.BytesIO(content))
        if reader.is_encrypted and not reader.decrypt(""):
            return say(problem="encrypted")
        pages = len(reader.pages)
        formats = []
        for page in reader.pages[:20]:
            unit = float(page.get("/UserUnit", 1)) * 25.4 / 72
            formats.append(paper(float(page.mediabox.width) * unit, float(page.mediabox.height) * unit))
    except MemoryError:
        return say(problem="slow")
    except Exception:
        return say(problem="broken")
    if not pages:
        return say(problem="broken")
    say(pages=pages, formats=list(dict.fromkeys(formats))[:4])
    found = set()
    for page in reader.pages[:5]:
        try:
            text = page.extract_text()[:50_000]
        except Exception as error:
            # One unreadable page only costs its scales. The parent ignores this, by hand it helps.
            print(f"page skipped: {type(error).__name__}", file=sys.stderr)
            continue
        found |= {int(re.sub(r"\D", "", m)) for m in SCALE.findall(text)} & SCALES
    say(scales=[f"1:{n}" for n in sorted(found)][:4])


def look_at_picture(content):
    from PIL import Image

    try:
        # Reads the head only. The picture is never unpacked, so a bomb does nothing.
        with Image.open(io.BytesIO(content), formats=["JPEG", "PNG"]) as image:
            width, height = image.size
    except Exception:
        return say(problem="broken")
    say(pixels=[width, height], small=max(width, height) < 800)


if __name__ == "__main__":
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))
    resource.setrlimit(resource.RLIMIT_CPU, (10, 10))
    resource.setrlimit(resource.RLIMIT_AS, (700 * 1024**2, 700 * 1024**2))
    data = sys.stdin.buffer.read()
    look_at_pdf(data) if data.startswith(b"%PDF-") else look_at_picture(data)
