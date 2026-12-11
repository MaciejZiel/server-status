from __future__ import annotations

import json
import re
import socket
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterator
from http.client import HTTPConnection
from typing import Any

import pytest

from server_status import server as server_module
from server_status.checker import Checker
from server_status.config import Downtime, ServiceConfig
from server_status.host import Battery, HostReaders, HostSampler
from server_status.server import make_server
from server_status.status import StatusBuilder, public_host
from server_status.store import DAY, Store

NOW = 5_000_000.0


def _fake_health(url: str, timeout: float):  # type: ignore[no-untyped-def]
    from server_status.checker import CheckResult

    return CheckResult(True, 12.0) if "good" in url else CheckResult(False, None, "timeout")


@pytest.fixture
def builder() -> StatusBuilder:
    store = Store(":memory:")
    services = (
        ServiceConfig("good", "Good", "http://good/h", link="https://example.com"),
        ServiceConfig("bad", "Bad", "http://bad/h"),
    )
    checker = Checker(services, store, 8, health=_fake_health, clock=lambda: NOW, retry_delay=0)
    checker.run_once()
    readers = HostReaders(battery=lambda: Battery(50.0, "discharging", 31.0))
    sampler = HostSampler(readers)
    sampler.sample()
    return StatusBuilder("Test page", sampler, checker, store, 45.0, clock=lambda: NOW + 1)


def _serve(builder: StatusBuilder, base: str = "") -> Iterator[tuple[str, int]]:
    server = make_server("127.0.0.1", 0, base, builder.build, "Test <page>")
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield "127.0.0.1", server.server_address[1]
    server.shutdown()
    server.server_close()


@pytest.fixture
def addr(builder: StatusBuilder) -> Iterator[tuple[str, int]]:
    yield from _serve(builder)


@pytest.fixture
def addr_based(builder: StatusBuilder) -> Iterator[tuple[str, int]]:
    yield from _serve(builder, "/status")


def _get(addr: tuple[str, int], path: str, method: str = "GET") -> tuple[int, dict[str, str], bytes]:
    conn = HTTPConnection(*addr, timeout=5)
    conn.request(method, path)
    resp = conn.getresponse()
    body = resp.read()
    headers = {k.lower(): v for k, v in resp.getheaders()}
    conn.close()
    return resp.status, headers, body


def test_status_document(addr: tuple[str, int]) -> None:
    status, headers, body = _get(addr, "/api/status")
    assert status == 200
    assert headers["content-type"] == "application/json"
    assert "max-age" in headers["cache-control"]
    doc = json.loads(body)
    assert doc["summary"] == {"state": "degraded", "up": 1, "down": 1, "total": 2}
    good, bad = doc["services"]
    assert good["state"] == "up"
    assert good["latency_ms"] == 12.0
    assert good["uptime_24h"] == 100.0
    assert len(good["bars_24h"]) == 24
    assert len(good["bars_7d"]) == 28
    assert bad["state"] == "down"
    assert bad["error"] == "timeout"
    # coarse figures only; nothing else about the host, not even placeholders
    assert set(doc["host"]) == {"uptime_s", "cpu_percent", "memory_percent", "storage_percent"}


def test_no_secrets_in_document(addr: tuple[str, int]) -> None:
    _, _, body = _get(addr, "/api/status")
    text = body.decode()
    assert "http://good/h" not in text  # health URLs stay private
    for word in ("battery", "phone", "android", "termux", "charging", "cores", "50.0", "31.0 "):
        assert word not in text.lower()


def test_public_host_rounds_and_drops() -> None:
    snap = {
        "uptime_s": 190_000.7,
        "cpu": {"percent": 37.4, "load": [1.0, 0.5, 0.2], "cores": 8},
        "memory": {"total": 8_000_000_000, "available": 1, "used": 5_100_000_000},
        "storage": {"total": 100, "used": 99, "free": 1},
        "battery": {"percent": 80.0, "status": "charging", "charging": True, "temperature_c": 31.0},
        "network": {"rx_bps": 1234.0, "tx_bps": 5.0},
    }
    host = public_host(snap)
    assert host == {
        "uptime_s": 187_200,  # 52 h
        "cpu_percent": 35,
        "memory_percent": 65,
        "storage_percent": 100,
    }
    assert public_host({}) == {
        "uptime_s": None,
        "cpu_percent": None,
        "memory_percent": None,
        "storage_percent": None,
    }


def test_down_service_error_is_generic_even_for_old_rows() -> None:
    from server_status.checker import CheckResult

    leaky = "URLError: <urlopen error [Errno 111] Connection refused> http://10.0.0.5:8081/internal/health"

    def health(url: str, timeout: float) -> CheckResult:
        return CheckResult(False, None, leaky) if "old" in url else CheckResult(False, None, "HTTP 502")

    store = Store(":memory:")
    services = (ServiceConfig("old", "Old", "http://old/h"), ServiceConfig("new", "New", "http://new/h"))
    checker = Checker(services, store, 8, health=health, clock=lambda: NOW, retry_delay=0)
    checker.run_once()
    doc = StatusBuilder("t", HostSampler(HostReaders()), checker, store, 45.0, clock=lambda: NOW + 1).build()
    errors = {s["id"]: s["error"] for s in doc["services"]}
    assert errors == {"old": "unreachable", "new": "HTTP 502"}
    assert "10.0.0.5" not in json.dumps(doc)


def test_index_and_static(addr: tuple[str, int]) -> None:
    status, headers, body = _get(addr, "/")
    assert status == 200
    assert b"Test &lt;page&gt;" in body
    assert b'<base href="/">' in body
    assert "script-src 'self'" in headers["content-security-policy"]
    assert b"cdn" not in body.lower()
    for name, ctype in (("app.js", "javascript"), ("app.css", "css"), ("favicon.svg", "svg")):
        s, h, _ = _get(addr, f"/static/{name}")
        assert s == 200
        assert ctype in h["content-type"]


def test_icons_are_images_and_cached(addr: tuple[str, int]) -> None:
    for path, ctype in (
        ("/favicon.ico", "image/x-icon"),
        ("/apple-touch-icon.png", "image/png"),
        ("/static/favicon.svg", "image/svg+xml"),
        ("/static/favicon.ico", "image/x-icon"),
        ("/static/favicon-32x32.png", "image/png"),
        ("/static/apple-touch-icon.png", "image/png"),
    ):
        s, h, body = _get(addr, path)
        assert s == 200, path
        assert h["content-type"] == ctype
        assert h["cache-control"] == "public, max-age=86400"
        assert body
    assert _get(addr, "/favicon.ico", "HEAD")[0] == 200


def test_base_path_and_prefix_stripped(addr_based: tuple[str, int]) -> None:
    _, _, body = _get(addr_based, "/status/")
    assert b'<base href="/status/">' in body
    assert _get(addr_based, "/status/api/status")[0] == 200
    assert _get(addr_based, "/api/status")[0] == 200  # proxy that strips the prefix


def test_head_405_404_and_traversal(addr: tuple[str, int]) -> None:
    s, h, body = _get(addr, "/", "HEAD")
    assert (s, body) == (200, b"")
    assert int(h["content-length"]) > 0
    assert _get(addr, "/api/status", "POST")[0] == 405
    assert _get(addr, "/nope")[0] == 404
    assert _get(addr, "/static/../server.py")[0] == 404
    assert _get(addr, "/static/%2e%2e/server.py")[0] == 404
    assert _get(addr, "/healthz")[1]["cache-control"] == "no-store"


def test_unreachable_after_shutdown_raises() -> None:
    def hit(fn: Callable[[], object]) -> None:
        with pytest.raises(urllib.error.URLError):
            fn()

    hit(lambda: urllib.request.urlopen("http://127.0.0.1:1/", timeout=1))


def _raw_server(
    build: Callable[[], dict[str, object]], max_connections: int = 64
) -> tuple[str, int, Callable[[], None]]:
    server = make_server("127.0.0.1", 0, "", build, "t", max_connections=max_connections)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def stop() -> None:
        server.shutdown()
        server.server_close()

    return "127.0.0.1", server.server_address[1], stop


def test_idle_connection_is_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(server_module, "REQUEST_TIMEOUT", 0.3)
    host, port, stop = _raw_server(dict)
    try:
        with socket.create_connection((host, port), timeout=5) as sock:
            sock.sendall(b"GET / HTTP/1.1\r\n")  # never finishes the headers
            assert sock.recv(1024) == b""  # server hangs up instead of waiting forever
    finally:
        stop()


def test_connection_cap_drops_extra_clients() -> None:
    host, port, stop = _raw_server(dict, max_connections=2)
    held = [socket.create_connection((host, port), timeout=5) for _ in range(2)]
    try:
        time.sleep(0.2)
        with socket.create_connection((host, port), timeout=5) as extra:
            extra.sendall(b"GET /healthz HTTP/1.1\r\nHost: x\r\n\r\n")
            assert extra.recv(1024) == b""
        held.pop().close()
        time.sleep(0.2)
        assert _get((host, port), "/healthz")[0] == 200
    finally:
        for sock in held:
            sock.close()
        stop()


def test_405_closes_connection_without_reading_body(addr: tuple[str, int]) -> None:
    with socket.create_connection(addr, timeout=5) as sock:
        sock.sendall(
            b"POST /api/status HTTP/1.1\r\nHost: x\r\nContent-Length: 30\r\n\r\n"
            b"GET /smuggled HTTP/1.1\r\nX: y\r\n"
        )
        data = b""
        while chunk := sock.recv(4096):
            data += chunk
    assert data.startswith(b"HTTP/1.1 405")
    assert b"Connection: close" in data
    assert data.count(b"HTTP/1.1") == 1


def test_build_failure_returns_503() -> None:
    def broken() -> dict[str, object]:
        raise RuntimeError("db gone")

    host, port, stop = _raw_server(broken)
    try:
        assert _get((host, port), "/api/status")[0] == 503
        assert _get((host, port), "/healthz")[0] == 200
    finally:
        stop()


def test_page_assets_do_not_mention_battery_or_phone(addr: tuple[str, int]) -> None:
    for path in ("/", "/static/app.js", "/static/app.css"):
        _, _, body = _get(addr, path)
        text = body.decode().lower()
        assert "battery" not in text, path
        assert "phone" not in text, path


def test_asset_urls_carry_a_content_version(addr: tuple[str, int]) -> None:
    _, _, body = _get(addr, "/")
    page = body.decode()
    match = re.search(r'static/app\.js\?v=([0-9a-f]{10})"', page)
    assert match, page
    assert f'static/app.css?v={match.group(1)}"' in page
    # The versioned address still serves the file.
    status, _, asset = _get(addr, f"/static/app.js?v={match.group(1)}")
    assert status == 200
    assert asset


def test_heart_trace_is_decorative_and_outside_the_live_region(addr: tuple[str, int]) -> None:
    _, _, body = _get(addr, "/")
    admin = (server_module.STATIC_DIR / "admin.html").read_text()
    for page in (body.decode(), admin):
        assert re.search(
            r'<span id="trace" class="trace"[^>]* aria-hidden="true"><canvas></canvas></span>', page
        )
        banner = re.search(r'<p id="banner".*?</p>', page, re.S)
        assert banner
        assert "trace" not in banner.group(0)


def test_heart_trace_has_a_rhythm_for_every_banner_state_and_no_other_input(addr: tuple[str, int]) -> None:
    _, _, js = _get(addr, "/static/app.js")
    script = js.decode()
    table = re.search(r"const RHYTHM = \{(.*?)\n  \};", script, re.S)
    assert table
    rhythms = set(re.findall(r"^\s+(\w+): \{", table.group(1), re.M))
    assert rhythms == {"up", "degraded", "down", "paused", "unknown"}
    banner_states = set(re.findall(r'return \["(\w+)"', script)) | set(
        re.findall(r'setBanner\("(\w+)"', script)
    )
    assert banner_states <= rhythms, banner_states - rhythms
    # The trace sees the banner state and nothing else from the status document.
    assert script.count("trace.set(") == 1
    assert re.search(r"function setBanner\(state, text\) \{\s+trace\.set\(state\);", script)
    # It stops for hidden tabs and draws a still picture under reduced motion.
    assert "prefers-reduced-motion: reduce" in script
    assert "document.hidden ? stop() : schedule()" in script


def test_public_error_keeps_the_public_url_prefix_but_nothing_after_it() -> None:
    from server_status.status import public_error

    assert public_error("public URL: HTTP 530") == "public URL: HTTP 530"
    assert public_error("public URL: timeout") == "public URL: timeout"
    assert public_error("public URL: http://10.0.0.5/x") == "public URL: unreachable"


def _segment(bucket: tuple[int, int], coverage: float = 1.0) -> dict[str, object]:
    from server_status.status import bar

    segment = bar(bucket, coverage)
    assert segment is not None
    return segment


def test_bar_level_comes_from_failure_counts() -> None:
    from server_status.status import bar

    assert bar(None, 0.0) is None
    assert _segment((80, 0)) == {"checks": 80, "failed": 0, "level": "up", "coverage": 1.0}
    # one confirmed failure in an hour is a short outage, not a bad hour
    assert _segment((80, 1))["level"] == "partial"
    assert _segment((80, 39))["level"] == "partial"
    # down for at least half of the bucket
    assert _segment((80, 40))["level"] == "down"
    assert _segment((1, 1))["level"] == "down"


def test_bar_coverage_comes_from_the_gaps_in_each_bucket() -> None:
    from server_status.status import coverage

    six_hours = 6 * 3600.0
    # the server was off for four of the six hours
    assert coverage(0.0, six_hours, [(3600.0, 3600.0 + 4 * 3600)]) == 0.33
    assert coverage(0.0, six_hours, []) == 1.0
    assert coverage(0.0, six_hours, [(-100.0, 7 * 3600.0)]) == 0.0  # a gap wider than the bucket


def _doc_for(results: list[tuple[float, bool, float | None, str]]) -> dict[str, Any]:
    store = Store(":memory:")
    for ts, ok, latency, error in results:
        store.record("a", ts, ok, latency, error)
    checker = Checker((ServiceConfig("a", "A", "http://a/h"),), store, 8, retry_delay=0)
    builder = StatusBuilder("t", HostSampler(HostReaders()), checker, store, 45.0, clock=lambda: NOW)
    (svc,) = builder.build()["services"]
    return svc


def test_a_down_service_reports_why_and_since_when_not_a_latency() -> None:
    svc = _doc_for(
        [
            (NOW - 200, True, 30.0, ""),
            (NOW - 100, False, 12.0, "HTTP 502"),  # nginx answered quickly, with an error
            (NOW - 50, False, 11.0, "HTTP 502"),
        ]
    )
    assert svc["state"] == "down"
    assert svc["error"] == "HTTP 502"
    assert svc["latency_ms"] is None
    assert svc["down_since"] == NOW - 100


def test_an_up_service_has_a_latency_and_no_down_since() -> None:
    svc = _doc_for([(NOW - 50, True, 30.0, "")])
    assert svc["latency_ms"] == 30.0
    assert svc["down_since"] is None


def test_time_without_data_is_reported_next_to_uptime() -> None:
    # checks a day ago, then nothing until the last hour: the hole is a gap, not uptime
    rows: list[tuple[float, bool, float | None, str]] = [
        (NOW - DAY - 3600 + 45 * i, True, 5.0, "") for i in range(80)
    ]
    rows += [(NOW - 3600 + 45 * i, True, 5.0, "") for i in range(81)]
    svc = _doc_for(rows)
    assert svc["uptime_24h"] == 100.0
    assert 23 * 3600 - 60 <= svc["no_data_s_24h"] <= 23 * 3600 + 60
    hatched = [b for b in svc["bars_24h"] if b is None or b["coverage"] < 1]
    assert len(hatched) == 23


def test_slow_services_do_not_turn_a_running_server_into_gaps() -> None:
    # 30 s timeouts on both legs plus a retry: one run can take about two minutes
    store = Store(":memory:")
    svc = ServiceConfig("a", "A", "http://a/h", timeout=30.0, public_url="https://a.example.com/")
    for i in range(30):
        store.record("a", NOW - 160 * (29 - i), True, 5.0)
    checker = Checker((svc,), store, 8, retry_delay=0)
    builder = StatusBuilder("t", HostSampler(HostReaders()), checker, store, 45.0, clock=lambda: NOW + 150)
    (doc,) = builder.build()["services"]
    assert doc["state"] == "up"
    assert doc["no_data_s_24h"] == 0


def test_worst_case_run_counts_both_legs_the_retry_and_the_pool() -> None:
    from server_status.checker import RETRY_DELAY

    slow = ServiceConfig("a", "A", "http://a/h", timeout=30.0, public_url="https://a.example.com/")
    fast = ServiceConfig("b", "B", "http://b/h", timeout=5.0)
    assert Checker((slow, fast), Store(":memory:"), 8).worst_case_run() == 2 * 60.0 + RETRY_DELAY
    # five services on four workers: the fifth waits for one of the first four
    many = tuple(ServiceConfig(f"s{i}", f"S{i}", "http://x/h", timeout=5.0) for i in range(5))
    assert Checker(many, Store(":memory:"), 8).worst_case_run() == 2 * (2 * 5.0 + RETRY_DELAY)


def test_a_service_checked_at_the_start_of_one_slow_run_and_the_end_of_the_next_is_not_stale() -> None:
    # 15 s timeouts on both legs: a run can take 2 * 30 + 3 = 63 s. Checked first in one run and last
    # in the next, the same service is 63 + 45 + 63 = 171 s apart.
    store = Store(":memory:")
    svc = ServiceConfig("a", "A", "http://a/h", timeout=15.0, public_url="https://a.example.com/")
    store.record("a", NOW - 171, False, None, "timeout")
    store.record("a", NOW, False, None, "timeout")
    checker = Checker((svc,), store, 8)
    builder = StatusBuilder("t", HostSampler(HostReaders()), checker, store, 45.0, clock=lambda: NOW + 170)
    (doc,) = builder.build()["services"]
    assert doc["state"] == "down"
    assert doc["no_data_s_24h"] == 0


def test_down_since_is_marked_when_it_reaches_back_past_the_history() -> None:
    svc = _doc_for([(NOW - 100, False, None, "timeout"), (NOW - 50, False, None, "timeout")])
    assert svc["down_since"] == NOW - 100
    assert svc["down_since_before"] is True
    svc = _doc_for([(NOW - 200, True, 5.0, ""), (NOW - 50, False, None, "timeout")])
    assert svc["down_since_before"] is False


HOUR = 3600.0


def _planned_doc(
    windows: tuple[Downtime, ...], failing: tuple[float, float] | None, others_up: bool = False
) -> dict[str, Any]:
    """A week of checks every 15 minutes for "a" (failing inside `failing`), and the built document."""
    store = Store(":memory:")
    ts = NOW - 7 * DAY + 60
    while ts <= NOW - 30:
        down = failing is not None and failing[0] <= ts < failing[1]
        store.record("a", ts, not down, None if down else 5.0, "connection refused" if down else "")
        if others_up:
            store.record("b", ts, True, 5.0)
        ts += 900
    services = (ServiceConfig("a", "A", "http://a/h"), ServiceConfig("b", "B", "http://b/h"))
    checker = Checker(services if others_up else services[:1], store, 8, retry_delay=0)
    # a 900 s interval, so checks 15 minutes apart are not gaps
    builder = StatusBuilder(
        "t", HostSampler(HostReaders()), checker, store, 900.0, clock=lambda: NOW, downtime=windows
    )
    return builder.build()


def test_a_service_switched_off_inside_a_planned_window_is_paused_not_down() -> None:
    window = Downtime("a", NOW - 3 * DAY, None, "Off for a rework")
    doc = _planned_doc((window,), failing=(NOW - 3 * DAY, NOW), others_up=True)
    a, b = doc["services"]
    assert a["state"] == "paused"
    assert a["down_since"] is None
    assert b["state"] == "up"
    # the banner does not turn red for a service that is off on purpose
    assert doc["summary"] == {"state": "up", "up": 1, "down": 0, "total": 2}


def test_only_paused_services_make_a_paused_summary() -> None:
    doc = _planned_doc((Downtime("a", NOW - DAY),), failing=(NOW - DAY, NOW))
    assert doc["summary"]["state"] == "paused"


def test_a_service_that_answers_inside_its_window_is_shown_as_up() -> None:
    (svc,) = _planned_doc((Downtime("a", NOW - DAY),), failing=None)["services"]
    assert svc["state"] == "up"


def test_a_failure_outside_any_window_is_still_down() -> None:
    window = Downtime("a", NOW - 3 * DAY, NOW - 2 * DAY)
    (svc,) = _planned_doc((window,), failing=(NOW - 3 * DAY, NOW))["services"]
    assert svc["state"] == "down"
    assert svc["uptime_scheduled_7d"] < 100.0


def test_uptime_while_scheduled_leaves_out_the_planned_window() -> None:
    # off on purpose for the 3.5 days before the last 12 hours, failing exactly then
    window = Downtime("a", NOW - 4 * DAY, NOW - 12 * HOUR)
    (svc,) = _planned_doc((window,), failing=(NOW - 4 * DAY, NOW - 12 * HOUR))["services"]
    assert svc["state"] == "up"
    # the existing number keeps its meaning: the share of all checks that passed
    assert 48.0 < svc["uptime_7d"] < 52.0
    assert svc["uptime_scheduled_7d"] == 100.0
    assert svc["planned_s_7d"] == 3.5 * DAY
    assert svc["scheduled_pct_7d"] == 50.0
    assert svc["uptime_scheduled_24h"] == 100.0
    assert svc["planned_s_24h"] == 12 * HOUR
    assert svc["scheduled_pct_24h"] == 50.0


def test_without_windows_the_scheduled_figures_equal_the_raw_ones() -> None:
    (svc,) = _planned_doc((), failing=(NOW - DAY, NOW - 23 * HOUR))["services"]
    assert svc["uptime_scheduled_7d"] == svc["uptime_7d"] < 100.0
    assert svc["uptime_scheduled_24h"] == svc["uptime_24h"]
    assert (svc["planned_s_7d"], svc["scheduled_pct_7d"]) == (0, 100.0)
    assert svc["planned_windows"] == []
    assert all("planned" not in b for b in svc["bars_7d"] if b)


def test_a_window_declared_after_it_began_is_marked_afterwards() -> None:
    late = Downtime("a", NOW - 3 * DAY, NOW - DAY, "Off for a rework")
    (svc,) = _planned_doc((late,), failing=(NOW - 3 * DAY, NOW - DAY))["services"]
    (window,) = svc["planned_windows"]
    assert window == {
        "from": NOW - 3 * DAY,
        "until": NOW - DAY,
        "note": "Off for a rework",
        "declared_at": NOW,
        "marked_afterwards": True,
    }


def test_a_window_declared_in_advance_is_not_marked_afterwards() -> None:
    store = Store(":memory:")
    store.sync_downtime([("a", NOW - DAY, None)], NOW - 2 * DAY)  # seen two days before it began
    checker = Checker((ServiceConfig("a", "A", "http://a/h"),), store, 8, retry_delay=0)
    builder = StatusBuilder(
        "t",
        HostSampler(HostReaders()),
        checker,
        store,
        45.0,
        clock=lambda: NOW,
        downtime=(Downtime("a", NOW - DAY),),
    )
    (svc,) = builder.build()["services"]
    (window,) = svc["planned_windows"]
    assert window["declared_at"] == NOW - 2 * DAY
    assert window["marked_afterwards"] is False
    assert window["until"] is None


def test_only_windows_overlapping_the_last_week_are_listed() -> None:
    windows = (
        Downtime("a", NOW - 10 * DAY, NOW - 8 * DAY),  # too old
        Downtime("a", NOW - 9 * DAY, NOW - 6 * DAY),  # reaches into the week
        Downtime("a", NOW + DAY, NOW + 2 * DAY),  # announced, not yet begun
        Downtime("b", NOW - DAY, NOW),  # another service
    )
    (svc,) = _planned_doc(windows, failing=None)["services"]
    assert [w["from"] for w in svc["planned_windows"]] == [NOW - 9 * DAY]
    assert svc["planned_s_7d"] == DAY


def test_overlapping_windows_are_not_counted_twice() -> None:
    windows = (Downtime("a", NOW - 3 * DAY, NOW - DAY), Downtime("a", NOW - 2 * DAY, NOW - 12 * HOUR))
    (svc,) = _planned_doc(windows, failing=None)["services"]
    assert svc["planned_s_7d"] == 2.5 * DAY


def test_bar_segments_inside_a_window_say_how_much_was_planned() -> None:
    # six-hour blocks end at NOW; the window covers the block before the last one and half of the last
    window = Downtime("a", NOW - 12 * HOUR, NOW - 3 * HOUR)
    (svc,) = _planned_doc((window,), failing=(NOW - 12 * HOUR, NOW - 3 * HOUR))["services"]
    *_, before, last = svc["bars_7d"]
    assert before["level"] == "down"
    assert before["planned"] == 1.0
    assert before["scheduled_level"] is None  # no check outside the window
    assert last["level"] == "down"  # unchanged: half of all checks failed
    assert last["planned"] == 0.5
    assert last["scheduled_level"] == "up"
    assert "planned" not in svc["bars_7d"][0]
