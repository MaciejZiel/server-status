from __future__ import annotations

from pathlib import Path

from server_status.store import DAY, Store

NOW = 1_000_000.0


def test_latest_and_uptime() -> None:
    s = Store(":memory:")
    assert s.latest("a") is None
    assert s.uptime_pct("a", NOW, DAY) is None
    s.record("a", NOW - 30, True, 10.0)
    s.record("a", NOW - 20, False, None, "timeout")
    s.record("a", NOW - 10, True, 30.0)
    last = s.latest("a")
    assert last is not None
    assert last.ok
    assert last.latency_ms == 30.0
    assert s.uptime_pct("a", NOW, DAY) == 66.67
    assert s.avg_latency("a", NOW, DAY) == 20.0
    assert s.uptime_pct("other", NOW, DAY) is None


def test_buckets_place_checks_in_time_order() -> None:
    s = Store(":memory:")
    s.record("a", NOW - DAY + 10, True, 1.0)  # first bucket
    s.record("a", NOW - 10, False, None)  # last bucket
    s.record("a", NOW - 20, True, 1.0)  # last bucket
    bars = s.buckets("a", NOW, DAY, 24)
    assert len(bars) == 24
    assert bars[0] == (1, 0)  # (checks, failed)
    assert bars[-1] == (2, 1)
    assert bars[10] is None


def test_prune_and_window_bounds() -> None:
    s = Store(":memory:")
    s.record("a", NOW - 9 * DAY, True, 1.0)
    s.record("a", NOW - 1, True, 1.0)
    assert s.prune(NOW, 8) == 1
    assert s.uptime_pct("a", NOW, 7 * DAY) == 100.0


def test_persists_on_disk(tmp_path: Path) -> None:
    path = tmp_path / "sub" / "db.sqlite"
    s = Store(path)
    s.record("a", NOW, True, 1.0)
    s.close()
    assert Store(path).latest("a") is not None


def test_latest_follows_insertion_order_across_clock_jumps() -> None:
    s = Store(":memory:")
    s.record("a", NOW + 3600, False, None, "timeout")  # clock was an hour ahead
    s.record("a", NOW, True, 5.0)  # clock corrected
    last = s.latest("a")
    assert last is not None
    assert last.ok


def test_bucket_boundaries() -> None:
    s = Store(":memory:")
    s.record("a", NOW - DAY, True, 1.0)  # exactly at the window start -> first bucket
    s.record("a", NOW - DAY - 1, False, None)  # just outside -> ignored
    s.record("a", NOW - 3600, False, None)  # exactly on the last boundary -> last bucket
    s.record("a", NOW, True, 1.0)  # "now" -> clamped into the last bucket
    s.record("a", NOW + 1, False, None)  # future row (clock jump) -> ignored
    bars = s.buckets("a", NOW, DAY, 24)
    assert bars[0] == (1, 0)
    assert bars[-1] == (2, 1)
    assert sum(b is not None for b in bars) == 2
    assert s.uptime_pct("a", NOW, DAY) == 66.67


def _every(s: Store, start: float, end: float, step: float = 45.0, ok: bool = True) -> None:
    t = start
    while t <= end:
        s.record("a", t, ok, 5.0 if ok else None, "" if ok else "timeout")
        t += step


def test_no_data_time_counts_gaps_longer_than_the_allowed_spacing() -> None:
    s = Store(":memory:")
    # checks all day except for a 5 h hole, the way it looks after the server was switched off
    _every(s, NOW - DAY, NOW - 10 * 3600)
    _every(s, NOW - 5 * 3600, NOW)
    gap = s.no_data_seconds("a", NOW, DAY, max_gap=135)
    assert 5 * 3600 - 60 <= gap <= 5 * 3600 + 60


def test_no_data_time_includes_the_edges_of_the_window() -> None:
    s = Store(":memory:")
    assert s.no_data_seconds("a", NOW, DAY, max_gap=135) == DAY  # nothing recorded at all
    _every(s, NOW - 3600, NOW - 1800)  # history starts an hour ago and stopped 30 min ago
    assert s.no_data_seconds("a", NOW, DAY, max_gap=135) == (DAY - 3600) + 1800


def test_regular_checks_leave_no_gap() -> None:
    s = Store(":memory:")
    _every(s, NOW - DAY, NOW)
    assert s.no_data_seconds("a", NOW, DAY, max_gap=135) == 0


def test_failing_since_is_the_first_failure_of_the_current_streak() -> None:
    s = Store(":memory:")
    assert s.failing_since("a") is None
    s.record("a", NOW - 300, False, None, "timeout")  # an earlier, closed outage
    s.record("a", NOW - 200, True, 5.0)
    assert s.failing_since("a") is None
    s.record("a", NOW - 100, False, None, "HTTP 502")
    s.record("a", NOW - 50, False, None, "HTTP 502")
    assert s.failing_since("a") == NOW - 100
