"""The pages of a document reader (text and HTML tables with their place) as numbered lines.

Everything becomes words with positions again, so that the same code works out the dates as for any other PDF.
"""

import re
from html.parser import HTMLParser

from .source import Word, read_pages

_MARKS = re.compile(r"!\[[^\]]*\]\([^)]*\)|[*_#`|\\$]")


class _Table(HTMLParser):
    """Cells with their place: [(row, column, rows, columns, text)]."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.cells, self.taken, self.row, self.current = [], set(), -1, None

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self.row += 1
        elif tag in ("td", "th"):
            self._close()
            spans = dict(attrs)
            rows, columns = (self._number(spans.get(name)) for name in ("rowspan", "colspan"))
            row, column = max(self.row, 0), 0
            while (row, column) in self.taken:
                column += 1
            self.taken |= {(row + r, column + c) for r in range(rows) for c in range(columns)}
            self.current = [row, column, rows, columns, ""]
        elif tag in ("br", "p", "li", "div") and self.current:
            self.current[4] += "\n"

    @staticmethod
    def _number(value):
        return min(max(int(value), 1), 60) if value and value.isdigit() else 1

    def handle_endtag(self, tag):
        if tag in ("td", "th", "tr", "table"):
            self._close()

    def handle_data(self, data):
        if self.current:
            self.current[4] += data

    def _close(self):
        if self.current:
            self.cells.append(tuple(self.current))
            self.current = None


def read_reader(pages, year):
    source = read_pages([_page(page) for page in pages[:30]], year)
    # Nothing on our side can confirm what a machine has seen in a picture.
    source.is_scan = True
    return source


def _page(page):
    words, tables = [], []
    blocks = [_block(block) for block in page["blocks"][:2000]]
    if not any(blocks):
        # Without places at least the order is right.
        blocks = [("text", 0, i * 14, 600, i * 14 + 12, line) for i, line in enumerate(page["markdown"].splitlines())]
    for block in filter(None, blocks):
        kind, x0, y0, x1, y1, content = block
        if kind == "table" and "<" in content:
            _place_table(content, words, tables, x0, y0, x1, y1)
        elif kind != "image":
            words += _place(_tidy(content), x0, y0, x1, y1)
    return words, tables


def _block(block):
    """Untrusted: only the fields we know, if they have the right form."""
    try:
        place = [float(block[name]) for name in ("top_left_x", "top_left_y", "bottom_right_x", "bottom_right_y")]
        if place[2] <= place[0] or place[3] <= place[1]:
            return None
        return (str(block["type"]), *place, str(block["content"])[:400_000])
    except (KeyError, TypeError, ValueError):
        return None


def _tidy(text):
    lines = [re.sub(r"[ \t]+", " ", _MARKS.sub(" ", line)).strip() for line in text.split("\n")]
    return [line for line in lines if line]


def _place(lines, x0, y0, x1, y1):
    """Spreads the lines over the area they came from."""
    if not lines:
        return []
    height = (y1 - y0) / len(lines)
    width = (x1 - x0) / max(len(line) for line in lines)
    return [
        Word(m[0], x0 + m.start() * width, x0 + m.end() * width, y0 + i * height, y0 + (i + 0.85) * height)
        for i, line in enumerate(lines)
        for m in re.finditer(r"\S+", line)
    ]


def _place_table(html, words, tables, x0, y0, x1, y1):
    parser = _Table()
    parser.feed(html)
    parser._close()
    cells = [(r, c, rs, cs, _tidy(text)) for r, c, rs, cs, text in parser.cells]
    if not cells:
        return
    heights = {}
    for row, _, rows, _, text in cells:
        for r in range(row, row + rows):
            heights[r] = max(heights.get(r, 1), -(-len(text) // rows))
    count = max(heights) + 1
    line_height = (y1 - y0) / sum(heights.get(r, 1) for r in range(count))
    starts = [y0]
    for r in range(count):
        starts.append(starts[-1] + heights.get(r, 1) * line_height)
    column = (x1 - x0) / max(c + cs for _, c, _, cs, _ in cells)
    boxes = []
    for row, c, rows, columns, text in cells:
        box = [x0 + c * column, starts[row], x0 + (c + columns) * column, starts[min(row + rows, count)]]
        boxes.append(box)
        if text:
            longest = max(len(line) for line in text)
            middle, half = (box[1] + box[3]) / 2, len(text) * line_height / 2
            right = box[0] + 2 + min(longest * 0.55 * line_height, box[2] - box[0] - 4)
            words += _place(text, box[0] + 2, middle - half, max(right, box[0] + 3), middle + half)
    tables.append(boxes)
