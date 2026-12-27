import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

SECONDS = 8


def inspect(parts, until=None):
    """Hints about a file, given part by part. Hostile content ends in the child process, never here.

    `until` (time.monotonic) is for several files in one request: together they get no more time than one.
    """
    seconds = SECONDS if until is None else min(SECONDS, until - time.monotonic())
    if seconds < 0.5:
        return {"problem": "slow"}
    process = subprocess.Popen(  # noqa: S603
        [sys.executable, "-P", str(Path(__file__).with_name("plan_child.py"))],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        env={"PATH": os.defpath, "LANG": "C.UTF-8"},
    )
    alarm = threading.Timer(seconds, process.kill)
    alarm.start()
    try:
        try:
            for part in parts:
                process.stdin.write(part)
            process.stdin.close()
        except OSError:  # The child gave up early. Its answer still counts.
            pass
        answer = process.stdout.read(100_000)
        process.wait()
    finally:
        alarm.cancel()
        process.kill()
        process.wait()
        process.stdout.close()
    facts = {}
    for line in answer.splitlines():
        try:
            facts |= json.loads(line)
        except ValueError:
            break
    return facts or {"problem": "slow"}
