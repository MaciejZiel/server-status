import pytest

from server_status.config import ConfigError, ServiceConfig, Settings
from server_status.discover import Discovery, merge, parse

CONFIGURED = (
    ServiceConfig(
        id="portfolio", name="Portfolio", health_url="http://127.0.0.1:8080/", link="https://example.dev/"
    ),
    ServiceConfig(
        id="contrail",
        name="Contrail",
        health_url="http://127.0.0.1:8100/",
        public_url="https://contrail.example.dev/health",
    ),
)

DOC = {
    "services": [
        {"id": "portfolio", "name": "Portfolio", "url": "https://example.dev/"},
        {"id": "contrail-live", "name": "Contrail", "url": "https://contrail.example.dev/"},
        {
            "id": "Gravity Studio",
            "name": "Gravity Studio",
            "url": "https://gravity.example.dev/",
            "description": "N-body sim",
        },
        {"id": "plain", "name": "Plain HTTP", "url": "http://insecure.example.dev/"},
        {"id": "nameless", "url": "https://x.example.dev/"},
        "not an object",
    ]
}


def test_parse_keeps_https_entries_with_a_name() -> None:
    found = parse(DOC)
    assert [s.id for s in found] == ["portfolio", "contrail-live", "gravity-studio"]
    gravity = found[2]
    assert (gravity.health_url, gravity.link, gravity.description) == (
        "https://gravity.example.dev/",
        "https://gravity.example.dev/",
        "N-body sim",
    )


def test_parse_rejects_other_shapes() -> None:
    with pytest.raises(ValueError, match="services list"):
        parse(["https://example.dev/"])


def test_configured_services_win_by_id_and_host() -> None:
    merged = merge(CONFIGURED, parse(DOC))
    assert [s.id for s in merged] == ["portfolio", "contrail", "gravity-studio"]


def test_discovery_applies_and_keeps_the_last_good_list_on_failure() -> None:
    applied: list[tuple[ServiceConfig, ...]] = []
    answers: list[object] = [DOC, RuntimeError("offline")]

    def fetch(_url: str) -> object:
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    d = Discovery("https://example.dev/live.json", CONFIGURED, applied.append, fetch)
    d.run_once()
    d.run_once()
    assert len(applied) == 1
    assert [s.id for s in applied[0]][-1] == "gravity-studio"
    assert [s.id for s in d.found] == ["portfolio", "contrail-live", "gravity-studio"]


def test_settings_require_https_and_a_sane_interval() -> None:
    s = Settings.from_env({"SERVER_STATUS_DISCOVER_URL": "https://example.dev/live.json"})
    assert (s.discover_url, s.discover_interval) == ("https://example.dev/live.json", 900.0)
    with pytest.raises(ConfigError):
        Settings.from_env({"SERVER_STATUS_DISCOVER_URL": "http://example.dev/live.json"})
    with pytest.raises(ConfigError):
        Settings.from_env({"SERVER_STATUS_DISCOVER_INTERVAL": "5"})
