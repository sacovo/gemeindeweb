"""The way of the camera on the start page «Tal», one file per commune: <BFS number>.json.

A route is composed by hand, so a commune without a file has no such page.
"""

import json
from functools import cache
from pathlib import Path

STOPS = ("erledigen", "politik", "termine", "bauen", "dorf")


@cache
def flight(number):
    file = Path(__file__).parent / f"{int(number)}.json"
    return json.loads(file.read_text()) if file.exists() else None
