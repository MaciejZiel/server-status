"""Backfill a demo SQLite database with 7 days of invented check history.

Every check is made up. The history has the cases the page has to show: a service that is down
right now, short outages, and four hours with no data at all (the status server itself was off).

usage: python tools/seed_demo.py data/demo.sqlite
"""

from __future__ import annotations

import random
import sqlite3
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from server_status.store import Store

HOUR = 3600
INTERVAL = 45  # the default check interval, so the gaps below are the only gaps
# service id -> typical latency in ms
LATENCY = {"portfolio": 80, "reroute": 25, "plan-bot": 20, "contrail": 14, "undercut": 70}
# (service, hours ago it started, minutes it lasted, recorded reason)
OUTAGES = [
    ("plan-bot", 30, 2, "connection refused"),
    ("contrail", 74, 20, "timeout"),
    ("reroute", 120, 6, "HTTP 503"),
    ("undercut", 3, 3 * 60, "public URL: HTTP 502"),  # still down
]
# process group -> typical memory in MiB, for the 24 h lines of the administrator view
GROUPS = {
    "reroute": 350,
    "undercut": 350,
    "contrail": 73,
    "plan-bot": 39,
    "_postgres": 117,
    "_tunnel": 43,
    "_status": 18,
}
SERVER_OFF = (54, 4)  # hours ago, hours long: nothing is recorded for any service


def main(path: str) -> None:
    rng = random.Random(7)
    Store(path).close()  # creates the schema
    now = time.time()
    off_start = now - SERVER_OFF[0] * HOUR
    off_end = off_start + SERVER_OFF[1] * HOUR
    rows = []
    t = now - 7 * 86400
    while t < now - 60:
        if not off_start <= t < off_end:
            for sid, base in LATENCY.items():
                error = next(
                    (
                        reason
                        for svc, ago, minutes, reason in OUTAGES
                        if svc == sid and now - ago * HOUR <= t < now - ago * HOUR + minutes * 60
                    ),
                    "",
                )
                latency = None if error else base * rng.uniform(0.8, 1.4)
                rows.append((sid, t, int(not error), latency, error))
        t += INTERVAL
    with sqlite3.connect(path) as db:
        db.executemany(
            "INSERT INTO group_memory(ts, grp, bytes) VALUES (?,?,?)",
            [
                (now - i * 1800, group, int(mib * 1048576 * rng.uniform(0.8, 1.05)))
                for group, mib in GROUPS.items()
                for i in range(48)
                if not 20 <= i < 24  # two hours without readings
            ],
        )
        db.executemany("INSERT INTO checks(service, ts, ok, latency_ms, error) VALUES (?,?,?,?,?)", rows)


if __name__ == "__main__":
    main(sys.argv[1])
