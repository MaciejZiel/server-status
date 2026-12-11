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
    assert s.uptime_pct("a", NOW, DAY) == 66.6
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
    assert s.uptime_pct("a", NOW, DAY) == 66.6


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


def test_no_data_time_includes_the_silence_up_to_now() -> None:
    s = Store(":memory:")
    _every(s, NOW - DAY - 1800, NOW - 1800)  # stopped 30 min ago
    assert s.no_data_seconds("a", NOW, DAY, max_gap=135) == 1800


def test_time_before_a_service_was_first_checked_is_not_a_gap() -> None:
    s = Store(":memory:")
    assert s.no_data_seconds("a", NOW, DAY, max_gap=135) == 0  # never checked: nothing to report
    _every(s, NOW - 3600, NOW)  # added to the config an hour ago
    assert s.no_data_seconds("a", NOW, DAY, max_gap=135) == 0


def test_a_gap_that_started_before_the_window_is_clipped_to_it() -> None:
    s = Store(":memory:")
    s.record("a", NOW - DAY - 3600, True, 5.0)  # last check before the server went off
    _every(s, NOW - DAY + 7200, NOW)  # back two hours into the window
    assert s.gaps("a", NOW, DAY, max_gap=135) == [(NOW - DAY, NOW - DAY + 7200)]


def test_a_slow_check_cycle_is_not_a_gap() -> None:
    s = Store(":memory:")
    _every(s, NOW - DAY, NOW, step=58.0)  # retries and slow public URLs stretch the cycle
    assert s.gaps("a", NOW, DAY, max_gap=135) == []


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
    assert s.failing_since("a") == (NOW - 100, False)


def test_uptime_is_never_rounded_up_to_100() -> None:
    s = Store(":memory:")
    for i in range(5000):
        s.record("a", NOW - 1 - i, i != 0, 5.0)  # one failed check in 5000: 99.98 %
    assert s.uptime_pct("a", NOW, DAY) == 99.9


def test_failing_since_says_when_the_streak_reaches_back_past_the_history() -> None:
    s = Store(":memory:")
    s.record("a", NOW - 100, False, None, "timeout")
    s.record("a", NOW - 50, False, None, "timeout")
    # no passing check on record at all: the outage may have begun before the oldest kept row
    assert s.failing_since("a") == (NOW - 100, True)
    s.record("a", NOW - 40, True, 5.0)
    s.record("a", NOW - 30, False, None, "timeout")
    assert s.failing_since("a") == (NOW - 30, False)


def test_an_existing_database_gets_the_new_indexes(tmp_path: Path) -> None:
    import sqlite3

    path = tmp_path / "old.sqlite"
    with sqlite3.connect(path) as db:  # the schema as released before the covering indexes
        db.execute(
            "CREATE TABLE checks (service TEXT NOT NULL, ts REAL NOT NULL, ok INTEGER NOT NULL, "
            "latency_ms REAL, error TEXT NOT NULL DEFAULT '')"
        )
        db.execute("CREATE INDEX checks_service_ts ON checks(service, ts)")
        db.execute("INSERT INTO checks VALUES ('a', 1.0, 1, 5.0, '')")
    Store(path).close()
    with sqlite3.connect(path) as db:
        names = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='index'")}
    assert names == {"checks_service_ts_ok", "checks_service_ok"}
    latest = Store(path).latest("a")
    assert latest is not None
    assert latest.ok


def test_a_window_is_declared_when_first_seen_and_keeps_that_time(tmp_path: Path) -> None:
    path = tmp_path / "db.sqlite"
    s = Store(path)
    assert s.sync_downtime([("a", NOW - 3 * DAY, NOW - DAY)], NOW) == [NOW]
    s.close()
    # a restart days later must not move the declaration forward
    assert Store(path).sync_downtime([("a", NOW - 3 * DAY, NOW - DAY)], NOW + 2 * DAY) == [NOW]


def test_narrowing_a_declared_window_keeps_its_declaration_time() -> None:
    s = Store(":memory:")
    assert s.sync_downtime([("a", NOW, None)], NOW - 60) == [NOW - 60]  # announced, open-ended
    # closing it later is inside what was already declared
    assert s.sync_downtime([("a", NOW, NOW + DAY)], NOW + DAY) == [NOW - 60]
    # and so is starting it later
    assert s.sync_downtime([("a", NOW + 3600, NOW + 7200)], NOW + DAY) == [NOW - 60]


def test_widening_a_declared_window_is_a_new_declaration() -> None:
    s = Store(":memory:")
    assert s.sync_downtime([("a", NOW, NOW + DAY)], NOW - 60) == [NOW - 60]
    # an earlier start covers time the old declaration did not
    assert s.sync_downtime([("a", NOW - DAY, NOW + DAY)], NOW + 2 * DAY) == [NOW + 2 * DAY]
    s = Store(":memory:")
    s.sync_downtime([("a", NOW, NOW + DAY)], NOW - 60)
    # so does a later end, or leaving the end open
    assert s.sync_downtime([("a", NOW, NOW + 2 * DAY)], NOW + 3 * DAY) == [NOW + 3 * DAY]
    assert s.sync_downtime([("a", NOW, None)], NOW + 4 * DAY) == [NOW + 4 * DAY]


def test_another_services_window_never_counts() -> None:
    s = Store(":memory:")
    s.sync_downtime([("a", NOW, None)], NOW - 60)
    assert s.sync_downtime([("a", NOW, None), ("b", NOW, NOW + DAY)], NOW + DAY) == [NOW - 60, NOW + DAY]


def test_a_closed_or_removed_window_cannot_vouch_for_a_later_one() -> None:
    s = Store(":memory:")
    s.sync_downtime([("a", NOW, None)], NOW - 60)  # open-ended, declared in advance
    s.sync_downtime([("a", NOW, NOW + DAY)], NOW + DAY)  # closed a day later
    # weeks later an outage is covered by a new window: it was not declared in advance
    later = NOW + 20 * DAY
    assert s.sync_downtime([("a", NOW, NOW + DAY), ("a", later, None)], later + 3600) == [
        NOW - 60,
        later + 3600,
    ]
    s = Store(":memory:")
    s.sync_downtime([("a", NOW, None)], NOW - 60)
    s.sync_downtime([], NOW + DAY)  # taken out of the file
    assert s.sync_downtime([("a", NOW + 2 * DAY, None)], NOW + 3 * DAY) == [NOW + 3 * DAY]


def test_uptime_and_buckets_can_leave_out_planned_windows() -> None:
    s = Store(":memory:")
    s.record("a", NOW - 30, True, 10.0)
    s.record("a", NOW - 20, False, None, "connection refused")  # inside the window
    s.record("a", NOW - 15, False, None, "connection refused")  # inside the window
    s.record("a", NOW - 10, True, 10.0)  # the window's end is not part of it
    planned = [(NOW - 20, NOW - 10)]
    assert s.uptime_pct("a", NOW, DAY) == 50.0
    assert s.uptime_pct("a", NOW, DAY, exclude=planned) == 100.0
    assert s.uptime_pct("a", NOW, DAY, exclude=[(NOW - 40, NOW)]) is None
    assert s.buckets("a", NOW, DAY, 24)[-1] == (4, 2)
    assert s.buckets("a", NOW, DAY, 24, exclude=planned)[-1] == (2, 0)
