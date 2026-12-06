from __future__ import annotations

from server_status.checker import (
    Checker,
    CheckResult,
    check_health,
    describe_failure,
    extract,
    fetch_metrics,
    pick_metrics,
)
from server_status.config import MetricField, ServiceConfig
from server_status.store import Store


def test_check_health_ok_http_error_and_refused(fake_upstream: str) -> None:
    ok = check_health(f"{fake_upstream}/ok", 3)
    assert ok.ok
    assert ok.latency_ms is not None
    bad = check_health(f"{fake_upstream}/boom", 3)
    assert (bad.ok, bad.error) == (False, "HTTP 500")
    down = check_health("http://127.0.0.1:1/x", 1)
    assert not down.ok
    assert down.latency_ms is None


def test_extract_paths() -> None:
    doc = {"a": {"b": 7}, "items": [{"n": 3}, {"n": 4}]}
    assert extract(doc, "a.b") == 7
    assert extract(doc, "items.1.n") == 4
    assert extract(doc, "items.-1.n") == 4
    assert extract(doc, "items.5.n") is None
    assert extract(doc, "a.zzz") is None


def test_pick_metrics_filters_types() -> None:
    doc = {"n": 1, "s": "x" * 200, "o": {}, "t": True}
    fields = (MetricField("n", "N"), MetricField("s", "S"), MetricField("o", "O"), MetricField("t", "T"))
    got = pick_metrics(doc, fields)
    assert [g["label"] for g in got] == ["N", "S", "T"]
    assert len(str(got[1]["value"])) == 80


def test_fetch_metrics(fake_upstream: str) -> None:
    svc = ServiceConfig(
        "a",
        "A",
        f"{fake_upstream}/ok",
        metrics_url=f"{fake_upstream}/metrics",
        metrics=(MetricField("a.b", "B", "u"),),
    )
    assert fetch_metrics(svc) == [{"label": "B", "value": 7, "unit": "u"}]
    broken = ServiceConfig("a", "A", "http://x", metrics_url=f"{fake_upstream}/badjson", metrics=svc.metrics)
    assert fetch_metrics(broken) is None


def test_checker_run_once_records_and_keeps_last_metrics(fake_upstream: str) -> None:
    store = Store(":memory:")
    svc = ServiceConfig(
        "a",
        "A",
        f"{fake_upstream}/ok",
        metrics_url=f"{fake_upstream}/metrics",
        metrics=(MetricField("a.b", "B"),),
    )
    down = ServiceConfig("b", "B", f"{fake_upstream}/boom")
    checker = Checker((svc, down), store, 8, retry_delay=0)
    checker.run_once()
    latest_a, latest_b = store.latest("a"), store.latest("b")
    assert latest_a is not None
    assert latest_b is not None
    assert latest_a.ok
    assert not latest_b.ok
    assert checker.metric_values("a")[0]["value"] == 7
    assert checker.metric_values("b") == []


def test_prune_runs_at_most_hourly() -> None:
    calls: list[float] = []

    class CountingStore(Store):
        def prune(self, now: float, retention_days: int) -> int:
            calls.append(now)
            return 0

    checker = Checker((), CountingStore(":memory:"), 8)
    checker.run_once()
    checker.run_once()
    assert len(calls) == 1


def test_failed_checks_report_generic_errors_only(fake_upstream: str) -> None:
    port = fake_upstream.rsplit(":", 1)[1]
    secret_path = "/internal/secret-path"
    # a server that answers 404, a port nobody listens on, a name that does not resolve, a bad URL
    cases = {
        f"{fake_upstream}{secret_path}": "HTTP 404",
        f"http://127.0.0.1:1{secret_path}": "connection refused",
        f"http://no-such-host.invalid:8123{secret_path}": "dns error",
        "not-a-url": "unreachable",
    }
    for url, expected in cases.items():
        result = check_health(url, 2)
        assert not result.ok
        assert result.error == expected, url
        for leak in ("127.0.0.1", "invalid", port, "secret", "/", ":"):
            assert leak not in result.error.replace("HTTP ", ""), (url, leak)


def test_describe_failure_classifies_without_leaking() -> None:
    import socket
    import ssl
    import urllib.error

    assert describe_failure(TimeoutError("timed out")) == "timeout"
    assert describe_failure(urllib.error.URLError("timed out")) == "timeout"
    assert (
        describe_failure(urllib.error.URLError(ConnectionRefusedError(111, "refused")))
        == "connection refused"
    )
    assert describe_failure(ConnectionResetError("reset by 10.0.0.5:8080")) == "connection reset"
    assert (
        describe_failure(urllib.error.URLError(socket.gaierror(-2, "Name or service not known")))
        == "dns error"
    )
    assert (
        describe_failure(urllib.error.URLError(ssl.SSLError("bad cert for http://10.0.0.5/x"))) == "tls error"
    )
    assert describe_failure(OSError("cannot open /var/run/x.sock")) == "unreachable"


class _Script:
    """A health function that answers from a list, one result per call, and remembers the URLs."""

    def __init__(self, *results: CheckResult) -> None:
        self._results = list(results)
        self.urls: list[str] = []

    def __call__(self, url: str, timeout: float) -> CheckResult:
        self.urls.append(url)
        return self._results.pop(0)


def test_a_single_failed_check_is_retried_before_it_counts() -> None:
    store = Store(":memory:")
    health = _Script(CheckResult(False, None, "timeout"), CheckResult(True, 20.0))
    slept: list[float] = []
    svc = ServiceConfig("a", "A", "http://a/health")
    Checker((svc,), store, 8, health=health, retry_delay=2.0, sleep=slept.append).run_once()
    latest = store.latest("a")
    assert latest is not None
    assert latest.ok
    assert slept == [2.0]
    assert len(health.urls) == 2


def test_two_failures_in_a_row_record_the_service_as_down() -> None:
    store = Store(":memory:")
    health = _Script(CheckResult(False, None, "timeout"), CheckResult(False, None, "HTTP 502"))
    svc = ServiceConfig("a", "A", "http://a/health")
    Checker((svc,), store, 8, health=health, retry_delay=2.0, sleep=lambda _s: None).run_once()
    latest = store.latest("a")
    assert latest is not None
    assert (latest.ok, latest.error) == (False, "HTTP 502")


def test_a_passing_check_is_not_retried() -> None:
    health = _Script(CheckResult(True, 5.0))
    slept: list[float] = []
    svc = ServiceConfig("a", "A", "http://a/health")
    Checker((svc,), Store(":memory:"), 8, health=health, sleep=slept.append).run_once()
    assert slept == []
    assert len(health.urls) == 1
