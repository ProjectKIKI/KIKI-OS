"""Forced SSH command. No arguments or job data are accepted or returned."""
import json
import os
import stat
import sys
import time


def read(path):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as src:
        info = os.fstat(src.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > 16384:
            raise ValueError()
        row = json.loads(src.read(16385))
    if not 0 <= time.time() - row["at"] <= 150:
        return "unknown"
    return row["state"] if row["state"] in ("ok", "failed", "error", "blocked", "stale",
            "overdue", "review", "pending", "checking", "running") else "unknown"


if __name__ == "__main__":
    try:
        print(read(sys.argv[1]))
    except Exception:
        print("unknown")
