"""Draws the pictures of Musterwil. Nothing here shows a real place.

Needs Playwright, Chromium and Pillow on your computer: python demo/musterwil/media/draw.py
"""

import io
import os
import random
from pathlib import Path

from PIL import Image
from playwright.sync_api import sync_playwright

HERE = Path(__file__).parent
INK, PINE, LEAF, MOSS, PALE = "#17382f", "#1d5c4a", "#3f8a6e", "#8fb996", "#c9dcc0"
SKY, CREAM, SUN, BRICK, CLAY, STONE = "#dbe9e4", "#f6efdf", "#efb54a", "#c25c3a", "#e08e66", "#b9b2a2"


def poly(points, fill, extra=""):
    return f'<polygon points="{" ".join(f"{x},{y}" for x, y in points)}" fill="{fill}" {extra}/>'


def rect(x, y, w, h, fill, extra=""):
    return f'<rect x="{x}" y="{y}" width="{w}" height="{h}" fill="{fill}" {extra}/>'


def circle(x, y, r, fill, extra=""):
    return f'<circle cx="{x}" cy="{y}" r="{r}" fill="{fill}" {extra}/>'


def path(d, fill="none", extra=""):
    return f'<path d="{d}" fill="{fill}" {extra}/>'


def tree(x, y, s=1.0, color=LEAF):
    """A round tree, lit from the left."""
    return (
        rect(x - 5 * s, y - 60 * s, 10 * s, 60 * s, INK)
        + f'<ellipse cx="{x}" cy="{y - 105 * s}" rx="{52 * s}" ry="{66 * s}" fill="{color}"/>'
        + path(f"M{x} {y - 171 * s}a{52 * s} {66 * s} 0 0 1 0 {132 * s}z", PINE, 'opacity=".45"')
    )


def fir(x, y, s=1.0):
    parts = [rect(x - 5 * s, y - 24 * s, 10 * s, 24 * s, INK)]
    for i, w in enumerate((56, 44, 31)):
        top, base = y - (100 + i * 42) * s, y - (20 + i * 42) * s
        parts.append(poly([(x - w * s, base), (x, top), (x + w * s, base)], PINE))
        parts.append(poly([(x, base), (x, top), (x + w * s, base)], INK, 'opacity=".5"'))
    return "".join(parts)


def windows(x, y, cols, rows, w=26, h=38, dx=52, dy=66, fill=INK):
    return "".join(
        rect(x + c * dx, y + r * dy, w, h, fill) + rect(x + c * dx, y + r * dy, w / 2 - 1.5, h, "#fff", 'opacity=".16"')
        for c in range(cols)
        for r in range(rows)
    )


def house(x, y, w, h, roof, wall=CREAM, cols=2, rows=1):
    """Gable towards us, with a shaded side."""
    side = w * 0.55
    return (
        rect(x + w, y - h, side, h, wall)
        + rect(x + w, y - h, side, h, INK, 'opacity=".22"')
        + rect(x, y - h, w, h, wall)
        + poly([(x, y - h), (x + w / 2, y - h - w * 0.5), (x + w, y - h)], wall)
        + poly(
            [
                (x + w / 2, y - h - w * 0.56),
                (x + w / 2 + side, y - h - w * 0.56),
                (x + w + side + 10, y - h + 8),
                (x + w + 10, y - h + 8),
            ],
            roof,
        )
        + path(
            f"M{x - 10} {y - h + 8}L{x + w / 2} {y - h - w * 0.56}L{x + w + 10} {y - h + 8}",
            "none",
            f'stroke="{INK}" stroke-width="7" stroke-linejoin="round"',
        )
        + windows(x + w / 2 - cols * 26 + 13, y - h + 26, cols, rows)
    )


def hills(w, base, heights, color):
    step = w / (len(heights) - 1)
    d = f"M0 {base - heights[0]}"
    for i in range(1, len(heights)):
        x0, x1 = (i - 1) * step, i * step
        d += f"C{x0 + step / 2} {base - heights[i - 1]} {x1 - step / 2} {base - heights[i]} {x1} {base - heights[i]}"
    return path(d + f"V{base + 400}H0Z", color)


def hall(x, y, new):
    """The hall is drawn twice, before and after, from the same lines."""
    wall, roof = (CREAM, INK) if new else ("#e4dac3", "#8d5a45")
    out = [rect(x, y - 210, 820, 210, wall), rect(x + 620, y - 210, 200, 210, INK, 'opacity=".16"')]
    out.append(poly([(x - 40, y - 200), (x + 90, y - 370), (x + 730, y - 370), (x + 860, y - 200)], roof))
    if new:
        for row in range(3):
            for col in range(9):
                left, right = x + 98 - row * 38, x + 722 + row * 38
                w = (right - left) / 9
                t, b = y - 358 + row * 50, y - 314 + row * 50
                spread = 38 / 50 * 44 / 4.5
                a, c = left + col * w, left + (col + 1) * w
                out.append(
                    poly(
                        [(a + 4, t), (c - 4, t), (c - 4 + (col - 3.5) * spread, b), (a + 4 + (col - 4.5) * spread, b)],
                        "#2f5f8a",
                    )
                )
                out.append(
                    poly([(a + 4, t), (a + w * 0.45, t), (a + 4 + (col - 4.5) * spread, b)], "#fff", 'opacity=".22"')
                )
    else:
        for i in range(1, 12):
            out.append(
                path(
                    f"M{x + 90 + i * 53.3} {y - 370}L{x - 40 + i * 75} {y - 200}",
                    "none",
                    f'stroke="{INK}" stroke-width="3" opacity=".25"',
                )
            )
        out.append(poly([(x + 250, y - 290), (x + 330, y - 290), (x + 324, y - 245), (x + 240, y - 245)], "#c79a7f"))
        out.append(rect(x + 640, y - 430, 34, 90, "#8d8577"))
        out.append(
            path(
                f"M{x + 657} {y - 445}c-30 -30 30 -50 0 -85",
                "none",
                f'stroke="{STONE}" stroke-width="12" stroke-linecap="round" opacity=".7"',
            )
        )
    for i in range(5):
        out.append(rect(x + 50 + i * 82, y - 158, 58, 92, "#2f6f7a" if new else "#5d6d69"))
        out.append(
            poly(
                [(x + 50 + i * 82, y - 158), (x + 92 + i * 82, y - 158), (x + 50 + i * 82, y - 96)],
                "#fff",
                'opacity=".28"',
            )
        )
    out.append(rect(x + 480, y - 164, 118, 164, BRICK if new else "#7b5a4a"))
    out.append(rect(x + 537, y - 164, 4, 164, INK, 'opacity=".5"'))
    out.append(rect(x + 460, y - 182, 158, 14, INK))
    out.append(rect(x + 666, y - 158, 110, 92, "#2f6f7a" if new else "#5d6d69"))
    return "".join(out)


def bike(x, y, s=1.0):
    line = f'stroke="{INK}" stroke-width="{5 * s}" stroke-linecap="round" stroke-linejoin="round"'
    return (
        circle(x, y - 26 * s, 25 * s, "none", line)
        + circle(x + 88 * s, y - 26 * s, 25 * s, "none", line)
        + path(
            f"M{x} {y - 26 * s}l{26 * s} {-42 * s}h{42 * s}l{-26 * s} {42 * s}zM{x + 88 * s} {y - 26 * s}l{-24 * s} {-58 * s}h{14 * s}M{x + 42 * s} {y - 26 * s}l{-20 * s} {-52 * s}h{-10 * s}h{20 * s}",
            "none",
            line.replace(INK, BRICK),
        )
    )


def scene_hall(new):
    out = [rect(0, 0, 1600, 900, SKY if new else "#e4e3d6")]
    out.append(circle(1330, 190, 78, SUN) if new else circle(1330, 190, 78, "#f3e6c0"))
    out.append(hills(1600, 640, [190, 300, 230, 340, 250], MOSS if new else "#a9b89b"))
    out.append(hills(1600, 670, [120, 90, 190, 110, 170], LEAF if new else "#7d9a80"))
    out += [fir(110, 690, 1.15), fir(205, 700, 0.9), fir(1480, 690, 1.2)]
    out.append(rect(0, 690, 1600, 210, PALE if new else "#c5c9ad"))
    out.append(path("M0 900V800C420 740 900 760 1600 800V900Z", CREAM if new else "#d8d0ba"))
    out.append(hall(400, 740, new))
    out.append(tree(290, 770, 1.35))
    if new:
        out += [tree(1380, 775, 1.1, MOSS), tree(1475, 800, 0.8)]
        out.append("".join(bike(1160 + i * 125, 815, 0.8) for i in range(2)))
        out.append(rect(1262, 672, 62, 68, "#e9e4d6") + circle(1293, 706, 24, INK) + circle(1293, 706, 8, STONE))
    else:
        out.append(bike(1290, 800, 0.9))
    return 1600, 900, out


def scene_section():
    """A cut through the building: sun, roof, insulation, warm hall, pump and probes in the ground."""
    out = [rect(0, 0, 1600, 900, SKY), circle(210, 170, 74, SUN)]
    out += [
        path(
            f"M{300 + i * 26} {205 + i * 34}l105 62", "none", f'stroke="{SUN}" stroke-width="9" stroke-linecap="round"'
        )
        for i in range(4)
    ]
    out += [rect(0, 640, 1600, 260, "#a98563"), rect(0, 640, 1600, 26, LEAF), rect(0, 770, 1600, 130, "#7f5f47")]
    out.append(poly([(400, 640), (400, 360), (800, 170), (1200, 360), (1200, 640)], INK))
    out.append(poly([(425, 640), (425, 372), (800, 196), (1175, 372), (1175, 640)], SUN))
    out.append(poly([(462, 618), (462, 396), (800, 238), (1138, 396), (1138, 618)], CREAM))
    for i in range(6):
        x, y = 385 + i * 66, 352 - i * 31.4
        out.append(poly([(x, y), (x + 58, y - 27.6), (x + 54, y - 38), (x - 4, y - 10)], "#2f5f8a"))
    out.append(path("M462 618H1138", "none", f'stroke="{BRICK}" stroke-width="14"'))
    out += [
        path(
            f"M{560 + i * 120} 585c-26 -36 26 -60 0 -100",
            "none",
            f'stroke="{CLAY}" stroke-width="10" stroke-linecap="round"',
        )
        for i in range(5)
    ]
    out.append(rect(700, 300, 200, 14, INK, 'opacity=".25"') + rect(792, 238, 16, 66, INK, 'opacity=".25"'))
    out.append(rect(1270, 530, 130, 110, "#efeade") + circle(1335, 585, 40, INK) + circle(1335, 585, 12, STONE))
    out.append(path("M1270 610H1190V612H1140", "none", f'stroke="{BRICK}" stroke-width="14"'))
    for x in (1300, 1370):
        out.append(path(f"M{x - 13} 640V850a13 13 0 0 0 26 0V640", "none", 'stroke="#2f6f7a" stroke-width="9"'))
    out += [fir(120, 652, 0.9), tree(1520, 652, 1.0)]
    return 1600, 900, out


def scene_village():
    random.seed(4)
    out = [rect(0, 0, 1600, 900, SKY), circle(300, 200, 84, SUN)]
    out.append(hills(1600, 480, [170, 250, 150, 290, 200], PALE))
    out.append(hills(1600, 540, [140, 90, 210, 130, 240], MOSS))
    out += [fir(1180 + i * 62, 440 - (i % 3) * 16, 0.55) for i in range(7)]
    out.append(hills(1600, 640, [130, 170, 110, 150, 120], LEAF))
    out.append(rect(840, 262, 74, 290, CREAM) + rect(890, 262, 24, 290, INK, 'opacity=".2"'))
    out.append(
        poly([(828, 266), (877, 168), (926, 266)], BRICK)
        + circle(873, 312, 23, "#fff")
        + path("M873 312v-14M873 312l10 6", "none", f'stroke="{INK}" stroke-width="4" stroke-linecap="round"')
    )
    for x, y, w, h, roof, wall in [
        (330, 600, 110, 96, BRICK, CREAM),
        (560, 580, 100, 84, CLAY, "#fff"),
        (1010, 590, 116, 100, BRICK, "#fff"),
        (1250, 610, 104, 86, CLAY, CREAM),
        (170, 660, 120, 100, CLAY, "#fff"),
        (715, 650, 130, 120, BRICK, CREAM),
        (460, 690, 124, 106, BRICK, "#f1dfc4"),
        (1110, 690, 134, 112, CLAY, CREAM),
        (1370, 700, 116, 100, BRICK, "#fff"),
    ]:
        out.append(house(x, y, w, h, roof, wall))
    out += [
        tree(110, 700, 0.75),
        tree(415, 712, 0.6),
        tree(950, 690, 0.72, MOSS),
        tree(1330, 725, 0.62),
        tree(690, 700, 0.55, MOSS),
    ]
    out.append(path("M0 900V730C300 690 700 720 1000 712S1450 740 1600 716V900Z", PALE))
    out.append(path("M-20 830C260 770 520 900 860 830S1360 790 1640 850V905H-20Z", "#7db3bd"))
    out += [
        path(f"M{x} {y}h{w}", "none", 'stroke="#fff" stroke-width="5" stroke-linecap="round" opacity=".6"')
        for x, y, w in [(180, 846, 90), (420, 874, 120), (900, 862, 110), (1240, 846, 80), (1400, 880, 90)]
    ]
    out += [
        path(
            f"M{x} {770 + (x * 7) % 26}l6 -22M{x} {770 + (x * 7) % 26}l-7 -17",
            "none",
            f'stroke="{LEAF}" stroke-width="5" stroke-linecap="round"',
        )
        for x in range(60, 1600, 118)
    ]
    return 1600, 900, out


def scene_mill():
    out = [rect(0, 0, 1200, 800, SKY), hills(1200, 470, [180, 260, 190, 250], MOSS)]
    out += [fir(80, 520, 1.1), fir(190, 510, 0.85), fir(1130, 520, 1.2), fir(1040, 505, 0.8)]
    out.append(rect(0, 500, 1200, 300, LEAF))
    out.append(
        rect(370, 280, 330, 290, "#f1dfc4") + rect(370, 470, 330, 100, STONE) + rect(700, 280, 180, 290, "#cdb892")
    )
    out.append(
        poly([(340, 292), (450, 140), (820, 140), (915, 292)], BRICK)
        + poly([(700, 292), (720, 140), (820, 140), (915, 292)], INK, 'opacity=".25"')
    )
    out.append(windows(420, 325, 4, 1, 34, 50, 68))
    out.append(rect(560, 440, 64, 130, INK))
    out.append(path("M-20 700C220 640 420 690 640 668S1010 610 1230 650V820H-20Z", "#7db3bd"))
    spokes = "".join(
        f'<g transform="rotate({i * 30} 300 540)">{rect(294, 400, 12, 140, INK)}{rect(272, 392, 56, 16, BRICK)}</g>'
        for i in range(12)
    )
    out.append(
        spokes
        + circle(300, 540, 118, "none", f'stroke="{INK}" stroke-width="15"')
        + circle(300, 540, 74, "none", f'stroke="{INK}" stroke-width="9"')
        + circle(300, 540, 18, CLAY)
    )
    out.append(path("M0 660C140 640 330 655 470 640L520 700C330 700 150 690 0 730Z", "#7db3bd"))
    out += [
        path(f"M{x} {y}h{w}", "none", 'stroke="#fff" stroke-width="6" stroke-linecap="round" opacity=".7"')
        for x, y, w in [
            (210, 672, 150),
            (90, 720, 90),
            (560, 715, 130),
            (820, 690, 110),
            (380, 760, 160),
            (950, 745, 120),
        ]
    ]
    out.append(tree(1000, 640, 1.25))
    return 1200, 800, out


def scene_square():
    out = [rect(0, 0, 1200, 800, SKY)]
    for x, y, w, h, roof, wall, c, r in [
        (40, 520, 170, 250, BRICK, CREAM, 2, 3),
        (340, 520, 190, 280, CLAY, "#fff", 2, 3),
        (690, 520, 170, 240, BRICK, "#f1dfc4", 2, 3),
        (990, 520, 180, 270, CLAY, CREAM, 2, 3),
    ]:
        out.append(house(x, y, w, h, roof, wall, c, r))
    out.append(rect(0, 520, 1200, 280, "#e6dcc6"))
    out += [
        path(f"M{-200 + i * 170} 800L{250 + i * 75} 520", "none", f'stroke="{STONE}" stroke-width="3" opacity=".5"')
        for i in range(10)
    ]
    for x, color in ((90, BRICK), (420, LEAF), (900, SUN)):
        out += [
            rect(x + 8, 500, 9, 190, INK),
            rect(x + 223, 500, 9, 190, INK),
            rect(x, 600, 240, 90, "#a9784f"),
            rect(x, 600, 240, 16, "#8b5f3c"),
        ]
        for i in range(6):
            out.append(
                path(f"M{x - 10 + i * 43.4} 450h43.4v62a21.7 21.7 0 0 1 -43.4 0z", color if i % 2 == 0 else "#fff")
            )
        out += [circle(x + 24 + i * 32, 596, 15, [BRICK, SUN, LEAF, CLAY][i % 4]) for i in range(7)]
    out += [tree(385, 640, 1.2), tree(810, 650, 1.3, MOSS)]
    out.append(
        f'<ellipse cx="620" cy="735" rx="118" ry="30" fill="{STONE}"/><ellipse cx="620" cy="727" rx="98" ry="21" fill="#7db3bd"/>'
    )
    out.append(
        rect(608, 610, 24, 118, STONE)
        + circle(620, 604, 20, STONE)
        + path(
            "M600 632c-34 4 -40 50 -42 88M640 632c34 4 40 50 42 88",
            "none",
            'stroke="#9cc9d1" stroke-width="7" stroke-linecap="round"',
        )
    )
    return 1200, 800, out


def box(x, y, w, h):
    return (
        rect(x, y - h, w, h, "#d9a566")
        + rect(x, y - h, w, 14, "#c08a4a")
        + rect(x + w / 2 - 9, y - h, 18, h * 0.42, CREAM)
        + rect(x + w * 0.72, y - h, w * 0.28, h, INK, 'opacity=".12"')
    )


def scene_moving():
    out = [rect(0, 0, 1200, 800, SKY), circle(1010, 150, 62, SUN), hills(1200, 500, [120, 200, 140, 220], MOSS)]
    out += [fir(1120, 560, 1.0), fir(1040, 565, 0.75)]
    out.append(rect(0, 560, 1200, 240, PALE) + path("M0 800V700C400 650 800 670 1200 690V800Z", CREAM))
    out.append(
        rect(230, 250, 420, 420, CREAM)
        + poly([(230, 252), (440, 70), (650, 252)], CREAM)
        + rect(650, 250, 210, 420, "#cdbf9f")
    )
    out.append(poly([(440, 48), (668, 48), (886, 262), (676, 262)], BRICK))
    out.append(path("M212 268L440 56L674 268", "none", f'stroke="{INK}" stroke-width="15" stroke-linejoin="round"'))
    out.append(windows(290, 300, 3, 1, 64, 88, 118) + windows(702, 330, 2, 1, 48, 80, 82) + circle(440, 192, 32, INK))
    for i in range(3):
        out.append(
            rect(282 + i * 118, 388, 80, 14, "#a9784f")
            + "".join(circle(292 + i * 118 + j * 15, 384, 10, [CLAY, SUN, LEAF][(i + j) % 3]) for j in range(5))
        )
    out.append(rect(392, 470, 104, 200, PINE) + circle(480, 575, 6, SUN) + rect(372, 670, 144, 14, STONE))
    out += [box(560, 716, 124, 92), box(596, 624, 92, 72), box(700, 722, 96, 78)]
    out.append(box(858, 622, 74, 62) + box(938, 622, 60, 44) + rect(836, 612, 190, 74, LEAF, 'rx="6"'))
    line = f'stroke="{INK}" stroke-width="7" stroke-linecap="round" stroke-linejoin="round"'
    out.append(path("M1026 668L1128 590M1112 578L1142 604", "none", line))
    out += [circle(x, 694, 28, CREAM, line) + circle(x, 694, 6, INK) for x in (878, 984)]
    out.append(tree(130, 700, 1.45))
    return 1200, 800, out


SCENES = {
    "halle-heute": lambda: scene_hall(False),
    "halle-neu": lambda: scene_hall(True),
    "halle-schnitt": scene_section,
    "dorf": scene_village,
    "muehle": scene_mill,
    "dorfplatz": scene_square,
    "umzug": scene_moving,
}

STYLE = """<style>
@page{size:A4;margin:22mm}body{font:12pt/1.5 sans-serif;color:#1c1b19}h1{font-size:24pt;line-height:1.15;color:#1d5c4a}
h2{font-size:14pt;margin:18pt 0 6pt}ul{list-style:none;padding:0}li{padding:5pt 0 5pt 22pt;border-bottom:1px solid #cfcac0;position:relative}
li::before{content:"";position:absolute;left:0;top:8pt;width:10pt;height:10pt;border:1.5pt solid #1d5c4a}
table{border-collapse:collapse;width:100%}td,th{text-align:left;padding:5pt 0;border-bottom:1px solid #cfcac0}td:last-child{text-align:right}</style>"""

PAPERS = {
    "checkliste-umzug": """<title>Checkliste für den Umzug</title>
<h1>Checkliste für den Umzug nach Musterwil</h1><p>Musterwil ist eine erfundene Gemeinde. Diese Liste ist ein Beispiel.</p>
<h2>Vor dem Umzug</h2><ul><li>Am alten Wohnort abmelden</li><li>Versicherungen und Arbeitgeber informieren</li><li>Post umleiten lassen</li></ul>
<h2>In den ersten 14 Tagen</h2><ul><li>Umzug bei den Einwohnerdiensten melden</li><li>Hund anmelden</li><li>Parkkarte bestellen, wenn Sie ein Auto haben</li></ul>
<h2>Danach</h2><ul><li>Kinder für die Schule anmelden</li><li>Abfuhrdaten der eigenen Zone nachschauen</li><li>Bibliothek und Dorfmarkt besuchen</li></ul>""",
    "bericht-halle": """<title>Bericht zur Sanierung der Mehrzweckhalle</title>
<h1>Bericht zur Sanierung der Mehrzweckhalle</h1><p>Musterwil ist eine erfundene Gemeinde. Dieser Bericht ist ein Beispiel.</p>
<h2>Ausgangslage</h2><p>Dach und Heizung sind über 40 Jahre alt. Das Dach ist an drei Stellen undicht, für die Heizung gibt es keine Ersatzteile mehr. Die Tragkonstruktion ist in Ordnung.</p>
<h2>Kosten</h2><table><tr><th>Arbeit</th><td>Franken</td></tr><tr><th>Dach und Dämmung</th><td>690'000</td></tr><tr><th>Heizung</th><td>420'000</td></tr><tr><th>Solaranlage</th><td>310'000</td></tr><tr><th>Fenster, Eingang, WC</th><td>290'000</td></tr><tr><th>Reserve</th><td>140'000</td></tr><tr><th>Total</th><td><strong>1'850'000</strong></td></tr></table>
<h2>Antrag</h2><p>Der Gemeinderat beantragt der Gemeindeversammlung, den Kredit von 1,85 Millionen Franken zu genehmigen.</p>""",
}


def main():
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=os.environ.get("CHROMIUM", "/usr/bin/chromium"))
        for name, scene in SCENES.items():
            width, height, parts = scene()
            page = browser.new_page(viewport={"width": width, "height": height})
            page.set_content(
                f'<body style="margin:0"><svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" style="display:block">{"".join(parts)}</svg>'
            )
            image = Image.open(io.BytesIO(page.screenshot()))
            image.convert("RGB").save(HERE / f"{name}.webp", quality=90, method=6)
        page = browser.new_page()
        for name, body in PAPERS.items():
            page.set_content(f'<!doctype html><html lang="de-CH">{STYLE}{body}</html>')
            page.pdf(path=HERE / f"{name}.pdf", prefer_css_page_size=True, tagged=True)
        browser.close()


if __name__ == "__main__":
    main()
