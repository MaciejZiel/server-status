"""SQLite storage of service checks and uptime aggregation."""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

DAY = 86400


def _outside(exclude: Sequence[tuple[float, float]]) -> tuple[str, list[float]]:
    """A WHERE fragment that leaves out checks inside any of the [begin, end) intervals."""
    clause = "".join(" AND NOT (ts >= ? AND ts < ?)" for _ in exclude)
    return clause, [x for interval in exclude for x in interval]


@dataclass(frozen=True)
class CheckRow:
    ts: float
    ok: bool
    latency_ms: float | None
    error: str


class Store:
    def __init__(self, path: Path | str) -> None:
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(str(path), check_same_thread=False)
        self._lock = threading.Lock()
        with self._lock:
            self._db.execute("PRAGMA journal_mode=WAL")
            self._db.execute("PRAGMA synchronous=NORMAL")
            self._db.execute(
                "CREATE TABLE IF NOT EXISTS checks ("
                "service TEXT NOT NULL, ts REAL NOT NULL, ok INTEGER NOT NULL, "
                "latency_ms REAL, error TEXT NOT NULL DEFAULT '')"
            )
            # (service, ts, ok) answers the window queries from the index alone; (service, ok) finds the
            # latest row and the last passing one without a scan. They replace the older (service, ts).
            self._db.execute("DROP INDEX IF EXISTS checks_service_ts")
            self._db.execute("CREATE INDEX IF NOT EXISTS checks_service_ts_ok ON checks(service, ts, ok)")
            self._db.execute("CREATE INDEX IF NOT EXISTS checks_service_ok ON checks(service, ok)")
            # Planned downtime windows as first seen in the configuration (until NULL = open-ended).
            self._db.execute(
                "CREATE TABLE IF NOT EXISTS downtime ("
                "service TEXT NOT NULL, start REAL NOT NULL, until REAL, declared_at REAL NOT NULL)"
            )
            # Memory per process group for the administrator view, one day of it.
            self._db.execute(
                "CREATE TABLE IF NOT EXISTS group_memory ("
                "ts REAL NOT NULL, grp TEXT NOT NULL, bytes INTEGER NOT NULL)"
            )
            self._db.commit()

    def close(self) -> None:
        with self._lock:
            self._db.close()

    def record(self, service: str, ts: float, ok: bool, latency_ms: float | None, error: str = "") -> None:
        with self._lock:
            self._db.execute(
                "INSERT INTO checks(service, ts, ok, latency_ms, error) VALUES (?,?,?,?,?)",
                (service, ts, int(ok), latency_ms, error[:200]),
            )
            self._db.commit()

    def prune(self, now: float, retention_days: int) -> int:
        with self._lock:
            cur = self._db.execute("DELETE FROM checks WHERE ts < ?", (now - retention_days * DAY,))
            self._db.commit()
            return cur.rowcount

    def record_group_memory(self, ts: float, totals: dict[str, int], keep_from: float) -> None:
        """Add one reading per group and drop everything older than `keep_from`."""
        with self._lock:
            self._db.execute("DELETE FROM group_memory WHERE ts < ?", (keep_from,))
            self._db.executemany(
                "INSERT INTO group_memory(ts, grp, bytes) VALUES (?,?,?)",
                [(ts, group, value) for group, value in totals.items()],
            )
            self._db.commit()

    def group_memory(self, now: float, window: float, count: int) -> dict[str, list[int | None]]:
        """Average bytes per equal time bucket for each group, None where nothing was recorded."""
        start, size = now - window, window / count
        with self._lock:
            rows = self._db.execute(
                "SELECT grp, MIN(CAST((ts - ?) / ? AS INTEGER), ?) AS b, AVG(bytes) FROM group_memory "
                "WHERE ts >= ? AND ts <= ? GROUP BY grp, b",
                (start, size, count - 1, start, now),
            ).fetchall()
        result: dict[str, list[int | None]] = {}
        for group, b, value in rows:
            result.setdefault(group, [None] * count)[int(b)] = round(value)
        return result

    def latest(self, service: str) -> CheckRow | None:
        with self._lock:
            row = self._db.execute(
                # Insertion order, not ts: a wall clock that jumped forward and back must not
                # leave a stale "future" row as the latest result.
                # The highest rowid of either result, each found through the (service, ok) index.
                "SELECT ts, ok, latency_ms, error FROM checks WHERE rowid = (SELECT MAX(m) FROM ("
                "SELECT MAX(rowid) AS m FROM checks WHERE service=?1 AND ok=0 UNION ALL "
                "SELECT MAX(rowid) FROM checks WHERE service=?1 AND ok=1))",
                (service,),
            ).fetchone()
        return CheckRow(row[0], bool(row[1]), row[2], row[3]) if row else None

    def sync_downtime(self, windows: Sequence[tuple[str, float, float | None]], now: float) -> list[float]:
        """When each configured (service, start, until) window was declared, and remember exactly these.

        A window counts as declared when this store first saw it, or a window containing it, for the
        same service. Closing an open-ended window or shortening one stays inside what was declared;
        moving its start earlier or its end later covers time that was not, so it is declared `now`.
        The table is then replaced by the current windows: one closed or taken out of the file can no
        longer vouch for a later window.
        """
        with self._lock:
            declared = []
            for service, start, until in windows:
                (since,) = self._db.execute(
                    "SELECT MIN(declared_at) FROM downtime WHERE service=?1 AND start <= ?2 "
                    "AND (until IS NULL OR (?3 IS NOT NULL AND until >= ?3))",
                    (service, start, until),
                ).fetchone()
                declared.append(float(since) if since is not None else now)
            self._db.execute("DELETE FROM downtime")
            self._db.executemany(
                "INSERT INTO downtime(service, start, until, declared_at) VALUES (?,?,?,?)",
                [(*w, d) for w, d in zip(windows, declared, strict=True)],
            )
            self._db.commit()
        return declared

    def buckets(
        self, service: str, now: float, window: float, count: int, exclude: Sequence[tuple[float, float]] = ()
    ) -> list[tuple[int, int] | None]:
        """(checks, failed checks) per equal time bucket, None where nothing was recorded.

        Checks inside the `exclude` intervals (planned downtime) are left out.
        """
        start = now - window
        size = window / count
        clause, params = _outside(exclude)
        with self._lock:
            rows = self._db.execute(
                # A check at exactly `now` falls into the last bucket, so clamp before grouping;
                # clamping afterwards would let that group overwrite the last bucket.
                "SELECT MIN(CAST((ts - ?) / ? AS INTEGER), ?) AS b, COUNT(*), SUM(ok) "
                f"FROM checks WHERE service=? AND ts >= ? AND ts <= ?{clause} GROUP BY b",
                (start, size, count - 1, service, start, now, *params),
            ).fetchall()
        result: list[tuple[int, int] | None] = [None] * count
        for b, total, ok in rows:
            result[int(b)] = (total, total - ok)
        return result

    def gaps(self, service: str, now: float, window: float, max_gap: float) -> list[tuple[float, float]]:
        """Stretches of the window without checks: every silence longer than `max_gap`, clipped to the window.

        This is how a switched-off server shows up. It records nothing while it is down, so the share of
        passed checks alone would hide the outage. Time before a service was first checked is not a gap.
        """
        start = now - window
        with self._lock:
            rows = self._db.execute(
                # The last check before the window is included, so a silence that began before the
                # window still counts from the window's start.
                "SELECT prev, ts FROM ("
                "SELECT LAG(ts) OVER (ORDER BY ts) AS prev, ts FROM checks WHERE service=? AND ts <= ? "
                "AND ts >= COALESCE((SELECT MAX(ts) FROM checks WHERE service=? AND ts < ?), ?)"
                ") WHERE ts - prev > ?",
                (service, now, service, start, start, max_gap),
            ).fetchall()
            (last,) = self._db.execute(
                "SELECT MAX(ts) FROM checks WHERE service=? AND ts <= ?", (service, now)
            ).fetchone()
        out = [(max(prev, start), ts) for prev, ts in rows if ts > start]
        if last is not None and now - last > max_gap:
            out.append((max(last, start), now))
        return out

    def no_data_seconds(self, service: str, now: float, window: float, max_gap: float) -> float:
        return float(sum(end - begin for begin, end in self.gaps(service, now, window, max_gap)))

    def failing_since(self, service: str) -> tuple[float, bool] | None:
        """When the current run of failed checks began, or None if the latest check passed.

        The flag is True when no passing check is on record at all: the run may have begun before the
        oldest row that retention kept.
        """
        with self._lock:
            (last_ok,) = self._db.execute(
                "SELECT MAX(rowid) FROM checks WHERE service=? AND ok=1", (service,)
            ).fetchone()
            (since,) = self._db.execute(
                "SELECT MIN(ts) FROM checks WHERE service=? AND rowid > ?", (service, last_ok or 0)
            ).fetchone()
        return (since, last_ok is None) if since is not None else None

    def uptime_pct(
        self, service: str, now: float, window: float, exclude: Sequence[tuple[float, float]] = ()
    ) -> float | None:
        """The share of passed checks in the window, None without checks. `exclude` as in buckets()."""
        clause, params = _outside(exclude)
        with self._lock:
            total, ok = self._db.execute(
                "SELECT COUNT(*), COALESCE(SUM(ok), 0) FROM checks "
                f"WHERE service=? AND ts >= ? AND ts <= ?{clause}",
                (service, now - window, now, *params),
            ).fetchone()
        # Floored to 0.1 %: one failure in 5000 checks is 99.9 %, never a rounded-up 100 %.
        return (1000 * ok // total) / 10 if total else None

    def avg_latency(self, service: str, now: float, window: float) -> float | None:
        with self._lock:
            (avg,) = self._db.execute(
                "SELECT AVG(latency_ms) FROM checks WHERE service=? AND ok=1 AND ts >= ? AND ts <= ?",
                (service, now - window, now),
            ).fetchone()
        return round(avg, 1) if avg is not None else None
