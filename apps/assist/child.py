"""Reads words and table cells with their position from a PDF on stdin, JSON on stdout. "images" gives pictures.

Runs in a process of its own, with limits, without Django and without our secrets. Hostile files end here.
"""

import base64
import io
import json
import resource
import sys

MAX_WORDS = 30_000


def limit():
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))
    resource.setrlimit(resource.RLIMIT_CPU, (60, 60))
    resource.setrlimit(resource.RLIMIT_AS, (1200 * 1024**2, 1200 * 1024**2))


def images(max_pages):
    """Pictures for the clerk to compare with, as JPEG in base64."""
    import pypdfium2

    limit()
    result = []
    document = pypdfium2.PdfDocument(sys.stdin.buffer.read())
    for number in range(min(len(document), max_pages)):
        page = document[number]
        width, height = page.get_size()
        picture = page.render(scale=min(1500 / max(width, height), 4)).to_pil().convert("RGB")
        out = io.BytesIO()
        picture.save(out, "JPEG", quality=70, optimize=True)
        result.append(base64.b64encode(out.getvalue()).decode())
    return {"images": result}


def main(max_pages):
    import pdfplumber
    from pdfplumber.utils.exceptions import PdfminerException

    limit()
    try:
        pdf = pdfplumber.open(io.BytesIO(sys.stdin.buffer.read()))
    except PdfminerException as error:
        return {"error": "encrypted" if "Password" in repr(error) else "broken"}
    pages, count = [], 0
    for page in pdf.pages[:max_pages]:
        # Print shops sometimes set every letter twice on the same spot.
        page = page.dedupe_chars()
        words = [
            [w["text"], round(w["x0"], 1), round(w["x1"], 1), round(w["top"], 1), round(w["bottom"], 1)]
            for w in page.extract_words()
        ]
        count += len(words)
        if count > MAX_WORDS:
            break
        tables = [[[round(n, 1) for n in cell] for cell in table.cells] for table in page.find_tables()]
        area = page.width * page.height
        covered = max((i["width"] * i["height"] for i in page.images), default=0) / area if area else 0
        # A picture of the whole page and nothing drawn on it: a scanner has guessed the text. Other pages only have
        # a background picture.
        drawn = len(page.lines) + len(page.rects) + len(page.curves)
        # A page with few words that is mostly pictures, or whose letters are drawn as thousands of curves
        spread = sum(i["width"] * i["height"] for i in page.images) / area if area else 0
        picture = len(words) < 150 and (spread > 0.4 or len(page.curves) > 3000)
        pages.append({"words": words, "tables": tables, "scanned": covered > 0.8 and drawn < 3, "picture": picture})
        page.close()
    return {"pages": pages, "total": len(pdf.pages)}


if __name__ == "__main__":
    try:
        result = (images if sys.argv[1] == "images" else main)(int(sys.argv[2]))
    except Exception:
        # No traceback: it could contain parts of the document.
        result = {"error": "broken"}
    sys.stdout.write(json.dumps(result))
