"""Optional model that finds names of persons no list knows. Runs in a child process, never in the web process.

openmasq/ner-multilingual, Apache-2.0: a 6-layer BERT as ONNX with 8-bit weights. ONNX and JSON files only, so
loading it runs no foreign code. Files are fetched by `manage.py pii_model fetch` and nowhere else.
"""

import fcntl
import hashlib
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from contextlib import contextmanager
from pathlib import Path

from django.conf import settings

REPOSITORY = "openmasq/ner-multilingual"
REVISION = "8cf72739a75da1de5680ea6c30c381660e740303"
FILES = {
    "config.json": ("config.json", "b942516293db81db39bc12b734888dc5e7a7e38c2f5f6f7ecacb337fd716c4c3"),
    "tokenizer.json": ("tokenizer.json", "01c1e79cf5f607729b4e64af721b961d41981c77c91849a9fd4f7262b4cc9437"),
    "model.onnx": ("onnx/model_quantized.onnx", "7470819a0961b246614ceedd940934b8d8ae7c39070cb15508883fe0e6f93012"),
}


class Unavailable(Exception):
    """The model did not answer in time or broke. The rules still count."""


def folder():
    return Path(settings.PII_MODEL_DIR)


def installed():
    packages = all(importlib.util.find_spec(name) for name in ("onnxruntime", "tokenizers", "numpy"))
    return packages and all((folder() / name).is_file() for name in FILES)


def verify():
    """Names of files that are missing or not the pinned ones."""
    wrong = []
    for name, (_source, checksum) in FILES.items():
        path = folder() / name
        if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != checksum:
            wrong.append(name)
    return wrong


def fetch():
    folder().mkdir(parents=True, exist_ok=True)
    for name in verify():
        source, checksum = FILES[name]
        url = f"https://huggingface.co/{REPOSITORY}/resolve/{REVISION}/{source}"
        with urllib.request.urlopen(url, timeout=60) as response:  # noqa: S310
            content = response.read(200_000_000)
        if hashlib.sha256(content).hexdigest() != checksum:
            raise ValueError(f"{name}: wrong checksum, nothing saved")
        partial = folder() / f"{name}.part"
        partial.write_bytes(content)
        partial.rename(folder() / name)


@contextmanager
def _only_one(deadline):
    """One model in memory at a time, however many people save at once."""
    with open(Path(tempfile.gettempdir()) / "gemeindeweb-pii.lock", "a") as lock:
        while True:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() > deadline:
                    raise Unavailable("busy") from None
                time.sleep(0.05)
        yield


def child(*arguments):
    """Starts apps/pii/child.py without the secrets that are in our environment."""
    return subprocess.Popen(  # noqa: S603
        [sys.executable, "-P", str(Path(__file__).with_name("child.py")), *map(str, arguments)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        env={"PATH": os.defpath, "LANG": "C.UTF-8", "OMP_NUM_THREADS": "2", "HF_HUB_OFFLINE": "1"},
    )


@contextmanager
def people(seconds):
    """Yields a function that returns the positions of persons in a text, or raises Unavailable.

    The process stays for several texts and has `seconds` for each of them.
    """
    if not installed():
        raise Unavailable("not installed")
    with _only_one(time.monotonic() + seconds):
        process = child("names", folder())

        def ask(text):
            alarm = threading.Timer(seconds, process.kill)
            alarm.start()
            try:
                process.stdin.write(json.dumps(text).encode() + b"\n")
                process.stdin.flush()
                return [tuple(span) for span in json.loads(process.stdout.readline())]
            except (OSError, ValueError) as error:
                raise Unavailable("too slow or stopped") from error
            finally:
                alarm.cancel()

        try:
            yield ask
        finally:
            process.kill()
            process.wait()
            process.stdout.close()
            try:
                process.stdin.close()
            except OSError:
                pass
