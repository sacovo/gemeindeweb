"""Downloads that can be interrupted, repeated and do not strain the servers of swisstopo."""

import json
import shutil
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path

USER_AGENT = "gemeindeweb-view3d/1"
STAC = "https://data.geo.admin.ch/api/stac/v1/collections"
API = "https://api3.geo.admin.ch/rest/services"
RETRIES = 5


class Fetcher:
    """One request at a time, with a pause in between. What is already there is not asked for again."""

    def __init__(self, folder, pause=0.5, log=print):
        self.folder, self.pause, self.log = Path(folder), pause, log
        self.folder.mkdir(parents=True, exist_ok=True)
        self.requests, self.last = 0, 0.0

    def path(self, name):
        path = self.folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        return path

    def wait(self):
        time.sleep(max(0, self.last + self.pause - time.monotonic()))
        self.last = time.monotonic()
        self.requests += 1

    def file(self, name, url, timeout=300):
        """The name appears only when the download is complete, so that a rest is never taken for the whole."""
        path = self.path(name)
        if path.exists():
            return path
        part = path.with_name(path.name + ".part")
        for attempt in range(1, RETRIES + 1):
            self.wait()
            try:
                request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
                with urllib.request.urlopen(request, timeout=timeout) as answer, part.open("wb") as out:
                    shutil.copyfileobj(answer, out)
                    expected = answer.headers.get("Content-Length")
                if expected and part.stat().st_size != int(expected):
                    raise OSError("Antwort unvollständig")
                part.rename(path)
                return path
            except (urllib.error.URLError, OSError) as error:
                code = getattr(error, "code", None)
                if attempt == RETRIES or (code and code < 500 and code != 429):
                    raise
                headers = getattr(error, "headers", None)
                asked = (headers.get("Retry-After") if headers else None) or ""
                delay = min(int(asked), 600) if asked.isdigit() else 5 * 2**attempt
                self.log(f"  {error}, neuer Versuch in {delay} s")
                time.sleep(delay)

    def json(self, name, url):
        return json.loads(self.file(name, url).read_text())

    def pages(self, name, url):
        """All items of a STAC search."""
        items, page = [], 0
        while url:
            answer = self.json(f"{name}-{page}.json", url)
            items += answer["features"]
            url = next((link["href"] for link in answer.get("links", []) if link["rel"] == "next"), None)
            page += 1
        return items


def run(*command):
    done = subprocess.run([str(c) for c in command], text=True, capture_output=True)
    if done.returncode:
        raise RuntimeError(f"{command[0]}: {done.stderr.strip()[-800:]}")
