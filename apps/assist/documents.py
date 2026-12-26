import base64
import json
import os
import subprocess
import sys
from pathlib import Path


def child(what, max_pages):
    """Starts child.py without the secrets that are in our environment."""
    return subprocess.Popen(  # noqa: S603
        [sys.executable, "-P", str(Path(__file__).with_name("child.py")), what, str(max_pages)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        env={"PATH": os.defpath, "LANG": "C.UTF-8"},
    )


def page_images(content, max_pages=12, seconds=30):
    """JPEG pictures of the pages, or nothing if that fails."""
    process = child("images", max_pages)
    try:
        answer, _ = process.communicate(content, timeout=seconds)
        return [base64.b64decode(image) for image in json.loads(answer).get("images", [])]
    except subprocess.TimeoutExpired:
        process.kill()
        process.communicate()
    except ValueError:
        pass
    return []
